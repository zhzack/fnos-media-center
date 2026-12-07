"""Tests for M1 task stage attribution/retry/idempotency and platform observability."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album.app import create_album_app  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402
from spatial_album.tasks_mgr import TaskContext, TaskManager, TaskStageError  # noqa: E402


def _wait_terminal(mgr: TaskManager, task_id: str, timeout: float = 5.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        cur = mgr.get_task(task_id)
        if cur and cur["status"] != "running":
            return cur
        time.sleep(0.02)
    raise AssertionError(f"Task {task_id} did not finish within {timeout}s")


def test_task_stage_retry_eventually_succeeds(tmp_path: Path) -> None:
    mgr = TaskManager(tmp_path / "tasks.db")
    seen_attempts: list[int] = []

    def worker(ctx: TaskContext) -> dict[str, int]:
        seen_attempts.append(ctx.attempt)
        ctx.set_stage("push", step="推送下载器")
        if ctx.attempt < 2:
            raise TaskStageError("push", "下载器连接超时", code="push_timeout", retryable=True)
        return {"pushed": 1}

    task = mgr.submit(
        "bangumi_push",
        "推送测试",
        worker,
        max_attempts=3,
        retry_backoff_sec=0.02,
    )
    final = _wait_terminal(mgr, task["task_id"])
    assert seen_attempts == [1, 2]
    assert final["status"] == "done"
    assert final["attempts"] == 2
    assert final["max_attempts"] == 3
    assert final["error_code"] == ""
    assert final["result"] == {"pushed": 1}


def test_task_stage_non_retryable_fails_immediately(tmp_path: Path) -> None:
    mgr = TaskManager(tmp_path / "tasks.db")
    calls = 0

    def worker(ctx: TaskContext) -> dict:
        nonlocal calls
        calls += 1
        raise TaskStageError("parse", "无效磁力链接", code="invalid_magnet", retryable=False)

    task = mgr.submit("acquire", "解析测试", worker, max_attempts=3, retry_backoff_sec=0.5)
    final = _wait_terminal(mgr, task["task_id"])
    assert calls == 1
    assert final["status"] == "error"
    assert final["stage"] == "parse"
    assert final["error_code"] == "invalid_magnet"
    assert "无效磁力链接" in final["error_msg"]
    assert final["attempts"] == 1


def test_task_cancel_during_retry_backoff_interrupts_promptly(tmp_path: Path) -> None:
    mgr = TaskManager(tmp_path / "tasks.db")
    first_failed = threading.Event()
    calls = 0

    def worker(ctx: TaskContext) -> dict:
        nonlocal calls
        calls += 1
        first_failed.set()
        raise TaskStageError("push", "暂时超时", code="push_timeout", retryable=True)

    task = mgr.submit("bangumi", "退避取消测试", worker, max_attempts=3, retry_backoff_sec=5.0)
    assert first_failed.wait(timeout=2.0)
    time.sleep(0.05)
    started = time.perf_counter()
    assert mgr.cancel_task(task["task_id"]) is True
    final = _wait_terminal(mgr, task["task_id"], timeout=2.0)
    elapsed = time.perf_counter() - started

    assert calls == 1
    assert elapsed < 1.5
    assert final["status"] == "cancelled"
    assert final["error_code"] == "cancelled"


def test_task_idempotency_key_dedups_running_and_allows_rerun_after_done(tmp_path: Path) -> None:
    mgr = TaskManager(tmp_path / "tasks.db")
    gate = threading.Event()
    started = threading.Event()

    def slow_worker(ctx: TaskContext) -> dict:
        started.set()
        gate.wait(timeout=3.0)
        return {"ok": True}

    t1 = mgr.submit("scan", "扫描库 A", slow_worker, idempotency_key="scan:lib_a")
    assert started.wait(timeout=2.0)
    t2 = mgr.submit("scan", "扫描库 A", slow_worker, idempotency_key="scan:lib_a")
    assert t2["task_id"] == t1["task_id"]

    gate.set()
    final1 = _wait_terminal(mgr, t1["task_id"])
    assert final1["status"] == "done"
    assert final1["idempotency_key"] == "scan:lib_a"

    t3 = mgr.submit("scan", "扫描库 A", lambda ctx: {"ok": 2}, idempotency_key="scan:lib_a")
    assert t3["task_id"] != t1["task_id"]
    final3 = _wait_terminal(mgr, t3["task_id"])
    assert final3["status"] == "done"


def test_observability_request_id_unified_errors_and_get_task_route(tmp_path: Path) -> None:
    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)

    @app.get("/api/v1/_test_crash")
    def _boom() -> dict:
        raise RuntimeError("boom")

    task = app.state.task_mgr.submit("scan", "单任务接口测试", lambda ctx: {"n": 3}, stage="scan")
    _wait_terminal(app.state.task_mgr, task["task_id"])

    with TestClient(app, raise_server_exceptions=False) as client:
        r_health = client.get("/api/v1/health")
        assert r_health.status_code == 200
        assert r_health.headers.get("X-Request-Id", "").startswith("req_")

        r_task = client.get(f"/api/v1/tasks/{task['task_id']}", headers={"X-Request-Id": "req-custom-42"})
        assert r_task.status_code == 200
        assert r_task.headers.get("X-Request-Id") == "req-custom-42"
        assert r_task.json()["task"]["task_id"] == task["task_id"]
        assert r_task.json()["task"]["stage"] == "scan"

        r_404 = client.get("/api/v1/tasks/tsk_missing", headers={"X-Request-Id": "req-missing-1"})
        assert r_404.status_code == 404
        assert r_404.headers.get("X-Request-Id") == "req-missing-1"
        body_404 = r_404.json()
        assert body_404["detail"] == "任务不存在"
        assert body_404["error"] == {
            "code": "http.404",
            "message": "任务不存在",
            "request_id": "req-missing-1",
        }

        r_422 = client.get("/api/v1/tasks?limit=not_an_int")
        assert r_422.status_code == 422
        body_422 = r_422.json()
        assert isinstance(body_422["detail"], list)
        assert body_422["error"]["code"] == "validation_error"
        assert body_422["error"]["request_id"] == r_422.headers.get("X-Request-Id")

        r_500 = client.get("/api/v1/_test_crash", headers={"X-Request-Id": "req-boom-9"})
        assert r_500.status_code == 500
        assert r_500.headers.get("X-Request-Id") == "req-boom-9"
        body_500 = r_500.json()
        assert body_500["detail"] == "内部服务错误"
        assert body_500["error"] == {
            "code": "internal_error",
            "message": "内部服务错误",
            "request_id": "req-boom-9",
        }

        r_500_auto = client.get("/api/v1/_test_crash")
        assert r_500_auto.status_code == 500
        assert r_500_auto.headers.get("X-Request-Id", "").startswith("req_")
        assert r_500_auto.json()["error"]["request_id"] == r_500_auto.headers.get("X-Request-Id")

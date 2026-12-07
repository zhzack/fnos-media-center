"""Persistent background task manager for rescans, scraping, JAV organizing, and file transfers."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import sqlite3
import threading
import traceback
from typing import Any, Callable
import uuid

from spatial_album import migrations

logger = logging.getLogger("spatial_album.tasks")


class TaskCancelledError(RuntimeError):
    """Raised by background workers when cooperative cancellation is detected."""


class TaskStageError(RuntimeError):
    """Error carrying execution stage, machine-readable code, and retryability."""

    def __init__(
        self,
        stage: str,
        message: str = "",
        *,
        code: str = "stage_error",
        cause: Exception | None = None,
        retryable: bool = True,
    ) -> None:
        self.stage = stage
        self.code = code
        self.cause = cause
        self.retryable = retryable
        text = message or (str(cause) if cause is not None else stage)
        super().__init__(text)


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class TaskContext:
    """Handle passed into background workers to report progress and check cancellation."""

    def __init__(self, mgr: TaskManager, task_id: str, *, max_attempts: int = 1) -> None:
        self._mgr = mgr
        self.task_id = task_id
        self._attempt = 1
        self._max_attempts = max(1, int(max_attempts))

    @property
    def attempt(self) -> int:
        return self._attempt

    @property
    def max_attempts(self) -> int:
        return self._max_attempts

    def is_cancelled(self) -> bool:
        return self._mgr.is_cancelled(self.task_id)

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled():
            raise TaskCancelledError("任务已取消")

    def set_stage(self, stage: str, step: str | None = None, log: str | None = None) -> None:
        self.update(stage=stage, step=step, log=log)

    def update(
        self,
        *,
        processed: int | None = None,
        total: int | None = None,
        step: str | None = None,
        log: str | None = None,
        stage: str | None = None,
    ) -> None:
        self._mgr._update_progress(
            self.task_id,
            processed=processed,
            total=total,
            step=step,
            log=log,
            stage=stage,
        )

    def log(self, message: str) -> None:
        self._mgr._update_progress(self.task_id, log=message)


class TaskManager:
    """Thread-backed job runner storing progress and results in SQLite."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        self._cancel_flags: dict[str, threading.Event] = {}
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            migrations.apply(conn, "tasks")
            conn.execute(
                "UPDATE app_tasks SET status = 'cancelled', error_code = 'server_restarted', error_msg = '服务重启中断', updated_at = ?, finished_at = ? WHERE status = 'running'",
                (now, now),
            )

    def is_cancelled(self, task_id: str) -> bool:
        ev = self._cancel_flags.get(task_id)
        return ev.is_set() if ev else False

    def submit(
        self,
        kind: str,
        title: str,
        fn: Callable[[TaskContext], dict[str, Any] | None],
        *,
        total: int = 0,
        initial_step: str = "准备执行...",
        stage: str = "",
        max_attempts: int = 1,
        retry_backoff_sec: float = 0.0,
        idempotency_key: str = "",
    ) -> dict[str, Any]:
        max_tries = max(1, int(max_attempts))
        backoff = max(0.0, float(retry_backoff_sec))
        idem = (idempotency_key or "").strip()

        with self._lock:
            if idem:
                with self._connect() as conn:
                    existing = conn.execute(
                        "SELECT task_id FROM app_tasks WHERE idempotency_key = ? AND status = 'running' ORDER BY created_at DESC LIMIT 1",
                        (idem,),
                    ).fetchone()
                if existing:
                    found = self.get_task(existing["task_id"])
                    if found is not None:
                        return found

            task_id = f"tsk_{uuid.uuid4().hex[:10]}"
            now = _utc_now()
            ev = threading.Event()
            self._cancel_flags[task_id] = ev
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO app_tasks (
                        task_id, kind, title, status, progress_pct, current_step,
                        processed, total, result_json, logs_json, error_msg,
                        stage, error_code, attempts, max_attempts, idempotency_key,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, 'running', 0, ?, 0, ?, '{}', ?, '', ?, '', 1, ?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        kind,
                        title,
                        initial_step,
                        total,
                        json.dumps([f"[{now[11:19]}] {initial_step}"], ensure_ascii=False),
                        stage,
                        max_tries,
                        idem,
                        now,
                        now,
                    ),
                )
        logger.info("Task submitted: id=%s kind=%s title=%r total=%d max_attempts=%d", task_id, kind, title, total, max_tries)

        def _mark_cancelled(msg: str = "已取消") -> None:
            end_now = _utc_now()
            with self._lock, self._connect() as conn:
                row = conn.execute("SELECT processed, total, logs_json FROM app_tasks WHERE task_id = ?", (task_id,)).fetchone()
                logs = json.loads(row["logs_json"] or "[]") if row else []
                logs.append(f"[{end_now[11:19]}] {msg}")
                proc = int(row["processed"] or 0) if row else 0
                tot = int(row["total"] or 0) if row else 0
                pct = round(min(100.0, proc * 100.0 / tot), 1) if tot > 0 else 0.0
                conn.execute(
                    """
                    UPDATE app_tasks
                    SET status = 'cancelled', progress_pct = ?, current_step = ?,
                        error_code = 'cancelled', logs_json = ?, updated_at = ?, finished_at = ?
                    WHERE task_id = ?
                    """,
                    (pct, msg, json.dumps(logs[-80:], ensure_ascii=False), end_now, end_now, task_id),
                )

        def _mark_error(err_stage: str | None, err_code: str, err_text: str, tb_line: str) -> None:
            err_now = _utc_now()
            with self._lock, self._connect() as conn:
                row = conn.execute("SELECT stage, logs_json FROM app_tasks WHERE task_id = ?", (task_id,)).fetchone()
                logs = json.loads(row["logs_json"] or "[]") if row else []
                final_stage = err_stage if err_stage is not None else (row["stage"] if row else "")
                logs.append(f"[{err_now[11:19]}] 失败({final_stage or 'unknown'}): {tb_line}")
                conn.execute(
                    """
                    UPDATE app_tasks
                    SET status = 'error', stage = ?, error_code = ?, current_step = ?, error_msg = ?,
                        logs_json = ?, updated_at = ?, finished_at = ?
                    WHERE task_id = ?
                    """,
                    (final_stage, err_code, err_text, err_text, json.dumps(logs[-80:], ensure_ascii=False), err_now, err_now, task_id),
                )

        def runner() -> None:
            ctx = TaskContext(self, task_id, max_attempts=max_tries)
            try:
                for attempt in range(1, max_tries + 1):
                    ctx._attempt = attempt
                    if attempt > 1:
                        with self._lock, self._connect() as conn:
                            conn.execute(
                                "UPDATE app_tasks SET attempts = ?, updated_at = ? WHERE task_id = ?",
                                (attempt, _utc_now(), task_id),
                            )
                    if ev.is_set():
                        _mark_cancelled()
                        logger.info("Task cancelled before attempt=%d: id=%s kind=%s", attempt, task_id, kind)
                        return

                    try:
                        res = fn(ctx) or {}
                        end_now = _utc_now()
                        if ev.is_set():
                            _mark_cancelled()
                            logger.info("Task cancelled finished: id=%s kind=%s", task_id, kind)
                            return
                        logger.info("Task done finished: id=%s kind=%s attempts=%d", task_id, kind, attempt)
                        with self._lock, self._connect() as conn:
                            row = conn.execute("SELECT processed, total, logs_json FROM app_tasks WHERE task_id = ?", (task_id,)).fetchone()
                            logs = json.loads(row["logs_json"] or "[]") if row else []
                            logs.append(f"[{end_now[11:19]}] 执行完成")
                            proc = max(int(row["processed"] or 0), int(row["total"] or 0)) if (row["total"] or 0) > 0 else int(row["processed"] or 0)
                            tot = int(row["total"] or 0)
                            conn.execute(
                                """
                                UPDATE app_tasks
                                SET status = 'done', progress_pct = 100.0, current_step = '全部完成',
                                    processed = ?, error_code = '', result_json = ?, logs_json = ?,
                                    updated_at = ?, finished_at = ?
                                WHERE task_id = ?
                                """,
                                (
                                    proc,
                                    json.dumps(res, ensure_ascii=False),
                                    json.dumps(logs[-80:], ensure_ascii=False),
                                    end_now,
                                    end_now,
                                    task_id,
                                ),
                            )
                        return
                    except TaskCancelledError:
                        _mark_cancelled()
                        logger.info("Task cancelled by worker: id=%s kind=%s", task_id, kind)
                        return
                    except TaskStageError as exc:
                        can_retry = exc.retryable and attempt < max_tries and not ev.is_set()
                        if can_retry:
                            msg = f"[{exc.stage}] 失败（{exc}），等待第 {attempt + 1}/{max_tries} 次重试..."
                            logger.warning("Task stage retry scheduled: id=%s stage=%s attempt=%d/%d err=%s", task_id, exc.stage, attempt, max_tries, exc)
                            self._update_progress(task_id, stage=exc.stage, step=msg, log=msg)
                            delay = backoff * (2 ** (attempt - 1))
                            if delay > 0 and ev.wait(delay):
                                _mark_cancelled()
                                return
                            continue
                        tb = traceback.format_exc().splitlines()[-1]
                        logger.exception("Task failed at stage=%s: id=%s kind=%s title=%r", exc.stage, task_id, kind, title)
                        _mark_error(exc.stage, exc.code, str(exc), tb)
                        return
                    except Exception as exc:
                        can_retry = attempt < max_tries and not ev.is_set()
                        if can_retry:
                            msg = f"失败（{exc}），等待第 {attempt + 1}/{max_tries} 次重试..."
                            logger.warning("Task retry scheduled: id=%s attempt=%d/%d err=%s", task_id, attempt, max_tries, exc)
                            self._update_progress(task_id, step=msg, log=msg)
                            delay = backoff * (2 ** (attempt - 1))
                            if delay > 0 and ev.wait(delay):
                                _mark_cancelled()
                                return
                            continue
                        tb = traceback.format_exc().splitlines()[-1]
                        logger.exception("Task failed: id=%s kind=%s title=%r", task_id, kind, title)
                        _mark_error(None, type(exc).__name__.lower(), str(exc), tb)
                        return
            finally:
                self._cancel_flags.pop(task_id, None)

        threading.Thread(target=runner, daemon=True, name=f"task-{kind}").start()
        return self.get_task(task_id) or {"task_id": task_id, "kind": kind, "title": title, "status": "running"}

    def _update_progress(
        self,
        task_id: str,
        *,
        processed: int | None = None,
        total: int | None = None,
        step: str | None = None,
        log: str | None = None,
        stage: str | None = None,
    ) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT processed, total, current_step, stage, logs_json FROM app_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if not row:
                return
            cur_proc = int(row["processed"] or 0) if processed is None else processed
            cur_total = int(row["total"] or 0) if total is None else total
            cur_step = row["current_step"] if step is None else step
            cur_stage = row["stage"] if stage is None else stage
            logs = json.loads(row["logs_json"] or "[]")
            if log:
                logs.append(f"[{now[11:19]}] {log}")
                logs = logs[-80:]
            pct = round(min(99.5, cur_proc * 100.0 / cur_total), 1) if cur_total > 0 else 0.0
            conn.execute(
                """
                UPDATE app_tasks
                SET processed = ?, total = ?, progress_pct = ?, current_step = ?, stage = ?, logs_json = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (cur_proc, cur_total, pct, cur_step, cur_stage, json.dumps(logs, ensure_ascii=False), now, task_id),
            )

    def cancel_task(self, task_id: str) -> bool:
        ev = self._cancel_flags.get(task_id)
        if ev:
            ev.set()
            logger.info("Task cancellation requested: id=%s", task_id)
            self._update_progress(task_id, step="正在请求取消...", log="收到取消请求")
            return True
        return False

    def clear_finished(self) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM app_tasks WHERE status != 'running'")
            return cur.rowcount

    def _row_to_dict(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "task_id": r["task_id"],
            "kind": r["kind"],
            "title": r["title"],
            "status": r["status"],
            "progress_pct": float(r["progress_pct"] or 0),
            "current_step": r["current_step"],
            "processed": int(r["processed"] or 0),
            "total": int(r["total"] or 0),
            "result": json.loads(r["result_json"] or "{}"),
            "logs": json.loads(r["logs_json"] or "[]"),
            "error_msg": r["error_msg"],
            "stage": r["stage"] if "stage" in r.keys() else "",
            "error_code": r["error_code"] if "error_code" in r.keys() else "",
            "attempts": int(r["attempts"]) if "attempts" in r.keys() and r["attempts"] is not None else 1,
            "max_attempts": int(r["max_attempts"]) if "max_attempts" in r.keys() and r["max_attempts"] is not None else 1,
            "idempotency_key": r["idempotency_key"] if "idempotency_key" in r.keys() else "",
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
            "finished_at": r["finished_at"],
        }

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM app_tasks WHERE task_id = ?", (task_id,)).fetchone()
            return self._row_to_dict(row) if row else None

    def list_tasks(self, limit: int = 40) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM app_tasks ORDER BY created_at DESC LIMIT ?",
                (max(1, min(limit, 100)),),
            ).fetchall()
        items = [self._row_to_dict(r) for r in rows]
        running_count = sum(1 for x in items if x["status"] == "running")
        return {"running_count": running_count, "items": items}

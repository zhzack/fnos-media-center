"""Persistent background task manager for rescans, scraping, JAV organizing, and file transfers."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import threading
import traceback
from typing import Any, Callable
import uuid


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class TaskContext:
    """Handle passed into background workers to report progress and check cancellation."""

    def __init__(self, mgr: TaskManager, task_id: str) -> None:
        self._mgr = mgr
        self.task_id = task_id

    def is_cancelled(self) -> bool:
        return self._mgr.is_cancelled(self.task_id)

    def update(
        self,
        *,
        processed: int | None = None,
        total: int | None = None,
        step: str | None = None,
        log: str | None = None,
    ) -> None:
        self._mgr._update_progress(
            self.task_id,
            processed=processed,
            total=total,
            step=step,
            log=log,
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
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS app_tasks (
                    task_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    title TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'running',
                    progress_pct REAL NOT NULL DEFAULT 0,
                    current_step TEXT NOT NULL DEFAULT '',
                    processed INTEGER NOT NULL DEFAULT 0,
                    total INTEGER NOT NULL DEFAULT 0,
                    result_json TEXT NOT NULL DEFAULT '{}',
                    logs_json TEXT NOT NULL DEFAULT '[]',
                    error_msg TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    finished_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_tasks_created ON app_tasks(created_at DESC);
                """
            )
            conn.execute(
                "UPDATE app_tasks SET status = 'cancelled', error_msg = '服务重启中断', updated_at = ?, finished_at = ? WHERE status = 'running'",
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
    ) -> dict[str, Any]:
        task_id = f"tsk_{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        ev = threading.Event()
        with self._lock:
            self._cancel_flags[task_id] = ev
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO app_tasks (
                        task_id, kind, title, status, progress_pct, current_step,
                        processed, total, result_json, logs_json, error_msg, created_at, updated_at
                    ) VALUES (?, ?, ?, 'running', 0, ?, 0, ?, '{}', ?, '', ?, ?)
                    """,
                    (task_id, kind, title, initial_step, total, json.dumps([f"[{now[11:19]}] {initial_step}"], ensure_ascii=False), now, now),
                )

        def runner() -> None:
            ctx = TaskContext(self, task_id)
            try:
                res = fn(ctx) or {}
                end_now = _utc_now()
                final_status = "cancelled" if ev.is_set() else "done"
                with self._lock, self._connect() as conn:
                    row = conn.execute("SELECT processed, total, logs_json FROM app_tasks WHERE task_id = ?", (task_id,)).fetchone()
                    logs = json.loads(row["logs_json"] or "[]") if row else []
                    logs.append(f"[{end_now[11:19]}] {'已取消' if final_status == 'cancelled' else '执行完成'}")
                    proc = max(int(row["processed"] or 0), int(row["total"] or 0)) if final_status == "done" and (row["total"] or 0) > 0 else int(row["processed"] or 0)
                    tot = int(row["total"] or 0)
                    pct = 100.0 if final_status == "done" else (round(min(100.0, proc * 100.0 / tot), 1) if tot > 0 else 0.0)
                    conn.execute(
                        """
                        UPDATE app_tasks
                        SET status = ?, progress_pct = ?, current_step = ?, processed = ?,
                            result_json = ?, logs_json = ?, updated_at = ?, finished_at = ?
                        WHERE task_id = ?
                        """,
                        (
                            final_status,
                            pct,
                            "已取消" if final_status == "cancelled" else "全部完成",
                            proc,
                            json.dumps(res, ensure_ascii=False),
                            json.dumps(logs[-80:], ensure_ascii=False),
                            end_now,
                            end_now,
                            task_id,
                        ),
                    )
            except Exception as exc:
                err_now = _utc_now()
                tb = traceback.format_exc().splitlines()[-1]
                with self._lock, self._connect() as conn:
                    row = conn.execute("SELECT logs_json FROM app_tasks WHERE task_id = ?", (task_id,)).fetchone()
                    logs = json.loads(row["logs_json"] or "[]") if row else []
                    logs.append(f"[{err_now[11:19]}] 失败: {tb}")
                    conn.execute(
                        """
                        UPDATE app_tasks
                        SET status = 'error', current_step = ?, error_msg = ?,
                            logs_json = ?, updated_at = ?, finished_at = ?
                        WHERE task_id = ?
                        """,
                        (str(exc), str(exc), json.dumps(logs[-80:], ensure_ascii=False), err_now, err_now, task_id),
                    )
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
    ) -> None:
        now = _utc_now()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT processed, total, current_step, logs_json FROM app_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if not row:
                return
            cur_proc = int(row["processed"] or 0) if processed is None else processed
            cur_total = int(row["total"] or 0) if total is None else total
            cur_step = row["current_step"] if step is None else step
            logs = json.loads(row["logs_json"] or "[]")
            if log:
                logs.append(f"[{now[11:19]}] {log}")
                logs = logs[-80:]
            pct = round(min(99.5, cur_proc * 100.0 / cur_total), 1) if cur_total > 0 else 0.0
            conn.execute(
                """
                UPDATE app_tasks
                SET processed = ?, total = ?, progress_pct = ?, current_step = ?, logs_json = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (cur_proc, cur_total, pct, cur_step, json.dumps(logs, ensure_ascii=False), now, task_id),
            )

    def cancel_task(self, task_id: str) -> bool:
        ev = self._cancel_flags.get(task_id)
        if ev:
            ev.set()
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

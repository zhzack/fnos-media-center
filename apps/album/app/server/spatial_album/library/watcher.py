"""收件箱轮询：只处理"已经传完"的新文件，默认关闭（`enabled: true` 才启动）。

存量修正（reconcile）**不会**在这里被触发——存量改动必须人工点「计划 → 执行」。
"""

from __future__ import annotations

import logging
from pathlib import Path
import threading
import time
from typing import Any

from .apply import apply_plan
from .hooks import build_scrape_fn, build_search_fn, existing_series_index, jav_code_index
from .model import load_config, save_config
from .planner import plan_inbox

logger = logging.getLogger("spatial_album.library.watcher")


class InboxWatcher:
    def __init__(self, store: Any, movie_store: Any) -> None:
        self.store = store
        self.movie_store = movie_store
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_run = 0.0
        self.last_report: dict[str, Any] = {}

    def start(self) -> threading.Thread | None:
        cfg = load_config(self.store.data_dir)
        if not cfg.get("enabled"):
            return None
        with self._lock:
            if self._thread and self._thread.is_alive():
                return self._thread
            self._thread = threading.Thread(target=self._loop, name="library-inbox", daemon=True)
            self._thread.start()
            logger.info("library inbox watcher started (interval=%ss)", cfg.get("interval_seconds"))
            return self._thread

    def _loop(self) -> None:
        while True:
            cfg = load_config(self.store.data_dir)
            interval = max(30, int(cfg.get("interval_seconds") or 300))
            try:
                if cfg.get("enabled"):
                    self.tick()
            except Exception:  # noqa: BLE001 - 后台线程不能死
                logger.exception("library inbox tick failed")
            time.sleep(interval)

    def tick(self) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            return {"skipped": "上一次还在跑"}
        try:
            cfg = load_config(self.store.data_dir)
            libraries = [lib for lib in self._libraries()]
            roots = {str(lib.get("library_id")): str(lib.get("root_path") or "") for lib in libraries}
            plan = plan_inbox(
                cfg,
                library_roots=roots,
                libraries=libraries,
                code_index=jav_code_index(self.movie_store),
                series_index=existing_series_index(self.movie_store),
                search_fn=build_search_fn(self.store),
            )
            pending = sum(1 for a in plan.actions if a.op in ("move", "ingest"))
            holds = sum(1 for a in plan.actions if a.op == "hold")
            report: dict[str, Any] = {"plan_id": plan.plan_id, "move": pending, "hold": holds}
            if pending:
                report["apply"] = apply_plan(
                    plan,
                    db_path=getattr(self.movie_store, "db_path", None),
                    backup_dir=cfg.get("backup_dir"),
                    quarantine_dir=cfg.get("quarantine_dir"),
                    rescan_fn=lambda lib: self.movie_store.rescan(
                        None if any(a.op == "ingest" or a.series for a in plan.actions) else lib
                    ),
                    scrape_fn=build_scrape_fn(self.store),
                )
            if pending or holds:
                stamp = time.strftime("%Y-%m-%dT%H:%M:%S%z")
                save_config(self.store.data_dir, {**cfg, "last_inbox_run_at": stamp})
            self.last_report = report
            logger.info("library inbox tick: %s", report)
            return report
        finally:
            self._lock.release()

    def _libraries(self) -> list[dict[str, Any]]:
        try:
            return self.movie_store.list_libraries()
        except Exception:  # noqa: BLE001
            return []

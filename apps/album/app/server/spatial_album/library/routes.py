"""`/api/v1/library/*`：目录整理的分步 HTTP 入口（审计 / 计划 / 执行 / 校验 / 刮削 / 配置）。"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Callable

from fastapi import Body, FastAPI, HTTPException

from .apply import apply_plan
from .hooks import build_scrape_fn, build_search_fn, existing_series_index, jav_code_index
from .maintenance import (
    backup_database,
    health_check_library,
    list_backups,
    list_quarantine,
    list_recent_plans,
    purge_quarantine,
    quarantine_movie_card,
    restore_quarantine,
    rollback_plan,
)
from .model import Plan, load_config, plans_dir, save_config
from .movie_planner import plan_media_reconcile
from .naming import parse_jav
from .planner import plan_inbox, plan_jav_reconcile
from .scrape import scrape_missing
from .verify import audit_library, repair_watch_paths, verify_library

logger = logging.getLogger("spatial_album.library.routes")


def _libraries(movie_store: Any) -> list[dict[str, Any]]:
    try:
        return movie_store.list_libraries()
    except Exception:  # noqa: BLE001
        return []


def _root_of(movie_store: Any, library_id: str) -> str:
    for lib in _libraries(movie_store):
        if str(lib.get("library_id")) == library_id:
            return str(lib.get("root_path") or "")
    return ""


def _store_plan(data_dir: Path, plan: Plan) -> Path:
    folder = plans_dir(data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{plan.plan_id}.json"
    path.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def _load_plan(data_dir: Path, plan_id: str) -> Plan:
    path = plans_dir(data_dir) / f"{plan_id}.json"
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"计划不存在：{plan_id}")
    return Plan.from_dict(json.loads(path.read_text(encoding="utf-8")))


def _make_rescan(plan: Plan, movie_store: Any):
    """inbox 可能同时往 JAV/电影/剧集/番剧库追加卡片，重扫范围要覆盖所有目标库。"""
    if plan.mode != "inbox":
        return lambda lib: movie_store.rescan(lib)
    if any(a.op == "ingest" or a.series for a in plan.actions):
        return lambda lib: movie_store.rescan(None)
    return lambda lib: movie_store.rescan(lib)


def register_library_routes(
    app: FastAPI,
    store: Any,
    movie_store: Any,
    *,
    hide_jav: Callable[[], bool] | None = None,
    watcher: Any = None,
) -> None:
    data_dir = Path(store.data_dir)

    def _is_hide_jav() -> bool:
        return bool(hide_jav()) if callable(hide_jav) else False

    def _jav_lib_ids() -> set[str]:
        return {
            str(lib.get("library_id"))
            for lib in _libraries(movie_store)
            if str(lib.get("category") or "").lower() == "jav"
        }

    def _jav_roots() -> list[str]:
        return [
            str(lib.get("root_path") or "")
            for lib in _libraries(movie_store)
            if str(lib.get("category") or "").lower() == "jav" and lib.get("root_path")
        ]

    def _guard_lib(library_id: str) -> None:
        if _is_hide_jav() and library_id and library_id in _jav_lib_ids():
            raise HTTPException(status_code=404, detail="媒体库不存在")

    @app.get("/api/v1/library/status")
    def library_status() -> dict[str, Any]:
        cfg = load_config(data_dir)
        libs = _libraries(movie_store)
        plans = list_recent_plans(cfg.get("backup_dir") or (data_dir / "library_backup"))
        if _is_hide_jav():
            jav_ids = _jav_lib_ids()
            libs = [lib for lib in libs if str(lib.get("library_id")) not in jav_ids]
            plans = [p for p in plans if str(p.get("library_id") or "") not in jav_ids]
        return {
            "config": cfg,
            "libraries": libs,
            "quarantine_bytes": _dir_bytes(cfg.get("quarantine_dir")),
            "backups": list_backups(cfg.get("backup_dir") or (data_dir / "library_backup")),
            "recent_plans": plans,
        }

    @app.put("/api/v1/library/config")
    def library_config_update(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        saved = save_config(data_dir, payload or {})
        if saved.get("enabled") and watcher is not None:
            watcher.start()
        return {"config": saved}

    @app.post("/api/v1/library/audit")
    def library_audit(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        library_id = str((payload or {}).get("library_id") or "")
        _guard_lib(library_id)
        root = _root_of(movie_store, library_id) or str((payload or {}).get("root") or "")
        if not root:
            raise HTTPException(status_code=400, detail="缺少 library_id 或 root")
        cfg = load_config(data_dir)
        report = audit_library(root, ad_max_bytes=int(cfg.get("ad_max_bytes") or 300 * 1024 * 1024))
        report["library_id"] = library_id
        return report

    @app.post("/api/v1/library/plan")
    def library_plan(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        payload = payload or {}
        mode = str(payload.get("mode") or "reconcile")
        cfg = load_config(data_dir)
        libraries = _libraries(movie_store)
        if mode == "inbox":
            roots = {str(lib.get("library_id")): str(lib.get("root_path") or "") for lib in libraries}
            plan = plan_inbox(
                cfg,
                library_roots=roots,
                libraries=libraries,
                code_index=jav_code_index(movie_store),
                series_index=existing_series_index(movie_store),
                search_fn=build_search_fn(store),
            )
            plan.library_id = str(payload.get("library_id") or cfg.get("default_jav_library_id") or "")
        else:
            library_id = str(payload.get("library_id") or cfg.get("default_jav_library_id") or "")
            _guard_lib(library_id)
            root = _root_of(movie_store, library_id) or str(payload.get("root") or "")
            if not root:
                raise HTTPException(status_code=400, detail="缺少 library_id 或 root")
            lib_cat = next(
                (str(lib.get("category") or "").lower() for lib in libraries if str(lib.get("library_id")) == library_id),
                "jav",
            )
            if lib_cat == "jav":
                plan = plan_jav_reconcile(root, library_id=library_id, cfg=cfg)
            else:
                plan = plan_media_reconcile(root, library_id=library_id, category=lib_cat, cfg=cfg)
        _store_plan(data_dir, plan)
        return plan.to_dict()

    @app.get("/api/v1/library/plans/{plan_id}")
    def library_plan_get(plan_id: str) -> dict[str, Any]:
        plan = _load_plan(data_dir, plan_id)
        _guard_lib(plan.library_id)
        return plan.to_dict()

    @app.post("/api/v1/library/apply")
    def library_apply(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        payload = payload or {}
        plan_id = str(payload.get("plan_id") or "")
        if not plan_id:
            raise HTTPException(status_code=400, detail="缺少 plan_id；先调用 /plan 生成计划")
        plan = _load_plan(data_dir, plan_id)
        _guard_lib(plan.library_id)
        cfg = load_config(data_dir)

        def _execute(progress_cb=None) -> dict[str, Any]:
            rep = apply_plan(
                plan,
                db_path=getattr(movie_store, "db_path", None),
                backup_dir=cfg.get("backup_dir"),
                quarantine_dir=cfg.get("quarantine_dir"),
                prune_under=plan.root if plan.mode == "reconcile" else None,
                rescan_fn=_make_rescan(plan, movie_store),
                scrape_fn=build_scrape_fn(store) if plan.mode == "inbox" else None,
                progress_cb=progress_cb,
            )
            stamp_key = "last_reconcile_at" if plan.mode == "reconcile" else "last_inbox_run_at"
            saved = save_config(data_dir, {**cfg, stamp_key: rep.get("finished_at")})
            rep["config"] = saved
            return rep

        task_mgr = getattr(app.state, "task_mgr", None)
        if bool(payload.get("async_mode")) and task_mgr is not None:
            task = task_mgr.submit(
                kind="library_apply",
                title=f"目录整理执行 ({plan.plan_id})",
                fn=lambda ctx: _execute(
                    progress_cb=lambda done, tot, step: ctx.update(processed=done, total=tot, step=step)
                ),
                total=len(plan.actions),
                initial_step="准备执行整理计划…",
                stage="apply",
                idempotency_key=f"library_apply:{plan.plan_id}",
            )
            return {"async": True, "task": task}
        return _execute()

    @app.post("/api/v1/library/verify")
    def library_verify(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        payload = payload or {}
        library_id = str(payload.get("library_id") or "")
        _guard_lib(library_id)
        root = _root_of(movie_store, library_id) or str(payload.get("root") or "")
        if not root:
            raise HTTPException(status_code=400, detail="缺少 library_id 或 root")
        return verify_library(getattr(movie_store, "db_path", None), library_id, root)

    @app.post("/api/v1/library/repair-watch")
    def library_repair_watch(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        library_id = str((payload or {}).get("library_id") or "")
        _guard_lib(library_id)
        return repair_watch_paths(getattr(movie_store, "db_path", None), library_id)

    @app.post("/api/v1/library/scrape")
    def library_scrape(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        payload = payload or {}
        library_id = str(payload.get("library_id") or "")
        if not library_id:
            raise HTTPException(status_code=400, detail="缺少 library_id")
        _guard_lib(library_id)
        limit = int(payload.get("limit") or 40)
        task_mgr = getattr(app.state, "task_mgr", None)
        if bool(payload.get("async_mode")) and task_mgr is not None:
            task = task_mgr.submit(
                kind="library_scrape",
                title=f"媒体库补刮削 ({library_id})",
                fn=lambda ctx: scrape_missing(movie_store, library_id, limit=limit),
                total=limit,
                initial_step="正在检索缺失海报与 NFO…",
                stage="scrape",
                idempotency_key=f"library_scrape:{library_id}",
            )
            return {"async": True, "task": task}
        return scrape_missing(movie_store, library_id, limit=limit)

    @app.post("/api/v1/library/health")
    def library_health(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        library_id = str((payload or {}).get("library_id") or "") or None
        if library_id:
            _guard_lib(library_id)
        return health_check_library(
            getattr(movie_store, "db_path", None),
            library_id=library_id,
            exclude_jav=_is_hide_jav(),
        )

    @app.post("/api/v1/library/backup")
    def library_backup() -> dict[str, Any]:
        cfg = load_config(data_dir)
        bdir = cfg.get("backup_dir") or str(data_dir / "library_backup")
        try:
            item = backup_database(getattr(movie_store, "db_path", None), bdir)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"backup": item, "backups": list_backups(bdir)}

    @app.post("/api/v1/library/rollback")
    def library_rollback(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        plan_id = str((payload or {}).get("plan_id") or "").strip()
        if not plan_id:
            raise HTTPException(status_code=400, detail="缺少 plan_id")
        cfg = load_config(data_dir)
        bdir = cfg.get("backup_dir") or str(data_dir / "library_backup")
        qdir = cfg.get("quarantine_dir") or str(data_dir / "library_quarantine")
        try:
            res = rollback_plan(
                plan_id,
                backup_dir=bdir,
                quarantine_dir=qdir,
                db_path=getattr(movie_store, "db_path", None),
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return res

    @app.get("/api/v1/library/quarantine")
    def library_quarantine_list() -> dict[str, Any]:
        cfg = load_config(data_dir)
        qdir = cfg.get("quarantine_dir") or str(data_dir / "library_quarantine")
        bdir = cfg.get("backup_dir") or str(data_dir / "library_backup")
        data = list_quarantine(qdir, backup_dir=bdir)
        if _is_hide_jav():
            jroots = _jav_roots()
            items = [
                it
                for it in data.get("items") or []
                if not any(str(it.get("original_path") or "").startswith(jr) for jr in jroots)
                and parse_jav(str(it.get("name") or "")) is None
            ]
            data = {
                "total_bytes": sum(int(it.get("size") or 0) for it in items),
                "count": len(items),
                "items": items,
            }
        return data

    @app.post("/api/v1/library/quarantine/restore")
    def library_quarantine_restore(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        payload = payload or {}
        rel_path = str(payload.get("rel_path") or "").strip()
        if not rel_path:
            raise HTTPException(status_code=400, detail="缺少 rel_path")
        cfg = load_config(data_dir)
        qdir = cfg.get("quarantine_dir") or str(data_dir / "library_quarantine")
        bdir = cfg.get("backup_dir") or str(data_dir / "library_backup")
        try:
            res = restore_quarantine(
                qdir,
                rel_path,
                backup_dir=bdir,
                db_path=getattr(movie_store, "db_path", None),
                target_path=str(payload.get("target_path") or "").strip(),
            )
        except (FileNotFoundError, FileExistsError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            movie_store.rescan(None)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Post-restore rescan failed: %s", exc)
        return res

    @app.post("/api/v1/library/quarantine/purge")
    def library_quarantine_purge(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        payload = payload or {}
        cfg = load_config(data_dir)
        qdir = cfg.get("quarantine_dir") or str(data_dir / "library_quarantine")
        try:
            return purge_quarantine(
                qdir,
                rel_paths=payload.get("rel_paths") or [],
                purge_all=bool(payload.get("purge_all")),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/library/quarantine-card")
    def library_quarantine_card(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        movie_id = int((payload or {}).get("movie_id") or 0)
        if movie_id <= 0:
            raise HTTPException(status_code=400, detail="缺少有效 movie_id")
        cfg = load_config(data_dir)
        qdir = cfg.get("quarantine_dir") or str(data_dir / "library_quarantine")
        bdir = cfg.get("backup_dir") or str(data_dir / "library_backup")
        try:
            return quarantine_movie_card(
                getattr(movie_store, "db_path", None),
                movie_id,
                quarantine_dir=qdir,
                backup_dir=bdir,
                exclude_jav=_is_hide_jav(),
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


def _dir_bytes(path: Any) -> int:
    total = 0
    target = Path(str(path or ""))
    if not target.is_dir():
        return 0
    for item in target.rglob("*"):
        try:
            if item.is_file():
                total += item.stat().st_size
        except OSError:
            continue
    return total

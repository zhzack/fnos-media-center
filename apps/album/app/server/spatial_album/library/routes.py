"""`/api/v1/library/*`：目录整理的分步 HTTP 入口（审计 / 计划 / 执行 / 校验 / 刮削 / 配置）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, HTTPException

from .apply import apply_plan
from .hooks import build_scrape_fn, build_search_fn, existing_series_index, jav_code_index
from .model import Plan, load_config, plans_dir, save_config
from .planner import plan_inbox, plan_jav_reconcile
from .scrape import scrape_missing
from .verify import audit_library, repair_watch_paths, verify_library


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


def register_library_routes(app: FastAPI, store: Any, movie_store: Any) -> None:
    data_dir = Path(store.data_dir)

    @app.get("/api/v1/library/status")
    def library_status() -> dict[str, Any]:
        cfg = load_config(data_dir)
        return {
            "config": cfg,
            "libraries": _libraries(movie_store),
            "quarantine_bytes": _dir_bytes(cfg.get("quarantine_dir")),
        }

    @app.put("/api/v1/library/config")
    def library_config_update(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        return {"config": save_config(data_dir, payload or {})}

    @app.post("/api/v1/library/audit")
    def library_audit(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        library_id = str((payload or {}).get("library_id") or "")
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
            root = _root_of(movie_store, library_id) or str(payload.get("root") or "")
            if not root:
                raise HTTPException(status_code=400, detail="缺少 library_id 或 root")
            plan = plan_jav_reconcile(root, library_id=library_id, cfg=cfg)
        _store_plan(data_dir, plan)
        return plan.to_dict()

    @app.get("/api/v1/library/plans/{plan_id}")
    def library_plan_get(plan_id: str) -> dict[str, Any]:
        return _load_plan(data_dir, plan_id).to_dict()

    @app.post("/api/v1/library/apply")
    def library_apply(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        payload = payload or {}
        plan_id = str(payload.get("plan_id") or "")
        if not plan_id:
            raise HTTPException(status_code=400, detail="缺少 plan_id；先调用 /plan 生成计划")
        plan = _load_plan(data_dir, plan_id)
        cfg = load_config(data_dir)
        report = apply_plan(
            plan,
            db_path=getattr(movie_store, "db_path", None),
            backup_dir=cfg.get("backup_dir"),
            quarantine_dir=cfg.get("quarantine_dir"),
            prune_under=plan.root if plan.mode == "reconcile" else None,
            rescan_fn=_make_rescan(plan, movie_store),
            scrape_fn=build_scrape_fn(store) if plan.mode == "inbox" else None,
        )
        stamp_key = "last_reconcile_at" if plan.mode == "reconcile" else "last_inbox_run_at"
        saved = save_config(data_dir, {**cfg, stamp_key: report.get("finished_at")})
        report["config"] = saved
        return report

    @app.post("/api/v1/library/verify")
    def library_verify(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        payload = payload or {}
        library_id = str(payload.get("library_id") or "")
        root = _root_of(movie_store, library_id) or str(payload.get("root") or "")
        if not root:
            raise HTTPException(status_code=400, detail="缺少 library_id 或 root")
        return verify_library(getattr(movie_store, "db_path", None), library_id, root)

    @app.post("/api/v1/library/repair-watch")
    def library_repair_watch(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        return repair_watch_paths(getattr(movie_store, "db_path", None), str((payload or {}).get("library_id") or ""))

    @app.post("/api/v1/library/scrape")
    def library_scrape(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
        payload = payload or {}
        library_id = str(payload.get("library_id") or "")
        if not library_id:
            raise HTTPException(status_code=400, detail="缺少 library_id")
        return scrape_missing(movie_store, library_id, limit=int(payload.get("limit") or 40))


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

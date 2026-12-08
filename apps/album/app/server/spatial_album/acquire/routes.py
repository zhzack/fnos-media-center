"""FastAPI routes for the built-in `/api/v1/acquire/*` acquisition & media tools domain."""

from __future__ import annotations

import json
from typing import Any, Callable

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from spatial_album.acquire.service import AcquireService


async def _lenient_json_body(request: Request) -> dict[str, Any]:
    """Parse JSON body leniently (empty or invalid JSON becomes `{}`), preserving 8090 client compatibility."""
    raw = await request.body()
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def register_acquire_routes(
    app: FastAPI,
    *,
    acquire_svc: AcquireService,
    hide_jav: Callable[[], bool],
) -> None:
    """Mount `/api/v1/acquire/*` endpoints onto `app` (matching legacy 8090 `/api/*` JSON contracts)."""

    @app.get("/api/v1/acquire/health")
    def acquire_health() -> dict[str, Any]:
        return {"status": "ok", "service": "spatial-album-acquire", "mode": "inproc"}

    @app.get("/api/v1/acquire/paths")
    def acquire_paths() -> dict[str, Any]:
        return acquire_svc.get_paths(exclude_jav=hide_jav())

    @app.get("/api/v1/acquire/tasks")
    def acquire_tasks() -> dict[str, Any]:
        return acquire_svc.get_aria2_tasks()

    @app.get("/api/v1/acquire/qb_tasks")
    def acquire_qb_tasks() -> dict[str, Any]:
        return acquire_svc.get_qb_tasks(exclude_jav=hide_jav())

    @app.get("/api/v1/acquire/history")
    def acquire_history() -> dict[str, Any]:
        return acquire_svc.get_history(exclude_jav=hide_jav())

    @app.get("/api/v1/acquire/history/magnets")
    def acquire_history_magnets() -> dict[str, Any]:
        return acquire_svc.get_history_magnets(exclude_jav=hide_jav())

    @app.get("/api/v1/acquire/organize_tasks")
    def acquire_organize_tasks() -> dict[str, Any]:
        return acquire_svc.get_organize_tasks(exclude_jav=hide_jav())

    @app.get("/api/v1/acquire/organize_tasks/logs")
    def acquire_organize_logs(task_id: str = "") -> JSONResponse:
        body, status = acquire_svc.get_organize_task_logs(task_id)
        return JSONResponse(body, status_code=status)

    @app.get("/api/v1/acquire/config")
    def acquire_config_get() -> dict[str, Any]:
        return acquire_svc.get_config()

    @app.get("/api/v1/acquire/routing")
    def acquire_routing() -> dict[str, Any]:
        return acquire_svc.get_routing(exclude_jav=hide_jav())

    @app.post("/api/v1/acquire/search")
    def acquire_search(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.search(payload, exclude_jav=hide_jav())

    @app.post("/api/v1/acquire/verify_trackers")
    def acquire_verify_trackers(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.verify_trackers(payload)

    @app.post("/api/v1/acquire/download")
    def acquire_download(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.download(payload, exclude_jav=hide_jav())

    @app.post("/api/v1/acquire/qb_push")
    def acquire_qb_push(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.qb_push(payload, exclude_jav=hide_jav())

    @app.post("/api/v1/acquire/history/archive")
    def acquire_history_archive(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.history_archive(payload, exclude_jav=hide_jav())

    @app.post("/api/v1/acquire/task_action")
    def acquire_task_action(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.task_action(str(payload.get("action", "")), str(payload.get("gid", "")))

    @app.post("/api/v1/acquire/qb_action")
    def acquire_qb_action(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.qb_task_action(
            str(payload.get("action", "")),
            str(payload.get("hash", "")),
            delete_files=bool(payload.get("delete_files", False)),
        )

    @app.post("/api/v1/acquire/refresh_feiniu")
    def acquire_refresh_feiniu(_payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.refresh_feiniu()

    @app.post("/api/v1/acquire/organize_and_scrape")
    def acquire_organize(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.organize_and_scrape(payload, exclude_jav=hide_jav())

    @app.post("/api/v1/acquire/cron_organize")
    def acquire_cron_organize(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.cron_organize(payload, exclude_jav=hide_jav())

    @app.post("/api/v1/acquire/clean_junk")
    def acquire_clean_junk(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.clean_junk(payload)

    @app.post("/api/v1/acquire/compare_videos/scan")
    def acquire_compare_scan(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.compare_videos_scan(payload, exclude_jav=hide_jav())

    @app.post("/api/v1/acquire/compare_videos/delete")
    def acquire_compare_delete(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.compare_videos_delete(payload)

    @app.post("/api/v1/acquire/config")
    def acquire_config_post(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.save_config(payload)

    @app.post("/api/v1/acquire/config/test")
    def acquire_config_test(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.test_config(payload)

    @app.post("/api/v1/acquire/parse_codes")
    def acquire_parse_codes(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        return acquire_svc.parse_codes(payload, exclude_jav=hide_jav())

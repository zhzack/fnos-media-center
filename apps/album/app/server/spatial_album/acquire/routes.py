"""FastAPI routes for the built-in `/api/v1/acquire/*` acquisition & media tools domain."""

from __future__ import annotations

import json
from typing import Any, Callable

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
import requests

from media_asset import iter_live_remux_url
from spatial_album.acquire.online_routes import register_online_routes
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

    @app.get("/api/v1/acquire/torrserver/status")
    def torrserver_status() -> dict[str, Any]:
        return acquire_svc.get_torrserver_status()

    @app.post("/api/v1/acquire/torrserver/prepare")
    def torrserver_prepare(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        try:
            return acquire_svc.torrserver_prepare(payload, exclude_jav=hide_jav())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/v1/acquire/torrserver/info")
    def torrserver_info(hash: str = Query(...)) -> dict[str, Any]:
        try:
            return acquire_svc.torrserver_info(hash)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/v1/acquire/torrserver/drop")
    def torrserver_drop(payload: dict[str, Any] = Depends(_lenient_json_body)) -> dict[str, Any]:
        try:
            return acquire_svc.torrserver_drop(str(payload.get("hash") or ""))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/acquire/torrserver/stream")
    def torrserver_stream(
        request: Request,
        hash: str = Query(...),
        index: int = Query(default=1, ge=1),
        remux: bool = Query(default=False),
        transcode_video: bool = Query(default=False),
        audio: int = Query(default=0, ge=0),
        start: float = Query(default=0.0, ge=0.0),
    ) -> StreamingResponse:
        try:
            upstream_url = acquire_svc.torrserver_stream_url(hash, index)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if remux or transcode_video or audio > 0 or start > 0.5:
            try:
                return StreamingResponse(
                    iter_live_remux_url(
                        upstream_url,
                        audio_index=audio,
                        start_sec=start,
                        transcode_video=transcode_video,
                    ),
                    media_type="video/mp4",
                    headers={"Cache-Control": "no-store"},
                )
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc

        req_headers = {}
        if request.headers.get("range"):
            req_headers["Range"] = request.headers["range"]
        try:
            upstream = requests.get(
                upstream_url,
                headers=req_headers,
                stream=True,
                proxies={"http": None, "https": None},
                timeout=(10, None),
            )
        except requests.RequestException as exc:
            raise HTTPException(status_code=502, detail=f"连接 TorrServer 流失败: {exc}") from exc

        if upstream.status_code >= 400:
            upstream.close()
            raise HTTPException(status_code=upstream.status_code, detail="TorrServer 媒体流暂不可用")

        fwd_headers: dict[str, str] = {"Cache-Control": "no-store", "Accept-Ranges": "bytes"}
        for hdr in ("Content-Length", "Content-Range"):
            if upstream.headers.get(hdr):
                fwd_headers[hdr] = upstream.headers[hdr]
        media_type = upstream.headers.get("Content-Type") or "video/mp4"

        def _iter_upstream():
            try:
                for chunk in upstream.iter_content(chunk_size=65536):
                    if chunk:
                        yield chunk
            finally:
                upstream.close()

        return StreamingResponse(_iter_upstream(), status_code=upstream.status_code, media_type=media_type, headers=fwd_headers)

    register_online_routes(app, acquire_svc=acquire_svc)

"""Platform settings & background task queue HTTP routes."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Query, Request


def register_platform_routes(
    app: FastAPI,
    *,
    store: Any,
    task_mgr: Any,
    hide_jav: Callable[[], bool],
    configure_scraper_fn: Callable[..., Any],
) -> None:
    """Register `/api/v1/settings` and `/api/v1/tasks*` routes."""

    @app.get("/api/v1/settings")
    def get_app_settings() -> dict[str, Any]:
        return {"settings": store.get_settings()}

    @app.put("/api/v1/settings")
    async def update_app_settings(request: Request) -> dict[str, Any]:
        payload = await request.json()
        updated = store.update_settings(payload if isinstance(payload, dict) else {})
        configure_scraper_fn(
            http_proxy=updated.get("http_proxy"),
            tmdb_api_key=updated.get("tmdb_api_key"),
            javinfo_api_key=updated.get("javinfo_api_key"),
            hide_jav=bool(updated.get("hide_jav", False)),
        )
        return {"ok": True, "settings": updated}

    @app.get("/api/v1/tasks")
    def list_background_tasks(limit: int = Query(default=40, ge=1, le=100)) -> dict[str, Any]:
        res = task_mgr.list_tasks(limit=limit)
        if hide_jav():
            items = [t for t in res.get("items", []) if t.get("kind") != "jav_organize"]
            res = {
                **res,
                "items": items,
                "running_count": sum(1 for t in items if t.get("status") == "running"),
            }
        return res

    @app.get("/api/v1/tasks/{task_id}")
    def get_background_task(task_id: str) -> dict[str, Any]:
        task = task_mgr.get_task(task_id)
        if not task or (hide_jav() and task.get("kind") == "jav_organize"):
            raise HTTPException(status_code=404, detail="任务不存在")
        return {"task": task}

    @app.post("/api/v1/tasks/{task_id}/cancel")
    def cancel_background_task(task_id: str) -> dict[str, Any]:
        ok = task_mgr.cancel_task(task_id)
        if not ok:
            raise HTTPException(status_code=404, detail="任务不存在或已结束")
        return {"ok": True}

    @app.delete("/api/v1/tasks")
    def clear_finished_tasks() -> dict[str, Any]:
        return {"cleared": task_mgr.clear_finished()}

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""8090 影视中枢的 FastAPI 应用（M6：从 ThreadingHTTPServer 迁过来）。

为什么要迁：原来的 606 行 `web_app.py` 一个 `BaseHTTPRequestHandler` 里同时做
路由、JSON 序列化、CORS、业务调用，端点无法单测、无法生成接口说明，也和
8810/8765 两个 FastAPI 服务是两套写法。现在分三层：

    web_app.py      入口（保持 `python3 web_app.py --port 8090` 不变，systemd 不用改）
    web_api.py      FastAPI 路由 + CORS + 404 形状（本文件）
    web_handlers.py 业务逻辑（纯函数，可单测）

**对外契约刻意保持不变**，前端 `web/index.html` 一行都不用改：

- 同一个路径集合，同样的 JSON 字段；
- 业务失败仍是 HTTP 200 + `{"success": false, "error": ...}`（前端按 success 判断）；
- 未知路径仍是 `{"error": "Not Found"}`；
- `Access-Control-Allow-Origin: *`；
- 请求体不是合法 JSON 时按 `{}` 处理，而不是 422——旧实现就是这么宽松的。

`/docs`、`/openapi.json` 显式关掉：旧服务上没有这两个路径，凭空多出来等于
改变了对外表面。要看接口说明用 `create_app()` 自己挂。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, Tuple

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

SCRIPT_DIR = Path(__file__).resolve().parent
# 服务在 NAS 上是"一堆平铺的 .py"，靠脚本目录进 sys.path 才能 import 兄弟模块。
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import web_handlers as h  # noqa: E402  （必须在 sys.path 调整之后）

INDEX_HTML = SCRIPT_DIR / "web" / "index.html"
# 与 web_app.py 里 FastAPI(version=...) 同步：部署脚本靠它确认"跑的是这一版"
SERVICE_VERSION = "2.0.0"


async def json_body(request: Request) -> Dict[str, Any]:
    """宽松解析 JSON body：空/非法/非对象一律给 {}，与旧实现一致。

    用 async 依赖而不是 `Body(...)`：后者碰到非法 JSON 会返回 422，
    而旧服务是当成空 body 继续走（然后回 `success:false`）。前端有几处
    直接用 `fetch` 发空 body，改成 422 就会静默变成"网络错误"。
    """
    raw = await request.body()
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def create_app() -> FastAPI:
    app = FastAPI(
        title="飞牛 NAS 影视全能中枢",
        version=SERVICE_VERSION,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["*"],
    )

    # ---------------------------------------------------------------- 页面

    @app.get("/", include_in_schema=False)
    @app.get("/index.html", include_in_schema=False)
    def index() -> Any:
        if INDEX_HTML.is_file():
            return FileResponse(str(INDEX_HTML), media_type="text/html; charset=utf-8")
        return HTMLResponse("<h1>Web UI Template not found</h1>", status_code=404)

    # ---------------------------------------------------------------- GET

    @app.get("/api/health")
    def api_health() -> Dict[str, Any]:
        """部署脚本用它判断"服务真的起来了"，比看端口通不通可靠。

        只报静态信息，不碰 aria2/TMDB——健康检查本身不该依赖外部服务，
        否则外部一抖动，部署脚本就会误判成"这一版起不来"。
        """
        return {"status": "ok", "service": "media-hub", "version": SERVICE_VERSION}

    @app.get("/api/paths")
    def api_paths() -> Dict[str, Any]:
        return h.get_paths()

    @app.get("/api/tasks")
    def api_tasks() -> Dict[str, Any]:
        return h.get_tasks()

    @app.get("/api/qb_tasks")
    def api_qb_tasks() -> Dict[str, Any]:
        return h.get_qb_tasks()

    @app.get("/api/history")
    def api_history() -> Dict[str, Any]:
        return h.get_history()

    @app.get("/api/history/magnets")
    def api_history_magnets() -> Dict[str, Any]:
        return h.get_history_magnets()

    @app.get("/api/organize_tasks")
    def api_organize_tasks() -> Dict[str, Any]:
        return h.get_organize_tasks()

    @app.get("/api/organize_tasks/logs")
    def api_organize_logs(task_id: str = "") -> Any:
        return _respond(h.get_task_logs(task_id))

    @app.get("/api/config")
    def api_config_get() -> Dict[str, Any]:
        return h.get_config()

    # ---------------------------------------------------------------- POST

    @app.post("/api/search")
    def api_search(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.search(payload)

    @app.post("/api/verify_trackers")
    def api_verify_trackers(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.verify_trackers(payload)

    @app.post("/api/download")
    def api_download(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.download(payload)

    @app.post("/api/qb_push")
    def api_qb_push(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.qb_push(payload)

    @app.post("/api/history/archive")
    def api_history_archive(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.history_archive(payload)

    @app.post("/api/task_action")
    def api_task_action(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.task_action(payload)

    @app.post("/api/refresh_feiniu")
    def api_refresh_feiniu(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.refresh_feiniu()

    @app.post("/api/organize_and_scrape")
    def api_organize(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.organize_and_scrape(payload)

    @app.post("/api/cron_organize")
    def api_cron_organize(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.cron_organize(payload)

    @app.post("/api/clean_junk")
    def api_clean_junk(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.clean_junk(payload)

    @app.post("/api/compare_videos/scan")
    def api_compare_scan(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.compare_videos_scan(payload)

    @app.post("/api/compare_videos/delete")
    def api_compare_delete(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.compare_videos_delete(payload)

    @app.post("/api/config")
    def api_config_post(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.save_config(payload)

    @app.post("/api/config/test")
    def api_config_test(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.test_config(payload)

    @app.post("/api/parse_codes")
    def api_parse_codes(payload: Dict[str, Any] = Depends(json_body)) -> Dict[str, Any]:
        return h.parse_codes(payload)

    # ---------------------------------------------------------------- 错误形状

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # 旧服务对所有未知路径都回 {"error": "Not Found"}，前端有分支在读 error。
        message = "Not Found" if exc.status_code == 404 else str(exc.detail)
        return JSONResponse({"error": message}, status_code=exc.status_code)

    return app


def _respond(result: Any) -> Any:
    """handler 可以返回 dict，也可以返回 (dict, status)。"""
    if isinstance(result, tuple):
        payload, status = result
        return JSONResponse(payload, status_code=status)
    return result


app = create_app()


def main(host: str = "0.0.0.0", port: int = 8090, *, warm_aria2: bool = True) -> None:
    import uvicorn

    from aria2_service import Aria2Manager

    if warm_aria2:
        # 与旧版一致：服务起来就把 aria2 RPC 拉起来，前端一进页面就有任务列表
        print("🚀 正在检查并启动 Aria2 RPC 核心...")
        Aria2Manager.ensure_daemon()

    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()

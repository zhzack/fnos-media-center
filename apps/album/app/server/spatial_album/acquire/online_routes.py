"""FastAPI routes for `/api/v1/acquire/online/*` Kazumi rules & controlled HLS/MP4 streaming proxy."""

from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
import requests

from media_asset import iter_live_remux_url
from spatial_album.acquire.kazumi_engine import rewrite_m3u8_playlist
from spatial_album.acquire.kazumi_xpath import validate_public_http_url

logger = logging.getLogger("spatial_album.acquire.online")

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)


async def _json_body(request: Request) -> dict[str, Any]:
    raw = await request.body()
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def register_online_routes(app: FastAPI, *, acquire_svc: Any) -> None:
    """Mount `/api/v1/acquire/online/*` endpoints for Kazumi-style anime streaming."""

    @app.get("/api/v1/acquire/online/rules")
    def online_list_rules() -> dict[str, Any]:
        return {"success": True, "rules": acquire_svc.kazumi_store.list_rules()}

    @app.post("/api/v1/acquire/online/rules/import")
    def online_import_rules(payload: dict[str, Any] = Depends(_json_body)) -> dict[str, Any]:
        raw = payload.get("rules") if "rules" in payload else payload.get("rule", payload)
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"JSON 解析失败: {exc}") from exc
        try:
            return acquire_svc.kazumi_store.import_rules(raw)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/acquire/online/rules/sync")
    def online_sync_rules(payload: dict[str, Any] = Depends(_json_body)) -> dict[str, Any]:
        index_url = str(payload.get("index_url") or "").strip()
        if not index_url:
            raise HTTPException(status_code=400, detail="请提供规则仓库 index.json 链接")
        names = payload.get("names") if isinstance(payload.get("names"), list) else None
        limit = int(payload.get("limit") or 8)
        try:
            return acquire_svc.kazumi_store.sync_from_index(
                index_url,
                selected_names=names,
                proxy=acquire_svc._resolve_search_proxy(),
                limit=limit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.put("/api/v1/acquire/online/rules/{name}")
    def online_toggle_rule(name: str, payload: dict[str, Any] = Depends(_json_body)) -> dict[str, Any]:
        updated = acquire_svc.kazumi_store.toggle_rule(name, bool(payload.get("enabled", True)))
        if not updated:
            raise HTTPException(status_code=404, detail="规则不存在")
        return {"success": True, "rule": updated}

    @app.delete("/api/v1/acquire/online/rules/{name}")
    def online_delete_rule(name: str) -> dict[str, Any]:
        if not acquire_svc.kazumi_store.delete_rule(name):
            raise HTTPException(status_code=404, detail="规则不存在")
        return {"success": True, "name": name}

    @app.post("/api/v1/acquire/online/search")
    def online_search(payload: dict[str, Any] = Depends(_json_body)) -> dict[str, Any]:
        query = str(payload.get("query") or "").strip()
        rule_names = payload.get("rules") if isinstance(payload.get("rules"), list) else None
        try:
            return acquire_svc.kazumi_engine.search(query, rule_names=rule_names)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/acquire/online/chapters")
    def online_chapters(payload: dict[str, Any] = Depends(_json_body)) -> dict[str, Any]:
        rname = str(payload.get("rule_name") or "").strip()
        src = str(payload.get("source_url") or "").strip()
        if not rname or not src:
            raise HTTPException(status_code=400, detail="缺少 rule_name 或 source_url")
        try:
            return acquire_svc.kazumi_engine.get_chapters(rname, src)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/v1/acquire/online/resolve")
    def online_resolve(payload: dict[str, Any] = Depends(_json_body)) -> dict[str, Any]:
        rname = str(payload.get("rule_name") or "").strip()
        ep_url = str(payload.get("episode_url") or "").strip()
        if not rname or not ep_url:
            raise HTTPException(status_code=400, detail="缺少 rule_name 或 episode_url")
        try:
            return acquire_svc.kazumi_engine.resolve_stream(rname, ep_url)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/v1/acquire/online/proxy")
    def online_stream_proxy(
        request: Request,
        url: str = Query(...),
        referer: str = Query(default=""),
        ua: str = Query(default=""),
        remux: bool = Query(default=False),
    ) -> Response:
        try:
            safe_url = validate_public_http_url(url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        if remux:
            try:
                return StreamingResponse(
                    iter_live_remux_url(safe_url, transcode_video=False),
                    media_type="video/mp4",
                    headers={"Cache-Control": "no-store"},
                )
            except (ValueError, RuntimeError) as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc

        hdrs: dict[str, str] = {"User-Agent": ua.strip() or _DEFAULT_UA}
        if referer.strip():
            hdrs["Referer"] = referer.strip()
        if request.headers.get("range"):
            hdrs["Range"] = request.headers["range"]

        proxy = acquire_svc._resolve_search_proxy()
        attempts: list[dict[str, str] | None] = [{"http": proxy, "https": proxy}, None] if proxy else [None]
        upstream: requests.Response | None = None
        last_exc: Exception | None = None
        for px in attempts:
            sess = requests.Session()
            if px is None:
                sess.trust_env = False
            try:
                resp = sess.get(safe_url, headers=hdrs, proxies=px, stream=True, timeout=(10, None), allow_redirects=True)
                upstream = resp
                break
            except requests.RequestException as exc:
                last_exc = exc
                continue

        if upstream is None:
            raise HTTPException(status_code=502, detail=f"代理拉取在线流失败: {last_exc}")
        if upstream.status_code >= 400:
            upstream.close()
            raise HTTPException(status_code=upstream.status_code, detail="上游视频流返回异常")

        ctype = str(upstream.headers.get("Content-Type") or "").lower()
        is_m3u8 = ".m3u8" in safe_url.lower().split("?", 1)[0] or "mpegurl" in ctype
        if is_m3u8:
            try:
                text = upstream.content.decode("utf-8", errors="replace")
                final_url = str(getattr(upstream, "url", "") or safe_url)
            finally:
                upstream.close()
            rewritten = rewrite_m3u8_playlist(
                text,
                final_url,
                proxy_prefix="/api/v1/acquire/online/proxy",
                referer=referer,
                ua=ua,
            )
            return Response(content=rewritten, media_type="application/vnd.apple.mpegurl", headers={"Cache-Control": "no-store"})

        fwd_headers: dict[str, str] = {"Cache-Control": "no-store", "Accept-Ranges": "bytes"}
        for hname in ("Content-Length", "Content-Range"):
            if upstream.headers.get(hname):
                fwd_headers[hname] = upstream.headers[hname]
        media_type = upstream.headers.get("Content-Type") or "application/octet-stream"

        def _iter_bytes():
            try:
                for chunk in upstream.iter_content(chunk_size=65536):
                    if chunk:
                        yield chunk
            finally:
                upstream.close()

        return StreamingResponse(_iter_bytes(), status_code=upstream.status_code, media_type=media_type, headers=fwd_headers)

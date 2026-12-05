"""Unified Media Center API routes: Movie Wall, Media Hub bridge, and 3D Compute Nodes."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Annotated, Any

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel

from spatial_album.movies import MovieStore
from spatial_album.nodes import NodeManager, build_worker_bundle_bytes
from spatial_album.scraper_and_subs import (
    apply_candidate_to_folder,
    list_subtitles_for_dir,
    render_subtitle_as_vtt,
    search_network_candidates,
)
from spatial_album.thumbs import get_or_build_video_stream

MEDIA_HUB_BASE = os.environ.get("MEDIA_HUB_BASE_URL", "http://127.0.0.1:8090")


class MovieLibCreateReq(BaseModel):
    label: str
    root_path: str
    category: str = "movie"


class WatchProgressReq(BaseModel):
    video_path: str = ""
    position_sec: float = 0.0
    duration_sec: float = 0.0
    completed: bool | None = None


class MovieScrapeReq(BaseModel):
    mode: str = "auto"
    query: str = ""
    year: str = ""
    source: str = "auto"
    candidate: dict[str, Any] | None = None


class MovieCategoryReq(BaseModel):
    category: str


class BootstrapTokenReq(BaseModel):
    node_name: str = "GPU-Worker"
    platform: str = "auto"
    work_dir: str = "~/spatial-3d-lab"


class SshProvisionReq(BaseModel):
    name: str
    host: str
    ssh_port: int = 22
    username: str
    password: str
    platform: str = "linux-cuda"
    work_dir: str = "~/spatial-3d-lab"
    auto_install_deps: bool = False


class Run3dFromPhotoReq(BaseModel):
    photo_id: int
    title: str = ""


def stream_file_with_range(file_path: Path, media_type: str, request: Request) -> Response:
    """Serve a media file with full HTTP 206 Range support for smooth seeking."""
    file_size = file_path.stat().st_size
    range_hdr = request.headers.get("range")
    if not range_hdr or not range_hdr.startswith("bytes="):
        return FileResponse(
            file_path,
            media_type=media_type,
            headers={"Accept-Ranges": "bytes", "Cache-Control": "public, max-age=3600"},
        )

    spec = range_hdr[6:].split(",", 1)[0].strip()
    start_s, _, end_s = spec.partition("-")
    start = int(start_s) if start_s else 0
    end = int(end_s) if end_s else file_size - 1
    start = max(0, min(start, file_size - 1))
    end = max(start, min(end, file_size - 1))
    length = end - start + 1

    def iter_chunks():
        with file_path.open("rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(262144, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    return StreamingResponse(
        iter_chunks(),
        status_code=206,
        media_type=media_type,
        headers={
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Cache-Control": "public, max-age=3600",
        },
    )


def register_media_center_routes(app: FastAPI, store: Any) -> None:
    """Attach Movie Wall, Media Hub bridge, and 3D Compute Node routes onto `app`."""
    movie_store = MovieStore(store.db_path, store.thumbs_dir)
    node_mgr = NodeManager(store.db_path)
    app.state.movie_store = movie_store
    app.state.node_mgr = node_mgr

    # ================= 1. Movie Wall & Watch History =================

    @app.get("/api/v1/movies/libraries")
    def list_movie_libraries() -> dict[str, Any]:
        return {"libraries": movie_store.list_libraries()}

    @app.post("/api/v1/movies/libraries")
    def add_movie_library(req: MovieLibCreateReq) -> dict[str, Any]:
        try:
            lib = movie_store.add_library(req.label, req.root_path, req.category)
            return {"library": lib}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/v1/movies/libraries/{library_id}")
    def delete_movie_library(library_id: str) -> dict[str, Any]:
        if not movie_store.remove_library(library_id):
            raise HTTPException(status_code=404, detail="影视库不存在")
        return {"deleted": True}

    @app.post("/api/v1/movies/rescan")
    def rescan_movies(library_id: str | None = None) -> dict[str, Any]:
        return movie_store.rescan(library_id=library_id)

    @app.get("/api/v1/movies")
    def list_movies(
        library_id: str = "all",
        category: str = "",
        scrape_status: str = "all",
        genre: str = "",
        year: str = "",
        query: str = "",
        only_watched: bool = False,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=40, ge=1, le=120),
    ) -> dict[str, Any]:
        return movie_store.list_movies(
            library_id=library_id,
            category=category,
            scrape_status=scrape_status,
            genre=genre,
            year=year,
            query=query,
            only_watched=only_watched,
            offset=offset,
            limit=limit,
        )

    @app.get("/api/v1/movies/{movie_id}")
    def get_movie_detail(movie_id: int) -> dict[str, Any]:
        m = movie_store.get_movie(movie_id)
        if not m:
            raise HTTPException(status_code=404, detail="影片不存在")
        return {"movie": m}

    @app.get("/api/v1/movies/{movie_id}/poster")
    def get_movie_poster(movie_id: int) -> Response:
        p = movie_store.get_or_build_poster(movie_id, "poster")
        if p and p.is_file():
            return FileResponse(p, headers={"Cache-Control": "public, max-age=86400"})
        svg = '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="450"><rect width="300" height="450" fill="#101724"/><text x="150" y="220" text-anchor="middle" font-size="48">🎬</text></svg>'
        return Response(content=svg, media_type="image/svg+xml")

    @app.get("/api/v1/movies/{movie_id}/fanart")
    def get_movie_fanart(movie_id: int) -> Response:
        p = movie_store.get_or_build_poster(movie_id, "fanart")
        if p and p.is_file():
            return FileResponse(p, headers={"Cache-Control": "public, max-age=86400"})
        return get_movie_poster(movie_id)

    @app.get("/api/v1/movies/{movie_id}/stream")
    def stream_movie(movie_id: int, request: Request, index: int = Query(default=0, ge=0)) -> Response:
        m = movie_store.get_movie(movie_id)
        if not m:
            raise HTTPException(status_code=404, detail="影片不存在")
        videos = m.get("videos") or []
        if index >= len(videos):
            raise HTTPException(status_code=404, detail="分集不存在")
        src = Path(videos[index]["path"])
        try:
            vpath, mtype = get_or_build_video_stream(src, store.live_cache_dir)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return stream_file_with_range(vpath, mtype, request)

    @app.post("/api/v1/movies/{movie_id}/progress")
    def update_watch_progress(movie_id: int, req: WatchProgressReq) -> dict[str, Any]:
        m = movie_store.get_movie(movie_id)
        if not m:
            raise HTTPException(status_code=404, detail="影片不存在")
        vpath = req.video_path or ((m.get("videos") or [{}])[0].get("path", ""))
        res = movie_store.save_watch_progress(
            movie_id,
            video_path=vpath,
            position_sec=req.position_sec,
            duration_sec=req.duration_sec,
            completed=req.completed,
        )
        return {"ok": True, "watch": res}

    def _resolve_movie_folder_and_video(movie_id: int, episode_index: int = 0) -> tuple[Path, Path, bool]:
        m = movie_store.get_movie(movie_id)
        if not m:
            raise HTTPException(status_code=404, detail="影片不存在")
        raw_folder = Path(m["folder_path"])
        is_root_file = raw_folder.is_file()
        folder = raw_folder.parent if is_root_file else raw_folder
        videos = m.get("videos") or []
        if videos and 0 <= episode_index < len(videos):
            video_path = Path(videos[episode_index]["path"])
        elif is_root_file:
            video_path = raw_folder
        elif videos:
            video_path = Path(videos[0]["path"])
        else:
            video_path = raw_folder
        return folder, video_path, is_root_file

    def _render_scoped_vtt(allowed_dir: Path, sub_path_str: str, offset_sec: float) -> PlainTextResponse:
        sub_path = Path(sub_path_str)
        try:
            resolved_sub = sub_path.resolve(strict=True)
            resolved_dir = allowed_dir.resolve(strict=True)
            if resolved_dir not in resolved_sub.parents and resolved_sub != resolved_dir:
                raise HTTPException(status_code=403, detail="Subtitle path outside media folder")
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Subtitle not found") from exc
        vtt = render_subtitle_as_vtt(resolved_sub, offset_sec=offset_sec)
        return PlainTextResponse(vtt, media_type="text/vtt; charset=utf-8")

    @app.get("/api/v1/movies/{movie_id}/subtitles")
    def list_movie_subtitles(movie_id: int, episode_index: int = 0) -> dict[str, Any]:
        folder, video_path, _ = _resolve_movie_folder_and_video(movie_id, episode_index)
        return {"items": list_subtitles_for_dir(folder, video_path.stem)}

    @app.get("/api/v1/movies/{movie_id}/subtitle")
    def get_movie_subtitle_vtt(movie_id: int, path: str, offset_sec: float = 0.0) -> PlainTextResponse:
        folder, _, _ = _resolve_movie_folder_and_video(movie_id, 0)
        return _render_scoped_vtt(folder, path, offset_sec)

    @app.get("/api/v1/photos/{photo_id}/subtitles")
    def list_photo_subtitles(photo_id: int) -> dict[str, Any]:
        rec = store.get_photo(photo_id)
        if rec is None or rec["trashed"]:
            raise HTTPException(status_code=404, detail="Photo not found")
        vp = Path(rec["file_path"])
        return {"items": list_subtitles_for_dir(vp.parent, vp.stem)}

    @app.get("/api/v1/photos/{photo_id}/subtitle")
    def get_photo_subtitle_vtt(photo_id: int, path: str, offset_sec: float = 0.0) -> PlainTextResponse:
        rec = store.get_photo(photo_id)
        if rec is None or rec["trashed"]:
            raise HTTPException(status_code=404, detail="Photo not found")
        vp = Path(rec["file_path"])
        return _render_scoped_vtt(vp.parent, path, offset_sec)

    @app.get("/api/v1/movies/{movie_id}/candidates")
    def get_movie_scrape_candidates(
        movie_id: int,
        query: str = "",
        year: str = "",
        source: str = "auto",
    ) -> dict[str, Any]:
        movie = movie_store.get_movie(movie_id)
        if not movie:
            raise HTTPException(status_code=404, detail="影片不存在")
        q = query.strip() or movie.get("title") or movie.get("folder_name") or ""
        items = search_network_candidates(
            q,
            year=year.strip(),
            source=source,
            media_hint=movie.get("category") or "",
        )
        return {"query": q, "source": source, "items": items}

    @app.post("/api/v1/movies/{movie_id}/scrape")
    def scrape_single_movie(movie_id: int, req: MovieScrapeReq) -> dict[str, Any]:
        movie = movie_store.get_movie(movie_id)
        if not movie:
            raise HTTPException(status_code=404, detail="影片不存在")
        folder, video_path, is_root_file = _resolve_movie_folder_and_video(movie_id, 0)

        candidate = req.candidate
        if req.mode != "apply" or not candidate:
            q = req.query.strip() or movie.get("title") or movie.get("folder_name") or ""
            cands = search_network_candidates(
                q,
                year=req.year.strip(),
                source=req.source,
                media_hint=movie.get("category") or "",
            )
            if not cands:
                raise HTTPException(status_code=404, detail=f"未从网络匹配到「{q}」的刮削结果，可尝试手动搜索更精确的关键词或番号")
            candidate = cands[0]

        meta = apply_candidate_to_folder(folder, video_path, candidate, is_root_file=is_root_file)
        updated = movie_store.update_movie_metadata(movie_id, meta)
        return {"ok": True, "movie": updated}

    @app.post("/api/v1/movies/{movie_id}/category")
    def set_movie_category(movie_id: int, req: MovieCategoryReq) -> dict[str, Any]:
        try:
            updated = movie_store.set_movie_category(movie_id, req.category)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="影片不存在")
        return {"ok": True, "movie": updated}

    @app.delete("/api/v1/movies/{movie_id}")
    def delete_movie_item(movie_id: int, delete_files: bool = False) -> dict[str, Any]:
        try:
            return movie_store.delete_movie(movie_id, delete_files=delete_files)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    # ================= 2. 3D Compute Nodes & Remote Provisioning =================

    @app.get("/api/v1/nodes")
    def list_nodes() -> dict[str, Any]:
        return {"nodes": node_mgr.list_nodes(), "jobs": node_mgr.list_jobs()}

    @app.post("/api/v1/nodes/bootstrap-token")
    def create_node_token(req: BootstrapTokenReq, request: Request) -> dict[str, Any]:
        tok = node_mgr.create_bootstrap_token(req.node_name, req.platform, req.work_dir)
        host_hdr = request.headers.get("host") or f"{request.url.hostname or '192.168.68.146'}:8810"
        scheme = request.url.scheme or "http"
        base_url = f"{scheme}://{host_hdr}"
        t = tok["token"]
        return {
            **tok,
            "base_url": base_url,
            "bash_cmd": f"curl -sSL '{base_url}/api/v1/nodes/bootstrap.sh?token={t}' | bash",
            "ps1_cmd": f"irm '{base_url}/api/v1/nodes/bootstrap.ps1?token={t}' | iex",
        }

    @app.get("/api/v1/nodes/bootstrap.sh")
    def get_bootstrap_sh(token: str, request: Request) -> PlainTextResponse:
        host_hdr = request.headers.get("host") or "192.168.68.146:8810"
        base_url = f"{request.url.scheme or 'http'}://{host_hdr}"
        return PlainTextResponse(node_mgr.render_bootstrap_sh(token, base_url), media_type="text/x-shellscript")

    @app.get("/api/v1/nodes/bootstrap.ps1")
    def get_bootstrap_ps1(token: str, request: Request) -> PlainTextResponse:
        host_hdr = request.headers.get("host") or "192.168.68.146:8810"
        base_url = f"{request.url.scheme or 'http'}://{host_hdr}"
        return PlainTextResponse(node_mgr.render_bootstrap_ps1(token, base_url), media_type="text/plain")

    @app.get("/api/v1/nodes/worker-bundle.tar.gz")
    def get_worker_bundle() -> Response:
        data = build_worker_bundle_bytes()
        return Response(content=data, media_type="application/gzip")

    @app.post("/api/v1/nodes/register")
    async def register_node_callback(request: Request) -> dict[str, Any]:
        payload = await request.json()
        try:
            node = node_mgr.register_from_callback(payload)
            return {"ok": True, "node": node}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.post("/api/v1/nodes/provision")
    def provision_node_ssh(req: SshProvisionReq) -> dict[str, Any]:
        try:
            return node_mgr.provision_via_ssh(
                name=req.name,
                host=req.host,
                ssh_port=req.ssh_port,
                username=req.username,
                password=req.password,
                platform=req.platform,
                work_dir=req.work_dir,
                auto_install_deps=req.auto_install_deps,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/nodes/{node_id}/probe")
    def probe_compute_node(node_id: str) -> dict[str, Any]:
        try:
            return {"node": node_mgr.probe_node(node_id)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/v1/nodes/{node_id}")
    def remove_compute_node(node_id: str) -> dict[str, Any]:
        if not node_mgr.delete_node(node_id):
            raise HTTPException(status_code=404, detail="节点不存在")
        return {"deleted": True}

    @app.post("/api/v1/nodes/{node_id}/run-3d-photo")
    def run_3d_from_photo(node_id: str, req: Run3dFromPhotoReq) -> dict[str, Any]:
        rec = store.get_photo(req.photo_id)
        if not rec or rec["trashed"]:
            raise HTTPException(status_code=404, detail="照片不存在")
        src = Path(rec["file_path"])
        if not src.is_file():
            raise HTTPException(status_code=404, detail="源文件不存在")
        job = node_mgr.submit_remote_3d_job(
            node_id=node_id,
            input_path=src,
            title=req.title or Path(rec["file_name"]).stem,
            source_photo_id=req.photo_id,
            store=store,
        )
        return {"job": job}

    @app.post("/api/v1/nodes/{node_id}/run-3d-upload")
    async def run_3d_from_upload(
        node_id: str,
        file: Annotated[UploadFile, File()],
        title: Annotated[str, Form()] = "",
    ) -> dict[str, Any]:
        tmp_dir = Path(tempfile.mkdtemp(prefix="fnos3d_up_"))
        safe_name = Path(file.filename or "input.jpg").name
        dst = tmp_dir / safe_name
        dst.write_bytes(await file.read())
        job = node_mgr.submit_remote_3d_job(
            node_id=node_id,
            input_path=dst,
            title=title or dst.stem,
            source_photo_id=None,
            store=store,
        )
        return {"job": job}

    # ================= 3. Media Hub Bridge (/api/v1/hub/* -> :8090/api/*) =================

    @app.api_route("/api/v1/hub/{subpath:path}", methods=["GET", "POST"])
    async def bridge_media_hub(subpath: str, request: Request) -> Response:
        url = f"{MEDIA_HUB_BASE}/api/{subpath}"
        if request.url.query:
            url += f"?{request.url.query}"
        body = await request.body()
        try:
            async with httpx.AsyncClient(timeout=45.0, trust_env=False) as client:
                resp = await client.request(
                    request.method,
                    url,
                    content=body if body else None,
                    headers={"Content-Type": request.headers.get("content-type", "application/json")},
                )
            return Response(content=resp.content, status_code=resp.status_code, media_type=resp.headers.get("content-type", "application/json"))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Media Hub 服务 (8090) 不可达: {exc}") from exc

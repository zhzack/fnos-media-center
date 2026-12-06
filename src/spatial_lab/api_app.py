"""FastAPI application exposing 3D generation API, job tracking, and WebGL2 viewer."""

from __future__ import annotations

import json
import os
import platform
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field

from spatial_lab.album_client import AlbumApiConfig
from spatial_lab.job_manager import JobManager
from spatial_lab.viewer_server import list_ply_models


class FromSourceJobRequest(BaseModel):
    method: str = "sharp-auto"
    nas_refs: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    render_preview: bool = True
    max_edge: int = 1600
    preview_max_edge: int = 720
    notes: str = ""
    tags: list[str] = Field(default_factory=list)
    publish_to_album: bool = True
    crop: dict[str, float] | None = None


class AlbumConfigRequest(BaseModel):
    base_url: str = ""
    auto_publish: bool = True


class NasRootConfigRequest(BaseModel):
    action: str = "add"  # "add" | "remove" | "set_ssh"
    root_id: str | None = None
    label: str = ""
    local_path: str = ""
    nas_prefix: str = ""
    ssh_host: str | None = None
    ssh_port: int | None = None
    ssh_user: str | None = None


class NasSyncAlbumsRequest(BaseModel):
    host: str | None = None
    port: int | None = None
    username: str | None = None
    password: str | None = None
    sudo_password: str | None = None
    local_db_path: str | None = None


class HistoryPatchRequest(BaseModel):
    notes: str | None = None
    tags: list[str] | None = None
    pinned: bool | None = None


class CameraScriptExportRequest(BaseModel):
    ply_url_or_path: str
    parent_job_id: str | None = None
    parent_album_artifact_id: str | None = None
    source_ids: list[str] = Field(default_factory=list)
    script: dict[str, Any]
    notes: str = ""
    publish_to_album: bool = True


def _parse_str_list(items: list[str] | None) -> list[str]:
    out: list[str] = []
    for raw in items or []:
        text = raw.strip()
        if not text:
            continue
        if text.startswith("["):
            try:
                decoded = json.loads(text)
                if isinstance(decoded, list):
                    out.extend(str(x).strip() for x in decoded if str(x).strip())
                    continue
            except json.JSONDecodeError:
                pass
        out.append(text)
    return out


def create_api_app(
    project_root: Path,
    job_manager: JobManager | None = None,
) -> FastAPI:
    """Create the FastAPI application serving REST endpoints and the WebGL2 UI."""
    root = project_root.resolve()
    manager = job_manager or JobManager(root)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        if job_manager is None:
            manager.shutdown()

    app = FastAPI(
        title="Spatial 3D Lab API",
        version="0.2.0",
        description="支持本地上传、飞牛 NAS 相册选图、方案 -> 产物映射追踪与历史管理的 3D 生成工作台",
        lifespan=lifespan,
    )
    app.state.job_manager = manager

    @app.get("/api/health")
    def health() -> dict[str, object]:
        # python / viewer_index 供部署脚本核对「远端跑的是哪一版、哪个解释器」：
        # 8765 借用相册 venv，版本不符或首页缺失都会在这里先暴露，而不是等用户点开报错。
        return {
            "status": "ok",
            "project_root": str(root),
            "python": platform.python_version(),
            "viewer_index": (root / "viewer" / "index.html").is_file(),
        }

    @app.get("/api/methods")
    def get_methods(refresh: bool = False) -> dict[str, object]:
        specs = manager.get_methods(force_refresh=refresh)
        return {"methods": [m.to_dict() for m in specs]}

    def _submit_with_http_errors(**kwargs: Any) -> dict[str, object]:
        try:
            record = manager.submit_job(**kwargs)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"job": record.to_dict()}

    @app.post("/api/jobs", status_code=202)
    async def create_job(
        files: Annotated[list[UploadFile] | None, File(description="上传 1 张或多张图片（或 .ply 文件）")] = None,
        nas_refs: Annotated[list[str] | None, Form(description="飞牛 NAS 照片引用 smb:... 或 nasdb:...")] = None,
        source_ids: Annotated[list[str] | None, Form(description="已入库源图片 source_id，用于跨方案复用")] = None,
        method: Annotated[str, Form(description="生成形式 ID，见 /api/methods")] = "sharp-auto",
        render_preview: Annotated[bool, Form(description="是否同时渲染视差对比条、深度图与 GIF")] = True,
        max_edge: Annotated[int, Form(description="多图模式缩图长边上限")] = 1600,
        preview_max_edge: Annotated[int, Form(description="视差预览图最大边长")] = 720,
        notes: Annotated[str, Form(description="生成备注")] = "",
        tags: Annotated[list[str] | None, Form(description="标签")] = None,
        publish_to_album: Annotated[bool, Form(description="完成后自动归档至飞牛空间相册 App")] = True,
        crop_json: Annotated[str | None, Form(description="可选归一化裁剪区域 JSON: {x,y,w,h}")] = None,
    ) -> dict[str, object]:
        payload_files: list[tuple[str, bytes]] = []
        for up in files or []:
            content = await up.read()
            payload_files.append((up.filename or "upload.bin", content))

        return _submit_with_http_errors(
            method_id=method,
            uploaded_files=payload_files,
            nas_refs=_parse_str_list(nas_refs),
            source_ids=_parse_str_list(source_ids),
            render_preview=render_preview,
            max_edge=max_edge,
            preview_max_edge=preview_max_edge,
            notes=notes,
            tags=_parse_str_list(tags),
            publish_to_album=publish_to_album,
            crop=crop_json,
        )

    @app.post("/api/jobs/from-source", status_code=202)
    def create_job_from_source(req: FromSourceJobRequest) -> dict[str, object]:
        return _submit_with_http_errors(
            method_id=req.method,
            nas_refs=req.nas_refs,
            source_ids=req.source_ids,
            render_preview=req.render_preview,
            max_edge=req.max_edge,
            preview_max_edge=req.preview_max_edge,
            notes=req.notes,
            tags=req.tags,
            publish_to_album=req.publish_to_album,
            crop=req.crop,
        )

    @app.get("/api/jobs")
    def list_jobs() -> dict[str, object]:
        return {"jobs": [j.to_dict() for j in manager.list_jobs()]}

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict[str, object]:
        record = manager.get_job(job_id)
        if record is None:
            hist = manager.catalog.get_generation(job_id)
            if hist is None:
                raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
            return {"job": hist}
        return {"job": record.to_dict()}

    @app.delete("/api/jobs/{job_id}")
    def delete_job(job_id: str) -> dict[str, object]:
        try:
            deleted = manager.delete_job(job_id)
        except RuntimeError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not deleted:
            hist_del = manager.catalog.delete_generation(job_id, delete_files=True)
            if hist_del is None:
                raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
            return hist_del
        return {"deleted": True, "job_id": job_id}

    # --- Standalone fnOS Album App API Integration & Legacy SMB fallback ---

    def _album_api_enabled() -> bool:
        return bool(manager.album_client.load_config().base_url)

    def _build_nas_status() -> dict[str, object]:
        if _album_api_enabled():
            h = manager.album_client.health()
            stats = h.get("stats") or {}
            return {
                "mode": "album_api",
                "configured": True,
                "reachable": bool(h.get("reachable")),
                "album_api_url": h.get("base_url", ""),
                "auto_publish": bool(h.get("auto_publish", True)),
                "stats": stats,
                "error": h.get("error"),
                "roots": [],
                "album_index": {
                    "synced": bool(h.get("reachable")),
                    "photo_count": stats.get("active_photos", 0),
                    "paired_raw_hidden": stats.get("paired_raw_hidden", 0),
                    "model_3d_count": stats.get("model_3d_count", 0),
                    "video_export_count": stats.get("video_export_count", 0),
                },
            }
        legacy = manager.nas_manager.get_status()
        return {"mode": "legacy_smb", **legacy}

    @app.get("/api/album/config")
    def album_api_status() -> dict[str, object]:
        return manager.album_client.health()

    @app.post("/api/album/config")
    def album_api_set_config(req: AlbumConfigRequest) -> dict[str, object]:
        manager.album_client.save_config(
            AlbumApiConfig(base_url=req.base_url, auto_publish=req.auto_publish)
        )
        return {"config": manager.album_client.health(), "status": _build_nas_status()}

    @app.get("/api/album/artifacts")
    def album_api_artifacts(
        artifact_kind: str | None = None,
        source_photo_id: int | None = None,
        method: str | None = None,
        query: str = "",
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=300),
    ) -> dict[str, object]:
        try:
            return manager.album_client.list_artifacts(
                artifact_kind=artifact_kind,
                source_photo_id=source_photo_id,
                method=method,
                query=query,
                offset=offset,
                limit=limit,
            )
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"连接飞牛相册 App 失败: {exc}") from exc

    @app.get("/api/nas/status")
    def nas_status() -> dict[str, object]:
        return _build_nas_status()

    @app.get("/api/nas/config")
    def nas_get_config() -> dict[str, object]:
        return manager.nas_manager.load_config().to_dict()

    @app.post("/api/nas/config")
    def nas_update_config(req: NasRootConfigRequest) -> dict[str, object]:
        if req.action == "remove":
            if not req.root_id:
                raise HTTPException(status_code=400, detail="root_id is required to remove a root.")
            cfg = manager.nas_manager.remove_root(req.root_id)
            return {"config": cfg.to_dict(), "status": manager.nas_manager.get_status()}
        if req.action == "set_ssh":
            cfg = manager.nas_manager.load_config()
            if req.ssh_host is not None:
                cfg.ssh_host = req.ssh_host.strip()
            if req.ssh_port is not None:
                cfg.ssh_port = int(req.ssh_port)
            if req.ssh_user is not None:
                cfg.ssh_user = req.ssh_user.strip()
            manager.nas_manager.save_config(cfg)
            return {"config": cfg.to_dict(), "status": manager.nas_manager.get_status()}

        if not req.local_path.strip():
            raise HTTPException(status_code=400, detail="local_path is required when adding a NAS root.")
        cfg = manager.nas_manager.add_or_update_root(
            label=req.label or Path(req.local_path).name,
            local_path=req.local_path,
            nas_prefix=req.nas_prefix,
            root_id=req.root_id,
        )
        return {"config": cfg.to_dict(), "status": manager.nas_manager.get_status()}

    @app.get("/api/nas/browse")
    def nas_browse(
        root_id: str | None = None,
        rel_path: str = "",
        query: str = "",
        limit: int = Query(default=60, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, object]:
        try:
            return manager.nas_manager.browse_folder(
                root_id=root_id,
                rel_path=rel_path,
                query=query,
                limit=limit,
                offset=offset,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/nas/albums")
    def nas_albums(hide_paired_raw: bool = True) -> dict[str, object]:
        st = _build_nas_status()
        if _album_api_enabled():
            try:
                res = manager.album_client.list_albums(hide_paired_raw=hide_paired_raw)
                return {"status": st, **res}
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"获取飞牛相册列表失败: {exc}") from exc
        return {
            "status": st,
            "albums": manager.nas_manager.list_albums(),
        }

    @app.get("/api/nas/locations")
    def nas_locations(
        album_id: str | None = None,
        hide_paired_raw: bool = True,
    ) -> dict[str, object]:
        if _album_api_enabled():
            try:
                return manager.album_client.list_locations(
                    album_id=(album_id or "all"),
                    hide_paired_raw=hide_paired_raw,
                )
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"获取飞牛相册位置分类失败: {exc}") from exc
        return {"total_with_location": 0, "unknown_count": 0, "locations": []}

    @app.get("/api/nas/timeline")
    def nas_timeline(
        album_id: str | None = None,
        location: str | None = None,
        query: str = "",
        only_accessible: bool = True,
        hide_paired_raw: bool = True,
    ) -> dict[str, object]:
        if _album_api_enabled():
            try:
                res = manager.album_client.get_timeline(
                    album_id=(album_id or "all"),
                    location=location,
                    query=query,
                    hide_paired_raw=hide_paired_raw,
                )
                res.setdefault("synced", True)
                res["mode"] = "album_api"
                return res
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"获取飞牛时间轴失败: {exc}") from exc
        legacy_album_id = int(album_id) if album_id and album_id.isdigit() else None
        return manager.nas_manager.list_timeline_buckets(
            album_id=legacy_album_id,
            query=query,
            only_accessible=only_accessible,
        )

    @app.get("/api/nas/photos")
    def nas_album_photos(
        album_id: str | None = None,
        year_month: str | None = None,
        photo_day: str | None = None,
        location: str | None = None,
        query: str = "",
        only_accessible: bool = True,
        hide_paired_raw: bool = True,
        only_with_3d: bool = False,
        limit: int = Query(default=60, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, object]:
        if _album_api_enabled():
            try:
                res = manager.album_client.list_photos(
                    album_id=(album_id or "all"),
                    year_month=year_month,
                    photo_day=photo_day,
                    location=location,
                    query=query,
                    hide_paired_raw=hide_paired_raw,
                    only_with_3d=only_with_3d,
                    offset=offset,
                    limit=limit,
                )
                res.setdefault("synced", True)
                res["mode"] = "album_api"
                return res
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"读取飞牛相册照片失败: {exc}") from exc
        legacy_album_id = int(album_id) if album_id and album_id.isdigit() else None
        return manager.nas_manager.list_album_photos(
            album_id=legacy_album_id,
            year_month=year_month,
            photo_day=photo_day,
            query=query,
            only_accessible=only_accessible,
            limit=limit,
            offset=offset,
        )

    @app.post("/api/nas/refresh-accessibility")
    def nas_refresh_accessibility() -> dict[str, object]:
        return {"result": manager.nas_manager.refresh_album_accessibility()}

    @app.post("/api/nas/sync-albums")
    def nas_sync_albums(req: NasSyncAlbumsRequest) -> dict[str, object]:
        try:
            if req.local_db_path:
                res = manager.nas_manager.import_fnos_photo_db_file(Path(req.local_db_path))
            else:
                res = manager.nas_manager.sync_fnos_index_via_ssh(
                    host=req.host,
                    port=req.port,
                    username=req.username,
                    password=req.password,
                    sudo_password=req.sudo_password,
                )
            return {"result": res, "status": manager.nas_manager.get_status()}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/nas/thumbnail")
    def nas_thumbnail(ref: str, max_edge: int = Query(default=384, ge=64, le=1024)) -> Response:
        if ref.startswith("album:"):
            try:
                pid = int(ref.split(":", 1)[1])
                img_bytes = manager.album_client.fetch_thumbnail_bytes(pid, max_edge=max_edge)
                return Response(content=img_bytes, media_type="image/jpeg")
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            except Exception as exc:
                raise HTTPException(status_code=502, detail=f"获取相册缩略图失败: {exc}") from exc
        try:
            thumb_path = manager.nas_manager.get_or_create_thumbnail(ref, max_edge=max_edge)
            return FileResponse(thumb_path, media_type="image/jpeg")
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/preview-image")
    async def preview_uploaded_image(
        file: UploadFile = File(...),
        max_edge: int = Query(default=1024, ge=128, le=1600),
    ) -> Response:
        """Convert uploaded image (including HEIC/TIFF) into an EXIF-oriented RGB JPEG for crop preview."""
        import io
        import tempfile
        from PIL import Image, ImageOps

        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="上传文件为空")
        suffix = Path(file.filename or "img.jpg").suffix.lower() or ".jpg"
        try:
            if suffix in {".heic", ".heif"}:
                from spatial_lab.nas_photos import open_image_rgb_with_exif

                with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
                    tf.write(raw)
                    tmp_p = Path(tf.name)
                try:
                    oriented, _ = open_image_rgb_with_exif(tmp_p)
                finally:
                    tmp_p.unlink(missing_ok=True)
            else:
                with Image.open(io.BytesIO(raw)) as im:
                    oriented = ImageOps.exif_transpose(im)
                    if oriented.mode != "RGB":
                        oriented = oriented.convert("RGB")
                    else:
                        oriented = oriented.copy()
            oriented.thumbnail((max_edge, max_edge))
            out = io.BytesIO()
            oriented.save(out, format="JPEG", quality=88)
            return Response(content=out.getvalue(), media_type="image/jpeg")
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"无法解码预览该图像: {exc}") from exc

    # --- Source -> Method -> Artifacts Mapping & History Management ---

    @app.get("/api/catalog/sources")
    def catalog_sources(
        origin_type: str | None = None,
        query: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
    ) -> dict[str, object]:
        return manager.catalog.list_source_mappings(
            origin_type=origin_type,
            query=query,
            limit=limit,
        )

    @app.get("/api/gallery")
    def gallery_list(
        origin_type: str | None = None,
        query: str | None = None,
        limit: int = Query(default=200, ge=1, le=500),
    ) -> dict[str, object]:
        payload = manager.catalog.list_ply_gallery(
            origin_type=origin_type,
            query=query,
            limit=limit,
        )
        for item in payload.get("items", []):
            gen = manager.catalog.get_generation(item["job_id"])
            item["album_artifact_id"] = gen.get("album_artifact_id") if gen else None
        return payload

    @app.post("/api/exports/camera-script", status_code=202)
    def export_camera_script(req: CameraScriptExportRequest) -> dict[str, object]:
        try:
            record = manager.submit_script_render_job(
                ply_url_or_path=req.ply_url_or_path,
                script_payload=req.script,
                parent_job_id=req.parent_job_id,
                source_ids=req.source_ids,
                notes=req.notes,
                publish_to_album=req.publish_to_album,
                parent_album_artifact_id=req.parent_album_artifact_id,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"job": record.to_dict()}

    @app.post("/api/catalog/sync")
    def catalog_sync() -> dict[str, object]:
        return {"synced": manager.catalog.sync_existing_workspace()}

    @app.get("/api/history")
    def history_list(
        source_id: str | None = None,
        method: str | None = None,
        status: str | None = None,
        origin_type: str | None = None,
        query: str | None = None,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, object]:
        return manager.catalog.list_history(
            source_id=source_id,
            method=method,
            status=status,
            origin_type=origin_type,
            query=query,
            limit=limit,
            offset=offset,
        )

    @app.get("/api/history/{job_id}")
    def history_get(job_id: str) -> dict[str, object]:
        item = manager.catalog.get_generation(job_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"History record not found: {job_id}")
        return {"item": item}

    @app.patch("/api/history/{job_id}")
    def history_patch(job_id: str, req: HistoryPatchRequest) -> dict[str, object]:
        updated = manager.catalog.update_generation_meta(
            job_id,
            notes=req.notes,
            tags=req.tags,
            pinned=req.pinned,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail=f"History record not found: {job_id}")
        return {"item": updated}

    @app.delete("/api/history/{job_id}")
    def history_delete(job_id: str) -> dict[str, object]:
        return delete_job(job_id)

    @app.post("/api/history/{job_id}/publish-to-album")
    def history_publish_to_album(job_id: str) -> dict[str, object]:
        try:
            art = manager.publish_job_to_album(job_id)
            return {"artifact": art, "item": manager.catalog.get_generation(job_id)}
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"归档至飞牛空间相册失败: {exc}") from exc

    @app.get("/api/models")
    def get_models() -> dict[str, object]:
        return {"models": list_ply_models(root)}

    @app.get("/files/{rel_path:path}")
    def serve_file(rel_path: str) -> FileResponse:
        clean_rel = rel_path.lstrip("/")
        target = (root / clean_rel).resolve()
        if not target.is_file() or not target.is_relative_to(root):
            raise HTTPException(status_code=404, detail="File not found")
        return FileResponse(target)

    @app.get("/", response_class=HTMLResponse)
    def serve_index() -> HTMLResponse:
        index_path = root / "viewer" / "index.html"
        if not index_path.is_file():
            raise HTTPException(status_code=404, detail="viewer/index.html not found")
        return HTMLResponse(index_path.read_text(encoding="utf-8"))

    return app


def run_api_server(project_root: Path, host: str = "0.0.0.0", port: int = 8765) -> None:
    """Start Uvicorn serving the Spatial 3D Lab FastAPI application."""
    root = project_root.resolve()
    app = create_api_app(root)

    # 启动自检：把「服务起来了但首页 404 / 产物写不进去」这类问题提前打成日志。
    # 单元里由 run_studio3d.sh 负责解释器与导入检查，这里只报运行期依赖。
    viewer = root / "viewer" / "index.html"
    outputs = root / "outputs"
    print(f"[studio3d] python={platform.python_version()} root={root}", flush=True)
    print(f"[studio3d] viewer={'ok' if viewer.is_file() else 'MISSING ' + str(viewer)}", flush=True)
    print(f"[studio3d] outputs={'ok' if outputs.is_dir() else 'MISSING ' + str(outputs)}", flush=True)
    album = os.environ.get("SPATIAL_LAB_ALBUM_API", "")
    if album:
        print(f"[studio3d] album_api={album}", flush=True)

    print(f"Spatial 3D Lab 接口与工作台已启动: http://{host}:{port}/")
    print(f"Swagger API 文档: http://{host}:{port}/docs")
    uvicorn.run(app, host=host, port=port, log_level="info")


def main() -> None:
    host = os.environ.get("SPATIAL_LAB_HOST", "0.0.0.0")
    port = int(os.environ.get("SPATIAL_LAB_PORT", "8765"))
    root_str = os.environ.get("SPATIAL_LAB_ROOT")
    root = Path(root_str).resolve() if root_str else Path(__file__).resolve().parents[2]
    run_api_server(root, host=host, port=port)


if __name__ == "__main__":
    main()

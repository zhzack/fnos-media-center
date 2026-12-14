"""FastAPI server for standalone fnOS Spatial Album App (`spatial_album`)."""

from __future__ import annotations

import io
import json
import logging
import os
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from spatial_album.extra_routes import register_media_center_routes, stream_file_with_range
from spatial_album.platform import install_observability, install_security
from spatial_album.scraper_and_subs import configure_scraper
from spatial_album.store import AlbumStore
from spatial_album.tasks_mgr import TaskManager
from spatial_album.thumbs import (
    RAW_EXTS,
    _sniff_image_kind,
    convert_to_jpeg_bytes,
    get_or_build_live_mp4,
    get_or_build_thumbnail,
    get_or_build_video_stream,
    get_or_build_view_image,
)


class LibraryCreateRequest(BaseModel):
    label: str
    root_path: str
    library_id: str | None = None
    source_kind: str = "album"


class AlbumCreateRequest(BaseModel):
    name: str
    description: str = ""


class AlbumItemsRequest(BaseModel):
    photo_ids: list[int]
    action: str = "add"  # "add" | "remove"


class BatchDeleteRequest(BaseModel):
    photo_ids: list[int]
    delete_paired_raw: bool = True
    permanent: bool = False


class ResolveAllDuplicatesRequest(BaseModel):
    kind: str = "all"  # "all" | "exact" | "name_copy"
    delete_paired_raw: bool = True
    permanent: bool = False
    background: bool = False


class StarRequest(BaseModel):
    photo_ids: list[int]
    starred: bool = True


class PhotoIdsRequest(BaseModel):
    photo_ids: list[int] = Field(default_factory=list)


class ArtifactIdsRequest(BaseModel):
    artifact_ids: list[str]


class CreateMountRequest(BaseModel):
    label: str
    mount_type: str = "smb"  # "smb" | "nfs" | "local_bind"
    remote_target: str
    username: str = ""
    password: str = ""
    options: str = ""
    auto_mount: bool = True
    perform_mount_now: bool = True


class MountUpdateRequest(BaseModel):
    label: str | None = None
    mount_type: str | None = None
    remote_target: str | None = None
    username: str | None = None
    password: str | None = None
    options: str | None = None
    auto_mount: bool | None = None
    remount: bool = False


class LibraryUpdateRequest(BaseModel):
    label: str | None = None
    root_path: str | None = None
    source_kind: str | None = None
    enabled: bool | None = None


class PhotoTransferRequest(BaseModel):
    photo_ids: list[int]
    target_dir: str
    mode: str = "move"  # "move" | "copy"
    register_target_library: bool = True
    target_library_label: str = ""
    target_source_kind: str = "album"
    background: bool = False


class AddMountLibraryRequest(BaseModel):
    label: str | None = None


def _default_roots_from_env() -> list[dict[str, str]]:
    raw = os.environ.get("SPATIAL_ALBUM_ROOTS", "").strip()
    if raw:
        if raw.startswith("["):
            return json.loads(raw)
        roots: list[dict[str, str]] = []
        for idx, chunk in enumerate(raw.split(";")):
            c = chunk.strip()
            if not c:
                continue
            if "=" in c:
                lbl, rpath = c.split("=", 1)
            else:
                rpath = c
                lbl = Path(rpath).name or f"目录{idx + 1}"
            roots.append({"library_id": f"lib_{idx + 1}", "label": lbl.strip(), "root_path": rpath.strip()})
        return roots

    # Default NAS roots on fnOS if present
    candidates = [
        {"library_id": "ext_photo", "label": "外接盘照片 (/photo)", "root_path": "/vol00/ST1000DM010-2EP102/photo"},
        {"library_id": "ext_phone", "label": "手机备份 (/phone)", "root_path": "/vol00/ST1000DM010-2EP102/phone"},
        {"library_id": "fn_photos", "label": "个人相册 (/Photos)", "root_path": "/vol2/1000/Photos"},
    ]
    return [c for c in candidates if Path(c["root_path"]).is_dir()]


logger = logging.getLogger("spatial_album.app")


def configure_logging(level_name: str | None = None) -> logging.Logger:
    """Configure `spatial_album` and `media_asset` loggers idempotently for `info.log`."""
    raw_level = (level_name or os.environ.get("SPATIAL_ALBUM_LOG_LEVEL") or "INFO").upper()
    # media_asset drives ffmpeg/hwaccel/HLS: without it a silent software fallback is invisible.
    for name in ("spatial_album", "media_asset"):
        lg = logging.getLogger(name)
        lg.setLevel(getattr(logging, raw_level, logging.INFO))
        if not any(getattr(h, "_spatial_album_handler", False) for h in lg.handlers):
            handler = logging.StreamHandler(sys.stderr)
            handler._spatial_album_handler = True  # type: ignore[attr-defined]
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
            lg.addHandler(handler)
    return logging.getLogger("spatial_album")


def _resolve_app_version() -> str:
    here = Path(__file__).resolve()
    for cand in (here.parent / "VERSION", *(p / "VERSION" for p in here.parents[:4])):
        if cand.is_file():
            val = cand.read_text(encoding="utf-8").strip()
            if val:
                return val
    return "0.0.0-dev"


def create_album_app(store: AlbumStore | None = None, *, auto_scan_on_startup: bool = True) -> FastAPI:
    configure_logging()
    app_version = _resolve_app_version()
    if store is None:
        default_data = Path("/vol1/@appdata/spatial_album") if Path("/vol1").is_dir() else Path("./spatial_album_data")
        data_dir = Path(os.environ.get("SPATIAL_ALBUM_DATA_DIR", str(default_data)))
        trim_db_str = os.environ.get("SPATIAL_ALBUM_TRIM_DB", "/usr/local/apps/@appdata/trim.photos/db/photo.db")
        trim_db = Path(trim_db_str) if Path(trim_db_str).is_file() else None
        store = AlbumStore(data_dir, default_roots=_default_roots_from_env(), trim_photos_db=trim_db)

    static_dir = Path(__file__).resolve().parent / "static"

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if auto_scan_on_startup:
            stats = store.get_stats()
            if (stats["active_photos"] == 0 or store.get_meta("live_photo_scanned") != "1") and store.list_libraries():
                threading.Thread(
                    target=lambda: store.rescan_libraries(import_trim_metadata=True, probe_exif_for_new=False),
                    daemon=True,
                ).start()
            elif store.get_meta("geo_exif_synced") != "1" and store.trim_photos_db and store.trim_photos_db.is_file():
                threading.Thread(target=store.sync_trim_metadata_only, daemon=True).start()
        yield

    app = FastAPI(
        title="飞牛空间相册 API (Spatial Album)",
        version=app_version,
        description="独立飞牛 NAS 相册 App：支持默认隐藏同名 RAW、批量管理/回收站、时间线懒加载浏览、以及 3D 模型与视频产物统一读写 API。",
        lifespan=lifespan,
    )
    install_security(app)
    install_observability(app)
    app.state.store = store
    task_mgr = TaskManager(store.db_path)
    app.state.task_mgr = task_mgr
    cfg_init = store.get_settings()
    configure_scraper(
        http_proxy=cfg_init.get("http_proxy"),
        tmdb_api_key=cfg_init.get("tmdb_api_key"),
        javinfo_api_key=cfg_init.get("javinfo_api_key"),
        hide_jav=bool(cfg_init.get("hide_jav", False)),
    )

    @app.get("/api/v1/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "app": "spatial_album",
            "version": app_version,
            "data_dir": str(store.data_dir),
            "stats": store.get_stats(),
        }

    # --- Libraries & Index ---

    @app.get("/api/v1/libraries")
    def get_libraries() -> dict[str, Any]:
        return {"libraries": store.list_libraries()}

    @app.post("/api/v1/libraries")
    def add_library(req: LibraryCreateRequest) -> dict[str, Any]:
        try:
            lib = store.add_library(label=req.label, root_path=req.root_path, library_id=req.library_id, source_kind=req.source_kind)
            return {"library": lib}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.put("/api/v1/libraries/{library_id}")
    def update_library(library_id: str, req: LibraryUpdateRequest) -> dict[str, Any]:
        try:
            lib = store.update_library(
                library_id,
                label=req.label,
                root_path=req.root_path,
                source_kind=req.source_kind,
                enabled=req.enabled,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if lib is None:
            raise HTTPException(status_code=404, detail=f"Library not found: {library_id}")
        return {"library": lib}

    @app.delete("/api/v1/libraries/{library_id}")
    def delete_library(library_id: str) -> dict[str, Any]:
        if not store.remove_library(library_id):
            raise HTTPException(status_code=404, detail=f"Library not found: {library_id}")
        return {"deleted": True, "library_id": library_id}

    # --- Storage, Disks & Mounts API ---

    @app.get("/api/v1/storage/disks")
    def list_system_disks() -> dict[str, Any]:
        return {"disks": store.list_system_disks()}

    @app.get("/api/v1/storage/browse")
    def browse_directory(path: str = Query(default="")) -> dict[str, Any]:
        try:
            return store.browse_directory(path or None)
        except (FileNotFoundError, PermissionError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/mounts")
    def list_mounts() -> dict[str, Any]:
        return {"mounts": store.list_mounts()}

    @app.post("/api/v1/mounts")
    def create_mount(req: CreateMountRequest) -> dict[str, Any]:
        try:
            res = store.create_mount(
                label=req.label,
                mount_type=req.mount_type,
                remote_target=req.remote_target,
                username=req.username,
                password=req.password,
                options=req.options,
                auto_mount=req.auto_mount,
                perform_mount_now=req.perform_mount_now,
            )
            return {"mount": res}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/mounts/{mount_id}/mount")
    def mount_target(mount_id: str) -> dict[str, Any]:
        try:
            return {"mount": store.mount_target(mount_id)}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/mounts/{mount_id}/unmount")
    def unmount_target(mount_id: str) -> dict[str, Any]:
        try:
            return {"mount": store.unmount_target(mount_id)}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/v1/mounts/{mount_id}")
    def update_mount(mount_id: str, req: MountUpdateRequest) -> dict[str, Any]:
        try:
            return {
                "mount": store.update_mount(
                    mount_id,
                    label=req.label,
                    mount_type=req.mount_type,
                    remote_target=req.remote_target,
                    username=req.username,
                    password=req.password,
                    options=req.options,
                    auto_mount=req.auto_mount,
                    remount=req.remount,
                )
            }
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/v1/mounts/{mount_id}")
    def delete_mount(mount_id: str) -> dict[str, Any]:
        if not store.delete_mount(mount_id):
            raise HTTPException(status_code=404, detail=f"Mount not found: {mount_id}")
        return {"deleted": True, "mount_id": mount_id}

    @app.post("/api/v1/mounts/{mount_id}/add-library")
    def add_mount_as_library(mount_id: str, req: AddMountLibraryRequest) -> dict[str, Any]:
        try:
            lib = store.add_mount_as_library(mount_id, label=req.label)
            return {"library": lib}
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/index/rescan")
    def rescan_index(
        import_trim_metadata: bool = True,
        probe_exif_for_new: bool = False,
        background: bool = False,
    ) -> dict[str, Any]:
        if background:
            def run_job(ctx):
                res = store.rescan_libraries(
                    import_trim_metadata=import_trim_metadata,
                    probe_exif_for_new=probe_exif_for_new,
                    progress_cb=lambda cur, tot, msg: ctx.update(processed=cur, total=tot, step=msg, log=msg),
                )
                return {**res, "stats": store.get_stats()}

            task = task_mgr.submit("album_rescan", "相册全量扫描索引", run_job, initial_step="启动相册目录遍历...")
            return {"queued": True, "task": task}
        res = store.rescan_libraries(
            import_trim_metadata=import_trim_metadata,
            probe_exif_for_new=probe_exif_for_new,
        )
        return {"result": res, "stats": store.get_stats()}

    # --- Albums & Photos ---

    @app.get("/api/v1/albums")
    def list_albums(hide_paired_raw: bool = True) -> dict[str, Any]:
        return {
            "albums": store.list_albums(hide_paired_raw=hide_paired_raw),
            "stats": store.get_stats(),
        }

    @app.post("/api/v1/albums")
    def create_album(req: AlbumCreateRequest) -> dict[str, Any]:
        try:
            return {"album": store.create_album(req.name, req.description)}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/albums/{album_id}/items")
    def modify_album_items(album_id: int, req: AlbumItemsRequest) -> dict[str, Any]:
        try:
            return store.update_album_membership(album_id, req.photo_ids, action=req.action)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/locations")
    def get_locations(
        album_id: str = "all",
        hide_paired_raw: bool = True,
        only_with_3d: bool = False,
        only_live: bool = False,
        media_type: str = "all",
        library_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            return store.list_locations(
                album_id=album_id,
                hide_paired_raw=hide_paired_raw,
                only_with_3d=only_with_3d,
                only_live=only_live,
                media_type=media_type,
                library_id=library_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/timeline")
    def get_timeline(
        album_id: str = "all",
        location: str | None = None,
        query: str = "",
        hide_paired_raw: bool = True,
        only_with_3d: bool = False,
        only_live: bool = False,
        media_type: str = "all",
        library_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            return store.list_timeline(
                album_id=album_id,
                location=location,
                query=query,
                hide_paired_raw=hide_paired_raw,
                only_with_3d=only_with_3d,
                only_live=only_live,
                media_type=media_type,
                library_id=library_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/photos/cameras")
    def get_photo_cameras(
        album_id: str = "all",
        hide_paired_raw: bool = True,
        media_type: str = "all",
        library_id: str | None = None,
    ) -> dict[str, Any]:
        try:
            return store.list_cameras(
                album_id=album_id,
                hide_paired_raw=hide_paired_raw,
                media_type=media_type,
                library_id=library_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/photos/on-this-day")
    def get_photos_on_this_day(
        month_day: str = "",
        hide_paired_raw: bool = True,
        limit: int = Query(default=36, ge=1, le=80),
    ) -> dict[str, Any]:
        return store.list_on_this_day(month_day=month_day, hide_paired_raw=hide_paired_raw, limit=limit)

    @app.get("/api/v1/albums/{album_id}/photos")
    def list_album_photos(
        album_id: str,
        year_month: str | None = None,
        photo_day: str | None = None,
        location: str | None = None,
        camera_model: str | None = None,
        focal_length: str | None = None,
        query: str = "",
        hide_paired_raw: bool = True,
        only_with_3d: bool = False,
        only_live: bool = False,
        media_type: str = "all",
        library_id: str | None = None,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=48, ge=1, le=200),
    ) -> dict[str, Any]:
        try:
            return store.list_photos(
                album_id=album_id,
                year_month=year_month,
                photo_day=photo_day,
                location=location,
                camera_model=camera_model,
                focal_length=focal_length,
                query=query,
                hide_paired_raw=hide_paired_raw,
                only_with_3d=only_with_3d,
                only_live=only_live,
                media_type=media_type,
                library_id=library_id,
                offset=offset,
                limit=limit,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/photos")
    def list_all_photos(
        album_id: str = "all",
        year_month: str | None = None,
        photo_day: str | None = None,
        location: str | None = None,
        camera_model: str | None = None,
        focal_length: str | None = None,
        query: str = "",
        hide_paired_raw: bool = True,
        only_with_3d: bool = False,
        only_live: bool = False,
        media_type: str = "all",
        library_id: str | None = None,
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=48, ge=1, le=200),
    ) -> dict[str, Any]:
        return list_album_photos(
            album_id=album_id,
            year_month=year_month,
            photo_day=photo_day,
            location=location,
            camera_model=camera_model,
            focal_length=focal_length,
            query=query,
            hide_paired_raw=hide_paired_raw,
            only_with_3d=only_with_3d,
            only_live=only_live,
            media_type=media_type,
            library_id=library_id,
            offset=offset,
            limit=limit,
        )

    @app.get("/api/v1/photos/{photo_id}/video")
    def photo_video_stream(photo_id: int, request: Request) -> Response:
        rec = store.get_photo(photo_id)
        if rec is None or rec["trashed"]:
            raise HTTPException(status_code=404, detail="Video not found")
        src = Path(rec["file_path"])
        try:
            video_path, media_type = get_or_build_video_stream(src, store.live_cache_dir)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return stream_file_with_range(video_path, media_type, request)

    @app.get("/api/v1/photos/{photo_id}/detail")
    def photo_detail(photo_id: int) -> dict[str, Any]:
        rec = store.enrich_photo_exif(photo_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Photo not found")
        return {"photo": rec}

    @app.get("/api/v1/photos/{photo_id}/live")
    def photo_live_video(photo_id: int) -> FileResponse:
        live_src = store.get_live_video_path(photo_id)
        if live_src is None:
            raise HTTPException(status_code=404, detail="Live Photo video not found")
        try:
            out_path, media_type = get_or_build_live_mp4(live_src, store.live_cache_dir)
            return FileResponse(
                out_path,
                media_type=media_type,
                headers={"Cache-Control": "public, max-age=86400"},
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/photos/{photo_id}/thumb")
    def photo_thumb(photo_id: int, max_edge: int = Query(default=384, ge=64, le=1024)) -> Response:
        rec = store.get_photo(photo_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Photo not found")
        src = Path(rec["trash_path"] if (rec["trashed"] and rec["trash_path"]) else rec["file_path"])
        try:
            thumb = get_or_build_thumbnail(src, store.thumbs_dir, max_edge=max_edge)
            return FileResponse(
                thumb,
                media_type="image/jpeg",
                headers={"Cache-Control": "public, max-age=86400"},
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception:
            icon = "🎬" if rec.get("media_kind") == "video" else "🖼️"
            svg = (
                f'<svg xmlns="http://www.w3.org/2000/svg" width="240" height="240" viewBox="0 0 240 240">'
                f'<rect width="240" height="240" fill="#101724"/>'
                f'<text x="120" y="118" text-anchor="middle" font-size="44">{icon}</text>'
                f'<text x="120" y="156" text-anchor="middle" fill="#94a3b8" font-size="13" font-family="sans-serif">无法预览 (空文件/损坏)</text>'
                f"</svg>"
            )
            return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/api/v1/photos/{photo_id}/view")
    def photo_view(photo_id: int, max_edge: int = Query(default=2048, ge=720, le=3840)) -> FileResponse:
        rec = store.get_photo(photo_id)
        if rec is None or rec["trashed"]:
            raise HTTPException(status_code=404, detail="Photo not found")
        src = Path(rec["file_path"])
        try:
            view_file = get_or_build_view_image(src, store.view_cache_dir, max_edge=max_edge)
            vkind = _sniff_image_kind(view_file)
            mtype = "image/png" if vkind == "png" else ("image/webp" if vkind == "webp" else "image/jpeg")
            return FileResponse(
                view_file,
                media_type=mtype,
                headers={"Cache-Control": "public, max-age=86400"},
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/photos/{photo_id}/original")
    def photo_original(photo_id: int, convert_for_3d: bool = False) -> Response:
        rec = store.get_photo(photo_id)
        if rec is None or rec["trashed"]:
            raise HTTPException(status_code=404, detail="Photo not found")
        src = Path(rec["file_path"])
        if not src.is_file():
            raise HTTPException(status_code=404, detail="Photo file missing on disk")
        ext = src.suffix.lower()
        sniffed = _sniff_image_kind(src)
        if convert_for_3d and (ext in ({".heic", ".heif"} | RAW_EXTS) or sniffed not in {"jpeg", "png", "webp"}):
            try:
                jpg_bytes = convert_to_jpeg_bytes(src, quality=95)
                out_name = f"{src.stem}.jpg"
                return Response(
                    content=jpg_bytes,
                    media_type="image/jpeg",
                    headers={"Content-Disposition": f'inline; filename="{out_name}"'},
                )
            except Exception as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return FileResponse(src, filename=src.name)

    @app.post("/api/v1/photos/star")
    def star_photos(req: StarRequest) -> dict[str, Any]:
        cnt = store.set_starred(req.photo_ids, starred=req.starred)
        return {"updated": cnt, "starred": req.starred}

    @app.post("/api/v1/photos/batch-delete")
    def batch_delete_photos(req: BatchDeleteRequest) -> dict[str, Any]:
        res = store.batch_delete_photos(
            req.photo_ids,
            delete_paired_raw=req.delete_paired_raw,
            permanent=req.permanent,
        )
        return {"result": res, "stats": store.get_stats()}

    @app.post("/api/v1/photos/transfer")
    def transfer_photos(req: PhotoTransferRequest) -> dict[str, Any]:
        if not req.photo_ids:
            raise HTTPException(status_code=400, detail="未选择任何文件")
        if req.background or len(req.photo_ids) > 12:
            def run_job(ctx):
                return store.transfer_photos(
                    req.photo_ids,
                    req.target_dir,
                    mode=req.mode,
                    register_target_library=req.register_target_library,
                    target_library_label=req.target_library_label,
                    target_source_kind=req.target_source_kind,
                    progress_cb=lambda cur, tot, msg: ctx.update(processed=cur, total=tot, step=msg),
                )

            task = task_mgr.submit(
                "photo_transfer",
                f"跨盘{'移动' if req.mode != 'copy' else '复制'} {len(req.photo_ids)} 项到 {req.target_dir}",
                run_job,
                total=len(req.photo_ids),
            )
            return {"queued": True, "task": task}
        try:
            res = store.transfer_photos(
                req.photo_ids,
                req.target_dir,
                mode=req.mode,
                register_target_library=req.register_target_library,
                target_library_label=req.target_library_label,
                target_source_kind=req.target_source_kind,
            )
            return {"queued": False, "result": res, "stats": store.get_stats()}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Trash Management ---

    @app.get("/api/v1/trash")
    def list_trash(
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=60, ge=1, le=200),
    ) -> dict[str, Any]:
        return store.list_photos(trashed=True, hide_paired_raw=False, offset=offset, limit=limit)

    @app.post("/api/v1/trash/restore")
    def restore_trash(req: PhotoIdsRequest) -> dict[str, Any]:
        res = store.restore_trashed_photos(req.photo_ids)
        return {"result": res, "stats": store.get_stats()}

    @app.post("/api/v1/trash/purge")
    def purge_trash(req: PhotoIdsRequest) -> dict[str, Any]:
        res = store.purge_trash(req.photo_ids or None)
        return {"result": res, "stats": store.get_stats()}

    @app.get("/api/v1/trash/pending-ro")
    def list_pending_ro() -> dict[str, Any]:
        items = store.list_pending_ro_deletes()
        return {"total": len(items), "items": items}

    @app.post("/api/v1/trash/pending-ro/execute")
    def execute_pending_ro() -> dict[str, Any]:
        res = store.execute_pending_ro_deletes()
        return {"result": res, "stats": store.get_stats()}

    @app.delete("/api/v1/trash/pending-ro")
    def clear_pending_ro() -> dict[str, Any]:
        cleared = store.clear_pending_ro_deletes()
        return {"cleared": cleared}

    # --- Duplicates & Deduplication API ---

    @app.get("/api/v1/duplicates/summary")
    def get_duplicates_summary() -> dict[str, Any]:
        return store.get_duplicate_summary()

    @app.get("/api/v1/duplicates")
    def list_duplicates(
        kind: str = Query(default="all"),
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=20, ge=1, le=500),
    ) -> dict[str, Any]:
        clean_kind = kind if kind in ("all", "exact", "name_copy") else "all"
        return store.list_duplicates(kind=clean_kind, offset=offset, limit=limit)

    @app.post("/api/v1/duplicates/scan")
    def scan_duplicate_hashes(batch_size: int = Query(default=2000, ge=10, le=10000)) -> dict[str, Any]:
        return store.scan_duplicate_hashes(batch_size=batch_size)

    @app.post("/api/v1/duplicates/batch-resolve")
    def batch_resolve_duplicates(req: BatchDeleteRequest) -> dict[str, Any]:
        res = store.batch_delete_photos(
            req.photo_ids,
            delete_paired_raw=req.delete_paired_raw,
            permanent=req.permanent,
        )
        return {"result": res, "summary": store.get_duplicate_summary(), "stats": store.get_stats()}

    @app.post("/api/v1/duplicates/resolve-all")
    def resolve_all_duplicates(req: ResolveAllDuplicatesRequest) -> dict[str, Any]:
        clean_kind = req.kind if req.kind in ("all", "exact", "name_copy") else "all"
        plan = store.collect_redundant_photo_ids(kind=clean_kind)
        photo_ids: list[int] = plan["photo_ids"]
        if not photo_ids:
            return {
                "queued": False,
                "target_count": 0,
                "group_count": 0,
                "reclaimable_bytes": 0,
                "result": {"physical_moved": 0, "trashed_count": 0},
                "summary": store.get_duplicate_summary(),
                "stats": store.get_stats(),
            }

        if req.background or len(photo_ids) > 150:
            action_label = "全库永久清理" if req.permanent else "全库移入回收站"

            def run_job(ctx):
                chunk_size = 80
                total_cnt = len(photo_ids)
                moved_total = 0
                failed_total = 0
                for start_i in range(0, total_cnt, chunk_size):
                    if ctx.is_cancelled():
                        break
                    chunk = photo_ids[start_i : start_i + chunk_size]
                    ctx.update(
                        processed=start_i,
                        total=total_cnt,
                        step=f"正在{action_label} ({start_i + len(chunk)}/{total_cnt})...",
                    )
                    res_part = store.batch_delete_photos(
                        chunk,
                        delete_paired_raw=req.delete_paired_raw,
                        permanent=req.permanent,
                    )
                    moved_total += int(res_part.get("physical_moved") or res_part.get("trashed_count") or len(chunk))
                    failed_total += len(res_part.get("errors") or [])
                ctx.update(processed=total_cnt, total=total_cnt, step=f"{action_label}完成：处理 {moved_total} 项")
                return {
                    "kind": clean_kind,
                    "permanent": req.permanent,
                    "group_count": plan["group_count"],
                    "reclaimable_bytes": plan["reclaimable_bytes"],
                    "physical_moved": moved_total,
                    "failed": failed_total,
                }

            task = task_mgr.submit(
                "duplicates_resolve_all",
                f"重复照片{action_label} ({len(photo_ids)} 张 / {plan['group_count']} 组)",
                run_job,
                total=len(photo_ids),
            )
            return {
                "queued": True,
                "task": task,
                "target_count": len(photo_ids),
                "group_count": plan["group_count"],
                "reclaimable_bytes": plan["reclaimable_bytes"],
            }

        res = store.batch_delete_photos(
            photo_ids,
            delete_paired_raw=req.delete_paired_raw,
            permanent=req.permanent,
        )
        return {
            "queued": False,
            "target_count": len(photo_ids),
            "group_count": plan["group_count"],
            "reclaimable_bytes": plan["reclaimable_bytes"],
            "result": res,
            "summary": store.get_duplicate_summary(),
            "stats": store.get_stats(),
        }

    # --- 3D Models & Edited Video Artifacts API ---

    @app.post("/api/v1/artifacts", status_code=201)
    async def upload_artifact(
        files: Annotated[list[UploadFile], File(description="3D .ply、预览图或导出的 MP4/GIF 文件")],
        artifact_kind: Annotated[str, Form()] = "model_3d",
        method: Annotated[str, Form()] = "",
        title: Annotated[str, Form()] = "",
        notes: Annotated[str, Form()] = "",
        job_id: Annotated[str | None, Form()] = None,
        source_photo_id: Annotated[int | None, Form()] = None,
        parent_artifact_id: Annotated[str | None, Form()] = None,
        roles_json: Annotated[str, Form()] = "{}",
        metrics_json: Annotated[str, Form()] = "{}",
        script_json: Annotated[str, Form()] = "{}",
    ) -> dict[str, Any]:
        roles: dict[str, str] = {}
        try:
            roles = json.loads(roles_json or "{}")
            metrics = json.loads(metrics_json or "{}")
            script = json.loads(script_json or "{}")
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid JSON metadata: {exc}") from exc

        payloads: list[tuple[str, bytes, str]] = []
        for up in files:
            fname = up.filename or "artifact.bin"
            content = await up.read()
            role = roles.get(fname) or _infer_role_from_name(fname)
            payloads.append((fname, content, role))

        try:
            art = store.save_artifact(
                uploaded_files=payloads,
                artifact_kind=artifact_kind,
                method=method,
                title=title,
                notes=notes,
                job_id=job_id,
                source_photo_id=source_photo_id,
                parent_artifact_id=parent_artifact_id,
                metrics=metrics,
                script=script,
            )
            return {"artifact": art}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/artifacts")
    def list_artifacts(
        source_photo_id: int | None = None,
        artifact_kind: str | None = None,
        method: str | None = None,
        query: str = "",
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=300),
    ) -> dict[str, Any]:
        return store.list_artifacts(
            source_photo_id=source_photo_id,
            artifact_kind=artifact_kind,
            method=method,
            query=query,
            limit=limit,
            offset=offset,
        )

    @app.get("/api/v1/artifacts/{artifact_id}")
    def get_artifact(artifact_id: str) -> dict[str, Any]:
        art = store.get_artifact(artifact_id)
        if art is None:
            raise HTTPException(status_code=404, detail=f"Artifact not found: {artifact_id}")
        return {"artifact": art}

    @app.get("/api/v1/artifacts/{artifact_id}/files/{filename}")
    def serve_artifact_file(artifact_id: str, filename: str, download: bool = False) -> FileResponse:
        try:
            fpath = store.get_artifact_file_path(artifact_id, filename)
            ext = fpath.suffix.lower()
            media_types = {
                ".ply": "application/octet-stream",
                ".mp4": "video/mp4",
                ".gif": "image/gif",
                ".png": "image/png",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".json": "application/json",
            }
            mtype = media_types.get(ext, "application/octet-stream")
            headers = {"Cache-Control": "public, max-age=86400"}
            if download:
                return FileResponse(fpath, media_type=mtype, filename=fpath.name, headers=headers)
            return FileResponse(fpath, media_type=mtype, headers=headers)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/artifacts/batch-delete")
    def batch_delete_artifacts(req: ArtifactIdsRequest) -> dict[str, Any]:
        res = store.delete_artifacts(req.artifact_ids)
        return {"result": res, "stats": store.get_stats()}

    @app.delete("/api/v1/artifacts/{artifact_id}")
    def delete_artifact(artifact_id: str) -> dict[str, Any]:
        res = store.delete_artifacts([artifact_id])
        if res["deleted"] == 0:
            raise HTTPException(status_code=404, detail=f"Artifact not found: {artifact_id}")
        return {"deleted": True, "artifact_id": artifact_id}

    register_media_center_routes(app, store)

    if (static_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(static_dir / "assets")), name="assets")
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/manifest.webmanifest")
    def serve_pwa_manifest() -> Response:
        manifest = {
            "name": "飞牛空间相册 & 影视中心",
            "short_name": "飞牛空间",
            "description": "个人 NAS 空间相册、3D 影像与影视中心",
            "start_url": "/",
            "display": "standalone",
            "background_color": "#0b1120",
            "theme_color": "#0f172a",
            "icons": [
                {"src": "/pwa-icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any maskable"},
            ],
        }
        return Response(
            content=json.dumps(manifest, ensure_ascii=False),
            media_type="application/manifest+json; charset=utf-8",
            headers={"Cache-Control": "public, max-age=3600"},
        )

    @app.get("/pwa-icon.svg")
    def serve_pwa_icon() -> Response:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
            '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
            '<stop offset="0%" stop-color="#2563eb"/><stop offset="100%" stop-color="#7c3aed"/>'
            '</linearGradient></defs>'
            '<rect width="512" height="512" rx="112" fill="url(#g)"/>'
            '<circle cx="256" cy="240" r="108" fill="none" stroke="#fff" stroke-width="26"/>'
            '<circle cx="256" cy="240" r="44" fill="#38bdf8"/>'
            '<rect x="148" y="378" width="216" height="32" rx="16" fill="#fff" opacity="0.9"/>'
            '</svg>'
        )
        return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/sw.js")
    def serve_pwa_sw() -> Response:
        # Minimal network-pass-through Service Worker enabling desktop/Android PWA install prompt without stale cache traps
        sw_js = (
            "self.addEventListener('install', () => self.skipWaiting());\n"
            "self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));\n"
            "self.addEventListener('fetch', () => {});\n"
        )
        return Response(
            content=sw_js,
            media_type="application/javascript; charset=utf-8",
            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
        )

    @app.get("/splat-viewer", response_class=HTMLResponse)
    @app.get("/splat-viewer.html", response_class=HTMLResponse)
    def serve_splat_viewer() -> HTMLResponse:
        viewer = static_dir / "splat_viewer.html"
        if not viewer.is_file():
            raise HTTPException(status_code=404, detail="3DGS viewer splat_viewer.html not found")
        return HTMLResponse(viewer.read_text(encoding="utf-8"))

    @app.get("/", response_class=HTMLResponse)
    def serve_ui() -> HTMLResponse:
        idx = static_dir / "index.html"
        if not idx.is_file():
            raise HTTPException(status_code=404, detail="UI index.html not found")
        # 前端每次部署都会换 hash 资源、并清掉旧 chunk：index.html 绝不能进缓存，
        # 否则浏览器/代理会拿着旧页面去请求已被删除的旧 bundle，
        # 表现成「代码明明改了，线上还是老样子」。带 hash 的资源本身可以长缓存。
        return HTMLResponse(
            idx.read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
        )

    return app


def _infer_role_from_name(filename: str) -> str:
    low = filename.lower()
    if low.endswith(".ply"):
        return "ply"
    if low.endswith("_center.png"):
        return "preview_center"
    if low.endswith("_depth.png"):
        return "preview_depth"
    if low.endswith("_parallax_strip.png"):
        return "preview_strip"
    if low.endswith("_parallax.gif"):
        return "preview_gif"
    if low.endswith("_poster.png"):
        return "export_poster"
    if low.endswith(".mp4"):
        return "export_video"
    if low.endswith(".gif"):
        return "export_gif"
    if low.endswith(".json"):
        return "script_or_metrics"
    return "other"


def main() -> None:
    configure_logging()
    host = os.environ.get("SPATIAL_ALBUM_HOST", "0.0.0.0")
    port = int(os.environ.get("SPATIAL_ALBUM_PORT", "8810"))
    logger.info("Starting Spatial Album server on %s:%s", host, port)
    app = create_album_app()
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()

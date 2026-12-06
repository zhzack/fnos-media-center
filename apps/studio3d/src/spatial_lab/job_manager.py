"""Background job queue, execution adapters, and persistent job state for the 3D API."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from spatial_lab.album_client import RemoteAlbumClient
from spatial_lab.catalog import CatalogStore
from spatial_lab.dataset_prep import SUPPORTED_IMAGE_EXTENSIONS, prepare_image_folder
from spatial_lab.env_check import detect_torch
from spatial_lab.gaussian_preview import (
    CameraScript,
    generate_parallax_previews,
    render_camera_script,
)
from spatial_lab.methods import MethodSpec, list_available_methods
from spatial_lab.nas_photos import NasPhotoManager, apply_normalized_crop_to_file, parse_crop_rect, save_image_as_jpeg
from spatial_lab.ply_inspector import inspect_ply

ALLOWED_PLY_EXTENSIONS = {".ply"}
ALLOWED_UPLOAD_IMAGE_EXTENSIONS = SUPPORTED_IMAGE_EXTENSIONS | {".heic"}


@dataclass
class JobRecord:
    """Persistent metadata for a single 3D generation API job."""

    job_id: str
    method: str
    status: str  # "queued" | "running" | "completed" | "failed"
    created_at: str
    started_at: str | None = None
    finished_at: str | None = None
    message: str = "任务已进入队列"
    input_files: list[str] = field(default_factory=list)
    options: dict[str, Any] = field(default_factory=dict)
    outputs: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def sanitize_filename(raw_name: str, fallback: str = "upload.bin") -> str:
    """Strip directory parts and unsafe characters while preserving valid extension."""
    raw_path = Path(raw_name or fallback)
    ext = re.sub(r"[^A-Za-z0-9.]", "", raw_path.suffix).lower()
    if ext and not ext.startswith("."):
        ext = "." + ext
    stem = re.sub(r"[^A-Za-z0-9_-]", "_", raw_path.stem)
    if not stem.strip("._-"):
        fb_path = Path(fallback)
        stem = fb_path.stem or "upload"
        if not ext:
            ext = fb_path.suffix
    return f"{stem}{ext}"


class JobManager:
    """Manage 3D generation job persistence, validation, and per-device worker queues."""

    def __init__(
        self,
        project_root: Path,
        methods_provider: Callable[[Path, bool], list[MethodSpec]] = list_available_methods,
        custom_runner: Callable[[JobRecord, Path, Path], dict[str, Any]] | None = None,
        catalog: CatalogStore | None = None,
        nas_manager: NasPhotoManager | None = None,
        album_client: RemoteAlbumClient | None = None,
    ) -> None:
        self.project_root = project_root.resolve()
        self.jobs_root = self.project_root / "outputs" / "api_jobs"
        self.jobs_root.mkdir(parents=True, exist_ok=True)
        self._methods_provider = methods_provider
        self._custom_runner = custom_runner
        self.catalog = catalog or CatalogStore(self.project_root)
        self.nas_manager = nas_manager or NasPhotoManager(self.project_root)
        self.album_client = album_client or RemoteAlbumClient(self.project_root)
        self._lock = threading.Lock()
        self._executors = {
            "local_gpu": ThreadPoolExecutor(max_workers=1, thread_name_prefix="spatial-local-gpu"),
            "remote_mac": ThreadPoolExecutor(max_workers=1, thread_name_prefix="spatial-mac-m4"),
            "cpu": ThreadPoolExecutor(max_workers=2, thread_name_prefix="spatial-cpu"),
        }
        self._jobs: dict[str, JobRecord] = {}
        self._load_existing_jobs()
        self.catalog.sync_existing_workspace()

    def _job_json_path(self, job_id: str) -> Path:
        return self.jobs_root / job_id / "job.json"

    def _save_job(self, record: JobRecord) -> None:
        job_dir = self.jobs_root / record.job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        self._job_json_path(record.job_id).write_text(
            json.dumps(record.to_dict(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _load_existing_jobs(self) -> None:
        for meta_path in sorted(self.jobs_root.glob("*/job.json")):
            try:
                raw = json.loads(meta_path.read_text(encoding="utf-8"))
                record = JobRecord(**raw)
                if record.status in {"queued", "running"}:
                    record.status = "failed"
                    record.error = "服务在任务完成前重启，任务已中止"
                    record.message = "服务重启导致中断"
                    self._save_job(record)
                self._jobs[record.job_id] = record
            except Exception:
                continue

    def get_methods(self, force_refresh: bool = False) -> list[MethodSpec]:
        return self._methods_provider(self.project_root, force_refresh)

    def list_jobs(self) -> list[JobRecord]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)

    def get_job(self, job_id: str) -> JobRecord | None:
        with self._lock:
            return self._jobs.get(job_id)

    def delete_job(self, job_id: str) -> bool:
        with self._lock:
            record = self._jobs.get(job_id)
            if record is None:
                return False
            if record.status in {"queued", "running"}:
                raise RuntimeError("不能删除正在运行或排队中的任务")
            del self._jobs[job_id]

        job_dir = self.jobs_root / job_id
        if job_dir.exists():
            shutil.rmtree(job_dir, ignore_errors=True)
        self.catalog.delete_generation(job_id, delete_files=False)
        return True

    def _file_url(self, file_path: Path) -> str:
        rel = file_path.resolve().relative_to(self.project_root).as_posix()
        return f"/files/{rel}"

    def _resolve_sharp_target(self, method_id: str, methods_by_id: dict[str, MethodSpec]) -> str:
        if method_id != "sharp-auto":
            return method_id
        if methods_by_id.get("sharp-mac-m4") and methods_by_id["sharp-mac-m4"].available:
            return "sharp-mac-m4"
        if methods_by_id.get("sharp-win-rocm") and methods_by_id["sharp-win-rocm"].available:
            return "sharp-win-rocm"
        raise RuntimeError("没有任何可用的方案 1 推理后端（Mac M4 或 Windows RX 9070 XT 均不可用）")

    def submit_job(
        self,
        method_id: str,
        uploaded_files: list[tuple[str, bytes]] | None = None,
        nas_refs: list[str] | None = None,
        source_ids: list[str] | None = None,
        render_preview: bool = True,
        max_edge: int = 1600,
        preview_max_edge: int = 720,
        notes: str = "",
        tags: list[str] | None = None,
        publish_to_album: bool = True,
        crop: dict[str, float] | str | None = None,
    ) -> JobRecord:
        """Validate uploads, NAS refs, or existing source_ids, persist inputs, and enqueue job."""
        crop_rect = parse_crop_rect(crop) if crop is not None else None
        methods = {m.id: m for m in self.get_methods(force_refresh=False)}
        spec = methods.get(method_id)
        if spec is None:
            raise LookupError(f"未知的生成形式: {method_id}")
        if not spec.available:
            raise PermissionError(spec.unavailable_reason or f"生成形式 {method_id} 当前不可用")

        up_list = list(uploaded_files or [])
        nas_list = [r for r in (nas_refs or []) if r and r.strip()]
        src_list = [s for s in (source_ids or []) if s and s.strip()]
        total_inputs = len(up_list) + len(nas_list) + len(src_list)

        if not (spec.min_files <= total_inputs <= spec.max_files):
            raise ValueError(
                f"{spec.name} 需要 {spec.min_files}～{spec.max_files} 个文件，当前收到 {total_inputs} 个"
            )

        allowed_exts = ALLOWED_PLY_EXTENSIONS if spec.input_kind == "ply" else ALLOWED_UPLOAD_IMAGE_EXTENSIONS
        job_id = uuid.uuid4().hex[:12]
        job_dir = self.jobs_root / job_id
        input_dir = job_dir / "inputs"
        output_dir = job_dir / "outputs"
        input_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        saved_names: list[str] = []
        linked_source_ids: list[str] = []
        item_idx = 0
        try:
            for orig_name, content in up_list:
                item_idx += 1
                if not content:
                    raise ValueError(f"上传文件为空: {orig_name}")
                clean_name = sanitize_filename(orig_name, fallback=f"input_{item_idx}")
                ext = Path(clean_name).suffix.lower()
                if ext not in allowed_exts:
                    raise ValueError(
                        f"文件 {orig_name} 格式不支持（允许: {', '.join(sorted(allowed_exts))}）"
                    )
                target_name = f"{item_idx:03d}_{clean_name}" if total_inputs > 1 else clean_name
                saved_path = input_dir / target_name
                saved_path.write_bytes(content)
                if ext in (".heic", ".heif"):
                    jpg_path = saved_path.with_suffix(".jpg")
                    save_image_as_jpeg(saved_path, jpg_path, quality=95)
                    saved_path.unlink(missing_ok=True)
                    saved_path = jpg_path
                    target_name = jpg_path.name
                crop_dims: tuple[int, int] | None = None
                if crop_rect and spec.input_kind == "image":
                    saved_path, cw, ch = apply_normalized_crop_to_file(saved_path, crop_rect)
                    target_name = saved_path.name
                    crop_dims = (cw, ch)
                saved_names.append(target_name)
                src_rec = self.catalog.register_source_file(
                    saved_path,
                    display_name=Path(orig_name or clean_name).name,
                    origin_type="upload",
                    origin_ref=orig_name or clean_name,
                    width=crop_dims[0] if crop_dims else None,
                    height=crop_dims[1] if crop_dims else None,
                    cache_copy=(spec.input_kind == "image"),
                )
                linked_source_ids.append(src_rec["source_id"])

            for ref in nas_list:
                item_idx += 1
                if ref.startswith("album:"):
                    try:
                        photo_id = int(ref.split(":", 1)[1])
                    except ValueError as exc:
                        raise ValueError(f"非法的飞牛相册照片引用: {ref}") from exc
                    try:
                        mat_path, meta = self.album_client.download_photo_for_job(photo_id, input_dir)
                    except Exception as exc:
                        raise LookupError(f"通过飞牛空间相册 API 获取照片失败 ({ref}): {exc}") from exc
                else:
                    try:
                        mat_path, meta = self.nas_manager.materialize_photo_for_job(ref, input_dir)
                    except (FileNotFoundError, KeyError) as exc:
                        raise LookupError(f"NAS 照片不可用 ({ref}): {exc}") from exc
                ext = mat_path.suffix.lower()
                if ext not in allowed_exts:
                    raise ValueError(
                        f"NAS 文件 {mat_path.name} 格式不支持（允许: {', '.join(sorted(allowed_exts))}）"
                    )
                clean_name = sanitize_filename(mat_path.name, fallback=f"nas_{item_idx}{ext}")
                target_name = f"{item_idx:03d}_{clean_name}" if total_inputs > 1 else clean_name
                final_path = input_dir / target_name
                if mat_path != final_path:
                    mat_path.replace(final_path)
                crop_w = meta.get("width")
                crop_h = meta.get("height")
                if crop_rect and spec.input_kind == "image":
                    final_path, crop_w, crop_h = apply_normalized_crop_to_file(final_path, crop_rect)
                    target_name = final_path.name
                saved_names.append(target_name)
                src_rec = self.catalog.register_source_file(
                    final_path,
                    display_name=str(meta.get("display_name") or final_path.name),
                    origin_type="nas_photos",
                    origin_ref=str(meta.get("origin_ref") or ref),
                    nas_photo_id=meta.get("nas_photo_id"),
                    album_name=meta.get("album_name"),
                    taken_at=meta.get("taken_at"),
                    camera_model=meta.get("camera_model"),
                    width=crop_w,
                    height=crop_h,
                    cache_copy=True,
                )
                linked_source_ids.append(src_rec["source_id"])

            for sid in src_list:
                item_idx += 1
                cached_path = self.catalog.get_source_cached_file(sid)
                if cached_path is None:
                    raise LookupError(f"未找到可复用的源素材: {sid}")
                ext = cached_path.suffix.lower()
                if ext not in allowed_exts:
                    raise ValueError(
                        f"源素材 {cached_path.name} 格式不支持当前方案（允许: {', '.join(sorted(allowed_exts))}）"
                    )
                clean_name = sanitize_filename(cached_path.name, fallback=f"source_{item_idx}{ext}")
                target_name = f"{item_idx:03d}_{clean_name}" if total_inputs > 1 else clean_name
                final_path = input_dir / target_name
                shutil.copy2(cached_path, final_path)
                if crop_rect and spec.input_kind == "image":
                    final_path, cw, ch = apply_normalized_crop_to_file(final_path, crop_rect)
                    target_name = final_path.name
                    src_rec = self.catalog.register_source_file(
                        final_path,
                        display_name=final_path.name,
                        origin_type="upload",
                        origin_ref=f"{sid}#crop",
                        width=cw,
                        height=ch,
                        cache_copy=True,
                    )
                    linked_source_ids.append(src_rec["source_id"])
                else:
                    linked_source_ids.append(sid)
                saved_names.append(target_name)
        except Exception:
            shutil.rmtree(job_dir, ignore_errors=True)
            raise

        resolved_method = self._resolve_sharp_target(method_id, methods) if method_id == "sharp-auto" else method_id
        record = JobRecord(
            job_id=job_id,
            method=method_id,
            status="queued",
            created_at=datetime.now(timezone.utc).isoformat(),
            message=f"已加入队列（执行节点: {resolved_method}）",
            input_files=saved_names,
            options={
                "resolved_method": resolved_method,
                "render_preview": render_preview,
                "max_edge": max_edge,
                "preview_max_edge": preview_max_edge,
                "source_ids": linked_source_ids,
                "nas_refs": nas_list,
                "notes": notes,
                "publish_to_album": bool(publish_to_album),
                **({"crop": crop_rect} if crop_rect else {}),
            },
        )
        with self._lock:
            self._jobs[job_id] = record
            self._save_job(record)

        self.catalog.upsert_generation(
            job_id=job_id,
            requested_method=method_id,
            resolved_method=resolved_method,
            category=spec.category,
            status=record.status,
            message=record.message,
            options=record.options,
            output_dir_rel=job_dir.relative_to(self.project_root).as_posix(),
            source_ids=linked_source_ids,
            created_at=record.created_at,
            notes=notes,
            tags=tags,
        )

        queue_key = (
            "remote_mac"
            if (
                (resolved_method == "sharp-mac-m4" and platform.system() != "Darwin")
                or (resolved_method == "ply-preview" and not self._can_render_locally())
            )
            else ("cpu" if resolved_method == "ply-preview" else "local_gpu")
        )
        self._executors[queue_key].submit(self._run_job_wrapper, job_id, resolved_method, input_dir, output_dir)
        return record

    def submit_script_render_job(
        self,
        *,
        ply_url_or_path: str,
        script_payload: dict[str, Any],
        parent_job_id: str | None = None,
        source_ids: list[str] | None = None,
        notes: str = "",
        custom_device: str = "auto",
        publish_to_album: bool = True,
        parent_album_artifact_id: str | None = None,
    ) -> JobRecord:
        """Enqueue a non-destructive camera-script MP4/GIF render referencing an existing `.ply` read-only."""
        clean_ref = (ply_url_or_path or "").strip()
        if clean_ref.startswith("/files/"):
            clean_ref = clean_ref[len("/files/") :].lstrip("/")
        cand_path = Path(clean_ref)
        resolved_ply = (cand_path if cand_path.is_absolute() else (self.project_root / clean_ref)).resolve()
        if not resolved_ply.is_relative_to(self.project_root) or not resolved_ply.is_file():
            raise LookupError(f"未找到目标 .ply 文件: {ply_url_or_path}")
        if resolved_ply.suffix.lower() != ".ply":
            raise ValueError(f"仅支持基于 .ply 模型导出运镜视频/GIF，当前文件为: {resolved_ply.name}")

        script = CameraScript.from_dict(script_payload)
        rel_ply = resolved_ply.relative_to(self.project_root).as_posix()

        linked_source_ids = [s for s in (source_ids or []) if s]
        resolved_parent_album_id = parent_album_artifact_id
        if parent_job_id:
            parent = self.catalog.get_generation(parent_job_id)
            if parent:
                if not linked_source_ids:
                    linked_source_ids = [
                        s["source_id"] for s in (parent.get("sources") or []) if s.get("source_id")
                    ]
                if not resolved_parent_album_id:
                    resolved_parent_album_id = parent.get("album_artifact_id")

        job_id = uuid.uuid4().hex[:12]
        job_dir = self.jobs_root / job_id
        input_dir = job_dir / "inputs"
        output_dir = job_dir / "outputs"
        input_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        note_text = notes.strip() or script.notes or f"基于 {resolved_ply.name} 运镜导出（{script.output_format.upper()}）"
        options = {
            "resolved_method": "ply-script-render",
            "source_ply_rel": rel_ply,
            "parent_job_id": parent_job_id,
            "parent_album_artifact_id": resolved_parent_album_id,
            "source_ids": linked_source_ids,
            "camera_script": script.to_dict(),
            "device": custom_device,
            "notes": note_text,
            "publish_to_album": bool(publish_to_album),
        }
        record = JobRecord(
            job_id=job_id,
            method="ply-script-render",
            status="queued",
            created_at=datetime.now(timezone.utc).isoformat(),
            message="已加入运镜脚本非破坏性导出队列",
            input_files=[rel_ply],
            options=options,
        )
        with self._lock:
            self._jobs[job_id] = record
            self._save_job(record)

        self.catalog.upsert_generation(
            job_id=job_id,
            requested_method="ply-script-render",
            resolved_method="ply-script-render",
            category="edit_export",
            status=record.status,
            message=record.message,
            options=record.options,
            output_dir_rel=job_dir.relative_to(self.project_root).as_posix(),
            source_ids=linked_source_ids,
            created_at=record.created_at,
            notes=note_text,
            tags=["camera-script", script.output_format],
        )

        queue_key = "local_gpu" if self._can_render_locally() else "remote_mac"
        self._executors[queue_key].submit(
            self._run_job_wrapper, job_id, "ply-script-render", input_dir, output_dir
        )
        return record

    def _run_job_wrapper(self, job_id: str, resolved_method: str, input_dir: Path, output_dir: Path) -> None:
        with self._lock:
            record = self._jobs[job_id]
            record.status = "running"
            record.started_at = datetime.now(timezone.utc).isoformat()
            record.message = f"正在执行 {resolved_method}..."
            self._save_job(record)
        self.catalog.upsert_generation(
            job_id=job_id,
            requested_method=record.method,
            resolved_method=resolved_method,
            status="running",
            message=record.message,
            options=record.options,
            started_at=record.started_at,
        )

        try:
            if self._custom_runner is not None:
                result_payload = self._custom_runner(record, input_dir, output_dir)
            else:
                result_payload = self._execute_method(record, resolved_method, input_dir, output_dir)

            with self._lock:
                record.status = "completed"
                record.finished_at = datetime.now(timezone.utc).isoformat()
                record.message = "生成完成"
                record.outputs = result_payload.get("outputs", {})
                record.metrics = result_payload.get("metrics", {})
                self._save_job(record)
            self.catalog.upsert_generation(
                job_id=job_id,
                requested_method=record.method,
                resolved_method=resolved_method,
                status="completed",
                message=record.message,
                options=record.options,
                metrics=record.metrics,
                outputs=record.outputs,
                finished_at=record.finished_at,
            )

            cfg = self.album_client.load_config()
            if cfg.base_url and cfg.auto_publish and bool(record.options.get("publish_to_album", True)):
                try:
                    art = self.publish_job_to_album(job_id)
                    with self._lock:
                        record = self._jobs[job_id]
                        record.message = f"生成完成 · 已自动归档到飞牛相册 ({art['artifact_id']})"
                        self._save_job(record)
                    self.catalog.upsert_generation(
                        job_id=job_id,
                        requested_method=record.method,
                        resolved_method=resolved_method,
                        status="completed",
                        message=record.message,
                        options=record.options,
                        metrics=record.metrics,
                        album_artifact_id=art["artifact_id"],
                        finished_at=record.finished_at,
                    )
                except Exception as pub_exc:
                    with self._lock:
                        record = self._jobs[job_id]
                        record.metrics = {**record.metrics, "album_publish_error": str(pub_exc)}
                        record.message = f"生成完成（本地已保存；回传飞牛相册失败: {pub_exc}）"
                        self._save_job(record)
                    self.catalog.upsert_generation(
                        job_id=job_id,
                        requested_method=record.method,
                        resolved_method=resolved_method,
                        status="completed",
                        message=record.message,
                        options=record.options,
                        metrics=record.metrics,
                        finished_at=record.finished_at,
                    )
        except Exception as exc:
            with self._lock:
                record.status = "failed"
                record.finished_at = datetime.now(timezone.utc).isoformat()
                record.error = str(exc)
                record.message = f"执行失败: {exc}"
                self._save_job(record)
            self.catalog.upsert_generation(
                job_id=job_id,
                requested_method=record.method,
                resolved_method=resolved_method,
                status="failed",
                message=record.message,
                error=record.error,
                options=record.options,
                finished_at=record.finished_at,
            )

    def _collect_output_urls(self, output_dir: Path, stem: str) -> dict[str, Any]:
        files: dict[str, Any] = {}
        ply_path = output_dir / f"{stem}.ply"
        if ply_path.is_file():
            files["ply_url"] = self._file_url(ply_path)

        preview_map = {
            "center_url": f"{stem}_center.png",
            "depth_url": f"{stem}_depth.png",
            "strip_url": f"{stem}_parallax_strip.png",
            "parallax_gif_url": f"{stem}_parallax.gif",
            "metrics_url": f"{stem}_metrics.json",
        }
        for key, fname in preview_map.items():
            fpath = output_dir / fname
            if fpath.is_file():
                files[key] = self._file_url(fpath)

        all_files = []
        for p in sorted(output_dir.iterdir()):
            if p.is_file():
                all_files.append(
                    {
                        "name": p.name,
                        "url": self._file_url(p),
                        "size_bytes": p.stat().st_size,
                    }
                )
        files["all_files"] = all_files
        return files

    @staticmethod
    def _can_render_locally() -> bool:
        """Return True when local Python runtime can run PyTorch + plyfile Gaussian rendering."""
        if not detect_torch().installed:
            return False
        try:
            import plyfile  # noqa: F401
        except ImportError:
            return False
        return True

    @staticmethod
    def _run_mac_ssh_task(
        job_id: str,
        upload_files: list[Path],
        build_remote_cmd: Callable[[str, str, str], str],
        output_dir: Path,
        timeout: int = 300,
    ) -> None:
        """Upload input files to LAN Mac mini M4, execute an MPS command, and pull outputs back."""
        mac_host = os.environ.get("SPATIAL_LAB_MAC_HOST", "mac").strip()
        mac_dir = os.environ.get("SPATIAL_LAB_MAC_DIR", "~/spatial-3d-lab").strip()
        remote_tmp = f"{mac_dir}/.api_tmp/{job_id}"
        remote_in_dir = f"{remote_tmp}/in"
        remote_out = f"{remote_tmp}/out"

        try:
            subprocess.run(
                ["ssh", mac_host, f"mkdir -p {remote_in_dir} {remote_out}"],
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
            for local_file in upload_files:
                subprocess.run(
                    ["scp", str(local_file), f"{mac_host}:{remote_in_dir}/{local_file.name}"],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
            run_cmd = build_remote_cmd(mac_dir, remote_in_dir, remote_out)
            proc = subprocess.run(
                ["ssh", mac_host, run_cmd],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"Mac SSH exit {proc.returncode}")

            subprocess.run(
                ["scp", "-r", f"{mac_host}:{remote_out}/.", str(output_dir)],
                check=True,
                capture_output=True,
                text=True,
                timeout=180,
            )
        finally:
            subprocess.run(
                ["ssh", "-o", "ConnectTimeout=5", mac_host, f"rm -rf {remote_tmp}"],
                capture_output=True,
                text=True,
                timeout=15,
            )

    def _execute_method(
        self,
        record: JobRecord,
        resolved_method: str,
        input_dir: Path,
        output_dir: Path,
    ) -> dict[str, Any]:
        if resolved_method == "ply-script-render":
            rel_ply = str(record.options.get("source_ply_rel") or "")
            src_ply = (self.project_root / rel_ply).resolve()
            if not src_ply.is_file() or not src_ply.is_relative_to(self.project_root):
                raise FileNotFoundError(f"只读源 .ply 不存在: {rel_ply}")
            script = CameraScript.from_dict(record.options.get("camera_script") or {})
            device = str(record.options.get("device") or "auto")
            stem = f"{src_ply.stem}_script"

            if self._can_render_locally():
                render_res = render_camera_script(
                    src_ply,
                    output_dir,
                    script,
                    stem=stem,
                    device=device,
                )
                metrics: dict[str, Any] = {
                    "platform": f"script-render ({render_res.get('device', 'auto')})",
                    "render_sec": render_res.get("render_sec"),
                    "frame_count": render_res.get("frame_count"),
                    "fps": render_res.get("fps"),
                    "width": render_res.get("width"),
                    "height": render_res.get("height"),
                    "source_ply_rel": rel_ply,
                }
            else:
                req_json = input_dir / f"{stem}_script_req.json"
                req_json.write_text(json.dumps(script.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
                self._run_mac_ssh_task(
                    record.job_id,
                    [src_ply, req_json],
                    lambda mac_dir, r_in, r_out: (
                        f"cd {mac_dir} && {mac_dir}/.venv/bin/python ./platforms/macos-m4/run_preview_mps.py "
                        f"script -i {r_in}/{src_ply.name} -s {r_in}/{req_json.name} -o {r_out} --stem {stem}"
                    ),
                    output_dir,
                    timeout=360,
                )
                metrics_path = output_dir / f"{stem}_metrics.json"
                metrics = json.loads(metrics_path.read_text(encoding="utf-8")) if metrics_path.is_file() else {}
                metrics["source_ply_rel"] = rel_ply

            outputs: dict[str, Any] = {}
            all_files = []
            for p in sorted(output_dir.iterdir()):
                if not p.is_file():
                    continue
                url = self._file_url(p)
                all_files.append({"name": p.name, "url": url, "size_bytes": p.stat().st_size})
                if p.name.endswith(".mp4"):
                    outputs["video_url"] = url
                elif p.name.endswith(".gif"):
                    outputs["gif_url"] = url
                elif p.name.endswith("_script.json"):
                    outputs["script_url"] = url
                elif p.name.endswith("_poster.png"):
                    outputs["poster_url"] = url
            outputs["all_files"] = all_files
            (output_dir / f"{stem}_metrics.json").write_text(
                json.dumps(metrics, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            return {"outputs": outputs, "metrics": metrics}

        render_preview = bool(record.options.get("render_preview", True))
        preview_max_edge = int(record.options.get("preview_max_edge", 720))
        input_path = input_dir / record.input_files[0]
        stem = input_path.stem

        if resolved_method == "sharp-win-rocm":
            script = self.project_root / "platforms" / "windows-rocm" / "run_sharp_rocm.py"
            ckpt = self.project_root / "models" / "sharp_2572gikvuh.pt"
            cmd = [sys.executable, str(script), "-i", str(input_path), "-o", str(output_dir), "-c", str(ckpt)]
            if not render_preview:
                cmd.append("--no-preview")
            env = os.environ.copy()
            env.setdefault("MIOPEN_FIND_MODE", "FAST")
            proc = subprocess.run(cmd, cwd=str(self.project_root), env=env, capture_output=True, text=True, timeout=600)
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"Exit code {proc.returncode}")
            metrics = json.loads((output_dir / f"{stem}_metrics.json").read_text(encoding="utf-8"))
            return {"outputs": self._collect_output_urls(output_dir, stem), "metrics": metrics}

        if resolved_method == "sharp-mac-m4":
            if platform.system() == "Darwin":
                script = self.project_root / "platforms" / "macos-m4" / "run_sharp_mps.py"
                ckpt = self.project_root / "models" / "sharp_2572gikvuh.pt"
                cmd = [sys.executable, str(script), "-i", str(input_path), "-o", str(output_dir), "-c", str(ckpt)]
                if not render_preview:
                    cmd.append("--no-preview")
                proc = subprocess.run(cmd, cwd=str(self.project_root), capture_output=True, text=True, timeout=300)
                if proc.returncode != 0:
                    raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f"Exit code {proc.returncode}")
                metrics = json.loads((output_dir / f"{stem}_metrics.json").read_text(encoding="utf-8"))
                return {"outputs": self._collect_output_urls(output_dir, stem), "metrics": metrics}

            no_prev_flag = "" if render_preview else " --no-preview"
            self._run_mac_ssh_task(
                record.job_id,
                [input_path],
                lambda mac_dir, r_in, r_out: (
                    f"cd {mac_dir} && {mac_dir}/.venv/bin/python ./platforms/macos-m4/run_sharp_mps.py "
                    f"-i {r_in}/{input_path.name} -o {r_out} -c ./models/sharp_2572gikvuh.pt{no_prev_flag}"
                ),
                output_dir,
                timeout=300,
            )

            metrics_path = output_dir / f"{stem}_metrics.json"
            metrics = json.loads(metrics_path.read_text(encoding="utf-8")) if metrics_path.is_file() else {}
            return {"outputs": self._collect_output_urls(output_dir, stem), "metrics": metrics}

        if resolved_method == "ply-preview":
            target_ply = output_dir / input_path.name
            shutil.copy2(input_path, target_ply)
            if self._can_render_locally():
                ply_report = inspect_ply(target_ply).to_dict()
                if render_preview:
                    generate_parallax_previews(
                        target_ply,
                        output_dir,
                        stem=stem,
                        device="auto",
                        preview_max_edge=preview_max_edge,
                    )
                metrics = {"platform": "local-preview", "ply_report": ply_report}
                (output_dir / f"{stem}_metrics.json").write_text(
                    json.dumps(metrics, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
            else:
                no_prev_flag = "" if render_preview else " --no-preview"
                self._run_mac_ssh_task(
                    record.job_id,
                    [target_ply],
                    lambda mac_dir, r_in, r_out: (
                        f"cd {mac_dir} && {mac_dir}/.venv/bin/python ./platforms/macos-m4/run_preview_mps.py "
                        f"preview -i {r_in}/{target_ply.name} -o {r_out} --stem {stem} --max-edge {preview_max_edge}{no_prev_flag}"
                    ),
                    output_dir,
                    timeout=180,
                )
                metrics_path = output_dir / f"{stem}_metrics.json"
                metrics = json.loads(metrics_path.read_text(encoding="utf-8")) if metrics_path.is_file() else {}
            return {"outputs": self._collect_output_urls(output_dir, stem), "metrics": metrics}

        if resolved_method == "colmap-brush-3dgs":
            max_edge = int(record.options.get("max_edge", 1600))
            scene_dir = output_dir / "colmap_scene"
            images_dir = scene_dir / "images"
            prepare_image_folder(input_dir, images_dir, max_edge=max_edge)
            if platform.system() == "Windows":
                sfm_script = self.project_root / "scripts" / "run_colmap_sfm.ps1"
                subprocess.run(
                    ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(sfm_script), "-DatasetPath", str(scene_dir)],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=1200,
                )
            else:
                sfm_script = self.project_root / "scripts" / "run_colmap_sfm.sh"
                subprocess.run(["bash", str(sfm_script), str(scene_dir)], check=True, capture_output=True, text=True, timeout=1200)

            dense_dir = scene_dir / "dense"
            subprocess.run(
                ["brush", str(dense_dir), "--export-every", "5000"],
                cwd=str(output_dir),
                check=True,
                capture_output=True,
                text=True,
                timeout=1800,
            )
            exported = sorted(output_dir.rglob("*.ply"), key=lambda p: p.stat().st_mtime, reverse=True)
            if exported:
                final_ply = output_dir / "scene.ply"
                if exported[0] != final_ply:
                    shutil.copy2(exported[0], final_ply)
                if render_preview:
                    generate_parallax_previews(final_ply, output_dir, stem="scene", device="auto", preview_max_edge=preview_max_edge)
            return {"outputs": self._collect_output_urls(output_dir, "scene"), "metrics": {"platform": "colmap-brush"}}

        raise RuntimeError(f"暂未实现该后端执行器: {resolved_method}")

    def publish_job_to_album(self, job_id: str) -> dict[str, Any]:
        """Upload a completed job's `.ply` / previews / rendered video back to the fnOS Album App."""
        gen = self.catalog.get_generation(job_id)
        record = self.get_job(job_id)
        if gen is None and record is None:
            raise LookupError(f"未找到任务记录: {job_id}")

        status = (gen.get("status") if gen else record.status) or ""
        if status not in {"completed", "succeeded"}:
            raise ValueError(f"任务 {job_id} 尚未完成（当前状态: {status}）")

        resolved_method = (
            (gen.get("resolved_method") or gen.get("requested_method"))
            if gen
            else str(record.options.get("resolved_method") or record.method)
        )
        is_video_export = resolved_method == "ply-script-render"
        artifact_kind = "video_export" if is_video_export else "model_3d"

        role_by_catalog_kind = {
            "ply": "ply",
            "export_video": "export_video",
            "export_gif": "export_gif",
            "center_png": "preview_center",
            "strip_png": "preview_strip",
            "parallax_gif": "preview_gif",
            "poster_png": "export_poster",
            "depth_png": "preview_depth",
            "camera_script": "script_or_metrics",
            "metrics_json": "script_or_metrics",
        }
        role_by_output_key = [
            ("ply_url", "ply"),
            ("video_url", "export_video"),
            ("gif_url", "export_gif"),
            ("center_url", "preview_center"),
            ("strip_url", "preview_strip"),
            ("parallax_gif_url", "preview_gif"),
            ("poster_url", "export_poster"),
            ("depth_url", "preview_depth"),
            ("script_url", "script_or_metrics"),
            ("metrics_url", "script_or_metrics"),
        ]

        file_paths: list[tuple[Path, str]] = []
        seen_paths: set[Path] = set()
        if gen and gen.get("artifacts"):
            for art in gen["artifacts"]:
                rel = str(art.get("rel_path") or "").lstrip("/")
                if not rel:
                    continue
                fpath = (self.project_root / rel).resolve()
                if fpath.is_file() and fpath.is_relative_to(self.project_root) and fpath not in seen_paths:
                    seen_paths.add(fpath)
                    role = role_by_catalog_kind.get(str(art.get("kind") or ""), "other")
                    file_paths.append((fpath, role))

        if not file_paths and record is not None:
            outs = record.outputs or {}
            for key, role in role_by_output_key:
                val = outs.get(key)
                if not isinstance(val, str) or not val:
                    continue
                clean_rel = val[len("/files/") :].lstrip("/") if val.startswith("/files/") else val.lstrip("/")
                fpath = (self.project_root / clean_rel).resolve()
                if fpath.is_file() and fpath.is_relative_to(self.project_root) and fpath not in seen_paths:
                    seen_paths.add(fpath)
                    file_paths.append((fpath, role))

        if not file_paths:
            raise FileNotFoundError(f"任务 {job_id} 没有可上传到相册的产物文件")

        sources = (gen.get("sources") if gen else []) or []
        source_photo_id = next(
            (int(s["nas_photo_id"]) for s in sources if s.get("nas_photo_id") is not None),
            None,
        )
        src_name = str(sources[0].get("display_name") or "") if sources else ""
        if not src_name and record and record.input_files:
            src_name = Path(record.input_files[0]).name
        title = (
            f"{Path(src_name).stem or job_id} · 运镜导出"
            if is_video_export
            else (Path(src_name).stem or job_id)
        )

        opts = (gen.get("options") if gen else None) or (record.options if record else {})
        parent_artifact_id = opts.get("parent_album_artifact_id")
        if not parent_artifact_id and opts.get("parent_job_id"):
            pgen = self.catalog.get_generation(str(opts["parent_job_id"]))
            if pgen:
                parent_artifact_id = pgen.get("album_artifact_id")

        art = self.album_client.publish_artifact(
            file_paths=file_paths,
            artifact_kind=artifact_kind,
            method=resolved_method,
            title=title,
            notes=str((gen.get("notes") if gen else None) or opts.get("notes") or ""),
            job_id=job_id,
            source_photo_id=source_photo_id,
            parent_artifact_id=str(parent_artifact_id) if parent_artifact_id else None,
            metrics=(gen.get("metrics") if gen else None) or (record.metrics if record else {}),
            script=opts.get("camera_script") if is_video_export else None,
        )
        self.catalog.set_generation_album_artifact(job_id, art["artifact_id"])
        with self._lock:
            mem_rec = self._jobs.get(job_id)
            if mem_rec is not None:
                mem_rec.outputs = {**mem_rec.outputs, "album_artifact_id": art["artifact_id"]}
                mem_rec.metrics.pop("album_publish_error", None)
                self._save_job(mem_rec)
        return art

    def shutdown(self) -> None:
        for ex in self._executors.values():
            ex.shutdown(wait=False)

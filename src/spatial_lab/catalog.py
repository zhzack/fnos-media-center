"""Persistent Source -> Method -> Artifacts mapping & generation history catalog.

Stores relational metadata in `<project_root>/outputs/catalog/history.db` (SQLite WAL)
so every uploaded, sample, or fnOS NAS photo tracks:
- source identity & origin (`upload`, `nas_photos`, `sample`) + cached thumbnail & input copy
- all generation runs executed on that source across methods (`sharp-mac-m4`, `sharp-win-rocm`, ...)
- all produced artifacts (`.ply`, preview renders, parallax GIFs, depth maps, etc.)
- searchable/filterable history management with notes, tags, pinning, and cleanup.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ARTIFACT_SPECS: dict[str, tuple[str, str, str]] = {
    "ply_url": ("ply", "3D 高斯点云 (.ply)", "ply"),
    "center_url": ("preview_center", "主视角渲染", "png"),
    "depth_url": ("preview_depth", "相对深度图", "png"),
    "strip_url": ("preview_strip", "三视角视差条", "png"),
    "parallax_gif_url": ("preview_gif", "摆动视差 GIF", "gif"),
    "video_url": ("export_video", "运镜演示视频 (.mp4)", "mp4"),
    "gif_url": ("export_gif", "运镜演示动图 (.gif)", "gif"),
    "script_url": ("camera_script", "运镜脚本 (.json)", "json"),
    "poster_url": ("export_poster", "运镜封面帧 (.png)", "png"),
}

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def compute_sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def _safe_filename(name: str, fallback: str = "input.bin") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(name).name).strip()
    return cleaned or fallback


def _probe_image_dimensions(image_path: Path) -> tuple[int | None, int | None]:
    try:
        from PIL import Image, ImageOps

        with Image.open(image_path) as img:
            oriented = ImageOps.exif_transpose(img)
            return int(oriented.width), int(oriented.height)
    except Exception:
        return None, None


def _write_thumbnail(source_path: Path, thumb_path: Path, max_edge: int = 480) -> bool:
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        from PIL import Image, ImageOps

        with Image.open(source_path) as img:
            oriented = ImageOps.exif_transpose(img)
            if oriented.mode not in ("RGB", "L"):
                oriented = oriented.convert("RGB")
            elif oriented.mode == "L":
                oriented = oriented.convert("RGB")
            oriented.thumbnail((max_edge, max_edge))
            oriented.save(thumb_path, format="JPEG", quality=86)
        return True
    except Exception:
        return False


class CatalogStore:
    """SQLite-backed Source <-> Generation <-> Artifact index and history manager."""

    def __init__(self, project_root: Path) -> None:
        self.project_root = Path(project_root).resolve()
        self.catalog_dir = self.project_root / "outputs" / "catalog"
        self.sources_dir = self.catalog_dir / "sources"
        self.db_path = self.catalog_dir / "history.db"
        self.sources_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sources (
                    source_id TEXT PRIMARY KEY,
                    sha256 TEXT UNIQUE NOT NULL,
                    display_name TEXT NOT NULL,
                    origin_type TEXT NOT NULL,
                    origin_ref TEXT,
                    nas_photo_id INTEGER,
                    album_name TEXT,
                    file_size INTEGER,
                    width INTEGER,
                    height INTEGER,
                    taken_at TEXT,
                    camera_model TEXT,
                    preview_relpath TEXT,
                    cached_relpath TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS generations (
                    job_id TEXT PRIMARY KEY,
                    requested_method TEXT NOT NULL,
                    resolved_method TEXT,
                    category TEXT,
                    status TEXT NOT NULL,
                    message TEXT,
                    error TEXT,
                    options_json TEXT NOT NULL DEFAULT '{}',
                    metrics_json TEXT NOT NULL DEFAULT '{}',
                    notes TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    output_dir_rel TEXT,
                    album_artifact_id TEXT,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT
                );

                CREATE TABLE IF NOT EXISTS generation_sources (
                    job_id TEXT NOT NULL,
                    source_id TEXT NOT NULL,
                    role_index INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (job_id, source_id),
                    FOREIGN KEY (job_id) REFERENCES generations(job_id) ON DELETE CASCADE,
                    FOREIGN KEY (source_id) REFERENCES sources(source_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS artifacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    label TEXT NOT NULL,
                    rel_path TEXT NOT NULL,
                    format TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (job_id) REFERENCES generations(job_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_gen_created ON generations(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_gen_status ON generations(status);
                CREATE INDEX IF NOT EXISTS idx_gs_source ON generation_sources(source_id);
                CREATE INDEX IF NOT EXISTS idx_art_job ON artifacts(job_id);
                """
            )
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(generations)").fetchall()}
            if "album_artifact_id" not in cols:
                conn.execute("ALTER TABLE generations ADD COLUMN album_artifact_id TEXT")

    def _to_rel_posix(self, path: Path) -> str:
        resolved = path.resolve()
        try:
            return resolved.relative_to(self.project_root).as_posix()
        except ValueError:
            return str(resolved)

    def _url_to_rel_path(self, value: str) -> str | None:
        if not value:
            return None
        if value.startswith("/files/"):
            return value[len("/files/") :].lstrip("/")
        candidate = Path(value)
        if candidate.is_absolute():
            return self._to_rel_posix(candidate)
        return value.lstrip("/")

    def register_source_file(
        self,
        file_path: Path,
        *,
        display_name: str | None = None,
        origin_type: str = "upload",
        origin_ref: str | None = None,
        nas_photo_id: int | None = None,
        album_name: str | None = None,
        taken_at: str | None = None,
        camera_model: str | None = None,
        width: int | None = None,
        height: int | None = None,
        cache_copy: bool = True,
    ) -> dict[str, Any]:
        """Register or update a source photo in the persistent catalog."""
        src_path = Path(file_path).resolve()
        if not src_path.is_file():
            raise FileNotFoundError(f"Source file not found: {src_path}")

        sha256 = compute_sha256_file(src_path)
        source_id = f"src_{sha256[:16]}"
        clean_name = _safe_filename(display_name or src_path.name)
        file_size = src_path.stat().st_size
        now = _utc_now_iso()

        if width is None or height is None:
            pw, ph = _probe_image_dimensions(src_path)
            width = width or pw
            height = height or ph

        asset_dir = self.sources_dir / source_id
        asset_dir.mkdir(parents=True, exist_ok=True)

        cached_rel: str | None = None
        if cache_copy:
            cached_target = asset_dir / clean_name
            if not cached_target.exists() or cached_target.stat().st_size != file_size:
                if src_path != cached_target.resolve():
                    shutil.copy2(src_path, cached_target)
            cached_rel = self._to_rel_posix(cached_target)
        elif src_path.is_relative_to(self.project_root):
            cached_rel = self._to_rel_posix(src_path)

        thumb_target = asset_dir / "thumb.jpg"
        preview_rel: str | None = None
        if thumb_target.is_file() or _write_thumbnail(src_path, thumb_target):
            preview_rel = self._to_rel_posix(thumb_target)
        elif cached_rel:
            preview_rel = cached_rel

        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM sources WHERE source_id = ?", (source_id,)
            ).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO sources (
                        source_id, sha256, display_name, origin_type, origin_ref,
                        nas_photo_id, album_name, file_size, width, height,
                        taken_at, camera_model, preview_relpath, cached_relpath,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        source_id,
                        sha256,
                        clean_name,
                        origin_type,
                        origin_ref,
                        nas_photo_id,
                        album_name,
                        file_size,
                        width,
                        height,
                        taken_at,
                        camera_model,
                        preview_rel,
                        cached_rel,
                        now,
                        now,
                    ),
                )
            else:
                # Preserve stronger metadata if upgrading origin info (e.g. nas_photos)
                next_origin = existing["origin_type"]
                next_ref = existing["origin_ref"]
                if origin_type == "nas_photos" or (
                    existing["origin_type"] == "upload" and origin_type != "upload"
                ):
                    next_origin = origin_type
                    next_ref = origin_ref or existing["origin_ref"]
                conn.execute(
                    """
                    UPDATE sources SET
                        display_name = COALESCE(NULLIF(?, ''), display_name),
                        origin_type = ?,
                        origin_ref = COALESCE(?, origin_ref),
                        nas_photo_id = COALESCE(?, nas_photo_id),
                        album_name = COALESCE(?, album_name),
                        file_size = COALESCE(?, file_size),
                        width = COALESCE(?, width),
                        height = COALESCE(?, height),
                        taken_at = COALESCE(?, taken_at),
                        camera_model = COALESCE(?, camera_model),
                        preview_relpath = COALESCE(?, preview_relpath),
                        cached_relpath = COALESCE(?, cached_relpath),
                        updated_at = ?
                    WHERE source_id = ?
                    """,
                    (
                        clean_name,
                        next_origin,
                        next_ref,
                        nas_photo_id,
                        album_name,
                        file_size,
                        width,
                        height,
                        taken_at,
                        camera_model,
                        preview_rel,
                        cached_rel,
                        now,
                        source_id,
                    ),
                )
            row = conn.execute(
                "SELECT * FROM sources WHERE source_id = ?", (source_id,)
            ).fetchone()
            return self._serialize_source_row(row)

    def get_source(self, source_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM sources WHERE source_id = ?", (source_id,)
            ).fetchone()
            return self._serialize_source_row(row) if row else None

    def get_source_cached_file(self, source_id: str) -> Path | None:
        src = self.get_source(source_id)
        if not src:
            return None
        for key in ("cached_relpath", "preview_relpath"):
            rel = src.get(key)
            if rel:
                cand = (self.project_root / rel).resolve()
                if cand.is_file():
                    return cand
        return None

    def upsert_generation(
        self,
        *,
        job_id: str,
        requested_method: str,
        resolved_method: str | None = None,
        category: str | None = None,
        status: str,
        message: str = "",
        error: str | None = None,
        options: dict[str, Any] | None = None,
        metrics: dict[str, Any] | None = None,
        output_dir_rel: str | None = None,
        source_ids: list[str] | None = None,
        outputs: dict[str, Any] | None = None,
        created_at: str | None = None,
        started_at: str | None = None,
        finished_at: str | None = None,
        notes: str | None = None,
        tags: list[str] | None = None,
        album_artifact_id: str | None = None,
    ) -> dict[str, Any]:
        """Insert or update a generation run, its linked sources, and its output artifacts."""
        now = _utc_now_iso()
        opts_json = json.dumps(options or {}, ensure_ascii=False)
        metrics_json = json.dumps(metrics or {}, ensure_ascii=False)
        tags_json = json.dumps(tags or [], ensure_ascii=False)

        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT job_id, notes, tags_json, pinned, created_at FROM generations WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if existing is None:
                conn.execute(
                    """
                    INSERT INTO generations (
                        job_id, requested_method, resolved_method, category, status,
                        message, error, options_json, metrics_json, notes, tags_json,
                        pinned, output_dir_rel, album_artifact_id, created_at, started_at, finished_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job_id,
                        requested_method,
                        resolved_method,
                        category,
                        status,
                        message,
                        error,
                        opts_json,
                        metrics_json,
                        notes or "",
                        tags_json,
                        0,
                        output_dir_rel,
                        album_artifact_id,
                        created_at or now,
                        started_at,
                        finished_at,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE generations SET
                        requested_method = ?,
                        resolved_method = COALESCE(?, resolved_method),
                        category = COALESCE(?, category),
                        status = ?,
                        message = ?,
                        error = ?,
                        options_json = ?,
                        metrics_json = ?,
                        output_dir_rel = COALESCE(?, output_dir_rel),
                        album_artifact_id = COALESCE(?, album_artifact_id),
                        started_at = COALESCE(?, started_at),
                        finished_at = COALESCE(?, finished_at)
                    WHERE job_id = ?
                    """,
                    (
                        requested_method,
                        resolved_method,
                        category,
                        status,
                        message,
                        error,
                        opts_json,
                        metrics_json,
                        output_dir_rel,
                        album_artifact_id,
                        started_at,
                        finished_at,
                        job_id,
                    ),
                )

            if source_ids is not None:
                conn.execute("DELETE FROM generation_sources WHERE job_id = ?", (job_id,))
                for idx, sid in enumerate(source_ids):
                    conn.execute(
                        "INSERT OR IGNORE INTO generation_sources (job_id, source_id, role_index) VALUES (?, ?, ?)",
                        (job_id, sid, idx),
                    )

            if outputs:
                conn.execute("DELETE FROM artifacts WHERE job_id = ?", (job_id,))
                for key, val in outputs.items():
                    if not isinstance(val, str) or key == "ply_path":
                        continue
                    rel_path = self._url_to_rel_path(val)
                    if not rel_path:
                        continue
                    kind, label, fmt = ARTIFACT_SPECS.get(
                        key,
                        (key.removesuffix("_url"), key, Path(rel_path).suffix.lstrip(".") or "bin"),
                    )
                    full_path = (self.project_root / rel_path).resolve()
                    size_bytes = full_path.stat().st_size if full_path.is_file() else 0
                    conn.execute(
                        """
                        INSERT INTO artifacts (job_id, kind, label, rel_path, format, size_bytes, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (job_id, kind, label, rel_path, fmt, size_bytes, now),
                    )

            return self._fetch_generation_locked(conn, job_id) or {"job_id": job_id}

    def update_generation_meta(
        self,
        job_id: str,
        *,
        notes: str | None = None,
        tags: list[str] | None = None,
        pinned: bool | None = None,
    ) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT job_id, notes, tags_json, pinned FROM generations WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if existing is None:
                return None
            next_notes = notes if notes is not None else existing["notes"]
            next_tags = json.dumps(tags, ensure_ascii=False) if tags is not None else existing["tags_json"]
            next_pinned = (1 if pinned else 0) if pinned is not None else existing["pinned"]
            conn.execute(
                "UPDATE generations SET notes = ?, tags_json = ?, pinned = ? WHERE job_id = ?",
                (next_notes, next_tags, next_pinned, job_id),
            )
            return self._fetch_generation_locked(conn, job_id)

    def set_generation_album_artifact(
        self, job_id: str, album_artifact_id: str | None
    ) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT job_id FROM generations WHERE job_id = ?", (job_id,)
            ).fetchone()
            if existing is None:
                return None
            conn.execute(
                "UPDATE generations SET album_artifact_id = ? WHERE job_id = ?",
                (album_artifact_id, job_id),
            )
            return self._fetch_generation_locked(conn, job_id)

    def get_generation(self, job_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            return self._fetch_generation_locked(conn, job_id)

    def list_history(
        self,
        *,
        source_id: str | None = None,
        method: str | None = None,
        status: str | None = None,
        origin_type: str | None = None,
        query: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """List generation history entries with linked sources and artifacts."""
        clauses: list[str] = []
        params: list[Any] = []

        if method:
            clauses.append("(g.requested_method = ? OR g.resolved_method = ?)")
            params.extend([method, method])
        if status:
            clauses.append("g.status = ?")
            params.append(status)
        if source_id:
            clauses.append(
                "EXISTS (SELECT 1 FROM generation_sources gs WHERE gs.job_id = g.job_id AND gs.source_id = ?)"
            )
            params.append(source_id)
        if origin_type:
            clauses.append(
                """
                EXISTS (
                    SELECT 1 FROM generation_sources gs
                    JOIN sources s ON s.source_id = gs.source_id
                    WHERE gs.job_id = g.job_id AND s.origin_type = ?
                )
                """
            )
            params.append(origin_type)
        if query:
            like = f"%{query.strip()}%"
            clauses.append(
                """
                (
                    g.job_id LIKE ? OR g.notes LIKE ? OR g.requested_method LIKE ? OR g.resolved_method LIKE ?
                    OR EXISTS (
                        SELECT 1 FROM generation_sources gs
                        JOIN sources s ON s.source_id = gs.source_id
                        WHERE gs.job_id = g.job_id AND (s.display_name LIKE ? OR s.album_name LIKE ? OR s.origin_ref LIKE ?)
                    )
                )
                """
            )
            params.extend([like] * 7)

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

        with self._lock, self._connect() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM generations g {where_sql}", tuple(params)
            ).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT g.job_id FROM generations g
                {where_sql}
                ORDER BY g.pinned DESC, g.created_at DESC
                LIMIT ? OFFSET ?
                """,
                tuple(params + [max(1, min(limit, 500)), max(0, offset)]),
            ).fetchall()
            items = [
                item
                for r in rows
                if (item := self._fetch_generation_locked(conn, r["job_id"])) is not None
            ]
        return {"total": total, "items": items}

    def list_source_mappings(
        self,
        *,
        origin_type: str | None = None,
        query: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Return Source -> Methods -> Artifacts grouped map per source photo."""
        clauses: list[str] = []
        params: list[Any] = []
        if origin_type:
            clauses.append("s.origin_type = ?")
            params.append(origin_type)
        if query:
            like = f"%{query.strip()}%"
            clauses.append("(s.display_name LIKE ? OR s.origin_ref LIKE ? OR s.album_name LIKE ?)")
            params.extend([like, like, like])
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

        with self._lock, self._connect() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM sources s {where_sql}", tuple(params)).fetchone()[0]
            src_rows = conn.execute(
                f"""
                SELECT s.* FROM sources s
                {where_sql}
                ORDER BY s.updated_at DESC
                LIMIT ?
                """,
                tuple(params + [max(1, min(limit, 500))]),
            ).fetchall()

            mapped: list[dict[str, Any]] = []
            for srow in src_rows:
                source_dict = self._serialize_source_row(srow)
                run_rows = conn.execute(
                    """
                    SELECT g.job_id FROM generations g
                    JOIN generation_sources gs ON gs.job_id = g.job_id
                    WHERE gs.source_id = ?
                    ORDER BY g.pinned DESC, g.created_at DESC
                    """,
                    (srow["source_id"],),
                ).fetchall()
                runs: list[dict[str, Any]] = []
                methods_used: list[str] = []
                artifact_count = 0
                for rr in run_rows:
                    run_item = self._fetch_generation_locked(conn, rr["job_id"], include_sources=False)
                    if run_item is None:
                        continue
                    runs.append(run_item)
                    mname = run_item.get("resolved_method") or run_item.get("requested_method")
                    if mname and mname not in methods_used:
                        methods_used.append(mname)
                    artifact_count += len(run_item.get("artifacts", []))

                source_dict["run_count"] = len(runs)
                source_dict["artifact_count"] = artifact_count
                source_dict["methods_used"] = methods_used
                source_dict["runs"] = runs
                mapped.append(source_dict)

        return {"total": total, "items": mapped}

    def list_ply_gallery(
        self,
        *,
        origin_type: str | None = None,
        query: str | None = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        """Return all completed 3D `.ply` results formatted as a browsable album + derived script exports."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT g.job_id
                FROM generations g
                JOIN artifacts a ON a.job_id = g.job_id AND a.kind = 'ply'
                WHERE g.status IN ('completed', 'succeeded')
                ORDER BY g.pinned DESC, g.created_at DESC
                LIMIT ?
                """,
                (max(1, min(limit, 500)),),
            ).fetchall()
            all_ply_jobs = [
                item
                for r in rows
                if (item := self._fetch_generation_locked(conn, r["job_id"])) is not None
            ]

            export_rows = conn.execute(
                """
                SELECT g.job_id
                FROM generations g
                WHERE g.requested_method = 'ply-script-render' AND g.status IN ('completed', 'succeeded')
                ORDER BY g.created_at DESC
                """
            ).fetchall()
            export_jobs = [
                item
                for r in export_rows
                if (item := self._fetch_generation_locked(conn, r["job_id"])) is not None
            ]

        exports_by_parent: dict[str, list[dict[str, Any]]] = {}
        exports_by_ply: dict[str, list[dict[str, Any]]] = {}
        for exp in export_jobs:
            opts = exp.get("options") or {}
            p_jid = opts.get("parent_job_id")
            p_ply = opts.get("source_ply_rel")
            if p_jid:
                exports_by_parent.setdefault(str(p_jid), []).append(exp)
            if p_ply:
                exports_by_ply.setdefault(str(p_ply), []).append(exp)

        q_lower = (query or "").strip().lower()
        gallery_items: list[dict[str, Any]] = []
        for gen in all_ply_jobs:
            arts = {a["kind"]: a for a in gen.get("artifacts", [])}
            ply_art = arts.get("ply")
            if not ply_art or not ply_art.get("exists"):
                continue

            sources = gen.get("sources") or []
            primary_src = sources[0] if sources else None
            if origin_type and (not primary_src or primary_src.get("origin_type") != origin_type):
                continue

            title = (
                primary_src["display_name"]
                if primary_src and primary_src.get("display_name")
                else Path(ply_art["rel_path"]).name
            )
            subtitle_parts = [
                gen.get("resolved_method") or gen.get("requested_method"),
                f"{ply_art['size_mb']} MB",
            ]
            if gen.get("notes"):
                subtitle_parts.append(gen["notes"])

            if q_lower:
                haystack = " ".join(
                    [
                        title,
                        gen["job_id"],
                        str(gen.get("notes") or ""),
                        str(gen.get("resolved_method") or ""),
                        str(primary_src.get("album_name") if primary_src else ""),
                    ]
                ).lower()
                if q_lower not in haystack:
                    continue

            thumb_url = (
                (arts["preview_center"]["url"] if "preview_center" in arts else None)
                or (primary_src.get("preview_url") if primary_src else None)
                or (arts["preview_strip"]["url"] if "preview_strip" in arts else None)
            )
            derived = list(exports_by_parent.get(gen["job_id"], []))
            seen_exp_ids = {d["job_id"] for d in derived}
            for exp in exports_by_ply.get(ply_art["rel_path"], []):
                if exp["job_id"] not in seen_exp_ids:
                    derived.append(exp)

            gallery_items.append(
                {
                    "job_id": gen["job_id"],
                    "title": title,
                    "subtitle": " · ".join(str(x) for x in subtitle_parts if x),
                    "method": gen.get("resolved_method") or gen.get("requested_method"),
                    "created_at": gen.get("created_at"),
                    "pinned": gen.get("pinned", False),
                    "notes": gen.get("notes", ""),
                    "metrics": gen.get("metrics", {}),
                    "ply_url": ply_art["url"],
                    "ply_rel_path": ply_art["rel_path"],
                    "ply_size_mb": ply_art["size_mb"],
                    "thumb_url": thumb_url,
                    "center_url": arts["preview_center"]["url"] if "preview_center" in arts else None,
                    "depth_url": arts["preview_depth"]["url"] if "preview_depth" in arts else None,
                    "strip_url": arts["preview_strip"]["url"] if "preview_strip" in arts else None,
                    "parallax_gif_url": arts["preview_gif"]["url"] if "preview_gif" in arts else None,
                    "source": primary_src,
                    "source_ids": [s["source_id"] for s in sources],
                    "derived_exports": derived,
                }
            )

        return {"total": len(gallery_items), "items": gallery_items}

    def delete_generation(self, job_id: str, delete_files: bool = True) -> dict[str, Any] | None:
        """Delete a generation run from catalog and optionally remove its job output directory."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT job_id, output_dir_rel FROM generations WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if row is None:
                return None
            out_rel = row["output_dir_rel"]
            conn.execute("DELETE FROM generations WHERE job_id = ?", (job_id,))

        deleted_dir = False
        if delete_files and out_rel:
            target = (self.project_root / out_rel).resolve()
            # Only remove per-job directories under outputs/api_jobs/ to keep shared outputs safe
            api_jobs_root = (self.project_root / "outputs" / "api_jobs").resolve()
            if target.exists() and target.is_relative_to(api_jobs_root) and target != api_jobs_root:
                shutil.rmtree(target, ignore_errors=True)
                deleted_dir = True

        return {"deleted": True, "job_id": job_id, "deleted_files": deleted_dir}

    def sync_existing_workspace(self) -> dict[str, int]:
        """Backfill existing api_jobs and baseline sample comparisons into the catalog."""
        synced_jobs = 0
        synced_baselines = 0

        # 1. Sync outputs/api_jobs/*/job.json
        api_jobs_dir = self.project_root / "outputs" / "api_jobs"
        if api_jobs_dir.is_dir():
            for meta_file in sorted(api_jobs_dir.glob("*/job.json")):
                try:
                    data = json.loads(meta_file.read_text(encoding="utf-8"))
                except Exception:
                    continue
                job_id = str(data.get("job_id") or meta_file.parent.name)
                if self.get_generation(job_id) is not None:
                    continue
                job_dir = meta_file.parent
                input_dir = job_dir / "inputs"
                source_ids: list[str] = []
                if input_dir.is_dir():
                    for f in sorted(input_dir.iterdir()):
                        if f.is_file() and f.suffix.lower() in _IMAGE_EXTS:
                            src = self.register_source_file(
                                f,
                                display_name=f.name,
                                origin_type="upload",
                                origin_ref=self._to_rel_posix(f),
                                cache_copy=True,
                            )
                            source_ids.append(src["source_id"])

                options = dict(data.get("options") or {})
                if not source_ids and isinstance(options.get("source_ids"), list):
                    source_ids = [str(x) for x in options["source_ids"] if x]

                outputs = dict(data.get("outputs") or {})
                metrics = dict(data.get("metrics") or {})
                req_method = str(data.get("method") or "sharp-auto")
                resolved_method = metrics.get("resolved_method") or req_method
                category = "edit_export" if req_method == "ply-script-render" else "single-image"
                self.upsert_generation(
                    job_id=job_id,
                    requested_method=req_method,
                    resolved_method=str(resolved_method) if resolved_method else None,
                    category=category,
                    status=str(data.get("status") or "succeeded"),
                    message=str(data.get("message") or ""),
                    error=data.get("error"),
                    options=options,
                    metrics=metrics,
                    output_dir_rel=self._to_rel_posix(job_dir),
                    source_ids=source_ids,
                    outputs=outputs,
                    created_at=data.get("created_at"),
                    started_at=data.get("started_at"),
                    finished_at=data.get("finished_at"),
                )
                synced_jobs += 1

        # 2. Sync baseline platform comparison folders: outputs/{mac-m4,win-rocm}/<scene>/*.ply
        platform_specs = [
            ("mac-m4", "sharp-mac-m4", "Mac mini M4 MPS 基线验证产物"),
            ("win-rocm", "sharp-win-rocm", "Windows RX 9070 XT ROCm 基线验证产物"),
        ]
        samples_dir = self.project_root / "samples"
        for folder_name, method_id, default_note in platform_specs:
            base_dir = self.project_root / "outputs" / folder_name
            if not base_dir.is_dir():
                continue
            for ply_file in sorted(base_dir.rglob("*.ply")):
                scene_dir = ply_file.parent
                scene_slug = scene_dir.name if scene_dir != base_dir else ply_file.stem
                job_id = f"baseline_{folder_name}_{scene_slug}_{ply_file.stem}"
                if self.get_generation(job_id) is not None:
                    continue

                source_ids = []
                if samples_dir.is_dir():
                    for ext in (".jpg", ".jpeg", ".png", ".webp"):
                        cand = samples_dir / f"{scene_slug}{ext}"
                        if cand.is_file():
                            src = self.register_source_file(
                                cand,
                                display_name=cand.name,
                                origin_type="sample",
                                origin_ref=f"samples/{cand.name}",
                                cache_copy=False,
                            )
                            source_ids.append(src["source_id"])
                            break

                outputs_map: dict[str, str] = {
                    "ply_url": f"/files/{self._to_rel_posix(ply_file)}",
                }
                for cand_file in scene_dir.iterdir():
                    if not cand_file.is_file() or cand_file == ply_file:
                        continue
                    lower = cand_file.name.lower()
                    rel_url = f"/files/{self._to_rel_posix(cand_file)}"
                    if lower.endswith("_center.png"):
                        outputs_map["center_url"] = rel_url
                    elif lower.endswith("_depth.png"):
                        outputs_map["depth_url"] = rel_url
                    elif lower.endswith("_parallax_strip.png"):
                        outputs_map["strip_url"] = rel_url
                    elif lower.endswith("_parallax.gif"):
                        outputs_map["parallax_gif_url"] = rel_url

                self.upsert_generation(
                    job_id=job_id,
                    requested_method=method_id,
                    resolved_method=method_id,
                    category="single-image",
                    status="succeeded",
                    message=default_note,
                    options={"baseline": True},
                    metrics={"file_size_mb": round(ply_file.stat().st_size / (1024 * 1024), 2)},
                    output_dir_rel=self._to_rel_posix(scene_dir),
                    source_ids=source_ids,
                    outputs=outputs_map,
                    created_at=datetime.fromtimestamp(
                        ply_file.stat().st_mtime, tz=timezone.utc
                    ).isoformat(timespec="seconds"),
                    finished_at=datetime.fromtimestamp(
                        ply_file.stat().st_mtime, tz=timezone.utc
                    ).isoformat(timespec="seconds"),
                    notes=default_note,
                    tags=["baseline", folder_name],
                )
                synced_baselines += 1

        return {"synced_jobs": synced_jobs, "synced_baselines": synced_baselines}

    def _serialize_source_row(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        preview_rel = d.get("preview_relpath")
        cached_rel = d.get("cached_relpath")
        d["preview_url"] = f"/files/{preview_rel}" if preview_rel else None
        d["cached_url"] = f"/files/{cached_rel}" if cached_rel else None
        return d

    def _fetch_generation_locked(
        self,
        conn: sqlite3.Connection,
        job_id: str,
        *,
        include_sources: bool = True,
    ) -> dict[str, Any] | None:
        row = conn.execute("SELECT * FROM generations WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            return None

        art_rows = conn.execute(
            "SELECT * FROM artifacts WHERE job_id = ? ORDER BY id ASC", (job_id,)
        ).fetchall()
        artifacts = [
            {
                "id": a["id"],
                "kind": a["kind"],
                "label": a["label"],
                "rel_path": a["rel_path"],
                "url": f"/files/{a['rel_path']}",
                "format": a["format"],
                "size_bytes": a["size_bytes"],
                "size_mb": round(a["size_bytes"] / (1024 * 1024), 2),
                "exists": (self.project_root / a["rel_path"]).is_file(),
            }
            for a in art_rows
        ]

        sources: list[dict[str, Any]] = []
        if include_sources:
            src_rows = conn.execute(
                """
                SELECT s.* FROM sources s
                JOIN generation_sources gs ON gs.source_id = s.source_id
                WHERE gs.job_id = ?
                ORDER BY gs.role_index ASC
                """,
                (job_id,),
            ).fetchall()
            sources = [self._serialize_source_row(s) for s in src_rows]

        return {
            "job_id": row["job_id"],
            "requested_method": row["requested_method"],
            "resolved_method": row["resolved_method"],
            "category": row["category"],
            "status": row["status"],
            "message": row["message"],
            "error": row["error"],
            "options": json.loads(row["options_json"] or "{}"),
            "metrics": json.loads(row["metrics_json"] or "{}"),
            "notes": row["notes"] or "",
            "tags": json.loads(row["tags_json"] or "[]"),
            "pinned": bool(row["pinned"]),
            "output_dir_rel": row["output_dir_rel"],
            "album_artifact_id": row["album_artifact_id"] if "album_artifact_id" in row.keys() else None,
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "sources": sources,
            "artifacts": artifacts,
        }

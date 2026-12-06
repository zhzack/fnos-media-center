"""3D Gaussian/ply/video artifact storage, querying, and cleanup for AlbumStore."""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def serialize_artifact_row(row: sqlite3.Row) -> dict[str, Any]:
    files = json.loads(row["files_json"] or "[]")
    thumb_url = None
    if row["thumb_rel_path"]:
        fname = Path(row["thumb_rel_path"]).name
        thumb_url = f"/api/v1/artifacts/{row['artifact_id']}/files/{fname}"
    elif row["source_photo_id"]:
        thumb_url = f"/api/v1/photos/{row['source_photo_id']}/thumb"
    return {
        "artifact_id": row["artifact_id"],
        "source_photo_id": row["source_photo_id"],
        "source_file_name": row["source_file_name"] if "source_file_name" in row.keys() else None,
        "parent_artifact_id": row["parent_artifact_id"],
        "job_id": row["job_id"],
        "artifact_kind": row["artifact_kind"],
        "method": row["method"],
        "title": row["title"],
        "notes": row["notes"],
        "metrics": json.loads(row["metrics_json"] or "{}"),
        "script": json.loads(row["script_json"] or "{}"),
        "files": files,
        "storage_dir": row["storage_dir"],
        "thumb_url": thumb_url,
        "created_at": row["created_at"],
    }


def save_artifact(
    store: Any,
    *,
    uploaded_files: list[tuple[str, bytes, str]],
    artifact_kind: str = "model_3d",
    method: str = "",
    title: str = "",
    notes: str = "",
    job_id: str | None = None,
    source_photo_id: int | None = None,
    parent_artifact_id: str | None = None,
    metrics: dict[str, Any] | None = None,
    script: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Store 3D `.ply`, renders, or edited MP4/GIF videos cleanly inside the NAS Album."""
    if not uploaded_files:
        raise ValueError("必须至少上传一个产物文件")

    artifact_id = f"art_{uuid.uuid4().hex[:12]}"
    now = _utc_now_iso()
    ym = now[:7]
    target_dir = store.artifacts_dir / ym / artifact_id
    target_dir.mkdir(parents=True, exist_ok=True)

    files_meta: list[dict[str, Any]] = []
    thumb_rel: str | None = None
    for orig_name, content, kind_role in uploaded_files:
        clean_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(orig_name or "file.bin").name).strip() or "file.bin"
        fpath = target_dir / clean_name
        fpath.write_bytes(content)
        rel_path = fpath.relative_to(store.artifacts_dir).as_posix()
        ext = fpath.suffix.lower().lstrip(".")
        files_meta.append(
            {
                "kind": kind_role,
                "filename": clean_name,
                "rel_path": rel_path,
                "format": ext,
                "size_bytes": len(content),
                "url": f"/api/v1/artifacts/{artifact_id}/files/{clean_name}",
            }
        )
        if kind_role in ("preview_center", "export_poster") or (
            thumb_rel is None and kind_role in ("preview_strip", "preview_gif", "export_gif")
        ):
            thumb_rel = rel_path

    with store._lock, store._connect() as conn:
        valid_pid = source_photo_id
        if valid_pid is not None:
            exists = conn.execute("SELECT 1 FROM photos WHERE photo_id = ?", (valid_pid,)).fetchone()
            if not exists:
                valid_pid = None

        conn.execute(
            """
            INSERT INTO artifacts (
                artifact_id, source_photo_id, parent_artifact_id, job_id,
                artifact_kind, method, title, notes, metrics_json, script_json,
                files_json, storage_dir, thumb_rel_path, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                artifact_id,
                valid_pid,
                parent_artifact_id,
                job_id,
                artifact_kind,
                method,
                title.strip() or (uploaded_files[0][0] if uploaded_files else artifact_id),
                notes,
                json.dumps(metrics or {}, ensure_ascii=False),
                json.dumps(script or {}, ensure_ascii=False),
                json.dumps(files_meta, ensure_ascii=False),
                str(target_dir),
                thumb_rel,
                now,
            ),
        )
    return store.get_artifact(artifact_id) or {"artifact_id": artifact_id}


def list_artifacts(
    store: Any,
    *,
    source_photo_id: int | None = None,
    artifact_kind: str | None = None,
    method: str | None = None,
    query: str = "",
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    if source_photo_id is not None:
        clauses.append("a.source_photo_id = ?")
        params.append(source_photo_id)
    if artifact_kind:
        clauses.append("a.artifact_kind = ?")
        params.append(artifact_kind)
    if method:
        clauses.append("a.method = ?")
        params.append(method)
    if query.strip():
        like = f"%{query.strip()}%"
        clauses.append("(a.title LIKE ? OR a.notes LIKE ? OR a.method LIKE ? OR p.file_name LIKE ?)")
        params.extend([like, like, like, like])
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

    with store._lock, store._connect() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM artifacts a LEFT JOIN photos p ON p.photo_id = a.source_photo_id {where_sql}",
            tuple(params),
        ).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT a.*, p.file_name AS source_file_name, p.date_time AS source_date_time
            FROM artifacts a
            LEFT JOIN photos p ON p.photo_id = a.source_photo_id
            {where_sql}
            ORDER BY a.created_at DESC
            LIMIT ? OFFSET ?
            """,
            tuple(params + [max(1, min(limit, 300)), max(0, offset)]),
        ).fetchall()

    return {
        "total": int(total),
        "items": [store._serialize_artifact_row(r) for r in rows],
    }


def get_artifact(store: Any, artifact_id: str) -> dict[str, Any] | None:
    with store._lock, store._connect() as conn:
        row = conn.execute(
            """
            SELECT a.*, p.file_name AS source_file_name, p.date_time AS source_date_time
            FROM artifacts a
            LEFT JOIN photos p ON p.photo_id = a.source_photo_id
            WHERE a.artifact_id = ?
            """,
            (artifact_id,),
        ).fetchone()
        return store._serialize_artifact_row(row) if row else None


def get_artifact_file_path(store: Any, artifact_id: str, filename: str) -> Path:
    art = store.get_artifact(artifact_id)
    if art is None:
        raise FileNotFoundError(f"Artifact not found: {artifact_id}")
    base = Path(art["storage_dir"]).resolve()
    target = (base / Path(filename).name).resolve()
    if not target.is_relative_to(base) or not target.is_file():
        raise FileNotFoundError(f"Artifact file not found: {filename}")
    return target


def delete_artifacts(store: Any, artifact_ids: list[str]) -> dict[str, Any]:
    deleted = 0
    with store._lock, store._connect() as conn:
        for aid in artifact_ids:
            row = conn.execute("SELECT storage_dir FROM artifacts WHERE artifact_id = ?", (aid,)).fetchone()
            if row is None:
                continue
            sdir = Path(row["storage_dir"]).resolve()
            if sdir.exists() and sdir.is_relative_to(store.artifacts_dir):
                shutil.rmtree(sdir, ignore_errors=True)
            conn.execute("DELETE FROM artifacts WHERE artifact_id = ?", (aid,))
            deleted += 1
    return {"deleted": deleted}

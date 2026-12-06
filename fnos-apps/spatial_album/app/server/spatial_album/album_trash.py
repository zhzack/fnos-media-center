"""Trash management, companion deletion/restoration, and read-only pending delete queue."""

from __future__ import annotations

import errno
import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def trash_target_for_file(store: Any, src_path: Path, lib_root: str | None) -> Path:
    if lib_root and Path(lib_root).is_dir():
        trash_root = Path(lib_root) / ".spatial_album_trash"
    else:
        trash_root = store.default_trash_dir
    trash_root.mkdir(parents=True, exist_ok=True)
    return trash_root / f"{uuid.uuid4().hex[:8]}_{src_path.name}"


def batch_delete_photos(
    store: Any,
    photo_ids: list[int],
    *,
    delete_paired_raw: bool = True,
    permanent: bool = False,
) -> dict[str, Any]:
    """Move selected photos (and paired RAW / Live MOV companions) to trash, handling read-only mounts safely."""
    if not photo_ids:
        return {
            "processed": 0,
            "deleted_raw_companions": 0,
            "deleted_live_companions": 0,
            "physical_moved": 0,
            "logical_only_ro": 0,
            "warnings": [],
            "permanent": permanent,
        }

    now = _utc_now_iso()
    target_ids: set[int] = {int(pid) for pid in photo_ids}
    raw_companion_count = 0
    live_companion_count = 0

    with store._lock, store._connect() as conn:
        lib_roots = {
            r["library_id"]: r["root_path"]
            for r in conn.execute("SELECT library_id, root_path FROM libraries")
        }
        if delete_paired_raw:
            placeholders = ",".join("?" * len(target_ids))
            primaries = conn.execute(
                f"SELECT file_dir, stem FROM photos WHERE photo_id IN ({placeholders}) AND trashed = 0 AND media_kind = 'image'",
                tuple(target_ids),
            ).fetchall()
            for pr in primaries:
                matches = conn.execute(
                    "SELECT photo_id, media_kind FROM photos WHERE file_dir = ? AND stem = ? AND trashed = 0 AND media_kind IN ('raw', 'live_video')",
                    (pr["file_dir"], pr["stem"]),
                ).fetchall()
                for m in matches:
                    mid = int(m["photo_id"])
                    if mid not in target_ids:
                        target_ids.add(mid)
                        if m["media_kind"] == "live_video":
                            live_companion_count += 1
                        else:
                            raw_companion_count += 1

        placeholders = ",".join("?" * len(target_ids))
        rows = conn.execute(
            f"SELECT * FROM photos WHERE photo_id IN ({placeholders})",
            tuple(target_ids),
        ).fetchall()

        processed = 0
        physical_moved = 0
        logical_only_ro = 0
        warnings_set: set[str] = set()
        touched_keys: set[tuple[str, str]] = set()

        for r in rows:
            pid = int(r["photo_id"])
            touched_keys.add((str(r["file_dir"]), str(r["stem"])))
            cur_path = Path(r["trash_path"] if (r["trashed"] and r["trash_path"]) else r["file_path"])
            if permanent:
                if cur_path.is_file():
                    try:
                        cur_path.unlink(missing_ok=True)
                        physical_moved += 1
                    except OSError as exc:
                        if exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
                            logical_only_ro += 1
                            warnings_set.add(
                                f"所在磁盘 {Path(r['file_path']).parent} 受只读保护 ({exc.strerror})：仅从相册库移除索引，原物理文件未删。"
                            )
                        else:
                            raise
                conn.execute("DELETE FROM photos WHERE photo_id = ?", (pid,))
                processed += 1
            elif r["trashed"] == 0:
                src_file = Path(r["file_path"])
                dest_str: str | None = None
                reason = ""
                if src_file.is_file():
                    try:
                        dest_path = store._trash_target_for_file(src_file, lib_roots.get(r["library_id"]))
                        shutil.move(str(src_file), str(dest_path))
                        dest_str = str(dest_path)
                        physical_moved += 1
                    except OSError as exc:
                        if exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
                            dest_str = None
                            reason = "readonly_logical"
                            logical_only_ro += 1
                            lib_root_lbl = lib_roots.get(r["library_id"]) or str(src_file.parent)
                            warnings_set.add(
                                f"存储 {lib_root_lbl} 为只读挂载 ({exc.strerror})：已移入相册回收站（列表已隐藏，支持撤销），磁盘原文件未改动。"
                            )
                        else:
                            raise
                conn.execute(
                    "UPDATE photos SET trashed = 1, trash_path = ?, trash_reason = ?, trashed_at = ?, updated_at = ? WHERE photo_id = ?",
                    (dest_str, reason, now, now, pid),
                )
                processed += 1

        store._recompute_raw_pairs_locked(conn, keys=touched_keys)

    return {
        "processed": processed,
        "deleted_raw_companions": raw_companion_count,
        "deleted_live_companions": live_companion_count,
        "physical_moved": physical_moved,
        "logical_only_ro": logical_only_ro,
        "warnings": sorted(warnings_set),
        "permanent": permanent,
    }


def restore_trashed_photos(store: Any, photo_ids: list[int]) -> dict[str, Any]:
    if not photo_ids:
        return {"restored": 0, "warnings": []}
    now = _utc_now_iso()
    restored = 0
    warnings_set: set[str] = set()
    with store._lock, store._connect() as conn:
        req_ids = {int(x) for x in photo_ids}
        placeholders = ",".join("?" * len(req_ids))
        seed_rows = conn.execute(
            f"SELECT file_dir, stem FROM photos WHERE photo_id IN ({placeholders}) AND trashed = 1",
            tuple(req_ids),
        ).fetchall()
        all_ids = set(req_ids)
        for sr in seed_rows:
            comps = conn.execute(
                "SELECT photo_id FROM photos WHERE file_dir = ? AND stem = ? AND trashed = 1 AND media_kind IN ('raw', 'live_video')",
                (sr["file_dir"], sr["stem"]),
            ).fetchall()
            for c in comps:
                all_ids.add(int(c["photo_id"]))

        placeholders = ",".join("?" * len(all_ids))
        rows = conn.execute(
            f"SELECT * FROM photos WHERE photo_id IN ({placeholders}) AND trashed = 1",
            tuple(all_ids),
        ).fetchall()
        touched_keys: set[tuple[str, str]] = set()
        for r in rows:
            touched_keys.add((str(r["file_dir"]), str(r["stem"])))
            orig = Path(r["file_path"])
            tpath = Path(r["trash_path"]) if r["trash_path"] else None
            if tpath and tpath.is_file():
                try:
                    orig.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(tpath), str(orig))
                except OSError as exc:
                    warnings_set.add(f"无法移动还原 {orig.name}: {exc.strerror}")
            conn.execute(
                "UPDATE photos SET trashed = 0, trash_path = NULL, trash_reason = '', trashed_at = NULL, updated_at = ? WHERE photo_id = ?",
                (now, r["photo_id"]),
            )
            restored += 1
        store._recompute_raw_pairs_locked(conn, keys=touched_keys)
    return {"restored": restored, "warnings": sorted(warnings_set)}


def purge_trash(store: Any, photo_ids: list[int] | None = None) -> dict[str, Any]:
    warnings_set: set[str] = set()
    with store._lock, store._connect() as conn:
        if photo_ids:
            req_ids = {int(x) for x in photo_ids}
            placeholders = ",".join("?" * len(req_ids))
            seeds = conn.execute(
                f"SELECT file_dir, stem FROM photos WHERE photo_id IN ({placeholders}) AND trashed = 1",
                tuple(req_ids),
            ).fetchall()
            all_ids = set(req_ids)
            for sr in seeds:
                comps = conn.execute(
                    "SELECT photo_id FROM photos WHERE file_dir = ? AND stem = ? AND trashed = 1 AND media_kind IN ('raw', 'live_video')",
                    (sr["file_dir"], sr["stem"]),
                ).fetchall()
                for c in comps:
                    all_ids.add(int(c["photo_id"]))
            placeholders = ",".join("?" * len(all_ids))
            rows = conn.execute(
                f"SELECT * FROM photos WHERE photo_id IN ({placeholders}) AND trashed = 1",
                tuple(all_ids),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM photos WHERE trashed = 1").fetchall()
        purged = 0
        queued_ro = 0
        now = _utc_now_iso()
        for r in rows:
            tpath = Path(r["trash_path"]) if r["trash_path"] else None
            if tpath and tpath.is_file():
                try:
                    tpath.unlink(missing_ok=True)
                except OSError as exc:
                    warnings_set.add(f"{tpath.name}: {exc.strerror}")
            elif not tpath and Path(r["file_path"]).is_file():
                try:
                    Path(r["file_path"]).unlink(missing_ok=True)
                except OSError as exc:
                    if exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
                        conn.execute(
                            "INSERT OR REPLACE INTO ro_pending_deletes (file_path, file_name, media_kind, reason, created_at) VALUES (?, ?, ?, ?, ?)",
                            (r["file_path"], r["file_name"], r["media_kind"], str(exc.strerror or "ro"), now),
                        )
                        queued_ro += 1
                        warnings_set.add("只读挂载盘物理文件无法删除，路径已保留在「只读盘待删记录」，待磁盘恢复可写后可一键补删。")
            conn.execute("DELETE FROM photos WHERE photo_id = ?", (r["photo_id"],))
            purged += 1
    return {"purged": purged, "queued_ro": queued_ro, "warnings": sorted(warnings_set)}


def list_pending_ro_deletes(store: Any) -> list[dict[str, Any]]:
    with store._lock, store._connect() as conn:
        rows = conn.execute(
            "SELECT file_path, file_name, media_kind, reason, created_at FROM ro_pending_deletes ORDER BY created_at DESC"
        ).fetchall()
    return [{**dict(r), "exists_on_disk": Path(r["file_path"]).exists()} for r in rows]


def execute_pending_ro_deletes(store: Any) -> dict[str, Any]:
    deleted = 0
    missing = 0
    still_ro = 0
    warnings_set: set[str] = set()
    with store._lock, store._connect() as conn:
        rows = conn.execute("SELECT file_path FROM ro_pending_deletes").fetchall()
        for r in rows:
            fp = Path(r["file_path"])
            if not fp.exists():
                conn.execute("DELETE FROM ro_pending_deletes WHERE file_path = ?", (r["file_path"],))
                missing += 1
                continue
            try:
                fp.unlink()
                conn.execute("DELETE FROM ro_pending_deletes WHERE file_path = ?", (r["file_path"],))
                deleted += 1
            except OSError as exc:
                still_ro += 1
                warnings_set.add(f"{fp.name}: {exc.strerror}")
    return {"deleted": deleted, "missing": missing, "still_readonly": still_ro, "warnings": sorted(warnings_set)}


def clear_pending_ro_deletes(store: Any) -> int:
    with store._lock, store._connect() as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM ro_pending_deletes").fetchone()[0]
        conn.execute("DELETE FROM ro_pending_deletes")
    return int(cnt)

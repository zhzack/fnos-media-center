"""只读检查：审计磁盘偏差、校验库与磁盘是否一致。"""

from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any

from .model import CONTROL_SUFFIXES, VIDEO_EXTS
from .naming import parse_jav, video_target_name
from .scan import collect, is_ad_like


def audit_library(root: Path | str, *, ad_max_bytes: int = 300 * 1024 * 1024) -> dict[str, Any]:
    root = Path(root)
    out: dict[str, Any] = {
        "root": str(root),
        "exists": root.is_dir(),
        "videos": 0,
        "images": 0,
        "nfos": 0,
        "codes": 0,
        "compliant_dirs": 0,
        "nonstandard": [],
        "ads": [],
        "orphan_assets": [],
        "control_files": [],
        "unclassified": [],
    }
    if not root.is_dir():
        return out
    files = collect(root)
    docs = [rec for rec in files if rec.is_video]
    out["videos"] = len(docs)
    out["images"] = sum(1 for rec in files if rec.is_image)
    out["nfos"] = sum(1 for rec in files if rec.is_nfo)
    out["control_files"] = [str(rec.path) for rec in files if any(rec.path.name.lower().endswith(s) for s in CONTROL_SUFFIXES)]

    codes: dict[str, Path] = {}
    for rec in docs:
        parsed = parse_jav(rec.path.stem) or parse_jav(rec.path.parent.name)
        if not parsed:
            out["unclassified"].append(str(rec.path))
            continue
        series, code, tag = parsed
        codes.setdefault(code, rec.path.parent)
        if is_ad_like(rec, max_bytes=ad_max_bytes):
            out["ads"].append(str(rec.path))
            continue
        expected_dir = root / series / code
        expected_name = video_target_name(code, tag, rec.ext)
        if rec.path.parent != expected_dir or rec.path.name != expected_name:
            out["nonstandard"].append(
                {"path": str(rec.path), "expected": str(expected_dir / expected_name)}
            )
    out["codes"] = len(codes)
    dirs = {p for p in codes.values()}
    out["compliant_dirs"] = sum(1 for code, d in codes.items() if d.name == code)

    known_codes = set(codes)
    for rec in files:
        if rec.is_video:
            continue
        parsed = parse_jav(rec.path.stem) or parse_jav(rec.path.parent.name)
        if parsed and parsed[1] in known_codes:
            continue
        if any(v.parent == rec.path.parent for v in dirs):
            continue
        if rec.is_image or rec.is_nfo or rec.is_sub:
            out["orphan_assets"].append(str(rec.path))

    out["dir_count"] = len(dirs)
    return out


def repair_watch_paths(db_path: str | Path | None, library_id: str = "") -> dict[str, Any]:
    """修历史上"文件搬了、进度路径没搬"的记录（只修单视频条目，多集不猜）。"""
    out: dict[str, Any] = {"checked": 0, "repaired": 0, "unresolved": []}
    if not Path(str(db_path or "")).is_file():
        return out
    conn = sqlite3.connect(str(db_path), timeout=20)
    try:
        conn.row_factory = sqlite3.Row
        sql = (
            "SELECT w.movie_id, w.video_path, m.primary_video_path, m.video_files_json, m.library_id "
            "FROM watch_history w JOIN movies m ON m.movie_id = w.movie_id"
        )
        params: tuple = ()
        if library_id:
            sql += " WHERE m.library_id = ?"
            params = (library_id,)
        rows = conn.execute(sql, params).fetchall()
        fixes = []
        for row in rows:
            out["checked"] += 1
            current = Path(row["video_path"] or "")
            if current.is_file():
                continue
            try:
                videos = json.loads(row["video_files_json"] or "[]")
            except ValueError:
                videos = []
            if len(videos) != 1:
                out["unresolved"].append({"movie_id": row["movie_id"], "path": str(current), "reason": "多视频条目，需人工确认"})
                continue
            target = Path(row["primary_video_path"] or "")
            if not target.is_file():
                out["unresolved"].append({"movie_id": row["movie_id"], "path": str(current), "reason": "主视频也不存在"})
                continue
            fixes.append((str(target), row["movie_id"], row["video_path"]))
        with conn:
            for target_path, movie_id, old_path in fixes:
                conn.execute(
                    "UPDATE watch_history SET video_path=? WHERE movie_id=? AND video_path=?",
                    (target_path, movie_id, old_path),
                )
                out["repaired"] += 1
    finally:
        conn.close()
    return out


def verify_library(db_path: str | Path | None, library_id: str, root: Path | str) -> dict[str, Any]:
    root = Path(root)
    result: dict[str, Any] = {
        "library_id": library_id,
        "root": str(root),
        "db_rows": 0,
        "missing_primary": [],
        "missing_folder": [],
        "outside_root": [],
        "disk_videos": 0,
        "disk_codes": 0,
        "db_codes": 0,
    }
    if not Path(str(db_path or "")).is_file():
        return result
    conn = sqlite3.connect(str(db_path), timeout=20)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT movie_id, title, folder_path, primary_video_path FROM movies WHERE library_id=?",
            (library_id,),
        ).fetchall()
    finally:
        conn.close()
    result["db_rows"] = len(rows)
    codes = set()
    for row in rows:
        folder = Path(row["folder_path"] or "")
        primary = Path(row["primary_video_path"] or "")
        if folder.name and parse_jav(folder.name):
            codes.add(parse_jav(folder.name)[1])
        if not primary.is_file():
            result["missing_primary"].append({"movie_id": row["movie_id"], "path": str(primary)})
        if not folder.exists():
            result["missing_folder"].append({"movie_id": row["movie_id"], "path": str(folder)})
        try:
            folder.resolve().relative_to(root.resolve())
        except (ValueError, OSError):
            result["outside_root"].append({"movie_id": row["movie_id"], "path": str(folder)})
    result["db_codes"] = len(codes)
    if root.is_dir():
        disk_codes = set()
        for rec in collect(root):
            if rec.ext not in VIDEO_EXTS:
                continue
            parsed = parse_jav(rec.path.stem) or parse_jav(rec.path.parent.name)
            if parsed:
                disk_codes.add(parsed[1])
                result["disk_videos"] += 1
        result["disk_codes"] = len(disk_codes)
        result["codes_missing_in_db"] = sorted(disk_codes - codes)
        result["codes_missing_on_disk"] = sorted(codes - disk_codes)
    return result

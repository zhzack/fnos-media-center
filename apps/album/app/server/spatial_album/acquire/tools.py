"""Storage path discovery, junk cleanup, duplicate video scanner, and CSV history ledger."""

from __future__ import annotations

import csv
from dataclasses import dataclass
import datetime
import logging
import os
from pathlib import Path
import re
import stat
import time
from typing import Any

from media_core.codes import parse_jav_code
from spatial_album.acquire.aria2_client import format_bytes

logger = logging.getLogger("spatial_album.acquire.tools")

_VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".wmv", ".mov", ".flv", ".rmvb", ".ts", ".m4v"}
_SUBTITLE_EXTS = {".vtt", ".srt", ".ass", ".ssa", ".sub"}
_METADATA_FILES = {"movie.nfo", "poster.jpg", "fanart.jpg", "thumb.jpg", "banner.jpg", "landscape.jpg", "clearart.png", "logo.png"}
_SYSTEM_DIRS = {"system volume information", "$recycle.bin", ".git", ".idea", ".vscode", "__pycache__"}


@dataclass
class VideoItem:
    path: str
    filename: str
    size: int
    mtime: float
    code: str
    series: str
    root_dir: str


def _is_jav_path(path: str, name: str = "", category: str = "") -> bool:
    low_cat = str(category or "").lower()
    low_name = str(name or "").lower()
    low_path = str(path or "").lower()
    if low_cat == "jav" or "🔞" in str(name):
        return True
    if low_name in ("aaa", "jav", "av", "111", "222") or "jav" in low_name or "私密" in low_name:
        return True
    return any(k in low_path for k in ("/jav", "\\jav", "hitachi hds721050cla362"))


def get_storage_paths(
    cinema_roots: list[str],
    fallback_dir: Path,
    *,
    exclude_jav: bool = False,
) -> list[dict[str, Any]]:
    """Build target download directory choices from cinema roots, external disks, and NAS storage."""
    paths: list[dict[str, Any]] = []
    seen: set[str] = set()

    for r in cinema_roots:
        if not r:
            continue
        is_jav = _is_jav_path(r, Path(r).name)
        if exclude_jav and is_jav:
            continue
        if r not in seen:
            icon = "🔞" if is_jav else "🎬"
            paths.append({
                "name": f"{icon} 媒体库【{Path(r).name}】",
                "path": r,
                "category": "jav" if is_jav else "Library",
                "is_jav": is_jav,
                "exists": os.path.exists(r),
            })
            seen.add(r)

    if os.path.exists("/vol00"):
        try:
            for item in sorted(os.listdir("/vol00")):
                full = os.path.join("/vol00", item)
                if os.path.isdir(full) and full not in seen:
                    is_jav = _is_jav_path(full, item)
                    if exclude_jav and is_jav:
                        continue
                    paths.append({
                        "name": f"💾 外接盘: {item}",
                        "path": full,
                        "category": "Disk",
                        "is_jav": is_jav,
                        "exists": True,
                    })
                    seen.add(full)
        except OSError as exc:
            logger.debug("Failed listing /vol00 disks: %s", exc)

    for extra in ("/vol1/1000/下载", "/vol1/1000/视频", "/vol1/1000/bt"):
        if extra not in seen:
            paths.append({
                "name": f"📁 默认存储: {os.path.basename(extra)}",
                "path": extra,
                "category": "Storage",
                "is_jav": False,
                "exists": os.path.exists(extra),
            })
            seen.add(extra)

    if os.name == "nt" or not paths:
        local_dl = str(Path(fallback_dir))
        paths.append({
            "name": "💻 本地项目下载目录 (./downloads)",
            "path": local_dl,
            "category": "Local",
            "is_jav": False,
            "exists": True,
        })
    return paths


def clean_junk_dir(target_dir: str, *, dry_run: bool = True) -> dict[str, Any]:
    if not target_dir or not os.path.isdir(target_dir):
        return {"success": False, "error": f"目标目录不存在: {target_dir}"}
    junk_exts = {".torrent", ".url", ".html", ".htm"}
    junk_names = {".ds_store", "thumbs.db"}
    abs_root = os.path.abspath(target_dir)
    junk_files: list[str] = []
    freed_bytes = 0
    empty_dirs = 0

    for root, dirs, files in os.walk(abs_root, topdown=False):
        for fname in files:
            low = fname.lower()
            ext = os.path.splitext(low)[1]
            if fname.startswith("._") or low in junk_names or ext in junk_exts:
                fpath = os.path.join(root, fname)
                try:
                    sz = os.path.getsize(fpath)
                except OSError:
                    sz = 0
                junk_files.append(fpath)
                freed_bytes += sz
                if not dry_run:
                    try:
                        os.remove(fpath)
                    except OSError as exc:
                        logger.debug("Failed deleting junk %s: %s", fpath, exc)
        for dname in dirs:
            dpath = os.path.join(root, dname)
            try:
                if not os.listdir(dpath):
                    empty_dirs += 1
                    if not dry_run:
                        os.rmdir(dpath)
            except OSError as exc:
                logger.debug("Failed checking/removing empty dir %s: %s", dpath, exc)

    return {
        "success": True,
        "target_dir": abs_root,
        "dry_run": dry_run,
        "junk_count": len(junk_files),
        "empty_dirs": empty_dirs,
        "freed_bytes": freed_bytes,
        "freed_str": format_bytes(freed_bytes),
        "sample_files": junk_files[:40],
    }


def _normalize_dir_path(path_str: str) -> str:
    p = path_str.strip().strip('"').strip("'")
    if re.match(r"^[A-Za-z]:$", p):
        p += "\\"
    return os.path.abspath(p)


def _format_size(bytes_size: int) -> str:
    if bytes_size >= 1024 * 1024 * 1024:
        return f"{bytes_size / (1024 * 1024 * 1024):.2f} GB"
    if bytes_size >= 1024 * 1024:
        return f"{bytes_size / (1024 * 1024):.1f} MB"
    return f"{bytes_size / 1024:.1f} KB"


def compare_videos_scan(
    dirs: list[str],
    *,
    include_non_jav: bool = True,
    exclude_jav: bool = False,
) -> dict[str, Any]:
    norm_roots = [_normalize_dir_path(r) for r in dirs if r and str(r).strip()]
    existing_roots = [r for r in norm_roots if os.path.exists(r)]
    grouped: dict[str, list[VideoItem]] = {}
    scanned_count = 0

    for r in existing_roots:
        for root, dnames, files in os.walk(r):
            dnames[:] = [d for d in dnames if d.lower() not in _SYSTEM_DIRS and not d.startswith(".")]
            for f in files:
                if f.startswith("._") or f.startswith("."):
                    continue
                if os.path.splitext(f)[1].lower() not in _VIDEO_EXTS:
                    continue
                fp = os.path.join(root, f)
                try:
                    st = os.stat(fp)
                    sz, mt = st.st_size, st.st_mtime
                except OSError:
                    continue
                if sz <= 0:
                    continue
                raw_name = os.path.splitext(f)[0]
                code = parse_jav_code(raw_name) or parse_jav_code(os.path.basename(root))
                if code:
                    if exclude_jav:
                        continue
                    series = code.split("-", 1)[0]
                    key = f"code:{code}"
                    display_code = code
                elif include_non_jav:
                    clean_stem = re.sub(r"^\d+\.\w+@|\[[^\]]*\]|【[^】]*】", "", raw_name)
                    clean_stem = re.sub(
                        r"(?:2160p|1080p|720p|4k|uhd|bluray|web-dl|x264|x265|hevc|h264|aac|chs|cht|\(\d+\)|_copy|-副本)",
                        "",
                        clean_stem,
                        flags=re.IGNORECASE,
                    )
                    norm_key = re.sub(r"[\s._-]+", " ", clean_stem).strip().lower() or raw_name.strip().lower()
                    key = f"title:{norm_key}"
                    series = "VIDEO"
                    display_code = raw_name
                else:
                    continue
                scanned_count += 1
                grouped.setdefault(key, []).append(VideoItem(fp, f, sz, mt, display_code, series, r))

    duplicate_groups = []
    total_reclaimable = 0
    for key, items in grouped.items():
        if len(items) < 2:
            continue
        items.sort(key=lambda x: x.size, reverse=True)
        max_sz = items[0].size
        group_reclaim = sum(max(0, it.size) for it in items[1:])
        total_reclaimable += group_reclaim
        duplicate_groups.append({
            "key": key,
            "code": items[0].code,
            "series": items[0].series,
            "count": len(items),
            "reclaimable_bytes": group_reclaim,
            "reclaimable_str": _format_size(group_reclaim),
            "items": [
                {
                    "path": it.path,
                    "filename": it.filename,
                    "size": it.size,
                    "size_str": _format_size(it.size),
                    "diff_bytes": max(0, max_sz - it.size) if idx > 0 else 0,
                    "diff_str": _format_size(max(0, max_sz - it.size)) if idx > 0 else "",
                    "mtime": it.mtime,
                    "mtime_str": time.strftime("%Y-%m-%d %H:%M", time.localtime(it.mtime)),
                    "root_dir": it.root_dir,
                    "recommended_keep": idx == 0,
                }
                for idx, it in enumerate(items)
            ],
        })
    duplicate_groups.sort(key=lambda g: g["reclaimable_bytes"], reverse=True)
    return {
        "success": True,
        "roots": existing_roots,
        "scanned_count": scanned_count,
        "group_count": len(duplicate_groups),
        "duplicate_groups": duplicate_groups,
        "total_reclaimable_bytes": total_reclaimable,
        "total_reclaimable_str": _format_size(total_reclaimable),
    }


def _safe_delete_video_and_sidecars(file_path: str, resolved_roots: list[str]) -> int:
    base_no_ext = os.path.splitext(file_path)[0]
    base_name = os.path.basename(base_no_ext)
    parent_dir = os.path.dirname(file_path)
    deleted_bytes = os.path.getsize(file_path) if os.path.exists(file_path) else 0
    if os.path.exists(file_path):
        os.chmod(file_path, stat.S_IWRITE)
        os.remove(file_path)

    for sext in _SUBTITLE_EXTS:
        sub_p = base_no_ext + sext
        if os.path.exists(sub_p):
            try:
                os.chmod(sub_p, stat.S_IWRITE)
                os.remove(sub_p)
            except OSError as exc:
                logger.debug("Failed deleting subtitle %s: %s", sub_p, exc)

    has_other_videos = os.path.exists(parent_dir) and any(
        os.path.splitext(f)[1].lower() in _VIDEO_EXTS for f in os.listdir(parent_dir)
    )
    if not has_other_videos and os.path.exists(parent_dir):
        for fname in list(os.listdir(parent_dir)):
            fp = os.path.join(parent_dir, fname)
            if os.path.isfile(fp) and (fname.lower() in _METADATA_FILES or fname.startswith(base_name)):
                try:
                    os.chmod(fp, stat.S_IWRITE)
                    os.remove(fp)
                except OSError as exc:
                    logger.debug("Failed deleting orphan metadata %s: %s", fp, exc)

    try:
        curr = parent_dir
        while curr and os.path.exists(curr) and not os.listdir(curr):
            norm_curr = os.path.abspath(curr)
            if os.path.dirname(norm_curr) == norm_curr or norm_curr == "/" or norm_curr.endswith(":\\"):
                break
            if any(norm_curr == os.path.abspath(rr) for rr in resolved_roots):
                break
            os.rmdir(curr)
            curr = os.path.dirname(curr)
    except OSError as exc:
        logger.debug("Failed pruning empty dir %s: %s", parent_dir, exc)
    return deleted_bytes


def compare_videos_delete(paths: list[str], roots: list[str]) -> dict[str, Any]:
    resolved_roots = [os.path.realpath(_normalize_dir_path(r)) for r in roots if r and str(r).strip()]
    deleted = 0
    freed_bytes = 0
    failed: list[str] = []
    for raw_p in paths:
        if not raw_p:
            continue
        real_p = os.path.realpath(raw_p)
        if not any(real_p != rr and real_p.startswith(rr.rstrip(os.sep) + os.sep) for rr in resolved_roots):
            failed.append(f"{raw_p}: 不在允许的扫描根目录下")
            continue
        if not os.path.isfile(real_p):
            failed.append(f"{raw_p}: 文件不存在")
            continue
        try:
            freed_bytes += _safe_delete_video_and_sidecars(real_p, resolved_roots)
            deleted += 1
        except Exception as exc:
            failed.append(f"{raw_p}: {exc}")
    return {
        "success": True,
        "deleted_count": deleted,
        "freed_bytes": freed_bytes,
        "freed_str": _format_size(freed_bytes),
        "failed": failed,
    }


def read_history_csv(path: Path) -> list[dict[str, str]]:
    if not path.is_file():
        return []
    with path.open("r", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def append_download_history(history_dir: Path, payload: dict[str, Any], *, exclude_jav: bool = False) -> None:
    magnet = str(payload.get("magnet", "")).strip()
    title = str(payload.get("title", "")).strip()
    if not magnet or not title:
        return
    item_type = str(payload.get("type", "") or "").lower() or "movie"
    try:
        history_dir.mkdir(parents=True, exist_ok=True)
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        info_hash = str(payload.get("hash", "") or "")
        seeders = str(payload.get("seeders", 0) or 0)
        size = str(payload.get("size", "") or "-")
        resolution = str(payload.get("resolution", "HD") or "HD")
        source = str(payload.get("source", "Web") or "Web")
        code = str(payload.get("code", "") or "")

        if item_type == "jav" and not exclude_jav:
            csv_path = history_dir / "all_history.csv"
            need_hdr = not csv_path.exists()
            tags = ",".join(payload.get("tags") or []) or "-"
            with csv_path.open("a", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                if need_hdr:
                    w.writerow(["检索时间", "番号", "标题", "做种数", "大小", "标签", "磁力链接", "种子Hash"])
                w.writerow([now_str, code or title[:16], title, seeders, size, tags, magnet, info_hash])
            all_txt = history_dir / "all_magnets_history.txt"
            existing = set(all_txt.read_text(encoding="utf-8", errors="replace").splitlines()) if all_txt.exists() else set()
            if magnet not in existing:
                with all_txt.open("a", encoding="utf-8") as f:
                    f.write(magnet + "\n")
        else:
            csv_path = history_dir / "movie_history.csv"
            need_hdr = not csv_path.exists()
            with csv_path.open("a", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                if need_hdr:
                    w.writerow(["检索时间", "电影标题", "分辨率", "体积", "做种数", "来源", "磁力链接", "Hash"])
                w.writerow([now_str, title, resolution, size, seeders, source, magnet, info_hash])
    except Exception as exc:
        logger.warning("Failed writing acquire history in %s: %s", history_dir, exc)

"""Validation and cross-extension backup guards for AutoBangumi episode archival."""

from __future__ import annotations

import logging
from pathlib import Path
import shutil

from media_asset.video import run_ffprobe_json

logger = logging.getLogger("spatial_album.autobangumi")

INCOMPLETE_MARKER_SUFFIXES = (".aria2", ".!qb", ".part", ".bc!", ".downloading")


def has_incomplete_download_marker(staging_dir: Path | str) -> bool:
    """Return True if staging_dir still holds downloader control/incomplete marker files."""
    if not staging_dir:
        return False
    root = Path(staging_dir)
    if not root.is_dir():
        return False
    try:
        for p in root.rglob("*"):
            if not p.is_file():
                continue
            low = p.name.lower()
            if low.endswith(INCOMPLETE_MARKER_SUFFIXES):
                return True
    except OSError as exc:
        logger.debug("Staging marker scan failed for %s: %s", root, exc)
    return False


def verify_video_playable(video_path: Path, *, min_probe_bytes: int = 4096) -> tuple[bool, str]:
    """Verify completed video has no lingering control files and passes ffprobe duration/video checks."""
    if not video_path.is_file():
        return False, "视频文件不存在"
    try:
        size = int(video_path.stat().st_size)
    except OSError as exc:
        return False, f"无法读取视频大小: {exc}"
    if size <= 0:
        return False, "视频文件为空（0 字节）"

    for suffix in INCOMPLETE_MARKER_SUFFIXES:
        marker = Path(f"{video_path}{suffix}")
        if marker.is_file():
            return False, f"下载控制文件仍存在（{marker.name}），尚未下载完成"

    if size < max(0, int(min_probe_bytes)):
        return True, ""

    if shutil.which("ffprobe") is None:
        return True, ""

    info = run_ffprobe_json(video_path, show_format=True, show_streams=True, timeout=10)
    if not isinstance(info, dict):
        return False, "视频文件损坏或尚未下载完整（ffprobe 无法解析容器/moov atom）"

    streams = [s for s in (info.get("streams") or []) if isinstance(s, dict)]
    has_video = any(s.get("codec_type") == "video" for s in streams)
    fmt = info.get("format") if isinstance(info.get("format"), dict) else {}
    dur_raw = fmt.get("duration") or next((s.get("duration") for s in streams if s.get("duration")), 0)
    try:
        duration = float(dur_raw or 0.0)
    except (TypeError, ValueError):
        duration = 0.0

    if not has_video or duration <= 0.5:
        return False, "视频缺少有效视频流或时长异常（可能未下载完整）"
    return True, ""


def backup_same_stem_videos(
    dst_video: Path,
    src_video: Path,
    backup_dir: Path,
    video_exts: set[str],
) -> list[Path]:
    """Move any existing same-stem episode files (across extensions like .mp4/.mkv) into backup_dir."""
    moved: list[Path] = []
    if not dst_video.parent.is_dir():
        return moved
    target_stem = dst_video.stem.lower()
    src_resolved = src_video.resolve()
    for sib in list(dst_video.parent.iterdir()):
        if not sib.is_file() or sib.suffix.lower() not in video_exts:
            continue
        if sib.stem.lower() != target_stem:
            continue
        try:
            if sib.resolve() == src_resolved:
                continue
        except OSError as exc:
            logger.debug("Resolve skipped for %s: %s", sib, exc)
            continue
        backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(str(sib), str(backup_dir / sib.name))
        moved.append(sib)
    return moved

"""Standalone subtitle discovery, embedded track extraction, and WebVTT conversion."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any

from media_asset import run_ffprobe_json

SUB_EXTS = {".vtt", ".srt", ".ass", ".ssa"}
_EMBEDDED_TEXT_SUB_CODECS = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text", "ttml"}


def _read_text_auto(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "shift_jis", "utf-16", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _parse_ts(ts: str) -> float:
    ts = ts.strip().replace(",", ".")
    parts = ts.split(":")
    if len(parts) == 3:
        h, m, s = parts
        return int(h) * 3600 + int(m) * 60 + float(s)
    if len(parts) == 2:
        m, s = parts
        return int(m) * 60 + float(s)
    return float(ts)


def _fmt_vtt_ts(sec: float) -> str:
    sec = max(0.0, sec)
    ms = int(round((sec - int(sec)) * 1000))
    total = int(sec)
    if ms >= 1000:
        total += 1
        ms -= 1000
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"


def probe_embedded_subtitles(video_path: Path | None) -> list[dict[str, Any]]:
    """Inspect text subtitle streams embedded inside MKV/MP4 using ffprobe."""
    if not video_path:
        return []
    data = run_ffprobe_json(
        video_path,
        show_format=False,
        show_streams=False,
        extra_args=[
            "-select_streams",
            "s",
            "-show_entries",
            "stream=index,codec_name:stream_tags=language,title",
        ],
        timeout=5,
    )
    if not data:
        return []
    streams = data.get("streams") or []

    out: list[dict[str, Any]] = []
    for pos, s in enumerate(streams):
        codec = str(s.get("codec_name") or "").lower()
        if codec not in _EMBEDDED_TEXT_SUB_CODECS:
            continue
        s_idx = int(s.get("index", pos))
        tags = s.get("tags") or {}
        lang = str(tags.get("language") or "").strip()
        title = str(tags.get("title") or "").strip()
        desc = title or lang or f"字幕轨 #{pos + 1}"
        if title and lang and lang.lower() not in title.lower():
            desc = f"{title} ({lang})"
        out.append({
            "label": f"[内封] {desc} ({codec.upper()})",
            "name": f"embedded_{s_idx}.vtt",
            "ext": f".{codec}",
            "path": f"embedded:{s_idx}",
            "embedded": True,
            "stream_index": s_idx,
            "language": lang,
        })
    return out


def extract_embedded_subtitle_vtt(
    video_path: Path,
    stream_index: int,
    cache_dir: Path,
    offset_sec: float = 0.0,
) -> str:
    """Extract an embedded MKV/MP4 text subtitle track to cached WebVTT, applying time offset."""
    if not video_path.is_file():
        raise FileNotFoundError(f"Video not found: {video_path}")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("服务器未安装 ffmpeg，无法提取内封字幕")
    st = video_path.stat()
    sub_cache = cache_dir / "subs"
    sub_cache.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(f"{video_path}|{st.st_mtime_ns}|{st.st_size}|s:{stream_index}".encode("utf-8")).hexdigest()
    cached_vtt = sub_cache / f"{key}.vtt"
    if not (cached_vtt.is_file() and cached_vtt.stat().st_size > 12):
        tmp_vtt = sub_cache / f".tmp_{key}.vtt"
        proc = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-v",
                "error",
                "-i",
                str(video_path),
                "-map",
                f"0:{int(stream_index)}",
                "-f",
                "webvtt",
                str(tmp_vtt),
            ],
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        if proc.returncode != 0 or not tmp_vtt.is_file():
            tmp_vtt.unlink(missing_ok=True)
            raise RuntimeError(f"提取内封字幕失败: {(proc.stderr or '').strip()[:160]}")
        tmp_vtt.replace(cached_vtt)
    return render_subtitle_as_vtt(cached_vtt, offset_sec=offset_sec)


def list_subtitles_for_dir(
    folder: Path,
    video_stem: str = "",
    *,
    video_path: Path | None = None,
    include_embedded: bool = True,
) -> list[dict[str, Any]]:
    """Return external subtitles (episode dir, Subs/, show root) + embedded MKV subtitle tracks."""
    search_dirs: list[Path] = []
    if video_path is not None:
        vp_dir = video_path.parent
        search_dirs.extend([vp_dir, vp_dir / "Subs", vp_dir / "Subtitles"])
    search_dirs.extend([folder, folder / "Subs", folder / "Subtitles"])

    seen_files: set[str] = set()
    subs: list[Path] = []
    for d in search_dirs:
        if not d.is_dir():
            continue
        try:
            for p in d.iterdir():
                if not p.is_file() or p.suffix.lower() not in SUB_EXTS:
                    continue
                rk = str(p.resolve())
                if rk not in seen_files:
                    seen_files.add(rk)
                    subs.append(p)
        except OSError:
            continue

    stem_low = video_stem.lower()
    ep_dir_low = str(video_path.parent.resolve()).lower() if video_path is not None and video_path.parent.is_dir() else ""

    def _sub_rank(p: Path) -> tuple[int, int, str]:
        p_stem = p.stem.lower()
        exact_stem = 0 if (stem_low and p_stem.startswith(stem_low)) else 1
        same_dir = 0 if (ep_dir_low and str(p.parent.resolve()).lower() == ep_dir_low) else 1
        return (exact_stem, same_dir, p.name.lower())

    subs.sort(key=_sub_rank)
    items: list[dict[str, Any]] = [
        {
            "index": idx,
            "label": p.name,
            "name": p.name,
            "ext": p.suffix.lower(),
            "path": str(p),
            "embedded": False,
        }
        for idx, p in enumerate(subs)
    ]

    if include_embedded and video_path is not None:
        embedded = probe_embedded_subtitles(video_path)

        # Prioritize Chinese tracks first among embedded tracks
        def _emb_rank(item: dict[str, Any]) -> tuple[int, int]:
            lbl = (item.get("label") or "").lower()
            is_zh = 0 if any(k in lbl for k in ("zh", "chi", "chs", "cht", "简", "繁", "中", "sc", "tc")) else 1
            return (is_zh, int(item.get("stream_index") or 0))

        embedded.sort(key=_emb_rank)
        for item in embedded:
            item["index"] = len(items)
            items.append(item)

    return items


def render_subtitle_as_vtt(sub_path: Path, offset_sec: float = 0.0) -> str:
    """Convert .srt, .ass, .ssa, or .vtt to WebVTT with optional timestamp offset."""
    text = _read_text_auto(sub_path).replace("\r\n", "\n").replace("\r", "\n")
    ext = sub_path.suffix.lower()
    cues: list[tuple[float, float, str]] = []

    if ext in (".srt", ".vtt"):
        for block in re.split(r"\n{2,}", text.strip()):
            lines = [ln for ln in block.split("\n") if ln.strip()]
            ts_idx = next((i for i, ln in enumerate(lines) if "-->" in ln), -1)
            if ts_idx < 0:
                continue
            left, right = lines[ts_idx].split("-->", 1)
            end_token = right.strip().split()[0]
            try:
                st = _parse_ts(left) + offset_sec
                ed = _parse_ts(end_token) + offset_sec
            except ValueError:
                continue
            body = "\n".join(lines[ts_idx + 1 :]).strip()
            if body and ed > 0:
                cues.append((st, ed, body))
    elif ext in (".ass", ".ssa"):
        for line in text.splitlines():
            if not line.startswith("Dialogue:"):
                continue
            parts = line[9:].split(",", 9)
            if len(parts) < 10:
                continue
            try:
                st = _parse_ts(parts[1]) + offset_sec
                ed = _parse_ts(parts[2]) + offset_sec
            except ValueError:
                continue
            body = re.sub(r"\{[^}]*\}", "", parts[9]).replace("\\N", "\n").replace("\\n", "\n").strip()
            if body and ed > 0:
                cues.append((st, ed, body))

    out = ["WEBVTT", ""]
    for st, ed, body in cues:
        out.append(f"{_fmt_vtt_ts(st)} --> {_fmt_vtt_ts(ed)}")
        out.append(body)
        out.append("")
    return "\n".join(out)

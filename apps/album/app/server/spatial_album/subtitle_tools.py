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
_EMBEDDED_BITMAP_SUB_CODECS = {"hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "vobsub", "dvb_subtitle", "xsub"}
_ZH_LANG_TOKENS = ("zh", "chi", "zho", "cmn", "chs", "cht", "简", "繁", "中", "国语", "粤语", "cantonese", "mandarin")
_ZH_WORD_RE = re.compile(r"(?:^|[\s._\-\[\(\/])(?:sc|tc|gb|big5)(?:$|[\s._\-\]\)\/])", re.IGNORECASE)
_HARDSUB_CN_RE = re.compile(r"(?:中文字幕|中字|硬字幕|内嵌|双语|简日|繁日|简中|繁中|简英|繁英|国粤双语)", re.IGNORECASE)
_HARDSUB_TOKEN_RE = re.compile(
    r"(?:^|[\s._\-\[\(])(?:chs|cht|sc|tc|zh[-_]?cn|zh[-_]?tw|subbed|csub)(?:$|[\s._\-\]\)])|(?:[-_]c)(?:\.[^.]+)?$",
    re.IGNORECASE,
)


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
                "-vn",
                "-an",
                "-dn",
                "-map",
                f"0:{int(stream_index)}",
                "-f",
                "webvtt",
                str(tmp_vtt),
            ],
            capture_output=True,
            text=True,
            timeout=60,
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

        # Prioritize Chinese tracks first, and rank full dialogue above FORCED/SIGNS tracks
        def _emb_rank(item: dict[str, Any]) -> tuple[int, int, int]:
            lbl = (item.get("label") or "").lower()
            is_zh = 0 if _is_chinese_token(lbl) else 1
            is_forced = 1 if any(k in lbl for k in ("forced", "signs", "songs", "sdh")) else 0
            return (is_zh, is_forced, int(item.get("stream_index") or 0))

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


def has_hardsub_filename_hint(video_path: Path | None, folder: Path | None = None) -> bool:
    """Detect common Chinese hardsub / embedded-Chinese filename or folder markers."""
    samples: list[str] = []
    if video_path is not None:
        samples.append(video_path.stem)
        samples.append(video_path.name)
    if folder is not None:
        samples.append(folder.name)
    for text in samples:
        if not text:
            continue
        if _HARDSUB_CN_RE.search(text) or _HARDSUB_TOKEN_RE.search(text):
            return True
    return False


def probe_media_subtitle_signals(video_path: Path | None) -> dict[str, Any]:
    """Single ffprobe inspection for bitmap subtitle tracks and audio languages."""
    if not video_path or not video_path.is_file():
        return {"bitmap_tracks": [], "audio_langs": []}
    data = run_ffprobe_json(
        video_path,
        show_format=False,
        show_streams=False,
        extra_args=[
            "-show_entries",
            "stream=index,codec_type,codec_name:stream_tags=language,title",
        ],
        timeout=5,
    )
    if not data:
        return {"bitmap_tracks": [], "audio_langs": []}
    bitmap_tracks: list[dict[str, Any]] = []
    audio_langs: list[str] = []
    for s in data.get("streams") or []:
        ctype = str(s.get("codec_type") or "").lower()
        codec = str(s.get("codec_name") or "").lower()
        tags = s.get("tags") or {}
        lang = str(tags.get("language") or "").strip().lower()
        title = str(tags.get("title") or "").strip()
        if ctype == "audio":
            if lang and lang not in ("und", "unknown"):
                audio_langs.append(lang)
            elif title:
                audio_langs.append(title.lower())
        elif ctype == "subtitle" and codec in _EMBEDDED_BITMAP_SUB_CODECS:
            bitmap_tracks.append({
                "stream_index": int(s.get("index", 0)),
                "codec": codec,
                "language": lang,
                "title": title,
            })
    return {"bitmap_tracks": bitmap_tracks, "audio_langs": audio_langs}


def _is_chinese_token(val: str) -> bool:
    low = str(val or "").lower()
    return any(tok in low for tok in _ZH_LANG_TOKENS) or bool(_ZH_WORD_RE.search(low))


def build_default_subtitle_query(movie: dict[str, Any] | None, video_path: Path | None = None) -> str:
    """Construct a clean default search query without requiring manual user input."""
    m = movie or {}
    orig = str(m.get("original_title") or "").strip()
    title = str(m.get("title") or "").strip()
    year = str(m.get("year") or "").strip()
    base = orig or title or (video_path.stem if video_path is not None else "")
    if year and year not in base:
        return f"{base} {year}".strip()
    return base


def inspect_subtitle_context(
    folder: Path | None,
    video_path: Path | None,
    items: list[dict[str, Any]],
    movie: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Classify subtitle availability across external, embedded text, bitmap PGS, and likely hardsub."""
    m = movie or {}
    has_external = any(not it.get("embedded") for it in items)
    has_embedded_text = any(bool(it.get("embedded")) for it in items)
    has_chinese_embedded = any(
        bool(it.get("embedded")) and (_is_chinese_token(it.get("language", "")) or _is_chinese_token(it.get("label", "")))
        for it in items
    )
    signals = probe_media_subtitle_signals(video_path)
    bitmap_tracks = signals["bitmap_tracks"]
    audio_langs = signals["audio_langs"]
    bitmap_zh_count = sum(
        1 for bt in bitmap_tracks if _is_chinese_token(bt.get("language", "")) or _is_chinese_token(bt.get("title", ""))
    )

    is_chinese_audio = any(_is_chinese_token(lang) for lang in audio_langs)
    country = str(m.get("country") or "")
    if not audio_langs and any(c in country for c in ("中国", "香港", "台湾", "华语")):
        is_chinese_audio = True

    hardsub_hint = has_hardsub_filename_hint(video_path, folder)
    default_query = build_default_subtitle_query(m, video_path)

    if has_external:
        status = "external_text"
        should_auto_fetch = False
        reason = "已挂载本地外挂字幕"
    elif has_embedded_text:
        status = "embedded_text"
        if has_chinese_embedded or hardsub_hint or is_chinese_audio:
            should_auto_fetch = False
            reason = "已识别内封文本字幕"
        else:
            should_auto_fetch = True
            reason = "仅有外语内封字幕，可自动联网匹配中文字幕"
    elif hardsub_hint or is_chinese_audio:
        status = "likely_hardsub"
        should_auto_fetch = False
        reason = "检测到中文音轨或内嵌中字标记，默认不自动外挂以防重影"
    elif bitmap_tracks:
        status = "embedded_bitmap_only"
        should_auto_fetch = True
        zh_note = f"（含 {bitmap_zh_count} 条中文 PGS）" if bitmap_zh_count else ""
        reason = f"检测到 {len(bitmap_tracks)} 条内封图形字幕{zh_note}，浏览器不支持直接渲染位图，可自动匹配在线文本字幕"
    else:
        status = "missing"
        should_auto_fetch = True
        reason = "未发现本地字幕，可自动联网搜索并挂载中文字幕"

    return {
        "status": status,
        "bitmap_count": len(bitmap_tracks),
        "bitmap_zh_count": bitmap_zh_count,
        "audio_langs": audio_langs,
        "is_chinese_audio": is_chinese_audio,
        "hardsub_hint": hardsub_hint,
        "should_auto_fetch": should_auto_fetch,
        "default_query": default_query,
        "reason": reason,
    }

"""MediaInfo probing, poster generation, and fanart discovery helpers."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import re
from typing import Any
from urllib.parse import quote

from media_asset import get_or_build_video_poster, run_ffprobe_json
from spatial_album.thumbs import BROWSER_INCOMPATIBLE_AUDIO_CODECS
from spatial_album.cinema.parsing import (
    LANDSCAPE_IMAGE_EXTS,
    POSTER_NAMES,
    _natural_key,
    _parse_ffprobe_fps,
)

logger = logging.getLogger("spatial_album.movies")

def extract_tech_specs(vpath: Path, title_hint: str = "") -> tuple[str, str, str]:
    """Extract normalized `(resolution_tier, dynamic_range, audio_spec)` via ffprobe + filename hints."""
    hint = f"{title_hint} {vpath.name}"
    res_tier = ""
    dyn_range = ""
    audio_sp = ""

    if re.search(r"\b(?:2160p|4k|uhd)\b", hint, re.I):
        res_tier = "4K"
    elif re.search(r"\b1080[pi]\b", hint, re.I):
        res_tier = "1080P"
    elif re.search(r"\b720p\b", hint, re.I):
        res_tier = "720P"
    elif re.search(r"\b(?:480p|576p)\b", hint, re.I):
        res_tier = "480P"

    if re.search(r"dolby\s*vision|\bdovi\b|\bdv\b", hint, re.I):
        dyn_range = "DV"
    elif re.search(r"\bhdr10\+?\b|\bhdr\b", hint, re.I):
        dyn_range = "HDR10"

    if re.search(r"atmos", hint, re.I):
        audio_sp = "Atmos"
    elif re.search(r"truehd", hint, re.I):
        audio_sp = "TrueHD"
    elif re.search(r"\bdts\b", hint, re.I):
        audio_sp = "DTS"
    elif re.search(r"\baac\b", hint, re.I):
        audio_sp = "AAC"

    probe = run_ffprobe_json(vpath, show_format=False, show_streams=True, timeout=4)
    if probe:
        streams = probe.get("streams") or []
        v_stream = next(
            (s for s in streams if str(s.get("codec_type") or "").lower() == "video" and not (s.get("disposition") or {}).get("attached_pic")),
            None,
        )
        a_stream = next((s for s in streams if str(s.get("codec_type") or "").lower() == "audio"), None)
        if v_stream:
            w = int(v_stream.get("width") or 0)
            h = int(v_stream.get("height") or 0)
            if w >= 3600 or h >= 2000:
                res_tier = "4K"
            elif w >= 1800 or h >= 1000:
                res_tier = "1080P"
            elif w >= 1200 or h >= 700:
                res_tier = "720P"
            elif h >= 400:
                res_tier = "480P"
            elif h > 0:
                res_tier = "other"

            transfer = str(v_stream.get("color_transfer") or "").lower()
            primaries = str(v_stream.get("color_primaries") or "").lower()
            side_data = json.dumps(v_stream.get("side_data_list") or []).lower()
            if "dovi" in side_data or "dolby" in side_data:
                dyn_range = "DV"
            elif transfer in {"smpte2084", "arib-std-b67"} or "2020" in primaries:
                dyn_range = dyn_range or "HDR10"
            else:
                dyn_range = dyn_range or "SDR"

        if a_stream and not audio_sp:
            ac = str(a_stream.get("codec_name") or "").lower()
            ch = int(a_stream.get("channels") or 0)
            profile = str(a_stream.get("profile") or "").lower()
            if "atmos" in profile:
                audio_sp = "Atmos"
            elif "truehd" in ac:
                audio_sp = "TrueHD"
            elif "dts" in ac:
                audio_sp = "DTS"
            elif "ac3" in ac or "eac3" in ac:
                audio_sp = "DD+" if "eac3" in ac else "DD"
            elif "aac" in ac:
                audio_sp = "AAC"
            elif ch == 2:
                audio_sp = "Stereo"
            elif ac:
                audio_sp = "Other"
    return res_tier or "", dyn_range or "", audio_sp or ""

def get_season_poster_file(store: Any, movie_id: int, season: int) -> Path | None:
    """Return season-specific poster file if present, falling back to main show poster."""
    row = store.get_raw_movie_row(movie_id)
    if not row:
        return None
    try:
        seasons = json.loads(row["seasons_json"] or "[]")
    except Exception:
        seasons = []
    for s in seasons:
        if int(s.get("season", -1)) == int(season):
            sp = str(s.get("poster_path") or "")
            if sp and Path(sp).is_file():
                return Path(sp)
    return store.get_or_build_poster(movie_id, "poster")

def get_or_build_poster(store: Any, movie_id: int, kind: str = "poster") -> Path | None:
    row = store.get_raw_movie_row(movie_id)
    if not row:
        return None
    field = "fanart_path" if kind == "fanart" else "poster_path"
    img_str = row[field] or row["poster_path"]
    if img_str and Path(img_str).is_file():
        return Path(img_str)

    video_str = row["primary_video_path"]
    if not video_str:
        return None
    return get_or_build_video_poster(Path(video_str), store.thumbs_dir)

def collect_fanart_paths(store: Any, movie_id: int) -> list[Path]:
    """Collect all landscape/fanart images for a movie in deterministic display order."""
    row = store.get_raw_movie_row(movie_id)
    if not row:
        return []

    raw_folder = Path(str(row["folder_path"] or ""))
    is_root_file = raw_folder.is_file()
    folder = raw_folder.parent if is_root_file else raw_folder
    primary_vp = Path(str(row["primary_video_path"] or ""))
    p_stem = primary_vp.stem.lower() if primary_vp.name else raw_folder.stem.lower()

    found: list[Path] = []
    seen: set[Path] = set()
    seen_hashes: set[bytes] = set()
    seen_sigs: list[tuple[int, tuple[int, int, int]]] = []

    def _compute_sig(p: Path) -> tuple[int, tuple[int, int, int]] | None:
        try:
            from PIL import Image

            with Image.open(p) as im:
                small = im.convert("RGB").resize((9, 8), Image.Resampling.BILINEAR)
                rgb_bytes = small.tobytes()
                gray_bytes = small.convert("L").tobytes()
            val = 0
            for row_idx in range(8):
                off = row_idx * 9
                for col_idx in range(8):
                    if gray_bytes[off + col_idx] > gray_bytes[off + col_idx + 1]:
                        val |= 1 << (row_idx * 8 + col_idx)
            n_px = len(rgb_bytes) // 3 or 1
            mean_rgb = (
                sum(rgb_bytes[0::3]) // n_px,
                sum(rgb_bytes[1::3]) // n_px,
                sum(rgb_bytes[2::3]) // n_px,
            )
            return val, mean_rgb
        except Exception:
            return None

    def _add_if_valid(p: Path) -> None:
        if not p.is_file() or p.suffix.lower() not in LANDSCAPE_IMAGE_EXTS:
            return
        try:
            rp = p.resolve()
        except OSError:
            rp = p
        if rp in seen:
            return
        try:
            sha = hashlib.sha1(p.read_bytes()).digest()
        except OSError:
            return
        if sha in seen_hashes:
            return
        sig = _compute_sig(p)
        if sig is not None:
            dhash, mean_rgb = sig
            if dhash.bit_count() >= 4:
                for prev_dhash, prev_rgb in seen_sigs:
                    if prev_dhash.bit_count() < 4:
                        continue
                    rgb_diff = sum(abs(a - b) for a, b in zip(mean_rgb, prev_rgb))
                    if (dhash ^ prev_dhash).bit_count() <= 4 and rgb_diff <= 24:
                        return
            seen_sigs.append(sig)
        seen.add(rp)
        seen_hashes.add(sha)
        found.append(p)

    if row["fanart_path"]:
        _add_if_valid(Path(row["fanart_path"]))

    if folder.is_dir():
        # Root-file movies only match files sharing their own stem so sibling root movies don't mix
        entries = sorted(folder.iterdir(), key=lambda p: _natural_key(p.name))
        for item in entries:
            if not item.is_file() or item.suffix.lower() not in LANDSCAPE_IMAGE_EXTS:
                continue
            low = item.name.lower()
            if is_root_file:
                if low.startswith(f"{p_stem}-") and any(t in low for t in ("fanart", "landscape", "backdrop", "thumb", "banner")):
                    _add_if_valid(item)
                continue
            if any(
                low.startswith(pref)
                for pref in ("fanart", "backdrop", "landscape", "banner", "thumb", f"{p_stem}-fanart", f"{p_stem}-landscape", f"{p_stem}-backdrop")
            ):
                _add_if_valid(item)

        if not is_root_file:
            for sub_name in ("extrafanart", "backdrops", "fanart", "samples"):
                sub_dir = folder / sub_name
                if sub_dir.is_dir():
                    for img in sorted(sub_dir.iterdir(), key=lambda p: _natural_key(p.name)):
                        _add_if_valid(img)

            # Inspect remaining images inside folder for landscape orientation (width > height)
            poster_rp = None
            if row["poster_path"]:
                try:
                    poster_rp = Path(row["poster_path"]).resolve()
                except OSError:
                    pass
            for item in entries:
                if not item.is_file() or item.suffix.lower() not in LANDSCAPE_IMAGE_EXTS:
                    continue
                try:
                    rp = item.resolve()
                except OSError:
                    rp = item
                if rp in seen or (poster_rp and rp == poster_rp):
                    continue
                low = item.name.lower()
                if low in POSTER_NAMES or "-poster." in low or "-cover." in low:
                    continue
                try:
                    from PIL import Image

                    with Image.open(item) as im:
                        w, h = im.size
                    if w > h * 1.15:
                        _add_if_valid(item)
                except Exception:
                    continue

    if not found:
        fallback = store.get_or_build_poster(movie_id, "fanart")
        if fallback:
            _add_if_valid(fallback)
    return found

def list_fanarts(store: Any, movie_id: int) -> list[dict[str, Any]]:
    row = store.get_raw_movie_row(movie_id)
    if not row:
        return []
    ver = quote(str(row["updated_at"] or ""), safe="")
    paths = store._collect_fanart_paths(movie_id)
    return [
        {
            "index": idx,
            "name": p.name,
            "url": f"/api/v1/movies/{movie_id}/fanart?index={idx}&v={ver}",
        }
        for idx, p in enumerate(paths)
    ]

def get_fanart_file(store: Any, movie_id: int, index: int | None = None) -> Path | None:
    if index is None:
        return store.get_or_build_poster(movie_id, "fanart")
    paths = store._collect_fanart_paths(movie_id)
    if 0 <= index < len(paths):
        return paths[index]
    return store.get_or_build_poster(movie_id, "fanart")

def get_movie_mediainfo(store: Any, movie_id: int, episode_index: int = 0) -> dict[str, Any] | None:
    """Probe detailed container, video, audio, and file metadata for a movie episode."""
    m = store.get_movie(movie_id)
    if not m:
        return None
    videos = m.get("videos") or []
    if episode_index < 0 or episode_index >= len(videos):
        return None

    vpath = Path(videos[episode_index]["path"])
    ext_container = vpath.suffix.lstrip(".").upper() or "VIDEO"
    base_info: dict[str, Any] = {
        "movie_id": movie_id,
        "episode_index": episode_index,
        "exists": vpath.is_file(),
        "path": str(vpath),
        "file_name": vpath.name,
        "container": ext_container,
        "file_size": int(videos[episode_index].get("size") or 0),
        "modified_at": "",
        "duration_sec": 0.0,
        "bitrate_kbps": 0.0,
        "width": 0,
        "height": 0,
        "resolution": "",
        "video": None,
        "audio": None,
        "audio_tracks": [],
        "subtitle_streams": [],
    }
    if not vpath.is_file():
        return base_info

    st = vpath.stat()
    cache_key = (str(vpath), int(st.st_mtime_ns), int(st.st_size))
    with store._lock:
        cached = store._mediainfo_cache.get(cache_key)
    if cached is not None:
        return {**cached, "movie_id": movie_id, "episode_index": episode_index}

    info: dict[str, Any] = {
        **base_info,
        "file_size": int(st.st_size),
        "modified_at": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
    }

    probe = run_ffprobe_json(vpath, show_format=True, show_streams=True, timeout=6)
    if probe:
        try:
            fmt = probe.get("format") or {}
            if fmt.get("duration"):
                info["duration_sec"] = round(float(fmt["duration"]), 2)
            if fmt.get("bit_rate"):
                info["bitrate_kbps"] = round(float(fmt["bit_rate"]) / 1000.0, 1)

            video_stream: dict[str, Any] | None = None
            audio_tracks: list[dict[str, Any]] = []
            subtitle_streams: list[dict[str, Any]] = []

            for s in probe.get("streams") or []:
                ctype = str(s.get("codec_type") or "").lower()
                disp = s.get("disposition") or {}
                if ctype == "video" and not disp.get("attached_pic") and video_stream is None:
                    w = int(s.get("width") or 0)
                    h = int(s.get("height") or 0)
                    transfer = str(s.get("color_transfer") or "").lower()
                    primaries = str(s.get("color_primaries") or "").lower()
                    pix_fmt = str(s.get("pix_fmt") or "")
                    is_hdr = transfer in {"smpte2084", "arib-std-b67"} or "2020" in primaries
                    bit_rate = round(float(s["bit_rate"]) / 1000.0, 1) if s.get("bit_rate") else info["bitrate_kbps"]
                    fps = store._parse_ffprobe_fps(s.get("avg_frame_rate") or s.get("r_frame_rate") or "")
                    video_stream = {
                        "codec": str(s.get("codec_name") or "").upper(),
                        "profile": str(s.get("profile") or ""),
                        "pix_fmt": pix_fmt,
                        "dynamic_range": "HDR" if is_hdr else "SDR",
                        "bit_depth": 10 if "10" in pix_fmt else 8,
                        "width": w,
                        "height": h,
                        "resolution": f"{w} x {h}" if w and h else "",
                        "fps": fps,
                        "bitrate_kbps": bit_rate,
                    }
                    info["width"] = w
                    info["height"] = h
                    info["resolution"] = f"{w} x {h}" if w and h else ""
                elif ctype == "audio":
                    tags = s.get("tags") or {}
                    a_codec = str(s.get("codec_name") or "").upper()
                    audio_tracks.append(
                        {
                            "index": len(audio_tracks),
                            "stream_index": int(s.get("index", len(audio_tracks))),
                            "codec": a_codec,
                            "needs_remux": a_codec in BROWSER_INCOMPATIBLE_AUDIO_CODECS,
                            "channels": int(s.get("channels") or 0),
                            "channel_layout": str(s.get("channel_layout") or ""),
                            "sample_rate": int(s.get("sample_rate") or 0),
                            "bitrate_kbps": round(float(s["bit_rate"]) / 1000.0, 1) if s.get("bit_rate") else 0.0,
                            "language": str(tags.get("language") or ""),
                            "title": str(tags.get("title") or ""),
                        }
                    )
                elif ctype == "subtitle":
                    tags = s.get("tags") or {}
                    subtitle_streams.append(
                        {
                            "index": len(subtitle_streams),
                            "stream_index": int(s.get("index", len(subtitle_streams))),
                            "codec": str(s.get("codec_name") or "").upper(),
                            "language": str(tags.get("language") or ""),
                            "title": str(tags.get("title") or ""),
                        }
                    )

            info["video"] = video_stream
            info["audio_tracks"] = audio_tracks
            info["audio"] = audio_tracks[0] if audio_tracks else None
            info["subtitle_streams"] = subtitle_streams
        except Exception as exc:
            logger.debug("ffprobe mediainfo failed for %s: %s", vpath, exc)

    with store._lock:
        if len(store._mediainfo_cache) >= 256:
            store._mediainfo_cache.clear()
        store._mediainfo_cache[cache_key] = info
    return info

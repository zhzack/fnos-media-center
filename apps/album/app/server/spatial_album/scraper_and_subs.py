"""Subtitle conversion (SRT/ASS/VTT with time-offset) and single-movie network scraper."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from difflib import SequenceMatcher
import base64
import binascii
import hashlib
import html as html_lib
import json
import logging
import os
from pathlib import Path
import re
import shutil
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger("spatial_album.scraper")

from media_asset import run_ffprobe_json
from media_clients.tmdb import (
    TMDB_IMAGE_BASE_ORIGINAL as TMDB_ORIGINAL,
    TMDB_IMAGE_BASE_POSTER as TMDB_POSTER,
    TmdbClient,
)
from media_core.codes import (
    CARIB_CODE_RE,
    FC2_CODE_RE,
    JAV_CODE_RE,
    JAV_IGNORE_PREFIXES,
    parse_jav_code,
)
from media_core.nfo import build_movie_nfo_bytes
from media_core.titles import (
    NOISE_RE as _NOISE_RE,
    SEASON_RE as _SEASON_RE,
    clean_release_title as _clean_search_query,
    split_query_variants as _split_query_variants,
    strip_ad_prefix,
    suggest_clean_video_filename,
)
from spatial_album.cinema.art_sync import artwork_candidate_urls, artwork_request_headers, sync_art
from spatial_album.scrape_scoring import (
    AUTO_SCRAPE_MIN_SCORE,
    extract_year_hint,
    is_acceptable_auto_candidate,
    norm_compare as _norm_compare,
    pick_auto_candidate,
    score_scrape_candidate,
)

# 同一番号在批量整理里可能查多次，缓存一下避免重复计费（每次 /movie 约 $0.0008）
_JAVINFO_CACHE: dict[str, list[dict[str, Any]]] = {}
SUB_EXTS = {".vtt", ".srt", ".ass", ".ssa"}


@dataclass
class ScraperConfig:
    """Explicit runtime configuration for network scrapers (keys, proxy, endpoints, asset cache)."""

    http_proxy: str = ""
    tmdb_api_key: str = ""
    javinfo_api_key: str = ""
    javinfo_api_base: str = "https://api.javinfo.dev"
    hide_jav: bool = False
    asset_cache_dir: str = ""

    @classmethod
    def from_settings(cls, settings: dict[str, Any] | None = None, *, asset_cache_dir: str = "") -> "ScraperConfig":
        cfg = settings or {}
        proxy = cfg.get("http_proxy")
        tmdb_key = cfg.get("tmdb_api_key")
        jav_key = cfg.get("javinfo_api_key")
        return cls(
            http_proxy=str(proxy if proxy is not None else os.environ.get("SPATIAL_HTTP_PROXY", "")).strip(),
            tmdb_api_key=str(tmdb_key if tmdb_key else os.environ.get("TMDB_API_KEY", "")).strip(),
            javinfo_api_key=str(jav_key if jav_key is not None else os.environ.get("JAVINFO_API_KEY", "")).strip(),
            javinfo_api_base=os.environ.get("JAVINFO_API_BASE", "https://api.javinfo.dev").strip() or "https://api.javinfo.dev",
            hide_jav=bool(cfg.get("hide_jav", False)),
            asset_cache_dir=str(asset_cache_dir or cfg.get("asset_cache_dir") or _DEFAULT_CONFIG.asset_cache_dir if "_DEFAULT_CONFIG" in globals() else asset_cache_dir).strip(),
        )


_DEFAULT_CONFIG = ScraperConfig.from_settings()


def _resolve_config(config: ScraperConfig | None = None) -> ScraperConfig:
    return config if config is not None else _DEFAULT_CONFIG


def configure_scraper(
    *,
    http_proxy: str | None = None,
    tmdb_api_key: str | None = None,
    javinfo_api_key: str | None = None,
    hide_jav: bool | None = None,
    asset_cache_dir: str | None = None,
) -> ScraperConfig:
    if http_proxy is not None:
        _DEFAULT_CONFIG.http_proxy = http_proxy.strip()
    if tmdb_api_key is not None and tmdb_api_key.strip():
        _DEFAULT_CONFIG.tmdb_api_key = tmdb_api_key.strip()
    if javinfo_api_key is not None:
        _DEFAULT_CONFIG.javinfo_api_key = javinfo_api_key.strip()
    if hide_jav is not None:
        _DEFAULT_CONFIG.hide_jav = bool(hide_jav)
    if asset_cache_dir is not None:
        _DEFAULT_CONFIG.asset_cache_dir = asset_cache_dir.strip()
    return _DEFAULT_CONFIG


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


_EMBEDDED_TEXT_SUB_CODECS = {"subrip", "srt", "ass", "ssa", "webvtt", "mov_text", "text", "ttml"}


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
        import subprocess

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


def _http_get_json(
    url: str,
    timeout: float = 6.0,
    proxy_first: bool = False,
    ua: str = "",
    *,
    config: ScraperConfig | None = None,
) -> Any | None:
    cfg = _resolve_config(config)
    headers = {
        "User-Agent": ua or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
    }
    p_url = cfg.http_proxy or None
    proxies = (p_url, None) if (proxy_first and p_url) else ((None, p_url) if p_url else (None,))
    seen_p: list[str | None] = []
    for pr in proxies:
        if pr not in seen_p:
            seen_p.append(pr)
    for proxy in seen_p:
        try:
            with httpx.Client(timeout=timeout, proxy=proxy, follow_redirects=True) as cli:
                r = cli.get(url, headers=headers)
                if r.status_code == 200:
                    return r.json()
        except Exception:
            continue
    return None


def _http_download(
    url: str,
    dst: Path,
    *,
    config: ScraperConfig | None = None,
    cache_subdir: str = "posters",
) -> bool:
    if not url:
        return False
    cfg = _resolve_config(config)
    cache_file: Path | None = None
    if cfg.asset_cache_dir:
        try:
            url_clean = url.split("?", 1)[0].lower()
            ext = ".png" if url_clean.endswith(".png") else (".webp" if url_clean.endswith(".webp") else ".jpg")
            cdir = Path(cfg.asset_cache_dir) / (cache_subdir or "posters")
            cdir.mkdir(parents=True, exist_ok=True)
            cache_file = cdir / f"{hashlib.sha1(url.encode('utf-8')).hexdigest()}{ext}"
            if cache_file.is_file() and cache_file.stat().st_size > 1024:
                cached_bytes = cache_file.read_bytes()
                if not (dst.is_file() and hashlib.sha1(dst.read_bytes()).digest() == hashlib.sha1(cached_bytes).digest()):
                    dst.write_bytes(cached_bytes)
                return True
        except OSError:
            cache_file = None

    proxies = (cfg.http_proxy, None) if cfg.http_proxy else (None,)
    for target_url in artwork_candidate_urls(url):
        headers = artwork_request_headers(target_url)
        for proxy in proxies:
            try:
                with httpx.Client(timeout=15.0, proxy=proxy, follow_redirects=True) as cli:
                    r = cli.get(target_url, headers=headers)
                    if r.status_code == 200 and len(r.content) > 1024:
                        if cache_file is not None:
                            try:
                                tmp = cache_file.with_suffix(cache_file.suffix + ".tmp")
                                tmp.write_bytes(r.content)
                                tmp.replace(cache_file)
                            except OSError:
                                pass
                        if dst.is_file() and hashlib.sha1(dst.read_bytes()).digest() == hashlib.sha1(r.content).digest():
                            return True
                        dst.write_bytes(r.content)
                        return True
            except Exception as exc:
                logger.debug("Download failed via proxy=%s url=%s: %s", proxy or "direct", target_url, exc)
                continue
    logger.warning("Artwork download failed after retries: %s", url)
    return False


def _search_r18_jav(code_query: str, *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    """Query R18.dev open JSON API for structured JAV metadata and cover URLs."""
    m = JAV_CODE_RE.search(code_query)
    if not m:
        return []
    prefix, num = m.group(1).lower(), m.group(2)
    clean_code = f"{prefix.upper()}-{num}"
    urls = [
        f"https://r18.dev/videos/vod/movies/detail/-/dvd_id={clean_code}/json",
        f"https://r18.dev/videos/vod/movies/detail/-/combined={prefix}{num}/json",
        f"https://r18.dev/videos/vod/movies/detail/-/combined={prefix}00{num}/json",
        f"https://r18.dev/videos/vod/movies/detail/-/combined=1{prefix}00{num}/json",
    ]
    for url in urls:
        data = _http_get_json(url, timeout=5.0, proxy_first=True, ua="curl/8.5.0", config=config)
        if not isinstance(data, dict) or not (data.get("title") or data.get("title_ja") or data.get("title_en")):
            continue
        title = (data.get("title_ja") or data.get("title") or data.get("title_en") or clean_code).strip()
        cover = (
            data.get("jacket_full_url")
            or ((data.get("images") or {}).get("jacket_image") or {}).get("large2")
            or ((data.get("images") or {}).get("jacket_image") or {}).get("large")
            or ""
        ).strip()
        if not cover and data.get("content_id"):
            cid = data["content_id"]
            cover = f"https://pics.dmm.co.jp/digital/video/{cid}/{cid}pl.jpg"
        rdate = str(data.get("release_date") or "")
        actors = [
            (a.get("name_kanji") or a.get("name") or a.get("name_romaji") or "").strip()
            for a in (data.get("actresses") or [])
            if isinstance(a, dict)
        ]
        genres = [
            (c.get("name_ja") or c.get("name_en") or c.get("name") or "").strip()
            for c in (data.get("categories") or [])
            if isinstance(c, dict)
        ]
        director = ""
        if isinstance(data.get("director"), str):
            director = data["director"]
        elif isinstance(data.get("directors"), list) and data["directors"]:
            d0 = data["directors"][0]
            director = d0.get("name_kanji") or d0.get("name") or "" if isinstance(d0, dict) else str(d0)
        return [{
            "source": "r18.dev",
            "source_id": data.get("content_id") or clean_code,
            "media_type": "jav",
            "code": clean_code,
            "title": f"{clean_code} {title}" if clean_code not in title else title,
            "original_title": clean_code,
            "year": rdate[:4] if len(rdate) >= 4 else "",
            "rating": 0.0,
            "runtime_min": int(data.get("runtime_minutes") or 0),
            "overview": (data.get("comment_ja") or data.get("comment_en") or "").strip(),
            "poster_url": cover,
            "fanart_url": cover,
            "directors": [director] if director else [],
            "actors": [a for a in actors if a][:10],
            "genres": [g for g in genres if g][:10],
        }]
    return []


def _http_post_json(
    url: str,
    payload: dict[str, Any],
    timeout: float = 8.0,
    headers: dict[str, str] | None = None,
    proxy_first: bool = False,
    *,
    config: ScraperConfig | None = None,
) -> Any | None:
    cfg = _resolve_config(config)
    base_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
    }
    if headers:
        base_headers.update({k: v for k, v in headers.items() if v})
    p_url = cfg.http_proxy or None
    proxies = (p_url, None) if (proxy_first and p_url) else ((None, p_url) if p_url else (None,))
    seen_p: list[str | None] = []
    for pr in proxies:
        if pr not in seen_p:
            seen_p.append(pr)
    for proxy in seen_p:
        try:
            with httpx.Client(timeout=timeout, proxy=proxy, follow_redirects=True) as cli:
                r = cli.post(url, json=payload, headers=base_headers)
                if r.status_code == 200:
                    return r.json()
        except Exception:
            continue
    return None


def _search_javinfo(code_query: str, *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    """javinfo.dev 聚合接口：POST /movie，用 x-javinfo-key 鉴权。

    官方文档：https://javinfo.dev （API 主机 https://api.javinfo.dev，也可走 RapidAPI）。
    未配置 Key 时静默跳过，不影响后面 r18.dev / DMM 的兜底。
    """
    cfg = _resolve_config(config)
    if not cfg.javinfo_api_key:
        return []
    m = JAV_CODE_RE.search(code_query)
    code = f"{m.group(1).upper()}-{m.group(2)}" if m else code_query.strip().upper()
    if not code:
        return []
    if code in _JAVINFO_CACHE:
        return [dict(item) for item in _JAVINFO_CACHE[code]]

    data = _http_post_json(
        f"{cfg.javinfo_api_base}/movie",
        {"q": code},
        timeout=9.0,
        headers={"x-javinfo-key": cfg.javinfo_api_key},
        proxy_first=False,
        config=cfg,
    )
    if not isinstance(data, dict):
        return []
    item = data.get("result")
    if not isinstance(item, dict):
        return []

    dvd = str(item.get("dvdId") or code).upper().strip()
    title = str(item.get("titleEn") or item.get("titleJa") or "").strip()
    if not title:
        return []
    cover = str(item.get("jacketFullUrl") or item.get("jacketThumbUrl") or "").strip()
    rdate = str(item.get("releaseDate") or "")
    actresses = [str(a).strip() for a in (item.get("actresses") or []) if str(a).strip()]
    genres = [str(g).strip() for g in (item.get("categories") or []) if str(g).strip()]
    directors = [str(d).strip() for d in (item.get("directors") or []) if str(d).strip()]
    runtime = item.get("runtimeMins") or 0
    try:
        runtime_min = int(runtime)
    except Exception:
        runtime_min = 0

    out = [{
        "source": "javinfo.dev",
        "source_id": str(item.get("contentId") or dvd),
        "media_type": "jav",
        "code": dvd,
        "title": f"{dvd} {title}" if dvd and dvd not in title else title,
        "original_title": dvd or code,
        "year": rdate[:4] if len(rdate) >= 4 else "",
        "rating": 0.0,
        "runtime_min": runtime_min,
        "overview": str(item.get("commentEn") or item.get("commentJa") or "").strip(),
        "poster_url": cover,
        "fanart_url": cover,
        "directors": directors[:4],
        "actors": actresses[:10],
        "genres": genres[:10],
    }]
    _JAVINFO_CACHE[code] = [dict(o) for o in out]
    return out


def _search_jav_candidate(code_query: str, *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    """Try javinfo.dev (if key configured), R18.dev, then DMM/FANZA directly for JAV codes."""
    cfg = _resolve_config(config)
    cands = _search_javinfo(code_query, config=cfg)
    if cands:
        return cands
    cands = _search_r18_jav(code_query, config=cfg)
    if cands:
        return cands
    m = JAV_CODE_RE.search(code_query)
    if not m:
        return []
    prefix, num = m.group(1).lower(), m.group(2)
    clean_code = f"{prefix.upper()}-{num}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/125.0 Safari/537.36",
        "Accept-Language": "ja,zh-CN;q=0.8,en;q=0.7",
    }
    cookies = {"age_check_done": "1"}

    proxies: tuple[str | None, ...] = (cfg.http_proxy, None) if cfg.http_proxy else (None,)
    for proxy in proxies:
        try:
            with httpx.Client(timeout=3.5, proxy=proxy, follow_redirects=True, cookies=cookies) as cli:
                detail_html = ""
                geo_blocked = False
                for s_url in (
                    f"https://www.dmm.co.jp/mono/dvd/-/search/=/searchstr={clean_code}/",
                    f"https://www.dmm.co.jp/digital/videoa/-/search/=/searchstr={clean_code}/",
                ):
                    r = cli.get(s_url, headers=headers)
                    if "special.dmm.co.jp" in str(r.url):
                        geo_blocked = True
                        break
                    if r.status_code != 200:
                        continue
                    href_m = re.search(r'href="(https?://www\.dmm\.co\.jp/[^"]*detail/=/cid=[^"]+|/[^"]*detail/=/cid=[^"]+)"', r.text)
                    if href_m:
                        href = href_m.group(1)
                        if href.startswith("/"):
                            href = f"https://www.dmm.co.jp{href}"
                        dr = cli.get(href, headers=headers)
                        if "special.dmm.co.jp" in str(dr.url):
                            geo_blocked = True
                            break
                        if dr.status_code == 200 and 'id="title"' in dr.text:
                            detail_html = dr.text
                            break

                if geo_blocked:
                    break

                if not detail_html:
                    for cv in (f"{prefix}{num}", f"{prefix}00{num}"):
                        dr = cli.get(f"https://www.dmm.co.jp/mono/dvd/-/detail/=/cid={cv}/", headers=headers)
                        if "special.dmm.co.jp" in str(dr.url):
                            break
                        if dr.status_code == 200 and 'age_check' not in str(dr.url) and 'id="title"' in dr.text:
                            detail_html = dr.text
                            break

                if not detail_html:
                    continue

                t_m = re.search(r'<h1[^>]*id="title"[^>]*>(.*?)</h1>', detail_html, re.S)
                title = html_lib.unescape(re.sub(r"<[^>]+>", "", t_m.group(1))).strip() if t_m else clean_code
                c_m = re.search(r'(https://pics\.dmm\.co\.jp/[^"\s]+?(?:pl|ps)\.jpg)', detail_html)
                cover = c_m.group(1).replace("ps.jpg", "pl.jpg") if c_m else ""
                y_m = re.search(r'(\d{4})/\d{2}/\d{2}', detail_html)
                year = y_m.group(1) if y_m else ""
                actors = [
                    html_lib.unescape(a.strip())
                    for a in re.findall(r'article=actress/id=\d+/"[^>]*>([^<]+)<', detail_html)[:8]
                    if a.strip()
                ]
                genres = [
                    html_lib.unescape(g.strip())
                    for g in re.findall(r'article=keyword/id=\d+/"[^>]*>([^<]+)<', detail_html)[:8]
                    if g.strip()
                ]
                return [{
                    "source": "dmm",
                    "source_id": clean_code,
                    "media_type": "jav",
                    "code": clean_code,
                    "title": f"{clean_code} {title}" if clean_code not in title else title,
                    "original_title": clean_code,
                    "year": year,
                    "rating": 0.0,
                    "runtime_min": 0,
                    "overview": "",
                    "poster_url": cover,
                    "fanart_url": cover,
                    "directors": [],
                    "actors": actors,
                    "genres": genres,
                }]
        except Exception:
            continue
    return []


def _tmdb_client(config: ScraperConfig | None = None) -> TmdbClient:
    cfg = _resolve_config(config)
    return TmdbClient(api_key=cfg.tmdb_api_key, proxy=cfg.http_proxy or None)


def _search_tmdb(
    q: str,
    year: str = "",
    endpoint: str = "multi",
    *,
    config: ScraperConfig | None = None,
) -> list[dict[str, Any]]:
    return _tmdb_client(config).search(q, year=year, endpoint=endpoint)


def _search_bangumi(q: str, year: str = "", *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for subj_type in (2, 6):
        url = f"https://api.bgm.tv/search/subject/{quote(q)}?type={subj_type}&responseGroup=medium&max_results=6"
        data = _http_get_json(url, timeout=5.0, proxy_first=False, config=config)
        items = data.get("list") if isinstance(data, dict) else None
        if not items:
            continue
        for item in items:
            rdate = str(item.get("air_date") or "")
            iyr = rdate[:4] if len(rdate) >= 4 else ""
            if year and iyr and iyr != year:
                continue
            imgs = item.get("images") or {}
            cover = imgs.get("large") or imgs.get("common") or imgs.get("medium") or ""
            rating = ((item.get("rating") or {}).get("score")) or 0
            out.append({
                "source": "bangumi",
                "source_id": item.get("id"),
                "media_type": "anime" if subj_type == 2 else "tv",
                "title": html_lib.unescape((item.get("name_cn") or item.get("name") or "").strip()),
                "original_title": html_lib.unescape((item.get("name") or "").strip()),
                "year": iyr,
                "rating": round(float(rating), 1),
                "overview": html_lib.unescape((item.get("summary") or "").strip()),
                "poster_url": cover,
                "fanart_url": cover,
            })
        if out:
            break
    return out[:6]


def _search_tvmaze(q: str, year: str = "", *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    data = _http_get_json(f"https://api.tvmaze.com/search/shows?q={quote(q)}", timeout=5.0, proxy_first=False, config=config)
    if not isinstance(data, list):
        return []
    out: list[dict[str, Any]] = []
    for row in data[:6]:
        show = row.get("show") or {}
        premiered = str(show.get("premiered") or "")
        iyr = premiered[:4] if len(premiered) >= 4 else ""
        if year and iyr and iyr != year:
            continue
        imgs = show.get("image") or {}
        poster = imgs.get("original") or imgs.get("medium") or ""
        rating = ((show.get("rating") or {}).get("average")) or 0
        summary = re.sub(r"<[^>]+>", "", str(show.get("summary") or "")).strip()
        out.append({
            "source": "tvmaze",
            "source_id": show.get("id"),
            "media_type": "tv",
            "title": (show.get("name") or "").strip(),
            "original_title": (show.get("name") or "").strip(),
            "year": iyr,
            "rating": round(float(rating), 1),
            "runtime_min": int(show.get("averageRuntime") or show.get("runtime") or 0),
            "genres": show.get("genres") or [],
            "overview": summary,
            "poster_url": poster,
            "fanart_url": poster,
        })
    return out


def _search_jikan(q: str, year: str = "", *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    data = _http_get_json(f"https://api.jikan.moe/v4/anime?q={quote(q)}&limit=5", timeout=5.0, proxy_first=True, config=config)
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in items:
        iyr = str(item.get("year") or ((item.get("aired") or {}).get("from") or "")[:4])
        if year and iyr and iyr != year:
            continue
        imgs = ((item.get("images") or {}).get("jpg") or {})
        poster = imgs.get("large_image_url") or imgs.get("image_url") or ""
        out.append({
            "source": "jikan",
            "source_id": item.get("mal_id"),
            "media_type": "anime",
            "title": (item.get("title_japanese") or item.get("title") or "").strip(),
            "original_title": (item.get("title") or "").strip(),
            "year": iyr,
            "rating": round(float(item.get("score") or 0), 1),
            "genres": [g.get("name", "") for g in (item.get("genres") or []) if g.get("name")],
            "overview": (item.get("synopsis") or "").strip(),
            "poster_url": poster,
            "fanart_url": poster,
        })
    return out


def _search_itunes(q: str, year: str = "", *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for country in ("cn", "us"):
        url = f"https://itunes.apple.com/search?term={quote(q)}&entity=movie&country={country}&limit=5"
        data = _http_get_json(url, timeout=5.0, proxy_first=(country == "us"), config=config)
        results = data.get("results") if isinstance(data, dict) else None
        if not results:
            continue
        for item in results:
            rdate = str(item.get("releaseDate") or "")
            iyr = rdate[:4] if len(rdate) >= 4 else ""
            if year and iyr and iyr != year:
                continue
            art = str(item.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")
            out.append({
                "source": "itunes",
                "source_id": item.get("trackId"),
                "media_type": "movie",
                "title": (item.get("trackName") or "").strip(),
                "original_title": (item.get("trackCensoredName") or "").strip(),
                "year": iyr,
                "rating": 0.0,
                "runtime_min": int((item.get("trackTimeMillis") or 0) // 60000),
                "genres": [item["primaryGenreName"]] if item.get("primaryGenreName") else [],
                "directors": [item["artistName"]] if item.get("artistName") else [],
                "overview": (item.get("longDescription") or item.get("shortDescription") or "").strip(),
                "poster_url": art,
                "fanart_url": art,
            })
        if out:
            break
    return out


def _search_douban(q: str, year: str = "", *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    db = _http_get_json(f"https://movie.douban.com/j/subject_suggest?q={quote(q)}", timeout=5.0, proxy_first=False, config=config)
    if not isinstance(db, list):
        return []
    out: list[dict[str, Any]] = []
    for entry in db[:5]:
        iyr = str(entry.get("year") or "")
        if year and iyr and iyr != year:
            continue
        title = (entry.get("title") or "").strip()
        if not title:
            continue
        out.append({
            "source": "douban",
            "source_id": entry.get("id") or title,
            "media_type": entry.get("type") or "movie",
            "title": title,
            "original_title": (entry.get("sub_title") or "").strip(),
            "year": iyr,
            "rating": 0.0,
            "overview": (entry.get("episode") or "").strip(),
            "poster_url": (entry.get("img") or "").strip(),
            "fanart_url": "",
        })
    return out


def search_network_candidates(
    query: str,
    year: str = "",
    source: str = "auto",
    media_hint: str = "",
    *,
    year_hint: str = "",
    episode_count: int = 1,
    config: ScraperConfig | None = None,
) -> list[dict[str, Any]]:
    """Search TMDB, Bangumi, TVMaze, Jikan, iTunes, Douban, R18.dev, and DMM in parallel."""
    cfg = _resolve_config(config)
    raw_q = query.strip()
    if not raw_q:
        return []

    clean_q, detected_year, inferred_kind = _clean_search_query(raw_q)
    # Only enforce strict year filtering if user explicitly specified `year`;
    # folder-detected or existing year_hint boosts candidate ranking without dropping hits.
    explicit_year = year.strip()
    target_year = explicit_year or detected_year or year_hint.strip()
    hint = media_hint.strip().lower() or inferred_kind
    jav_parsed = None if cfg.hide_jav else parse_jav_code(raw_q)

    if source in ("javinfo", "jav") and cfg.hide_jav:
        return []

    if source == "javinfo":
        # 只查 javinfo.dev（设置里配了 API Key 才有结果）
        return _search_javinfo(jav_parsed[1] if jav_parsed else raw_q, config=cfg)

    if source == "jav" or (not cfg.hide_jav and source == "auto" and (jav_parsed is not None or hint == "jav")):
        jav_res = _search_jav_candidate(jav_parsed[1] if jav_parsed else raw_q, config=cfg)
        if source == "jav" or jav_res:
            return jav_res

    q_variants = _split_query_variants(clean_q, raw_q)
    primary_q = q_variants[0]
    alt_q = q_variants[1] if len(q_variants) > 1 else ""
    extra_q = q_variants[2] if len(q_variants) > 2 else ""

    tasks: list[tuple[str, Any]] = []
    # Always use TMDB multi so movies in TV folders or TV shows in movie folders are both found
    tmdb_ep = "tv" if source == "tmdb" and hint in ("series", "tv") else ("movie" if source == "tmdb" and hint == "movie" else "multi")

    if source == "tmdb":
        tasks.append(("tmdb", lambda: _search_tmdb(primary_q, explicit_year, tmdb_ep, config=cfg)))
        if alt_q:
            tasks.append(("tmdb_alt", lambda: _search_tmdb(alt_q, explicit_year, "multi", config=cfg)))
        if extra_q:
            tasks.append(("tmdb_extra", lambda: _search_tmdb(extra_q, explicit_year, "multi", config=cfg)))
    elif source == "bangumi":
        tasks.append(("bangumi", lambda: _search_bangumi(primary_q, explicit_year, config=cfg)))
        if alt_q:
            tasks.append(("bangumi_alt", lambda: _search_bangumi(alt_q, explicit_year, config=cfg)))
    elif source == "tvmaze":
        tasks.append(("tvmaze", lambda: _search_tvmaze(primary_q, explicit_year, config=cfg)))
    elif source == "jikan":
        tasks.append(("jikan", lambda: _search_jikan(primary_q, explicit_year, config=cfg)))
    elif source == "itunes":
        tasks.append(("itunes", lambda: _search_itunes(primary_q, explicit_year, config=cfg)))
    elif source == "douban":
        tasks.append(("douban", lambda: _search_douban(primary_q, explicit_year, config=cfg)))
    else:
        want_movie_only = hint == "movie" and episode_count <= 1
        tmdb_auto_ep = "movie" if want_movie_only else "multi"
        tasks.append(("tmdb", lambda: _search_tmdb(primary_q, explicit_year, tmdb_auto_ep, config=cfg)))
        if alt_q and alt_q != primary_q:
            tasks.append(("tmdb_alt", lambda: _search_tmdb(alt_q, explicit_year, tmdb_auto_ep, config=cfg)))
        if extra_q and extra_q not in (primary_q, alt_q):
            tasks.append(("tmdb_extra", lambda: _search_tmdb(extra_q, explicit_year, tmdb_auto_ep, config=cfg)))
        if not want_movie_only:
            tasks.append(("bangumi", lambda: _search_bangumi(primary_q, explicit_year, config=cfg)))
            if alt_q and alt_q != primary_q:
                tasks.append(("bangumi_alt", lambda: _search_bangumi(alt_q, explicit_year, config=cfg)))
            tasks.append(("tvmaze", lambda: _search_tvmaze(primary_q, explicit_year, config=cfg)))
        tasks.append(("douban", lambda: _search_douban(primary_q, explicit_year, config=cfg)))
        tasks.append(("itunes", lambda: _search_itunes(primary_q, explicit_year, config=cfg)))
        if hint in ("anime", "series", "tv") or episode_count > 1:
            tasks.append(("jikan", lambda: _search_jikan(alt_q or primary_q, explicit_year, config=cfg)))

    candidates: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(tasks)))) as pool:
        futs = [(name, pool.submit(fn)) for name, fn in tasks]
        for tname, fut in futs:
            try:
                candidates.extend(fut.result(timeout=7.5))
            except Exception as exc:
                logger.warning("Scraper provider %s failed for query=%r: %s", tname, raw_q, exc)
                continue

    # If Douban returned standard title and TMDB missed Chinese slang, enrich top Douban entry via TMDB
    if source == "auto" and not any(c["source"] == "tmdb" for c in candidates):
        db_entries = [c for c in candidates if c["source"] == "douban"]
        for dbe in db_entries[:2]:
            for t in _search_tmdb(dbe["title"], explicit_year, config=cfg):
                candidates.insert(0, t)

    # Deduplicate same source+id+media_type
    seen: set[tuple[str, str, str]] = set()
    unique: list[dict[str, Any]] = []
    for c in candidates:
        key = (str(c.get("source")), str(c.get("source_id")), str(c.get("media_type") or ""))
        if key in seen:
            continue
        seen.add(key)
        unique.append(c)

    scored: list[tuple[float, dict[str, Any]]] = []
    for c in unique:
        sc = score_scrape_candidate(
            c,
            q_variants,
            target_year=target_year,
            media_hint=hint,
            episode_count=episode_count,
        )
        conf = "high" if sc >= 72.0 else ("medium" if sc >= 42.0 else "low")
        scored.append((sc, {**c, "match_score": sc, "match_confidence": conf}))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    unique = [item for _, item in scored]
    logger.info(
        "Scrape search query=%r clean=%r year=%s hint=%s eps=%d -> %d candidates (top=%r score=%s)",
        raw_q,
        clean_q,
        target_year,
        hint,
        episode_count,
        len(unique[:24]),
        unique[0].get("title") if unique else "",
        unique[0].get("match_score") if unique else 0,
    )
    return unique[:24]


def _enrich_candidate(cand: dict[str, Any], *, config: ScraperConfig | None = None) -> dict[str, Any]:
    src = cand.get("source")
    sid = cand.get("source_id")
    if src == "bangumi" and sid:
        det = _http_get_json(f"https://api.bgm.tv/v0/subjects/{sid}", timeout=5.0, config=config)
        if isinstance(det, dict):
            tags = [t.get("name", "") for t in (det.get("tags") or [])[:8] if isinstance(t, dict) and t.get("name")]
            imgs = det.get("images") or {}
            cover = imgs.get("large") or imgs.get("common") or cand.get("poster_url", "")
            return {
                **cand,
                "title": (det.get("name_cn") or det.get("name") or cand.get("title") or "").strip(),
                "original_title": (det.get("name") or cand.get("original_title") or "").strip(),
                "overview": (det.get("summary") or cand.get("overview") or "").strip(),
                "genres": cand.get("genres") or tags,
                "poster_url": cover,
                "fanart_url": cover,
            }
        return cand

    if src != "tmdb" or not sid:
        return cand
    return _tmdb_client(config).enrich_candidate(cand)


def _is_valid_image_bytes(data: bytes) -> bool:
    if not data:
        return False
    if data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a")):
        return len(data) >= 32
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return len(data) >= 32
    return len(data) > 1024


def _decode_client_image_b64(raw: str, *, max_bytes: int = 16 * 1024 * 1024) -> bytes | None:
    text = str(raw or "").strip()
    if not text:
        return None
    if text.startswith("data:") and "," in text:
        text = text.split(",", 1)[1].strip()
    if len(text) > (max_bytes * 4) // 3 + 16:
        return None
    try:
        data = base64.b64decode(text, validate=False)
    except (binascii.Error, ValueError):
        return None
    if len(data) > max_bytes or not _is_valid_image_bytes(data):
        return None
    return data


def _write_client_image(
    raw_b64: str,
    dst: Path,
    *,
    url: str = "",
    config: ScraperConfig | None = None,
    cache_subdir: str = "posters",
) -> bool:
    data = _decode_client_image_b64(raw_b64)
    if not data:
        return False
    cfg = _resolve_config(config)
    if cfg.asset_cache_dir and url:
        try:
            url_clean = url.split("?", 1)[0].lower()
            ext = ".png" if url_clean.endswith(".png") else (".webp" if url_clean.endswith(".webp") else ".jpg")
            cdir = Path(cfg.asset_cache_dir) / (cache_subdir or "posters")
            cdir.mkdir(parents=True, exist_ok=True)
            cache_file = cdir / f"{hashlib.sha1(url.encode('utf-8')).hexdigest()}{ext}"
            tmp = cache_file.with_suffix(cache_file.suffix + ".tmp")
            tmp.write_bytes(data)
            tmp.replace(cache_file)
        except OSError:
            pass
    if dst.is_file() and hashlib.sha1(dst.read_bytes()).digest() == hashlib.sha1(data).digest():
        return True
    dst.write_bytes(data)
    return True


def apply_candidate_to_folder(
    folder: Path,
    primary_video: Path,
    candidate: dict[str, Any],
    is_root_file: bool = False,
    *,
    previous_nfo: str = "",
    config: ScraperConfig | None = None,
    skip_enrich: bool = False,
    client_assets: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Download poster/fanart, purge stale NFO/artwork sidecars, write fresh metadata, and return saved fields."""
    cfg = _resolve_config(config)
    meta = dict(candidate) if skip_enrich else _enrich_candidate(candidate, config=cfg)
    c_assets = client_assets if isinstance(client_assets, dict) else None
    allow_server_dl = True if c_assets is None else bool(c_assets.get("fallback_server_download", False))
    folder.mkdir(parents=True, exist_ok=True)
    stem = primary_video.stem

    has_season_subdirs = False
    if not is_root_file and folder.is_dir():
        has_season_subdirs = any(
            entry.is_dir() and re.match(r"^(?:season[\s._-]*\d+|s\d{1,2}|第\s*\d+\s*季|specials?)$", entry.name.strip(), re.I)
            for entry in folder.iterdir()
        )
    use_tvshow_nfo = not is_root_file and (has_season_subdirs or (folder / "tvshow.nfo").is_file() and meta.get("media_type") == "tv")

    poster_file = folder / (f"{stem}-poster.jpg" if is_root_file else "poster.jpg")
    fanart_file = folder / (f"{stem}-fanart.jpg" if is_root_file else "fanart.jpg")
    nfo_file = folder / (f"{stem}.nfo" if is_root_file else ("tvshow.nfo" if use_tvshow_nfo else "movie.nfo"))

    # 清理发生在下载之前，所以先攥住现有图片：图片通道不通时，旧海报不能白白丢掉。
    kept_art = {p: p.read_bytes() for p in (poster_file, fanart_file) if p.is_file()}

    # Remove stale competing sidecars BEFORE writing the new scrape result so old posters/NFOs never override or linger
    keep_paths: set[Path] = set()
    try:
        keep_paths.add(nfo_file.resolve())
    except OSError:
        keep_paths.add(nfo_file)

    if is_root_file:
        for stale in (
            folder / f"{stem}.nfo",
            Path(previous_nfo) if previous_nfo else None,
            *(folder / f"{stem}-{tag}{ext}" for tag in ("poster", "fanart") for ext in (".jpg", ".jpeg", ".png", ".webp")),
            folder / f"{stem}.jpg",
        ):
            if stale and stale.is_file():
                try:
                    if stale.resolve() not in keep_paths and stale.resolve() not in {poster_file.resolve(), fanart_file.resolve()}:
                        stale.unlink()
                except OSError:
                    pass
    else:
        stale_nfo_names = {"movie.nfo", "tvshow.nfo", f"{stem}.nfo"}
        if previous_nfo:
            stale_nfo_names.add(Path(previous_nfo).name)
        for entry in list(folder.iterdir()):
            if not entry.is_file():
                continue
            low = entry.name.lower()
            try:
                rp = entry.resolve()
            except OSError:
                rp = entry
            if low.endswith(".nfo") and (entry.name in stale_nfo_names or rp != nfo_file.resolve()):
                if rp != nfo_file.resolve():
                    try:
                        entry.unlink()
                    except OSError:
                        pass
                continue
            if low.endswith((".jpg", ".jpeg", ".png", ".webp")):
                is_old_art = (
                    low in {"poster.jpg", "poster.jpeg", "poster.png", "poster.webp", "folder.jpg", "cover.jpg",
                            "fanart.jpg", "fanart.jpeg", "fanart.png", "fanart.webp", "backdrop.jpg", "backdrop.png",
                            "landscape.jpg", "landscape.png"}
                    or low.startswith(("fanart-", "landscape-", "backdrop-", "banner-", "thumb-", "season"))
                    or low.endswith(("-poster.jpg", "-poster.png", "-fanart.jpg", "-fanart.png"))
                    or entry.name == f"{stem}.jpg"
                )
                if is_old_art and rp not in {poster_file.resolve(), fanart_file.resolve()}:
                    try:
                        entry.unlink()
                    except OSError:
                        pass

    poster_url = str(meta.get("poster_url") or "")
    fanart_url = str(meta.get("fanart_url") or "")
    client_poster_b64 = str(c_assets.get("poster_b64") or "") if c_assets else ""
    client_fanart_b64 = str(c_assets.get("fanart_b64") or "") if c_assets else ""
    client_season_map = c_assets.get("season_posters_b64") if c_assets and isinstance(c_assets.get("season_posters_b64"), dict) else {}

    def _fetch(url: str, dest: Path, sub: str) -> bool:
        b64_payload = client_poster_b64 if sub == "posters" else (client_fanart_b64 if sub == "fanarts" else "")
        if b64_payload and _write_client_image(b64_payload, dest, url=url, config=cfg, cache_subdir=sub):
            return True
        if not allow_server_dl:
            return False
        return _http_download(url, dest, config=cfg, cache_subdir=sub)

    poster_key = poster_url or ("client:poster" if client_poster_b64 else "")
    fanart_key = fanart_url or ("client:fanart" if client_fanart_b64 else "")
    poster_ok = sync_art(poster_key, poster_file, fetch=_fetch, kept=kept_art, cache_subdir="posters")

    if (
        fanart_key
        and not client_fanart_b64
        and fanart_url
        and fanart_url == poster_url
        and poster_ok
        and poster_file.is_file()
    ):
        fanart_bytes = poster_file.read_bytes()
        if not fanart_file.is_file() or fanart_file.read_bytes() != fanart_bytes:
            fanart_file.write_bytes(fanart_bytes)
        fanart_ok = True
    else:
        fanart_ok = sync_art(fanart_key, fanart_file, fetch=_fetch, kept=kept_art, cache_subdir="fanarts")

    # For wide JAV covers downloaded as both poster & fanart, crop right 2:3 front cover to poster.jpg
    if meta.get("media_type") == "jav" and poster_ok:
        try:
            from PIL import Image
            with Image.open(poster_file) as im:
                w, h = im.size
                if w > h * 1.2:
                    if not fanart_ok:
                        im.save(fanart_file, quality=95)
                        fanart_ok = True
                    front_w = int(h * 0.697)
                    im.crop((w - front_w, 0, w, h)).save(poster_file, quality=95)
        except Exception:
            pass

    xml_bytes = build_movie_nfo_bytes(
        meta,
        poster_name=poster_file.name if poster_file.is_file() else "",
        fanart_name=fanart_file.name if fanart_file.is_file() else "",
        stem_fallback=stem,
        include_extended=False,
    )
    nfo_file.write_bytes(xml_bytes)

    if not is_root_file and meta.get("tmdb_seasons"):
        for ts in meta["tmdb_seasons"][:12]:
            s_num = ts.get("season")
            s_url = str(ts.get("poster_url") or "")
            if s_num is None:
                continue
            s_b64 = str(client_season_map.get(str(int(s_num))) or "")
            if not s_b64 and not s_url:
                continue
            sp_file = folder / (f"season{int(s_num):02d}-poster.jpg" if int(s_num) > 0 else "season-specials-poster.jpg")
            if s_b64 and _write_client_image(s_b64, sp_file, url=s_url, config=cfg, cache_subdir="seasons"):
                continue
            if allow_server_dl and s_url:
                _http_download(s_url, sp_file, config=cfg, cache_subdir="seasons")

    logger.info(
        "Applied scrape metadata title=%r source=%s nfo=%s poster=%s fanart=%s",
        meta.get("title") or stem,
        candidate.get("source"),
        nfo_file.name,
        poster_file.is_file(),
        fanart_file.is_file(),
    )

    return {
        "title": meta.get("title") or stem,
        "original_title": meta.get("original_title", ""),
        "year": meta.get("year", ""),
        "rating": float(meta.get("rating") or 0),
        "runtime_min": int(meta.get("runtime_min") or 0),
        "plot": meta.get("overview", ""),
        "genres": meta.get("genres", []),
        "country": meta.get("country", ""),
        "collection_name": meta.get("collection_name", ""),
        "director": ", ".join(meta.get("directors", [])),
        "actors": meta.get("actors", []),
        "poster_path": str(poster_file) if poster_file.is_file() else "",
        "fanart_path": str(fanart_file) if fanart_file.is_file() else "",
        "nfo_path": str(nfo_file),
    }


def organize_jav_movie(
    folder: Path,
    video_paths: list[Path],
    lib_root: Path,
    *,
    is_root_file: bool = False,
    organize_inplace: bool = True,
    config: ScraperConfig | None = None,
) -> dict[str, Any]:
    """Extract JAV code, organize into <lib_root>/<SERIES>/<CODE>/, and generate dual posters & NFOs."""
    cfg = _resolve_config(config)
    primary = video_paths[0]
    parsed = parse_jav_code(primary.stem) or parse_jav_code(folder.name)
    if not parsed:
        raise ValueError(f"未能从「{primary.name}」提取有效 JAV 番号")
    series, code = parsed

    cands = _search_jav_candidate(code, config=cfg)
    candidate = cands[0] if cands else {
        "source": "local",
        "source_id": code,
        "media_type": "jav",
        "code": code,
        "title": code,
        "original_title": code,
        "year": "",
        "rating": 0.0,
        "overview": "",
        "poster_url": "",
        "fanart_url": "",
        "directors": [],
        "actors": [],
        "genres": [],
    }

    target_dir = (lib_root / series / code) if (organize_inplace and lib_root.is_dir()) else folder
    target_dir.mkdir(parents=True, exist_ok=True)

    new_video_paths: list[Path] = []
    same_dir = target_dir.resolve() == folder.resolve()
    for vp in video_paths:
        if not vp.is_file():
            continue
        clean_vname = suggest_clean_video_filename(vp.name)
        clean_vstem = Path(clean_vname).stem
        old_vstem = vp.stem
        dst_v = target_dir / clean_vname

        if dst_v.resolve() != vp.resolve() and not dst_v.exists():
            shutil.move(str(vp), str(dst_v))
            final_vp = dst_v
        elif not same_dir:
            fallback_dst = target_dir / vp.name
            if not fallback_dst.exists():
                shutil.move(str(vp), str(fallback_dst))
                final_vp = fallback_dst
            else:
                final_vp = vp
        else:
            final_vp = vp
        new_video_paths.append(final_vp)

        # Move / rename matching subtitles in source directory
        for sub in list(vp.parent.iterdir()):
            if sub.is_file() and sub.suffix.lower() in SUB_EXTS and sub.stem.lower().startswith(old_vstem.lower()):
                tail = sub.stem[len(old_vstem) :]
                dst_s = target_dir / f"{clean_vstem}{tail}{sub.suffix}"
                if dst_s.resolve() != sub.resolve() and not dst_s.exists():
                    shutil.move(str(sub), str(dst_s))

    # Clean up empty leftover source folder if not root
    if not same_dir and not is_root_file and folder.is_dir() and folder.resolve() != lib_root.resolve():
        try:
            if not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass

    eff_primary = new_video_paths[0] if new_video_paths else (target_dir / suggest_clean_video_filename(primary.name))
    meta = apply_candidate_to_folder(target_dir, eff_primary, candidate, is_root_file=False, config=cfg)

    return {
        "series": series,
        "code": code,
        "matched_online": bool(cands),
        "target_dir": str(target_dir),
        "video_paths": [str(p) for p in new_video_paths],
        "meta": meta,
    }

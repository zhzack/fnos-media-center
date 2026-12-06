"""Subtitle conversion (SRT/ASS/VTT with time-offset) and single-movie network scraper."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import html as html_lib
import json
import os
from pathlib import Path
import re
import shutil
from typing import Any
from urllib.parse import quote
import xml.etree.ElementTree as ET
from xml.dom import minidom

import httpx

TMDB_API_KEY = os.environ.get("TMDB_API_KEY", "f090bb54758cabf231fb605d3e3e0468")
PROXY_URL = os.environ.get("SPATIAL_HTTP_PROXY", "http://127.0.0.1:7897")
# javinfo.dev 聚合 API（POST /movie，需 x-javinfo-key），一个 Key 可查 fanza/dmm/javdb/javbus 等
JAVINFO_API_KEY = os.environ.get("JAVINFO_API_KEY", "")
JAVINFO_API_BASE = os.environ.get("JAVINFO_API_BASE", "https://api.javinfo.dev")
# 同一番号在批量整理里可能查多次，缓存一下避免重复计费（每次 /movie 约 $0.0008）
_JAVINFO_CACHE: dict[str, list[dict[str, Any]]] = {}
TMDB_POSTER = "https://image.tmdb.org/t/p/w500"
TMDB_ORIGINAL = "https://image.tmdb.org/t/p/original"
SUB_EXTS = {".vtt", ".srt", ".ass", ".ssa"}
JAV_CODE_RE = re.compile(r"\b([A-Za-z]{2,6})[-_ ]?(\d{2,5})\b")
FC2_CODE_RE = re.compile(r"FC2[-_]?(?:PPV)?[-_]?(\d{5,7})", re.IGNORECASE)
CARIB_CODE_RE = re.compile(r"(\d{6})[-_](\d{3})")
JAV_IGNORE_PREFIXES = {
    "HTTP", "HTTPS", "PAGE", "SIZE", "PART", "DISC", "TRACK", "EP", "CD", "BD", "DVD",
    "DDP", "ATMOS", "H264", "X264", "X265", "HEVC", "AVC", "AAC", "FLAC", "WEB", "NF",
    "TV", "OVA", "OP", "ED", "SP", "PV", "CM", "MA10P", "RAW", "FLUX", "PSYCHD", "AMZN",
}

def configure_scraper(
    *,
    http_proxy: str | None = None,
    tmdb_api_key: str | None = None,
    javinfo_api_key: str | None = None,
) -> None:
    global PROXY_URL, TMDB_API_KEY, JAVINFO_API_KEY
    if http_proxy is not None:
        PROXY_URL = http_proxy.strip()
    if tmdb_api_key is not None and tmdb_api_key.strip():
        TMDB_API_KEY = tmdb_api_key.strip()
    if javinfo_api_key is not None:
        JAVINFO_API_KEY = javinfo_api_key.strip()


def parse_jav_code(name: str) -> tuple[str, str] | None:
    """Extract (series_prefix, standard_code) from filenames/folders, ignoring tech tokens."""
    clean = re.sub(r"[\(\[][0-9a-fA-F]{8}[\)\]]", "", name).strip()
    clean = re.sub(r"^.*?@", "", clean).strip()
    clean = re.sub(r"^[\[【][^\]】]*[\]】]", "", clean).strip()
    m_fc2 = FC2_CODE_RE.search(clean)
    if m_fc2:
        return "FC2", f"FC2-PPV-{m_fc2.group(1)}"
    m_carib = CARIB_CODE_RE.search(clean)
    if m_carib:
        return "CARIB", f"{m_carib.group(1)}-{m_carib.group(2)}"
    for m in JAV_CODE_RE.finditer(clean):
        pref = m.group(1).upper()
        if pref not in JAV_IGNORE_PREFIXES:
            return pref, f"{pref}-{m.group(2)}"
    return None
_NOISE_RE = re.compile(
    r"\b(?:2160p|1080p|720p|480p|4k|8k|3d|hsbs|hou|sbs|web[-_. ]?dl|webrip|bluray|bdrip|remux|hdr10?|dv|"
    r"dolby|atmos|ddp?5(?:[. ]?1)?|dts[-_. ]?hd|ma|aac|flac|h[. ]?264|h[. ]?265|x264|x265|hevc|avc|10bit|ma10p|"
    r"nf|amzn|dsnp|hmax|atvp|flux|psychd|vcb[-_. ]?studio|varyg|yts|rarbg|chd|wiki|hdc|dual|multi|"
    r"proper|repack|extended|uncut|unrated|directors?[-_. ]?cut|imax)\b",
    re.IGNORECASE,
)
_SEASON_RE = re.compile(r"\bS\d{1,2}(?:NF|E\d{1,3})?\b|\bE\d{1,3}\b|\bSeason\s*\d+\b|第[一二三四五六七八九十\d]+季", re.IGNORECASE)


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


def list_subtitles_for_dir(folder: Path, video_stem: str = "") -> list[dict[str, Any]]:
    """Return subtitle files in `folder`, sorting stem-matching tracks first."""
    if not folder.is_dir():
        return []
    subs = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in SUB_EXTS]
    stem_low = video_stem.lower()
    subs.sort(key=lambda p: (0 if stem_low and p.stem.lower().startswith(stem_low) else 1, p.name.lower()))
    return [{"index": idx, "label": p.name, "name": p.name, "ext": p.suffix.lower(), "path": str(p)} for idx, p in enumerate(subs)]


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


def _http_get_json(url: str, timeout: float = 6.0, proxy_first: bool = False, ua: str = "") -> Any | None:
    headers = {
        "User-Agent": ua or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
    }
    p_url = PROXY_URL or None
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


def _clean_search_query(raw: str) -> tuple[str, str, str]:
    """Strip resolution/codec/group release tags and extract (clean_title, year, inferred_kind)."""
    text = raw.strip()
    inferred_kind = ""
    if JAV_CODE_RE.search(text):
        inferred_kind = "jav"
    if _SEASON_RE.search(text):
        inferred_kind = inferred_kind or "tv"

    # Remove bracketed release tags like [VCB-Studio] / 【1080p】 unless only a 4-digit year
    cleaned = re.sub(r"[\[【][^\]】]*[\]】]", " ", text)
    cleaned = re.sub(r"\((?!\d{4}\))[^)]*\)", " ", cleaned)
    cleaned = re.sub(r"[._]+", " ", cleaned)

    # Extract standalone release year (1940-2029)
    year_found = ""
    ym = re.findall(r"\b(19[4-9]\d|20[0-2]\d)\b", cleaned)
    if ym:
        year_found = ym[-1]

    # Cut off scene suffix starting at season/tech marker if separated by dots
    cut_m = re.search(r"[. _](?:S\d{1,2}(?:NF|E\d{1,3})?|1080p|2160p|720p|WEB[-_. ]?DL|BluRay|BDRip)[. _]", cleaned, re.I)
    if cut_m and cut_m.start() > 2:
        cleaned = cleaned[: cut_m.start()]
    cleaned = _SEASON_RE.sub(" ", cleaned)
    cleaned = _NOISE_RE.sub(" ", cleaned)
    if year_found:
        cleaned = re.sub(rf"\b{year_found}\b", " ", cleaned)
    # Strip trailing isolated hyphen tokens like " -PSYCHD" or " -FLUX"
    cleaned = re.sub(r"\s*-\s*[A-Za-z0-9]*$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" -_")
    return (cleaned or text, year_found, inferred_kind)


def _http_download(url: str, dst: Path) -> bool:
    if not url:
        return False
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/125.0 Safari/537.36"}
    proxies = (PROXY_URL, None) if PROXY_URL else (None,)
    for proxy in proxies:
        try:
            with httpx.Client(timeout=15.0, proxy=proxy, follow_redirects=True) as cli:
                r = cli.get(url, headers=headers)
                if r.status_code == 200 and len(r.content) > 1024:
                    dst.write_bytes(r.content)
                    return True
        except Exception:
            continue
    return False


def _search_r18_jav(code_query: str) -> list[dict[str, Any]]:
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
        data = _http_get_json(url, timeout=5.0, proxy_first=True, ua="curl/8.5.0")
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
) -> Any | None:
    base_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
    }
    if headers:
        base_headers.update({k: v for k, v in headers.items() if v})
    p_url = PROXY_URL or None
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


def _search_javinfo(code_query: str) -> list[dict[str, Any]]:
    """javinfo.dev 聚合接口：POST /movie，用 x-javinfo-key 鉴权。

    官方文档：https://javinfo.dev （API 主机 https://api.javinfo.dev，也可走 RapidAPI）。
    未配置 Key 时静默跳过，不影响后面 r18.dev / DMM 的兜底。
    """
    if not JAVINFO_API_KEY:
        return []
    m = JAV_CODE_RE.search(code_query)
    code = f"{m.group(1).upper()}-{m.group(2)}" if m else code_query.strip().upper()
    if not code:
        return []
    if code in _JAVINFO_CACHE:
        return [dict(item) for item in _JAVINFO_CACHE[code]]

    data = _http_post_json(
        f"{JAVINFO_API_BASE}/movie",
        {"q": code},
        timeout=9.0,
        headers={"x-javinfo-key": JAVINFO_API_KEY},
        proxy_first=False,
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


def _search_jav_candidate(code_query: str) -> list[dict[str, Any]]:
    """Try javinfo.dev (if key configured), R18.dev, then DMM/FANZA directly for JAV codes."""
    cands = _search_javinfo(code_query)
    if cands:
        return cands
    cands = _search_r18_jav(code_query)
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

    for proxy in ("http://127.0.0.1:7897", None):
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


def _search_tmdb(q: str, year: str = "", endpoint: str = "multi") -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for lang in ("zh-CN", "en-US"):
        url = f"https://api.themoviedb.org/3/search/{endpoint}?api_key={TMDB_API_KEY}&query={quote(q)}&language={lang}"
        if year and endpoint in ("movie", "tv"):
            url += f"&{'year' if endpoint == 'movie' else 'first_air_date_year'}={quote(year)}"
        data = _http_get_json(url, timeout=5.0, proxy_first=True)
        if not data or not data.get("results"):
            continue
        for item in data["results"]:
            mtype = item.get("media_type") or endpoint
            if mtype not in ("movie", "tv"):
                continue
            rdate = item.get("release_date") or item.get("first_air_date") or ""
            iyr = rdate[:4] if len(rdate) >= 4 else ""
            if year and iyr and iyr != year:
                continue
            poster_p = item.get("poster_path")
            back_p = item.get("backdrop_path")
            out.append({
                "source": "tmdb",
                "source_id": item.get("id"),
                "media_type": mtype,
                "title": (item.get("title") or item.get("name") or "").strip(),
                "original_title": (item.get("original_title") or item.get("original_name") or "").strip(),
                "year": iyr,
                "rating": round(float(item.get("vote_average") or 0), 1),
                "overview": (item.get("overview") or "").strip(),
                "poster_url": f"{TMDB_POSTER}{poster_p}" if poster_p else "",
                "fanart_url": f"{TMDB_ORIGINAL}{back_p}" if back_p else "",
            })
            if len(out) >= 8:
                return out
        if out:
            return out
    return out


def _search_bangumi(q: str, year: str = "") -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for subj_type in (2, 6):
        url = f"https://api.bgm.tv/search/subject/{quote(q)}?type={subj_type}&responseGroup=medium&max_results=6"
        data = _http_get_json(url, timeout=5.0, proxy_first=False)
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


def _search_tvmaze(q: str, year: str = "") -> list[dict[str, Any]]:
    data = _http_get_json(f"https://api.tvmaze.com/search/shows?q={quote(q)}", timeout=5.0, proxy_first=False)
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


def _search_jikan(q: str, year: str = "") -> list[dict[str, Any]]:
    data = _http_get_json(f"https://api.jikan.moe/v4/anime?q={quote(q)}&limit=5", timeout=5.0, proxy_first=True)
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


def _search_itunes(q: str, year: str = "") -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for country in ("cn", "us"):
        url = f"https://itunes.apple.com/search?term={quote(q)}&entity=movie&country={country}&limit=5"
        data = _http_get_json(url, timeout=5.0, proxy_first=(country == "us"))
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


def _search_douban(q: str, year: str = "") -> list[dict[str, Any]]:
    db = _http_get_json(f"https://movie.douban.com/j/subject_suggest?q={quote(q)}", timeout=5.0, proxy_first=False)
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


def _split_query_variants(clean_q: str, raw_q: str) -> list[str]:
    """Generate clean search variants, including CJK-only / English-only slices for bilingual titles."""
    variants: list[str] = []
    for cand in (clean_q, raw_q):
        c = cand.strip()
        if c and c not in variants:
            variants.append(c)
    cjk = re.findall(r"[\u4e00-\u9fff\u3040-\u30ff]+", clean_q)
    ascii_words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'&: -]*", clean_q)
    cjk_str = " ".join(cjk).strip()
    ascii_str = " ".join(w.strip() for w in ascii_words if len(w.strip()) >= 2).strip()
    for extra in (cjk_str, ascii_str):
        if extra and len(extra) >= 2 and extra not in variants:
            variants.append(extra)
    return variants[:3]


def search_network_candidates(
    query: str,
    year: str = "",
    source: str = "auto",
    media_hint: str = "",
) -> list[dict[str, Any]]:
    """Search TMDB, Bangumi, TVMaze, Jikan, iTunes, Douban, R18.dev, and DMM in parallel."""
    raw_q = query.strip()
    if not raw_q:
        return []

    clean_q, detected_year, inferred_kind = _clean_search_query(raw_q)
    # Only enforce strict year filtering if user explicitly specified `year`;
    # folder-detected year is used solely to boost ranking so results are never dropped.
    explicit_year = year.strip()
    hint = media_hint.strip().lower() or inferred_kind
    jav_parsed = parse_jav_code(raw_q)

    if source == "javinfo":
        # 只查 javinfo.dev（设置里配了 API Key 才有结果）
        return _search_javinfo(jav_parsed[1] if jav_parsed else raw_q)

    if source == "jav" or (source == "auto" and (jav_parsed is not None or hint == "jav")):
        jav_res = _search_jav_candidate(jav_parsed[1] if jav_parsed else raw_q)
        if source == "jav" or jav_res:
            return jav_res

    q_variants = _split_query_variants(clean_q, raw_q)
    primary_q = q_variants[0]
    alt_q = q_variants[1] if len(q_variants) > 1 else ""

    tasks: list[tuple[str, Any]] = []
    # Always use TMDB multi so movies in TV folders or TV shows in movie folders are both found
    tmdb_ep = "tv" if source == "tmdb" and hint in ("series", "tv") else ("movie" if source == "tmdb" and hint == "movie" else "multi")

    if source == "tmdb":
        tasks.append(("tmdb", lambda: _search_tmdb(primary_q, explicit_year, tmdb_ep)))
        if alt_q:
            tasks.append(("tmdb_alt", lambda: _search_tmdb(alt_q, explicit_year, "multi")))
    elif source == "bangumi":
        tasks.append(("bangumi", lambda: _search_bangumi(primary_q, explicit_year)))
        if alt_q:
            tasks.append(("bangumi_alt", lambda: _search_bangumi(alt_q, explicit_year)))
    elif source == "tvmaze":
        tasks.append(("tvmaze", lambda: _search_tvmaze(primary_q, explicit_year)))
    elif source == "jikan":
        tasks.append(("jikan", lambda: _search_jikan(primary_q, explicit_year)))
    elif source == "itunes":
        tasks.append(("itunes", lambda: _search_itunes(primary_q, explicit_year)))
    elif source == "douban":
        tasks.append(("douban", lambda: _search_douban(primary_q, explicit_year)))
    else:
        tasks.append(("tmdb", lambda: _search_tmdb(primary_q, explicit_year, "multi")))
        if alt_q and alt_q != primary_q:
            tasks.append(("tmdb_alt", lambda: _search_tmdb(alt_q, explicit_year, "multi")))
        tasks.append(("bangumi", lambda: _search_bangumi(primary_q, explicit_year)))
        tasks.append(("tvmaze", lambda: _search_tvmaze(primary_q, explicit_year)))
        tasks.append(("douban", lambda: _search_douban(primary_q, explicit_year)))
        tasks.append(("itunes", lambda: _search_itunes(primary_q, explicit_year)))
        if hint in ("anime", "series", "tv"):
            tasks.append(("jikan", lambda: _search_jikan(primary_q, explicit_year)))

    candidates: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=min(7, max(1, len(tasks)))) as pool:
        futs = [(name, pool.submit(fn)) for name, fn in tasks]
        for _, fut in futs:
            try:
                candidates.extend(fut.result(timeout=7.5))
            except Exception:
                continue

    # If Douban returned standard title and TMDB missed Chinese slang, enrich top Douban entry via TMDB
    if source == "auto" and not any(c["source"] == "tmdb" for c in candidates):
        db_entries = [c for c in candidates if c["source"] == "douban"]
        for dbe in db_entries[:2]:
            for t in _search_tmdb(dbe["title"], explicit_year):
                candidates.insert(0, t)

    # Deduplicate same source+id and gently boost items matching detected_year
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, Any]] = []
    for c in candidates:
        key = (str(c.get("source")), str(c.get("source_id")))
        if key in seen:
            continue
        seen.add(key)
        unique.append(c)

    if detected_year and not explicit_year:
        unique.sort(key=lambda c: 0 if c.get("year") == detected_year else 1)
    return unique[:24]


def _enrich_candidate(cand: dict[str, Any]) -> dict[str, Any]:
    src = cand.get("source")
    sid = cand.get("source_id")
    if src == "bangumi" and sid:
        det = _http_get_json(f"https://api.bgm.tv/v0/subjects/{sid}", timeout=5.0)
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
    mtype = "tv" if cand.get("media_type") == "tv" else "movie"
    url = f"https://api.themoviedb.org/3/{mtype}/{sid}?api_key={TMDB_API_KEY}&append_to_response=credits&language=zh-CN"
    det = _http_get_json(url, timeout=6.0, proxy_first=True)
    if not det:
        return cand
    credits = det.get("credits") or {}
    directors = [c["name"] for c in credits.get("crew", []) if c.get("job") == "Director"]
    if not directors and det.get("created_by"):
        directors = [c["name"] for c in det["created_by"] if c.get("name")]
    actors = [c["name"] for c in credits.get("cast", [])[:10] if c.get("name")]
    genres = [g["name"] for g in det.get("genres", []) if g.get("name")]
    runtime = det.get("runtime") or ((det.get("episode_run_time") or [0])[0] if isinstance(det.get("episode_run_time"), list) else 0) or 0
    rdate = det.get("release_date") or det.get("first_air_date") or ""
    poster_p = det.get("poster_path")
    back_p = det.get("backdrop_path")
    return {
        **cand,
        "title": (det.get("title") or det.get("name") or cand.get("title") or "").strip(),
        "original_title": (det.get("original_title") or det.get("original_name") or cand.get("original_title") or "").strip(),
        "year": rdate[:4] if len(rdate) >= 4 else cand.get("year", ""),
        "rating": round(float(det.get("vote_average") or cand.get("rating") or 0), 1),
        "runtime_min": int(runtime),
        "overview": (det.get("overview") or cand.get("overview") or "").strip(),
        "genres": genres,
        "directors": directors,
        "actors": actors,
        "poster_url": f"{TMDB_POSTER}{poster_p}" if poster_p else cand.get("poster_url", ""),
        "fanart_url": f"{TMDB_ORIGINAL}{back_p}" if back_p else cand.get("fanart_url", ""),
    }


def apply_candidate_to_folder(folder: Path, primary_video: Path, candidate: dict[str, Any], is_root_file: bool = False) -> dict[str, Any]:
    """Download poster/fanart, write standard movie.nfo (or <stem>.nfo), and return saved metadata."""
    meta = _enrich_candidate(candidate)
    folder.mkdir(parents=True, exist_ok=True)
    stem = primary_video.stem

    poster_file = folder / (f"{stem}-poster.jpg" if is_root_file else "poster.jpg")
    fanart_file = folder / (f"{stem}-fanart.jpg" if is_root_file else "fanart.jpg")
    nfo_file = folder / (f"{stem}.nfo" if is_root_file else "movie.nfo")

    poster_ok = _http_download(meta.get("poster_url", ""), poster_file)
    fanart_ok = _http_download(meta.get("fanart_url", ""), fanart_file)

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

    root = ET.Element("movie")
    ET.SubElement(root, "title").text = meta.get("title", stem)
    ET.SubElement(root, "originaltitle").text = meta.get("original_title", "")
    ET.SubElement(root, "year").text = meta.get("year", "")
    if meta.get("rating"):
        ET.SubElement(root, "rating").text = str(meta["rating"])
    if meta.get("runtime_min"):
        ET.SubElement(root, "runtime").text = str(meta["runtime_min"])
    ET.SubElement(root, "plot").text = meta.get("overview", "")
    for d in meta.get("directors", []):
        ET.SubElement(root, "director").text = d
    for g in meta.get("genres", []):
        ET.SubElement(root, "genre").text = g
    for a in meta.get("actors", []):
        ae = ET.SubElement(root, "actor")
        ET.SubElement(ae, "name").text = a
    ET.SubElement(root, "poster").text = poster_file.name
    ET.SubElement(root, "fanart").text = fanart_file.name

    xml_bytes = minidom.parseString(ET.tostring(root, encoding="utf-8")).toprettyxml(indent="  ", encoding="utf-8")
    nfo_file.write_bytes(xml_bytes)

    return {
        "title": meta.get("title") or stem,
        "original_title": meta.get("original_title", ""),
        "year": meta.get("year", ""),
        "rating": float(meta.get("rating") or 0),
        "runtime_min": int(meta.get("runtime_min") or 0),
        "plot": meta.get("overview", ""),
        "genres": meta.get("genres", []),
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
) -> dict[str, Any]:
    """Extract JAV code, organize into <lib_root>/<SERIES>/<CODE>/, and generate dual posters & NFOs."""
    primary = video_paths[0]
    parsed = parse_jav_code(primary.stem) or parse_jav_code(folder.name)
    if not parsed:
        raise ValueError(f"未能从「{primary.name}」提取有效 JAV 番号")
    series, code = parsed

    cands = _search_jav_candidate(code)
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
    if target_dir.resolve() != folder.resolve():
        for vp in video_paths:
            if not vp.is_file():
                continue
            dst_v = target_dir / vp.name
            if not dst_v.exists():
                shutil.move(str(vp), str(dst_v))
                new_video_paths.append(dst_v)
            else:
                new_video_paths.append(vp)
            # Also move matching subtitles in source directory
            for sub in list(vp.parent.iterdir()):
                if sub.is_file() and sub.suffix.lower() in SUB_EXTS and sub.stem.lower().startswith(vp.stem.lower()):
                    dst_s = target_dir / sub.name
                    if not dst_s.exists():
                        shutil.move(str(sub), str(dst_s))
        # Clean up empty leftover source folder if not root
        if not is_root_file and folder.is_dir() and folder.resolve() != lib_root.resolve():
            try:
                if not any(folder.iterdir()):
                    folder.rmdir()
            except OSError:
                pass
    else:
        new_video_paths = [vp for vp in video_paths if vp.is_file()]

    eff_primary = new_video_paths[0] if new_video_paths else (target_dir / primary.name)
    meta = apply_candidate_to_folder(target_dir, eff_primary, candidate, is_root_file=False)

    # Also write Kodi/Feiniu code-named sidecar files (<CODE>.nfo, <CODE>-poster.jpg, landscape.jpg)
    poster_p = target_dir / "poster.jpg"
    fanart_p = target_dir / "fanart.jpg"
    nfo_p = target_dir / "movie.nfo"
    if poster_p.is_file():
        code_poster = target_dir / f"{code}-poster.jpg"
        if not code_poster.exists():
            shutil.copy2(str(poster_p), str(code_poster))
    if fanart_p.is_file():
        for extra_name in (f"{code}-fanart.jpg", "landscape.jpg"):
            ep = target_dir / extra_name
            if not ep.exists():
                shutil.copy2(str(fanart_p), str(ep))
    if nfo_p.is_file():
        code_nfo = target_dir / f"{code}.nfo"
        if not code_nfo.exists():
            shutil.copy2(str(nfo_p), str(code_nfo))

    return {
        "series": series,
        "code": code,
        "matched_online": bool(cands),
        "target_dir": str(target_dir),
        "video_paths": [str(p) for p in new_video_paths],
        "meta": meta,
    }

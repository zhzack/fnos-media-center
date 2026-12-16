"""Multi-source keyless online subtitle search, ranking, and download-to-folder service.

Providers (zero API key, zero CAPTCHA):
1. Thunder CID hash (`sub.xmp.sandai.net:8000`) — exact timeline match for Chinese SRT/ASS.
2. Shooter file hash (`www.shooter.cn/api/subapi.php`) — exact timeline match for Chinese SRT/ASS.
3. SubtitleCat (`www.subtitlecat.com`) — title/year query fallback with direct Chinese SRT links.
4. OpenSubtitles Stremio v3 (`opensubtitles-v3.strem.io`) — IMDb ID fallback for multi-lang SRT.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import re
from typing import Any
import urllib.parse
import urllib.request
import zipfile

from spatial_album.subtitle_tools import SUB_EXTS, render_subtitle_as_vtt

logger = logging.getLogger("spatial_album.subtitles")

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36"
_MAX_SUB_BYTES = 5 * 1024 * 1024
_ZH_NAME_RE = re.compile(r"(?:chs|cht|zh[-_]?cn|zh[-_]?tw|zho|chi|简|繁|中英|双语|中文)", re.IGNORECASE)
_BILINGUAL_RE = re.compile(r"(?:chs[&._\-]?eng|cht[&._\-]?eng|中英|双语|简英|繁英)", re.IGNORECASE)


def _opener(proxy: str = "") -> urllib.request.OpenerDirector:
    if proxy:
        return urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener()


def _http_get_bytes(url: str, *, headers: dict[str, str] | None = None, proxy: str = "", timeout: float = 8.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": _UA, **(headers or {})})
    with _opener(proxy).open(req, timeout=timeout) as resp:
        return resp.read(_MAX_SUB_BYTES + 1)


def compute_thunder_cid(video_path: Path) -> str:
    """Compute Thunder/Xunlei 40-char SHA1 CID from first/mid/last 20KB slices."""
    sz = video_path.stat().st_size
    h = hashlib.sha1()
    with video_path.open("rb") as f:
        if sz < 0xF000:
            h.update(f.read())
        else:
            for off in (0, sz // 3, sz - 0x5000):
                f.seek(off)
                h.update(f.read(0x5000))
    return h.hexdigest().upper()


def compute_shooter_hash(video_path: Path) -> str:
    """Compute Shooter/SPlayer 4-block MD5 file hash."""
    sz = video_path.stat().st_size
    if sz < 8192:
        return ""
    parts: list[str] = []
    with video_path.open("rb") as f:
        for off in (4096, sz // 3 * 2, sz // 3, sz - 8192):
            f.seek(max(0, off))
            parts.append(hashlib.md5(f.read(4096)).hexdigest())
    return ";".join(parts)


def _clean_sub_name(raw: str) -> str:
    text = urllib.parse.unquote(str(raw or "")).strip()
    # Strip Windows/Unix upload paths like "Z:\精彩影片\foo.ass"
    text = re.split(r"[/\\]", text)[-1].strip()
    return text or "online_subtitle.srt"


def _detect_lang_label(name: str, raw_lang: str = "") -> tuple[str, str]:
    """Return (lang_code, display_badge)."""
    joined = f"{name} {raw_lang}"
    if _BILINGUAL_RE.search(joined):
        return "zh", "中英双语"
    if _ZH_NAME_RE.search(joined) or any(k in raw_lang.lower() for k in ("zh", "chi", "chn", "中", "简", "繁")):
        return "zh", "中文"
    low = joined.lower()
    if any(k in low for k in (".eng", "_eng", "-en.", "english", " eng")):
        return "en", "英文"
    if any(k in low for k in (".jpn", "-ja.", "japanese", "日文")):
        return "ja", "日文"
    return (raw_lang.lower()[:8] or "und"), (raw_lang or "字幕")


def _extract_ext(name: str, url: str = "", fallback: str = ".srt") -> str:
    for cand in (name, urllib.parse.urlparse(url).path):
        sfx = Path(cand).suffix.lower()
        if sfx in SUB_EXTS:
            return sfx
    return fallback if fallback in SUB_EXTS else ".srt"


def search_thunder_subtitles(video_path: Path | None, *, proxy: str = "") -> list[dict[str, Any]]:
    if not video_path or not video_path.is_file():
        return []
    try:
        cid = compute_thunder_cid(video_path)
        raw = _http_get_bytes(f"http://sub.xmp.sandai.net:8000/subxl/{cid}.json", proxy=proxy, timeout=7.0)
        data = json.loads(raw.decode("utf-8", errors="ignore"))
    except Exception as exc:
        logger.debug("thunder subtitle lookup failed for %s: %s", video_path.name, exc)
        return []
    out: list[dict[str, Any]] = []
    for item in data.get("sublist") or []:
        if not isinstance(item, dict):
            continue
        surl = str(item.get("surl") or "").strip()
        if not surl.startswith(("http://", "https://")):
            continue
        name = _clean_sub_name(str(item.get("sname") or ""))
        ext = _extract_ext(name, surl)
        lang_raw = str(item.get("language") or "")
        lang_code, lang_label = _detect_lang_label(name, lang_raw)
        # Thunder hash results are overwhelmingly Chinese even when language field is garbled/unknown
        if lang_code == "und":
            lang_code, lang_label = "zh", "中文(迅雷匹配)"
        rate = float(item.get("rate") or 0) if str(item.get("rate") or "").replace(".", "", 1).isdigit() else 0.0
        out.append({
            "source": "thunder",
            "source_label": "⚡ 迅雷精准哈希",
            "hash_match": True,
            "name": name,
            "ext": ext,
            "lang": lang_code,
            "lang_label": lang_label,
            "url": surl,
            "score": 100 + (15 if lang_label == "中英双语" else 10 if lang_code == "zh" else 0) + min(rate, 5.0),
        })
    return out


def search_shooter_subtitles(video_path: Path | None, *, proxy: str = "") -> list[dict[str, Any]]:
    if not video_path or not video_path.is_file():
        return []
    try:
        shash = compute_shooter_hash(video_path)
        if not shash:
            return []
        payload = urllib.parse.urlencode({
            "filehash": shash,
            "pathinfo": video_path.name,
            "format": "json",
            "lang": "Chn",
        }).encode("utf-8")
        req = urllib.request.Request(
            "https://www.shooter.cn/api/subapi.php",
            data=payload,
            headers={"User-Agent": "SPlayer"},
        )
        with _opener(proxy).open(req, timeout=7.0) as resp:
            raw = resp.read(_MAX_SUB_BYTES).decode("utf-8", errors="ignore").strip()
        if not raw or not raw.startswith("["):
            return []
        rows = json.loads(raw)
    except Exception as exc:
        logger.debug("thunder subtitle lookup failed for %s: %s", video_path.name, exc)
        return []
    out: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        desc = str(row.get("Desc") or "").strip()
        for fidx, fobj in enumerate(row.get("Files") or []):
            link = str((fobj or {}).get("Link") or "").strip()
            ext_raw = str((fobj or {}).get("Ext") or "srt").strip().lower().lstrip(".")
            ext = f".{ext_raw}" if f".{ext_raw}" in SUB_EXTS else ".srt"
            if not link.startswith(("http://", "https://")):
                continue
            name = f"{video_path.stem}.shooter_{idx + 1}_{fidx + 1}{ext}"
            if desc:
                name = f"{desc} ({ext.upper().lstrip('.')})"
            out.append({
                "source": "shooter",
                "source_label": "⚡ 射手精准哈希",
                "hash_match": True,
                "name": name,
                "ext": ext,
                "lang": "zh",
                "lang_label": "中文",
                "url": link,
                "score": 96 + (4 if ext in (".ass", ".srt") else 0),
            })
    return out


def search_subtitlecat_subtitles(query: str, *, proxy: str = "", limit: int = 6) -> list[dict[str, Any]]:
    q = str(query or "").strip()
    if not q:
        return []
    try:
        url = f"https://www.subtitlecat.com/index.php?search={urllib.parse.quote(q)}"
        html = _http_get_bytes(url, proxy=proxy, timeout=8.0).decode("utf-8", errors="ignore")
    except Exception as exc:
        logger.debug("subtitlecat lookup failed for %s: %s", q, exc)
        return []
    matches = re.findall(r'href="(subs/\d+/[^"]+\.html)"[^>]*>([^<]{2,140})<', html)
    if not matches:
        return []

    # Prioritize entries that look Chinese or match query cleanly
    def _rank_entry(pair: tuple[str, str]) -> tuple[int, int]:
        _, title = pair
        is_zh = 0 if _ZH_NAME_RE.search(title) else 1
        return (is_zh, len(title))

    ranked = sorted(matches[:24], key=_rank_entry)[:3]
    out: list[dict[str, Any]] = []
    for rel_path, title in ranked:
        try:
            dhtml = _http_get_bytes(f"https://www.subtitlecat.com/{rel_path}", proxy=proxy, timeout=7.0).decode(
                "utf-8", errors="ignore"
            )
        except Exception:
            continue
        srts = re.findall(r'href="(/subs/\d+/[^"]+\.srt)"', dhtml)
        if not srts:
            continue
        zh_links = [s for s in srts if any(k in s.lower() for k in ("zh-cn", "zh-tw", ".chs", ".cht", "-zh"))]
        picked = zh_links[:2] if zh_links else srts[:1]
        for s_path in picked:
            full_url = "https://www.subtitlecat.com" + urllib.parse.quote(s_path, safe="/:?=&%")
            fname = _clean_sub_name(s_path)
            lang_code, lang_label = _detect_lang_label(fname, "zh" if s_path in zh_links else "")
            if "zh-cn" in s_path.lower():
                lang_code, lang_label = "zh", "简体中文"
            elif "zh-tw" in s_path.lower():
                lang_code, lang_label = "zh", "繁体中文"
            out.append({
                "source": "subtitlecat",
                "source_label": "🌐 SubtitleCat",
                "hash_match": False,
                "name": fname or title.strip(),
                "ext": ".srt",
                "lang": lang_code,
                "lang_label": lang_label,
                "url": full_url,
                "score": 68 if lang_code == "zh" else 35,
            })
            if len(out) >= limit:
                return out
    return out


def search_opensubtitles_stremio(
    imdb_id: str,
    *,
    category: str = "movie",
    season: int | None = None,
    episode: int | None = None,
    proxy: str = "",
    limit: int = 5,
) -> list[dict[str, Any]]:
    clean_imdb = str(imdb_id or "").strip()
    if not clean_imdb.startswith("tt"):
        return []
    is_series = category in ("series", "anime") and season and episode
    kind = "series" if is_series else "movie"
    ident = f"{clean_imdb}:{int(season)}:{int(episode)}" if is_series else clean_imdb
    try:
        raw = _http_get_bytes(
            f"https://opensubtitles-v3.strem.io/subtitles/{kind}/{ident}.json",
            proxy=proxy,
            timeout=7.0,
        )
        subs = json.loads(raw.decode("utf-8", errors="ignore")).get("subtitles") or []
    except Exception as exc:
        logger.debug("opensubtitles stremio lookup failed for %s: %s", ident, exc)
        return []
    preferred: list[dict[str, Any]] = []
    for s in subs:
        if not isinstance(s, dict):
            continue
        url = str(s.get("url") or "").strip()
        lang = str(s.get("lang") or "").lower()
        if not url.startswith(("http://", "https://")):
            continue
        if lang in ("zho", "chi", "zh", "zht", "chs", "cht"):
            preferred.append({
                "source": "opensubtitles",
                "source_label": "🌐 OpenSubtitles",
                "hash_match": False,
                "name": f"{clean_imdb}.{lang}.srt",
                "ext": ".srt",
                "lang": "zh",
                "lang_label": "中文",
                "url": url,
                "score": 65,
            })
        elif lang == "eng" and len(preferred) < limit:
            preferred.append({
                "source": "opensubtitles",
                "source_label": "🌐 OpenSubtitles",
                "hash_match": False,
                "name": f"{clean_imdb}.eng.srt",
                "ext": ".srt",
                "lang": "en",
                "lang_label": "英文",
                "url": url,
                "score": 28,
            })
        if len(preferred) >= limit:
            break
    return preferred


def search_assrt_subtitles(query: str, *, token: str = "", proxy: str = "", limit: int = 5) -> list[dict[str, Any]]:
    """Optional ASSRT (伪射手) Chinese fansub search when an ASSRT token is configured."""
    tok = str(token or os.environ.get("ASSRT_TOKEN") or "").strip()
    q = str(query or "").strip()
    if not tok or not q:
        return []
    try:
        qs = urllib.parse.urlencode({"token": tok, "q": q, "cnt": str(min(limit, 8)), "no_muxer": "1"})
        raw = _http_get_bytes(f"https://api.assrt.net/v1/sub/search?{qs}", proxy=proxy, timeout=7.0)
        subs = ((json.loads(raw.decode("utf-8", errors="ignore")).get("sub") or {}).get("subs") or [])
    except Exception as exc:
        logger.debug("assrt search failed for %r: %s", q, exc)
        return []
    out: list[dict[str, Any]] = []
    for row in subs[:limit]:
        sub_id = row.get("id")
        if not sub_id:
            continue
        try:
            dqs = urllib.parse.urlencode({"token": tok, "id": str(sub_id)})
            draw = _http_get_bytes(f"https://api.assrt.net/v1/sub/detail?{dqs}", proxy=proxy, timeout=7.0)
            detail_list = ((json.loads(draw.decode("utf-8", errors="ignore")).get("sub") or {}).get("subs") or [])
            if not detail_list:
                continue
            dobj = detail_list[0]
            url = str(dobj.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                continue
            name = _clean_sub_name(str(dobj.get("filename") or row.get("native_name") or f"assrt_{sub_id}.srt"))
            ext = _extract_ext(name, url)
            lang_code, lang_label = _detect_lang_label(name, str((row.get("lang") or {}).get("desc") or "中文"))
            out.append({
                "source": "assrt",
                "source_label": "🌐 伪射手 ASSRT",
                "hash_match": False,
                "name": name,
                "ext": ext,
                "lang": lang_code if lang_code != "und" else "zh",
                "lang_label": lang_label if lang_code != "und" else "中文",
                "url": url,
                "score": 82 if lang_label == "中英双语" else 76,
            })
        except Exception as exc:
            logger.debug("assrt detail failed for id=%s: %s", sub_id, exc)
            continue
    return out


def search_online_subtitles(
    video_path: Path | None,
    *,
    title: str = "",
    original_title: str = "",
    year: str = "",
    imdb_id: str = "",
    category: str = "movie",
    season: int | None = None,
    episode: int | None = None,
    query: str = "",
    proxy: str = "",
    assrt_token: str = "",
    limit: int = 16,
) -> list[dict[str, Any]]:
    """Aggregate hash-exact & query-based online subtitle candidates ranked by quality."""
    manual_q = str(query or "").strip()
    auto_q = manual_q or " ".join(x for x in (original_title or title, year) if x).strip()
    tasks: list[tuple[str, Any]] = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        if video_path and video_path.is_file() and not manual_q:
            tasks.append(("thunder", pool.submit(search_thunder_subtitles, video_path, proxy=proxy)))
            tasks.append(("shooter", pool.submit(search_shooter_subtitles, video_path, proxy=proxy)))
        if auto_q:
            tasks.append(("subtitlecat", pool.submit(search_subtitlecat_subtitles, auto_q, proxy=proxy)))
            if assrt_token or os.environ.get("ASSRT_TOKEN"):
                tasks.append(("assrt", pool.submit(search_assrt_subtitles, auto_q, token=assrt_token, proxy=proxy)))
        if imdb_id and not manual_q:
            tasks.append((
                "opensubtitles",
                pool.submit(
                    search_opensubtitles_stremio,
                    imdb_id,
                    category=category,
                    season=season,
                    episode=episode,
                    proxy=proxy,
                ),
            ))
        raw_items: list[dict[str, Any]] = []
        for provider, fut in tasks:
            try:
                raw_items.extend(fut.result(timeout=10.0) or [])
            except Exception as exc:
                logger.debug("subtitle provider %s failed: %s", provider, exc)
                continue

    dedup: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for item in raw_items:
        u = str(item.get("url") or "")
        if not u or u in seen_urls:
            continue
        seen_urls.add(u)
        dedup.append(item)

    dedup.sort(key=lambda x: (-float(x.get("score") or 0), 0 if x.get("lang") == "zh" else 1, str(x.get("name") or "")))
    return dedup[:limit]


def _extract_subtitle_payload(raw: bytes, ext_hint: str) -> tuple[bytes, str]:
    """Handle raw subtitle bytes, gzip-encoded streams, or zip archives."""
    if raw[:2] == b"\x1f\x8b":
        try:
            raw = gzip.decompress(raw)
        except OSError:
            pass
    if raw[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                cands = [
                    info for info in zf.infolist()
                    if not info.is_dir() and Path(info.filename).suffix.lower() in SUB_EXTS
                ]
                if not cands:
                    raise ValueError("压缩包中未找到 .srt / .ass / .vtt 字幕文件")

                def _zip_rank(info: zipfile.ZipInfo) -> tuple[int, int, int]:
                    n = info.filename.lower()
                    is_zh = 0 if _ZH_NAME_RE.search(n) else 1
                    is_ass = 0 if n.endswith((".srt", ".ass")) else 1
                    return (is_zh, is_ass, -info.file_size)

                cands.sort(key=_zip_rank)
                picked = cands[0]
                return zf.read(picked), Path(picked.filename).suffix.lower()
        except zipfile.BadZipFile as exc:
            raise ValueError("下载的字幕压缩包已损坏") from exc
    ext = ext_hint.lower() if ext_hint.lower() in SUB_EXTS else ".srt"
    return raw, ext


def download_and_save_subtitle(
    url: str,
    *,
    video_path: Path,
    lang: str = "zh",
    ext_hint: str = ".srt",
    source: str = "",
    proxy: str = "",
) -> Path:
    """Download an online subtitle, validate WebVTT cues, and persist beside the video file."""
    clean_url = str(url or "").strip()
    if not clean_url.startswith(("http://", "https://")):
        raise ValueError("无效的字幕下载链接")
    raw = _http_get_bytes(clean_url, proxy=proxy, timeout=15.0)
    if not raw or len(raw) > _MAX_SUB_BYTES:
        raise ValueError("字幕文件为空或超过 5MB 大小限制")
    payload, ext = _extract_subtitle_payload(raw, ext_hint)
    # Guard against HTML error pages saved as .srt
    head_low = payload[:256].lstrip().lower()
    if head_low.startswith((b"<!doctype html", b"<html")):
        raise ValueError("字幕源返回了网页错误页，请尝试其他候选字幕")

    safe_lang = re.sub(r"[^a-zA-Z0-9_-]+", "", lang or "zh")[:12] or "zh"
    safe_src = re.sub(r"[^a-zA-Z0-9_-]+", "", source or "online")[:12] or "online"
    target_dir = video_path.parent
    base_stem = video_path.stem

    candidate = target_dir / f"{base_stem}.{safe_lang}{ext}"
    if candidate.exists():
        for idx in range(1, 30):
            alt = target_dir / f"{base_stem}.{safe_lang}.{safe_src}{idx}{ext}"
            if not alt.exists():
                candidate = alt
                break

    tmp = target_dir / f".tmp_{candidate.name}"
    tmp.write_bytes(payload)
    try:
        vtt = render_subtitle_as_vtt(tmp)
        if "-->" not in vtt:
            raise ValueError("下载的字幕不含有效时间轴内容，请换一条候选")
        tmp.replace(candidate)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return candidate

"""Standalone JAV metadata providers (javinfo.dev, r18.dev, DMM) and folder organizer."""

from __future__ import annotations

import html as html_lib
import logging
from pathlib import Path
import re
import shutil
from typing import Any, Callable

import httpx

from media_core.codes import JAV_CODE_RE, parse_jav_code
from media_core.titles import suggest_clean_video_filename
from spatial_album.subtitle_tools import SUB_EXTS

logger = logging.getLogger("spatial_album.jav_providers")

# 同一番号在批量整理里可能查多次，缓存一下避免重复计费（每次 /movie 约 $0.0008）
_JAVINFO_CACHE: dict[str, list[dict[str, Any]]] = {}


def _cfg_attr(config: Any | None, name: str, default: Any = "") -> Any:
    return getattr(config, name, default) if config is not None else default


def _default_http_get_json(
    url: str,
    timeout: float = 6.0,
    proxy_first: bool = False,
    ua: str = "",
    *,
    config: Any | None = None,
) -> Any | None:
    headers = {
        "User-Agent": ua or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
    }
    p_url = str(_cfg_attr(config, "http_proxy", "") or "") or None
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
        except Exception as exc:  # noqa: BLE001
            logger.debug("JAV GET failed proxy=%s url=%s: %s", proxy or "direct", url, exc)
            continue
    return None


def _default_http_post_json(
    url: str,
    payload: dict[str, Any],
    timeout: float = 8.0,
    headers: dict[str, str] | None = None,
    proxy_first: bool = False,
    *,
    config: Any | None = None,
) -> Any | None:
    base_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0 Safari/537.36",
        "Accept": "application/json, text/plain, */*",
    }
    if headers:
        base_headers.update({k: v for k, v in headers.items() if v})
    p_url = str(_cfg_attr(config, "http_proxy", "") or "") or None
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
        except Exception as exc:  # noqa: BLE001
            logger.debug("JAV POST failed proxy=%s url=%s: %s", proxy or "direct", url, exc)
            continue
    return None


def search_r18_jav(
    code_query: str,
    *,
    config: Any | None = None,
    http_get_json: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """Query R18.dev open JSON API for structured JAV metadata and cover URLs."""
    m = JAV_CODE_RE.search(code_query)
    if not m:
        return []
    get_json = http_get_json or _default_http_get_json
    prefix, num = m.group(1).lower(), m.group(2)
    clean_code = f"{prefix.upper()}-{num}"
    urls = [
        f"https://r18.dev/videos/vod/movies/detail/-/dvd_id={clean_code}/json",
        f"https://r18.dev/videos/vod/movies/detail/-/combined={prefix}{num}/json",
        f"https://r18.dev/videos/vod/movies/detail/-/combined={prefix}00{num}/json",
        f"https://r18.dev/videos/vod/movies/detail/-/combined=1{prefix}00{num}/json",
    ]
    for url in urls:
        data = get_json(url, timeout=5.0, proxy_first=True, ua="curl/8.5.0", config=config)
        if not isinstance(data, dict) or not (data.get("title") or data.get("title_ja") or data.get("title_en")):
            continue
        title = (data.get("title_ja") or data.get("title") or data.get("title_en") or clean_code).strip()
        cover = (
            data.get("jacket_full_url")
            or ((data.get("images") or {}).get("jacket_image") or {}).get("large2")
            or ((data.get("images") or {}).get("jacket_image") or {}).get("large")
            or ""
        ).strip()
        if cover.endswith("ps.jpg"):
            cover = cover[:-6] + "pl.jpg"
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


def search_javinfo(
    code_query: str,
    *,
    config: Any | None = None,
    http_post_json: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """javinfo.dev 聚合接口：POST /movie，用 x-javinfo-key 鉴权。

    未配置 Key 时静默跳过，不影响后面 r18.dev / DMM 的兜底。
    """
    api_key = str(_cfg_attr(config, "javinfo_api_key", "") or "").strip()
    if not api_key:
        return []
    api_base = str(_cfg_attr(config, "javinfo_api_base", "https://api.javinfo.dev") or "https://api.javinfo.dev")
    m = JAV_CODE_RE.search(code_query)
    code = f"{m.group(1).upper()}-{m.group(2)}" if m else code_query.strip().upper()
    if not code:
        return []
    if code in _JAVINFO_CACHE:
        return [dict(item) for item in _JAVINFO_CACHE[code]]

    post_json = http_post_json or _default_http_post_json
    data = post_json(
        f"{api_base}/movie",
        {"q": code},
        timeout=9.0,
        headers={"x-javinfo-key": api_key},
        proxy_first=False,
        config=config,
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
    except (TypeError, ValueError):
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


def search_jav_candidate(
    code_query: str,
    *,
    config: Any | None = None,
    http_get_json: Callable[..., Any] | None = None,
    http_post_json: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    """Try javinfo.dev (if key configured), R18.dev, then DMM/FANZA directly for JAV codes."""
    cands = search_javinfo(code_query, config=config, http_post_json=http_post_json)
    if cands:
        return cands
    cands = search_r18_jav(code_query, config=config, http_get_json=http_get_json)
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

    http_proxy = str(_cfg_attr(config, "http_proxy", "") or "")
    proxies: tuple[str | None, ...] = (http_proxy, None) if http_proxy else (None,)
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
                    href_m = re.search(
                        r'href="(https?://www\.dmm\.co\.jp/[^"]*detail/=/cid=[^"]+|/[^"]*detail/=/cid=[^"]+)"',
                        r.text,
                    )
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
                        if dr.status_code == 200 and "age_check" not in str(dr.url) and 'id="title"' in dr.text:
                            detail_html = dr.text
                            break

                if not detail_html:
                    continue

                t_m = re.search(r'<h1[^>]*id="title"[^>]*>(.*?)</h1>', detail_html, re.S)
                title = html_lib.unescape(re.sub(r"<[^>]+>", "", t_m.group(1))).strip() if t_m else clean_code
                c_m = re.search(r'(https://pics\.dmm\.co\.jp/[^"\s]+?(?:pl|ps)\.jpg)', detail_html)
                cover = c_m.group(1).replace("ps.jpg", "pl.jpg") if c_m else ""
                y_m = re.search(r"(\d{4})/\d{2}/\d{2}", detail_html)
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
        except Exception as exc:  # noqa: BLE001
            logger.debug("DMM query failed proxy=%s code=%s: %s", proxy or "direct", clean_code, exc)
            continue
    return []


def organize_jav_movie(
    folder: Path,
    video_paths: list[Path],
    lib_root: Path,
    *,
    is_root_file: bool = False,
    organize_inplace: bool = True,
    config: Any | None = None,
    search_jav_fn: Callable[..., list[dict[str, Any]]] | None = None,
    apply_candidate_fn: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Extract JAV code, organize into <lib_root>/<SERIES>/<CODE>/, and generate dual posters & NFOs."""
    primary = video_paths[0]
    parsed = parse_jav_code(primary.stem) or parse_jav_code(folder.name)
    if not parsed:
        raise ValueError(f"未能从「{primary.name}」提取有效 JAV 番号")
    series, code = parsed

    search_fn = search_jav_fn or search_jav_candidate
    cands = search_fn(code, config=config)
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

    # When relocating a dedicated folder, carry along existing NFO/artwork sidecars so offline organize never loses them
    if not same_dir and not is_root_file and folder.is_dir() and folder.resolve() != lib_root.resolve():
        for sidecar in list(folder.iterdir()):
            if not sidecar.is_file():
                continue
            low = sidecar.name.lower()
            if low.endswith((".nfo", ".jpg", ".jpeg", ".png", ".webp")):
                dst_sc = target_dir / sidecar.name
                if not dst_sc.exists():
                    try:
                        shutil.move(str(sidecar), str(dst_sc))
                    except OSError:
                        pass

    # Clean up empty leftover source folder if not root
    if not same_dir and not is_root_file and folder.is_dir() and folder.resolve() != lib_root.resolve():
        try:
            if not any(folder.iterdir()):
                folder.rmdir()
        except OSError:
            pass

    eff_primary = new_video_paths[0] if new_video_paths else (target_dir / suggest_clean_video_filename(primary.name))

    # Safeguard: if online lookup failed and target_dir already has an NFO, NEVER overwrite it with an empty stub
    if not cands:
        existing_nfo = next(
            (p for p in (target_dir / "movie.nfo", target_dir / f"{eff_primary.stem}.nfo", target_dir / f"{code}.nfo") if p.is_file()),
            None,
        )
        if existing_nfo is None:
            existing_nfo = next((p for p in sorted(target_dir.glob("*.nfo")) if p.is_file()), None)
        if existing_nfo is not None:
            from spatial_album.cinema.parsing import parse_nfo

            kept = parse_nfo(existing_nfo)
            poster_f = next((target_dir / n for n in ("poster.jpg", "poster.png", "folder.jpg", "cover.jpg") if (target_dir / n).is_file()), None)
            fanart_f = next((target_dir / n for n in ("fanart.jpg", "fanart.png", "backdrop.jpg") if (target_dir / n).is_file()), None)
            logger.info("Online JAV lookup missed for %s; preserving existing NFO %s", code, existing_nfo)
            meta = {
                "title": kept.get("title") or code,
                "original_title": kept.get("original_title") or code,
                "year": kept.get("year") or "",
                "rating": float(kept.get("rating") or 0.0),
                "runtime_min": int(kept.get("runtime_min") or 0),
                "plot": kept.get("plot") or "",
                "genres": kept.get("genres") or [],
                "country": kept.get("country") or "",
                "collection_name": kept.get("collection_name") or "",
                "director": kept.get("director") or "",
                "actors": kept.get("actors") or [],
                "poster_path": str(poster_f) if poster_f else "",
                "fanart_path": str(fanart_f) if fanart_f else "",
                "nfo_path": str(existing_nfo),
            }
            return {
                "series": series,
                "code": code,
                "matched_online": False,
                "target_dir": str(target_dir),
                "video_paths": [str(p) for p in new_video_paths],
                "meta": meta,
            }

    if apply_candidate_fn is None:
        from spatial_album.scraper_and_subs import apply_candidate_to_folder

        apply_candidate_fn = apply_candidate_to_folder
    meta = apply_candidate_fn(target_dir, eff_primary, candidate, is_root_file=False, config=config)

    return {
        "series": series,
        "code": code,
        "matched_online": bool(cands),
        "target_dir": str(target_dir),
        "video_paths": [str(p) for p in new_video_paths],
        "meta": meta,
    }

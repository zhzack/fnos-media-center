"""Standalone general media metadata providers (TMDB, Bangumi, TVMaze, Jikan, iTunes, Douban)."""

from __future__ import annotations

import html as html_lib
import logging
import re
from typing import Any, Callable
from urllib.parse import quote

import httpx

from media_clients.tmdb import TmdbClient

logger = logging.getLogger("spatial_album.media_providers")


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
            logger.debug("Provider GET failed proxy=%s url=%s: %s", proxy or "direct", url, exc)
            continue
    return None


def tmdb_client(config: Any | None = None) -> TmdbClient:
    api_key = str(_cfg_attr(config, "tmdb_api_key", "") or "")
    proxy = str(_cfg_attr(config, "http_proxy", "") or "") or None
    return TmdbClient(api_key=api_key, proxy=proxy)


def search_tmdb(
    q: str,
    year: str = "",
    endpoint: str = "multi",
    *,
    config: Any | None = None,
) -> list[dict[str, Any]]:
    return tmdb_client(config).search(q, year=year, endpoint=endpoint)


def search_bangumi(
    q: str,
    year: str = "",
    *,
    config: Any | None = None,
    http_get_json: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    get_json = http_get_json or _default_http_get_json
    out: list[dict[str, Any]] = []
    for subj_type in (2, 6):
        url = f"https://api.bgm.tv/search/subject/{quote(q)}?type={subj_type}&responseGroup=medium&max_results=6"
        data = get_json(url, timeout=5.0, proxy_first=False, config=config)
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


def search_tvmaze(
    q: str,
    year: str = "",
    *,
    config: Any | None = None,
    http_get_json: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    get_json = http_get_json or _default_http_get_json
    data = get_json(f"https://api.tvmaze.com/search/shows?q={quote(q)}", timeout=5.0, proxy_first=False, config=config)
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


def search_jikan(
    q: str,
    year: str = "",
    *,
    config: Any | None = None,
    http_get_json: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    get_json = http_get_json or _default_http_get_json
    data = get_json(f"https://api.jikan.moe/v4/anime?q={quote(q)}&limit=5", timeout=5.0, proxy_first=True, config=config)
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for item in items:
        iyr = str(item.get("year") or ((item.get("aired") or {}).get("from") or "")[:4])
        if year and iyr and iyr != year:
            continue
        imgs = (item.get("images") or {}).get("jpg") or {}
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


def search_itunes(
    q: str,
    year: str = "",
    *,
    config: Any | None = None,
    http_get_json: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    get_json = http_get_json or _default_http_get_json
    out: list[dict[str, Any]] = []
    for country in ("cn", "us"):
        url = f"https://itunes.apple.com/search?term={quote(q)}&entity=movie&country={country}&limit=5"
        data = get_json(url, timeout=5.0, proxy_first=(country == "us"), config=config)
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


def search_douban(
    q: str,
    year: str = "",
    *,
    config: Any | None = None,
    http_get_json: Callable[..., Any] | None = None,
) -> list[dict[str, Any]]:
    get_json = http_get_json or _default_http_get_json
    db = get_json(f"https://movie.douban.com/j/subject_suggest?q={quote(q)}", timeout=5.0, proxy_first=False, config=config)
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


def _supplement_tmdb_metadata(cand: dict[str, Any], *, config: Any | None = None) -> dict[str, Any]:
    """For non-TMDB candidates, fill missing fanart/actors/directors/plot/rating from TMDB without overwriting title/poster."""
    api_key = str(_cfg_attr(config, "tmdb_api_key", "") or "").strip()
    if not api_key:
        return cand
    mtype = str(cand.get("media_type") or "").strip().lower()
    if mtype == "jav":
        return cand
    poster = str(cand.get("poster_url") or "").strip()
    fanart = str(cand.get("fanart_url") or "").strip()
    needs_fanart = not fanart or fanart == poster
    needs_actors = not (cand.get("actors") or [])
    needs_overview = not str(cand.get("overview") or "").strip()
    if not (needs_fanart or needs_actors or needs_overview):
        return cand

    ep = "tv" if mtype in ("tv", "series", "anime") else ("movie" if mtype == "movie" else "multi")
    year = str(cand.get("year") or "").strip()[:4]
    cli = tmdb_client(config)
    matched: dict[str, Any] | None = None
    for q in (str(cand.get("title") or "").strip(), str(cand.get("original_title") or "").strip()):
        if not q:
            continue
        try:
            hits = cli.search(q, year=year, endpoint=ep) or (cli.search(q, year="", endpoint=ep) if year else [])
        except Exception as exc:  # noqa: BLE001
            logger.debug("TMDB metadata supplement search failed for %r: %s", q, exc)
            continue
        if hits:
            matched = hits[0]
            break
    if not matched:
        return cand

    try:
        full = cli.enrich_candidate(matched) if (needs_actors or needs_overview) else matched
    except Exception as exc:  # noqa: BLE001
        logger.debug("TMDB metadata supplement enrich failed: %s", exc)
        full = matched

    out = dict(cand)
    if needs_fanart and full.get("fanart_url"):
        out["fanart_url"] = full["fanart_url"]
    if needs_actors and full.get("actors"):
        out["actors"] = full["actors"]
    if not (out.get("directors") or []) and full.get("directors"):
        out["directors"] = full["directors"]
    if needs_overview and full.get("overview"):
        out["overview"] = full["overview"]
    if not float(out.get("rating") or 0) and float(full.get("rating") or 0) > 0:
        out["rating"] = full["rating"]
    if not int(out.get("runtime_min") or 0) and int(full.get("runtime_min") or 0) > 0:
        out["runtime_min"] = full["runtime_min"]
    if not str(out.get("country") or "").strip() and full.get("country"):
        out["country"] = full["country"]
    if not str(out.get("collection_name") or "").strip() and full.get("collection_name"):
        out["collection_name"] = full["collection_name"]
    return out


def enrich_candidate(
    cand: dict[str, Any],
    *,
    config: Any | None = None,
    http_get_json: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    src = cand.get("source")
    sid = cand.get("source_id")
    if src == "bangumi" and sid:
        get_json = http_get_json or _default_http_get_json
        det = get_json(f"https://api.bgm.tv/v0/subjects/{sid}", timeout=5.0, config=config)
        if isinstance(det, dict):
            tags = [t.get("name", "") for t in (det.get("tags") or [])[:8] if isinstance(t, dict) and t.get("name")]
            imgs = det.get("images") or {}
            cover = imgs.get("large") or imgs.get("common") or cand.get("poster_url", "")
            enriched = {
                **cand,
                "title": (det.get("name_cn") or det.get("name") or cand.get("title") or "").strip(),
                "original_title": (det.get("name") or cand.get("original_title") or "").strip(),
                "overview": (det.get("summary") or cand.get("overview") or "").strip(),
                "genres": cand.get("genres") or tags,
                "poster_url": cover,
                "fanart_url": cover,
            }
            return _supplement_tmdb_metadata(enriched, config=config)
        return _supplement_tmdb_metadata(cand, config=config)

    if src == "tmdb" and sid:
        return tmdb_client(config).enrich_candidate(cand)
    if src in ("douban", "tvmaze", "jikan", "itunes"):
        return _supplement_tmdb_metadata(cand, config=config)
    return cand

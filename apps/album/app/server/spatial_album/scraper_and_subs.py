"""Orchestrator and backward-compatible facade for media scraping and subtitle tools.

Sub-modules that can also be used completely standalone:
- ``spatial_album.subtitle_tools``: subtitle discovery, embedded extraction, WebVTT rendering
- ``spatial_album.media_providers``: TMDB, Bangumi, TVMaze, Jikan, iTunes, Douban adapters
- ``spatial_album.jav_providers``: javinfo.dev, r18.dev, DMM adapters & JAV organizer
- ``spatial_album.scrape_scoring``: pure candidate matching & auto-accept scoring
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import logging
import os
from pathlib import Path
from typing import Any

import httpx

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
from media_core.titles import (
    NOISE_RE as _NOISE_RE,
    SEASON_RE as _SEASON_RE,
    clean_release_title as _clean_search_query,
    split_query_variants as _split_query_variants,
    strip_ad_prefix,
    suggest_clean_video_filename,
)
from spatial_album import jav_providers, media_providers, metadata_writer
from spatial_album.cinema.art_sync import artwork_candidate_urls, artwork_request_headers
from spatial_album.jav_providers import _JAVINFO_CACHE
from spatial_album.metadata_writer import (
    decode_client_image_b64 as _decode_client_image_b64,
    is_valid_image_bytes as _is_valid_image_bytes,
    write_client_image as _write_client_image,
)
from spatial_album.scrape_scoring import (
    AUTO_SCRAPE_MIN_SCORE,
    extract_year_hint,
    is_acceptable_auto_candidate,
    norm_compare as _norm_compare,
    pick_auto_candidate,
    score_scrape_candidate,
)
from spatial_album.subtitle_tools import (
    SUB_EXTS,
    _EMBEDDED_TEXT_SUB_CODECS,
    _fmt_vtt_ts,
    _parse_ts,
    _read_text_auto,
    extract_embedded_subtitle_vtt,
    list_subtitles_for_dir,
    probe_embedded_subtitles,
    render_subtitle_as_vtt,
)

logger = logging.getLogger("spatial_album.scraper")

__all__ = [
    "AUTO_SCRAPE_MIN_SCORE",
    "CARIB_CODE_RE",
    "FC2_CODE_RE",
    "JAV_CODE_RE",
    "JAV_IGNORE_PREFIXES",
    "SUB_EXTS",
    "TMDB_ORIGINAL",
    "TMDB_POSTER",
    "ScraperConfig",
    "TmdbClient",
    "apply_candidate_to_folder",
    "configure_scraper",
    "extract_embedded_subtitle_vtt",
    "extract_year_hint",
    "is_acceptable_auto_candidate",
    "list_subtitles_for_dir",
    "organize_jav_movie",
    "parse_jav_code",
    "pick_auto_candidate",
    "probe_embedded_subtitles",
    "render_subtitle_as_vtt",
    "score_scrape_candidate",
    "search_network_candidates",
    "strip_ad_prefix",
    "suggest_clean_video_filename",
]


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
            asset_cache_dir=str(
                asset_cache_dir or cfg.get("asset_cache_dir") or _DEFAULT_CONFIG.asset_cache_dir
                if "_DEFAULT_CONFIG" in globals()
                else asset_cache_dir
            ).strip(),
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
        except Exception as exc:  # noqa: BLE001
            logger.debug("GET failed proxy=%s url=%s: %s", proxy or "direct", url, exc)
            continue
    return None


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
        except Exception as exc:  # noqa: BLE001
            logger.debug("POST failed proxy=%s url=%s: %s", proxy or "direct", url, exc)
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
            except Exception as exc:  # noqa: BLE001
                logger.debug("Download failed via proxy=%s url=%s: %s", proxy or "direct", target_url, exc)
                continue
    logger.warning("Artwork download failed after retries: %s", url)
    return False


# ---- Thin provider delegates (keep module-level hooks monkeypatch-friendly) ----


def _search_r18_jav(code_query: str, *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    return jav_providers.search_r18_jav(code_query, config=_resolve_config(config), http_get_json=_http_get_json)


def _search_javinfo(code_query: str, *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    return jav_providers.search_javinfo(code_query, config=_resolve_config(config), http_post_json=_http_post_json)


def _search_jav_candidate(code_query: str, *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    return jav_providers.search_jav_candidate(
        code_query,
        config=_resolve_config(config),
        http_get_json=_http_get_json,
        http_post_json=_http_post_json,
    )


def _tmdb_client(config: ScraperConfig | None = None) -> TmdbClient:
    return media_providers.tmdb_client(_resolve_config(config))


def _search_tmdb(
    q: str,
    year: str = "",
    endpoint: str = "multi",
    *,
    config: ScraperConfig | None = None,
) -> list[dict[str, Any]]:
    return media_providers.search_tmdb(q, year=year, endpoint=endpoint, config=_resolve_config(config))


def _search_bangumi(q: str, year: str = "", *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    return media_providers.search_bangumi(q, year=year, config=_resolve_config(config), http_get_json=_http_get_json)


def _search_tvmaze(q: str, year: str = "", *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    return media_providers.search_tvmaze(q, year=year, config=_resolve_config(config), http_get_json=_http_get_json)


def _search_jikan(q: str, year: str = "", *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    return media_providers.search_jikan(q, year=year, config=_resolve_config(config), http_get_json=_http_get_json)


def _search_itunes(q: str, year: str = "", *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    return media_providers.search_itunes(q, year=year, config=_resolve_config(config), http_get_json=_http_get_json)


def _search_douban(q: str, year: str = "", *, config: ScraperConfig | None = None) -> list[dict[str, Any]]:
    return media_providers.search_douban(q, year=year, config=_resolve_config(config), http_get_json=_http_get_json)


def _enrich_candidate(cand: dict[str, Any], *, config: ScraperConfig | None = None) -> dict[str, Any]:
    return media_providers.enrich_candidate(cand, config=_resolve_config(config), http_get_json=_http_get_json)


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
    explicit_year = year.strip()
    target_year = explicit_year or detected_year or year_hint.strip()
    hint = media_hint.strip().lower() or inferred_kind
    jav_parsed = None if cfg.hide_jav else parse_jav_code(raw_q)

    if source in ("javinfo", "jav") and cfg.hide_jav:
        return []

    if source == "javinfo":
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
            except Exception as exc:  # noqa: BLE001
                logger.warning("Scraper provider %s failed for query=%r: %s", tname, raw_q, exc)
                continue

    if source == "auto" and not any(c["source"] == "tmdb" for c in candidates):
        db_entries = [c for c in candidates if c["source"] == "douban"]
        for dbe in db_entries[:2]:
            for t in _search_tmdb(dbe["title"], explicit_year, config=cfg):
                candidates.insert(0, t)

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
    return metadata_writer.apply_candidate_to_folder(
        folder,
        primary_video,
        candidate,
        is_root_file=is_root_file,
        previous_nfo=previous_nfo,
        config=cfg,
        skip_enrich=skip_enrich,
        client_assets=client_assets,
        enrich_fn=_enrich_candidate,
        http_download_fn=_http_download,
    )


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
    return jav_providers.organize_jav_movie(
        folder,
        video_paths,
        lib_root,
        is_root_file=is_root_file,
        organize_inplace=organize_inplace,
        config=cfg,
        search_jav_fn=_search_jav_candidate,
        apply_candidate_fn=apply_candidate_to_folder,
    )

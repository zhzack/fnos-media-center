"""Multi-source movie/TV torrent search engine (SolidTorrents, Apibay, Nyaa, Torznab + TMDB expansion)."""

from __future__ import annotations

import concurrent.futures
from dataclasses import dataclass, field
import datetime
import logging
import os
import re
from typing import Any
import urllib.parse
import xml.etree.ElementTree as ET

import requests

from spatial_album.acquire.aria2_client import DEFAULT_MOVIE_TRACKERS, format_bytes
from spatial_album.acquire.routing import (
    fetch_acgnx_rss,
    fetch_mikan_rss,
    fetch_nyaa_compatible_rss,
    parse_size_text,
    resolve_active_sources,
)

logger = logging.getLogger("spatial_album.acquire.search_movie")

CHINESE_MOVIE_KEYWORDS = [
    "中文字幕", "中文", "中字", "简繁", "繁简", "双语字幕", "双语双字", "中英双字", "中英字幕",
    "国语", "国英", "国粤", "台配", "内嵌中字", "精校字幕", "简中", "繁中", "CHS", "CHT",
    "Mandarin", "Cantonese", "4ksj", "Hao4K", "BBQDDQ", "DYTT", "阳光电影", "梦幻天堂",
]


@dataclass
class MovieTorrent:
    title: str
    info_hash: str
    magnet: str
    seeders: int
    leechers: int
    size_bytes: int
    size_str: str
    source: str
    resolution: str = "Unknown"
    quality_tags: list[str] = field(default_factory=list)
    is_chinese: bool = False
    pub_date: str = ""
    score: float = 0.0
    torrent_url: str = ""


def parse_nyaa_size(size_str: str) -> int:
    return parse_size_text(size_str)


def build_magnet(info_hash: str, title: str, trackers: list[str] = DEFAULT_MOVIE_TRACKERS) -> str:
    dn = urllib.parse.quote(title)
    tr_params = "&".join("tr=" + urllib.parse.quote(t) for t in trackers)
    return f"magnet:?xt=urn:btih:{info_hash}&dn={dn}&{tr_params}"


def analyze_title(title: str) -> tuple[str, list[str], bool]:
    """Extract resolution tier, quality/audio tags, and Chinese subtitle/audio flag from torrent title."""
    t_lower = title.lower()
    res = "Other"
    if re.search(r"\b(2160p|4k|uhd)\b", t_lower):
        res = "4K"
    elif re.search(r"\b(1080p|1080i|fhd)\b", t_lower):
        res = "1080p"
    elif re.search(r"\b(720p|hd)\b", t_lower):
        res = "720p"

    tags: list[str] = []
    if re.search(r"\b(bluray|bdrip|brrip)\b", t_lower):
        tags.append("BluRay")
    if "remux" in t_lower:
        tags.append("REMUX")
    if re.search(r"\b(web-dl|webrip)\b", t_lower):
        tags.append("WEB-DL")
    if "hdr10+" in t_lower:
        tags.append("HDR10+")
    elif "hdr" in t_lower:
        tags.append("HDR")
    if "dolby vision" in t_lower or re.search(r"\b(dovi|dv)\b", t_lower):
        tags.append("DV")
    if "atmos" in t_lower:
        tags.append("Atmos")
    if "dts" in t_lower:
        tags.append("DTS")
    if "hevc" in t_lower or "x265" in t_lower or "h.265" in t_lower:
        tags.append("x265")
    elif "x264" in t_lower or "h.264" in t_lower:
        tags.append("x264")

    is_chinese = any(k.lower() in t_lower for k in CHINESE_MOVIE_KEYWORDS) or any(k in title for k in CHINESE_MOVIE_KEYWORDS)
    if is_chinese:
        tags.append("中字/国语")
    return res, tags, is_chinese


class MovieMetadataFetcher:
    """TMDB query helper expanding localized Chinese titles with original English title & year."""

    @staticmethod
    def get_movie_info(
        query: str,
        session: requests.Session,
        *,
        tmdb_api_key: str = "",
    ) -> dict[str, Any] | None:
        api_key = str(tmdb_api_key or os.environ.get("TMDB_API_KEY", "")).strip()
        if not api_key:
            return None
        clean_q = query.strip()
        year_m = re.search(r"(?:^|[\s._(\[])((?:19|20)\d{2})(?:[\s._)\]]|$)", clean_q)
        yr_hint = year_m.group(1) if year_m else ""
        clean_q = re.sub(r"[\(\[\{（【].*?[\)\]\}）】]", " ", clean_q)
        if yr_hint:
            clean_q = re.sub(rf"\b{yr_hint}\b", " ", clean_q)
        clean_q = " ".join(clean_q.split()).strip()
        url = "https://api.themoviedb.org/3/search/multi"
        params = {"api_key": api_key, "query": clean_q or query.strip(), "language": "zh-CN"}
        try:
            resp = session.get(url, params=params, timeout=5)
            if resp.status_code == 200:
                data = resp.json()
                results = [r for r in (data.get("results") or []) if r.get("media_type") in ("movie", "tv", None)]
                if results:
                    if yr_hint:
                        exact_yr = [
                            r for r in results
                            if (r.get("release_date") or r.get("first_air_date") or "")[:4] == yr_hint
                        ]
                        top = exact_yr[0] if exact_yr else results[0]
                    else:
                        top = results[0]
                    rdate = top.get("release_date") or top.get("first_air_date") or ""
                    return {
                        "title": top.get("title") or top.get("name") or "",
                        "original_title": top.get("original_title") or top.get("original_name") or "",
                        "year": rdate[:4],
                        "overview": top.get("overview", ""),
                        "rating": top.get("vote_average", 0.0),
                    }
        except Exception as exc:
            logger.debug("TMDB expansion lookup failed for %r: %s", query, exc)
        return None


class MovieSearchEngine:
    """Aggregate public and configured Torznab indexers with deduplication and quality scoring."""

    def __init__(
        self,
        acquire_cfg: dict[str, Any] | None = None,
        *,
        proxy: str | None = None,
        tmdb_api_key: str = "",
    ) -> None:
        self.cfg = acquire_cfg or {}
        self.tmdb_api_key = str(tmdb_api_key or self.cfg.get("search", {}).get("tmdb_api_key", "") or "").strip()
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            )
        })
        effective_proxy = proxy or str(self.cfg.get("search", {}).get("proxy", "") or "")
        if effective_proxy:
            self.session.proxies = {"http": effective_proxy, "https": effective_proxy}

    def search_solidtorrents(self, query: str, max_pages: int = 2, api_url: str | None = None) -> list[MovieTorrent]:
        results: list[MovieTorrent] = []
        base_url = api_url or "https://solidtorrents.to/api/v1/search"
        delim = "&" if "?" in base_url else "?"
        for page in range(1, max_pages + 1):
            skip = (page - 1) * 20
            url = f"{base_url}{delim}q={urllib.parse.quote(query)}&sort=seeders&skip={skip}"
            try:
                resp = self.session.get(url, timeout=9)
                if resp.status_code != 200:
                    break
                items = resp.json().get("results", [])
                if not items:
                    break
                for it in items:
                    info_hash = str(it.get("infohash", "")).strip().upper()
                    if len(info_hash) != 40:
                        continue
                    title = str(it.get("title", ""))
                    size_b = int(it.get("size", 0))
                    res, tags, is_zh = analyze_title(title)
                    results.append(MovieTorrent(
                        title=title,
                        info_hash=info_hash,
                        magnet=build_magnet(info_hash, title),
                        seeders=int(it.get("seeders", 0)),
                        leechers=int(it.get("leechers", 0)),
                        size_bytes=size_b,
                        size_str=format_bytes(size_b),
                        source="SolidTorrents",
                        resolution=res,
                        quality_tags=tags,
                        is_chinese=is_zh,
                        pub_date=str(it.get("updatedAt", ""))[:10],
                    ))
                if len(items) < 20:
                    break
            except Exception as exc:
                logger.debug("SolidTorrents query error for %r: %s", query, exc)
                break
        return results

    def search_apibay(self, query: str, allowed_keywords: list[str], api_url: str | None = None) -> list[MovieTorrent]:
        results: list[MovieTorrent] = []
        if not re.search(r"[a-zA-Z0-9]", query):
            return results
        base_url = api_url or "https://apibay.org/q.php"
        delim = "&" if "?" in base_url else "?"
        url = f"{base_url}{delim}q={urllib.parse.quote(query)}&cat=200"
        try:
            resp = self.session.get(url, timeout=9)
            if resp.status_code != 200:
                return results
            items = resp.json()
            if not isinstance(items, list):
                return results

            match_pats = []
            for k in allowed_keywords:
                clean_k = k.strip()
                if len(clean_k) >= 2:
                    words = [re.escape(w) for w in re.split(r"[\s._\-]+", clean_k) if w]
                    if words:
                        match_pats.append(r"[\s._\-]+".join(words))

            for it in items:
                if str(it.get("id")) == "0" or it.get("info_hash") == "0000000000000000000000000000000000000000":
                    continue
                info_hash = str(it.get("info_hash", "")).strip().upper()
                if len(info_hash) != 40:
                    continue
                title = str(it.get("name", ""))
                if match_pats and not any(re.search(pat, title.lower(), re.I) for pat in match_pats):
                    continue
                size_b = int(it.get("size", 0))
                added = str(it.get("added", ""))
                pub = datetime.datetime.fromtimestamp(int(added)).strftime("%Y-%m-%d") if added.isdigit() else ""
                res, tags, is_zh = analyze_title(title)
                results.append(MovieTorrent(
                    title=title,
                    info_hash=info_hash,
                    magnet=build_magnet(info_hash, title),
                    seeders=int(it.get("seeders", 0)),
                    leechers=int(it.get("leechers", 0)),
                    size_bytes=size_b,
                    size_str=format_bytes(size_b),
                    source="ThePirateBay",
                    resolution=res,
                    quality_tags=tags,
                    is_chinese=is_zh,
                    pub_date=pub,
                ))
        except Exception as exc:
            logger.debug("Apibay query error for %r: %s", query, exc)
        return results

    def _map_rss_items(self, raw_items: list[dict[str, Any]], *, force_chinese: bool = False) -> list[MovieTorrent]:
        out: list[MovieTorrent] = []
        for it in raw_items:
            title = str(it.get("title") or "")
            info_hash = str(it.get("info_hash") or "").upper()
            size_b = int(it.get("size_bytes") or 0)
            res, tags, is_zh = analyze_title(title)
            if force_chinese or re.search(r"[\u4e00-\u9fff]", title):
                is_zh = True
                if "中字/国语" not in tags and "中字" not in tags:
                    tags.append("中字")
            out.append(MovieTorrent(
                title=title,
                info_hash=info_hash,
                magnet=str(it.get("magnet") or "") or build_magnet(info_hash, title),
                seeders=int(it.get("seeders") or 0),
                leechers=int(it.get("leechers") or 0),
                size_bytes=size_b,
                size_str=format_bytes(size_b) if size_b > 0 else str(it.get("size_str_raw") or "未知"),
                source=str(it.get("source") or "RSS"),
                resolution=res,
                quality_tags=tags,
                is_chinese=is_zh,
                pub_date=str(it.get("pub_date") or ""),
                torrent_url=str(it.get("torrent_url") or ""),
            ))
        return out

    def search_nyaa(self, query: str, rss_url: str | None = None, *, category: str = "0_0") -> list[MovieTorrent]:
        raw = fetch_nyaa_compatible_rss(
            self.session,
            query,
            base_url=rss_url or "https://nyaa.si/?page=rss",
            category=category,
            source_name="Nyaa",
        )
        return self._map_rss_items(raw)

    def search_acgnx(self, query: str, rss_url: str | None = None) -> list[MovieTorrent]:
        raw = fetch_acgnx_rss(self.session, query, rss_url=rss_url or "https://share.acgnx.se/rss.xml")
        return self._map_rss_items(raw, force_chinese=True)

    def search_mikan(self, query: str, rss_url: str | None = None) -> list[MovieTorrent]:
        raw = fetch_mikan_rss(self.session, query, rss_url=rss_url or "https://mikanani.me/RSS/Search")
        return self._map_rss_items(raw, force_chinese=True)

    def search_sukebei(self, query: str, base_url: str | None = None, *, category: str = "1_1") -> list[MovieTorrent]:
        raw = fetch_nyaa_compatible_rss(
            self.session,
            query,
            base_url=base_url or "https://sukebei.nyaa.si",
            category=category,
            source_name="Sukebei",
            allow_direct_fallback=True,
        )
        return self._map_rss_items(raw)

    def search_torznab(self, query: str, torznab_url: str, api_key: str = "") -> list[MovieTorrent]:
        results: list[MovieTorrent] = []
        if not torznab_url:
            return results
        delim = "&" if "?" in torznab_url else "?"
        url = f"{torznab_url}{delim}t=search&q={urllib.parse.quote(query)}&cat=2000"
        if api_key:
            url += f"&apikey={urllib.parse.quote(api_key)}"
        try:
            resp = self.session.get(url, timeout=12)
            if resp.status_code != 200:
                return results
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item"):
                title_el = item.find("title")
                title = title_el.text if title_el is not None and title_el.text else ""
                info_hash = ""
                for attr in item.findall("{http://torznab.com/schemas/2015/feed}attr"):
                    if attr.get("name") == "infohash":
                        info_hash = str(attr.get("value", "")).strip().upper()
                        break
                link_el = item.find("link")
                link_text = link_el.text if link_el is not None and link_el.text else ""
                enc = item.find("enclosure")
                enc_url = enc.get("url", "") if enc is not None else ""
                if not info_hash:
                    for u in (link_text, enc_url):
                        if u and "btih:" in u.lower():
                            m = re.search(r"btih:([a-fA-F0-9]{40}|[a-zA-Z2-7]{32})", u)
                            if m:
                                info_hash = m.group(1).upper()
                                break
                if len(info_hash) != 40:
                    continue
                seeds = 0
                for attr in item.findall("{http://torznab.com/schemas/2015/feed}attr"):
                    if attr.get("name") == "seeders":
                        try:
                            seeds = int(attr.get("value", 0))
                        except (TypeError, ValueError):
                            seeds = 0
                        break
                size_b = 0
                size_el = item.find("size")
                if size_el is not None and size_el.text and size_el.text.isdigit():
                    size_b = int(size_el.text)
                elif enc is not None and str(enc.get("length", "")).isdigit():
                    size_b = int(enc.get("length", 0))
                pub_el = item.find("pubDate")
                pub = pub_el.text[:16] if pub_el is not None and pub_el.text else ""
                res, tags, is_zh = analyze_title(title)
                results.append(MovieTorrent(
                    title=title,
                    info_hash=info_hash,
                    magnet=build_magnet(info_hash, title),
                    seeders=seeds,
                    leechers=0,
                    size_bytes=size_b,
                    size_str=format_bytes(size_b) if size_b > 0 else "未知",
                    source="Jackett/Prowlarr",
                    resolution=res,
                    quality_tags=tags,
                    is_chinese=is_zh,
                    pub_date=pub,
                ))
        except Exception as exc:
            logger.debug("Torznab query error for %r: %s", query, exc)
        return results

    def search_all(
        self,
        query: str,
        prefer_zh: bool = False,
        resolution_filter: str | None = None,
        min_seeds: int = 1,
        sort_mode: str = "smart",
        *,
        category: str = "movie",
        sources: list[str] | None = None,
        hide_jav: bool = False,
    ) -> tuple[list[MovieTorrent], dict[str, Any] | None]:
        meta = MovieMetadataFetcher.get_movie_info(query, self.session, tmdb_api_key=self.tmdb_api_key)
        search_terms: set[str] = {query.strip()}
        allowed_keywords: list[str] = [query.strip()]
        if meta:
            t = str(meta.get("title", "")).strip()
            orig = str(meta.get("original_title", "")).strip()
            yr = str(meta.get("year", "")).strip()
            if t:
                search_terms.add(t)
                allowed_keywords.append(t)
            if orig and orig != t:
                search_terms.add(orig)
                allowed_keywords.append(orig)
                if yr:
                    search_terms.add(f"{orig} {yr}")

        all_items: list[MovieTorrent] = []
        cfg_idx = self.cfg.get("indexers", {})
        active_sources = resolve_active_sources(category, sources, cfg_idx, hide_jav=hide_jav)
        nyaa_cat = "1_0" if category in ("anime_airing", "anime_archive") else ("2_0" if category == "audio_other" else "0_0")
        sukebei_cat = "1_1" if category == "anime_adult" else "0_0"

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            futures = []
            for term in search_terms:
                if "solidtorrents" in active_sources:
                    futures.append(executor.submit(self.search_solidtorrents, term, 2, (cfg_idx.get("solidtorrents") or {}).get("url")))
                if "apibay" in active_sources and re.search(r"[a-zA-Z0-9]", term):
                    futures.append(executor.submit(self.search_apibay, term, allowed_keywords, (cfg_idx.get("apibay") or {}).get("url")))
                if "nyaa" in active_sources:
                    futures.append(executor.submit(self.search_nyaa, term, (cfg_idx.get("nyaa") or {}).get("url"), category=nyaa_cat))
                if "acgnx" in active_sources:
                    futures.append(executor.submit(self.search_acgnx, term, (cfg_idx.get("acgnx") or {}).get("url")))
                if "mikan" in active_sources:
                    futures.append(executor.submit(self.search_mikan, term, (cfg_idx.get("mikan") or {}).get("url")))
                if "sukebei" in active_sources:
                    futures.append(executor.submit(self.search_sukebei, term, (cfg_idx.get("sukebei") or {}).get("url"), category=sukebei_cat))
                if "torznab" in active_sources:
                    tc = cfg_idx.get("torznab") or {}
                    if tc.get("url"):
                        futures.append(executor.submit(self.search_torznab, term, tc.get("url"), tc.get("api_key", "")))
            for fut in concurrent.futures.as_completed(futures):
                try:
                    res = fut.result()
                    if res:
                        all_items.extend(res)
                except Exception as exc:
                    logger.debug("Indexer future failed: %s", exc)

        dedup: dict[str, MovieTorrent] = {}
        for it in all_items:
            h = it.info_hash
            if h not in dedup:
                dedup[h] = it
            else:
                existing = dedup[h]
                if it.seeders > existing.seeders:
                    existing.seeders = it.seeders
                if it.source not in existing.source:
                    existing.source = f"{existing.source}+{it.source}"

        filtered: list[MovieTorrent] = []
        for it in dedup.values():
            if it.seeders < min_seeds:
                continue
            if resolution_filter:
                rf = resolution_filter.upper()
                if rf == "4K" and it.resolution != "4K":
                    continue
                if rf == "1080P" and it.resolution != "1080p":
                    continue
                if rf == "720P" and it.resolution != "720p":
                    continue
            filtered.append(it)

        for it in filtered:
            score = float(min(it.seeders * 10, 2500))
            if it.seeders == 0:
                score -= 5000.0
            if it.resolution == "4K":
                score += 150.0
            elif it.resolution == "1080p":
                score += 100.0
            elif it.resolution == "720p":
                score += 40.0
            if "BluRay" in it.quality_tags or "REMUX" in it.quality_tags:
                score += 80.0
            elif "WEB-DL" in it.quality_tags:
                score += 40.0
            if "DV" in it.quality_tags or "HDR" in it.quality_tags:
                score += 40.0
            if "Atmos" in it.quality_tags:
                score += 30.0
            if prefer_zh and it.is_chinese:
                score += 1500.0
            elif it.is_chinese:
                score += 300.0
            it.score = score

        if sort_mode == "seeds":
            filtered.sort(key=lambda x: (x.seeders, x.score), reverse=True)
        elif sort_mode == "size":
            filtered.sort(key=lambda x: (x.size_bytes, x.seeders), reverse=True)
        else:
            filtered.sort(key=lambda x: (x.score, x.seeders, x.size_bytes), reverse=True)
        return filtered, meta


def serialize_movie_torrent(it: MovieTorrent) -> dict[str, Any]:
    tags = list(it.quality_tags)
    if it.is_chinese and "中字" not in tags and "国语" not in tags:
        tags.insert(0, "中字")
    return {
        "title": it.title,
        "resolution": it.resolution,
        "size": it.size_str,
        "seeders": it.seeders,
        "leechers": it.leechers,
        "tags": tags,
        "source": it.source,
        "magnet": it.magnet,
        "torrent_url": it.torrent_url,
        "hash": it.info_hash,
        "is_chinese": it.is_chinese,
    }

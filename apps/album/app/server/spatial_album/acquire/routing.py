"""Resource routing matrix and RSS adapters for ACGNX, Mikan, Nyaa, and Sukebei."""

from __future__ import annotations

import logging
import re
from typing import Any
import urllib.parse
import xml.etree.ElementTree as ET

import requests

logger = logging.getLogger("spatial_album.acquire.routing")

_BTIH_RE = re.compile(r"btih:([A-Fa-f0-9]{40}|[A-Za-z2-7]{32})", re.IGNORECASE)
_MIKAN_HASH_RE = re.compile(r"/Download/[^/]+/([A-Fa-f0-9]{40})\.torrent", re.IGNORECASE)
_ACGNX_SIZE_RE = re.compile(r"\|\s*([\d.]+)\s*([KMGT]?i?B)\s*\|", re.IGNORECASE)

SOURCE_META: dict[str, dict[str, Any]] = {
    "acgnx": {"key": "acgnx", "label": "末日动漫 ACGNX", "adult": False, "kind": "anime"},
    "mikan": {"key": "mikan", "label": "蜜柑计划 Mikan", "adult": False, "kind": "anime"},
    "nyaa": {"key": "nyaa", "label": "Nyaa (Anime/综合)", "adult": False, "kind": "general"},
    "sukebei": {"key": "sukebei", "label": "Sukebei (里番/JAV)", "adult": True, "kind": "adult"},
    "apibay": {"key": "apibay", "label": "ThePirateBay", "adult": False, "kind": "movie"},
    "solidtorrents": {"key": "solidtorrents", "label": "SolidTorrents", "adult": False, "kind": "movie"},
    "torznab": {"key": "torznab", "label": "Jackett/Prowlarr", "adult": False, "kind": "movie"},
}

RESOURCE_PRESETS: list[dict[str, Any]] = [
    {
        "key": "auto",
        "label": "🤖 智能识别",
        "description": "自动识别电影/剧集或番号并调度常规全源",
        "default_sources": ["solidtorrents", "apibay", "nyaa", "acgnx", "torznab"],
        "adult": False,
    },
    {
        "key": "anime_airing",
        "label": "🌸 当季新番",
        "description": "新番周更优先蜜柑 Mikan + 末日动漫 ACGNX + Nyaa",
        "default_sources": ["mikan", "acgnx", "nyaa"],
        "adult": False,
    },
    {
        "key": "anime_archive",
        "label": "📦 完结旧番 / BDRip",
        "description": "全年代旧番与合集包优先 ACGNX + Nyaa 动漫分类",
        "default_sources": ["acgnx", "nyaa", "mikan"],
        "adult": False,
    },
    {
        "key": "anime_adult",
        "label": "🔞 里番 / 无修动画",
        "description": "成人动画优先 Sukebei 1_1 + ACGNX",
        "default_sources": ["sukebei", "acgnx"],
        "adult": True,
    },
    {
        "key": "movie",
        "label": "🎬 电影 / 美剧 / 4K",
        "description": "电影美剧优先 SolidTorrents + Apibay + Torznab + Nyaa",
        "default_sources": ["solidtorrents", "apibay", "nyaa", "torznab"],
        "adult": False,
    },
    {
        "key": "jav",
        "label": "🔞 JAV 番号",
        "description": "番号磁力专属 Sukebei + Torznab",
        "default_sources": ["sukebei", "torznab"],
        "adult": True,
    },
    {
        "key": "audio_other",
        "label": "🎵 音乐 / OST / 软件",
        "description": "无损原声带与软件包优先 Nyaa 音频 + SolidTorrents + Apibay",
        "default_sources": ["nyaa", "solidtorrents", "apibay"],
        "adult": False,
    },
]


def list_routing_presets(*, hide_jav: bool = False) -> dict[str, Any]:
    """Return content-type presets and available source chips filtered by `hide_jav`."""
    presets = [p for p in RESOURCE_PRESETS if not (hide_jav and p.get("adult"))]
    sources = [s for s in SOURCE_META.values() if not (hide_jav and s.get("adult"))]
    return {"presets": presets, "sources": sources}


def resolve_active_sources(
    category: str,
    explicit_sources: list[str] | None,
    indexers_cfg: dict[str, Any],
    *,
    hide_jav: bool = False,
) -> list[str]:
    """Resolve ordered active source keys from preset category, explicit overrides, and enabled indexers."""
    cat = str(category or "auto").strip().lower()
    preset = next((p for p in RESOURCE_PRESETS if p["key"] == cat), RESOURCE_PRESETS[0])
    candidates = [str(s).strip().lower() for s in (explicit_sources or preset["default_sources"]) if str(s).strip()]

    out: list[str] = []
    for key in candidates:
        if hide_jav and key == "sukebei":
            continue
        if key not in SOURCE_META:
            continue
        idx_cfg = indexers_cfg.get(key) or {}
        if explicit_sources:
            # Explicit selection still respects missing torznab URL
            if key == "torznab" and not str(idx_cfg.get("url") or "").strip():
                continue
        else:
            default_enabled = key != "torznab"
            if not bool(idx_cfg.get("enabled", default_enabled)):
                continue
            if key == "torznab" and not str(idx_cfg.get("url") or "").strip():
                continue
        if key not in out:
            out.append(key)
    return out


def parse_size_text(size_str: str) -> int:
    """Convert human size string such as `7.6GB` or `512 MiB` into bytes."""
    m = re.match(r"([\d.]+)\s*([KMGT]?i?B)", str(size_str or "").strip(), re.IGNORECASE)
    if not m:
        return 0
    val, unit = float(m.group(1)), m.group(2).upper()
    mult = {
        "B": 1,
        "KB": 1024, "KIB": 1024,
        "MB": 1024**2, "MIB": 1024**2,
        "GB": 1024**3, "GIB": 1024**3,
        "TB": 1024**4, "TIB": 1024**4,
    }.get(unit, 1)
    return int(val * mult)


def _extract_acgnx_size_from_desc(desc: str) -> tuple[int, str]:
    m = _ACGNX_SIZE_RE.search(desc or "")
    if not m:
        return 0, ""
    raw_txt = f"{m.group(1)} {m.group(2).upper()}"
    return parse_size_text(raw_txt), raw_txt


def _get_with_optional_direct_fallback(
    session: requests.Session,
    url: str,
    *,
    timeout: float,
    allow_direct_fallback: bool = False,
) -> requests.Response | None:
    try:
        return session.get(url, timeout=timeout)
    except Exception as exc:
        logger.debug("RSS request via session failed (%s): %s", url, exc)
        if allow_direct_fallback and getattr(session, "proxies", None):
            try:
                return requests.get(
                    url,
                    headers=dict(session.headers),
                    timeout=timeout,
                    proxies={"http": None, "https": None},
                )
            except Exception as exc2:
                logger.debug("RSS direct fallback failed (%s): %s", url, exc2)
        return None


def fetch_acgnx_rss(
    session: requests.Session,
    query: str,
    *,
    rss_url: str = "https://share.acgnx.se/rss.xml",
    timeout: float = 9.0,
) -> list[dict[str, Any]]:
    """Query `share.acgnx.se` RSS search feed and extract real sizes from description."""
    base = (rss_url or "https://share.acgnx.se/rss.xml").strip()
    delim = "&" if "?" in base else "?"
    url = f"{base}{delim}keyword={urllib.parse.quote(query)}"
    resp = _get_with_optional_direct_fallback(session, url, timeout=timeout)
    if resp is None or resp.status_code != 200 or not resp.content:
        return []
    try:
        root = ET.fromstring(resp.content)
    except ET.ParseError as exc:
        logger.debug("ACGNX XML parse error for %r: %s", query, exc)
        return []

    out: list[dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        desc = item.findtext("description") or ""
        link = (item.findtext("link") or "").strip()
        pub = (item.findtext("pubDate") or "")[:16]
        enc = item.find("enclosure")
        enc_url = (enc.attrib.get("url") or "").strip() if enc is not None else ""
        magnet = enc_url if enc_url.lower().startswith("magnet:") else ""
        if not magnet:
            hm = _BTIH_RE.search(desc)
            if hm:
                magnet = f"magnet:?xt=urn:btih:{hm.group(1).upper()}&dn={urllib.parse.quote(title)}"
        hm = _BTIH_RE.search(magnet or desc)
        info_hash = hm.group(1).upper() if hm else ""
        if len(info_hash) not in (32, 40):
            continue
        size_b = 0
        if enc is not None and str(enc.attrib.get("length") or "").isdigit():
            enc_len = int(enc.attrib["length"])
            if enc_len > 1024:
                size_b = enc_len
        if size_b <= 0:
            size_b, _ = _extract_acgnx_size_from_desc(desc)
        cat_txt = (item.findtext("category") or "").strip()
        out.append({
            "title": title,
            "info_hash": info_hash,
            "magnet": magnet,
            "torrent_url": link if link.lower().endswith(".torrent") else "",
            "size_bytes": size_b,
            "seeders": 5 if size_b > 0 else 1,
            "leechers": 0,
            "pub_date": pub,
            "source": "ACGNX",
            "category_hint": cat_txt,
        })
    return out


def fetch_mikan_rss(
    session: requests.Session,
    query: str,
    *,
    rss_url: str = "https://mikanani.me/RSS/Search",
    timeout: float = 9.0,
) -> list[dict[str, Any]]:
    """Query Mikan Search RSS and normalize enclosure/torrent metadata."""
    base = (rss_url or "https://mikanani.me/RSS/Search").strip()
    delim = "&" if "?" in base else "?"
    url = f"{base}{delim}searchstr={urllib.parse.quote(query)}"
    resp = _get_with_optional_direct_fallback(session, url, timeout=timeout)
    if resp is None or resp.status_code != 200 or not resp.content:
        return []
    try:
        root = ET.fromstring(resp.content)
    except ET.ParseError as exc:
        logger.debug("Mikan XML parse error for %r: %s", query, exc)
        return []

    out: list[dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        pub = (item.findtext("pubDate") or "")[:16]
        link = (item.findtext("link") or "").strip()
        enc = item.find("enclosure")
        torrent_url = (enc.attrib.get("url") or "").strip() if enc is not None else ""
        size_b = 0
        if enc is not None and str(enc.attrib.get("length") or "").isdigit():
            size_b = int(enc.attrib["length"])
        for child in item:
            if child.tag.split("}", 1)[-1].lower() == "torrent":
                for sub in child:
                    st = sub.tag.split("}", 1)[-1].lower()
                    if st == "contentlength" and size_b <= 0 and sub.text and sub.text.strip().isdigit():
                        size_b = int(sub.text.strip())
                    elif st == "pubdate" and not pub and sub.text:
                        pub = sub.text.strip()[:16]
        hm = _MIKAN_HASH_RE.search(torrent_url) or _MIKAN_HASH_RE.search(link) or _BTIH_RE.search(torrent_url)
        info_hash = hm.group(1).upper() if hm else ""
        if len(info_hash) not in (32, 40):
            continue
        out.append({
            "title": title,
            "info_hash": info_hash,
            "magnet": "",
            "torrent_url": torrent_url,
            "size_bytes": size_b,
            "seeders": 10 if torrent_url else 3,
            "leechers": 0,
            "pub_date": pub,
            "source": "Mikan",
        })
    return out


def fetch_nyaa_compatible_rss(
    session: requests.Session,
    query: str,
    *,
    base_url: str = "https://nyaa.si/?page=rss",
    category: str = "0_0",
    source_name: str = "Nyaa",
    timeout: float = 8.0,
    allow_direct_fallback: bool = False,
) -> list[dict[str, Any]]:
    """Query Nyaa or Sukebei RSS feed with category code and optional direct SSL fallback."""
    clean = (base_url or "https://nyaa.si/?page=rss").strip().rstrip("/")
    if "page=rss" not in clean:
        clean = f"{clean}/?page=rss"
    delim = "&" if "?" in clean else "?"
    ns = "https://sukebei.nyaa.si/xmlns/nyaa" if "sukebei" in clean.lower() else "https://nyaa.si/xmlns/nyaa"
    url = f"{clean}{delim}q={urllib.parse.quote(query)}&c={category}"
    resp = _get_with_optional_direct_fallback(
        session,
        url,
        timeout=timeout,
        allow_direct_fallback=allow_direct_fallback,
    )
    if resp is None or resp.status_code != 200 or not resp.content:
        return []
    try:
        root = ET.fromstring(resp.content)
    except ET.ParseError as exc:
        logger.debug("%s XML parse error for %r: %s", source_name, query, exc)
        return []

    out: list[dict[str, Any]] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        hash_el = item.find(f"{{{ns}}}infoHash")
        if hash_el is None:
            hash_el = item.find("{https://nyaa.si/xmlns/nyaa}infoHash")
        info_hash = hash_el.text.strip().upper() if hash_el is not None and hash_el.text else ""
        if len(info_hash) not in (32, 40) or not title:
            continue
        seed_el = item.find(f"{{{ns}}}seeders") or item.find("{https://nyaa.si/xmlns/nyaa}seeders")
        leech_el = item.find(f"{{{ns}}}leechers") or item.find("{https://nyaa.si/xmlns/nyaa}leechers")
        size_el = item.find(f"{{{ns}}}size") or item.find("{https://nyaa.si/xmlns/nyaa}size")
        seeds = int(seed_el.text) if seed_el is not None and (seed_el.text or "").isdigit() else 0
        leech = int(leech_el.text) if leech_el is not None and (leech_el.text or "").isdigit() else 0
        size_str = size_el.text if size_el is not None and size_el.text else "0 B"
        link_txt = (item.findtext("link") or "").strip()
        torrent_url = link_txt if ".torrent" in link_txt.lower() or "/download/" in link_txt.lower() else ""
        pub = (item.findtext("pubDate") or "")[:16]
        out.append({
            "title": title,
            "info_hash": info_hash,
            "magnet": "",
            "torrent_url": torrent_url,
            "size_bytes": parse_size_text(size_str),
            "size_str_raw": size_str,
            "seeders": seeds,
            "leechers": leech,
            "pub_date": pub,
            "source": source_name,
        })
    return out

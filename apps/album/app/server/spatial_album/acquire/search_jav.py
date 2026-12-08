"""JAV magnet search, query classification, URL sniffing, and UDP tracker probing."""

from __future__ import annotations

import binascii
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import logging
import random
import re
import socket
import struct
from typing import Any
import urllib.parse
import xml.etree.ElementTree as ET

import requests

logger = logging.getLogger("spatial_album.acquire.search_jav")

DEFAULT_JAV_TRACKERS = [
    "http://sukebei.tracker.wf:8888/announce",
    "udp://open.stealth.si:80/announce",
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://explodie.org:6969/announce",
    "udp://p4p.arenabg.com:1337/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://tracker.coppersurfer.tk:6969/announce",
    "udp://9.rarbg.to:2920/announce",
]

CHINESE_KEYWORDS = ["中文字幕", "中文", "中字", "-c", "-C", "_c", "_C", "字幕", "破壞版", "破解"]
UNCENSORED_KEYWORDS = ["无码", "無碼", "破解", "ltx", "fhdc", "un", "uncensored", "一本道", "天然素人"]

JAV_PATTERN = re.compile(
    r"^(?:"
    r"fc2(?:[-_]?ppv)?[-_]?\d{5,8}|"
    r"[a-zA-Z]{2,6}[-_]?\d{3,5}|"
    r"\d{6}[-_]\d{3}|"
    r"(?:1pondo|carib(?:bean)?|10musume|heyzo)[-_]?\d{4,8}"
    r")$",
    re.IGNORECASE,
)


def is_jav_code(text: str) -> bool:
    return bool(JAV_PATTERN.match(str(text or "").strip()))


def classify_input(text: str) -> tuple[str, list[str]]:
    """Classify search input as `'url'`, `'jav'`, `'jav_batch'`, or `'movie'`."""
    s = str(text or "").strip()
    if s.startswith(("http://", "https://")):
        return "url", [s]
    tokens = s.split()
    if len(tokens) > 1 and all(is_jav_code(t) for t in tokens):
        return "jav_batch", tokens
    if is_jav_code(s):
        return "jav", [s]
    return "movie", [s]


def build_jav_magnet(info_hash: str, title: str, trackers: list[str] = DEFAULT_JAV_TRACKERS) -> str:
    dn = urllib.parse.quote(title)
    tr_params = "&".join("tr=" + urllib.parse.quote(t) for t in trackers)
    return f"magnet:?xt=urn:btih:{info_hash}&dn={dn}&{tr_params}"


@dataclass
class TorrentItem:
    code: str
    title: str
    info_hash: str
    magnet: str
    seeders: int
    leechers: int
    downloads: int
    size: str
    pub_date: str
    torrent_url: str = ""
    is_chinese: bool = False
    is_uncensored: bool = False
    score: float = 0.0
    verified_seeds: int | None = None
    verified_leechers: int | None = None


class TrackerVerifier:
    """UDP BitTorrent tracker scrape verifier."""

    @staticmethod
    def scrape_hash(
        info_hash_hex: str,
        host: str = "tracker.opentrackr.org",
        port: int = 1337,
        timeout: float = 4.0,
    ) -> tuple[int, int, int] | None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(timeout)
            protocol_id = 0x41727101980
            trans_id = random.randint(0, 0xFFFFFFFF)
            sock.sendto(struct.pack("!QII", protocol_id, 0, trans_id), (host, port))
            res_conn, _ = sock.recvfrom(2048)
            if len(res_conn) < 16:
                return None
            action, res_trans, conn_id = struct.unpack("!IIQ", res_conn[:16])
            if action != 0 or res_trans != trans_id:
                return None
            raw_hash = binascii.unhexlify(info_hash_hex.strip())
            trans_id_scrape = random.randint(0, 0xFFFFFFFF)
            sock.sendto(struct.pack("!QII", conn_id, 2, trans_id_scrape) + raw_hash, (host, port))
            res_scrape, _ = sock.recvfrom(2048)
            if len(res_scrape) < 20:
                return None
            act, trans = struct.unpack("!II", res_scrape[:8])
            if act != 2 or trans != trans_id_scrape:
                return None
            seeders, completed, leechers = struct.unpack("!III", res_scrape[8:20])
            return (seeders, completed, leechers)
        except Exception as exc:
            logger.debug("Tracker scrape failed (%s:%s %s): %s", host, port, info_hash_hex, exc)
            return None
        finally:
            sock.close()


def verify_trackers_batch(raw_hashes: list[Any]) -> dict[str, Any]:
    trackers = [
        ("tracker.opentrackr.org", 1337),
        ("open.stealth.si", 80),
        ("exodus.desync.com", 6969),
        ("tracker.torrent.eu.org", 451),
    ]
    hashes = [str(h).strip() for h in raw_hashes[:20] if str(h).strip()]

    def _probe(info_hash: str) -> tuple[str, Any]:
        for host, port in trackers:
            res = TrackerVerifier.scrape_hash(info_hash, host=host, port=port, timeout=3.0)
            if res:
                return info_hash, {
                    "seeders": res[0],
                    "completed": res[1],
                    "leechers": res[2],
                    "tracker": f"{host}:{port}",
                }
        return info_hash, None

    stats: dict[str, Any] = {}
    with ThreadPoolExecutor(max_workers=max(1, min(6, len(hashes)))) as pool:
        for h_key, val in pool.map(_probe, hashes):
            stats[h_key] = val
    return stats


def fetch_url_html(url: str, proxy: str | None = None) -> tuple[str | None, int | None]:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8,ja;q=0.7",
        "Referer": url,
    }
    proxies = {"http": proxy, "https": proxy} if proxy else None
    try:
        resp = requests.get(url, headers=headers, proxies=proxies, timeout=12)
        return resp.text, resp.status_code
    except Exception as exc:
        logger.debug("URL fetch failed (%s): %s", url, exc)
        return None, None


class JavMagnetSearcher:
    """Sukebei RSS magnet searcher & anti-dead-torrent scorer."""

    def __init__(
        self,
        acquire_cfg: dict[str, Any] | None = None,
        *,
        proxy: str | None = None,
        mirror: str | None = None,
    ) -> None:
        cfg = acquire_cfg or {}
        sukebei_url = cfg.get("indexers", {}).get("sukebei", {}).get("url", "https://sukebei.nyaa.si")
        cfg_proxy = str(cfg.get("search", {}).get("proxy", "") or "")
        self.mirror = (mirror or sukebei_url).rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
            )
        })
        effective_proxy = proxy or cfg_proxy
        if effective_proxy:
            self.session.proxies = {"http": effective_proxy, "https": effective_proxy}

    def search_code(self, code: str) -> list[TorrentItem]:
        clean_code = code.strip().upper()
        url = f"{self.mirror}/?page=rss&q={clean_code}&c=0_0&f=0"
        results: list[TorrentItem] = []
        try:
            resp = self.session.get(url, timeout=12)
            if resp.status_code != 200:
                return results
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item"):
                title_el = item.find("title")
                title = title_el.text if title_el is not None and title_el.text else ""
                hash_el = item.find("{https://sukebei.nyaa.si/xmlns/nyaa}infoHash")
                info_hash = hash_el.text.strip() if hash_el is not None and hash_el.text else ""
                if not info_hash:
                    continue
                seed_el = item.find("{https://sukebei.nyaa.si/xmlns/nyaa}seeders")
                seeders = int(seed_el.text) if seed_el is not None and (seed_el.text or "").isdigit() else 0
                leech_el = item.find("{https://sukebei.nyaa.si/xmlns/nyaa}leechers")
                leechers = int(leech_el.text) if leech_el is not None and (leech_el.text or "").isdigit() else 0
                dl_el = item.find("{https://sukebei.nyaa.si/xmlns/nyaa}downloads")
                downloads = int(dl_el.text) if dl_el is not None and (dl_el.text or "").isdigit() else 0
                size_el = item.find("{https://sukebei.nyaa.si/xmlns/nyaa}size")
                size = size_el.text if size_el is not None and size_el.text else "0 B"
                pub_el = item.find("pubDate")
                pub_date = pub_el.text if pub_el is not None and pub_el.text else ""
                link_el = item.find("link")
                torrent_url = link_el.text if link_el is not None and link_el.text else ""

                t_low = title.lower()
                results.append(TorrentItem(
                    code=clean_code,
                    title=title,
                    info_hash=info_hash,
                    magnet=build_jav_magnet(info_hash, title),
                    seeders=seeders,
                    leechers=leechers,
                    downloads=downloads,
                    size=size,
                    pub_date=pub_date,
                    torrent_url=torrent_url,
                    is_chinese=any(k.lower() in t_low for k in CHINESE_KEYWORDS),
                    is_uncensored=any(k.lower() in t_low for k in UNCENSORED_KEYWORDS),
                ))
        except Exception as exc:
            logger.debug("Sukebei search failed for %s: %s", clean_code, exc)
        return results

    def score_and_sort(
        self,
        items: list[TorrentItem],
        prefer_zh: bool = False,
        prefer_un: bool = False,
    ) -> list[TorrentItem]:
        for item in items:
            score = float(item.seeders * 10 + min(item.downloads * 0.1, 50))
            if item.seeders == 0:
                score -= 3000.0
            if prefer_zh and item.is_chinese:
                score += 1000.0
            if prefer_un and item.is_uncensored:
                score += 500.0
            item.score = score
        return sorted(items, key=lambda x: (x.score, x.seeders, x.downloads), reverse=True)


def serialize_jav_torrent(it: TorrentItem) -> dict[str, Any]:
    lower = it.title.lower()
    if "1080" in it.title or "fhd" in lower:
        resolution = "1080p"
    elif "4k" in lower or "2160" in it.title:
        resolution = "4K"
    else:
        resolution = "HD"
    tags = (["中字"] if it.is_chinese else []) + (["无码"] if it.is_uncensored else [])
    item: dict[str, Any] = {
        "title": it.title,
        "resolution": resolution,
        "size": it.size,
        "seeders": it.seeders,
        "leechers": it.leechers,
        "tags": tags,
        "source": "Sukebei",
        "magnet": it.magnet,
        "hash": it.info_hash,
    }
    if it.code:
        item["code"] = it.code
    if it.torrent_url:
        item["torrent_url"] = it.torrent_url
    if it.verified_seeds is not None:
        item["verified_seeds"] = it.verified_seeds
    return item

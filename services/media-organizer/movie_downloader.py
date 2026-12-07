#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
智能电影与影视磁力检索与下载工具 (Movie Magnet Searcher & Downloader)
支持华语电影、欧美大片、动漫剧场版等多源磁力聚合检索 (SolidTorrents + ThePirateBay + Nyaa)
自动联动 TMDB 智能识别中英双语原名与上映年份，双引擎精准扩充检索词，
支持按 4K/1080p 分辨率、中文字幕/国语音轨、做种数多维度智能筛选，
并直接无缝集成内置 aria2c 命令行极速下载、qBittorrent 推送及本地历史台账归档。
"""

import os
import sys
import re
import csv
import time
import json
import random
import datetime
import argparse
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Any, Tuple, Set

import requests

import config_manager

try:
    from rich.console import Console
    from rich.table import Table
    from rich.panel import Panel
    from rich.text import Text
    console = Console()
    HAS_RICH = True
except ImportError:
    console = None
    HAS_RICH = False

# TMDB API Key 只从环境变量读，仓库里不留默认值（密钥曾以明文进过提交历史）。
TMDB_KEY_ENV = "TMDB_API_KEY"

# 全球优质通用 Tracker 列表 (适用于电影、剧集、动漫)
DEFAULT_MOVIE_TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://explodie.org:6969/announce",
    "udp://p4p.arenabg.com:1337/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://tracker.dler.org:6969/announce",
    "udp://tracker.coppersurfer.tk:6969/announce",
    "http://tracker.opentrackr.org:1337/announce",
    "http://nyaa.tracker.wf:7777/announce",
]

CHINESE_MOVIE_KEYWORDS = [
    "中文字幕", "中文", "中字", "简繁", "繁简", "双语字幕", "双语双字", "中英双字", "中英字幕",
    "国语", "国英", "国粤", "台配", "内嵌中字", "精校字幕", "简中", "繁中", "CHS", "CHT",
    "Mandarin", "Cantonese", "4ksj", "Hao4K", "BBQDDQ", "DYTT", "阳光电影", "梦幻天堂"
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
    quality_tags: List[str] = field(default_factory=list)
    is_chinese: bool = False
    pub_date: str = ""
    score: float = 0.0


def print_msg(msg: str, style: str = ""):
    if HAS_RICH and console:
        console.print(msg, style=style)
    else:
        print(msg)


def format_bytes(size_bytes: int) -> str:
    try:
        b = float(size_bytes)
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if b < 1024.0:
                return f"{b:.2f} {unit}"
            b /= 1024.0
        return f"{b:.2f} PB"
    except Exception:
        return str(size_bytes)


def parse_nyaa_size(size_str: str) -> int:
    m = re.match(r'([\d\.]+)\s*([KMGT]?i?B)', size_str.strip(), re.IGNORECASE)
    if not m:
        return 0
    val, unit = float(m.group(1)), m.group(2).upper()
    multiplier = {
        'B': 1,
        'KB': 1024, 'KIB': 1024,
        'MB': 1024**2, 'MIB': 1024**2,
        'GB': 1024**3, 'GIB': 1024**3,
        'TB': 1024**4, 'TIB': 1024**4,
    }.get(unit, 1)
    return int(val * multiplier)


def build_magnet(info_hash: str, title: str, trackers: List[str] = DEFAULT_MOVIE_TRACKERS) -> str:
    dn = urllib.parse.quote(title)
    tr_params = "&".join(["tr=" + urllib.parse.quote(t) for t in trackers])
    return f"magnet:?xt=urn:btih:{info_hash}&dn={dn}&{tr_params}"


def analyze_title(title: str) -> Tuple[str, List[str], bool]:
    """解析电影标题中的分辨率、画质/音轨标签、中文字幕标志"""
    t_lower = title.lower()

    # 1. 分辨率
    res = "Other"
    if re.search(r'\b(2160p|4k|uhd)\b', t_lower):
        res = "4K"
    elif re.search(r'\b(1080p|1080i|fhd)\b', t_lower):
        res = "1080p"
    elif re.search(r'\b(720p|hd)\b', t_lower):
        res = "720p"

    # 2. 特性标签
    tags = []
    if re.search(r'\b(bluray|bdrip|brrip)\b', t_lower):
        tags.append("BluRay")
    if "remux" in t_lower:
        tags.append("REMUX")
    if re.search(r'\b(web-dl|webrip)\b', t_lower):
        tags.append("WEB-DL")
    if "hdr10+" in t_lower:
        tags.append("HDR10+")
    elif "hdr" in t_lower:
        tags.append("HDR")
    if "dolby vision" in t_lower or re.search(r'\b(dovi|dv)\b', t_lower):
        tags.append("DV")
    if "atmos" in t_lower:
        tags.append("Atmos")
    if "dts" in t_lower:
        tags.append("DTS")
    if "hevc" in t_lower or "x265" in t_lower or "h.265" in t_lower:
        tags.append("x265")
    elif "x264" in t_lower or "h.264" in t_lower:
        tags.append("x264")

    # 3. 中文字幕 / 国语配音
    is_chinese = any(k.lower() in t_lower for k in CHINESE_MOVIE_KEYWORDS) or any(k in title for k in CHINESE_MOVIE_KEYWORDS)
    if is_chinese:
        tags.append("中字/国语")

    return res, tags, is_chinese


class MovieMetadataFetcher:
    """TMDB 电影识别与中英双语扩展检索词生成"""

    @staticmethod
    def get_movie_info(query: str, session: requests.Session) -> Optional[Dict[str, Any]]:
        api_key = os.environ.get(TMDB_KEY_ENV, "").strip()
        if not api_key:
            try:
                cfg = config_manager.load_config()
                api_key = str(cfg.get("search", {}).get("tmdb_api_key", "") or "").strip()
            except Exception:
                api_key = ""
        if not api_key:
            print_msg(f"未配置 {TMDB_KEY_ENV}，跳过 TMDB 识别（export {TMDB_KEY_ENV}=... 后可用）", "yellow")
            return None
        clean_q = query.strip()
        year_m = re.search(r"(?:^|[\s._(\[])((?:19|20)\d{2})(?:[\s._)\]]|$)", clean_q)
        yr_hint = year_m.group(1) if year_m else ""
        clean_q = re.sub(r'[\(\[\{（【].*?[\)\]\}）】]', ' ', clean_q)
        if yr_hint:
            clean_q = re.sub(rf'\b{yr_hint}\b', ' ', clean_q)
        clean_q = " ".join(clean_q.split()).strip()
        url = "https://api.themoviedb.org/3/search/multi"
        params = {
            "api_key": api_key,
            "query": clean_q or query.strip(),
            "language": "zh-CN"
        }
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
                        "rating": top.get("vote_average", 0.0)
                    }
        except Exception:
            pass
        return None


class MovieSearchEngine:
    """多源聚合搜索引擎：可配置 SolidTorrents + ThePirateBay (Apibay) + Nyaa + Jackett/Prowlarr"""

    def __init__(self, proxy: Optional[str] = None):
        self.cfg = config_manager.load_config()
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        })
        effective_proxy = proxy or self.cfg.get("search", {}).get("proxy", "")
        if effective_proxy:
            self.session.proxies = {"http": effective_proxy, "https": effective_proxy}

    def search_solidtorrents(self, query: str, max_pages: int = 2, api_url: Optional[str] = None) -> List[MovieTorrent]:
        """SolidTorrents 电影与影视索引 (对中文与国内压制组资源支持极佳)"""
        results = []
        base_url = api_url or "https://solidtorrents.to/api/v1/search"
        delim = "&" if "?" in base_url else "?"

        for page in range(1, max_pages + 1):
            skip = (page - 1) * 20
            url = f"{base_url}{delim}q={urllib.parse.quote(query)}&sort=seeders&skip={skip}"
            try:
                resp = self.session.get(url, timeout=9)
                if resp.status_code != 200:
                    break
                data = resp.json()
                items = data.get("results", [])
                if not items:
                    break

                for it in items:
                    info_hash = it.get("infohash", "").strip().upper()
                    if not info_hash or len(info_hash) != 40:
                        continue
                    title = it.get("title", "")
                    size_b = int(it.get("size", 0))
                    seeds = int(it.get("seeders", 0))
                    leech = int(it.get("leechers", 0))
                    pub = it.get("updatedAt", "")[:10]

                    res, tags, is_zh = analyze_title(title)
                    magnet = build_magnet(info_hash, title)

                    results.append(MovieTorrent(
                        title=title,
                        info_hash=info_hash,
                        magnet=magnet,
                        seeders=seeds,
                        leechers=leech,
                        size_bytes=size_b,
                        size_str=format_bytes(size_b),
                        source="SolidTorrents",
                        resolution=res,
                        quality_tags=tags,
                        is_chinese=is_zh,
                        pub_date=pub
                    ))

                if len(items) < 20:
                    break
            except Exception:
                break
        return results

    def search_apibay(self, query: str, allowed_keywords: List[str], api_url: Optional[str] = None) -> List[MovieTorrent]:
        """
        Apibay / ThePirateBay 官方 API
        为避免 The Pirate Bay 在无匹配时返回无关热门榜单，对返回结果做关键词校验
        """
        results = []
        # 只在有英文字符或数字时查询海盗湾
        if not re.search(r'[a-zA-Z0-9]', query):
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

            # 编译允许的关键词正则 (允许单词以任意点号、空格、下划线、减号等分隔)
            match_pats = []
            for k in allowed_keywords:
                clean_k = k.strip()
                if len(clean_k) >= 2:
                    words = [re.escape(w) for w in re.split(r'[\s._\-]+', clean_k) if w]
                    if words:
                        match_pats.append(r'[\s._\-]+'.join(words))

            for it in items:
                if str(it.get("id")) == "0" or it.get("info_hash") == "0000000000000000000000000000000000000000":
                    continue
                info_hash = it.get("info_hash", "").strip().upper()
                if not info_hash or len(info_hash) != 40:
                    continue

                title = it.get("name", "")
                t_lower = title.lower()

                # 校验标题是否确实包含搜索词或原名 (支持点号分隔的 Release 标题)
                if match_pats and not any(re.search(pat, t_lower, re.I) for pat in match_pats):
                    continue

                seeds = int(it.get("seeders", 0))
                leech = int(it.get("leechers", 0))
                size_b = int(it.get("size", 0))
                added = it.get("added", "")
                pub = datetime.datetime.fromtimestamp(int(added)).strftime("%Y-%m-%d") if added and added.isdigit() else ""

                res, tags, is_zh = analyze_title(title)
                magnet = build_magnet(info_hash, title)

                results.append(MovieTorrent(
                    title=title,
                    info_hash=info_hash,
                    magnet=magnet,
                    seeders=seeds,
                    leechers=leech,
                    size_bytes=size_b,
                    size_str=format_bytes(size_b),
                    source="ThePirateBay",
                    resolution=res,
                    quality_tags=tags,
                    is_chinese=is_zh,
                    pub_date=pub
                ))
        except Exception:
            pass
        return results

    def search_nyaa(self, query: str, rss_url: Optional[str] = None) -> List[MovieTorrent]:
        """Nyaa RSS (主打动漫剧场版、日韩亚洲电影)"""
        results = []
        base_url = rss_url or "https://nyaa.si/?page=rss"
        delim = "&" if "?" in base_url else "?"
        url = f"{base_url}{delim}q={urllib.parse.quote(query)}&c=0_0"
        try:
            resp = self.session.get(url, timeout=8)
            if resp.status_code != 200:
                return results
            root = ET.fromstring(resp.content)
            for item in root.findall(".//item"):
                title_elem = item.find("title")
                title = title_elem.text if title_elem is not None else ""

                hash_elem = item.find("{https://nyaa.si/xmlns/nyaa}infoHash")
                info_hash = hash_elem.text.strip().upper() if hash_elem is not None and hash_elem.text else ""
                if not info_hash or len(info_hash) != 40:
                    continue

                seed_elem = item.find("{https://nyaa.si/xmlns/nyaa}seeders")
                seeds = int(seed_elem.text) if seed_elem is not None and seed_elem.text.isdigit() else 0

                leech_elem = item.find("{https://nyaa.si/xmlns/nyaa}leechers")
                leech = int(leech_elem.text) if leech_elem is not None and leech_elem.text.isdigit() else 0

                size_elem = item.find("{https://nyaa.si/xmlns/nyaa}size")
                size_str = size_elem.text if size_elem is not None else "0 B"
                size_b = parse_nyaa_size(size_str)

                pub_elem = item.find("pubDate")
                pub = pub_elem.text[:16] if pub_elem is not None and pub_elem.text else ""

                res, tags, is_zh = analyze_title(title)
                magnet = build_magnet(info_hash, title)

                results.append(MovieTorrent(
                    title=title,
                    info_hash=info_hash,
                    magnet=magnet,
                    seeders=seeds,
                    leechers=leech,
                    size_bytes=size_b,
                    size_str=format_bytes(size_b) if size_b > 0 else size_str,
                    source="Nyaa",
                    resolution=res,
                    quality_tags=tags,
                    is_chinese=is_zh,
                    pub_date=pub
                ))
        except Exception:
            pass
        return results

    def search_torznab(self, query: str, torznab_url: str, api_key: str = "") -> List[MovieTorrent]:
        """Jackett / Prowlarr 标准 Torznab XML API 检索"""
        results = []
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
                title_elem = item.find("title")
                title = title_elem.text if title_elem is not None and title_elem.text else ""

                # 寻找 infohash
                info_hash = ""
                for attr in item.findall("{http://torznab.com/schemas/2015/feed}attr"):
                    if attr.get("name") == "infohash":
                        info_hash = attr.get("value", "").strip().upper()
                        break

                link_elem = item.find("link")
                link_text = link_elem.text if link_elem is not None and link_elem.text else ""
                enclosure = item.find("enclosure")
                enc_url = enclosure.get("url", "") if enclosure is not None else ""

                if not info_hash:
                    for u in (link_text, enc_url):
                        if u and "btih:" in u.lower():
                            m = re.search(r'btih:([a-fA-F0-9]{40}|[a-zA-Z2-7]{32})', u)
                            if m:
                                info_hash = m.group(1).upper()
                                break

                if not info_hash or len(info_hash) != 40:
                    continue

                seeds = 0
                for attr in item.findall("{http://torznab.com/schemas/2015/feed}attr"):
                    if attr.get("name") == "seeders":
                        try:
                            seeds = int(attr.get("value", 0))
                        except Exception:
                            seeds = 0
                        break

                size_b = 0
                size_elem = item.find("size")
                if size_elem is not None and size_elem.text and size_elem.text.isdigit():
                    size_b = int(size_elem.text)
                elif enclosure is not None and enclosure.get("length", "").isdigit():
                    size_b = int(enclosure.get("length"))

                pub_elem = item.find("pubDate")
                pub = pub_elem.text[:16] if pub_elem is not None and pub_elem.text else ""

                res, tags, is_zh = analyze_title(title)
                magnet = build_magnet(info_hash, title)

                results.append(MovieTorrent(
                    title=title,
                    info_hash=info_hash,
                    magnet=magnet,
                    seeders=seeds,
                    leechers=0,
                    size_bytes=size_b,
                    size_str=format_bytes(size_b) if size_b > 0 else "未知",
                    source="Jackett/Prowlarr",
                    resolution=res,
                    quality_tags=tags,
                    is_chinese=is_zh,
                    pub_date=pub
                ))
        except Exception:
            pass
        return results

    def search_all(self, query: str, prefer_zh: bool = False, resolution_filter: Optional[str] = None,
                   min_seeds: int = 1, sort_mode: str = "smart") -> Tuple[List[MovieTorrent], Optional[Dict[str, Any]]]:
        """多源聚合、去重、打分与过滤"""
        print_msg(f"[cyan]正在连接 TMDB 电影库识别: [bold yellow]{query}[/bold yellow] ...[/cyan]")
        meta = MovieMetadataFetcher.get_movie_info(query, self.session)

        # 构造搜索词集合
        search_terms: Set[str] = {query.strip()}
        allowed_keywords: List[str] = [query.strip()]

        if meta:
            t = meta.get("title", "").strip()
            orig = meta.get("original_title", "").strip()
            yr = meta.get("year", "").strip()

            if t:
                search_terms.add(t)
                allowed_keywords.append(t)
            if orig and orig != t:
                search_terms.add(orig)
                allowed_keywords.append(orig)
                if yr:
                    search_terms.add(f"{orig} {yr}")

            if HAS_RICH and console:
                panel_text = f"[bold green]片名:[/bold green] {t} ({orig})\n"
                if yr:
                    panel_text += f"[bold green]年份:[/bold green] {yr}  |  [bold green]TMDB 评分:[/bold green] [yellow]{meta.get('rating', 0.0)} ★[/yellow]\n"
                if meta.get("overview"):
                    panel_text += f"[bold green]简介:[/bold green] [dim]{meta.get('overview')[:110]}...[/dim]"
                console.print(Panel(panel_text, title="🎬 电影元数据精准匹配", border_style="cyan"))

        print_msg(f"[cyan]正在全网多源检索 (按站点配置并行检索) ...[/cyan]")

        all_items: List[MovieTorrent] = []

        # 并发并行多源检索 (根据 config.json 中启用的站点)
        import concurrent.futures
        tasks = []
        cfg_idx = self.cfg.get("indexers", {})
        apibay_cfg = cfg_idx.get("apibay", {})
        solid_cfg = cfg_idx.get("solidtorrents", {})
        nyaa_cfg = cfg_idx.get("nyaa", {})
        torznab_cfg = cfg_idx.get("torznab", {})

        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
            for term in search_terms:
                if solid_cfg.get("enabled", True):
                    tasks.append(executor.submit(self.search_solidtorrents, term, 2, solid_cfg.get("url")))
                if apibay_cfg.get("enabled", True) and re.search(r'[a-zA-Z0-9]', term):
                    tasks.append(executor.submit(self.search_apibay, term, allowed_keywords, apibay_cfg.get("url")))
                if nyaa_cfg.get("enabled", True):
                    tasks.append(executor.submit(self.search_nyaa, term, nyaa_cfg.get("url")))
                if torznab_cfg.get("enabled", False) and torznab_cfg.get("url"):
                    tasks.append(executor.submit(self.search_torznab, term, torznab_cfg.get("url"), torznab_cfg.get("api_key", "")))

            for f in concurrent.futures.as_completed(tasks):
                try:
                    res = f.result()
                    if res:
                        all_items.extend(res)
                except Exception:
                    pass

        # 4. 根据 InfoHash 严格去重，并保留做种数更高或来源更全的一项
        dedup_dict: Dict[str, MovieTorrent] = {}
        for it in all_items:
            h = it.info_hash
            if h not in dedup_dict:
                dedup_dict[h] = it
            else:
                existing = dedup_dict[h]
                if it.seeders > existing.seeders:
                    existing.seeders = it.seeders
                if it.source not in existing.source:
                    existing.source = f"{existing.source}+{it.source}"

        items = list(dedup_dict.values())

        # 5. 过滤 (注意: 优先中字为软性加分策略，不在此处排除非中字，避免无中字电影搜出 0 条结果)
        filtered = []
        for it in items:
            if it.seeders < min_seeds:
                continue
            if resolution_filter:
                rf = resolution_filter.upper()
                if rf == "4K" and it.resolution != "4K":
                    continue
                elif rf == "1080P" and it.resolution != "1080p":
                    continue
                elif rf == "720P" and it.resolution != "720p":
                    continue
            filtered.append(it)

        # 6. 打分
        for it in filtered:
            score = float(min(it.seeders * 10, 2500))
            if it.seeders == 0:
                score -= 5000.0

            # 分辨率加分
            if it.resolution == "4K":
                score += 150.0
            elif it.resolution == "1080p":
                score += 100.0
            elif it.resolution == "720p":
                score += 40.0

            # 画质来源加分
            if "BluRay" in it.quality_tags or "REMUX" in it.quality_tags:
                score += 80.0
            elif "WEB-DL" in it.quality_tags:
                score += 40.0

            # 特效音画加分
            if "DV" in it.quality_tags or "HDR" in it.quality_tags:
                score += 40.0
            if "Atmos" in it.quality_tags:
                score += 30.0

            # 中文字幕优先加权 (+1500 大幅加权，确保有中字的排最前；无中字时完整保留超清原声)
            if prefer_zh and it.is_chinese:
                score += 1500.0
            elif it.is_chinese:
                score += 300.0

            it.score = score

        # 7. 排序
        if sort_mode == "seeds":
            filtered.sort(key=lambda x: (x.seeders, x.score), reverse=True)
        elif sort_mode == "size":
            filtered.sort(key=lambda x: (x.size_bytes, x.seeders), reverse=True)
        else: # smart
            filtered.sort(key=lambda x: (x.score, x.seeders, x.size_bytes), reverse=True)

        return filtered, meta


class MovieHistoryManager:
    """电影磁力下载台账与快照持久化管理器"""

    @staticmethod
    def save_history(
        script_dir: str,
        query: str,
        items: List[MovieTorrent],
        meta: Optional[Dict[str, Any]] = None,
        append_to_current: bool = False,
        output_txt: str = "magnets.txt",
        report_md: str = "results.md"
    ):
        history_dir = os.path.join(script_dir, "history")
        os.makedirs(history_dir, exist_ok=True)

        now = datetime.datetime.now()
        timestamp_str = now.strftime("%Y%m%d_%H%M%S")
        date_display = now.strftime("%Y-%m-%d %H:%M:%S")

        # 1. 独立快照 (history/movie_magnets_YYYYMMDD_HHMMSS.txt)
        hist_txt = os.path.join(history_dir, f"movie_magnets_{timestamp_str}.txt")
        with open(hist_txt, "w", encoding="utf-8") as f:
            for it in items:
                f.write(it.magnet + "\n")

        # 2. 全局累加历史库 (history/all_magnets_history.txt)
        all_hist_txt = os.path.join(history_dir, "all_magnets_history.txt")
        existing_magnets = set()
        if os.path.exists(all_hist_txt):
            with open(all_hist_txt, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        existing_magnets.add(line.strip())

        with open(all_hist_txt, "a", encoding="utf-8") as f:
            for it in items:
                if it.magnet not in existing_magnets:
                    f.write(it.magnet + "\n")
                    existing_magnets.add(it.magnet)

        # 3. 电影专属 CSV 历史台账 (history/movie_history.csv)
        all_csv = os.path.join(history_dir, "movie_history.csv")
        csv_exists = os.path.exists(all_csv)
        with open(all_csv, "a", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            if not csv_exists:
                writer.writerow(["检索时间", "搜索词", "电影标题", "分辨率", "体积", "做种数", "标签", "来源", "磁力链接", "Hash"])
            for it in items:
                writer.writerow([
                    date_display,
                    query,
                    it.title,
                    it.resolution,
                    it.size_str,
                    it.seeders,
                    ",".join(it.quality_tags) if it.quality_tags else "-",
                    it.source,
                    it.magnet,
                    it.info_hash
                ])

        # 4. 当前 magnets.txt
        if append_to_current and os.path.exists(output_txt):
            current_mags = set()
            with open(output_txt, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        current_mags.add(line.strip())
            with open(output_txt, "a", encoding="utf-8") as f:
                for it in items:
                    if it.magnet not in current_mags:
                        f.write(it.magnet + "\n")
                        current_mags.add(it.magnet)
        else:
            with open(output_txt, "w", encoding="utf-8") as f:
                for it in items:
                    f.write(it.magnet + "\n")

        # 5. Markdown 报告
        def write_report(path: str):
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"# 电影磁力链接检索结果清单\n\n")
                f.write(f"- 搜索关键词: **{query}**\n")
                if meta:
                    f.write(f"- 匹配影片: **{meta.get('title')}** ({meta.get('original_title')}, {meta.get('year')})  | TMDB 评分: {meta.get('rating')} ★\n")
                f.write(f"- 检索时间: {date_display}\n")
                f.write(f"- 获取条数: {len(items)}\n\n")
                f.write("| 序号 | 分辨率 | 标题 | 做种数 | 体积 | 特性标签 | 来源 | 磁力链接 |\n")
                f.write("| :---: | :---: | :--- | :---: | :---: | :--- | :---: | :--- |\n")
                for idx, it in enumerate(items, 1):
                    tag_str = " ".join([f"`{t}`" for t in it.quality_tags]) if it.quality_tags else "-"
                    f.write(f"| {idx} | **{it.resolution}** | {it.title} | {it.seeders} | {it.size_str} | {tag_str} | {it.source} | [点击下载磁力]({it.magnet}) |\n")

        write_report(report_md)
        write_report(os.path.join(history_dir, f"movie_results_{timestamp_str}.md"))


class MovieDownloaderHelper:
    """下载执行器，直接调用本地 aria2c 或系统客户端"""

    @staticmethod
    def launch_system_default(magnet: str) -> bool:
        try:
            if sys.platform == "win32":
                os.startfile(magnet)
            elif sys.platform == "darwin":
                os.system(f"open '{magnet}'")
            else:
                os.system(f"xdg-open '{magnet}'")
            return True
        except Exception as e:
            print_msg(f"[red]调起系统默认BT客户端失败: {e}[/red]")
            return False

    @staticmethod
    def run_aria2_cli(magnets_file: str, download_dir: str = "downloads", trackers: List[str] = DEFAULT_MOVIE_TRACKERS):
        script_dir = os.path.dirname(os.path.abspath(__file__))
        aria2_bin = os.path.join(script_dir, "bin", "aria2c.exe")
        if not os.path.exists(aria2_bin):
            aria2_bin = "aria2c"

        # 校验并清理可能损坏的 dht.dat
        dht_cache = os.path.expanduser("~/.cache/aria2/dht.dat")
        if os.path.exists(dht_cache) and os.path.getsize(dht_cache) < 200:
            try:
                os.remove(dht_cache)
            except Exception:
                pass

        os.makedirs(download_dir, exist_ok=True)
        tracker_param = ",".join(trackers)

        cmd = [
            aria2_bin,
            f"--input-file={magnets_file}",
            f"--dir={download_dir}",
            "--enable-dht=true",
            "--bt-enable-lpd=true",
            "--enable-peer-exchange=true",
            "--follow-torrent=mem",
            "--file-allocation=none",
            "--max-concurrent-downloads=3",
            f"--bt-tracker={tracker_param}",
            "--seed-time=0",
            "--max-connection-per-server=16",
            "--split=16",
            "--summary-interval=1"
        ]

        print_msg(f"\n[bold green]====== 启动内置命令行下载器 (aria2c) ======[/bold green]")
        print_msg(f"保存目录: [underline]{os.path.abspath(download_dir)}[/underline]")
        print_msg("[cyan]提示: 终端正显示实时下载进度与速度，按 Ctrl+C 可暂停，随时支持断点续传。[/cyan]\n")

        try:
            import subprocess
            subprocess.run(cmd)
        except KeyboardInterrupt:
            print_msg("\n[yellow]已暂停下载。[/yellow]")
        except Exception as e:
            print_msg(f"[red]调用 aria2c 异常: {e}[/red]")

    @staticmethod
    def push_to_qbittorrent(magnets: List[str], host: str = "http://127.0.0.1:8080",
                            username: str = "admin", password: str = "adminadmin",
                            category: str = "Movies", savepath: str = "") -> bool:
        session = requests.Session()
        try:
            base_url = host.rstrip("/")
            login_url = f"{base_url}/api/v2/auth/login"
            resp = session.post(login_url, data={"username": username, "password": password}, timeout=6)
            if resp.status_code != 200 or "Ok." not in resp.text:
                print_msg(f"[red]qBittorrent 登录失败: HTTP {resp.status_code}[/red]")
                return False

            add_url = f"{base_url}/api/v2/torrents/add"
            data = {"urls": "\n".join(magnets), "category": category}
            if savepath:
                data["savepath"] = savepath

            add_resp = session.post(add_url, data=data, timeout=10)
            if add_resp.status_code == 200:
                print_msg(f"[green]✓ 成功将 {len(magnets)} 个电影任务推送到 qBittorrent ({category})[/green]")
                return True
            else:
                print_msg(f"[red]qBittorrent 推送失败: {add_resp.status_code}[/red]")
                return False
        except Exception as e:
            print_msg(f"[red]连接 qBittorrent 异常: {e}[/red]")
            return False


def display_results_table(items: List[MovieTorrent], query: str):
    """终端优雅展示电影检索结果列表"""
    if not items:
        print_msg(f"[yellow]未找到关于 '{query}' 的磁力资源，请尝试更换关键词 (如原名或英文名)。[/yellow]")
        return

    if HAS_RICH and console:
        table = Table(title=f"🎬 电影磁力检索结果: [bold yellow]{query}[/bold yellow] (共筛选出 {len(items)} 条)", show_header=True, header_style="bold magenta")
        table.add_column("序号", justify="center", style="bold cyan", width=6)
        table.add_column("分辨率", justify="center", width=8)
        table.add_column("做种/下载", justify="center", width=12)
        table.add_column("大小", justify="right", style="green", width=10)
        table.add_column("特性标签", style="yellow", width=20)
        table.add_column("来源", justify="center", style="dim", width=14)
        table.add_column("标题与发布信息", style="white")

        for idx, it in enumerate(items, 1):
            if it.resolution == "4K":
                res_display = "[bold yellow]4K UHD[/bold yellow]"
            elif it.resolution == "1080p":
                res_display = "[bold cyan]1080p[/bold cyan]"
            elif it.resolution == "720p":
                res_display = "[blue]720p[/blue]"
            else:
                res_display = "[dim]Other[/dim]"

            if it.seeders > 50:
                seed_str = f"[bold green]{it.seeders}[/bold green] / {it.leechers}"
            elif it.seeders > 10:
                seed_str = f"[green]{it.seeders}[/green] / {it.leechers}"
            elif it.seeders > 0:
                seed_str = f"[yellow]{it.seeders}[/yellow] / {it.leechers}"
            else:
                seed_str = f"[red]0 (死种)[/red]"

            tags_str = " ".join([f"[{t}]" for t in it.quality_tags]) if it.quality_tags else "-"
            if it.is_chinese:
                tags_str = f"[bold red]{tags_str}[/bold red]"

            clean_title = it.title
            if len(clean_title) > 65:
                clean_title = clean_title[:62] + "..."

            table.add_row(
                str(idx),
                res_display,
                seed_str,
                it.size_str,
                tags_str,
                it.source,
                clean_title
            )

        console.print(table)
    else:
        print(f"\n===== 电影检索结果: {query} ({len(items)} 条) =====")
        for idx, it in enumerate(items, 1):
            print(f"[{idx:2d}] {it.resolution:5s} | 种子:{it.seeders:4d} | {it.size_str:8s} | {it.title}")


def interactive_pick(items: List[MovieTorrent], query: str, script_dir: str, meta: Optional[Dict[str, Any]] = None):
    """交互式供用户输入挑选与操作"""
    if not items:
        return

    print_msg("\n[bold green]请选择要获取的资源序号:[/bold green]")
    print_msg("  - 输入单个序号 (如 [bold yellow]1[/bold yellow])")
    print_msg("  - 输入多个序号以逗号分隔 (如 [bold yellow]1, 3[/bold yellow])")
    print_msg("  - 输入范围 (如 [bold yellow]1-3[/bold yellow])")
    print_msg("  - 输入 [bold yellow]A[/bold yellow] 选择全部")
    print_msg("  - 直接按 [bold yellow]回车[/bold yellow] 默认选择最佳推荐 (第 1 项)")

    choice = input("\n请选择 (1/1,2/1-3/A/回车): ").strip()
    selected: List[MovieTorrent] = []

    if not choice:
        selected = [items[0]]
    elif choice.upper() == "A":
        selected = items
    elif "-" in choice:
        try:
            start, end = map(int, choice.split("-"))
            selected = items[start-1:end]
        except Exception:
            selected = [items[0]]
    elif "," in choice or " " in choice:
        parts = re.split(r'[, ]+', choice)
        for p in parts:
            if p.isdigit():
                idx = int(p)
                if 1 <= idx <= len(items):
                    selected.append(items[idx-1])
        if not selected:
            selected = [items[0]]
    elif choice.isdigit():
        idx = int(choice)
        if 1 <= idx <= len(items):
            selected = [items[idx-1]]
        else:
            selected = [items[0]]
    else:
        selected = [items[0]]

    # 保存历史并更新 magnets.txt
    MovieHistoryManager.save_history(script_dir, query, selected, meta=meta)
    print_msg(f"\n[bold green]✓ 已将选中的 {len(selected)} 条磁力链接保存至 magnets.txt，并写入 history/ 台账！[/bold green]")

    # 操作选择
    print_msg("\n[bold cyan]请选择下一步操作:[/bold cyan]")
    print_msg("  [1] 仅保存到 magnets.txt (可手动用迅雷/网盘等工具下载)")
    print_msg("  [2] 立即在终端调用内置极速下载器 (aria2c) 开始下载 (--download)")
    print_msg("  [3] 唤醒本地系统默认BT客户端 (迅雷 / BitComet / qB 等)")
    print_msg("  [4] 推送到本地 qBittorrent WebUI")

    action = input("\n请输入选项 (1-4，直接回车默认 1): ").strip()
    if action == "2":
        MovieDownloaderHelper.run_aria2_cli(os.path.join(script_dir, "magnets.txt"))
    elif action == "3":
        for it in selected:
            MovieDownloaderHelper.launch_system_default(it.magnet)
        print_msg(f"[green]✓ 已向系统发送打开指令！[/green]")
    elif action == "4":
        MovieDownloaderHelper.push_to_qbittorrent([it.magnet for it in selected])
    else:
        print_msg("[green]✓ 磁力链接已就绪在 magnets.txt 中。[/green]")


def main():
    parser = argparse.ArgumentParser(description="电影与影视磁力链接智能检索与下载工具")
    parser.add_argument("-q", "--query", type=str, help="搜索电影名称或关键词 (如: 流浪地球 / 奥本海默 / Inception)")
    parser.add_argument("-zh", "--chinese", action="store_true", help="只筛选含有中文字幕或国语音轨的资源")
    parser.add_argument("--res", type=str, choices=["4k", "1080p", "720p"], help="限定分辨率筛选 (4k / 1080p / 720p)")
    parser.add_argument("--min-seeds", type=int, default=1, help="最低做种数过滤 (默认 1，排除死种)")
    parser.add_argument("--sort", type=str, choices=["smart", "seeds", "size"], default="smart", help="排序模式 (smart=智能推荐/seeds=做种最多/size=体积最大)")
    parser.add_argument("--top", type=int, default=0, help="自动选择排名前 N 个磁力链接写入 magnets.txt")
    parser.add_argument("--download", action="store_true", help="检索后直接调用内置 aria2c 启动下载")
    parser.add_argument("--launch", action="store_true", help="检索后直接唤醒本地系统默认BT客户端")
    parser.add_argument("--qb", action="store_true", help="推送到本地 qBittorrent WebUI")
    parser.add_argument("--append", action="store_true", help="追加到 magnets.txt 而不是覆盖")
    parser.add_argument("--proxy", type=str, help="设置 HTTP/HTTPS 代理 (如 http://127.0.0.1:7890)")

    args = parser.parse_args()
    script_dir = os.path.dirname(os.path.abspath(__file__))

    engine = MovieSearchEngine(proxy=args.proxy)

    query = args.query
    if not query:
        print_msg("========================================================", "cyan")
        print_msg("     🎬 全网电影磁力智能检索与下载系统 (多源聚合版)      ", "bold yellow")
        print_msg("========================================================", "cyan")
        print_msg("支持中英文片名、华语热片、欧美大片、动漫剧场版等多源检索。\n", "dim")
        try:
            query = input("请输入想要搜索的电影名称或关键词 (如: 流浪地球 / 奥本海默 / Inception): ").strip()
        except KeyboardInterrupt:
            print_msg("\n已退出。")
            return

    if not query:
        print_msg("[red]搜索关键词不能为空！[/red]")
        return

    results, meta = engine.search_all(
        query=query,
        prefer_zh=args.chinese,
        resolution_filter=args.res,
        min_seeds=args.min_seeds,
        sort_mode=args.sort
    )

    display_results_table(results, query)

    if not results:
        return

    # 非交互模式：通过参数直接指定行为
    if args.top > 0 or args.download or args.launch or args.qb:
        top_n = args.top if args.top > 0 else 1
        selected = results[:top_n]
        MovieHistoryManager.save_history(script_dir, query, selected, meta=meta, append_to_current=args.append)
        print_msg(f"\n[green]✓ 已将 Top {len(selected)} 条磁力链接写入 magnets.txt！[/green]")

        if args.download:
            MovieDownloaderHelper.run_aria2_cli(os.path.join(script_dir, "magnets.txt"))
        elif args.launch:
            for it in selected:
                MovieDownloaderHelper.launch_system_default(it.magnet)
        elif args.qb:
            MovieDownloaderHelper.push_to_qbittorrent([it.magnet for it in selected])
    else:
        # 默认进入交互式选种流程
        interactive_pick(results, query, script_dir, meta=meta)


if __name__ == "__main__":
    main()

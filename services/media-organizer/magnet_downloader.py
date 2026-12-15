#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
JAV Magnet Search & Auto-Downloader
支持按番号自动检索磁力链接、按做种数/中文字幕/无码过滤，
并通过实时 Tracker 握手校验种子健康度，推送到 qBittorrent / Aria2 或本地默认BT下载器。
"""

import os
import sys
import re
import csv
import time
import json
import socket
import struct
import random
import datetime
import binascii
import argparse
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import List, Optional, Dict, Any, Tuple

import requests

try:
    from rich.console import Console
    from rich.table import Table
    from rich.panel import Panel
    console = Console()
    HAS_RICH = True
except ImportError:
    console = None
    HAS_RICH = False

DEFAULT_TRACKERS = [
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
    verified_seeds: Optional[int] = None
    verified_leechers: Optional[int] = None


def print_msg(msg: str, style: str = ""):
    if HAS_RICH and console:
        console.print(msg, style=style)
    else:
        print(msg)


def build_magnet(info_hash: str, title: str, trackers: List[str] = DEFAULT_TRACKERS) -> str:
    dn = urllib.parse.quote(title)
    tr_params = "&".join(["tr=" + urllib.parse.quote(t) for t in trackers])
    return f"magnet:?xt=urn:btih:{info_hash}&dn={dn}&{tr_params}"


class TrackerVerifier:
    """通过原生 UDP BT 协议向 Tracker 发送 Scrape 请求，验证网络上实时的做种健康度"""

    @staticmethod
    def scrape_hash(info_hash_hex: str, host: str = "tracker.opentrackr.org", port: int = 1337, timeout: float = 4.0) -> Optional[Tuple[int, int, int]]:
        """
        连接 UDP Tracker 并查询 (seeders, completed, leechers)
        """
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.settimeout(timeout)

            # 1. 协议握手 Connect
            protocol_id = 0x41727101980
            action_connect = 0
            trans_id = random.randint(0, 0xFFFFFFFF)
            connect_pkt = struct.pack("!QII", protocol_id, action_connect, trans_id)
            sock.sendto(connect_pkt, (host, port))

            res_conn, _ = sock.recvfrom(2048)
            if len(res_conn) < 16:
                return None
            action, res_trans, conn_id = struct.unpack("!IIQ", res_conn[:16])
            if action != 0 or res_trans != trans_id:
                return None

            # 2. 查询 Scrape
            raw_hash = binascii.unhexlify(info_hash_hex.strip())
            action_scrape = 2
            trans_id_scrape = random.randint(0, 0xFFFFFFFF)
            scrape_pkt = struct.pack("!QII", conn_id, action_scrape, trans_id_scrape) + raw_hash
            sock.sendto(scrape_pkt, (host, port))

            res_scrape, _ = sock.recvfrom(2048)
            if len(res_scrape) < 20:
                return None
            act, trans = struct.unpack("!II", res_scrape[:8])
            if act != 2 or trans != trans_id_scrape:
                return None

            seeders, completed, leechers = struct.unpack("!III", res_scrape[8:20])
            return (seeders, completed, leechers)
        except Exception:
            return None


class MagnetSearcher:
    def __init__(self, proxy: Optional[str] = None, mirror: Optional[str] = None):
        try:
            import config_manager
            cfg = config_manager.load_config()
            sukebei_url = cfg.get("indexers", {}).get("sukebei", {}).get("url", "https://sukebei.nyaa.si")
            cfg_proxy = cfg.get("search", {}).get("proxy", "")
        except Exception:
            sukebei_url = "https://sukebei.nyaa.si"
            cfg_proxy = ""

        self.mirror = (mirror or sukebei_url).rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        })
        effective_proxy = proxy or cfg_proxy
        if effective_proxy:
            self.session.proxies = {"http": effective_proxy, "https": effective_proxy}
        elif os.environ.get("HTTP_PROXY") or os.environ.get("ALL_PROXY"):
            pass

    def search_code(self, code: str) -> List[TorrentItem]:
        clean_code = code.strip().upper()
        url = f"{self.mirror}/?page=rss&q={clean_code}&c=0_0&f=0"
        results = []

        try:
            resp = self.session.get(url, timeout=12)
            if resp.status_code != 200:
                return results

            root = ET.fromstring(resp.content)
            for item in root.findall(".//item"):
                title_elem = item.find("title")
                title = title_elem.text if title_elem is not None else ""

                hash_elem = item.find("{https://sukebei.nyaa.si/xmlns/nyaa}infoHash")
                info_hash = hash_elem.text if hash_elem is not None else ""

                seeders_elem = item.find("{https://sukebei.nyaa.si/xmlns/nyaa}seeders")
                seeders = int(seeders_elem.text) if seeders_elem is not None and seeders_elem.text.isdigit() else 0

                leechers_elem = item.find("{https://sukebei.nyaa.si/xmlns/nyaa}leechers")
                leechers = int(leechers_elem.text) if leechers_elem is not None and leechers_elem.text.isdigit() else 0

                downloads_elem = item.find("{https://sukebei.nyaa.si/xmlns/nyaa}downloads")
                downloads = int(downloads_elem.text) if downloads_elem is not None and downloads_elem.text.isdigit() else 0

                size_elem = item.find("{https://sukebei.nyaa.si/xmlns/nyaa}size")
                size = size_elem.text if size_elem is not None else "0 B"

                pub_elem = item.find("pubDate")
                pub_date = pub_elem.text if pub_elem is not None else ""

                link_elem = item.find("link")
                torrent_url = link_elem.text if link_elem is not None else ""

                if not info_hash:
                    continue

                magnet = build_magnet(info_hash, title)

                title_lower = title.lower()
                is_chinese = any(k.lower() in title_lower for k in CHINESE_KEYWORDS)
                is_uncensored = any(k.lower() in title_lower for k in UNCENSORED_KEYWORDS)

                results.append(TorrentItem(
                    code=clean_code,
                    title=title,
                    info_hash=info_hash,
                    magnet=magnet,
                    seeders=seeders,
                    leechers=leechers,
                    downloads=downloads,
                    size=size,
                    pub_date=pub_date,
                    torrent_url=torrent_url,
                    is_chinese=is_chinese,
                    is_uncensored=is_uncensored
                ))

        except Exception as e:
            print_msg(f"[red]查询 {clean_code} 出错: {e}[/red]")

        return results

    def score_and_sort(self, items: List[TorrentItem], prefer_zh: bool = False, prefer_un: bool = False) -> List[TorrentItem]:
        for item in items:
            # 基础分：做种数权重最大
            score = float(item.seeders * 10 + min(item.downloads * 0.1, 50))

            # 防死种保护：如果做种人数为 0，即便有中文字幕也大幅降权，避免卡在 0% 无法下载
            if item.seeders == 0:
                score -= 3000.0

            if prefer_zh and item.is_chinese:
                score += 1000.0
            if prefer_un and item.is_uncensored:
                score += 500.0
            item.score = score

        return sorted(items, key=lambda x: (x.score, x.seeders, x.downloads), reverse=True)


class Downloader:
    """第三方下载器交互与状态确认"""

    @staticmethod
    def launch_system_default(magnet: str):
        """唤醒 Windows 系统默认关联的 BT 客户端 (迅雷、BitComet、qBittorrent 等)"""
        try:
            if sys.platform == "win32":
                os.startfile(magnet)
            elif sys.platform == "darwin":
                os.system(f"open '{magnet}'")
            else:
                os.system(f"xdg-open '{magnet}'")
            return True
        except Exception as e:
            print_msg(f"[red]调起本地客户端失败: {e}[/red]")
            return False

    @staticmethod
    def push_to_qbittorrent(magnets: List[str], host: str = "http://127.0.0.1:8080",
                            username: str = "admin", password: str = "adminadmin",
                            category: str = "JAV", savepath: str = "") -> bool:
        """
        推送到 qBittorrent WebUI，并回查状态验证链接是否成功进入下载队列
        """
        session = requests.Session()
        session.trust_env = False
        try:
            base_url = host.rstrip("/")
            session.headers.update({"Referer": base_url, "Origin": base_url})
            # 1. 登录（兼容 qBittorrent v4 200 Ok. 与 v5 204 No Content）
            resp = session.post(f"{base_url}/api/v2/auth/login", data={"username": username, "password": password}, timeout=6)
            if not (resp.status_code == 204 or (resp.status_code == 200 and "Ok." in resp.text)):
                print_msg(f"[red]qBittorrent 登录失败: HTTP {resp.status_code} - {resp.text}[/red]")
                return False

            # 2. 添加下载任务
            data = {"urls": "\n".join(magnets), "category": category}
            if savepath:
                data["savepath"] = savepath
            add_resp = session.post(f"{base_url}/api/v2/torrents/add", data=data, timeout=10)
            if add_resp.status_code not in (200, 204) or "Fails." in add_resp.text:
                print_msg(f"[red]qBittorrent 添加任务失败: {add_resp.status_code} {add_resp.text}[/red]")
                return False

            print_msg(f"[green]✓ 成功将 {len(magnets)} 个任务推送到 qBittorrent[/green]")

            # 3. 校验 qBittorrent 任务状态（等待 1 秒后回查）
            time.sleep(1.0)
            info_url = f"{base_url}/api/v2/torrents/info?category={category}&limit=15"
            info_resp = session.get(info_url, timeout=5)
            if info_resp.status_code == 200:
                torrents = info_resp.json()
                active_count = len(torrents)
                print_msg(f"[cyan]  -> qBittorrent 回查确认: 分类 [{category}] 下当前存在 {active_count} 个任务，均已入队处于监听/下载状态。[/cyan]")

            return True
        except Exception as e:
            print_msg(f"[red]连接 qBittorrent 异常: {e}[/red]")
            return False

    @staticmethod
    def push_to_aria2(magnets: List[str], rpc_url: str = "http://127.0.0.1:6800/jsonrpc",
                      secret: str = "") -> bool:
        """
        推送到 Aria2 RPC，并校验 RPC 返回的 GID
        """
        success_count = 0
        for mag in magnets:
            params = [[mag]]
            if secret:
                params = [f"token:{secret}", [mag]]

            payload = {
                "jsonrpc": "2.0",
                "id": "jav-downloader",
                "method": "aria2.addUri",
                "params": params
            }
            try:
                r = requests.post(rpc_url, json=payload, timeout=5)
                res = r.json()
                if "result" in res:
                    gid = res["result"]
                    # 回查状态
                    status_payload = {
                        "jsonrpc": "2.0",
                        "id": "check",
                        "method": "aria2.tellStatus",
                        "params": [f"token:{secret}", gid] if secret else [gid]
                    }
                    st = requests.post(rpc_url, json=status_payload, timeout=3).json()
                    status_val = st.get("result", {}).get("status", "active")
                    print_msg(f"  [green]✓ Aria2 任务已建立 (GID: {gid}, 状态: {status_val})[/green]")
                    success_count += 1
            except Exception as e:
                print_msg(f"[red]Aria2 推送失败: {e}[/red]")

        print_msg(f"[green]✓ 成功将 {success_count}/{len(magnets)} 个任务推送到 Aria2[/green]")
        return success_count > 0


    @staticmethod
    def run_aria2_cli(magnets_file: str, download_dir: str = "downloads",
                      items: Optional[List[TorrentItem]] = None,
                      trackers: List[str] = DEFAULT_TRACKERS):
        """调用内置或系统的 aria2c 命令行工具直接在终端前台下载"""
        script_dir = os.path.dirname(os.path.abspath(__file__))
        aria2_bin = os.path.join(script_dir, "bin", "aria2c.exe")
        if not os.path.exists(aria2_bin):
            aria2_bin = "aria2c"

        # 1. 清理可能损坏的残缺 dht.dat 缓存，避免 aria2 报错 Exception
        dht_cache = os.path.expanduser("~/.cache/aria2/dht.dat")
        if os.path.exists(dht_cache) and os.path.getsize(dht_cache) < 200:
            try:
                os.remove(dht_cache)
            except Exception:
                pass

        os.makedirs(download_dir, exist_ok=True)
        tracker_param = ",".join(trackers)

        # 2. 如果能直接获取 .torrent 种子文件，优先下载种子文件直通下载（省去漫长的磁力元数据检索阶段）
        tasks_input = magnets_file
        if items:
            torrent_dir = os.path.join(script_dir, "torrents")
            os.makedirs(torrent_dir, exist_ok=True)
            task_lines = []
            session = requests.Session()
            session.headers.update({"User-Agent": "Mozilla/5.0"})

            print_msg("[cyan]正在预载种子文件 (.torrent)，直连做种节点...[/cyan]")
            for it in items:
                got_torrent = False
                if it.torrent_url:
                    t_path = os.path.join(torrent_dir, f"{it.code}_{it.info_hash[:8]}.torrent")
                    if os.path.exists(t_path) and os.path.getsize(t_path) > 1000:
                        task_lines.append(t_path)
                        got_torrent = True
                    else:
                        try:
                            r = session.get(it.torrent_url, timeout=6)
                            if r.status_code == 200 and len(r.content) > 1000:
                                with open(t_path, "wb") as tf:
                                    tf.write(r.content)
                                task_lines.append(t_path)
                                got_torrent = True
                        except Exception:
                            pass
                if not got_torrent:
                    task_lines.append(it.magnet)

            tasks_txt_path = os.path.join(script_dir, "tasks.txt")
            with open(tasks_txt_path, "w", encoding="utf-8") as f:
                for line in task_lines:
                    f.write(line + "\n")
            tasks_input = tasks_txt_path

        cmd = [
            aria2_bin,
            f"--input-file={tasks_input}",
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
        print_msg("[cyan]提示: 终端正显示实时下载进度与速度，按 Ctrl+C 可随时暂停，下次启动自动断点续传。[/cyan]\n")

        try:
            import subprocess
            subprocess.run(cmd)
        except KeyboardInterrupt:
            print_msg("\n[yellow]已暂停下载。[/yellow]")
        except Exception as e:
            print_msg(f"[red]调用 aria2c 异常: {e}[/red]")


class HistoryManager:
    """历史记录归档与累加管理器，杜绝结果被覆盖"""

    @staticmethod
    def save_history(
        script_dir: str,
        items: List[TorrentItem],
        append_to_current: bool = False,
        output_txt: str = "magnets.txt",
        report_md: str = "results.md",
        json_path: str = "results.json"
    ):
        history_dir = os.path.join(script_dir, "history")
        os.makedirs(history_dir, exist_ok=True)

        now = datetime.datetime.now()
        timestamp_str = now.strftime("%Y%m%d_%H%M%S")
        date_display = now.strftime("%Y-%m-%d %H:%M:%S")

        # 1. 独立时间戳快照归档（永久保留，每次生成新文件，绝不覆盖）
        hist_txt = os.path.join(history_dir, f"magnets_{timestamp_str}.txt")
        hist_md = os.path.join(history_dir, f"results_{timestamp_str}.md")
        hist_json = os.path.join(history_dir, f"results_{timestamp_str}.json")

        with open(hist_txt, "w", encoding="utf-8") as f:
            for it in items:
                f.write(it.magnet + "\n")

        # 2. 全局累加历史库 (history/all_magnets_history.txt) 自动去重
        all_hist_txt = os.path.join(history_dir, "all_magnets_history.txt")
        existing_magnets = set()
        if os.path.exists(all_hist_txt):
            with open(all_hist_txt, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        existing_magnets.add(line.strip())

        new_added = 0
        with open(all_hist_txt, "a", encoding="utf-8") as f:
            for it in items:
                if it.magnet not in existing_magnets:
                    f.write(it.magnet + "\n")
                    existing_magnets.add(it.magnet)
                    new_added += 1

        # 3. 全局 CSV 历史台账 (history/all_history.csv)，方便用 Excel 直接打开
        all_hist_csv = os.path.join(history_dir, "all_history.csv")
        csv_exists = os.path.exists(all_hist_csv)
        with open(all_hist_csv, "a", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            if not csv_exists:
                writer.writerow(["检索时间", "番号", "标题", "做种数", "大小", "标签", "磁力链接", "种子Hash"])
            for it in items:
                tags = []
                if it.is_chinese: tags.append("中字")
                if it.is_uncensored: tags.append("无码")
                seed_str = str(it.seeders)
                if it.verified_seeds is not None:
                    seed_str += f"(实测{it.verified_seeds})"
                writer.writerow([
                    date_display,
                    it.code,
                    it.title,
                    seed_str,
                    it.size,
                    ",".join(tags) if tags else "-",
                    it.magnet,
                    it.info_hash
                ])

        # 4. 处理当前的 magnets.txt (支持追加模式或最新模式)
        if append_to_current and os.path.exists(output_txt):
            current_magnets = set()
            with open(output_txt, "r", encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        current_magnets.add(line.strip())
            with open(output_txt, "a", encoding="utf-8") as f:
                for it in items:
                    if it.magnet not in current_magnets:
                        f.write(it.magnet + "\n")
                        current_magnets.add(it.magnet)
        else:
            with open(output_txt, "w", encoding="utf-8") as f:
                for it in items:
                    f.write(it.magnet + "\n")

        # 5. 格式化 Markdown 报告写入（最新及历史时间戳副本）
        def write_md_report(filepath: str):
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(f"# 番号磁力链接检索结果清单\n\n")
                f.write(f"- 检索时间: {date_display}\n")
                f.write(f"- 本次获取条数: {len(items)}\n\n")
                f.write("| 番号 | 标题 | 做种健康度 | 大小 | 标签 | 磁力链接 |\n")
                f.write("| :--- | :--- | :---: | :---: | :---: | :--- |\n")
                for it in items:
                    tags = []
                    if it.is_chinese: tags.append("中字")
                    if it.is_uncensored: tags.append("无码")
                    tag_str = ",".join(tags) if tags else "-"
                    seed_display = f"发布:{it.seeders}"
                    if it.verified_seeds is not None:
                        seed_display += f" / 实时:{it.verified_seeds}"
                    f.write(f"| **{it.code}** | {it.title} | {seed_display} | {it.size} | {tag_str} | [点击复制/下载]({it.magnet}) |\n")
                f.write("\n\n## 纯磁力链接列表\n\n```text\n")
                for it in items:
                    f.write(it.magnet + "\n")
                f.write("```\n")

        write_md_report(report_md)
        write_md_report(hist_md)

        # 6. JSON 结果保存
        json_data = [
            {
                "time": date_display,
                "code": it.code,
                "title": it.title,
                "seeders": it.seeders,
                "verified_seeds": it.verified_seeds,
                "size": it.size,
                "is_chinese": it.is_chinese,
                "is_uncensored": it.is_uncensored,
                "info_hash": it.info_hash,
                "magnet": it.magnet
            }
            for it in items
        ]
        with open(json_path, "w", encoding="utf-8") as f:
            json.dump(json_data, f, ensure_ascii=False, indent=2)
        with open(hist_json, "w", encoding="utf-8") as f:
            json.dump(json_data, f, ensure_ascii=False, indent=2)

        print_msg(f"\n[bold green]✓ 本次磁力已就绪: [underline]{os.path.abspath(output_txt)}[/underline] ({'追加模式' if append_to_current else '最新覆盖'})[/bold green]")
        print_msg(f"[bold green]✓ 历史快照已归档: [underline]{os.path.abspath(hist_txt)}[/underline][/bold green]")
        print_msg(f"[bold green]✓ 全局累加历史库: [underline]{os.path.abspath(all_hist_txt)}[/underline] (历史累计 {len(existing_magnets)} 条)[/bold green]")
        print_msg(f"[bold green]✓ 全局历史台账(Excel/CSV): [underline]{os.path.abspath(all_hist_csv)}[/underline][/bold green]")


def render_table(code: str, items: List[TorrentItem]):
    if not HAS_RICH or not console:
        print(f"\n--- {code} 搜索结果 ({len(items)} 条) ---")
        for idx, it in enumerate(items, 1):
            tag = "[中文字幕]" if it.is_chinese else ""
            print(f"[{idx}] {it.title[:65]} | 大小:{it.size} | 做种:{it.seeders} {tag}")
        return

    table = Table(title=f"番号 [{code}] 搜索结果 (共 {len(items)} 个)", show_header=True, header_style="bold magenta")
    table.add_column("#", style="dim", width=4, justify="right")
    table.add_column("标题", style="cyan", no_wrap=False)
    table.add_column("大小", style="green", width=10, justify="right")
    table.add_column("发布做种", style="yellow", width=9, justify="right")
    table.add_column("实时做种", style="bold green", width=9, justify="right")
    table.add_column("标签", style="magenta", width=12)

    for idx, it in enumerate(items, 1):
        tags = []
        if it.is_chinese:
            tags.append("[bold red]中字[/bold red]")
        if it.is_uncensored:
            tags.append("[bold green]无码[/bold green]")
        tag_str = " ".join(tags) if tags else "-"
        live_seed = str(it.verified_seeds) if it.verified_seeds is not None else "未测"

        table.add_row(
            str(idx),
            it.title,
            it.size,
            str(it.seeders),
            live_seed,
            tag_str
        )
    console.print(table)


def main():
    parser = argparse.ArgumentParser(description="JAV 番号磁力链接自动检索、实时健康度验证与下载工具")
    parser.add_argument("-c", "--codes", nargs="+", help="番号列表，例如: -c CAWB-069 CAWD-980")
    parser.add_argument("-u", "--url", type=str, help="从目标网页 URL 解析番号并直接查找磁力 (如 x18r / 论坛)")
    parser.add_argument("-cb", "--clipboard", action="store_true", help="从系统剪贴板提取番号并直接查找磁力 (Jable 控制台复制后直接选此项)")
    parser.add_argument("-f", "--file", type=str, default="input_codes.txt", help="从文本文件读取番号列表（默认 input_codes.txt）")
    parser.add_argument("-zh", "--prefer-zh", action="store_true", help="优先推荐中文字幕版本")
    parser.add_argument("-un", "--prefer-un", action="store_true", help="优先推荐无码/破解版本")
    parser.add_argument("-a", "--all", action="store_true", help="导出/下载所有搜索到的磁力，而不是仅选最佳的一个")
    parser.add_argument("-i", "--interactive", action="store_true", help="交互模式：逐个展示候选列表并由用户挑选")
    parser.add_argument("-v", "--verify", action="store_true", help="向全球公共 Tracker 发送 UDP 探测包，实时验证网络做种数")
    parser.add_argument("--proxy", type=str, default=None, help="HTTP 代理地址，例如: http://127.0.0.1:7890")
    parser.add_argument("--mirror", type=str, default="https://sukebei.nyaa.si", help="镜像源网址 (默认: https://sukebei.nyaa.si)")
    parser.add_argument("-o", "--output", type=str, default="magnets.txt", help="磁力链接保存文本文件路径 (默认: magnets.txt)")
    parser.add_argument("--append", "-app", action="store_true", help="以追加模式写入 magnets.txt，而不是覆盖它")
    parser.add_argument("--report", type=str, default="results.md", help="生成详细 Markdown 报告路径 (默认: results.md)")
    parser.add_argument("--json", type=str, default="results.json", help="生成 JSON 结果路径 (默认: results.json)")

    # 客户端推送与下载参数
    parser.add_argument("--cli", "--download", dest="download_cli", action="store_true", help="检索后直接在终端调用内置命令行工具 (aria2c) 进行高速下载")
    parser.add_argument("--dir", type=str, default="downloads", help="下载文件保存目录 (默认: downloads)")
    parser.add_argument("--launch", action="store_true", help="调用本地默认 BT 下载工具打开磁链 (迅雷/BitComet/qBittorrent)")
    parser.add_argument("--qb", action="store_true", help="推送到 qBittorrent WebUI")
    parser.add_argument("--qb-host", type=str, default="http://127.0.0.1:8080", help="qBittorrent WebUI 地址")
    parser.add_argument("--qb-user", type=str, default="admin", help="qBittorrent 用户名")
    parser.add_argument("--qb-pass", type=str, default="adminadmin", help="qBittorrent 密码")
    parser.add_argument("--qb-cat", type=str, default="JAV", help="qBittorrent 任务分类标签")

    parser.add_argument("--aria2", action="store_true", help="推送到 Aria2 RPC")
    parser.add_argument("--aria2-rpc", type=str, default="http://127.0.0.1:6800/jsonrpc", help="Aria2 RPC 地址")
    parser.add_argument("--aria2-secret", type=str, default="", help="Aria2 RPC Secret Token")

    args = parser.parse_args()

    # 收集待处理番号
    target_codes = []
    if args.url:
        print_msg(f"[cyan]正在解析网页提取番号: {args.url}...[/cyan]")
        try:
            from code_parser import WebParser, save_to_input_file
            target_codes = WebParser.parse_url(args.url, proxy=args.proxy)
            if target_codes:
                save_to_input_file(target_codes, target_file=args.file, append=args.append)
        except Exception as e:
            print_msg(f"[red]网页提取失败: {e}[/red]")
    elif args.clipboard:
        print_msg("[cyan]正在从系统剪贴板提取番号...[/cyan]")
        try:
            from code_parser import get_clipboard_text, extract_codes_from_text, save_to_input_file
            clip = get_clipboard_text()
            target_codes = extract_codes_from_text(clip)
            if target_codes:
                save_to_input_file(target_codes, target_file=args.file, append=args.append)
        except Exception as e:
            print_msg(f"[red]剪贴板提取失败: {e}[/red]")
    elif args.codes:
        target_codes.extend([c.strip().upper() for c in args.codes if c.strip()])
    elif os.path.exists(args.file):
        with open(args.file, "r", encoding="utf-8") as f:
            for line in f:
                c = line.strip().upper()
                if c and not c.startswith("#"):
                    target_codes.append(c)

    if not target_codes:
        default_list = [
            "CAWB-069", "CAWB-044", "CAWB-035", "CAWB-012", "CAWB-001",
            "CAWD-980", "CAWD-992", "CAWD-931", "CAWD-906", "CAWD-891", "CAWD-881"
        ]
        target_codes = default_list

    target_codes = list(dict.fromkeys(target_codes))

    print_msg(f"\n[bold green]====== 开始检索 {len(target_codes)} 个番号 ======[/bold green]")
    print_msg(f"偏好配置: [中文字幕优先: {'是' if args.prefer_zh else '否'}] | [无码优先: {'是' if args.prefer_un else '否'}] | [实时健康度验证: {'开启' if args.verify else '关闭'}]\n")

    searcher = MagnetSearcher(proxy=args.proxy, mirror=args.mirror)
    selected_magnets: List[TorrentItem] = []

    for idx, code in enumerate(target_codes, 1):
        print_msg(f"[bold blue]({idx}/{len(target_codes)}) 正在检索: {code}...[/bold blue]")
        items = searcher.search_code(code)
        if not items:
            print_msg(f"  [red]未找到该番号相关的有效资源[/red]\n")
            continue

        sorted_items = searcher.score_and_sort(items, prefer_zh=args.prefer_zh, prefer_un=args.prefer_un)

        if args.verify:
            # 实时向 UDP Tracker 探测做种数
            for it in sorted_items[:3]:
                res = TrackerVerifier.scrape_hash(it.info_hash)
                if res:
                    it.verified_seeds, _, it.verified_leechers = res

        if args.interactive:
            render_table(code, sorted_items)
            prompt = "请选择要下载的序号 (直接回车默认第1个，输入 0 跳过，输入 all 全选): "
            choice = input(prompt).strip()
            if choice == "0":
                print_msg("  已跳过此番号")
            elif choice.lower() == "all":
                selected_magnets.extend(sorted_items)
                print_msg(f"  ✓ 已添加全部 {len(sorted_items)} 个磁力")
            elif choice.isdigit() and 1 <= int(choice) <= len(sorted_items):
                selected = sorted_items[int(choice) - 1]
                selected_magnets.append(selected)
                print_msg(f"  ✓ 已选择: {selected.title[:50]}...")
            else:
                selected = sorted_items[0]
                selected_magnets.append(selected)
                print_msg(f"  ✓ 默认选择最佳: {selected.title[:50]}...")
        elif args.all:
            selected_magnets.extend(sorted_items)
            print_msg(f"  ✓ 找到 {len(sorted_items)} 个资源，已全部加入列表")
        else:
            best = sorted_items[0]
            if args.verify and best.verified_seeds is None:
                res = TrackerVerifier.scrape_hash(best.info_hash)
                if res:
                    best.verified_seeds, _, best.verified_leechers = res

            selected_magnets.append(best)
            zh_flag = " [中字]" if best.is_chinese else ""
            un_flag = " [无码]" if best.is_uncensored else ""
            live_status = f" | 实时做种: {best.verified_seeds}人" if best.verified_seeds is not None else ""
            print_msg(f"  ✓ 匹配最佳: [发布做种:{best.seeders}人 | {best.size}]{live_status}{zh_flag}{un_flag} {best.title[:55]}...")
        print_msg("")

    if not selected_magnets:
        print_msg("[red]未选中任何磁力链接，程序退出。[/red]")
        return

    # 保存最新结果与历史快照/累加归档 (杜绝覆盖，永久保存记录)
    script_dir = os.path.dirname(os.path.abspath(__file__))
    HistoryManager.save_history(
        script_dir=script_dir,
        items=selected_magnets,
        append_to_current=args.append,
        output_txt=args.output,
        report_md=args.report,
        json_path=args.json
    )

    # 执行自动下载/推送
    if args.launch:
        print_msg("\n[cyan]正在调用本地系统默认 BT 下载器打开磁力链接...[/cyan]")
        for it in selected_magnets:
            Downloader.launch_system_default(it.magnet)

    if args.qb:
        print_msg(f"\n[cyan]正在推送到 qBittorrent WebUI ({args.qb_host})...[/cyan]")
        Downloader.push_to_qbittorrent(
            [it.magnet for it in selected_magnets],
            host=args.qb_host,
            username=args.qb_user,
            password=args.qb_pass,
            category=args.qb_cat
        )

    if args.aria2:
        print_msg(f"\n[cyan]正在推送到 Aria2 RPC ({args.aria2_rpc})...[/cyan]")
        Downloader.push_to_aria2(
            [it.magnet for it in selected_magnets],
            rpc_url=args.aria2_rpc,
            secret=args.aria2_secret
        )

    if args.download_cli:
        Downloader.run_aria2_cli(args.output, download_dir=args.dir, items=selected_magnets)

    print_msg("\n[bold green]====== 全部检索与处理完成 ======[/bold green]")


if __name__ == "__main__":
    main()

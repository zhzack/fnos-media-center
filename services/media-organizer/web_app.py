#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
飞牛 NAS (fnOS) 影视全能中枢 Web 服务 (Web Dashboard)
功能：
1. 浏览器全功能交互界面 (手机、平板、电脑自适应)
2. 智能万能检索 (自动识别电影与番号，聚合 TMDB + SolidTorrents + ThePirateBay + Nyaa + Sukebei)
3. 动态读取飞牛 NAS 磁盘挂载点与影视媒体库，支持在网页端自由挑选下载存储目录
4. 内置 Aria2 RPC 高速下载中枢，实时展示下载速度、进度、已连做种节点并支持暂停/取消
5. 一键触发飞牛影视 (trim-media) 媒体库实时刷新、视频智能整理与本地海报刮削
6. 查阅全局搜索台账与历史记录
"""

import os
import sys
import re
import json
import time
import urllib.parse
import subprocess
import threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from typing import Dict, List, Any, Optional

import requests

# 引入本地模块
import search
import movie_downloader
import magnet_downloader
import code_parser
import feiniu_reader
import feiniu_refresher
import config_manager
import organize_task_manager

DEFAULT_TRACKERS = movie_downloader.DEFAULT_MOVIE_TRACKERS
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ARIA2_RPC_PORT = 6800
ARIA2_RPC_URL = f"http://127.0.0.1:{ARIA2_RPC_PORT}/jsonrpc"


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


def format_speed(bytes_per_sec: int) -> str:
    try:
        b = float(bytes_per_sec)
        for unit in ['B/s', 'KB/s', 'MB/s', 'GB/s']:
            if b < 1024.0:
                return f"{b:.1f} {unit}"
            b /= 1024.0
        return f"{b:.1f} TB/s"
    except Exception:
        return f"{bytes_per_sec} B/s"


class Aria2Manager:
    """管理 NAS 上的 aria2 RPC 守护进程与任务交互"""

    @staticmethod
    def ensure_daemon():
        try:
            r = requests.post(ARIA2_RPC_URL, json={"jsonrpc": "2.0", "id": "ping", "method": "aria2.getVersion"}, timeout=1.5)
            if r.status_code == 200:
                return True
        except Exception:
            pass

        aria2_bin = "aria2c"
        if sys.platform == "win32":
            local_bin = os.path.join(SCRIPT_DIR, "bin", "aria2c.exe")
            if os.path.exists(local_bin):
                aria2_bin = local_bin

        # 清理损坏的 dht.dat
        dht_cache = os.path.expanduser("~/.cache/aria2/dht.dat")
        if os.path.exists(dht_cache) and os.path.getsize(dht_cache) < 200:
            try:
                os.remove(dht_cache)
            except Exception:
                pass

        default_dir = "/vol1/1000/下载" if os.path.exists("/vol1/1000/下载") else os.path.join(SCRIPT_DIR, "downloads")
        os.makedirs(default_dir, exist_ok=True)
        tracker_param = ",".join(DEFAULT_TRACKERS)

        cmd = [
            aria2_bin,
            "--enable-rpc=true",
            "--rpc-listen-all=true",
            "--rpc-allow-origin-all=true",
            f"--rpc-listen-port={ARIA2_RPC_PORT}",
            f"--dir={default_dir}",
            "--enable-dht=true",
            "--bt-enable-lpd=true",
            "--enable-peer-exchange=true",
            "--follow-torrent=mem",
            "--file-allocation=none",
            "--max-concurrent-downloads=5",
            f"--bt-tracker={tracker_param}",
            "--seed-time=0",
            "--max-connection-per-server=16",
            "--split=16",
            "--summary-interval=1"
        ]

        if sys.platform != "win32":
            cmd.append("--daemon=true")
            subprocess.run(cmd)
        else:
            subprocess.Popen(cmd, creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, 'CREATE_NO_WINDOW') else 0)

        time.sleep(1.0)
        return True

    @staticmethod
    def add_uri(magnet: str, save_dir: str, title: str = "") -> Dict[str, Any]:
        Aria2Manager.ensure_daemon()
        params: List[Any] = [[magnet]]
        options: Dict[str, Any] = {}
        if save_dir:
            os.makedirs(save_dir, exist_ok=True)
            options["dir"] = save_dir
        if options:
            params.append(options)

        payload = {
            "jsonrpc": "2.0",
            "id": "add",
            "method": "aria2.addUri",
            "params": params
        }
        try:
            r = requests.post(ARIA2_RPC_URL, json=payload, timeout=5)
            data = r.json()
            if "result" in data:
                return {"success": True, "gid": data["result"], "dir": save_dir}
            else:
                return {"success": False, "error": str(data.get("error", "未知错误"))}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def get_tasks() -> Dict[str, Any]:
        Aria2Manager.ensure_daemon()
        try:
            r_active = requests.post(ARIA2_RPC_URL, json={"jsonrpc": "2.0", "id": "1", "method": "aria2.tellActive"}, timeout=2).json().get("result", [])
            r_waiting = requests.post(ARIA2_RPC_URL, json={"jsonrpc": "2.0", "id": "2", "method": "aria2.tellWaiting", "params": [0, 50]}, timeout=2).json().get("result", [])
            r_stopped = requests.post(ARIA2_RPC_URL, json={"jsonrpc": "2.0", "id": "3", "method": "aria2.tellStopped", "params": [0, 20]}, timeout=2).json().get("result", [])
            r_stat = requests.post(ARIA2_RPC_URL, json={"jsonrpc": "2.0", "id": "4", "method": "aria2.getGlobalStat"}, timeout=2).json().get("result", {})

            def parse_item(item: Dict) -> Dict:
                gid = item.get("gid", "")
                status = item.get("status", "")
                total_len = int(item.get("totalLength", 0))
                completed_len = int(item.get("completedLength", 0))
                speed = int(item.get("downloadSpeed", 0))
                upload_speed = int(item.get("uploadSpeed", 0))
                seeds = int(item.get("numSeeders", 0))
                dir_path = item.get("dir", "")

                # 提取任务名称
                name = "正在获取元数据..."
                bt_info = item.get("bittorrent", {})
                if bt_info.get("info", {}).get("name"):
                    name = bt_info["info"]["name"]
                elif item.get("files") and item["files"][0].get("path"):
                    name = os.path.basename(item["files"][0]["path"])

                percent = 0.0
                if total_len > 0:
                    percent = round((completed_len / total_len) * 100, 1)

                return {
                    "gid": gid,
                    "name": name,
                    "status": status,
                    "progress": percent,
                    "size_total": format_bytes(total_len),
                    "size_done": format_bytes(completed_len),
                    "speed_str": format_speed(speed),
                    "upload_speed_str": format_speed(upload_speed),
                    "seeds": seeds,
                    "dir": dir_path,
                    "error_msg": item.get("errorMessage", "")
                }

            return {
                "success": True,
                "global_speed": format_speed(int(r_stat.get("downloadSpeed", 0))),
                "active": [parse_item(x) for x in r_active],
                "waiting": [parse_item(x) for x in r_waiting],
                "stopped": [parse_item(x) for x in r_stopped]
            }
        except Exception as e:
            return {"success": False, "error": str(e), "active": [], "waiting": [], "stopped": []}

    @staticmethod
    def task_action(action: str, gid: str) -> Dict[str, Any]:
        Aria2Manager.ensure_daemon()
        method_map = {
            "pause": "aria2.pause",
            "unpause": "aria2.unpause",
            "remove": "aria2.remove",
            "remove_result": "aria2.removeDownloadResult"
        }
        method = method_map.get(action)
        if not method:
            return {"success": False, "error": "未知操作"}

        try:
            r = requests.post(ARIA2_RPC_URL, json={"jsonrpc": "2.0", "id": "act", "method": method, "params": [gid]}, timeout=3)
            return {"success": True, "data": r.json()}
        except Exception as e:
            return {"success": False, "error": str(e)}


def get_all_storage_paths() -> List[Dict[str, str]]:
    """扫描并获取飞牛 NAS 媒体库目录、外接盘及常用下载目录"""
    paths = []
    seen = set()

    # 1. 飞牛影视 APP (trimmedia.db) 媒体库配置
    try:
        libs = feiniu_reader.get_feiniu_libraries()
        for lib in libs:
            lname = lib.get("name", "媒体库")
            lcat = lib.get("category", "")
            for d in lib.get("dirs", []):
                if d and d not in seen:
                    icon = "🎬" if "movie" in lcat.lower() or "电影" in lname else "🔞"
                    paths.append({
                        "name": f"{icon} 媒体库【{lname}】",
                        "path": d,
                        "category": lcat or "Library",
                        "exists": os.path.exists(d)
                    })
                    seen.add(d)
    except Exception:
        pass

    # 2. 扫描外接硬盘 /vol00/
    if os.path.exists("/vol00"):
        try:
            for item in sorted(os.listdir("/vol00")):
                full = os.path.join("/vol00", item)
                if os.path.isdir(full) and full not in seen:
                    paths.append({
                        "name": f"💾 外接盘: {item}",
                        "path": full,
                        "category": "Disk",
                        "exists": True
                    })
                    seen.add(full)
        except Exception:
            pass

    # 3. 扫描主要存储目录 /vol1/1000/
    for extra in ["/vol1/1000/下载", "/vol1/1000/视频", "/vol1/1000/bt"]:
        if extra not in seen:
            paths.append({
                "name": f"📁 默认存储: {os.path.basename(extra)}",
                "path": extra,
                "category": "Storage",
                "exists": os.path.exists(extra)
            })
            seen.add(extra)

    # Windows 开发与本地运行测试兜底
    if os.name == 'nt' or not paths:
        local_dl = os.path.join(SCRIPT_DIR, "downloads")
        paths.append({
            "name": "💻 本地项目下载目录 (./downloads)",
            "path": local_dl,
            "category": "Local",
            "exists": True
        })

    return paths


class WebRequestHandler(BaseHTTPRequestHandler):
    """处理前端请求与 REST API"""

    def _send_json(self, data: Any, code: int = 200):
        body = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, html_content: str, code: int = 200):
        body = html_content.encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        if path == "/" or path == "/index.html":
            html_file = os.path.join(SCRIPT_DIR, "web", "index.html")
            if os.path.exists(html_file):
                with open(html_file, "r", encoding="utf-8") as f:
                    self._send_html(f.read())
            else:
                self._send_html("<h1>Web UI Template not found</h1>", code=404)
            return

        elif path == "/api/paths":
            paths = get_all_storage_paths()
            self._send_json({"success": True, "paths": paths})
            return

        elif path == "/api/tasks":
            tasks = Aria2Manager.get_tasks()
            self._send_json(tasks)
            return

        elif path == "/api/history":
            hist_dir = os.path.join(SCRIPT_DIR, "history")
            movie_csv = os.path.join(hist_dir, "movie_history.csv")
            jav_csv = os.path.join(hist_dir, "all_history.csv")

            movie_records = []
            if os.path.exists(movie_csv):
                import csv
                with open(movie_csv, "r", encoding="utf-8-sig") as f:
                    reader = csv.DictReader(f)
                    for r in reader:
                        movie_records.append(r)

            jav_records = []
            if os.path.exists(jav_csv):
                import csv
                with open(jav_csv, "r", encoding="utf-8-sig") as f:
                    reader = csv.DictReader(f)
                    for r in reader:
                        jav_records.append(r)

            org_state = organize_task_manager.OrganizeTaskManager.get_state()
            self._send_json({
                "success": True,
                "movies": movie_records[-50:][::-1],
                "javs": jav_records[-50:][::-1],
                "organize_tasks": org_state.get("history", [])
            })
            return

        elif path == "/api/organize_tasks":
            state = organize_task_manager.OrganizeTaskManager.get_state()
            self._send_json({"success": True, **state})
            return

        elif path == "/api/organize_tasks/logs":
            query_params = urllib.parse.parse_qs(parsed.query)
            task_id = query_params.get("task_id", [""])[0]
            task_data = organize_task_manager.OrganizeTaskManager.get_task_logs(task_id)
            if task_data:
                self._send_json({"success": True, "task": task_data})
            else:
                self._send_json({"success": False, "error": "未找到指定任务"}, code=404)
            return

        elif path == "/api/config":
            cfg = config_manager.load_config()
            self._send_json({"success": True, "config": cfg})
            return

        else:
            self._send_json({"error": "Not Found"}, code=404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        content_len = int(self.headers.get('Content-Length', 0))
        post_data = self.rfile.read(content_len).decode('utf-8')
        data = {}
        if post_data:
            try:
                data = json.loads(post_data)
            except Exception:
                pass

        if path == "/api/search":
            query = data.get("query", "").strip()
            search_type = data.get("type", "auto")
            prefer_zh = bool(data.get("chinese", False))
            res_filter = data.get("res")
            min_seeds = int(data.get("min_seeds", 1))
            sort_mode = data.get("sort", "smart")

            if not query:
                self._send_json({"success": False, "error": "搜索内容不能为空！"})
                return

            # 判断类型
            detected_type = "movie"
            if search_type == "jav":
                detected_type = "jav"
            elif search_type == "movie":
                detected_type = "movie"
            else:
                cat, _ = search.classify_input(query)
                if cat in ("jav", "jav_batch"):
                    detected_type = "jav"
                else:
                    detected_type = "movie"

            if detected_type == "jav":
                # JAV 搜索
                searcher = magnet_downloader.MagnetSearcher()
                items = searcher.search_code(query)
                sorted_items = searcher.score_and_sort(items, prefer_zh=prefer_zh)
                results_json = []
                for it in sorted_items:
                    results_json.append({
                        "title": it.title,
                        "resolution": "1080p" if "1080" in it.title or "fhd" in it.title.lower() else ("4K" if "4k" in it.title.lower() or "2160" in it.title else "HD"),
                        "size": it.size,
                        "seeders": it.seeders,
                        "leechers": it.leechers,
                        "tags": (["中字"] if it.is_chinese else []) + (["无码"] if it.is_uncensored else []),
                        "source": "Sukebei",
                        "magnet": it.magnet,
                        "hash": it.info_hash
                    })

                self._send_json({
                    "success": True,
                    "type": "jav",
                    "query": query,
                    "count": len(results_json),
                    "results": results_json
                })
            else:
                # 电影多源检索
                engine = movie_downloader.MovieSearchEngine()
                items, meta = engine.search_all(
                    query=query,
                    prefer_zh=prefer_zh,
                    resolution_filter=res_filter,
                    min_seeds=min_seeds,
                    sort_mode=sort_mode
                )
                results_json = []
                has_zh = False
                for it in items:
                    if it.is_chinese:
                        has_zh = True
                    item_tags = list(it.quality_tags)
                    if it.is_chinese and "中字" not in item_tags and "国语" not in item_tags:
                        item_tags.insert(0, "中字")
                    results_json.append({
                        "title": it.title,
                        "resolution": it.resolution,
                        "size": it.size_str,
                        "seeders": it.seeders,
                        "leechers": it.leechers,
                        "tags": item_tags,
                        "source": it.source,
                        "magnet": it.magnet,
                        "hash": it.info_hash,
                        "is_chinese": it.is_chinese
                    })

                self._send_json({
                    "success": True,
                    "type": "movie",
                    "query": query,
                    "meta": meta,
                    "count": len(results_json),
                    "has_chinese": has_zh,
                    "prefer_chinese": prefer_zh,
                    "results": results_json
                })
            return

        elif path == "/api/download":
            magnet = data.get("magnet", "").strip()
            title = data.get("title", "").strip()
            save_dir = data.get("dir", "").strip()

            if not magnet:
                self._send_json({"success": False, "error": "磁力链接不能为空"})
                return

            if not save_dir:
                save_dir = "/vol1/1000/下载" if os.path.exists("/vol1/1000/下载") else os.path.join(SCRIPT_DIR, "downloads")

            res = Aria2Manager.add_uri(magnet=magnet, save_dir=save_dir, title=title)
            self._send_json(res)
            return

        elif path == "/api/task_action":
            action = data.get("action", "")
            gid = data.get("gid", "")
            res = Aria2Manager.task_action(action, gid)
            self._send_json(res)
            return

        elif path == "/api/refresh_feiniu":
            # 异步触发飞牛刷新
            def run_refresh():
                feiniu_refresher.trigger_all_libraries()
            threading.Thread(target=run_refresh, daemon=True).start()
            self._send_json({"success": True, "message": "飞牛影视媒体库刷新任务已成功下发！"})
            return

        elif path == "/api/organize_and_scrape":
            target_dir = data.get("dir", "").strip()
            cat = data.get("category", "movie")
            action = data.get("action", "all")
            if not target_dir or not os.path.exists(target_dir):
                self._send_json({"success": False, "error": f"目标目录不存在: {target_dir}"})
                return

            res = organize_task_manager.OrganizeTaskManager.start_task(target_dir, category=cat, action=action)
            self._send_json(res)
            return

        elif path == "/api/config":
            new_cfg = data.get("config", {})
            if new_cfg and isinstance(new_cfg, dict):
                success = config_manager.save_config(new_cfg)
                self._send_json({"success": success, "config": config_manager.load_config()})
            else:
                self._send_json({"success": False, "error": "无效的配置参数"})
            return

        elif path == "/api/config/test":
            indexer_key = data.get("indexer", "")
            url = data.get("url", "")
            proxy = data.get("proxy", "")
            ok, latency, msg = config_manager.test_indexer_connection(indexer_key, url, proxy)
            self._send_json({"success": True, "reachable": ok, "latency": latency, "msg": msg})
            return

        elif path == "/api/parse_codes":
            text = data.get("text", "")
            if not text:
                self._send_json({"success": False, "error": "文本或内容不能为空"})
                return
            codes = code_parser.extract_codes_from_text(text)
            self._send_json({"success": True, "count": len(codes), "codes": codes})
            return

        else:
            self._send_json({"error": "Not Found"}, code=404)


def main():
    import argparse
    parser = argparse.ArgumentParser(description="飞牛 NAS 影视中枢 Web 服务")
    parser.add_argument("-p", "--port", type=int, default=8090, help="Web 服务监听端口 (默认 8090)")
    parser.add_argument("-b", "--bind", type=str, default="0.0.0.0", help="监听 IP (默认 0.0.0.0)")
    args = parser.parse_args()

    # 1. 启动并校验 aria2c 守护进程
    print("🚀 正在检查并启动 Aria2 RPC 核心...")
    Aria2Manager.ensure_daemon()

    # 2. 启动 HTTP Server
    server_address = (args.bind, args.port)
    httpd = ThreadingHTTPServer(server_address, WebRequestHandler)
    print(f"\n========================================================")
    print(f"  🐮 飞牛 NAS 影视全能中枢 Web 服务已启动！")
    print(f"========================================================")
    print(f"  • 本地访问: http://127.0.0.1:{args.port}")
    print(f"  • 局域网访问: http://<飞牛NAS-IP>:{args.port} (如 http://192.168.68.146:{args.port})")
    print(f"  • Aria2 RPC: http://127.0.0.1:{ARIA2_RPC_PORT}/jsonrpc")
    print(f"========================================================\n")

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nWeb 服务已停止。")
        httpd.server_close()


if __name__ == "__main__":
    main()

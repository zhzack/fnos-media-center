#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Aria2 RPC 客户端与体积/速率格式化（8090 服务用）。

从原 `web_app.py` 原样搬出，只做了一件事：把 `movie_downloader` 的导入
挪进 `ensure_daemon()`。原文件在模块顶层 `import movie_downloader`（连带
bs4/requests/config 一整串），导致想单测一个 `format_bytes` 也要拉起全部
依赖。延迟导入后 `web_api`/测试只依赖 requests。

行为契约没变：ARIA2_RPC 端口 6800、Windows 下找 `bin/aria2c.exe`、
dht.dat 小于 200 字节视为损坏、默认落盘目录优先 `/vol1/1000/下载`。
"""

from __future__ import annotations

import base64
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import requests

SCRIPT_DIR = Path(__file__).resolve().parent
ARIA2_RPC_PORT = 6800
ARIA2_RPC_URL = f"http://127.0.0.1:{ARIA2_RPC_PORT}/jsonrpc"


def format_bytes(size_bytes: int) -> str:
    try:
        b = float(size_bytes)
        for unit in ["B", "KB", "MB", "GB", "TB"]:
            if b < 1024.0:
                return f"{b:.2f} {unit}"
            b /= 1024.0
        return f"{b:.2f} PB"
    except Exception:
        return str(size_bytes)


def format_speed(bytes_per_sec: int) -> str:
    try:
        b = float(bytes_per_sec)
        for unit in ["B/s", "KB/s", "MB/s", "GB/s"]:
            if b < 1024.0:
                return f"{b:.1f} {unit}"
            b /= 1024.0
        return f"{b:.1f} TB/s"
    except Exception:
        return f"{bytes_per_sec} B/s"


def default_download_dir() -> str:
    """NAS 上是 `/vol1/1000/下载`，其它环境退回服务目录下的 downloads/。"""
    nas_dir = "/vol1/1000/下载"
    if os.path.exists(nas_dir):
        return nas_dir
    return str(SCRIPT_DIR / "downloads")


class Aria2Manager:
    """管理 NAS 上的 aria2 RPC 守护进程与任务交互"""

    @staticmethod
    def ensure_daemon() -> bool:
        try:
            r = requests.post(
                ARIA2_RPC_URL,
                json={"jsonrpc": "2.0", "id": "ping", "method": "aria2.getVersion"},
                timeout=1.5,
            )
            if r.status_code == 200:
                return True
        except Exception:
            pass

        # 延迟导入：只有真要拉起守护进程时才需要 tracker 列表。
        from movie_downloader import DEFAULT_MOVIE_TRACKERS

        aria2_bin = "aria2c"
        if sys.platform == "win32":
            local_bin = str(SCRIPT_DIR / "bin" / "aria2c.exe")
            if os.path.exists(local_bin):
                aria2_bin = local_bin

        # 清理损坏的 dht.dat
        dht_cache = os.path.expanduser("~/.cache/aria2/dht.dat")
        if os.path.exists(dht_cache) and os.path.getsize(dht_cache) < 200:
            try:
                os.remove(dht_cache)
            except Exception:
                pass

        default_dir = default_download_dir()
        os.makedirs(default_dir, exist_ok=True)
        tracker_param = ",".join(DEFAULT_MOVIE_TRACKERS)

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
            "--summary-interval=1",
        ]

        if sys.platform != "win32":
            cmd.append("--daemon=true")
            subprocess.run(cmd)
        else:
            subprocess.Popen(
                cmd,
                creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
            )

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

        payload = {"jsonrpc": "2.0", "id": "add", "method": "aria2.addUri", "params": params}
        try:
            r = requests.post(ARIA2_RPC_URL, json=payload, timeout=5)
            data = r.json()
            if "result" in data:
                return {"success": True, "gid": data["result"], "dir": save_dir}
            return {"success": False, "error": str(data.get("error", "未知错误"))}
        except Exception as e:
            return {"success": False, "error": str(e)}

    @staticmethod
    def add_torrent_or_uri(
        magnet: str,
        save_dir: str,
        title: str = "",
        *,
        torrent_url: str = "",
        code: str = "",
        proxy: str = "",
    ) -> Dict[str, Any]:
        """Prefer pre-downloading `.torrent` for zero-wait start; fallback to `add_uri`."""
        Aria2Manager.ensure_daemon()
        clean_torrent_url = str(torrent_url or "").strip()
        if clean_torrent_url:
            try:
                proxies = {"http": proxy, "https": proxy} if proxy else None
                headers = {"User-Agent": "Mozilla/5.0"}
                resp = requests.get(clean_torrent_url, headers=headers, proxies=proxies, timeout=8)
                if resp.status_code == 200 and len(resp.content) > 500:
                    torrent_dir = SCRIPT_DIR / "torrents"
                    torrent_dir.mkdir(parents=True, exist_ok=True)
                    safe_tag = re.sub(r"[^A-Za-z0-9_-]", "_", code or title or "torrent")[:32]
                    tpath = torrent_dir / f"{safe_tag}_{int(time.time())}.torrent"
                    tpath.write_bytes(resp.content)

                    options: Dict[str, Any] = {}
                    if save_dir:
                        os.makedirs(save_dir, exist_ok=True)
                        options["dir"] = save_dir
                    b64 = base64.b64encode(resp.content).decode("ascii")
                    payload = {
                        "jsonrpc": "2.0",
                        "id": "add_torrent",
                        "method": "aria2.addTorrent",
                        "params": [b64, [], options] if options else [b64],
                    }
                    r = requests.post(ARIA2_RPC_URL, json=payload, timeout=5)
                    data = r.json()
                    if "result" in data:
                        return {"success": True, "gid": data["result"], "dir": save_dir, "via": "torrent"}
            except Exception:
                pass
        return Aria2Manager.add_uri(magnet=magnet, save_dir=save_dir, title=title)

    @staticmethod
    def get_tasks() -> Dict[str, Any]:
        Aria2Manager.ensure_daemon()
        try:
            r_active = (
                requests.post(ARIA2_RPC_URL, json={"jsonrpc": "2.0", "id": "1", "method": "aria2.tellActive"}, timeout=2)
                .json()
                .get("result", [])
            )
            r_waiting = (
                requests.post(
                    ARIA2_RPC_URL,
                    json={"jsonrpc": "2.0", "id": "2", "method": "aria2.tellWaiting", "params": [0, 50]},
                    timeout=2,
                )
                .json()
                .get("result", [])
            )
            r_stopped = (
                requests.post(
                    ARIA2_RPC_URL,
                    json={"jsonrpc": "2.0", "id": "3", "method": "aria2.tellStopped", "params": [0, 20]},
                    timeout=2,
                )
                .json()
                .get("result", [])
            )
            r_stat = (
                requests.post(
                    ARIA2_RPC_URL,
                    json={"jsonrpc": "2.0", "id": "4", "method": "aria2.getGlobalStat"},
                    timeout=2,
                )
                .json()
                .get("result", {})
            )

            def parse_item(item: Dict) -> Dict:
                total_len = int(item.get("totalLength", 0))
                completed_len = int(item.get("completedLength", 0))
                speed = int(item.get("downloadSpeed", 0))
                upload_speed = int(item.get("uploadSpeed", 0))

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
                    "gid": item.get("gid", ""),
                    "name": name,
                    "status": item.get("status", ""),
                    "progress": percent,
                    "size_total": format_bytes(total_len),
                    "size_done": format_bytes(completed_len),
                    "total_bytes": total_len,
                    "completed_bytes": completed_len,
                    "download_speed": speed,
                    "speed_str": format_speed(speed),
                    "upload_speed_str": format_speed(upload_speed),
                    "seeds": int(item.get("numSeeders", 0)),
                    "dir": item.get("dir", ""),
                    "files": [f.get("path", "") for f in (item.get("files") or []) if isinstance(f, dict) and f.get("path")],
                    "followed_by": list(item.get("followedBy") or []),
                    "error_msg": item.get("errorMessage", ""),
                }

            return {
                "success": True,
                "global_speed": format_speed(int(r_stat.get("downloadSpeed", 0))),
                "active": [parse_item(x) for x in r_active],
                "waiting": [parse_item(x) for x in r_waiting],
                "stopped": [parse_item(x) for x in r_stopped],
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
            "force_remove": "aria2.forceRemove",
            "remove_result": "aria2.removeDownloadResult",
        }
        method = method_map.get(action)
        if not method:
            return {"success": False, "error": "未知操作"}

        try:
            r = requests.post(
                ARIA2_RPC_URL,
                json={"jsonrpc": "2.0", "id": "act", "method": method, "params": [gid]},
                timeout=3,
            )
            return {"success": True, "data": r.json()}
        except Exception as e:
            return {"success": False, "error": str(e)}

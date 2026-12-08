"""Aria2 RPC client, daemon bootstrap, and byte/speed formatters."""

from __future__ import annotations

import base64
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any

import requests

logger = logging.getLogger("spatial_album.acquire.aria2")

ARIA2_RPC_PORT = 6800
DEFAULT_ARIA2_RPC_URL = f"http://127.0.0.1:{ARIA2_RPC_PORT}/jsonrpc"

DEFAULT_MOVIE_TRACKERS = [
    "udp://tracker.opentrackr.org:1337/announce",
    "http://tracker.opentrackr.org:1337/announce",
    "udp://open.stealth.si:80/announce",
    "udp://exodus.desync.com:6969/announce",
    "udp://tracker.torrent.eu.org:451/announce",
    "udp://explodie.org:6969/announce",
    "udp://p4p.arenabg.com:1337/announce",
    "udp://open.demonii.com:1337/announce",
    "udp://tracker.dler.org:6969/announce",
    "http://tracker.dler.org:6969/announce",
    "http://nyaa.tracker.wf:7777/announce",
    "https://tracker.anibt.net/announce",
    "udp://tracker.qu.ax:6969/announce",
    "https://tracker.zhuqiy.com:443/announce",
    "https://tracker.gbitt.info:443/announce",
    "http://tracker.gbitt.info:80/announce",
    "udp://tracker.bittor.pw:1337/announce",
    "udp://tracker.tiny-vps.com:6969/announce",
    "udp://tracker.moeking.me:6969/announce",
    "udp://www.torrent.eu.org:451/announce",
    "https://tracker.tamersunion.org:443/announce",
    "udp://open.tracker.cl:1337/announce",
    "udp://tracker.0x7c0.com:6969/announce",
    "udp://opentracker.io:6969/announce",
    "udp://leet-tracker.moe:1337/announce",
    "https://tracker.bt4g.com:443/announce",
]


def format_bytes(size_bytes: int) -> str:
    try:
        b = float(size_bytes)
        for unit in ("B", "KB", "MB", "GB", "TB"):
            if b < 1024.0:
                return f"{b:.2f} {unit}"
            b /= 1024.0
        return f"{b:.2f} PB"
    except Exception:
        return str(size_bytes)


def format_speed(bytes_per_sec: int) -> str:
    try:
        b = float(bytes_per_sec)
        for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
            if b < 1024.0:
                return f"{b:.1f} {unit}"
            b /= 1024.0
        return f"{b:.1f} TB/s"
    except Exception:
        return f"{bytes_per_sec} B/s"


def default_download_dir(fallback_dir: Path | None = None) -> str:
    """Prefer `/vol1/1000/下载` on NAS, falling back to a writable local downloads directory."""
    nas_dir = "/vol1/1000/下载"
    if os.path.exists(nas_dir):
        return nas_dir
    base = Path(fallback_dir) if fallback_dir is not None else Path.cwd() / "downloads"
    return str(base)


class Aria2Client:
    """Manage local aria2c RPC daemon lifecycle and download task actions."""

    def __init__(
        self,
        *,
        rpc_url: str = DEFAULT_ARIA2_RPC_URL,
        torrents_dir: Path | None = None,
        fallback_download_dir: Path | None = None,
    ) -> None:
        self.rpc_url = rpc_url
        self.torrents_dir = Path(torrents_dir) if torrents_dir else Path.cwd() / "torrents"
        self.fallback_download_dir = Path(fallback_download_dir) if fallback_download_dir else Path.cwd() / "downloads"

    def ensure_daemon(self) -> bool:
        try:
            resp = requests.post(
                self.rpc_url,
                json={"jsonrpc": "2.0", "id": "ping", "method": "aria2.getVersion"},
                timeout=1.5,
            )
            if resp.status_code == 200:
                return True
        except Exception as exc:
            logger.debug("Aria2 RPC ping failed, spawning daemon: %s", exc)

        aria2_bin = "aria2c"
        if sys.platform == "win32":
            local_bin = self.torrents_dir.parent / "bin" / "aria2c.exe"
            if local_bin.is_file():
                aria2_bin = str(local_bin)

        dht_cache = os.path.expanduser("~/.cache/aria2/dht.dat")
        if os.path.exists(dht_cache) and os.path.getsize(dht_cache) < 200:
            try:
                os.remove(dht_cache)
            except OSError as exc:
                logger.debug("Failed removing corrupt dht.dat %s: %s", dht_cache, exc)

        dl_dir = default_download_dir(self.fallback_download_dir)
        os.makedirs(dl_dir, exist_ok=True)
        tracker_param = ",".join(DEFAULT_MOVIE_TRACKERS)

        cmd = [
            aria2_bin,
            "--enable-rpc=true",
            "--rpc-listen-all=true",
            "--rpc-allow-origin-all=true",
            f"--rpc-listen-port={ARIA2_RPC_PORT}",
            f"--dir={dl_dir}",
            "--enable-dht=true",
            "--bt-enable-lpd=true",
            "--enable-peer-exchange=true",
            "--follow-torrent=mem",
            "--file-allocation=none",
            "--max-concurrent-downloads=12",
            "--bt-max-peers=120",
            "--bt-request-peer-speed-limit=256K",
            "--bt-stop-timeout=1800",
            f"--bt-tracker={tracker_param}",
            "--seed-time=5",
            "--peer-id-prefix=-qB4650-",
            "--peer-agent=qBittorrent/4.6.5",
            "--max-connection-per-server=16",
            "--split=16",
            "--summary-interval=1",
        ]
        if sys.platform != "win32":
            cmd.append("--daemon=true")
            subprocess.run(cmd, check=False)
        else:
            subprocess.Popen(
                cmd,
                creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0,
            )
        time.sleep(1.0)
        return True

    def _find_existing_staging_gid(self, save_dir: str) -> str:
        clean_dir = str(save_dir or "").strip()
        if not clean_dir or "bangumi_staging" not in clean_dir.lower():
            return ""
        target_norm = os.path.normpath(clean_dir)
        for method, params in (("aria2.tellActive", []), ("aria2.tellWaiting", [0, 100])):
            try:
                resp = requests.post(
                    self.rpc_url,
                    json={"jsonrpc": "2.0", "id": "dedup", "method": method, "params": params},
                    timeout=1.5,
                )
                for item in resp.json().get("result") or []:
                    item_dir = str(item.get("dir") or "").strip()
                    if item_dir and os.path.normpath(item_dir) == target_norm and item.get("gid"):
                        return str(item["gid"])
            except Exception as exc:
                logger.debug("Staging dir dedup query %s failed: %s", method, exc)
        return ""

    def add_uri(self, magnet: str, save_dir: str, title: str = "") -> dict[str, Any]:
        del title
        self.ensure_daemon()
        existing_gid = self._find_existing_staging_gid(save_dir)
        if existing_gid:
            return {"success": True, "gid": existing_gid, "dir": save_dir, "deduped": True}
        params: list[Any] = [[magnet]]
        options: dict[str, Any] = {}
        if save_dir:
            os.makedirs(save_dir, exist_ok=True)
            options["dir"] = save_dir
        if options:
            params.append(options)

        payload = {"jsonrpc": "2.0", "id": "add", "method": "aria2.addUri", "params": params}
        try:
            r = requests.post(self.rpc_url, json=payload, timeout=5)
            data = r.json()
            if "result" in data:
                return {"success": True, "gid": data["result"], "dir": save_dir}
            return {"success": False, "error": str(data.get("error", "未知错误"))}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def add_torrent_or_uri(
        self,
        magnet: str,
        save_dir: str,
        title: str = "",
        *,
        torrent_url: str = "",
        code: str = "",
        proxy: str = "",
    ) -> dict[str, Any]:
        self.ensure_daemon()
        existing_gid = self._find_existing_staging_gid(save_dir)
        if existing_gid:
            return {"success": True, "gid": existing_gid, "dir": save_dir, "deduped": True}
        clean_torrent_url = str(torrent_url or "").strip()
        if clean_torrent_url:
            try:
                proxies = {"http": proxy, "https": proxy} if proxy else None
                headers = {"User-Agent": "Mozilla/5.0"}
                resp = requests.get(clean_torrent_url, headers=headers, proxies=proxies, timeout=8)
                if resp.status_code == 200 and len(resp.content) > 500:
                    self.torrents_dir.mkdir(parents=True, exist_ok=True)
                    safe_tag = re.sub(r"[^A-Za-z0-9_-]", "_", code or title or "torrent")[:32]
                    tpath = self.torrents_dir / f"{safe_tag}_{int(time.time())}.torrent"
                    tpath.write_bytes(resp.content)

                    options: dict[str, Any] = {}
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
                    r = requests.post(self.rpc_url, json=payload, timeout=5)
                    data = r.json()
                    if "result" in data:
                        return {"success": True, "gid": data["result"], "dir": save_dir, "via": "torrent"}
            except Exception as exc:
                logger.debug("Direct .torrent fetch/push failed, falling back to magnet addUri: %s", exc)
        return self.add_uri(magnet=magnet, save_dir=save_dir, title=title)

    def get_tasks(self) -> dict[str, Any]:
        self.ensure_daemon()
        try:
            r_active = requests.post(self.rpc_url, json={"jsonrpc": "2.0", "id": "1", "method": "aria2.tellActive"}, timeout=2).json().get("result", [])
            r_waiting = requests.post(self.rpc_url, json={"jsonrpc": "2.0", "id": "2", "method": "aria2.tellWaiting", "params": [0, 50]}, timeout=2).json().get("result", [])
            r_stopped = requests.post(self.rpc_url, json={"jsonrpc": "2.0", "id": "3", "method": "aria2.tellStopped", "params": [0, 20]}, timeout=2).json().get("result", [])
            r_stat = requests.post(self.rpc_url, json={"jsonrpc": "2.0", "id": "4", "method": "aria2.getGlobalStat"}, timeout=2).json().get("result", {})

            def _parse_item(item: dict[str, Any]) -> dict[str, Any]:
                total_len = int(item.get("totalLength", 0))
                completed_len = int(item.get("completedLength", 0))
                speed = int(item.get("downloadSpeed", 0))
                upload_speed = int(item.get("uploadSpeed", 0))
                name = "正在获取元数据..."
                bt_info = item.get("bittorrent", {})
                if bt_info.get("info", {}).get("name"):
                    name = bt_info["info"]["name"]
                elif item.get("files") and item["files"][0].get("path"):
                    name = os.path.basename(item["files"][0]["path"])
                percent = round((completed_len / total_len) * 100, 1) if total_len > 0 else 0.0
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
                "active": [_parse_item(x) for x in r_active],
                "waiting": [_parse_item(x) for x in r_waiting],
                "stopped": [_parse_item(x) for x in r_stopped],
            }
        except Exception as exc:
            return {"success": False, "error": str(exc), "active": [], "waiting": [], "stopped": []}

    def task_action(self, action: str, gid: str) -> dict[str, Any]:
        self.ensure_daemon()
        if action == "purge":
            try:
                r = requests.post(self.rpc_url, json={"jsonrpc": "2.0", "id": "purge", "method": "aria2.purgeDownloadResult"}, timeout=3)
                return {"success": True, "data": r.json()}
            except Exception as exc:
                return {"success": False, "error": str(exc)}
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
            r = requests.post(self.rpc_url, json={"jsonrpc": "2.0", "id": "act", "method": method, "params": [gid]}, timeout=3)
            return {"success": True, "data": r.json()}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

"""qBittorrent WebUI HTTP client for querying live tasks and pushing magnets."""

from __future__ import annotations

import logging
import time
from typing import Any

import requests

from spatial_album.acquire.aria2_client import format_bytes, format_speed

logger = logging.getLogger("spatial_album.acquire.qb")


def fetch_qb_tasks(qb_cfg: dict[str, Any], *, exclude_jav: bool = False) -> dict[str, Any]:
    """Query qBittorrent WebUI `/api/v2/torrents/info` and normalize statuses."""
    host = str(qb_cfg.get("host") or "").strip().rstrip("/")
    if not host:
        return {"success": True, "tasks": []}
    username = str(qb_cfg.get("username") or "admin")
    password = str(qb_cfg.get("password") or "adminadmin")

    try:
        sess = requests.Session()
        sess.trust_env = False
        sess.post(f"{host}/api/v2/auth/login", data={"username": username, "password": password}, timeout=2.5)
        r = sess.get(f"{host}/api/v2/torrents/info", timeout=2.5)
        if r.status_code != 200:
            return {"success": True, "tasks": []}
        raw_list = r.json()
        if not isinstance(raw_list, list):
            return {"success": True, "tasks": []}

        tasks: list[dict[str, Any]] = []
        for t in raw_list:
            cat = str(t.get("category") or "")
            if exclude_jav and cat.lower() == "jav":
                continue
            state = str(t.get("state") or "").lower()
            prog = round(float(t.get("progress") or 0.0) * 100.0, 1)
            if prog >= 100.0 or state in ("uploading", "stalledup", "queuedup", "forcedup", "pausedup", "stoppedup"):
                st = "complete"
                prog = 100.0
            elif "paused" in state or "stopped" in state:
                st = "paused"
            elif "error" in state or "missing" in state:
                st = "error"
            else:
                st = "active"
            dlspeed = int(t.get("dlspeed") or 0)
            completed = int(t.get("completed") or 0)
            total_sz = int(t.get("size") or t.get("total_size") or 0)
            tasks.append({
                "hash": str(t.get("hash") or "").upper(),
                "name": str(t.get("name") or ""),
                "status": st,
                "progress": prog,
                "speed_str": format_speed(dlspeed),
                "size_done": format_bytes(completed),
                "size_total": format_bytes(total_sz),
                "dir": str(t.get("save_path") or ""),
                "category": cat,
            })
        return {"success": True, "tasks": tasks}
    except Exception as exc:
        logger.debug("qBittorrent task query failed (%s): %s", host, exc)
        return {"success": True, "tasks": []}


def push_to_qbittorrent(
    magnets: list[str],
    *,
    host: str = "http://127.0.0.1:8080",
    username: str = "admin",
    password: str = "adminadmin",
    category: str = "Movie",
    savepath: str = "",
) -> bool:
    """Authenticate against qBittorrent WebUI and add magnet/torrent URLs."""
    session = requests.Session()
    session.trust_env = False
    base_url = host.strip().rstrip("/")
    if not base_url:
        return False
    try:
        resp = session.post(f"{base_url}/api/v2/auth/login", data={"username": username, "password": password}, timeout=6)
        if resp.status_code != 200 or "Ok." not in resp.text:
            logger.warning("qBittorrent login failed (%s): HTTP %s", base_url, resp.status_code)
            return False

        data: dict[str, Any] = {"urls": "\n".join(magnets), "category": category}
        if savepath:
            data["savepath"] = savepath
        add_resp = session.post(f"{base_url}/api/v2/torrents/add", data=data, timeout=10)
        if add_resp.status_code != 200:
            logger.warning("qBittorrent add failed (%s): HTTP %s %s", base_url, add_resp.status_code, add_resp.text)
            return False

        time.sleep(0.2)
        return True
    except Exception as exc:
        logger.warning("qBittorrent push error (%s): %s", base_url, exc)
        return False

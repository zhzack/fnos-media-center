"""qBittorrent WebUI HTTP client for querying live tasks, sequential pushing, and lifecycle actions."""

from __future__ import annotations

import logging
import time
from typing import Any

import requests

from spatial_album.acquire.aria2_client import format_bytes, format_speed

logger = logging.getLogger("spatial_album.acquire.qb")


def _qb_session(
    host: str,
    username: str,
    password: str,
    *,
    timeout: float = 4.0,
) -> tuple[requests.Session | None, str, str]:
    """Authenticate with qBittorrent WebUI and return `(session, normalized_host, error_msg)`."""
    base_url = str(host or "").strip().rstrip("/")
    if not base_url:
        return None, "", "未配置 qBittorrent WebUI 地址"
    sess = requests.Session()
    sess.trust_env = False
    if hasattr(sess, "headers"):
        sess.headers.update({"Referer": base_url, "Origin": base_url})
    try:
        resp = sess.post(
            f"{base_url}/api/v2/auth/login",
            data={"username": username or "admin", "password": password or ""},
            timeout=timeout,
        )
        ok_login = (resp.status_code == 204) or (resp.status_code == 200 and "Ok." in resp.text)
        if not ok_login:
            return None, base_url, f"qBittorrent 登录失败 (HTTP {resp.status_code})"
        return sess, base_url, ""
    except Exception as exc:
        return None, base_url, f"无法连接 qBittorrent ({base_url}): {exc}"


def test_qb_connection(qb_cfg: dict[str, Any]) -> tuple[bool, int, str]:
    """Test qBittorrent WebUI authentication and return `(ok, latency_ms, msg)`."""
    start = time.time()
    sess, base_url, err = _qb_session(
        str(qb_cfg.get("host") or ""),
        str(qb_cfg.get("username") or "admin"),
        str(qb_cfg.get("password") or ""),
        timeout=5.0,
    )
    elapsed = int((time.time() - start) * 1000)
    if sess is None:
        return False, elapsed, err
    try:
        v_resp = sess.get(f"{base_url}/api/v2/app/version", timeout=3.0)
        elapsed = int((time.time() - start) * 1000)
        if v_resp.status_code == 200:
            return True, elapsed, f"连接成功 (qBittorrent {v_resp.text.strip()})"
        return True, elapsed, "登录成功"
    except Exception as exc:
        return False, elapsed, f"查询版本失败: {exc}"


def fetch_qb_tasks(qb_cfg: dict[str, Any], *, exclude_jav: bool = False) -> dict[str, Any]:
    """Query qBittorrent WebUI `/api/v2/torrents/info` and normalize statuses."""
    host = str(qb_cfg.get("host") or "").strip().rstrip("/")
    if not host:
        return {"success": True, "connected": False, "global_speed": "0 B/s", "global_upload_speed": "0 B/s", "tasks": []}
    username = str(qb_cfg.get("username") or "admin")
    password = str(qb_cfg.get("password") or "adminadmin")

    sess, base_url, err = _qb_session(host, username, password, timeout=2.5)
    if sess is None:
        return {
            "success": True,
            "connected": False,
            "global_speed": "0 B/s",
            "global_upload_speed": "0 B/s",
            "tasks": [],
            "error": err,
        }
    try:
        r = sess.get(f"{base_url}/api/v2/torrents/info", timeout=3.0)
        if r.status_code != 200:
            return {"success": True, "connected": False, "global_speed": "0 B/s", "global_upload_speed": "0 B/s", "tasks": []}
        raw_list = r.json()
        if not isinstance(raw_list, list):
            return {"success": True, "connected": True, "global_speed": "0 B/s", "global_upload_speed": "0 B/s", "tasks": []}

        tasks: list[dict[str, Any]] = []
        total_dl = 0
        total_up = 0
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
            elif state in ("queueddl", "allocating", "checkingdl", "checkingresumedata"):
                st = "waiting"
            else:
                st = "active"
            dlspeed = int(t.get("dlspeed") or 0)
            upspeed = int(t.get("upspeed") or 0)
            total_dl += dlspeed
            total_up += upspeed
            completed = int(t.get("completed") or 0)
            total_sz = int(t.get("size") or t.get("total_size") or 0)
            tasks.append({
                "hash": str(t.get("hash") or "").upper(),
                "name": str(t.get("name") or ""),
                "status": st,
                "state_raw": state,
                "progress": prog,
                "dlspeed": dlspeed,
                "upspeed": upspeed,
                "speed_str": format_speed(dlspeed),
                "upload_speed_str": format_speed(upspeed),
                "seeds": int(t.get("num_seeds") or 0),
                "leechs": int(t.get("num_leechs") or 0),
                "size_done": format_bytes(completed),
                "size_total": format_bytes(total_sz),
                "dir": str(t.get("save_path") or ""),
                "content_path": str(t.get("content_path") or ""),
                "category": cat,
                "sequential": bool(t.get("seq_dl")),
                "first_last": bool(t.get("f_l_piece_prio")),
                "client": "qb",
            })
        return {
            "success": True,
            "connected": True,
            "global_speed": format_speed(total_dl),
            "global_upload_speed": format_speed(total_up),
            "tasks": tasks,
        }
    except Exception as exc:
        logger.debug("qBittorrent task query failed (%s): %s", host, exc)
        return {"success": True, "connected": False, "global_speed": "0 B/s", "global_upload_speed": "0 B/s", "tasks": [], "error": str(exc)}


def push_to_qbittorrent(
    magnets: list[str],
    *,
    host: str = "http://127.0.0.1:8080",
    username: str = "admin",
    password: str = "adminadmin",
    category: str = "Movie",
    savepath: str = "",
    sequential: bool = True,
    first_last_prio: bool = True,
    tags: str = "",
    torrent_url: str = "",
    proxy: str = "",
) -> bool:
    """Authenticate against qBittorrent WebUI and add magnet/torrent URLs with sequential playback flags."""
    session, base_url, err = _qb_session(host, username, password, timeout=6.0)
    if session is None:
        logger.warning("%s", err)
        return False

    try:
        data: dict[str, Any] = {
            "category": category,
            "sequentialDownload": "true" if sequential else "false",
            "firstLastPiecePrio": "true" if first_last_prio else "false",
        }
        if savepath:
            data["savepath"] = savepath
        if tags:
            data["tags"] = tags

        clean_turl = str(torrent_url or "").strip()
        if clean_turl:
            try:
                proxies = {"http": proxy, "https": proxy} if proxy else None
                tresp = requests.get(clean_turl, headers={"User-Agent": "Mozilla/5.0"}, proxies=proxies, timeout=8)
                if tresp.status_code == 200 and len(tresp.content) > 400:
                    add_file_resp = session.post(
                        f"{base_url}/api/v2/torrents/add",
                        data=data,
                        files={"torrents": ("release.torrent", tresp.content, "application/x-bittorrent")},
                        timeout=10,
                    )
                    if add_file_resp.status_code in (200, 204) and "Fails." not in add_file_resp.text:
                        time.sleep(0.2)
                        return True
            except Exception as exc:
                logger.debug("qB direct .torrent upload failed, falling back to magnet/urls: %s", exc)

        urls_payload = [m for m in magnets if str(m or "").strip()] or ([clean_turl] if clean_turl else [])
        if not urls_payload:
            return False
        data["urls"] = "\n".join(urls_payload)
        add_resp = session.post(f"{base_url}/api/v2/torrents/add", data=data, timeout=10)
        if add_resp.status_code not in (200, 204) or "Fails." in add_resp.text:
            logger.warning("qBittorrent add failed (%s): HTTP %s %s", base_url, add_resp.status_code, add_resp.text)
            return False

        time.sleep(0.2)
        return True
    except Exception as exc:
        logger.warning("qBittorrent push error (%s): %s", base_url, exc)
        return False


def qb_task_action(
    qb_cfg: dict[str, Any],
    action: str,
    torrent_hash: str,
    *,
    delete_files: bool = False,
) -> dict[str, Any]:
    """Execute pause/resume/remove/sequential toggle on a qBittorrent torrent (v4 & v5 compatible)."""
    clean_hash = str(torrent_hash or "").strip().lower()
    if not clean_hash:
        return {"success": False, "error": "缺少种子 hash"}
    sess, base_url, err = _qb_session(
        str(qb_cfg.get("host") or ""),
        str(qb_cfg.get("username") or "admin"),
        str(qb_cfg.get("password") or ""),
        timeout=5.0,
    )
    if sess is None:
        return {"success": False, "error": err}

    act = str(action or "").strip().lower()
    endpoints: list[tuple[str, dict[str, Any]]]
    if act == "pause":
        endpoints = [("stop", {"hashes": clean_hash}), ("pause", {"hashes": clean_hash})]
    elif act in ("resume", "unpause", "start"):
        endpoints = [("start", {"hashes": clean_hash}), ("resume", {"hashes": clean_hash})]
    elif act in ("remove", "remove_with_files"):
        df = "true" if (delete_files or act == "remove_with_files") else "false"
        endpoints = [("delete", {"hashes": clean_hash, "deleteFiles": df})]
    elif act == "toggle_sequential":
        endpoints = [("toggleSequentialDownload", {"hashes": clean_hash})]
    elif act == "toggle_first_last":
        endpoints = [("toggleFirstLastPiecePrio", {"hashes": clean_hash})]
    else:
        return {"success": False, "error": f"不支持的 qBittorrent 操作: {action}"}

    try:
        last_status = 0
        for ep, payload in endpoints:
            resp = sess.post(f"{base_url}/api/v2/torrents/{ep}", data=payload, timeout=5)
            last_status = resp.status_code
            if resp.status_code == 200:
                return {"success": True, "action": act, "hash": clean_hash}
            if resp.status_code != 404:
                return {"success": False, "error": f"qB 操作失败 (HTTP {resp.status_code}): {resp.text[:120]}"}
        return {"success": False, "error": f"qB 接口返回 HTTP {last_status}"}
    except Exception as exc:
        return {"success": False, "error": f"qB 操作异常: {exc}"}

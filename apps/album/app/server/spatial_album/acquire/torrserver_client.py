"""TorrServer MatriX HTTP API adapter for sequential torrent streaming and on-demand cache management."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any

import requests

logger = logging.getLogger("spatial_album.acquire.torrserver")

VIDEO_STREAM_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".ts", ".m2ts", ".flv"}
_VALID_HASH_RE = re.compile(r"^([A-Fa-f0-9]{40}|[A-Za-z2-7]{32})$")
_BTIH_RE = re.compile(r"btih:([A-Fa-f0-9]{40}|[A-Za-z2-7]{32})", re.IGNORECASE)
_TRANSCODE_HINT_RE = re.compile(r"(10-?bit|hi10|hevc|x265|h\.?265)", re.IGNORECASE)


def _new_local_session() -> requests.Session:
    sess = requests.Session()
    sess.trust_env = False
    return sess


def _host_base(cfg: dict[str, Any] | None) -> str:
    raw = str((cfg or {}).get("host") or "http://127.0.0.1:8095").strip().rstrip("/")
    return raw or "http://127.0.0.1:8095"


def validate_info_hash(raw: str) -> str:
    """Strictly validate an info_hash (40-char hex or 32-char base32) to prevent SSRF."""
    clean = str(raw or "").strip()
    m = _VALID_HASH_RE.match(clean)
    if not m:
        raise ValueError("非法的种子 info_hash 格式")
    return m.group(1).lower()


def extract_hash_from_magnet(magnet: str) -> str:
    m = _BTIH_RE.search(str(magnet or ""))
    return m.group(1).lower() if m else ""


def _needs_transcode_hint(name: str) -> bool:
    ext = os.path.splitext(name.lower())[1]
    if ext in {".mkv", ".avi", ".ts", ".m2ts", ".flv"}:
        return True
    return bool(_TRANSCODE_HINT_RE.search(name))


def _normalize_files(raw_stats: list[Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_stats or [], start=1):
        if not isinstance(entry, dict):
            continue
        fid = int(entry.get("id") or idx)
        fpath = str(entry.get("path") or "").replace("\\", "/")
        fname = fpath.rsplit("/", 1)[-1] if "/" in fpath else fpath
        length = int(entry.get("length") or 0)
        ext = os.path.splitext(fname.lower())[1]
        is_video = ext in VIDEO_STREAM_EXTS
        out.append({
            "id": fid,
            "path": fpath,
            "name": fname or f"file_{fid}",
            "length": length,
            "is_video": is_video,
            "suggested_transcode": _needs_transcode_hint(fname) if is_video else False,
        })
    return out


def _extract_file_stats(payload: dict[str, Any]) -> list[Any]:
    stats = payload.get("file_stats")
    if isinstance(stats, list) and stats:
        return stats
    raw_data = payload.get("data")
    if isinstance(raw_data, str) and raw_data.strip().startswith("{"):
        try:
            parsed = json.loads(raw_data)
            files = ((parsed.get("TorrServer") or {}).get("Files") or [])
            if isinstance(files, list):
                return files
        except Exception as exc:
            logger.debug("Parse TorrServer embedded Files JSON failed: %s", exc)
            return []
    return []


def test_torrserver_connection(cfg: dict[str, Any] | None) -> tuple[bool, int, str]:
    """Probe TorrServer `/echo` health endpoint without proxy."""
    host = _host_base(cfg)
    t0 = time.time()
    try:
        r = _new_local_session().get(f"{host}/echo", timeout=5)
        ms = int((time.time() - t0) * 1000)
        ver = (r.text or "").strip()
        if r.status_code == 200 and ver:
            return True, ms, f"TorrServer {ver}"
        return False, ms, f"HTTP {r.status_code}"
    except Exception as exc:
        return False, 0, f"无法连接 TorrServer ({host}): {exc}"


def list_torrserver_torrents(cfg: dict[str, Any] | None) -> dict[str, Any]:
    host = _host_base(cfg)
    ok, _ms, msg = test_torrserver_connection(cfg)
    if not ok:
        return {"connected": False, "host": host, "version": "", "error": msg, "torrents": []}
    try:
        r = _new_local_session().post(f"{host}/torrents", json={"action": "list"}, timeout=6)
        raw = r.json() if r.status_code == 200 else []
        items = raw if isinstance(raw, list) else []
        return {"connected": True, "host": host, "version": msg, "torrents": items}
    except Exception as exc:
        return {"connected": False, "host": host, "version": msg, "error": str(exc), "torrents": []}


def get_torrserver_info(cfg: dict[str, Any] | None, info_hash: str) -> dict[str, Any]:
    valid_hash = validate_info_hash(info_hash)
    host = _host_base(cfg)
    r = _new_local_session().post(f"{host}/torrents", json={"action": "get", "hash": valid_hash}, timeout=8)
    if r.status_code != 200:
        raise RuntimeError(f"TorrServer 获取种子信息失败 (HTTP {r.status_code})")
    data = r.json() if r.content else {}
    if not isinstance(data, dict):
        data = {}
    files = _normalize_files(_extract_file_stats(data))
    videos = [f for f in files if f["is_video"]]
    default_file = max(videos or files, key=lambda f: f["length"])["id"] if files else 1
    return {
        "success": True,
        "hash": str(data.get("hash") or valid_hash).lower(),
        "title": str(data.get("title") or data.get("name") or ""),
        "ready": bool(files),
        "stat": int(data.get("stat") or 0),
        "stat_string": str(data.get("stat_string") or ""),
        "active_peers": int(data.get("active_peers") or 0),
        "total_peers": int(data.get("total_peers") or 0),
        "download_speed": float(data.get("download_speed") or 0.0),
        "loaded_size": int(data.get("loaded_size") or 0),
        "torrent_size": int(data.get("torrent_size") or 0),
        "default_file_index": default_file,
        "files": files,
    }


def prepare_torrserver_stream(
    cfg: dict[str, Any] | None,
    *,
    magnet: str = "",
    torrent_url: str = "",
    title: str = "",
    poster: str = "",
    proxy: str = "",
    wait_seconds: float = 3.5,
) -> dict[str, Any]:
    """Register magnet or `.torrent` into TorrServer (ephemeral) and poll briefly for file list."""
    if not (cfg or {}).get("enabled", True):
        raise RuntimeError("TorrServer 边下边播服务未启用")
    host = _host_base(cfg)
    sess = _new_local_session()
    info_hash = extract_hash_from_magnet(magnet)

    # Prefer uploading pre-fetched .torrent when available for instant file list without DHT delay
    uploaded_hash = ""
    if torrent_url and torrent_url.startswith(("http://", "https://")):
        try:
            proxies = {"http": proxy, "https": proxy} if proxy else None
            dl = requests.get(torrent_url, proxies=proxies, timeout=8, headers={"User-Agent": "Mozilla/5.0"})
            if dl.status_code == 200 and dl.content and dl.content[:1] == b"d":
                up = sess.post(
                    f"{host}/torrent/upload",
                    files={"file": ("item.torrent", dl.content, "application/x-bittorrent")},
                    data={"save": "false", "title": title, "poster": poster},
                    timeout=10,
                )
                if up.status_code == 200 and up.content:
                    up_data = up.json() if up.text.strip().startswith("{") else {}
                    uploaded_hash = str(up_data.get("hash") or "").strip().lower()
        except Exception as exc:
            logger.debug("Torrent pre-fetch/upload to TorrServer skipped: %s", exc)
            uploaded_hash = ""

    if uploaded_hash:
        info_hash = uploaded_hash
    elif magnet:
        r = sess.post(
            f"{host}/torrents",
            json={"action": "add", "link": magnet, "title": title, "poster": poster, "save_to_db": False},
            timeout=10,
        )
        if r.status_code != 200:
            raise RuntimeError(f"TorrServer 添加磁力失败 (HTTP {r.status_code})")
        added = r.json() if r.content and r.text.strip().startswith("{") else {}
        info_hash = str(added.get("hash") or info_hash).strip().lower()
    else:
        raise ValueError("缺少有效的磁力链接或种子地址")

    valid_hash = validate_info_hash(info_hash)
    deadline = time.time() + max(0.5, float(wait_seconds))
    info = get_torrserver_info(cfg, valid_hash)
    while not info["ready"] and time.time() < deadline:
        time.sleep(0.5)
        try:
            info = get_torrserver_info(cfg, valid_hash)
        except Exception as exc:
            logger.debug("TorrServer poll failed for %s: %s", valid_hash, exc)
            break
    return info


def drop_torrserver_torrent(cfg: dict[str, Any] | None, info_hash: str) -> dict[str, Any]:
    """Drop in-memory cache and remove ephemeral torrent entry from TorrServer."""
    valid_hash = validate_info_hash(info_hash)
    host = _host_base(cfg)
    sess = _new_local_session()
    for action in ("drop", "rem"):
        try:
            sess.post(f"{host}/torrents", json={"action": action, "hash": valid_hash}, timeout=5)
        except Exception as exc:
            logger.debug("TorrServer %s failed for %s: %s", action, valid_hash, exc)
    return {"success": True, "hash": valid_hash}


def build_torrserver_stream_url(cfg: dict[str, Any] | None, info_hash: str, file_index: int = 1) -> str:
    valid_hash = validate_info_hash(info_hash)
    idx = max(1, int(file_index or 1))
    return f"{_host_base(cfg)}/stream?link={valid_hash}&index={idx}&play"

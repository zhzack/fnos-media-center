"""Bridge between AutoBangumi and built-in AcquirePort (with external HTTP fallback)."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
import uuid

import httpx

from spatial_album.acquire.contract import is_inproc_hub_url

logger = logging.getLogger("spatial_album.autobangumi")


def fetch_live_downloader_tasks(acquire_port: Any, hub_base_url: str) -> list[dict[str, Any]]:
    """Fetch active/waiting/paused tasks from built-in AcquirePort or external HTTP hub."""
    out: list[dict[str, Any]] = []
    if acquire_port is not None and is_inproc_hub_url(hub_base_url):
        try:
            aria = acquire_port.get_aria2_tasks()
            for bucket in ("active", "waiting", "stopped"):
                for t in aria.get(bucket) or []:
                    if isinstance(t, dict):
                        out.append({**t, "_client": "aria2", "_bucket": bucket})
        except Exception as exc:
            logger.debug("In-proc aria2 task fetch failed: %s", exc)
        try:
            qb = acquire_port.get_qb_tasks(exclude_jav=False)
            for t in qb.get("tasks") or []:
                if isinstance(t, dict):
                    out.append({**t, "_client": "qb"})
        except Exception as exc:
            logger.debug("In-proc qB task fetch failed: %s", exc)
        return out

    base = str(hub_base_url or "").strip().rstrip("/")
    if not base:
        return []
    try:
        with httpx.Client(timeout=2.5) as cli:
            try:
                r = cli.get(f"{base}/api/tasks")
                if r.status_code == 200:
                    data = r.json()
                    for bucket in ("active", "waiting", "stopped"):
                        for t in data.get(bucket) or []:
                            if isinstance(t, dict):
                                out.append({**t, "_client": "aria2", "_bucket": bucket})
            except Exception as exc:
                logger.debug("External hub /api/tasks failed: %s", exc)
            try:
                rq = cli.get(f"{base}/api/qb_tasks")
                if rq.status_code == 200:
                    for t in (rq.json() or {}).get("tasks") or []:
                        if isinstance(t, dict):
                            out.append({**t, "_client": "qb"})
            except Exception as exc:
                logger.debug("External hub /api/qb_tasks failed: %s", exc)
    except Exception as exc:
        logger.debug("External hub client creation failed: %s", exc)
    return out


def push_inproc_downloader(
    acquire_port: Any,
    *,
    downloader: str,
    raw_title: str,
    magnet: str,
    torrent_url: str,
    info_hash: str,
    staging_dir: Path,
) -> tuple[bool, str, str]:
    """Push a bangumi episode directly through built-in AcquirePort without HTTP loopback."""
    if downloader == "qb":
        target_uri = magnet or torrent_url
        data = acquire_port.qb_push(
            {
                "magnets": [target_uri] if target_uri else [],
                "torrent_url": torrent_url,
                "category": "Bangumi",
                "savepath": str(staging_dir),
                "sequential": True,
                "tags": "autobangumi",
            },
            exclude_jav=True,
        )
        if data.get("success"):
            return True, info_hash or f"qb_{uuid.uuid4().hex[:8]}", ""
        return False, "", str(data.get("error") or "qB 推送失败")

    data = acquire_port.download(
        {
            "magnet": magnet,
            "torrent_url": torrent_url,
            "title": raw_title,
            "dir": str(staging_dir),
            "type": "anime",
            "hash": info_hash,
            "record_history": True,
        },
        exclude_jav=True,
    )
    if data.get("success") and data.get("gid"):
        return True, str(data["gid"]), ""
    return False, "", str(data.get("error") or "Aria2 推送失败")


def cleanup_completed_qb_task(acquire_port: Any, info_hash: str) -> None:
    """Remove completed qB torrent entry after moving its file so qB does not show missing-files errors."""
    clean_hash = str(info_hash or "").strip()
    if acquire_port is None or not clean_hash:
        return
    try:
        if hasattr(acquire_port, "qb_task_action"):
            acquire_port.qb_task_action("remove", clean_hash, delete_files=False)
    except Exception as exc:
        logger.debug("Cleanup qB task %s failed: %s", clean_hash, exc)

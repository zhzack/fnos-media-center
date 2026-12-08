"""Movie download task records and external download hub HTTP helpers."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import re
import sqlite3
from typing import Any

from media_core.codes import parse_jav_code
from media_core.titles import strip_ad_prefix
from spatial_album.acquire.contract import is_inproc_hub_url
from spatial_album.cinema.parsing import _utc_now

logger = logging.getLogger("spatial_album.movies")

_SERIES_EP_RE = re.compile(r"(?:S\d{1,2}E\d{1,3}|EP\d{1,3}|第\s*\d+\s*[集话]| - \d{2,3}(?:\s|\[|\())", re.IGNORECASE)
_VALID_DL_CATS = {"movie", "series", "anime", "jav"}


def _norm_dir(path_str: str) -> str:
    clean = str(path_str or "").strip().replace("\\", "/").rstrip("/")
    return clean.lower() if os.name == "nt" else clean


def _match_library(libs: list[dict[str, Any]], save_dir: str) -> tuple[str, str]:
    norm_s = _norm_dir(save_dir)
    if not norm_s:
        return "", ""
    best_len = -1
    best_id, best_cat = "", ""
    for lib in libs:
        root_norm = _norm_dir(str(lib.get("root_path") or ""))
        if not root_norm:
            continue
        if norm_s == root_norm or norm_s.startswith(f"{root_norm}/"):
            if len(root_norm) > best_len:
                best_len = len(root_norm)
                best_id = str(lib.get("library_id") or "")
                best_cat = str(lib.get("category") or "").strip().lower()
    return best_id, best_cat


def _infer_download_category_and_lib(
    libs: list[dict[str, Any]],
    t_name: str,
    save_dir: str,
    explicit_cat: str,
) -> tuple[str, str]:
    lib_id, lib_cat = _match_library(libs, save_dir)
    exp = str(explicit_cat or "").strip().lower()
    low_dir = save_dir.lower()
    if exp in _VALID_DL_CATS:
        return exp, lib_id
    if "bangumi_staging" in low_dir:
        return "anime", lib_id
    if lib_cat in _VALID_DL_CATS:
        return lib_cat, lib_id
    if "jav" in low_dir or parse_jav_code(t_name):
        return "jav", lib_id
    if _SERIES_EP_RE.search(t_name):
        return ("anime" if t_name.lstrip().startswith("[") else "series"), lib_id
    return "movie", lib_id


def upsert_movie_download(store: Any, payload: dict[str, Any]) -> dict[str, Any]:
    title = str(payload.get("title") or "").strip() or "未知下载任务"
    dl_id = str(payload.get("id") or payload.get("gid") or hashlib.sha1(title.encode("utf-8")).hexdigest()[:12])
    now = _utc_now()
    item = {
        "id": dl_id,
        "title": title,
        "original_title": str(payload.get("original_title") or ""),
        "poster_url": str(payload.get("poster_url") or ""),
        "year": str(payload.get("year") or ""),
        "media_type": str(payload.get("media_type") or "movie"),
        "category": str(payload.get("category") or "movie"),
        "gid": str(payload.get("gid") or ""),
        "info_hash": str(payload.get("info_hash") or "").upper(),
        "save_dir": str(payload.get("save_dir") or ""),
        "client": str(payload.get("client") or "aria2"),
        "status": str(payload.get("status") or "downloading"),
        "progress": float(payload.get("progress") or 0.0),
        "speed_str": str(payload.get("speed_str") or "准备中"),
        "size_done": str(payload.get("size_done") or "0 B"),
        "size_total": str(payload.get("size_total") or ""),
        "started_at": str(payload.get("started_at") or now),
        "updated_at": now,
    }
    with store._lock:
        items = store._read_json_list(store.downloads_file)
        items = [x for x in items if str(x.get("id") or "") != dl_id and (not item["gid"] or str(x.get("gid") or "") != item["gid"])]
        items.insert(0, item)
        store._write_json_list(store.downloads_file, items[:40])
    return item

def list_movie_downloads(store: Any, *, exclude_jav: bool = False, hub_base_url: str = "") -> list[dict[str, Any]]:
    libs = store.list_libraries(exclude_jav=False)
    with store._lock:
        items = store._read_json_list(store.downloads_file)
    for dl in items:
        if not dl.get("library_id") and dl.get("save_dir"):
            lib_id, _ = _match_library(libs, str(dl.get("save_dir") or ""))
            if lib_id:
                dl["library_id"] = lib_id
    if exclude_jav:
        items = [x for x in items if str(x.get("category") or "").lower() != "jav"]

    live_tasks: list[dict[str, Any]] = []
    base = str(hub_base_url or "").strip().rstrip("/")
    acquire_port = getattr(store, "_acquire_port", None)
    if acquire_port is not None and is_inproc_hub_url(hub_base_url):
        try:
            aria = acquire_port.get_aria2_tasks()
            for bucket in ("active", "waiting", "stopped"):
                for t in aria.get(bucket) or []:
                    if isinstance(t, dict):
                        live_tasks.append({**t, "_client": "aria2", "_bucket": bucket})
        except Exception as exc:
            logger.debug("In-proc aria2 task fetch in list_movie_downloads failed: %s", exc)
        try:
            qb = acquire_port.get_qb_tasks(exclude_jav=exclude_jav)
            for t in qb.get("tasks") or []:
                if isinstance(t, dict):
                    live_tasks.append({**t, "_client": "qb", "_bucket": str(t.get("status") or "")})
        except Exception as exc:
            logger.debug("In-proc qB task fetch in list_movie_downloads failed: %s", exc)
    elif base:
        try:
            import httpx  # noqa: PLC0415

            with httpx.Client(timeout=1.8) as cli:
                try:
                    r = cli.get(f"{base}/api/tasks")
                    if r.status_code == 200:
                        data = r.json()
                        for bucket in ("active", "waiting", "stopped"):
                            for t in data.get(bucket) or []:
                                if isinstance(t, dict):
                                    live_tasks.append({**t, "_client": "aria2", "_bucket": bucket})
                except Exception as exc:
                    logger.debug("Ignored failure in list_movie_downloads: %s", exc)
                try:
                    rq = cli.get(f"{base}/api/qb_tasks")
                    if rq.status_code == 200:
                        qdata = rq.json()
                        for t in qdata.get("tasks") or []:
                            if isinstance(t, dict):
                                live_tasks.append({**t, "_client": "qb", "_bucket": str(t.get("status") or "")})
                except Exception as exc:
                    logger.debug("Ignored failure in list_movie_downloads: %s", exc)
        except Exception as exc:
            logger.debug("Ignored failure in list_movie_downloads: %s", exc)
    adopted: list[dict[str, Any]] = []
    if live_tasks:
        by_gid = {str(t.get("gid") or ""): t for t in live_tasks if t.get("gid")}
        by_hash = {str(t.get("hash") or "").upper(): t for t in live_tasks if t.get("hash")}
        matched_live_ids: set[int] = set()
        changed = False
        for dl in items:
            matched = by_gid.get(str(dl.get("gid") or ""))
            if not matched and dl.get("info_hash"):
                matched = by_hash.get(str(dl["info_hash"]).upper())
            if not matched and dl.get("title"):
                low_t = str(dl["title"]).lower()
                matched = next(
                    (
                        t
                        for t in live_tasks
                        if low_t[:10] in str(t.get("name") or "").lower()
                        or str(t.get("name") or "").lower()[:10] in low_t
                    ),
                    None,
                )
            if matched:
                matched_live_ids.add(id(matched))
                st_raw = str(matched.get("status") or "").lower()
                new_status = (
                    "completed"
                    if st_raw == "complete"
                    else ("paused" if st_raw == "paused" else ("error" if st_raw == "error" else "downloading"))
                )
                prog = float(matched.get("progress") or dl.get("progress") or 0.0)
                if (
                    dl.get("progress") != prog
                    or dl.get("status") != new_status
                    or dl.get("speed_str") != matched.get("speed_str", "")
                ):
                    dl["progress"] = prog
                    dl["status"] = new_status
                    dl["speed_str"] = str(matched.get("speed_str") or dl.get("speed_str") or "")
                    dl["size_done"] = str(matched.get("size_done") or dl.get("size_done") or "")
                    dl["size_total"] = str(matched.get("size_total") or dl.get("size_total") or "")
                    dl["updated_at"] = _utc_now()
                    changed = True
        if changed:
            with store._lock:
                full = store._read_json_list(store.downloads_file)
                upd_map = {str(x.get("id")): x for x in items}
                store._write_json_list(store.downloads_file, [upd_map.get(str(x.get("id")), x) for x in full])

        # Auto-adopt active/waiting/paused external tasks started directly in acquire/8090 or qBittorrent
        deduped_adopted: dict[tuple[str, str], dict[str, Any]] = {}
        status_rank = {"downloading": 3, "paused": 2, "queued": 1}
        for t in live_tasks:
            if id(t) in matched_live_ids:
                continue
            st_raw = str(t.get("status") or "").lower()
            bucket = str(t.get("_bucket") or "").lower()
            if bucket == "stopped" or st_raw in ("complete", "completed", "removed", "error"):
                continue
            t_name = str(t.get("name") or "").strip()
            if not t_name:
                continue
            save_dir = str(t.get("save_path") or t.get("dir") or "").strip()
            inferred_cat, inferred_lib_id = _infer_download_category_and_lib(
                libs,
                t_name,
                save_dir,
                str(t.get("category") or ""),
            )
            if exclude_jav and inferred_cat == "jav":
                continue
            client_tag = str(t.get("_client") or "aria2")
            uid = str(t.get("gid") or t.get("hash") or hashlib.sha1(t_name.encode("utf-8")).hexdigest()[:10])
            dl_status = "paused" if st_raw == "paused" else ("queued" if bucket == "waiting" else "downloading")
            clean_title = strip_ad_prefix(t_name)
            entry = {
                "id": f"live_{client_tag}_{uid}",
                "title": clean_title,
                "original_title": t_name,
                "poster_url": "",
                "year": "",
                "media_type": inferred_cat if inferred_cat in ("anime", "series") else "movie",
                "category": inferred_cat,
                "library_id": inferred_lib_id,
                "gid": str(t.get("gid") or ""),
                "info_hash": str(t.get("hash") or "").upper(),
                "save_dir": save_dir,
                "client": client_tag,
                "status": dl_status,
                "progress": float(t.get("progress") or 0.0),
                "speed_str": str(t.get("speed_str") or ("排队等待中" if dl_status == "queued" else ("qB 下载中" if client_tag == "qb" else "下载中"))),
                "size_done": str(t.get("size_done") or "0 B"),
                "size_total": str(t.get("size_total") or ""),
                "auto_discovered": True,
            }
            dedup_key = (_norm_dir(save_dir), clean_title.lower())
            prev = deduped_adopted.get(dedup_key)
            if prev is None:
                deduped_adopted[dedup_key] = entry
            else:
                prev_key = (status_rank.get(prev["status"], 0), float(prev.get("progress") or 0.0))
                cur_key = (status_rank.get(dl_status, 0), float(entry.get("progress") or 0.0))
                if cur_key > prev_key:
                    deduped_adopted[dedup_key] = entry
        adopted.extend(deduped_adopted.values())
    return items + adopted

def remove_movie_download(store: Any, dl_id: str = "") -> list[dict[str, Any]]:
    with store._lock:
        if not dl_id:
            store._write_json_list(store.downloads_file, [])
            return []
        items = [x for x in store._read_json_list(store.downloads_file) if str(x.get("id") or "") != dl_id]
        store._write_json_list(store.downloads_file, items)
        return items

def serialize_race_row(store: Any, row: sqlite3.Row) -> dict[str, Any]:
    def _jload(raw: str, default: Any) -> Any:
        try:
            return json.loads(raw or "")
        except Exception:
            return default

    return {
        "race_id": str(row["race_id"]),
        "title": str(row["title"]),
        "original_title": str(row["original_title"] or ""),
        "poster_url": str(row["poster_url"] or ""),
        "year": str(row["year"] or ""),
        "media_type": str(row["media_type"] or "movie"),
        "category": str(row["category"] or "movie"),
        "target_movie_id": int(row["target_movie_id"]) if row["target_movie_id"] is not None else None,
        "replace_mode": str(row["replace_mode"] or "none"),
        "concurrency": int(row["concurrency"] or 2),
        "min_speed_kbps": float(row["min_speed_kbps"] or 150.0),
        "stall_timeout_sec": int(row["stall_timeout_sec"] or 90),
        "auto_cancel_others": bool(row["auto_cancel_others"]),
        "status": str(row["status"] or "racing"),
        "winner_gid": str(row["winner_gid"] or ""),
        "winner_path": str(row["winner_path"] or ""),
        "backup_dir": str(row["backup_dir"] or ""),
        "candidates": _jload(row["candidates_json"], []),
        "active_tasks": _jload(row["active_tasks_json"], []),
        "logs": _jload(row["logs_json"], []),
        "created_at": str(row["created_at"] or ""),
        "updated_at": str(row["updated_at"] or ""),
    }

def hub_push_candidate(
    hub_base_url: str,
    cand: dict[str, Any],
    save_dir: str,
    media_type: str = "movie",
    *,
    push_fn: Any = None,
    acquire_port: Any = None,
) -> tuple[bool, str, str]:
    if push_fn is not None:
        return push_fn(cand, save_dir)
    if acquire_port is not None and is_inproc_hub_url(hub_base_url):
        try:
            Path(save_dir).mkdir(parents=True, exist_ok=True)
            data = acquire_port.download({
                "magnet": str(cand.get("magnet") or ""),
                "torrent_url": str(cand.get("torrent_url") or ""),
                "title": str(cand.get("title") or ""),
                "dir": save_dir,
                "type": media_type or "movie",
                "size": str(cand.get("size") or ""),
                "seeders": int(cand.get("seeders") or 0),
                "resolution": str(cand.get("resolution") or ""),
                "source": str(cand.get("source") or ""),
                "hash": str(cand.get("hash") or ""),
                "tags": list(cand.get("tags") or []),
                "record_history": True,
            })
            if data.get("success") and data.get("gid"):
                return True, str(data["gid"]), ""
            return False, "", str(data.get("error") or "内置下载推送失败")
        except Exception as exc:
            return False, "", str(exc)
    base = str(hub_base_url or "").strip().rstrip("/")
    if not base:
        return False, "", "未配置 Media Hub 地址"
    try:
        import httpx  # noqa: PLC0415

        Path(save_dir).mkdir(parents=True, exist_ok=True)
        payload = {
            "magnet": str(cand.get("magnet") or ""),
            "torrent_url": str(cand.get("torrent_url") or ""),
            "title": str(cand.get("title") or ""),
            "dir": save_dir,
            "type": media_type or "movie",
            "size": str(cand.get("size") or ""),
            "seeders": int(cand.get("seeders") or 0),
            "resolution": str(cand.get("resolution") or ""),
            "source": str(cand.get("source") or ""),
            "hash": str(cand.get("hash") or ""),
            "tags": list(cand.get("tags") or []),
            "record_history": True,
        }
        with httpx.Client(timeout=10.0) as cli:
            r = cli.post(f"{base}/api/download", json=payload)
            data = r.json() if r.status_code == 200 else {}
        if data.get("success") and data.get("gid"):
            return True, str(data["gid"]), ""
        return False, "", str(data.get("error") or f"HTTP {r.status_code}")
    except Exception as exc:
        return False, "", str(exc)

def hub_cancel_gid(hub_base_url: str, gid: str, *, cancel_fn: Any = None, acquire_port: Any = None) -> None:
    if not gid:
        return
    if cancel_fn is not None:
        cancel_fn(gid)
        return
    if acquire_port is not None and is_inproc_hub_url(hub_base_url):
        for act in ("force_remove", "remove", "remove_result"):
            try:
                acquire_port.task_action(act, gid)
            except Exception as exc:
                logger.debug("In-proc hub_cancel_gid failed (%s %s): %s", act, gid, exc)
        return
    base = str(hub_base_url or "").strip().rstrip("/")
    if not base:
        return
    try:
        import httpx  # noqa: PLC0415

        with httpx.Client(timeout=4.0) as cli:
            for act in ("force_remove", "remove", "remove_result"):
                try:
                    cli.post(f"{base}/api/task_action", json={"action": act, "gid": gid})
                except Exception as exc:
                    logger.debug("Ignored failure in hub_cancel_gid: %s", exc)
    except Exception as exc:
        logger.debug("Ignored failure in hub_cancel_gid: %s", exc)

def hub_fetch_aria2_tasks(hub_base_url: str, *, acquire_port: Any = None) -> list[dict[str, Any]]:
    if acquire_port is not None and is_inproc_hub_url(hub_base_url):
        try:
            data = acquire_port.get_aria2_tasks()
            out: list[dict[str, Any]] = []
            for bucket in ("active", "waiting", "stopped"):
                for t in data.get(bucket) or []:
                    if isinstance(t, dict):
                        out.append({**t, "_bucket": bucket})
            return out
        except Exception as exc:
            logger.debug("In-proc hub_fetch_aria2_tasks failed: %s", exc)
            return []
    base = str(hub_base_url or "").strip().rstrip("/")
    if not base:
        return []
    try:
        import httpx  # noqa: PLC0415

        with httpx.Client(timeout=2.5) as cli:
            r = cli.get(f"{base}/api/tasks")
            if r.status_code != 200:
                return []
            data = r.json()
            out: list[dict[str, Any]] = []
            for bucket in ("active", "waiting", "stopped"):
                for t in data.get(bucket) or []:
                    if isinstance(t, dict):
                        out.append({**t, "_bucket": bucket})
            return out
    except Exception:
        return []

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""8090 影视中枢的端点业务逻辑（与 HTTP 框架解耦）。

原实现把「读请求 → 干活 → 拼 JSON」全塞在 `BaseHTTPRequestHandler` 的子类里，
结果每个端点都无法单独测试：想验证「搜索为空时返回 success:false」得先起一个
服务器再发 HTTP。这里把每个端点拆成一个普通函数：

    入参 payload: dict（已解析的 JSON body，缺失就是 {}）
    出参 dict；需要非 200 时出 (dict, status)

HTTP 层（`web_api.py`）只负责路由、JSON 序列化与 CORS。**返回结构与字段名保持
原样**——`web/index.html` 直接读这些 key，改一个前端就白屏。

依赖一律函数内导入：`/api/parse_codes` 不该为了 `search` 把 bs4、sqlite、网络
配置全部拉起来；测试也能只注入它需要的那一个模块。
"""

from __future__ import annotations

import csv
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Tuple

import aria2_service

SCRIPT_DIR = Path(__file__).resolve().parent
HISTORY_DIR = SCRIPT_DIR / "history"


def _is_hide_jav() -> bool:
    try:
        import config_manager

        return bool(config_manager.load_config().get("hide_jav", False))
    except Exception:
        return False


def _is_jav_path(path: str, name: str = "", category: str = "") -> bool:
    low_cat = str(category or "").lower()
    low_name = str(name or "").lower()
    low_path = str(path or "").lower()
    if low_cat == "jav" or "🔞" in str(name):
        return True
    if low_name in ("aaa", "jav", "av", "111", "222") or "jav" in low_name or "私密" in low_name:
        return True
    if any(k in low_path for k in ("/jav", "\\jav", "hitachi hds721050cla362")):
        return True
    return False


# --------------------------------------------------------------------------- 存储目录


def get_all_storage_paths() -> List[Dict[str, Any]]:
    """扫描并获取飞牛 NAS 媒体库目录、外接盘及常用下载目录"""
    paths: List[Dict[str, Any]] = []
    seen = set()
    hide_jav = _is_hide_jav()
    jav_dirs: set[str] = set()

    # 1. 飞牛影视 APP (trimmedia.db) 媒体库配置
    try:
        import feiniu_reader

        for lib in feiniu_reader.get_feiniu_libraries():
            lname = lib.get("name", "媒体库")
            lcat = lib.get("category", "")
            lib_is_jav = feiniu_reader.is_jav_library(lib) if hasattr(feiniu_reader, "is_jav_library") else _is_jav_path("", lname, lcat)
            for d in lib.get("dirs", []):
                if lib_is_jav and d:
                    jav_dirs.add(os.path.normpath(d))
                if hide_jav and lib_is_jav:
                    continue
                if d and d not in seen:
                    icon = "🎬" if ("movie" in lcat.lower() or "电影" in lname or not lib_is_jav) else "🔞"
                    paths.append(
                        {
                            "name": f"{icon} 媒体库【{lname}】",
                            "path": d,
                            "category": lcat or "Library",
                            "is_jav": bool(lib_is_jav),
                            "exists": os.path.exists(d),
                        }
                    )
                    seen.add(d)
    except Exception:
        # 读不到飞牛库（没装影视 App / 权限不足）不该让整个目录列表失败
        pass

    # 2. 扫描外接硬盘 /vol00/
    if os.path.exists("/vol00"):
        try:
            for item in sorted(os.listdir("/vol00")):
                full = os.path.join("/vol00", item)
                if os.path.isdir(full) and full not in seen:
                    is_jav = os.path.normpath(full) in jav_dirs or _is_jav_path(full, item)
                    if hide_jav and is_jav:
                        continue
                    paths.append(
                        {
                            "name": f"💾 外接盘: {item}",
                            "path": full,
                            "category": "Disk",
                            "is_jav": is_jav,
                            "exists": True,
                        }
                    )
                    seen.add(full)
        except Exception:
            pass

    # 3. 扫描主要存储目录 /vol1/1000/
    for extra in ["/vol1/1000/下载", "/vol1/1000/视频", "/vol1/1000/bt"]:
        if extra not in seen:
            paths.append(
                {
                    "name": f"📁 默认存储: {os.path.basename(extra)}",
                    "path": extra,
                    "category": "Storage",
                    "is_jav": False,
                    "exists": os.path.exists(extra),
                }
            )
            seen.add(extra)

    # Windows 开发与本地运行测试兜底
    if os.name == "nt" or not paths:
        local_dl = str(SCRIPT_DIR / "downloads")
        paths.append(
            {"name": "💻 本地项目下载目录 (./downloads)", "path": local_dl, "category": "Local", "is_jav": False, "exists": True}
        )

    return paths


# --------------------------------------------------------------------------- 只读端点


def get_paths() -> Dict[str, Any]:
    return {"success": True, "paths": get_all_storage_paths()}


def get_tasks() -> Dict[str, Any]:
    return aria2_service.Aria2Manager.get_tasks()


def get_qb_tasks() -> Dict[str, Any]:
    """Query configured qBittorrent WebUI `/api/v2/torrents/info` for live torrent progress."""
    try:
        import config_manager
        import requests

        qb_cfg = config_manager.load_config().get("qbittorrent", {})
        host = str(qb_cfg.get("host") or "").strip().rstrip("/")
        if not host:
            return {"success": True, "tasks": []}
        username = str(qb_cfg.get("username") or "admin")
        password = str(qb_cfg.get("password") or "adminadmin")

        sess = requests.Session()
        sess.trust_env = False
        sess.post(
            f"{host}/api/v2/auth/login",
            data={"username": username, "password": password},
            timeout=2.5,
        )
        r = sess.get(f"{host}/api/v2/torrents/info", timeout=2.5)
        if r.status_code != 200:
            return {"success": True, "tasks": []}
        raw_list = r.json()
        if not isinstance(raw_list, list):
            return {"success": True, "tasks": []}

        hide_jav = _is_hide_jav()
        tasks: List[Dict[str, Any]] = []
        for t in raw_list:
            cat = str(t.get("category") or "")
            if hide_jav and cat.lower() == "jav":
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
                "speed_str": aria2_service.format_speed(dlspeed),
                "size_done": aria2_service.format_bytes(completed),
                "size_total": aria2_service.format_bytes(total_sz),
                "dir": str(t.get("save_path") or ""),
                "category": cat,
            })
        return {"success": True, "tasks": tasks}
    except Exception:
        return {"success": True, "tasks": []}


def _read_history_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def get_history() -> Dict[str, Any]:
    import organize_task_manager

    hide_jav = _is_hide_jav()
    state = organize_task_manager.OrganizeTaskManager.get_state()
    org_hist = state.get("history", [])
    if hide_jav:
        org_hist = [t for t in org_hist if t.get("category") != "jav"]
    return {
        "success": True,
        # 只回最近 50 条且倒序：页面是"最近优先"，台账可能上万行
        "movies": _read_history_csv(HISTORY_DIR / "movie_history.csv")[-50:][::-1],
        "javs": [] if hide_jav else _read_history_csv(HISTORY_DIR / "all_history.csv")[-50:][::-1],
        "organize_tasks": org_hist,
    }


def get_history_magnets() -> Dict[str, Any]:
    if _is_hide_jav():
        return {"success": True, "current_magnets": [], "all_magnets": [], "count": 0}

    def _read_lines(p: Path) -> List[str]:
        if not p.is_file():
            return []
        return [ln.strip() for ln in p.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]

    cur = _read_lines(SCRIPT_DIR / "magnets.txt")
    all_m = _read_lines(HISTORY_DIR / "all_magnets_history.txt")
    return {"success": True, "current_magnets": cur, "all_magnets": all_m[-200:][::-1], "count": len(all_m)}


def get_organize_tasks() -> Dict[str, Any]:
    import organize_task_manager

    hide_jav = _is_hide_jav()
    state = organize_task_manager.OrganizeTaskManager.get_state()
    if hide_jav:
        active = state.get("active_task")
        if active and active.get("category") == "jav":
            active = None
        hist = [t for t in state.get("history", []) if t.get("category") != "jav"]
        state = {**state, "active_task": active, "history": hist}
    return {"success": True, **state}


def get_task_logs(task_id: str) -> Tuple[Dict[str, Any], int]:
    import organize_task_manager

    task_data = organize_task_manager.OrganizeTaskManager.get_task_logs(task_id)
    if task_data:
        return {"success": True, "task": task_data}, 200
    return {"success": False, "error": "未找到指定任务"}, 404


def get_config() -> Dict[str, Any]:
    import config_manager

    return {"success": True, "config": config_manager.load_config()}


# --------------------------------------------------------------------------- 搜索


def _jav_item(it: Any) -> Dict[str, Any]:
    lower = it.title.lower()
    if "1080" in it.title or "fhd" in lower:
        resolution = "1080p"
    elif "4k" in lower or "2160" in it.title:
        resolution = "4K"
    else:
        resolution = "HD"
    tags = (["中字"] if it.is_chinese else []) + (["无码"] if it.is_uncensored else [])
    item: Dict[str, Any] = {
        "title": it.title,
        "resolution": resolution,
        "size": it.size,
        "seeders": it.seeders,
        "leechers": it.leechers,
        "tags": tags,
        "source": "Sukebei",
        "magnet": it.magnet,
        "hash": it.info_hash,
    }
    if getattr(it, "code", None):
        item["code"] = it.code
    if getattr(it, "torrent_url", None):
        item["torrent_url"] = it.torrent_url
    if getattr(it, "verified_seeds", None) is not None:
        item["verified_seeds"] = it.verified_seeds
    return item


def _movie_item(it: Any) -> Dict[str, Any]:
    item_tags = list(it.quality_tags)
    if it.is_chinese and "中字" not in item_tags and "国语" not in item_tags:
        item_tags.insert(0, "中字")
    return {
        "title": it.title,
        "resolution": it.resolution,
        "size": it.size_str,
        "seeders": it.seeders,
        "leechers": it.leechers,
        "tags": item_tags,
        "source": it.source,
        "magnet": it.magnet,
        "hash": it.info_hash,
        "is_chinese": it.is_chinese,
    }


def search(payload: Dict[str, Any]) -> Dict[str, Any]:
    query = str(payload.get("query", "")).strip()
    search_type = payload.get("type", "auto")
    prefer_zh = bool(payload.get("chinese", False))
    prefer_un = bool(payload.get("uncensored", False))
    res_filter = payload.get("res")
    min_seeds = _as_int(payload.get("min_seeds", 1), 1)
    sort_mode = payload.get("sort", "smart")
    verify_trackers = bool(payload.get("verify_trackers", False))

    if not query:
        return {"success": False, "error": "搜索内容不能为空！"}

    hide_jav = _is_hide_jav()

    # 判断类型：显式指定优先，否则按番号特征或网址猜
    detected_type = "movie"
    extracted_codes: List[str] = []
    if search_type == "jav":
        detected_type = "jav"
    elif search_type == "movie":
        detected_type = "movie"
    else:
        import search as search_mod

        cat, tokens = search_mod.classify_input(query)
        if cat == "url":
            if hide_jav:
                return {"success": False, "error": "当前已开启隐藏 JAV 内容"}
            import code_parser

            proxy = ""
            try:
                import config_manager

                proxy = str(config_manager.load_config().get("search", {}).get("proxy", "") or "")
            except Exception:
                pass
            html, status = code_parser.WebParser.fetch_url(tokens[0], proxy=proxy or None)
            if status == 403 or (html and ("Just a moment..." in html or "challenges.cloudflare.com" in html)):
                return {
                    "success": False,
                    "blocked": True,
                    "error": "目标网页开启了 Cloudflare 人机验证 (HTTP 403)，请使用「番号嗅探」粘贴网页文本或控制台脚本提取",
                }
            if not html:
                return {"success": False, "error": "网页请求失败，未获取到有效内容"}
            extracted_codes = code_parser.extract_codes_from_text(html)[:15]
            if not extracted_codes:
                return {"success": False, "error": "未能从该网页提取到有效番号"}
            detected_type = "jav"
        elif cat in ("jav", "jav_batch"):
            detected_type = "jav"

    if detected_type == "jav":
        if hide_jav:
            return {"success": False, "error": "当前已开启隐藏 JAV 内容，已屏蔽番号检索"}
        import magnet_downloader

        searcher = magnet_downloader.MagnetSearcher()
        codes = extracted_codes or [t.strip().upper() for t in re.split(r"[\s,;]+", query) if t.strip()]
        raw_items: List[Any] = []
        for code in (codes[:15] or [query]):
            raw_items.extend(searcher.search_code(code))
        if prefer_un:
            sorted_items = searcher.score_and_sort(raw_items, prefer_zh=prefer_zh, prefer_un=True)
        else:
            sorted_items = searcher.score_and_sort(raw_items, prefer_zh=prefer_zh)
        if verify_trackers and sorted_items and hasattr(magnet_downloader, "TrackerVerifier"):
            for it in sorted_items[:5]:
                res = magnet_downloader.TrackerVerifier.scrape_hash(it.info_hash)
                if res:
                    it.verified_seeds, _, it.verified_leechers = res
        results = [_jav_item(it) for it in sorted_items]
        out: Dict[str, Any] = {"success": True, "type": "jav", "query": query, "count": len(results), "results": results}
        if extracted_codes:
            out["extracted_codes"] = extracted_codes
        return out

    import movie_downloader

    engine = movie_downloader.MovieSearchEngine()
    items, meta = engine.search_all(
        query=query,
        prefer_zh=prefer_zh,
        resolution_filter=res_filter,
        min_seeds=min_seeds,
        sort_mode=sort_mode,
    )
    results = [_movie_item(it) for it in items]
    return {
        "success": True,
        "type": "movie",
        "query": query,
        "meta": meta,
        "count": len(results),
        "has_chinese": any(it.is_chinese for it in items),
        "prefer_chinese": prefer_zh,
        "results": results,
    }


def verify_trackers(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Probe public UDP trackers in parallel for live seeder/leecher counts."""
    raw_hashes = payload.get("hashes") or []
    if not isinstance(raw_hashes, list) or not raw_hashes:
        return {"success": False, "error": "缺少待校验的 info_hash 列表"}

    import magnet_downloader

    trackers = [
        ("tracker.opentrackr.org", 1337),
        ("open.stealth.si", 80),
        ("exodus.desync.com", 6969),
        ("tracker.torrent.eu.org", 451),
    ]
    hashes = [str(h).strip() for h in raw_hashes[:20] if str(h).strip()]

    def _probe_one(info_hash: str) -> Tuple[str, Any]:
        for host, port in trackers:
            res = magnet_downloader.TrackerVerifier.scrape_hash(info_hash, host=host, port=port, timeout=3.0)
            if res:
                return info_hash, {
                    "seeders": res[0],
                    "completed": res[1],
                    "leechers": res[2],
                    "tracker": f"{host}:{port}",
                }
        return info_hash, None

    stats: Dict[str, Any] = {}
    with ThreadPoolExecutor(max_workers=min(6, len(hashes))) as pool:
        for h_key, val in pool.map(_probe_one, hashes):
            stats[h_key] = val
    return {"success": True, "stats": stats}


# --------------------------------------------------------------------------- 下载


def _append_download_history(payload: Dict[str, Any]) -> None:
    """Append downloaded item into CSV ledger + magnets history so Web downloads persist to History tab."""
    magnet = str(payload.get("magnet", "")).strip()
    title = str(payload.get("title", "")).strip()
    item_type = str(payload.get("type", "") or "").lower()
    if not magnet or not title:
        return
    if not item_type:
        if any(tag in title for tag in ("1080p", "2160p", "4K", "BluRay", "WEB-DL", "REMUX")):
            item_type = "movie"
        else:
            item_type = "movie"

    try:
        import datetime

        HISTORY_DIR.mkdir(parents=True, exist_ok=True)
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        info_hash = str(payload.get("hash", "") or "")
        seeders = str(payload.get("seeders", 0) or 0)
        size = str(payload.get("size", "") or "-")
        resolution = str(payload.get("resolution", "HD") or "HD")
        source = str(payload.get("source", "Web") or "Web")
        code = str(payload.get("code", "") or "")

        if item_type == "jav" and not _is_hide_jav():
            csv_path = HISTORY_DIR / "all_history.csv"
            need_hdr = not csv_path.exists()
            tags = ",".join(payload.get("tags") or []) or "-"
            with open(csv_path, "a", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                if need_hdr:
                    w.writerow(["检索时间", "番号", "标题", "做种数", "大小", "标签", "磁力链接", "种子Hash"])
                w.writerow([now_str, code or title[:16], title, seeders, size, tags, magnet, info_hash])
            all_txt = HISTORY_DIR / "all_magnets_history.txt"
            existing = set(all_txt.read_text(encoding="utf-8", errors="replace").splitlines()) if all_txt.exists() else set()
            if magnet not in existing:
                with open(all_txt, "a", encoding="utf-8") as f:
                    f.write(magnet + "\n")
        else:
            csv_path = HISTORY_DIR / "movie_history.csv"
            need_hdr = not csv_path.exists()
            with open(csv_path, "a", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                if need_hdr:
                    w.writerow(["检索时间", "电影标题", "分辨率", "体积", "做种数", "来源", "磁力链接", "Hash"])
                w.writerow([now_str, title, resolution, size, seeders, source, magnet, info_hash])
    except Exception:
        pass


def download(payload: Dict[str, Any]) -> Dict[str, Any]:
    magnet = str(payload.get("magnet", "")).strip()
    title = str(payload.get("title", "")).strip()
    save_dir = str(payload.get("dir", "")).strip()
    torrent_url = str(payload.get("torrent_url", "") or "").strip()

    if not magnet:
        return {"success": False, "error": "磁力链接不能为空"}

    if not save_dir:
        save_dir = aria2_service.default_download_dir()

    if torrent_url:
        proxy = ""
        try:
            import config_manager

            proxy = str(config_manager.load_config().get("search", {}).get("proxy", "") or "")
        except Exception:
            pass
        res = aria2_service.Aria2Manager.add_torrent_or_uri(
            magnet=magnet,
            save_dir=save_dir,
            title=title,
            torrent_url=torrent_url,
            code=str(payload.get("code", "") or ""),
            proxy=proxy,
        )
    else:
        res = aria2_service.Aria2Manager.add_uri(magnet=magnet, save_dir=save_dir, title=title)

    if res.get("success") and (payload.get("type") or payload.get("record_history")):
        _append_download_history(payload)
    return res


def qb_push(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Push one or more magnet links to configured qBittorrent WebUI."""
    magnets = payload.get("magnets")
    if isinstance(magnets, str):
        magnets = [magnets]
    elif not isinstance(magnets, list):
        single = str(payload.get("magnet", "") or "").strip()
        magnets = [single] if single else []
    clean_magnets = [str(m).strip() for m in magnets if str(m).strip()]
    if not clean_magnets:
        return {"success": False, "error": "磁力链接不能为空"}

    import config_manager
    import magnet_downloader

    qb_cfg = config_manager.load_config().get("qbittorrent", {})
    host = str(payload.get("host") or qb_cfg.get("host") or "http://127.0.0.1:8080").strip()
    username = str(payload.get("username") or qb_cfg.get("username") or "admin")
    password = str(payload.get("password") or qb_cfg.get("password") or "adminadmin")
    default_cat = "Movie" if _is_hide_jav() else str(qb_cfg.get("category") or "Movie")
    category = str(payload.get("category") or default_cat)
    if _is_hide_jav() and category.lower() == "jav":
        category = "Movie"
    savepath = str(payload.get("savepath") or payload.get("dir") or "").strip()

    ok = magnet_downloader.Downloader.push_to_qbittorrent(
        clean_magnets,
        host=host,
        username=username,
        password=password,
        category=category,
        savepath=savepath,
    )
    if ok:
        return {"success": True, "count": len(clean_magnets), "host": host, "category": category}
    return {"success": False, "error": f"推送 qBittorrent ({host}) 失败，请检查 WebUI 地址与账号密码"}


def history_archive(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Save selected search items into history CSV/TXT/MD snapshots."""
    item_type = str(payload.get("type", "movie") or "movie").lower()
    items = payload.get("items") or []
    if not isinstance(items, list) or not items:
        return {"success": False, "error": "没有可归档的磁力条目"}
    if item_type == "jav" and _is_hide_jav():
        return {"success": False, "error": "当前已开启隐藏 JAV 内容"}

    for it in items:
        if isinstance(it, dict):
            _append_download_history({**it, "type": item_type})

    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    magnets = [str(it.get("magnet", "")).strip() for it in items if isinstance(it, dict) and it.get("magnet")]
    if magnets:
        (SCRIPT_DIR / "magnets.txt").write_text("\n".join(magnets) + "\n", encoding="utf-8")
    return {"success": True, "archived": len(items), "magnets_count": len(magnets)}


def task_action(payload: Dict[str, Any]) -> Dict[str, Any]:
    return aria2_service.Aria2Manager.task_action(str(payload.get("action", "")), str(payload.get("gid", "")))


# --------------------------------------------------------------------------- 整理 / 刮削 / 清理 / 查重 / 配置


def refresh_feiniu() -> Dict[str, Any]:
    """异步触发飞牛刷新：真跑起来要几十秒，不能卡住请求。"""

    def run_refresh() -> None:
        import feiniu_refresher

        feiniu_refresher.trigger_all_libraries()

    threading.Thread(target=run_refresh, daemon=True).start()
    return {"success": True, "message": "飞牛影视媒体库刷新任务已成功下发！"}


def organize_and_scrape(payload: Dict[str, Any]) -> Dict[str, Any]:
    import organize_task_manager

    target_dir = str(payload.get("dir", "")).strip()
    cat = str(payload.get("category", "movie") or "movie")
    action = str(payload.get("action", "all") or "all")
    dry_run = bool(payload.get("dry_run", False))
    if _is_hide_jav() and cat.lower() == "jav":
        return {"success": False, "error": "当前已开启隐藏 JAV 内容"}
    if not target_dir or not os.path.exists(target_dir):
        return {"success": False, "error": f"目标目录不存在: {target_dir}"}
    if dry_run:
        return organize_task_manager.OrganizeTaskManager.start_task(target_dir, category=cat, action=action, dry_run=True)
    return organize_task_manager.OrganizeTaskManager.start_task(target_dir, category=cat, action=action)


def cron_organize(payload: Dict[str, Any]) -> Dict[str, Any]:
    import organize_task_manager

    mode = str(payload.get("mode", "all") or "all").lower()
    if mode not in ("all", "movie", "jav"):
        mode = "all"
    return organize_task_manager.OrganizeTaskManager.start_cron_task(mode=mode, hide_jav=_is_hide_jav())


def clean_junk(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Scan or clean macOS `._*`, `.DS_Store`, `Thumbs.db`, `.torrent`/`.url`/`.html` junk and empty subdirs."""
    target_dir = str(payload.get("dir", "")).strip()
    dry_run = bool(payload.get("dry_run", True))
    if not target_dir or not os.path.isdir(target_dir):
        return {"success": False, "error": f"目标目录不存在: {target_dir}"}

    junk_exts = {".torrent", ".url", ".html", ".htm"}
    junk_names = {".ds_store", "thumbs.db"}
    abs_root = os.path.abspath(target_dir)
    junk_files: List[str] = []
    freed_bytes = 0
    empty_dirs = 0

    for root, dirs, files in os.walk(abs_root, topdown=False):
        for fname in files:
            low = fname.lower()
            ext = os.path.splitext(low)[1]
            if fname.startswith("._") or low in junk_names or ext in junk_exts:
                fpath = os.path.join(root, fname)
                try:
                    sz = os.path.getsize(fpath)
                except OSError:
                    sz = 0
                junk_files.append(fpath)
                freed_bytes += sz
                if not dry_run:
                    try:
                        os.remove(fpath)
                    except OSError:
                        pass
        for dname in dirs:
            dpath = os.path.join(root, dname)
            try:
                if not os.listdir(dpath):
                    empty_dirs += 1
                    if not dry_run:
                        os.rmdir(dpath)
            except OSError:
                pass

    return {
        "success": True,
        "target_dir": abs_root,
        "dry_run": dry_run,
        "junk_count": len(junk_files),
        "empty_dirs": empty_dirs,
        "freed_bytes": freed_bytes,
        "freed_str": aria2_service.format_bytes(freed_bytes),
        "sample_files": junk_files[:40],
    }


def compare_videos_scan(payload: Dict[str, Any]) -> Dict[str, Any]:
    dirs = payload.get("dirs") or []
    if not isinstance(dirs, list) or not dirs:
        return {"success": False, "error": "请至少选择一个要扫描查重的目录"}
    clean_dirs = [str(d).strip() for d in dirs if str(d).strip()]
    missing = [d for d in clean_dirs if not os.path.exists(d)]
    if missing:
        return {"success": False, "error": f"目录不存在: {', '.join(missing)}"}

    import compare_videos

    res = compare_videos.find_duplicate_groups(
        clean_dirs,
        include_non_jav=bool(payload.get("include_non_jav", True)),
        exclude_jav=_is_hide_jav(),
    )
    return {"success": True, **res}


def compare_videos_delete(payload: Dict[str, Any]) -> Dict[str, Any]:
    paths = payload.get("paths") or []
    roots = payload.get("roots") or []
    if not isinstance(paths, list) or not paths:
        return {"success": False, "error": "未选择待清理的视频文件"}
    if not isinstance(roots, list) or not roots:
        return {"success": False, "error": "缺少根目录边界参数 roots"}

    import compare_videos

    res = compare_videos.delete_duplicate_paths([str(p) for p in paths], [str(r) for r in roots])
    return {"success": True, **res}


def save_config(payload: Dict[str, Any]) -> Dict[str, Any]:
    import config_manager

    patch = payload.get("patch")
    if isinstance(patch, dict) and patch:
        cur = config_manager.load_config()
        for k, v in patch.items():
            if isinstance(v, dict) and isinstance(cur.get(k), dict):
                cur[k] = {**cur[k], **v}
            else:
                cur[k] = v
        ok = config_manager.save_config(cur)
        return {"success": ok, "config": config_manager.load_config()}

    new_cfg = payload.get("config", {})
    if new_cfg and isinstance(new_cfg, dict):
        ok = config_manager.save_config(new_cfg)
        return {"success": ok, "config": config_manager.load_config()}
    return {"success": False, "error": "无效的配置参数"}


def test_config(payload: Dict[str, Any]) -> Dict[str, Any]:
    import config_manager

    api_key = str(payload.get("api_key", "") or "").strip()
    if api_key:
        ok, latency, msg = config_manager.test_indexer_connection(
            payload.get("indexer", ""), payload.get("url", ""), payload.get("proxy", ""), api_key=api_key
        )
    else:
        ok, latency, msg = config_manager.test_indexer_connection(
            payload.get("indexer", ""), payload.get("url", ""), payload.get("proxy", "")
        )
    return {"success": True, "reachable": ok, "latency": latency, "msg": msg}


def parse_codes(payload: Dict[str, Any]) -> Dict[str, Any]:
    if _is_hide_jav():
        return {"success": False, "error": "当前已开启隐藏 JAV 内容"}
    text = str(payload.get("text", "") or "")
    url = str(payload.get("url", "") or "").strip()
    if not text and not url:
        return {"success": False, "error": "文本或内容不能为空"}
    import code_parser

    if not url and text.strip().startswith(("http://", "https://")) and "\n" not in text.strip() and " " not in text.strip():
        url = text.strip()

    if url:
        proxy = ""
        try:
            import config_manager

            proxy = str(config_manager.load_config().get("search", {}).get("proxy", "") or "")
        except Exception:
            pass
        html, status = code_parser.WebParser.fetch_url(url, proxy=proxy or None)
        if status == 403 or (html and ("Just a moment..." in html or "challenges.cloudflare.com" in html)):
            return {
                "success": False,
                "blocked": True,
                "error": "目标网页开启了 Cloudflare 验证盾 (HTTP 403)，请在浏览器 Ctrl+A / Ctrl+C 或运行控制台脚本后粘贴到上方文本框",
            }
        if not html:
            return {"success": False, "error": f"抓取网页失败 (HTTP {status or '超时'})"}
        text = html

    codes = code_parser.extract_codes_from_text(text)
    return {"success": True, "count": len(codes), "codes": codes}


# --------------------------------------------------------------------------- 小工具


def _as_int(value: Any, default: int) -> int:
    """旧实现直接 int()，前端传个空串就整请求 500；这里退回默认值。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default

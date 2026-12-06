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
import threading
from pathlib import Path
from typing import Any, Dict, List, Tuple

import aria2_service

SCRIPT_DIR = Path(__file__).resolve().parent
HISTORY_DIR = SCRIPT_DIR / "history"


# --------------------------------------------------------------------------- 存储目录


def get_all_storage_paths() -> List[Dict[str, Any]]:
    """扫描并获取飞牛 NAS 媒体库目录、外接盘及常用下载目录"""
    paths: List[Dict[str, Any]] = []
    seen = set()

    # 1. 飞牛影视 APP (trimmedia.db) 媒体库配置
    try:
        import feiniu_reader

        for lib in feiniu_reader.get_feiniu_libraries():
            lname = lib.get("name", "媒体库")
            lcat = lib.get("category", "")
            for d in lib.get("dirs", []):
                if d and d not in seen:
                    icon = "🎬" if "movie" in lcat.lower() or "电影" in lname else "🔞"
                    paths.append(
                        {
                            "name": f"{icon} 媒体库【{lname}】",
                            "path": d,
                            "category": lcat or "Library",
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
                    paths.append(
                        {"name": f"💾 外接盘: {item}", "path": full, "category": "Disk", "exists": True}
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
                    "exists": os.path.exists(extra),
                }
            )
            seen.add(extra)

    # Windows 开发与本地运行测试兜底
    if os.name == "nt" or not paths:
        local_dl = str(SCRIPT_DIR / "downloads")
        paths.append(
            {"name": "💻 本地项目下载目录 (./downloads)", "path": local_dl, "category": "Local", "exists": True}
        )

    return paths


# --------------------------------------------------------------------------- 只读端点


def get_paths() -> Dict[str, Any]:
    return {"success": True, "paths": get_all_storage_paths()}


def get_tasks() -> Dict[str, Any]:
    return aria2_service.Aria2Manager.get_tasks()


def _read_history_csv(path: Path) -> List[Dict[str, str]]:
    if not path.exists():
        return []
    with open(path, "r", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def get_history() -> Dict[str, Any]:
    import organize_task_manager

    state = organize_task_manager.OrganizeTaskManager.get_state()
    return {
        "success": True,
        # 只回最近 50 条且倒序：页面是"最近优先"，台账可能上万行
        "movies": _read_history_csv(HISTORY_DIR / "movie_history.csv")[-50:][::-1],
        "javs": _read_history_csv(HISTORY_DIR / "all_history.csv")[-50:][::-1],
        "organize_tasks": state.get("history", []),
    }


def get_organize_tasks() -> Dict[str, Any]:
    import organize_task_manager

    state = organize_task_manager.OrganizeTaskManager.get_state()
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
    return {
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
    res_filter = payload.get("res")
    min_seeds = _as_int(payload.get("min_seeds", 1), 1)
    sort_mode = payload.get("sort", "smart")

    if not query:
        return {"success": False, "error": "搜索内容不能为空！"}

    # 判断类型：显式指定优先，否则按番号特征猜
    detected_type = "movie"
    if search_type == "jav":
        detected_type = "jav"
    elif search_type == "movie":
        detected_type = "movie"
    else:
        import search as search_mod

        cat, _codes = search_mod.classify_input(query)
        if cat in ("jav", "jav_batch"):
            detected_type = "jav"

    if detected_type == "jav":
        import magnet_downloader

        searcher = magnet_downloader.MagnetSearcher()
        items = searcher.search_code(query)
        results = [_jav_item(it) for it in searcher.score_and_sort(items, prefer_zh=prefer_zh)]
        return {"success": True, "type": "jav", "query": query, "count": len(results), "results": results}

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


# --------------------------------------------------------------------------- 下载


def download(payload: Dict[str, Any]) -> Dict[str, Any]:
    magnet = str(payload.get("magnet", "")).strip()
    title = str(payload.get("title", "")).strip()
    save_dir = str(payload.get("dir", "")).strip()

    if not magnet:
        return {"success": False, "error": "磁力链接不能为空"}

    if not save_dir:
        save_dir = aria2_service.default_download_dir()

    return aria2_service.Aria2Manager.add_uri(magnet=magnet, save_dir=save_dir, title=title)


def task_action(payload: Dict[str, Any]) -> Dict[str, Any]:
    return aria2_service.Aria2Manager.task_action(str(payload.get("action", "")), str(payload.get("gid", "")))


# --------------------------------------------------------------------------- 整理 / 刮削 / 配置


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
    cat = payload.get("category", "movie")
    action = payload.get("action", "all")
    if not target_dir or not os.path.exists(target_dir):
        return {"success": False, "error": f"目标目录不存在: {target_dir}"}
    return organize_task_manager.OrganizeTaskManager.start_task(target_dir, category=cat, action=action)


def save_config(payload: Dict[str, Any]) -> Dict[str, Any]:
    import config_manager

    new_cfg = payload.get("config", {})
    if new_cfg and isinstance(new_cfg, dict):
        ok = config_manager.save_config(new_cfg)
        return {"success": ok, "config": config_manager.load_config()}
    return {"success": False, "error": "无效的配置参数"}


def test_config(payload: Dict[str, Any]) -> Dict[str, Any]:
    import config_manager

    ok, latency, msg = config_manager.test_indexer_connection(
        payload.get("indexer", ""), payload.get("url", ""), payload.get("proxy", "")
    )
    return {"success": True, "reachable": ok, "latency": latency, "msg": msg}


def parse_codes(payload: Dict[str, Any]) -> Dict[str, Any]:
    text = payload.get("text", "")
    if not text:
        return {"success": False, "error": "文本或内容不能为空"}
    import code_parser

    codes = code_parser.extract_codes_from_text(text)
    return {"success": True, "count": len(codes), "codes": codes}


# --------------------------------------------------------------------------- 小工具


def _as_int(value: Any, default: int) -> int:
    """旧实现直接 int()，前端传个空串就整请求 500；这里退回默认值。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default

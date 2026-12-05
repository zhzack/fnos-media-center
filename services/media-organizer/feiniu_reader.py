#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
飞牛影视 (fnOS Video) 媒体库配置自动读取模块
功能：
1. 直连读取飞牛影视 SQLite 核心元数据库 (trimmedia.db)
2. 提取当前在飞牛影视中配置的全部媒体库名称、分类及关联存储文件夹
3. 提供全自动发现接口，支持按媒体库名称/类型筛选，实现完全免手动配置的自动整理与刮削
"""

import os
import sys
import json
import sqlite3
from typing import List, Dict, Optional

DB_PATH = "/usr/local/apps/@appdata/trim.media/database/trimmedia.db"
URI_DB_PATH = f"file:{DB_PATH}?immutable=1"


def is_db_available() -> bool:
    """检查飞牛影视数据库是否存在且可读"""
    return os.path.exists(DB_PATH)


def get_feiniu_libraries() -> List[Dict]:
    """
    读取飞牛影视所有媒体库配置
    返回字典列表：
    [
        {
            "guid": "...",
            "name": "aaa",
            "category": "Mix",
            "prefer_local_nfo": True,
            "dirs": ["/vol00/Hitachi...", "/vol1/1000/..."]
        }, ...
    ]
    """
    if not is_db_available():
        return []

    libraries = []
    try:
        conn = sqlite3.connect(URI_DB_PATH, uri=True)
        cur = conn.cursor()

        query = """
        SELECT item.guid, item.title, mediadb_config.category, mediadb_config.dir_list, mediadb_config.prefer_local_nfo
        FROM item
        JOIN mediadb_config ON item.guid = mediadb_config.item_guid
        """

        for row in cur.execute(query).fetchall():
            guid, title, category, dir_list_raw, prefer_nfo = row
            
            # 解析目录 JSON 列表
            dirs = []
            if isinstance(dir_list_raw, bytes):
                try:
                    dirs = json.loads(dir_list_raw.decode('utf-8'))
                except Exception:
                    pass
            elif isinstance(dir_list_raw, str):
                try:
                    dirs = json.loads(dir_list_raw)
                except Exception:
                    pass

            # 规范化路径并过滤已不存在的死路径
            valid_dirs = []
            for d in dirs:
                norm_d = os.path.normpath(d)
                valid_dirs.append(norm_d)

            libraries.append({
                "guid": guid,
                "name": title,
                "category": category,
                "prefer_local_nfo": bool(prefer_nfo),
                "dirs": valid_dirs
            })

        conn.close()
    except Exception as e:
        print(f"⚠️ 读取飞牛影视数据库失败: {e}", file=sys.stderr)

    return libraries


def is_jav_library(lib: dict) -> bool:
    """智能判断一个媒体库是否为 JAV / 私密 / 番号影视库"""
    name = lib.get("name", "").lower()
    cat = lib.get("category", "")
    dirs_str = " ".join(lib.get("dirs", [])).lower()

    # 绝对排除动漫/动画/常规影视库与动漫存储设备，杜绝误判为 JAV
    if any(k in name for k in ["动漫", "anime", "动画", "bangumi"]) or any(k in dirs_str for k in ["wdc wd5000aakx-603ca0", "动漫", "anime"]):
        return False

    if any(k in name for k in ["jav", "av", "r18", "18+", "111", "222", "aaa", "私密"]):
        return True
    if any(k in dirs_str for k in ["111", "hitachi", "jav", "cawd", "rebd", "atid", "snos"]):
        return True
    if cat == "Mix":
        return True
    return False


def is_movie_library(lib: dict) -> bool:
    """智能判断一个媒体库是否为常规电影库"""
    if is_jav_library(lib):
        return False
    name = lib.get("name", "").lower()
    if any(k in name for k in ["动漫", "anime"]):
        return False
    return True


def get_configured_directories(library_names: Optional[List[str]] = None, category: Optional[str] = None, existing_only: bool = True) -> List[str]:
    """
    获取飞牛影视配置的所有有效目录路径列表（去重）
    支持按媒体库名称筛选 (library_names) 或按类型筛选 (category: 'movie' / 'jav' / 'all')
    """
    libs = get_feiniu_libraries()
    target_dirs = []

    for lib in libs:
        name = lib["name"]

        # 按名称筛选
        if library_names and name not in library_names:
            continue

        # 按大类筛选
        if category:
            c = category.lower()
            if c == 'jav' and not is_jav_library(lib):
                continue
            elif c == 'movie' and not is_movie_library(lib):
                continue

        for d in lib["dirs"]:
            if not existing_only or os.path.exists(d):
                if d not in target_dirs:
                    target_dirs.append(d)

    return target_dirs


def get_movie_directories(existing_only: bool = True) -> List[str]:
    """获取所有常规电影目录（如【电影】库绑定的路径）"""
    return get_configured_directories(category="movie", existing_only=existing_only)


def get_jav_directories(existing_only: bool = True) -> List[str]:
    """获取所有 JAV/番号视频库目录（如【222】/【aaa】库绑定的路径）"""
    return get_configured_directories(category="jav", existing_only=existing_only)


def print_summary():
    """以表格化方式打印当前飞牛影视配置的所有媒体库"""
    libs = get_feiniu_libraries()
    if not libs:
        print("❌ 未检测到飞牛影视或当前用户无权限读取数据库。")
        return

    print("=" * 65)
    print("🎬 飞牛影视 (fnOS Video) 媒体库配置概览")
    print("=" * 65)

    for idx, lib in enumerate(libs, 1):
        print(f"\n[{idx}] 媒体库名称: 【{lib['name']}】")
        print(f"    • 媒体库类别: {lib['category']}")
        print(f"    • 优先本地NFO: {'是' if lib['prefer_local_nfo'] else '否'}")
        print(f"    • 包含的存储目录 ({len(lib['dirs'])} 个):")
        for d in lib['dirs']:
            exists_mark = "✅" if os.path.exists(d) else "❌ [不存在]"
            print(f"       {exists_mark} {d}")

    print("\n" + "=" * 65)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="飞牛影视配置目录读取工具")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    parser.add_argument("--dirs-only", action="store_true", help="仅输出有效目录列表（一行一个）")
    parser.add_argument("--lib", help="指定媒体库名称筛选")
    parser.add_argument("--category", choices=["movie", "jav", "all"], default=None, help="按分类筛选目录")
    args = parser.parse_args()

    if args.json:
        libs = get_feiniu_libraries()
        print(json.dumps(libs, ensure_ascii=False, indent=2))
    elif args.dirs_only:
        names = [args.lib] if args.lib else None
        dirs = get_configured_directories(library_names=names, category=args.category)
        for d in dirs:
            print(d)
    else:
        print_summary()

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
全局配置文件与站点索引器管理器 (Config & Indexer Manager)
管理影视与番号检索站点配置、镜像地址、连通性检测及 Jackett/Prowlarr 扩展
"""

import os
import json
import time
import requests
from typing import Dict, Any, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(SCRIPT_DIR, "config.json")

DEFAULT_CONFIG: Dict[str, Any] = {
    "hide_jav": False,
    "indexers": {
        "apibay": {
            "name": "ThePirateBay (Apibay)",
            "type": "thepiratebay",
            "enabled": True,
            "url": "https://apibay.org/q.php",
            "description": "全球最大BT站镜像API，欧美电影与高码蓝光资源极其丰富"
        },
        "solidtorrents": {
            "name": "SolidTorrents / BitSearch",
            "type": "solidtorrents",
            "enabled": True,
            "url": "https://solidtorrents.to/api/v1/search",
            "description": "聚合BT搜索引擎API，涵盖多种影视资源"
        },
        "nyaa": {
            "name": "Nyaa (动漫/亚洲电影)",
            "type": "nyaa",
            "enabled": True,
            "url": "https://nyaa.si/?page=rss",
            "description": "亚洲电影、动漫剧场版、日韩影片首发站"
        },
        "sukebei": {
            "name": "Sukebei (Nyaa JAV专属)",
            "type": "sukebei",
            "enabled": True,
            "url": "https://sukebei.nyaa.si",
            "description": "JAV番号磁力专属检索站"
        },
        "torznab": {
            "name": "Jackett / Prowlarr 聚合器",
            "type": "torznab",
            "enabled": False,
            "url": "",
            "api_key": "",
            "description": "接入自建 Jackett 或 Prowlarr，可聚合搜索上百个国内外私有/公网PT与BT站"
        }
    },
    "search": {
        "timeout": 10,
        "prefer_chinese": True,
        "min_seeders": 1,
        "proxy": ""
    },
    "qbittorrent": {
        "host": "http://127.0.0.1:8080",
        "username": "admin",
        "password": "adminadmin",
        "category": "Movie"
    }
}


def load_config() -> Dict[str, Any]:
    """读取 config.json，若不存在则创建默认配置；自动补全缺失键"""
    if not os.path.exists(CONFIG_FILE):
        save_config(DEFAULT_CONFIG)
        return DEFAULT_CONFIG.copy()

    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            cfg = json.load(f)

        # 增量补全缺失的配置项
        updated = False
        if "hide_jav" not in cfg:
            cfg["hide_jav"] = DEFAULT_CONFIG["hide_jav"]
            updated = True
        if "indexers" not in cfg:
            cfg["indexers"] = DEFAULT_CONFIG["indexers"]
            updated = True
        else:
            for k, v in DEFAULT_CONFIG["indexers"].items():
                if k not in cfg["indexers"]:
                    cfg["indexers"][k] = v
                    updated = True

        if "search" not in cfg:
            cfg["search"] = DEFAULT_CONFIG["search"]
            updated = True
        else:
            for k, v in DEFAULT_CONFIG["search"].items():
                if k not in cfg["search"]:
                    cfg["search"][k] = v
                    updated = True

        if "qbittorrent" not in cfg:
            cfg["qbittorrent"] = dict(DEFAULT_CONFIG["qbittorrent"])
            updated = True
        else:
            for k, v in DEFAULT_CONFIG["qbittorrent"].items():
                if k not in cfg["qbittorrent"]:
                    cfg["qbittorrent"][k] = v
                    updated = True

        if updated:
            save_config(cfg)
        return cfg
    except Exception as e:
        print(f"读取配置文件失败，使用默认配置: {e}")
        return DEFAULT_CONFIG.copy()


def save_config(cfg: Dict[str, Any]) -> bool:
    """持久化保存配置到 config.json"""
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        print(f"保存配置文件失败: {e}")
        return False


def test_indexer_connection(
    indexer_key: str,
    url: str,
    proxy: str = "",
    api_key: str = "",
) -> Tuple[bool, int, str]:
    """
    测试单个站点或 API 镜像的连通性与响应延时
    返回: (是否成功, 延时毫秒, 状态说明)
    """
    clean_url = url.strip()
    if not clean_url:
        return False, 0, "未配置请求地址"

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    }
    proxies = {"http": proxy, "https": proxy} if proxy else None

    # 针对不同站点的连通性探针地址
    test_target = clean_url
    if indexer_key == "apibay" and "q.php" in clean_url:
        test_target = f"{clean_url}?q=test&cat=200"
    elif indexer_key == "solidtorrents" and "api/v1/search" in clean_url:
        test_target = f"{clean_url}?q=test"
    elif indexer_key == "nyaa" and "rss" in clean_url:
        test_target = f"{clean_url}&q=test"
    elif indexer_key == "sukebei":
        test_target = f"{clean_url}/?page=rss&q=test"
    elif indexer_key == "torznab":
        sep = "&" if "?" in clean_url else "?"
        key_q = f"&apikey={api_key.strip()}" if api_key.strip() else ""
        test_target = f"{clean_url}{sep}t=caps{key_q}"

    start_time = time.time()
    try:
        resp = requests.get(test_target, headers=headers, proxies=proxies, timeout=6)
        elapsed_ms = int((time.time() - start_time) * 1000)
        if resp.status_code in (200, 301, 302):
            return True, elapsed_ms, f"连接成功 (HTTP {resp.status_code})"
        else:
            return False, elapsed_ms, f"响应异常 (HTTP {resp.status_code})"
    except requests.exceptions.Timeout:
        return False, 6000, "连接超时 (Timeout > 6s)"
    except requests.exceptions.SSLError as e:
        return False, 0, f"SSL 握手失败: {e.__class__.__name__}"
    except Exception as e:
        return False, 0, f"连接失败: {str(e)}"

"""Acquire domain configuration store, indexer connectivity probing, and idempotent legacy import."""

from __future__ import annotations

from copy import deepcopy
import json
import logging
import os
from pathlib import Path
import shutil
import time
from typing import Any

import requests

logger = logging.getLogger("spatial_album.acquire.config")

DEFAULT_ACQUIRE_CONFIG: dict[str, Any] = {
    "hide_jav": False,
    "indexers": {
        "apibay": {
            "name": "ThePirateBay (Apibay)",
            "type": "thepiratebay",
            "enabled": True,
            "url": "https://apibay.org/q.php",
            "description": "全球最大BT站镜像API，欧美电影与高码蓝光资源极其丰富",
        },
        "solidtorrents": {
            "name": "SolidTorrents / BitSearch",
            "type": "solidtorrents",
            "enabled": True,
            "url": "https://solidtorrents.to/api/v1/search",
            "description": "聚合BT搜索引擎API，涵盖多种影视资源",
        },
        "nyaa": {
            "name": "Nyaa (动漫/亚洲电影)",
            "type": "nyaa",
            "enabled": True,
            "url": "https://nyaa.si/?page=rss",
            "description": "亚洲电影、动漫剧场版、日韩影片首发站",
        },
        "acgnx": {
            "name": "末日动漫 ACGNX (全年代/合集)",
            "type": "acgnx",
            "enabled": True,
            "url": "https://share.acgnx.se/rss.xml",
            "description": "简体/繁体中文动漫资源库，完结旧番与 BDRip 合集极丰富",
        },
        "mikan": {
            "name": "蜜柑计划 Mikan (当季新番)",
            "type": "mikan",
            "enabled": True,
            "url": "https://mikanani.me/RSS/Search",
            "description": "国内当季新番字幕组首发站，支持 .torrent 种子直推",
        },
        "sukebei": {
            "name": "Sukebei (Nyaa JAV专属)",
            "type": "sukebei",
            "enabled": True,
            "url": "https://sukebei.nyaa.si",
            "description": "JAV番号磁力专属检索站",
        },
        "torznab": {
            "name": "Jackett / Prowlarr 聚合器",
            "type": "torznab",
            "enabled": False,
            "url": "",
            "api_key": "",
            "description": "接入自建 Jackett 或 Prowlarr，可聚合搜索上百个国内外私有/公网PT与BT站",
        },
    },
    "search": {
        "timeout": 10,
        "prefer_chinese": True,
        "min_seeders": 1,
        "proxy": "",
    },
    "downloader": {
        "default": "aria2",
    },
    "qbittorrent": {
        "host": "http://127.0.0.1:8080",
        "username": "admin",
        "password": "adminadmin",
        "category": "Movie",
    },
    "torrserver": {
        "host": "http://127.0.0.1:8095",
        "enabled": True,
    },
}

_HISTORY_FILE_NAMES = (
    "movie_history.csv",
    "all_history.csv",
    "all_magnets_history.txt",
    "organize_tasks.json",
)


def _normalize_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    cfg = deepcopy(DEFAULT_ACQUIRE_CONFIG)
    if not isinstance(raw, dict):
        return cfg
    if "hide_jav" in raw:
        cfg["hide_jav"] = bool(raw["hide_jav"])
    for section in ("indexers", "search", "downloader", "qbittorrent", "torrserver"):
        incoming = raw.get(section)
        if not isinstance(incoming, dict):
            continue
        if section == "indexers":
            for k, v in incoming.items():
                if isinstance(v, dict) and isinstance(cfg["indexers"].get(k), dict):
                    cfg["indexers"][k] = {**cfg["indexers"][k], **v}
                elif isinstance(v, dict):
                    cfg["indexers"][k] = dict(v)
        else:
            cfg[section] = {**cfg[section], **incoming}
    return cfg


class AcquireConfigStore:
    """Persist acquire indexer/downloader config under `data_dir` with idempotent legacy import."""

    def __init__(self, data_dir: Path, *, legacy_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.config_file = self.data_dir / "acquire_config.json"
        self.history_dir = self.data_dir / "acquire_history"
        env_legacy = os.environ.get("SPATIAL_LEGACY_HUB_DIR", "").strip()
        if legacy_dir is not None:
            self.legacy_dir = Path(legacy_dir)
        elif env_legacy:
            self.legacy_dir = Path(env_legacy)
        else:
            self.legacy_dir = Path("/vol1/1000/tools/media-organizer")

    def import_legacy_if_needed(self) -> dict[str, Any]:
        """Idempotently migrate legacy 8090 `config.json` and `history/` without overwriting existing files."""
        self.history_dir.mkdir(parents=True, exist_ok=True)
        imported_config = False
        imported_files: list[str] = []

        if not self.legacy_dir.is_dir():
            return {"imported_config": False, "imported_files": []}

        legacy_cfg = self.legacy_dir / "config.json"
        if not self.config_file.is_file() and legacy_cfg.is_file():
            try:
                raw = json.loads(legacy_cfg.read_text(encoding="utf-8"))
                normalized = _normalize_config(raw)
                self._write_atomic(normalized)
                imported_config = True
                logger.info("Imported legacy 8090 config from %s -> %s", legacy_cfg, self.config_file)
            except Exception as exc:
                logger.warning("Failed importing legacy config %s: %s", legacy_cfg, exc)

        legacy_hist_dir = self.legacy_dir / "history"
        if legacy_hist_dir.is_dir():
            for fname in _HISTORY_FILE_NAMES:
                src = legacy_hist_dir / fname
                dst = self.history_dir / fname
                if src.is_file() and not dst.exists():
                    try:
                        shutil.copy2(src, dst)
                        imported_files.append(fname)
                    except OSError as exc:
                        logger.warning("Failed importing legacy history %s: %s", src, exc)

        legacy_magnets = self.legacy_dir / "magnets.txt"
        dst_magnets = self.history_dir / "magnets.txt"
        if legacy_magnets.is_file() and not dst_magnets.exists():
            try:
                shutil.copy2(legacy_magnets, dst_magnets)
                imported_files.append("magnets.txt")
            except OSError as exc:
                logger.warning("Failed importing legacy magnets.txt: %s", exc)

        return {"imported_config": imported_config, "imported_files": imported_files}

    def _write_atomic(self, cfg: dict[str, Any]) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.config_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.config_file)

    def load(self, *, hide_jav: bool | None = None) -> dict[str, Any]:
        self.import_legacy_if_needed()
        raw: dict[str, Any] = {}
        if self.config_file.is_file():
            try:
                loaded = json.loads(self.config_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    raw = loaded
            except Exception as exc:
                logger.warning("Failed reading %s, falling back to defaults: %s", self.config_file, exc)
        else:
            self._write_atomic(deepcopy(DEFAULT_ACQUIRE_CONFIG))
        cfg = _normalize_config(raw)
        if hide_jav is not None:
            cfg["hide_jav"] = bool(hide_jav)
        return cfg

    def save(self, new_cfg: dict[str, Any]) -> dict[str, Any]:
        normalized = _normalize_config(new_cfg)
        self._write_atomic(normalized)
        return normalized

    def patch(self, patch_dict: dict[str, Any]) -> dict[str, Any]:
        cur = self.load()
        for k, v in patch_dict.items():
            if isinstance(v, dict) and isinstance(cur.get(k), dict):
                merged = {**cur[k], **v}
                if k == "indexers":
                    for ik, iv in v.items():
                        if isinstance(iv, dict) and isinstance(cur["indexers"].get(ik), dict):
                            merged[ik] = {**cur["indexers"][ik], **iv}
                cur[k] = merged
            else:
                cur[k] = v
        return self.save(cur)


def test_indexer_connection(
    indexer_key: str,
    url: str,
    proxy: str = "",
    api_key: str = "",
) -> tuple[bool, int, str]:
    """Probe single indexer or Torznab mirror connectivity and latency in milliseconds."""
    clean_url = str(url or "").strip()
    if not clean_url:
        return False, 0, "未配置请求地址"

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
    }
    proxies = {"http": proxy, "https": proxy} if proxy else None

    test_target = clean_url
    if indexer_key == "apibay" and "q.php" in clean_url:
        test_target = f"{clean_url}?q=test&cat=200"
    elif indexer_key == "solidtorrents" and "api/v1/search" in clean_url:
        test_target = f"{clean_url}?q=test"
    elif indexer_key == "nyaa" and "rss" in clean_url:
        test_target = f"{clean_url}&q=test"
    elif indexer_key == "acgnx":
        sep = "&" if "?" in clean_url else "?"
        test_target = f"{clean_url}{sep}keyword=test"
    elif indexer_key == "mikan":
        sep = "&" if "?" in clean_url else "?"
        test_target = f"{clean_url}{sep}searchstr=test"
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
        return False, elapsed_ms, f"响应异常 (HTTP {resp.status_code})"
    except requests.exceptions.Timeout:
        return False, 6000, "连接超时 (Timeout > 6s)"
    except requests.exceptions.SSLError as exc:
        return False, 0, f"SSL 握手失败: {exc.__class__.__name__}"
    except Exception as exc:
        return False, 0, f"连接失败: {exc}"

"""把整理域接到已有的库/刮削能力上：番号索引、识别函数、刮削回调。

这三个函数是 `plan_inbox` / `apply_plan` 的"外设"，放在这里而不是 planner 里，
是为了让 planner 保持纯逻辑、可单测；路由与后台轮询都从这里取。
"""

from __future__ import annotations

import logging
from pathlib import Path
import sqlite3
from typing import Any

from .naming import parse_jav
from .series_planner import normalize_show_key

logger = logging.getLogger("spatial_album.library.hooks")

_IN_CHUNK = 400


def jav_code_index(movie_store: Any) -> dict[str, str]:
    """`番号 → library_id`：判断"这个番号是不是已经在某个 JAV 库里了"。"""
    db_path = getattr(movie_store, "db_path", None)
    if not db_path or not Path(str(db_path)).is_file():
        return {}
    try:
        libs = [str(lib.get("library_id")) for lib in movie_store.list_libraries() if str(lib.get("category") or "").lower() == "jav"]
    except Exception:  # noqa: BLE001
        return {}
    if not libs:
        return {}
    out: dict[str, str] = {}
    placeholders = ",".join("?" for _ in libs)
    conn = sqlite3.connect(str(db_path), timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        for row in conn.execute(
            f"SELECT library_id, title, folder_path FROM movies WHERE library_id IN ({placeholders})",
            libs,
        ):
            code = ""
            parsed = parse_jav(row["title"] or "")
            if parsed:
                code = parsed[1]
            else:
                parsed = parse_jav(Path(row["folder_path"] or "").name)
                code = parsed[1] if parsed else ""
            if not code:
                continue
            out.setdefault(code.upper(), str(row["library_id"]))
    finally:
        conn.close()
    return out


def existing_series_index(movie_store: Any) -> dict[str, Path]:
    """`标准化剧名 → 剧集根目录`：供收件箱离线匹配库内已有剧集/番剧，免 TMDB 即可追加新集。"""
    db_path = getattr(movie_store, "db_path", None)
    if not db_path or not Path(str(db_path)).is_file():
        return {}
    try:
        series_libs = {
            str(lib.get("library_id"))
            for lib in movie_store.list_libraries()
            if str(lib.get("category") or "").lower() in ("series", "anime")
        }
    except Exception:  # noqa: BLE001
        return {}
    out: dict[str, Path] = {}
    conn = sqlite3.connect(str(db_path), timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        for row in conn.execute(
            "SELECT library_id, category_override, title, original_title, folder_path FROM movies"
        ):
            lib_id = str(row["library_id"] or "")
            cat_ov = str(row["category_override"] or "").lower()
            if lib_id not in series_libs and cat_ov not in ("series", "anime"):
                continue
            folder = Path(str(row["folder_path"] or ""))
            if not folder.is_dir():
                continue
            for raw_name in (row["title"], row["original_title"], folder.name):
                key = normalize_show_key(str(raw_name or ""))
                if key:
                    out.setdefault(key, folder)
    finally:
        conn.close()
    return out


def build_search_fn(store: Any):
    """电影识别：复用影视墙的候选搜索与打分（TMDB 为主，多源兜底）。"""
    try:
        from spatial_album.scraper_and_subs import ScraperConfig, search_network_candidates
    except Exception:  # noqa: BLE001
        return None
    try:
        cfg = ScraperConfig.from_settings(
            store.get_settings(),
            asset_cache_dir=str(getattr(store, "media_cache_dir", "")),
        )
    except Exception:  # noqa: BLE001
        cfg = None

    def search(title: str, year: str, media_hint: str = "movie") -> list[dict[str, Any]]:
        return search_network_candidates(
            title,
            year,
            source="auto",
            media_hint=media_hint,
            year_hint=year,
            config=cfg,
        )

    return search


def build_scrape_fn(store: Any):
    """搬完立刻写 nfo / 海报：用识别结果落盘，随后 rescan 会把元数据读进库。"""
    try:
        from spatial_album.scraper_and_subs import ScraperConfig, apply_candidate_to_folder
    except Exception:  # noqa: BLE001
        return None
    try:
        cfg = ScraperConfig.from_settings(
            store.get_settings(),
            asset_cache_dir=str(getattr(store, "media_cache_dir", "")),
        )
    except Exception:  # noqa: BLE001
        cfg = None

    def scrape(folder: Path, video: Path, candidate: dict[str, Any], previous_nfo: str = "") -> dict[str, Any]:
        return apply_candidate_to_folder(
            Path(folder),
            Path(video),
            candidate,
            is_root_file=False,
            previous_nfo=previous_nfo,
            config=cfg,
        )

    return scrape

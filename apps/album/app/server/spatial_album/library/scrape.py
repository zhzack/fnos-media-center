"""刮削步骤：给缺 nfo / 海报的条目补元数据（可选，慢，依赖网络与代理）。"""

from __future__ import annotations

from pathlib import Path
import sqlite3
from typing import Any

from .naming import parse_jav


def _targets(db_path: str | Path, library_id: str, limit: int) -> list[dict[str, Any]]:
    conn = sqlite3.connect(str(db_path), timeout=20)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """
            SELECT movie_id, title, folder_path, primary_video_path, poster_path, fanart_path, nfo_path
            FROM movies WHERE library_id=? ORDER BY movie_id
            """,
            (library_id,),
        ).fetchall()
    finally:
        conn.close()
    out = []
    for row in rows:
        poster = Path(row["poster_path"] or "")
        nfo = Path(row["nfo_path"] or "")
        if poster.is_file() and nfo.is_file():
            continue
        primary = Path(row["primary_video_path"] or "")
        if not primary.is_file():
            continue
        out.append(dict(row))
        if len(out) >= max(1, limit):
            break
    return out


def scrape_missing(
    store: Any,
    library_id: str,
    *,
    limit: int = 40,
    jav_only: bool | None = None,
) -> dict[str, Any]:
    """对缺图/缺 nfo 的条目逐个刮削。返回逐条结果，不改路径。

    `jav_only=None` 时按库的 category 自动判断：JAV 库查番号，其它库查片名。
    """
    from spatial_album.scraper_and_subs import (
        ScraperConfig,
        apply_candidate_to_folder,
        search_network_candidates,
    )

    if jav_only is None:
        cat = ""
        try:
            for lib in store.list_libraries():
                if str(lib.get("library_id")) == library_id:
                    cat = str(lib.get("category") or "").lower()
                    break
        except Exception:  # noqa: BLE001
            cat = ""
        jav_only = cat == "jav"

    db_path = Path(store.db_path)
    cfg = ScraperConfig.from_settings(
        store.get_settings(),
        asset_cache_dir=str(getattr(store, "media_cache_dir", "")),
    )
    report: dict[str, Any] = {"library_id": library_id, "attempted": 0, "ok": 0, "failed": [], "skipped": 0}
    for row in _targets(db_path, library_id, limit):
        primary = Path(row["primary_video_path"])
        folder = Path(row["folder_path"])
        if folder.is_file():
            folder = folder.parent
        parsed = parse_jav(folder.name) or parse_jav(primary.stem)
        if jav_only and not parsed:
            report["skipped"] += 1
            continue
        query = parsed[1] if parsed else (row["title"] or primary.stem)
        report["attempted"] += 1
        try:
            cands = search_network_candidates(query, source="jav" if parsed else "auto", media_hint="jav" if parsed else "", config=cfg)
            if not cands:
                report["failed"].append({"movie_id": row["movie_id"], "query": query, "reason": "无匹配结果"})
                continue
            meta = apply_candidate_to_folder(
                folder,
                primary,
                cands[0],
                is_root_file=False,
                previous_nfo=str(row["nfo_path"] or ""),
                config=cfg,
            )
            store.update_movie_metadata(row["movie_id"], meta)
            report["ok"] += 1
        except Exception as exc:  # noqa: BLE001 - 单条失败继续
            report["failed"].append({"movie_id": row["movie_id"], "query": query, "reason": f"{exc.__class__.__name__}: {exc}"})
    return report

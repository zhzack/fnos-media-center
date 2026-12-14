"""刮削步骤：给缺 nfo / 海报的条目补元数据（可选，慢，依赖网络与代理）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from spatial_album.platform.db import open_sqlite

from .naming import parse_jav


def _targets(db_path: str | Path, library_id: str, limit: int) -> list[dict[str, Any]]:
    conn = open_sqlite(db_path, timeout=20.0)
    try:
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
        extract_year_hint,
        pick_auto_candidate,
        search_network_candidates,
    )

    lib_cat = ""
    try:
        for lib in store.list_libraries():
            if str(lib.get("library_id")) == library_id:
                lib_cat = str(lib.get("category") or "").lower()
                break
    except Exception:  # noqa: BLE001
        lib_cat = ""
    if jav_only is None:
        jav_only = lib_cat == "jav"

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
        # 优先使用目录名/文件名，避免被历史错刮的 title 误导
        raw_name = folder.name if not Path(row["folder_path"]).is_file() else primary.stem
        query = parsed[1] if parsed else (raw_name or row["title"] or primary.stem)
        m_hint = "jav" if parsed else (lib_cat or "movie")
        y_hint = "" if parsed else extract_year_hint(query)
        report["attempted"] += 1
        try:
            cands = search_network_candidates(
                query,
                source="jav" if parsed else "auto",
                media_hint=m_hint,
                year_hint=y_hint,
                config=cfg,
            )
            picked, reject = pick_auto_candidate(cands, target_year=y_hint, media_hint=m_hint)
            if not picked:
                report["failed"].append({"movie_id": row["movie_id"], "query": query, "reason": reject})
                continue
            meta = apply_candidate_to_folder(
                folder,
                primary,
                picked,
                is_root_file=False,
                previous_nfo=str(row["nfo_path"] or ""),
                config=cfg,
            )
            store.update_movie_metadata(row["movie_id"], meta)
            report["ok"] += 1
        except Exception as exc:  # noqa: BLE001 - 单条失败继续
            report["failed"].append({"movie_id": row["movie_id"], "query": query, "reason": f"{exc.__class__.__name__}: {exc}"})
    return report

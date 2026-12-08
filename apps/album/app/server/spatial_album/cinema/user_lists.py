"""User-scoped lists: ignored paths, playlist, watch progress, search history, watchlist, and merges."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
from pathlib import Path
import sqlite3
from typing import Any
import uuid

from spatial_album.cinema.parsing import _utc_now

logger = logging.getLogger("spatial_album.movies")

def norm_path_key(path_str: str) -> str:
    norm = os.path.normpath(str(path_str or "").strip())
    return norm.lower() if os.name == "nt" else norm

def load_ignored_paths(store: Any) -> set[str]:
    if not store.ignored_paths_file.is_file():
        return set()
    try:
        raw = json.loads(store.ignored_paths_file.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return {store._norm_path_key(x) for x in raw if str(x or "").strip()}
    except Exception as exc:
        logger.debug("Ignored failure in load_ignored_paths: %s", exc)
    return set()

def save_ignored_paths_list(store: Any, entries: list[str]) -> None:
    tmp = store.ignored_paths_file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(store.ignored_paths_file)

def add_ignored_path(store: Any, folder_path: str) -> None:
    if not folder_path:
        return
    with store._lock:
        existing: list[str] = []
        if store.ignored_paths_file.is_file():
            try:
                raw = json.loads(store.ignored_paths_file.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    existing = [str(x) for x in raw if str(x or "").strip()]
            except Exception:
                existing = []
        keys = {store._norm_path_key(x) for x in existing}
        k = store._norm_path_key(folder_path)
        if k not in keys:
            existing.append(os.path.normpath(folder_path))
            store._save_ignored_paths_list(existing)

def list_ignored_paths(store: Any) -> list[str]:
    with store._lock:
        if not store.ignored_paths_file.is_file():
            return []
        try:
            raw = json.loads(store.ignored_paths_file.read_text(encoding="utf-8"))
            return [str(x) for x in raw if str(x or "").strip()] if isinstance(raw, list) else []
        except Exception:
            return []

def unignore_path(store: Any, folder_path: str) -> bool:
    target_key = store._norm_path_key(folder_path)
    with store._lock:
        cur = store.list_ignored_paths()
        kept = [x for x in cur if store._norm_path_key(x) != target_key]
        if len(kept) == len(cur):
            return False
        store._save_ignored_paths_list(kept)
        return True

def clear_ignored_paths(store: Any) -> int:
    with store._lock:
        cur = store.list_ignored_paths()
        if cur:
            store._save_ignored_paths_list([])
        return len(cur)

def list_playlist(store: Any, *, exclude_jav: bool = False) -> list[dict[str, Any]]:
    with store._lock, store._connect() as conn:
        if not exclude_jav:
            rows = conn.execute("SELECT * FROM playlist_items ORDER BY sort_order ASC, created_at ASC").fetchall()
        else:
            rows = conn.execute(
                """
                SELECT pi.*
                FROM playlist_items pi
                LEFT JOIN movies m ON pi.media_kind = 'movie' AND m.movie_id = pi.media_id
                LEFT JOIN movie_libraries ml ON ml.library_id = m.library_id
                WHERE pi.media_kind != 'movie'
                   OR m.movie_id IS NULL
                   OR LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category, 'movie')) != 'jav'
                ORDER BY pi.sort_order ASC, pi.created_at ASC
                """
            ).fetchall()
    return [dict(r) for r in rows]

def add_playlist_item(store: Any,
    *,
    media_kind: str,
    media_id: int,
    episode_index: int = 0,
    title: str,
    subtitle: str = "",
    video_path: str = "",
    thumb_url: str = "",
) -> dict[str, Any]:
    now = _utc_now()
    with store._lock, store._connect() as conn:
        dup = conn.execute(
            "SELECT * FROM playlist_items WHERE media_kind = ? AND media_id = ? AND episode_index = ?",
            (media_kind, media_id, episode_index),
        ).fetchone()
        if dup:
            return dict(dup)
        max_ord = conn.execute("SELECT COALESCE(MAX(sort_order), 0) FROM playlist_items").fetchone()[0]
        item_id = f"pl_{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO playlist_items (item_id, media_kind, media_id, episode_index, title, subtitle, video_path, thumb_url, sort_order, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (item_id, media_kind, media_id, episode_index, title, subtitle, video_path, thumb_url, int(max_ord) + 1, now),
        )
        row = conn.execute("SELECT * FROM playlist_items WHERE item_id = ?", (item_id,)).fetchone()
    return dict(row) if row else {}

def remove_playlist_item(store: Any, item_id: str) -> bool:
    with store._lock, store._connect() as conn:
        cur = conn.execute("DELETE FROM playlist_items WHERE item_id = ?", (item_id,))
        return cur.rowcount > 0

def clear_playlist(store: Any) -> int:
    with store._lock, store._connect() as conn:
        cur = conn.execute("DELETE FROM playlist_items")
        return cur.rowcount

def save_watch_progress(store: Any,
    movie_id: int,
    *,
    video_path: str,
    position_sec: float,
    duration_sec: float,
    completed: bool | None = None,
) -> dict[str, Any]:
    is_done = completed if completed is not None else (duration_sec > 0 and position_sec >= duration_sec * 0.92)
    now = _utc_now()
    with store._lock, store._connect() as conn:
        conn.execute(
            """
            INSERT INTO watch_history (movie_id, video_path, position_sec, duration_sec, completed, last_watched_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(movie_id) DO UPDATE SET
                video_path = excluded.video_path,
                position_sec = excluded.position_sec,
                duration_sec = CASE WHEN excluded.duration_sec > 0 THEN excluded.duration_sec ELSE watch_history.duration_sec END,
                completed = excluded.completed,
                last_watched_at = excluded.last_watched_at
            """,
            (movie_id, video_path, max(0.0, position_sec), max(0.0, duration_sec), 1 if is_done else 0, now),
        )
        if video_path:
            ep_store = store._read_json_dict(store.episode_progress_file)
            ep_map = ep_store.get("episodes") if isinstance(ep_store.get("episodes"), dict) else {}
            prev_ep = ep_map.get(video_path) if isinstance(ep_map.get(video_path), dict) else {}
            eff_dur = max(0.0, duration_sec) if duration_sec > 0 else float(prev_ep.get("duration_sec") or 0.0)
            ep_map[video_path] = {
                "position_sec": round(max(0.0, position_sec), 1),
                "duration_sec": round(eff_dur, 1),
                "percent": round(min(100.0, (position_sec / eff_dur) * 100.0), 1) if eff_dur > 0 else (100.0 if is_done else 0.0),
                "completed": bool(is_done),
                "updated_at": now,
            }
            ep_store["episodes"] = ep_map
            store._write_json_dict(store.episode_progress_file, ep_store)
    return {"movie_id": movie_id, "position_sec": position_sec, "duration_sec": duration_sec, "completed": is_done, "last_watched_at": now}

def set_skip_intro(store: Any, movie_id: int, seconds: int) -> int:
    val = max(0, min(int(seconds), 600))
    with store._lock:
        ep_store = store._read_json_dict(store.episode_progress_file)
        skip_map = ep_store.get("skip_intro") if isinstance(ep_store.get("skip_intro"), dict) else {}
        skip_map[str(movie_id)] = val
        ep_store["skip_intro"] = skip_map
        store._write_json_dict(store.episode_progress_file, ep_store)
    return val

def read_json_list(store: Any, path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [x for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []
    except Exception as exc:
        logger.warning("读取旧 JSON 列表失败 %s: %s", path, exc)
        return []


def write_json_list(store: Any, path: Path, items: list[dict[str, Any]]) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def is_json_migrated(conn: sqlite3.Connection, cache_key: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM scrape_cache WHERE cache_kind = 'json_migrated' AND cache_key = ?",
        (cache_key,),
    ).fetchone()
    return row is not None


def mark_json_migrated(conn: sqlite3.Connection, cache_key: str) -> None:
    now = _utc_now()
    conn.execute(
        """
        INSERT INTO scrape_cache (cache_kind, cache_key, query_norm, source, payload_json, hit_count, created_at, updated_at)
        VALUES ('json_migrated', ?, '', 'migration', '{}', 0, ?, ?)
        ON CONFLICT(cache_kind, cache_key) DO UPDATE SET updated_at = excluded.updated_at
        """,
        (cache_key, now, now),
    )


def _decode_json_field(raw: Any, default: Any) -> Any:
    if not isinstance(raw, str) or not raw:
        return default
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, type(default)) else default
    except Exception as exc:
        logger.warning("解析 JSON 字段失败: %s", exc)
        return default


def _ensure_search_history_migrated(store: Any, conn: sqlite3.Connection) -> None:
    if is_json_migrated(conn, "cinema_search_history"):
        return
    if not store.search_history_file.is_file():
        return
    legacy = read_json_list(store, store.search_history_file)
    now = _utc_now()
    for raw in reversed(legacy[:30]):
        q = str(raw.get("query") or "").strip()
        if not q:
            continue
        stype = str(raw.get("search_type") or "movie").strip().lower() or "movie"
        qkey = f"{stype}:{q.lower()}"
        eid = str(raw.get("id") or hashlib.sha1(qkey.encode("utf-8")).hexdigest()[:12])
        meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
        results = raw.get("results") if isinstance(raw.get("results"), list) else []
        results = results[:15]
        conn.execute(
            """
            INSERT OR IGNORE INTO cinema_search_history
            (entry_id, search_type, query, query_key, result_count, meta_json, results_json, searched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                eid,
                stype,
                q,
                qkey,
                int(raw.get("result_count") or len(results)),
                json.dumps(meta, ensure_ascii=False),
                json.dumps(results, ensure_ascii=False),
                str(raw.get("searched_at") or now),
            ),
        )
    mark_json_migrated(conn, "cinema_search_history")


def _search_history_rows(conn: sqlite3.Connection, *, exclude_jav: bool = False) -> list[dict[str, Any]]:
    where_sql = "WHERE LOWER(search_type) != 'jav'" if exclude_jav else ""
    rows = conn.execute(
        f"""
        SELECT entry_id, search_type, query, result_count, meta_json, results_json, searched_at
        FROM cinema_search_history
        {where_sql}
        ORDER BY searched_at DESC, rowid DESC
        """
    ).fetchall()
    return [
        {
            "id": str(r["entry_id"]),
            "query": str(r["query"]),
            "search_type": str(r["search_type"]),
            "result_count": int(r["result_count"] or 0),
            "meta": _decode_json_field(r["meta_json"], {}),
            "results": _decode_json_field(r["results_json"], []),
            "searched_at": str(r["searched_at"]),
        }
        for r in rows
    ]


def list_search_history(store: Any, *, exclude_jav: bool = False) -> list[dict[str, Any]]:
    with store._lock, contextlib.closing(store._connect()) as conn, conn:
        _ensure_search_history_migrated(store, conn)
        return _search_history_rows(conn, exclude_jav=exclude_jav)


def record_search_history(store: Any, entry: dict[str, Any]) -> list[dict[str, Any]]:
    q = str(entry.get("query") or "").strip()
    if not q:
        return store.list_search_history()
    stype = str(entry.get("search_type") or "movie").lower()
    key = f"{stype}:{q.lower()}"
    now = _utc_now()
    eid = str(entry.get("id") or hashlib.sha1(key.encode("utf-8")).hexdigest()[:12])
    meta = entry.get("meta") if isinstance(entry.get("meta"), dict) else {}
    results = list(entry.get("results") or [])[:15]
    rcount = int(entry.get("result_count") or len(entry.get("results") or []))
    searched_at = str(entry.get("searched_at") or now)
    with store._lock, contextlib.closing(store._connect()) as conn, conn:
        _ensure_search_history_migrated(store, conn)
        mark_json_migrated(conn, "cinema_search_history")
        conn.execute(
            "DELETE FROM cinema_search_history WHERE query_key = ? OR entry_id = ?",
            (key, eid),
        )
        conn.execute(
            """
            INSERT INTO cinema_search_history
            (entry_id, search_type, query, query_key, result_count, meta_json, results_json, searched_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                eid,
                stype,
                q,
                key,
                rcount,
                json.dumps(meta, ensure_ascii=False),
                json.dumps(results, ensure_ascii=False),
                searched_at,
            ),
        )
        conn.execute(
            """
            DELETE FROM cinema_search_history
            WHERE entry_id NOT IN (
                SELECT entry_id FROM cinema_search_history
                ORDER BY searched_at DESC, rowid DESC
                LIMIT 30
            )
            """
        )
        return _search_history_rows(conn)


def delete_search_history(store: Any, entry_id: str = "") -> list[dict[str, Any]]:
    with store._lock, contextlib.closing(store._connect()) as conn, conn:
        if not entry_id:
            conn.execute("DELETE FROM cinema_search_history")
            mark_json_migrated(conn, "cinema_search_history")
            return []
        _ensure_search_history_migrated(store, conn)
        mark_json_migrated(conn, "cinema_search_history")
        conn.execute("DELETE FROM cinema_search_history WHERE entry_id = ?", (entry_id,))
        return _search_history_rows(conn)


def read_json_dict(store: Any, path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception as exc:
        logger.warning("读取 JSON 字典失败 %s: %s", path, exc)
        return {}


def write_json_dict(store: Any, path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _ensure_watchlist_migrated(store: Any, conn: sqlite3.Connection) -> None:
    if is_json_migrated(conn, "cinema_watchlist"):
        return
    if not store.watchlist_file.is_file():
        return
    legacy = read_json_list(store, store.watchlist_file)
    now = _utc_now()
    for raw in reversed(legacy[:200]):
        title = str(raw.get("title") or "").strip()
        if not title:
            continue
        mtype = str(raw.get("media_type") or "movie").strip().lower() or "movie"
        tmdb_id = int(raw.get("tmdb_id") or 0)
        default_id = f"tmdb_{mtype}_{tmdb_id}" if tmdb_id > 0 else hashlib.sha1(f"{mtype}:{title.lower()}".encode("utf-8")).hexdigest()[:12]
        wid = str(raw.get("id") or default_id)
        conn.execute(
            """
            INSERT OR IGNORE INTO cinema_watchlist
            (item_id, tmdb_id, media_type, title, original_title, year, rating, poster_url, overview, added_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                wid,
                tmdb_id,
                mtype,
                title,
                str(raw.get("original_title") or "").strip(),
                str(raw.get("year") or "").strip(),
                float(raw.get("rating") or 0.0),
                str(raw.get("poster_url") or "").strip(),
                str(raw.get("overview") or "").strip(),
                str(raw.get("added_at") or now),
            ),
        )
    mark_json_migrated(conn, "cinema_watchlist")


def _watchlist_rows(conn: sqlite3.Connection, *, exclude_jav: bool = False) -> list[dict[str, Any]]:
    where_sql = "WHERE LOWER(media_type) != 'jav'" if exclude_jav else ""
    rows = conn.execute(
        f"""
        SELECT item_id, tmdb_id, media_type, title, original_title, year, rating, poster_url, overview, added_at
        FROM cinema_watchlist
        {where_sql}
        ORDER BY added_at DESC, rowid DESC
        """
    ).fetchall()
    return [
        {
            "id": str(r["item_id"]),
            "tmdb_id": int(r["tmdb_id"] or 0),
            "media_type": str(r["media_type"]),
            "title": str(r["title"]),
            "original_title": str(r["original_title"] or ""),
            "year": str(r["year"] or ""),
            "rating": float(r["rating"] or 0.0),
            "poster_url": str(r["poster_url"] or ""),
            "overview": str(r["overview"] or ""),
            "added_at": str(r["added_at"]),
        }
        for r in rows
    ]


def list_watchlist(store: Any, *, exclude_jav: bool = False) -> list[dict[str, Any]]:
    with store._lock, contextlib.closing(store._connect()) as conn, conn:
        _ensure_watchlist_migrated(store, conn)
        return _watchlist_rows(conn, exclude_jav=exclude_jav)


def add_watchlist_item(store: Any, payload: dict[str, Any]) -> dict[str, Any]:
    title = str(payload.get("title") or "").strip()
    if not title:
        raise ValueError("片名不能为空")
    mtype = str(payload.get("media_type") or "movie").strip().lower()
    tmdb_id = int(payload.get("tmdb_id") or 0)
    wid = str(payload.get("id") or (f"tmdb_{mtype}_{tmdb_id}" if tmdb_id > 0 else hashlib.sha1(f"{mtype}:{title.lower()}".encode("utf-8")).hexdigest()[:12]))
    now = _utc_now()
    item = {
        "id": wid,
        "tmdb_id": tmdb_id,
        "media_type": mtype,
        "title": title,
        "original_title": str(payload.get("original_title") or "").strip(),
        "year": str(payload.get("year") or "").strip(),
        "rating": float(payload.get("rating") or 0.0),
        "poster_url": str(payload.get("poster_url") or "").strip(),
        "overview": str(payload.get("overview") or "").strip(),
        "added_at": str(payload.get("added_at") or now),
    }
    with store._lock, contextlib.closing(store._connect()) as conn, conn:
        _ensure_watchlist_migrated(store, conn)
        mark_json_migrated(conn, "cinema_watchlist")
        conn.execute("DELETE FROM cinema_watchlist WHERE item_id = ?", (wid,))
        conn.execute(
            """
            INSERT INTO cinema_watchlist
            (item_id, tmdb_id, media_type, title, original_title, year, rating, poster_url, overview, added_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item["id"],
                item["tmdb_id"],
                item["media_type"],
                item["title"],
                item["original_title"],
                item["year"],
                item["rating"],
                item["poster_url"],
                item["overview"],
                item["added_at"],
            ),
        )
        conn.execute(
            """
            DELETE FROM cinema_watchlist
            WHERE item_id NOT IN (
                SELECT item_id FROM cinema_watchlist
                ORDER BY added_at DESC, rowid DESC
                LIMIT 200
            )
            """
        )
    return item


def remove_watchlist_item(store: Any, item_id: str) -> list[dict[str, Any]]:
    with store._lock, contextlib.closing(store._connect()) as conn, conn:
        _ensure_watchlist_migrated(store, conn)
        mark_json_migrated(conn, "cinema_watchlist")
        conn.execute("DELETE FROM cinema_watchlist WHERE item_id = ?", (item_id,))
        return _watchlist_rows(conn)

def list_movie_merges(store: Any) -> dict[str, list[str]]:
    with store._lock:
        raw = store._read_json_dict(store.movie_merges_file)
    return {str(k): [str(x) for x in v] for k, v in raw.items() if isinstance(v, list) and v}

def merge_movies(store: Any, primary_id: int, secondary_ids: list[int]) -> dict[str, Any]:
    primary = store.get_raw_movie_row(primary_id)
    if not primary:
        raise FileNotFoundError("主作品不存在")
    prim_path = str(primary["folder_path"])
    sec_paths: list[str] = []
    for sid in secondary_ids:
        if int(sid) == int(primary_id):
            continue
        srow = store.get_raw_movie_row(int(sid))
        if srow and str(srow["folder_path"]) != prim_path:
            sec_paths.append(str(srow["folder_path"]))
    if not sec_paths:
        raise ValueError("请选择至少一部不同的作品进行合并")
    with store._lock:
        merges = store._read_json_dict(store.movie_merges_file)
        existing = list(merges.get(prim_path) or [])
        for sp in sec_paths:
            if sp not in existing:
                existing.append(sp)
            # Fold any transitive merges from secondary into primary
            if sp in merges and isinstance(merges[sp], list):
                for sub_sp in merges.pop(sp):
                    if sub_sp != prim_path and sub_sp not in existing:
                        existing.append(sub_sp)
        merges[prim_path] = existing
        store._write_json_dict(store.movie_merges_file, merges)
    scan = store.rescan(library_id=str(primary["library_id"]))
    with store._lock, store._connect() as conn:
        row = conn.execute("SELECT movie_id FROM movies WHERE folder_path = ?", (prim_path,)).fetchone()
        new_mid = int(row["movie_id"]) if row else primary_id
    return {"ok": True, "movie": store.get_movie(new_mid), "rescan": scan}

def unmerge_movie(store: Any, primary_id: int) -> dict[str, Any]:
    primary = store.get_raw_movie_row(primary_id)
    if not primary:
        raise FileNotFoundError("主作品不存在")
    prim_path = str(primary["folder_path"])
    with store._lock:
        merges = store._read_json_dict(store.movie_merges_file)
        removed = merges.pop(prim_path, None)
        if removed is not None:
            store._write_json_dict(store.movie_merges_file, merges)
    scan = store.rescan(library_id=str(primary["library_id"]))
    return {"ok": True, "unmerged": bool(removed), "rescan": scan}

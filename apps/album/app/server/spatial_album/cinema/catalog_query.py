"""Read-only movie wall queries, filtering, and row hydration."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import sqlite3
from typing import Any
from urllib.parse import quote

from media_clients.tmdb import normalize_country_csv
from spatial_album.cinema.parsing import _FRANCHISE_RULES, _compute_movie_collections, _parse_nfo

logger = logging.getLogger("spatial_album.movies")


def movie_exists(store: Any, movie_id: int) -> bool:
    with store._connect() as conn:
        row = conn.execute("SELECT 1 FROM movies WHERE movie_id = ?", (int(movie_id),)).fetchone()
    return row is not None

def _row_to_movie(store: Any, r: sqlite3.Row) -> dict[str, Any]:
    mid = int(r["movie_id"])
    pos = float(r["position_sec"] or 0) if "position_sec" in r.keys() else 0.0
    dur = float(r["duration_sec"] or 0) if "duration_sec" in r.keys() else 0.0
    pct = round(min(100.0, (pos / dur) * 100.0), 1) if dur > 0 else 0.0
    videos = json.loads(r["video_files_json"] or "[]")
    effective_cat = (
        r["category_override"]
        if ("category_override" in r.keys() and r["category_override"])
        else (r["lib_category"] if "lib_category" in r.keys() else "movie")
    )
    ver = quote(str(r["updated_at"] or ""), safe="")
    keys = set(r.keys())
    raw_seasons = json.loads(r["seasons_json"] or "[]") if "seasons_json" in keys else []
    seasons = []
    for s in raw_seasons:
        sn = int(s.get("season", 1))
        seasons.append({
            "season": sn,
            "title": s.get("title") or ("特别篇" if sn == 0 else f"第 {sn} 季"),
            "episode_count": int(s.get("episode_count") or 0),
            "year": str(s.get("year") or r["year"] or ""),
            "poster_url": f"/api/v1/movies/{mid}/season-poster?season={sn}&v={ver}",
        })
    db_coll = str(r["collection_name"] or "") if "collection_name" in keys else ""
    collections = _compute_movie_collections(str(r["title"] or ""), str(r["original_title"] or ""), db_coll, effective_cat)
    ep_store = store._read_json_dict(store.episode_progress_file)
    ep_map = ep_store.get("episodes") if isinstance(ep_store.get("episodes"), dict) else {}
    skip_map = ep_store.get("skip_intro") if isinstance(ep_store.get("skip_intro"), dict) else {}
    movie_ep_progress: dict[str, Any] = {}
    for v in videos:
        vp = str(v.get("path") or "")
        if vp and vp in ep_map:
            movie_ep_progress[vp] = ep_map[vp]
    merges_map = store._read_json_dict(store.movie_merges_file)
    merged_sources = merges_map.get(r["folder_path"]) or []
    return {
        "movie_id": mid,
        "library_id": r["library_id"],
        "category": effective_cat,
        "folder_path": r["folder_path"],
        "title": r["title"],
        "original_title": r["original_title"],
        "year": r["year"],
        "rating": float(r["rating"] or 0),
        "runtime_min": int(r["runtime_min"] or 0),
        "plot": r["plot"],
        "genres": json.loads(r["genres_json"] or "[]"),
        "country": normalize_country_csv(r["country"]) if "country" in keys else "",
        "collection_name": collections[0] if collections else "",
        "collections": collections,
        "resolution_tier": r["resolution_tier"] if "resolution_tier" in keys else "",
        "dynamic_range": r["dynamic_range"] if "dynamic_range" in keys else "",
        "audio_spec": r["audio_spec"] if "audio_spec" in keys else "",
        "seasons": seasons,
        "season_count": len(seasons),
        "director": r["director"],
        "actors": json.loads(r["actors_json"] or "[]"),
        "has_nfo": bool(r["nfo_path"]),
        "poster_url": f"/api/v1/movies/{mid}/poster?v={ver}",
        "fanart_url": f"/api/v1/movies/{mid}/fanart?v={ver}" if r["fanart_path"] else f"/api/v1/movies/{mid}/poster?v={ver}",
        "videos": videos,
        "episode_count": len(videos),
        "episode_progress": movie_ep_progress,
        "skip_intro_sec": int(skip_map.get(str(mid), 85)),
        "merged_count": len(merged_sources) if isinstance(merged_sources, list) else 0,
        "file_size": int(r["file_size"] or 0),
        "liked": bool(r["liked"]) if "liked" in keys else False,
        "user_rating": float(r["user_rating"] or 0) if "user_rating" in keys else 0.0,
        "watched": bool(r["completed"]) if "completed" in keys else False,
        "watch": {
            "video_path": r["watch_video_path"] if "watch_video_path" in keys else "",
            "position_sec": pos,
            "duration_sec": dur,
            "percent": pct,
            "completed": bool(r["completed"]) if "completed" in keys else False,
            "last_watched_at": r["last_watched_at"] if "last_watched_at" in keys else "",
        },
    }

def list_movies(store: Any,
    *,
    library_id: str = "all",
    category: str = "",
    scrape_status: str = "all",
    genre: str = "",
    year: str = "",
    decade: str = "",
    resolution: str = "",
    dynamic_range: str = "",
    audio_spec: str = "",
    country: str = "",
    collection: str = "",
    query: str = "",
    actor: str = "",
    only_watched: bool = False,
    only_liked: bool = False,
    watch_state: str = "all",
    sort_by: str = "recent",
    exclude_jav: bool = False,
    offset: int = 0,
    limit: int = 40,
) -> dict[str, Any]:
    clauses = ["1=1"]
    params: list[Any] = []
    if exclude_jav:
        clauses.append("LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) != 'jav'")
    if library_id and library_id != "all":
        clauses.append("m.library_id = ?")
        params.append(library_id)
    if category and category != "all":
        cats = [c.strip().lower() for c in category.split(",") if c.strip() and c.strip().lower() != "all"]
        if exclude_jav:
            cats = [c for c in cats if c != "jav"]
        if not cats:
            clauses.append("1=0")
        elif len(cats) == 1:
            clauses.append("LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) = ?")
            params.append(cats[0])
        else:
            ph = ",".join("?" for _ in cats)
            clauses.append(f"LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) IN ({ph})")
            params.extend(cats)
    if scrape_status == "scraped":
        clauses.append("m.nfo_path != ''")
    elif scrape_status == "unscraped":
        clauses.append("m.nfo_path = ''")
    elif scrape_status == "missing_poster":
        clauses.append("m.poster_path = ''")
    elif scrape_status == "incomplete":
        clauses.append("(m.nfo_path = '' OR m.poster_path = '')")
    if year:
        clauses.append("m.year = ?")
        params.append(year)
    if decade:
        cur_yr = datetime.now(timezone.utc).year
        if decade == "this_year":
            clauses.append("m.year = ?")
            params.append(str(cur_yr))
        elif decade == "2020s":
            clauses.append("CAST(NULLIF(m.year, '') AS INTEGER) BETWEEN 2020 AND 2029")
        elif decade == "2010s":
            clauses.append("CAST(NULLIF(m.year, '') AS INTEGER) BETWEEN 2010 AND 2019")
        elif decade == "2000s":
            clauses.append("CAST(NULLIF(m.year, '') AS INTEGER) BETWEEN 2000 AND 2009")
        elif decade == "1990s":
            clauses.append("CAST(NULLIF(m.year, '') AS INTEGER) BETWEEN 1990 AND 1999")
        elif decade == "1980s":
            clauses.append("CAST(NULLIF(m.year, '') AS INTEGER) BETWEEN 1980 AND 1989")
        elif decade == "older":
            clauses.append("CAST(NULLIF(m.year, '') AS INTEGER) > 0 AND CAST(m.year AS INTEGER) < 1980")
    if resolution:
        if resolution == "other":
            clauses.append("(m.resolution_tier = '' OR m.resolution_tier = 'other')")
        else:
            clauses.append("UPPER(m.resolution_tier) = ?")
            params.append(resolution.upper())
    if dynamic_range:
        clauses.append("UPPER(m.dynamic_range) = ?")
        params.append(dynamic_range.upper())
    if audio_spec:
        if audio_spec == "Other":
            clauses.append("(m.audio_spec = '' OR m.audio_spec = 'Other')")
        else:
            clauses.append("LOWER(m.audio_spec) = ?")
            params.append(audio_spec.lower())
    if country:
        c_clean = country.strip()
        if c_clean == "欧美":
            western = ("美国", "英国", "法国", "德国", "加拿大", "澳大利亚", "新西兰", "意大利", "西班牙", "荷兰", "芬兰", "捷克")
            clauses.append("(" + " OR ".join("m.country LIKE ?" for _ in western) + ")")
            params.extend(f"%{w}%" for w in western)
        elif c_clean == "华语":
            zh_regions = ("中国大陆", "中国香港", "中国台湾", "中国")
            clauses.append("(" + " OR ".join("m.country LIKE ?" for _ in zh_regions) + ")")
            params.extend(f"%{z}%" for z in zh_regions)
        else:
            clauses.append("m.country LIKE ?")
            params.append(f"%{c_clean}%")
    if genre:
        clauses.append("m.genres_json LIKE ?")
        params.append(f'%"{genre}"%')
    if collection and collection.strip():
        col_q = collection.strip()
        franchise_kw = next((kws for fname, kws in _FRANCHISE_RULES if fname == col_q), ())
        if franchise_kw:
            sub_or = ["LOWER(m.collection_name) = ?"]
            params.append(col_q.lower())
            for kw in franchise_kw:
                sub_or.append("LOWER(m.title) LIKE ?")
                params.append(f"%{kw}%")
                sub_or.append("LOWER(m.original_title) LIKE ?")
                params.append(f"%{kw}%")
            clauses.append("(" + " OR ".join(sub_or) + ")")
        else:
            base_clean = re.sub(r"系列$", "", col_q)
            clauses.append("(LOWER(m.collection_name) LIKE ? OR m.title LIKE ?)")
            params.extend([f"%{col_q.lower()}%", f"{base_clean}%"])
    if only_watched:
        clauses.append("wh.last_watched_at IS NOT NULL")
    if only_liked:
        clauses.append("COALESCE(m.liked, 0) = 1")
    if watch_state == "watched":
        clauses.append("COALESCE(wh.completed, 0) = 1")
    elif watch_state == "unwatched":
        clauses.append("COALESCE(wh.completed, 0) = 0")
    elif watch_state == "in_progress":
        clauses.append("wh.position_sec > 5 AND COALESCE(wh.completed, 0) = 0")
    if actor.strip():
        like_actor = f"%{actor.strip()}%"
        clauses.append("(m.actors_json LIKE ? OR m.director LIKE ?)")
        params.extend([like_actor, like_actor])
    if query.strip():
        like = f"%{query.strip()}%"
        clauses.append("(m.title LIKE ? OR m.original_title LIKE ? OR m.actors_json LIKE ? OR m.director LIKE ? OR m.folder_path LIKE ?)")
        params.extend([like, like, like, like, like])

    where_sql = "WHERE " + " AND ".join(clauses)
    if only_watched:
        order_sql = "ORDER BY wh.last_watched_at DESC, m.movie_id DESC"
    elif sort_by == "user_rating":
        order_sql = "ORDER BY m.user_rating DESC, m.rating DESC, m.movie_id DESC"
    elif sort_by == "rating":
        order_sql = "ORDER BY m.rating DESC, m.user_rating DESC, m.movie_id DESC"
    elif sort_by == "year":
        order_sql = "ORDER BY m.year DESC, m.rating DESC, m.movie_id DESC"
    elif sort_by == "title":
        order_sql = "ORDER BY m.title COLLATE NOCASE ASC, m.movie_id DESC"
    else:
        order_sql = "ORDER BY m.updated_at DESC, m.rating DESC, m.movie_id DESC"
    clean_limit = max(1, min(limit, 300))
    clean_offset = max(0, offset)

    jav_guard = " AND LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) != 'jav'" if exclude_jav else ""

    with store._lock, store._connect() as conn:
        total = conn.execute(
            f"SELECT COUNT(*) FROM movies m JOIN movie_libraries ml ON ml.library_id = m.library_id LEFT JOIN watch_history wh ON wh.movie_id = m.movie_id {where_sql}",
            tuple(params),
        ).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT m.*, ml.category AS lib_category, wh.video_path AS watch_video_path, wh.position_sec, wh.duration_sec, wh.completed, wh.last_watched_at
            FROM movies m
            JOIN movie_libraries ml ON ml.library_id = m.library_id
            LEFT JOIN watch_history wh ON wh.movie_id = m.movie_id
            {where_sql}
            {order_sql}
            LIMIT ? OFFSET ?
            """,
            tuple(params + [clean_limit, clean_offset]),
        ).fetchall()

        continue_rows = conn.execute(
            f"""
            SELECT m.*, ml.category AS lib_category, wh.video_path AS watch_video_path, wh.position_sec, wh.duration_sec, wh.completed, wh.last_watched_at
            FROM watch_history wh
            JOIN movies m ON m.movie_id = wh.movie_id
            JOIN movie_libraries ml ON ml.library_id = m.library_id
            WHERE wh.position_sec > 5{jav_guard}
            ORDER BY wh.last_watched_at DESC
            LIMIT 12
            """
        ).fetchall()

        genre_rows = conn.execute(
            f"""
            SELECT m.genres_json
            FROM movies m
            JOIN movie_libraries ml ON ml.library_id = m.library_id
            WHERE m.genres_json != '[]'{jav_guard}
            """
        ).fetchall()
        year_rows = conn.execute(
            f"""
            SELECT DISTINCT m.year
            FROM movies m
            JOIN movie_libraries ml ON ml.library_id = m.library_id
            WHERE m.year != ''{jav_guard}
            ORDER BY m.year DESC
            """
        ).fetchall()
        country_rows = (
            conn.execute(
                f"""
                SELECT m.country
                FROM movies m
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                WHERE m.country != ''{jav_guard}
                """
            ).fetchall()
            if clean_offset == 0
            else []
        )
        collection_rows = (
            conn.execute(
                f"""
                SELECT m.title, m.original_title, m.collection_name,
                       LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) AS eff_cat
                FROM movies m
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                WHERE 1=1{jav_guard}
                """
            ).fetchall()
            if clean_offset == 0
            else []
        )
        cat_rows = (
            conn.execute(
                f"""
                SELECT LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) AS cat, COUNT(*) AS cnt
                FROM movies m
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                WHERE 1=1{jav_guard}
                GROUP BY cat
                """
            ).fetchall()
            if clean_offset == 0
            else []
        )
        liked_count = (
            conn.execute(
                f"""
                SELECT COUNT(*)
                FROM movies m
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                WHERE COALESCE(m.liked, 0) = 1{jav_guard}
                """
            ).fetchone()[0]
            if clean_offset == 0
            else 0
        )

    genres_set: set[str] = set()
    for gr in genre_rows:
        try:
            genres_set.update(json.loads(gr["genres_json"]))
        except Exception as exc:
            logger.debug("Ignored failure in list_movies: %s", exc)
    country_counts: dict[str, int] = {}
    for cr_row in country_rows:
        norm_c = normalize_country_csv(str(cr_row["country"] or ""))
        for part in norm_c.split(","):
            c_part = part.strip()
            if c_part:
                country_counts[c_part] = country_counts.get(c_part, 0) + 1
    countries_sorted = [k for k, _ in sorted(country_counts.items(), key=lambda kv: (-kv[1], kv[0]))]

    coll_counts: dict[str, int] = {}
    for crow in collection_rows:
        for cname in _compute_movie_collections(
            str(crow["title"] or ""),
            str(crow["original_title"] or ""),
            str(crow["collection_name"] or ""),
            str(crow["eff_cat"] or ""),
        ):
            coll_counts[cname] = coll_counts.get(cname, 0) + 1
    collections_sorted = [k for k, cnt in sorted(coll_counts.items(), key=lambda kv: (-kv[1], kv[0])) if cnt >= 2 or k.endswith("系列")]

    category_counts: dict[str, int] = {}
    total_all = 0
    for cr in cat_rows:
        cat_key = str(cr["cat"] or "movie")
        cnt_val = int(cr["cnt"] or 0)
        category_counts[cat_key] = category_counts.get(cat_key, 0) + cnt_val
        total_all += cnt_val

    items = [store._row_to_movie(r) for r in rows]
    next_offset = clean_offset + len(items)
    return {
        "total": int(total),
        "offset": clean_offset,
        "next_offset": next_offset,
        "has_more": next_offset < int(total),
        "movies": items,
        "continue_watching": [store._row_to_movie(r) for r in continue_rows] if clean_offset == 0 else [],
        "genres": sorted(genres_set) if clean_offset == 0 else [],
        "years": [r["year"] for r in year_rows] if clean_offset == 0 else [],
        "countries": countries_sorted if clean_offset == 0 else [],
        "collections": collections_sorted if clean_offset == 0 else [],
        "category_counts": category_counts if clean_offset == 0 else {},
        "total_all": total_all if clean_offset == 0 else 0,
        "liked_count": int(liked_count or 0) if clean_offset == 0 else 0,
    }

def get_movie(store: Any, movie_id: int) -> dict[str, Any] | None:
    with store._lock, store._connect() as conn:
        row = conn.execute(
            """
            SELECT m.*, ml.category AS lib_category, wh.video_path AS watch_video_path, wh.position_sec, wh.duration_sec, wh.completed, wh.last_watched_at
            FROM movies m
            JOIN movie_libraries ml ON ml.library_id = m.library_id
            LEFT JOIN watch_history wh ON wh.movie_id = m.movie_id
            WHERE m.movie_id = ?
            """,
            (movie_id,),
        ).fetchone()
        if not row:
            return None
        out = store._row_to_movie(row)
        nfo_str = str(row["nfo_path"] or "")
        if nfo_str and Path(nfo_str).is_file():
            nfo_meta = _parse_nfo(Path(nfo_str))
            out["imdb_id"] = nfo_meta.get("imdb_id", "")
            out["tmdb_id"] = nfo_meta.get("tmdb_id", "")
        else:
            out["imdb_id"] = ""
            out["tmdb_id"] = ""
        return out

def get_raw_movie_row(store: Any, movie_id: int) -> sqlite3.Row | None:
    with store._lock, store._connect() as conn:
        return conn.execute("SELECT * FROM movies WHERE movie_id = ?", (movie_id,)).fetchone()

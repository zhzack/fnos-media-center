"""Actor profile caching, episode metadata, discovery feeds, and missing collection matcher."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
from pathlib import Path
import re
import shutil
import time
from typing import Any
from urllib.parse import quote

from spatial_album.cinema.parsing import _utc_now
from spatial_album.cinema.user_lists import is_json_migrated, mark_json_migrated

logger = logging.getLogger("spatial_album.movies")

def actor_avatar_path(store: Any, name: str) -> Path:
    key = hashlib.sha1(name.strip().encode("utf-8")).hexdigest()[:16]
    return store.actors_dir / f"{key}.jpg"

def get_actor_avatar_file(store: Any, name: str) -> Path | None:
    clean = name.strip()
    if not clean:
        return None
    p = store._actor_avatar_path(clean)
    if p.is_file() and p.stat().st_size > 100:
        return p
    legacy = store.legacy_actors_dir / p.name
    return legacy if legacy.is_file() and legacy.stat().st_size > 100 else None

def _ensure_actors_cache_migrated(store: Any, conn: Any) -> None:
    if is_json_migrated(conn, "cinema_actor_cache"):
        return
    if not store.actors_cache_file.is_file():
        return
    try:
        raw = json.loads(store.actors_cache_file.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("读取旧演员缓存 JSON 失败 %s: %s", store.actors_cache_file, exc)
        return
    if isinstance(raw, dict):
        now = _utc_now()
        for name, val in raw.items():
            clean_name = str(name or "").strip()
            if not clean_name or not isinstance(val, dict):
                continue
            conn.execute(
                """
                INSERT OR IGNORE INTO cinema_actor_cache (actor_name, payload_json, updated_at)
                VALUES (?, ?, ?)
                """,
                (clean_name, json.dumps(val, ensure_ascii=False), now),
            )
    mark_json_migrated(conn, "cinema_actor_cache")


def load_actors_cache(store: Any) -> dict[str, dict[str, Any]]:
    with store._lock, contextlib.closing(store._connect()) as conn, conn:
        _ensure_actors_cache_migrated(store, conn)
        rows = conn.execute("SELECT actor_name, payload_json FROM cinema_actor_cache").fetchall()
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        try:
            parsed = json.loads(row["payload_json"])
        except Exception as exc:
            logger.warning("解析演员缓存失败 %s: %s", row["actor_name"], exc)
            continue
        if isinstance(parsed, dict):
            out[str(row["actor_name"])] = parsed
    return out


def save_actors_cache(store: Any, cache: dict[str, dict[str, Any]]) -> None:
    now = _utc_now()
    with store._lock, contextlib.closing(store._connect()) as conn, conn:
        conn.execute("DELETE FROM cinema_actor_cache")
        for name, meta in (cache or {}).items():
            clean_name = str(name or "").strip()
            if not clean_name or not isinstance(meta, dict):
                continue
            conn.execute(
                """
                INSERT OR REPLACE INTO cinema_actor_cache (actor_name, payload_json, updated_at)
                VALUES (?, ?, ?)
                """,
                (clean_name, json.dumps(meta, ensure_ascii=False), now),
            )
        mark_json_migrated(conn, "cinema_actor_cache")

def get_actor_profile(store: Any,
    name: str,
    *,
    exclude_jav: bool = False,
    include_remote: bool = True,
    tmdb_client: Any = None,
    proxy: str | None = None,
) -> dict[str, Any]:
    """Return actor/director bio, cached portrait URL, local works, and discoverable remote filmography."""
    clean_name = name.strip()
    if not clean_name:
        return {
            "name": "",
            "original_name": "",
            "biography": "",
            "birthday": "",
            "place_of_birth": "",
            "has_avatar": False,
            "avatar_url": "",
            "total_works": 0,
            "avg_rating": 0.0,
            "genres": [],
            "acted_movies": [],
            "directed_movies": [],
            "remote_works": [],
        }

    jav_guard = " AND LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) != 'jav'" if exclude_jav else ""
    like_pat = f"%{clean_name}%"
    with store._lock, store._connect() as conn:
        rows = conn.execute(
            f"""
            SELECT m.*, ml.category AS lib_category, wh.video_path AS watch_video_path, wh.position_sec, wh.duration_sec, wh.completed, wh.last_watched_at
            FROM movies m
            JOIN movie_libraries ml ON ml.library_id = m.library_id
            LEFT JOIN watch_history wh ON wh.movie_id = m.movie_id
            WHERE (m.actors_json LIKE ? OR m.director LIKE ?){jav_guard}
            ORDER BY m.year DESC, m.rating DESC, m.movie_id DESC
            """,
            (like_pat, like_pat),
        ).fetchall()
        all_visible_titles = conn.execute(
            f"""
            SELECT m.movie_id, m.title, m.original_title, m.year
            FROM movies m
            JOIN movie_libraries ml ON ml.library_id = m.library_id
            WHERE 1=1{jav_guard}
            """
        ).fetchall()

    acted: list[dict[str, Any]] = []
    directed: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    genre_counts: dict[str, int] = {}
    ratings: list[float] = []
    low_target = clean_name.lower()

    for r in rows:
        item = store._row_to_movie(r)
        in_actors = any(a.strip().lower() == low_target for a in item["actors"])
        in_dirs = any(d.strip().lower() == low_target for d in re.split(r"[,/]", item["director"] or "") if d.strip())
        if not in_actors and not in_dirs:
            continue
        if in_actors:
            acted.append(item)
        if in_dirs:
            directed.append(item)
        if item["movie_id"] not in seen_ids:
            seen_ids.add(item["movie_id"])
            if item["rating"] > 0:
                ratings.append(float(item["rating"]))
            for g in item["genres"]:
                genre_counts[g] = genre_counts.get(g, 0) + 1

    db_meta = store.get_scrape_cache("actor", clean_name.lower(), max_age_sec=14 * 86400)
    if isinstance(db_meta, dict) and db_meta:
        meta = dict(db_meta)
    else:
        with store._lock:
            cache = store._load_actors_cache()
            meta = dict(cache.get(clean_name) or {})

    avatar_file = store._actor_avatar_path(clean_name)
    legacy_avatar = store.legacy_actors_dir / avatar_file.name
    if not avatar_file.is_file() and legacy_avatar.is_file() and legacy_avatar.stat().st_size > 100:
        try:
            shutil.copy2(legacy_avatar, avatar_file)
        except OSError:
            pass
    cache_dirty = False
    if tmdb_client is not None and (not meta.get("fetched") or "person_id" not in meta):
        try:
            info = tmdb_client.search_person(clean_name)
            if info:
                meta = {
                    **meta,
                    "fetched": True,
                    "person_id": info.get("person_id"),
                    "original_name": info.get("original_name") or "",
                    "biography": info.get("biography") or "",
                    "birthday": info.get("birthday") or "",
                    "place_of_birth": info.get("place_of_birth") or "",
                }
                purl = str(info.get("profile_url") or "")
                if purl and not avatar_file.is_file():
                    try:
                        import httpx  # noqa: PLC0415

                        for px in ((proxy, None) if proxy else (None,)):
                            try:
                                with httpx.Client(timeout=6.0, proxy=px, follow_redirects=True) as cli:
                                    resp = cli.get(purl)
                                    if resp.status_code == 200 and len(resp.content) > 200:
                                        avatar_file.write_bytes(resp.content)
                                        break
                            except Exception:
                                continue
                    except Exception as exc:
                        logger.debug("Ignored failure in get_actor_profile: %s", exc)
            else:
                meta = {**meta, "fetched": True, "person_id": None, "original_name": "", "biography": "", "birthday": "", "place_of_birth": ""}
            cache_dirty = True
        except Exception as exc:
            logger.debug("Actor lookup failed for %s: %s", clean_name, exc)

    remote_works_raw: list[dict[str, Any]] = []
    if include_remote and tmdb_client is not None and meta.get("person_id"):
        now_ts = time.time()
        cached_credits = meta.get("credits")
        credits_ts = float(meta.get("credits_ts") or 0)
        if isinstance(cached_credits, list) and int(meta.get("credits_v") or 0) == 2 and (now_ts - credits_ts) < 7 * 86400:
            remote_works_raw = cached_credits
        elif hasattr(tmdb_client, "get_person_credits"):
            try:
                remote_works_raw = tmdb_client.get_person_credits(meta["person_id"], limit=36)
                meta["credits"] = remote_works_raw
                meta["credits_ts"] = now_ts
                meta["credits_v"] = 2
                cache_dirty = True
            except Exception as exc:
                logger.debug("Actor credits lookup failed for %s: %s", clean_name, exc)

    if cache_dirty:
        store.set_scrape_cache("actor", clean_name.lower(), meta, query_norm=clean_name.lower(), source="tmdb")
        with store._lock:
            cache = store._load_actors_cache()
            cache[clean_name] = meta
            store._save_actors_cache(cache)

    def _norm_t(val: str) -> str:
        return re.sub(r"[\W_]+", "", str(val or "").lower())

    local_title_map: dict[str, int] = {}
    for vr in all_visible_titles:
        for cand_title in (vr["title"], vr["original_title"]):
            nt = _norm_t(cand_title)
            if nt:
                local_title_map.setdefault(nt, int(vr["movie_id"]))

    remote_works: list[dict[str, Any]] = []
    for rw in remote_works_raw:
        matched_id = None
        for cand_title in (rw.get("title", ""), rw.get("original_title", "")):
            nt = _norm_t(cand_title)
            if nt and nt in local_title_map:
                matched_id = local_title_map[nt]
                break
        remote_works.append({
            **rw,
            "in_library": matched_id is not None,
            "local_movie_id": matched_id,
        })

    has_avatar = avatar_file.is_file() and avatar_file.stat().st_size > 100
    top_genres = [k for k, _ in sorted(genre_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:6]]
    return {
        "name": clean_name,
        "person_id": meta.get("person_id"),
        "original_name": str(meta.get("original_name") or ""),
        "biography": str(meta.get("biography") or ""),
        "birthday": str(meta.get("birthday") or ""),
        "place_of_birth": str(meta.get("place_of_birth") or ""),
        "has_avatar": has_avatar,
        "avatar_url": f"/api/v1/movies/actor/avatar?name={quote(clean_name)}" if has_avatar else "",
        "total_works": len(seen_ids),
        "avg_rating": round(sum(ratings) / len(ratings), 1) if ratings else 0.0,
        "genres": top_genres,
        "acted_movies": acted,
        "directed_movies": directed,
        "remote_works": remote_works,
    }

def get_episode_metadata(store: Any,
    movie_id: int,
    season: int = 1,
    *,
    tmdb_client: Any = None,
    refresh: bool = False,
) -> dict[str, Any]:
    movie = store.get_movie(movie_id)
    if not movie:
        raise FileNotFoundError("影片不存在")
    s_num = int(season)
    # Key by normalized title + season so rescanning or re-matching shares cached series episode metadata
    t_norm = re.sub(r"[\W_]+", "", str(movie.get("title") or "").lower()) or str(movie_id)
    cache_key = f"{t_norm}:s{s_num}"
    if not refresh:
        cached = store.get_scrape_cache("episodes", cache_key, max_age_sec=30 * 86400)
        if isinstance(cached, dict) and cached.get("episodes"):
            return {**cached, "movie_id": movie_id, "from_cache": True}
        # Fallback to legacy JSON cache
        with store._lock:
            legacy_cache = store._read_json_dict(store.episode_meta_cache_file)
            legacy_hit = legacy_cache.get(f"{movie_id}:s{s_num}")
        if isinstance(legacy_hit, dict) and legacy_hit.get("episodes"):
            store.set_scrape_cache("episodes", cache_key, legacy_hit, query_norm=t_norm, source="tmdb")
            return {**legacy_hit, "movie_id": movie_id, "from_cache": True}
    if tmdb_client is None:
        return {"movie_id": movie_id, "season": s_num, "tmdb_id": 0, "episodes": []}

    # Find TMDB TV ID via title/original_title
    tv_id = 0
    for q in (movie.get("title"), movie.get("original_title")):
        q_clean = str(q or "").strip()
        if not q_clean:
            continue
        cands = tmdb_client.search(q_clean, year=str(movie.get("year") or ""), endpoint="tv", limit=3)
        if not cands:
            cands = tmdb_client.search(q_clean, year="", endpoint="tv", limit=3)
        if cands and cands[0].get("source_id"):
            tv_id = int(cands[0]["source_id"])
            break
    if not tv_id:
        return {"movie_id": movie_id, "season": s_num, "tmdb_id": 0, "episodes": []}

    eps = tmdb_client.get_tv_season_episodes(tv_id, s_num)
    payload = {
        "movie_id": movie_id,
        "season": s_num,
        "tmdb_id": tv_id,
        "episodes": eps,
        "fetched_at": _utc_now(),
    }
    if eps:
        store.set_scrape_cache("episodes", cache_key, payload, query_norm=t_norm, source="tmdb")
    return {**payload, "from_cache": False}

def local_title_index(store: Any, *, exclude_jav: bool = False) -> dict[str, int]:
    jav_guard = " AND LOWER(COALESCE(NULLIF(m.category_override, ''), ml.category)) != 'jav'" if exclude_jav else ""
    with store._lock, store._connect() as conn:
        rows = conn.execute(
            f"SELECT m.movie_id, m.title, m.original_title FROM movies m JOIN movie_libraries ml ON ml.library_id = m.library_id WHERE 1=1{jav_guard}"
        ).fetchall()
    idx: dict[str, int] = {}
    for r in rows:
        mid = int(r["movie_id"])
        for field in (r["title"], r["original_title"]):
            norm = re.sub(r"[\s:：·\-—!！?？,，.。'\"()（）【】\[\]]+", "", str(field or "").lower())
            if len(norm) >= 2:
                idx.setdefault(norm, mid)
    return idx

def match_in_local(title: str, orig_title: str, local_idx: dict[str, int]) -> int | None:
    for t in (title, orig_title):
        norm = re.sub(r"[\s:：·\-—!！?？,，.。'\"()（）【】\[\]]+", "", str(t or "").lower())
        if len(norm) >= 2 and norm in local_idx:
            return local_idx[norm]
    return None

def get_discover_feed(store: Any,
    kind: str = "trending",
    page: int = 1,
    *,
    exclude_jav: bool = False,
    tmdb_client: Any = None,
    refresh: bool = False,
) -> dict[str, Any]:
    cache_key = f"{kind}:p{page}"
    items: list[dict[str, Any]] = []
    from_cache = False
    if not refresh:
        cached = store.get_scrape_cache("discover", cache_key, max_age_sec=6 * 3600)
        if isinstance(cached, list) and cached:
            items = cached
            from_cache = True
    if not items and tmdb_client:
        items = tmdb_client.get_discover_list(kind=kind, page=page)
        if items:
            store.set_scrape_cache("discover", cache_key, items, query_norm=cache_key, source="tmdb")
    local_idx = store._local_title_index(exclude_jav=exclude_jav)
    wl_ids = {int(x.get("tmdb_id") or 0) for x in store.list_watchlist(exclude_jav=exclude_jav) if x.get("tmdb_id")}
    enriched = []
    for it in items:
        mid = store._match_in_local(it.get("title", ""), it.get("original_title", ""), local_idx)
        tid = int(it.get("tmdb_id") or 0)
        enriched.append({
            **it,
            "in_library": mid is not None,
            "local_movie_id": mid,
            "in_watchlist": tid in wl_ids if tid > 0 else False,
        })
    return {"kind": kind, "page": page, "items": enriched, "from_cache": from_cache}

def get_collection_missing(store: Any,
    collection_name: str,
    *,
    exclude_jav: bool = False,
    tmdb_client: Any = None,
    refresh: bool = False,
) -> dict[str, Any]:
    cname = str(collection_name or "").strip()
    if not cname:
        return {"collection_name": "", "total_parts": 0, "owned_count": 0, "owned": [], "missing": []}

    local_idx = store._local_title_index(exclude_jav=exclude_jav)
    wl_ids = {int(x.get("tmdb_id") or 0) for x in store.list_watchlist(exclude_jav=exclude_jav) if x.get("tmdb_id")}

    cache_key = cname.lower()
    parts: list[dict[str, Any]] = []
    overview = ""
    backdrop_url = ""
    from_cache = False
    if not refresh:
        cached_coll = store.get_scrape_cache("collection", cache_key, max_age_sec=14 * 86400)
        if isinstance(cached_coll, dict) and cached_coll.get("parts"):
            overview = str(cached_coll.get("overview") or "")
            backdrop_url = str(cached_coll.get("backdrop_url") or "")
            parts = list(cached_coll.get("parts") or [])
            from_cache = True

    if not parts and tmdb_client:
        # Special case: Marvel MCU has multiple TMDB sub-collections; query key MCU anchor collections
        if cname == "漫威系列":
            seen_tids: set[int] = set()
            for sub_q in ("复仇者联盟", "钢铁侠", "美国队长", "雷神", "银河护卫队", "蜘蛛侠", "奇异博士"):
                coll = tmdb_client.search_collection(sub_q)
                if coll:
                    for p in coll.get("parts") or []:
                        tid = int(p.get("tmdb_id") or 0)
                        if tid and tid not in seen_tids:
                            seen_tids.add(tid)
                            parts.append(p)
            parts.sort(key=lambda x: (x.get("year") or "9999", x.get("title") or ""))
        else:
            q_base = re.sub(r"(?:（系列）|\(系列\)|系列|合集|作品集)$", "", cname).strip()
            coll = tmdb_client.search_collection(cname) or (tmdb_client.search_collection(q_base) if q_base else None)
            if not coll:
                # Fallback: inspect any local movie in this collection to discover its TMDB belongs_to_collection
                local_res = store.list_movies(collection=cname, exclude_jav=exclude_jav, limit=5).get("movies", [])
                for lm in local_res:
                    cands = tmdb_client.search(str(lm.get("title") or ""), year=str(lm.get("year") or ""), endpoint="movie", limit=2)
                    if cands and cands[0].get("source_id"):
                        det = tmdb_client.get_details(cands[0]["source_id"], media_type="movie")
                        btc = (det or {}).get("belongs_to_collection")
                        if isinstance(btc, dict) and btc.get("id"):
                            coll = tmdb_client.get_collection(int(btc["id"]))
                            if coll:
                                break
            if coll:
                overview = str(coll.get("overview") or "")
                backdrop_url = str(coll.get("backdrop_url") or "")
                parts = list(coll.get("parts") or [])
        if parts:
            store.set_scrape_cache(
                "collection",
                cache_key,
                {"overview": overview, "backdrop_url": backdrop_url, "parts": parts},
                query_norm=cache_key,
                source="tmdb",
            )

    owned: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    for p in parts:
        mid = store._match_in_local(p.get("title", ""), p.get("original_title", ""), local_idx)
        tid = int(p.get("tmdb_id") or 0)
        entry = {
            **p,
            "in_library": mid is not None,
            "local_movie_id": mid,
            "in_watchlist": tid in wl_ids if tid > 0 else False,
        }
        if mid is not None:
            owned.append(entry)
        else:
            missing.append(entry)
    return {
        "collection_name": cname,
        "overview": overview,
        "backdrop_url": backdrop_url,
        "total_parts": len(parts),
        "owned_count": len(owned),
        "owned": owned,
        "missing": missing,
        "from_cache": from_cache,
    }


def get_remote_detail(
    store: Any,
    tmdb_id: int,
    *,
    media_type: str = "movie",
    exclude_jav: bool = False,
    tmdb_client: Any = None,
) -> dict[str, Any]:
    """Fetch and cache full TMDB movie/TV metadata (backdrop, plot, cast, director, runtime) with local library link."""
    mtype = "tv" if str(media_type or "").lower() in ("tv", "series", "anime") else "movie"
    tid = int(tmdb_id or 0)
    if tid <= 0:
        raise ValueError("无效的 TMDB ID")

    cache_key = f"{mtype}:{tid}"
    cached = store.get_scrape_cache("remote_detail", cache_key, max_age_sec=24 * 3600)
    detail: dict[str, Any] = dict(cached) if isinstance(cached, dict) and cached.get("title") else {}

    if not detail and tmdb_client is not None:
        enriched = tmdb_client.enrich_candidate(
            {"source": "tmdb", "source_id": str(tid), "media_type": mtype, "title": "", "original_title": ""}
        )
        if isinstance(enriched, dict) and (enriched.get("title") or enriched.get("original_title")):
            dirs = enriched.get("directors")
            director_str = ", ".join(str(x).strip() for x in dirs if str(x).strip()) if isinstance(dirs, list) else str(enriched.get("director") or "")
            detail = {
                "tmdb_id": tid,
                "media_type": mtype,
                "title": str(enriched.get("title") or enriched.get("original_title") or ""),
                "original_title": str(enriched.get("original_title") or ""),
                "year": str(enriched.get("year") or ""),
                "rating": round(float(enriched.get("rating") or 0.0), 1),
                "runtime_min": int(enriched.get("runtime_min") or 0),
                "plot": str(enriched.get("overview") or enriched.get("plot") or ""),
                "genres": list(enriched.get("genres") or []),
                "country": str(enriched.get("country") or ""),
                "collection_name": str(enriched.get("collection_name") or ""),
                "director": director_str,
                "actors": list(enriched.get("actors") or [])[:16],
                "poster_url": str(enriched.get("poster_url") or ""),
                "fanart_url": str(enriched.get("fanart_url") or ""),
            }
            store.set_scrape_cache("remote_detail", cache_key, detail, query_norm=detail["title"].lower(), source="tmdb")

    if not detail:
        raise RuntimeError(f"未能从 TMDB 获取 {mtype}/{tid} 详情（请确认已配置 TMDB API Key）")

    local_idx = store._local_title_index(exclude_jav=exclude_jav)
    local_mid = store._match_in_local(detail.get("title", ""), detail.get("original_title", ""), local_idx)
    return {**detail, "in_library": local_mid is not None, "local_movie_id": local_mid}

"""SQLite-backed scrape cache and scrape history persistence."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import time
from typing import Any

from spatial_album.cinema.parsing import _utc_now, parse_iso_ts as _parse_iso_ts

logger = logging.getLogger("spatial_album.movies")

def get_scrape_cache(store: Any, cache_kind: str, cache_key: str, *, max_age_sec: int = 7 * 86400) -> Any | None:
    ck = str(cache_kind or "").strip()
    key = str(cache_key or "").strip()
    if not ck or not key:
        return None
    with store._lock, store._connect() as conn:
        row = conn.execute(
            "SELECT payload_json, updated_at FROM scrape_cache WHERE cache_kind = ? AND cache_key = ?",
            (ck, key),
        ).fetchone()
        if not row:
            return None
        if max_age_sec > 0:
            age = time.time() - store._parse_iso_ts(str(row["updated_at"] or ""))
            if age > max_age_sec:
                return None
        conn.execute(
            "UPDATE scrape_cache SET hit_count = hit_count + 1 WHERE cache_kind = ? AND cache_key = ?",
            (ck, key),
        )
        try:
            return json.loads(row["payload_json"])
        except Exception:
            return None

def set_scrape_cache(store: Any,
    cache_kind: str,
    cache_key: str,
    payload: Any,
    *,
    query_norm: str = "",
    source: str = "auto",
) -> None:
    ck = str(cache_kind or "").strip()
    key = str(cache_key or "").strip()
    if not ck or not key:
        return
    now = _utc_now()
    payload_text = json.dumps(payload, ensure_ascii=False)
    with store._lock, store._connect() as conn:
        conn.execute(
            """
            INSERT INTO scrape_cache (cache_kind, cache_key, query_norm, source, payload_json, hit_count, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, 0, ?, ?)
            ON CONFLICT(cache_kind, cache_key) DO UPDATE SET
                query_norm = excluded.query_norm,
                source = excluded.source,
                payload_json = excluded.payload_json,
                updated_at = excluded.updated_at
            """,
            (ck, key, query_norm[:200], source[:40], payload_text, now, now),
        )

def get_scrape_cache_stats(store: Any) -> dict[str, Any]:
    with store._lock, store._connect() as conn:
        kind_rows = conn.execute(
            """
            SELECT cache_kind, COUNT(*) AS entries, COALESCE(SUM(hit_count), 0) AS hits
            FROM scrape_cache
            GROUP BY cache_kind
            """
        ).fetchall()
        hist_count = int(conn.execute("SELECT COUNT(*) FROM scrape_history").fetchone()[0] or 0)
        race_count = int(conn.execute("SELECT COUNT(*) FROM download_races").fetchone()[0] or 0)

    def _dir_stats(p: Path) -> dict[str, Any]:
        cnt = 0
        total_b = 0
        if p.is_dir():
            for root_d, _, files in os.walk(p):
                for fn in files:
                    fp = Path(root_d) / fn
                    try:
                        st = fp.stat()
                        cnt += 1
                        total_b += int(st.st_size)
                    except OSError:
                        pass
        return {"path": str(p), "file_count": cnt, "total_bytes": total_b}

    by_kind = {
        str(r["cache_kind"]): {"entries": int(r["entries"] or 0), "hits": int(r["hits"] or 0)}
        for r in kind_rows
    }
    return {
        "total_cache_entries": sum(v["entries"] for v in by_kind.values()),
        "total_cache_hits": sum(v["hits"] for v in by_kind.values()),
        "by_kind": by_kind,
        "history_count": hist_count,
        "race_count": race_count,
        "media_cache": _dir_stats(store.media_cache_dir),
        "replaced_backup": _dir_stats(store.replaced_backup_dir),
    }

def clear_scrape_cache(store: Any, *, cache_kind: str = "", clear_assets: bool = False) -> dict[str, Any]:
    with store._lock, store._connect() as conn:
        if cache_kind.strip():
            cur = conn.execute("DELETE FROM scrape_cache WHERE cache_kind = ?", (cache_kind.strip(),))
        else:
            cur = conn.execute("DELETE FROM scrape_cache")
        deleted_rows = int(cur.rowcount or 0)
    removed_files = 0
    if clear_assets and store.media_cache_dir.is_dir():
        for sub in ("posters", "fanarts", "seasons"):
            sp = store.media_cache_dir / sub
            if sp.is_dir():
                for f in list(sp.iterdir()):
                    if f.is_file():
                        try:
                            f.unlink()
                            removed_files += 1
                        except OSError:
                            pass
    return {"deleted_rows": deleted_rows, "removed_files": removed_files}

def record_scrape_history(store: Any,
    *,
    movie_id: int | None = None,
    folder_path: str = "",
    query: str = "",
    year: str = "",
    source: str = "auto",
    action: str = "search",
    matched_title: str = "",
    matched_source: str = "",
    matched_source_id: str = "",
    candidates: list[dict[str, Any]] | None = None,
    is_jav: bool = False,
) -> dict[str, Any]:
    clean_q = str(query or "").strip()
    now = _utc_now()
    compact_cands = [
        {
            "source": c.get("source", ""),
            "source_id": c.get("source_id", ""),
            "media_type": c.get("media_type", ""),
            "title": c.get("title", ""),
            "original_title": c.get("original_title", ""),
            "year": c.get("year", ""),
            "rating": c.get("rating", 0),
            "overview": str(c.get("overview") or "")[:240],
            "poster_url": c.get("poster_url", ""),
            "fanart_url": c.get("fanart_url", ""),
            "match_score": c.get("match_score", 0),
            "match_confidence": c.get("match_confidence", ""),
        }
        for c in (candidates or [])[:12]
        if isinstance(c, dict)
    ]
    with store._lock, store._connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO scrape_history (
                movie_id, folder_path, query, year, source, action,
                matched_title, matched_source, matched_source_id,
                candidate_count, candidates_json, is_jav, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(movie_id) if movie_id is not None else None,
                str(folder_path or ""),
                clean_q,
                str(year or ""),
                str(source or "auto"),
                str(action or "search"),
                str(matched_title or ""),
                str(matched_source or ""),
                str(matched_source_id or ""),
                len(candidates or []),
                json.dumps(compact_cands, ensure_ascii=False),
                1 if is_jav else 0,
                now,
            ),
        )
        hid = int(cur.lastrowid or 0)
        # Keep latest 500 records bounded cleanly
        conn.execute(
            """
            DELETE FROM scrape_history
            WHERE history_id NOT IN (
                SELECT history_id FROM scrape_history ORDER BY history_id DESC LIMIT 500
            )
            """
        )
    return {
        "history_id": hid,
        "movie_id": movie_id,
        "folder_path": folder_path,
        "query": clean_q,
        "year": year,
        "source": source,
        "action": action,
        "matched_title": matched_title,
        "matched_source": matched_source,
        "matched_source_id": matched_source_id,
        "candidate_count": len(candidates or []),
        "candidates": compact_cands,
        "created_at": now,
    }

def list_scrape_history(store: Any,
    *,
    movie_id: int | None = None,
    query: str = "",
    exclude_jav: bool = False,
    limit: int = 40,
) -> list[dict[str, Any]]:
    clauses: list[str] = ["1=1"]
    params: list[Any] = []
    if movie_id is not None:
        clauses.append("movie_id = ?")
        params.append(int(movie_id))
    if query.strip():
        like = f"%{query.strip()}%"
        clauses.append("(query LIKE ? OR matched_title LIKE ? OR folder_path LIKE ?)")
        params.extend([like, like, like])
    if exclude_jav:
        clauses.append("is_jav = 0")
    params.append(max(1, min(200, int(limit))))
    with store._lock, store._connect() as conn:
        rows = conn.execute(
            f"""
            SELECT * FROM scrape_history
            WHERE {' AND '.join(clauses)}
            ORDER BY history_id DESC
            LIMIT ?
            """,
            tuple(params),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        try:
            cands = json.loads(r["candidates_json"] or "[]")
        except Exception:
            cands = []
        out.append({
            "history_id": int(r["history_id"]),
            "movie_id": int(r["movie_id"]) if r["movie_id"] is not None else None,
            "folder_path": str(r["folder_path"] or ""),
            "query": str(r["query"] or ""),
            "year": str(r["year"] or ""),
            "source": str(r["source"] or "auto"),
            "action": str(r["action"] or "search"),
            "matched_title": str(r["matched_title"] or ""),
            "matched_source": str(r["matched_source"] or ""),
            "matched_source_id": str(r["matched_source_id"] or ""),
            "candidate_count": int(r["candidate_count"] or 0),
            "candidates": cands,
            "created_at": str(r["created_at"] or ""),
        })
    return out

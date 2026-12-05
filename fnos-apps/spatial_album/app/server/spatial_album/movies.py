"""Movie wall, NFO metadata parser, and watch history store for unified Feiniu Media Center."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import threading
from urllib.parse import quote
import uuid
from typing import Any
import xml.etree.ElementTree as ET

from spatial_album.thumbs import VIDEO_EXTS

POSTER_NAMES = ("poster.jpg", "poster.jpeg", "poster.png", "folder.jpg", "cover.jpg")
FANART_NAMES = ("fanart.jpg", "fanart.jpeg", "fanart.png", "backdrop.jpg", "backdrop.png")
IGNORED_DIRS = {"@eaDir", "#recycle", "$RECYCLE.BIN", ".Trash", "System Volume Information"}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _natural_key(s: str) -> list[Any]:
    return [int(p) if p.isdigit() else p.lower() for p in re.split(r"(\d+)", s)]


def _parse_nfo(nfo_path: Path) -> dict[str, Any]:
    """Parse standard Kodi/Emby/fnOS movie.nfo XML safely."""
    try:
        tree = ET.parse(nfo_path)
        root = tree.getroot()
    except Exception:
        return {}

    def txt(tag: str) -> str:
        el = root.find(tag)
        return el.text.strip() if el is not None and el.text else ""

    genres = [el.text.strip() for el in root.findall("genre") if el.text and el.text.strip()]
    directors = [el.text.strip() for el in root.findall("director") if el.text and el.text.strip()]
    actors = []
    for act in root.findall("actor"):
        name_el = act.find("name")
        if name_el is not None and name_el.text and name_el.text.strip():
            actors.append(name_el.text.strip())
        if len(actors) >= 12:
            break

    rating_val = 0.0
    try:
        r_str = txt("rating") or txt("userrating")
        if r_str:
            rating_val = round(float(r_str), 1)
    except ValueError:
        pass

    runtime_min = 0
    try:
        rt_str = txt("runtime")
        if rt_str:
            runtime_min = int(float(rt_str))
    except ValueError:
        pass

    year_str = txt("year")
    if not year_str and txt("premiered"):
        year_str = txt("premiered")[:4]

    return {
        "title": txt("title"),
        "original_title": txt("originaltitle"),
        "year": year_str,
        "rating": rating_val,
        "runtime_min": runtime_min,
        "plot": txt("plot") or txt("outline"),
        "genres": genres,
        "director": ", ".join(directors),
        "actors": actors,
    }


def _find_sidecar(folder: Path, video_stem: str, candidates: tuple[str, ...], suffix_tag: str) -> str:
    """Find sidecar image file matching stem or standard names inside `folder`."""
    for stem_try in (f"{video_stem}-{suffix_tag}.jpg", f"{video_stem}-{suffix_tag}.png", f"{video_stem}.jpg"):
        p = folder / stem_try
        if p.is_file():
            return str(p)
    for cname in candidates:
        p = folder / cname
        if p.is_file():
            return str(p)
    return ""


class MovieStore:
    """Manage dedicated movie/TV libraries, scraped NFO metadata, posters, and watch history."""

    def __init__(self, db_path: Path, thumbs_dir: Path) -> None:
        self.db_path = db_path
        self.thumbs_dir = thumbs_dir / "movies"
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS movie_libraries (
                    library_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    root_path TEXT UNIQUE NOT NULL,
                    category TEXT NOT NULL DEFAULT 'movie',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS movies (
                    movie_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    library_id TEXT NOT NULL,
                    folder_path TEXT UNIQUE NOT NULL,
                    title TEXT NOT NULL,
                    original_title TEXT NOT NULL DEFAULT '',
                    year TEXT NOT NULL DEFAULT '',
                    rating REAL NOT NULL DEFAULT 0,
                    runtime_min INTEGER NOT NULL DEFAULT 0,
                    plot TEXT NOT NULL DEFAULT '',
                    genres_json TEXT NOT NULL DEFAULT '[]',
                    director TEXT NOT NULL DEFAULT '',
                    actors_json TEXT NOT NULL DEFAULT '[]',
                    poster_path TEXT NOT NULL DEFAULT '',
                    fanart_path TEXT NOT NULL DEFAULT '',
                    nfo_path TEXT NOT NULL DEFAULT '',
                    video_files_json TEXT NOT NULL DEFAULT '[]',
                    primary_video_path TEXT NOT NULL DEFAULT '',
                    file_size INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (library_id) REFERENCES movie_libraries(library_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS watch_history (
                    movie_id INTEGER PRIMARY KEY,
                    video_path TEXT NOT NULL,
                    position_sec REAL NOT NULL DEFAULT 0,
                    duration_sec REAL NOT NULL DEFAULT 0,
                    completed INTEGER NOT NULL DEFAULT 0,
                    last_watched_at TEXT NOT NULL,
                    FOREIGN KEY (movie_id) REFERENCES movies(movie_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS playlist_items (
                    item_id TEXT PRIMARY KEY,
                    media_kind TEXT NOT NULL,
                    media_id INTEGER NOT NULL,
                    episode_index INTEGER NOT NULL DEFAULT 0,
                    title TEXT NOT NULL,
                    subtitle TEXT NOT NULL DEFAULT '',
                    video_path TEXT NOT NULL DEFAULT '',
                    thumb_url TEXT NOT NULL DEFAULT '',
                    sort_order INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_movies_lib ON movies(library_id, title);
                CREATE INDEX IF NOT EXISTS idx_movies_year ON movies(year DESC, rating DESC);
                CREATE INDEX IF NOT EXISTS idx_watch_recent ON watch_history(last_watched_at DESC);
                """
            )
            # Auto-seed known movie/anime/download folders if movie_libraries is empty
            cnt = conn.execute("SELECT COUNT(*) FROM movie_libraries").fetchone()[0]
            if cnt == 0:
                defaults = [
                    ("mov_anime", "动漫番剧", "/vol00/WDC WD5000AAKX-603CA0", "anime"),
                    ("mov_cinema", "电影库", "/vol00/ST1000NM0033-9ZM173", "movie"),
                    ("mov_collection", "影视收藏 (Hitachi)", "/vol00/Hitachi HDS721050CLA362", "jav"),
                    ("mov_dl", "Media Hub 下载目录", "/vol1/1000/tools/media-organizer/downloads", "downloads"),
                ]
                now = _utc_now()
                for lid, lbl, rpath, cat in defaults:
                    if Path(rpath).is_dir():
                        conn.execute(
                            "INSERT OR IGNORE INTO movie_libraries (library_id, label, root_path, category, created_at) VALUES (?, ?, ?, ?, ?)",
                            (lid, lbl, rpath, cat, now),
                        )
            conn.execute("UPDATE movie_libraries SET category = 'jav' WHERE library_id = 'mov_collection' AND category = 'movie'")
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(movies)").fetchall()}
            if "category_override" not in cols:
                conn.execute("ALTER TABLE movies ADD COLUMN category_override TEXT NOT NULL DEFAULT ''")

    def list_libraries(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT ml.*, (SELECT COUNT(*) FROM movies m WHERE m.library_id = ml.library_id) AS movie_count
                FROM movie_libraries ml
                ORDER BY ml.created_at ASC
                """
            ).fetchall()
        return [
            {**dict(r), "exists": Path(r["root_path"]).is_dir(), "movie_count": int(r["movie_count"] or 0)}
            for r in rows
        ]

    def add_library(self, label: str, root_path: str, category: str = "movie") -> dict[str, Any]:
        target = Path(root_path).resolve()
        if not target.is_dir():
            raise FileNotFoundError(f"影视目录不存在: {root_path}")
        lid = f"mov_{uuid.uuid4().hex[:8]}"
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO movie_libraries (library_id, label, root_path, category, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(root_path) DO UPDATE SET label = excluded.label, category = excluded.category
                """,
                (lid, label.strip() or target.name, str(target), category, now),
            )
            row = conn.execute("SELECT * FROM movie_libraries WHERE root_path = ?", (str(target),)).fetchone()
        return {**dict(row), "exists": True, "movie_count": 0}

    def remove_library(self, library_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM movie_libraries WHERE library_id = ?", (library_id,))
            return cur.rowcount > 0

    def update_library(
        self,
        library_id: str,
        *,
        label: str | None = None,
        root_path: str | None = None,
        category: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM movie_libraries WHERE library_id = ?", (library_id,)).fetchone()
            if not row:
                return None
            new_label = row["label"] if label is None else (label.strip() or row["label"])
            new_path = row["root_path"]
            if root_path is not None and root_path.strip():
                target = Path(root_path.strip()).resolve()
                if not target.is_dir():
                    raise FileNotFoundError(f"影视目录不存在: {root_path}")
                new_path = str(target)
            new_cat = row["category"] if category is None else category.strip().lower()
            conn.execute(
                "UPDATE movie_libraries SET label = ?, root_path = ?, category = ? WHERE library_id = ?",
                (new_label, new_path, new_cat, library_id),
            )
            updated = conn.execute(
                "SELECT ml.*, (SELECT COUNT(*) FROM movies m WHERE m.library_id = ml.library_id) AS movie_count FROM movie_libraries ml WHERE ml.library_id = ?",
                (library_id,),
            ).fetchone()
        return {**dict(updated), "exists": Path(new_path).is_dir()} if updated else None

    def rescan(self, library_id: str | None = None, progress_cb: Any = None) -> dict[str, Any]:
        """Scan movie libraries, parse NFO/posters/fanarts, and sync into `movies` table."""
        with self._lock, self._connect() as conn:
            if library_id:
                libs = conn.execute("SELECT * FROM movie_libraries WHERE library_id = ?", (library_id,)).fetchall()
            else:
                libs = conn.execute("SELECT * FROM movie_libraries").fetchall()

        if progress_cb:
            progress_cb(0, max(1, len(libs)), f"准备扫描 {len(libs)} 个影视库...")

        now = _utc_now()
        seen_folders: set[str] = set()
        upserted = 0
        scanned_libs: list[str] = []

        records: list[tuple[Any, ...]] = []
        for idx_l, lib in enumerate(libs):
            lid = lib["library_id"]
            root = Path(lib["root_path"])
            if not root.is_dir():
                continue
            scanned_libs.append(lid)
            if progress_cb:
                progress_cb(idx_l, len(libs), f"正在扫描影视库 [{lib['label']}] ({root})...")
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS and not d.startswith(".")]
                vids = sorted(
                    [f for f in filenames if not f.startswith(".") and Path(f).suffix.lower() in VIDEO_EXTS],
                    key=_natural_key,
                )
                if not vids:
                    continue

                dpath = Path(dirpath)
                valid_vids = []
                total_size = 0
                for vname in vids:
                    vp = dpath / vname
                    try:
                        sz = vp.stat().st_size
                    except OSError:
                        continue
                    if sz > 0:
                        total_size += sz
                        valid_vids.append({"name": vname, "path": str(vp), "size": sz})
                if not valid_vids:
                    continue

                # If video files sit directly in root dir, key each file individually so unrelated root movies don't merge
                if dpath == root:
                    for vf in valid_vids:
                        vp = Path(vf["path"])
                        nfo = dpath / f"{vp.stem}.nfo"
                        meta = _parse_nfo(nfo) if nfo.is_file() else {}
                        poster = _find_sidecar(dpath, vp.stem, (), "poster")
                        fanart = _find_sidecar(dpath, vp.stem, (), "fanart")
                        seen_folders.add(str(vp))
                        records.append((
                            lid, str(vp), meta.get("title") or vp.stem, meta.get("original_title", ""),
                            meta.get("year", ""), meta.get("rating", 0.0), meta.get("runtime_min", 0),
                            meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                            meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                            poster, fanart, str(nfo) if nfo.is_file() else "",
                            json.dumps([vf], ensure_ascii=False), str(vp), vf["size"], now,
                        ))
                    continue

                seen_folders.add(dirpath)
                primary = valid_vids[0]
                p_stem = Path(primary["name"]).stem
                nfo_path = dpath / "movie.nfo"
                if not nfo_path.is_file():
                    for alt_name in (f"{p_stem}.nfo", "tvshow.nfo"):
                        alt_nfo = dpath / alt_name
                        if alt_nfo.is_file():
                            nfo_path = alt_nfo
                            break
                meta = _parse_nfo(nfo_path) if nfo_path.is_file() else {}
                poster = _find_sidecar(dpath, p_stem, POSTER_NAMES, "poster")
                fanart = _find_sidecar(dpath, p_stem, FANART_NAMES, "fanart")
                clean_title = meta.get("title") or re.sub(r"\(\d{4}\)$", "", dpath.name).strip()
                yr = meta.get("year") or (re.search(r"\((\d{4})\)", dpath.name).group(1) if re.search(r"\((\d{4})\)", dpath.name) else "")

                records.append((
                    lid, dirpath, clean_title, meta.get("original_title", ""),
                    yr, meta.get("rating", 0.0), meta.get("runtime_min", 0),
                    meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                    meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                    poster, fanart, str(nfo_path) if nfo_path.is_file() else "",
                    json.dumps(valid_vids, ensure_ascii=False), primary["path"], total_size, now,
                ))

        with self._lock, self._connect() as conn:
            if records:
                conn.executemany(
                    """
                    INSERT INTO movies (
                        library_id, folder_path, title, original_title, year, rating, runtime_min,
                        plot, genres_json, director, actors_json, poster_path, fanart_path, nfo_path,
                        video_files_json, primary_video_path, file_size, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(folder_path) DO UPDATE SET
                        library_id = excluded.library_id,
                        title = excluded.title,
                        original_title = excluded.original_title,
                        year = excluded.year,
                        rating = excluded.rating,
                        runtime_min = excluded.runtime_min,
                        plot = excluded.plot,
                        genres_json = excluded.genres_json,
                        director = excluded.director,
                        actors_json = excluded.actors_json,
                        poster_path = excluded.poster_path,
                        fanart_path = excluded.fanart_path,
                        nfo_path = excluded.nfo_path,
                        video_files_json = excluded.video_files_json,
                        primary_video_path = excluded.primary_video_path,
                        file_size = excluded.file_size,
                        updated_at = CASE
                            WHEN movies.nfo_path != excluded.nfo_path
                              OR movies.poster_path != excluded.poster_path
                              OR movies.fanart_path != excluded.fanart_path
                              OR movies.title != excluded.title
                            THEN excluded.updated_at
                            ELSE movies.updated_at
                        END
                    """,
                    records,
                )
                upserted = len(records)

            if scanned_libs:
                placeholders = ",".join("?" for _ in scanned_libs)
                existing = conn.execute(
                    f"SELECT movie_id, folder_path FROM movies WHERE library_id IN ({placeholders})",
                    tuple(scanned_libs),
                ).fetchall()
                to_del = [(r["movie_id"],) for r in existing if r["folder_path"] not in seen_folders]
                if to_del:
                    conn.executemany("DELETE FROM movies WHERE movie_id = ?", to_del)

            total = conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0]
        return {"scanned_libraries": scanned_libs, "upserted": upserted, "total_movies": int(total)}

    def _row_to_movie(self, r: sqlite3.Row) -> dict[str, Any]:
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
            "director": r["director"],
            "actors": json.loads(r["actors_json"] or "[]"),
            "has_nfo": bool(r["nfo_path"]),
            "poster_url": f"/api/v1/movies/{mid}/poster?v={ver}",
            "fanart_url": f"/api/v1/movies/{mid}/fanart?v={ver}" if r["fanart_path"] else f"/api/v1/movies/{mid}/poster?v={ver}",
            "videos": videos,
            "episode_count": len(videos),
            "file_size": int(r["file_size"] or 0),
            "watch": {
                "video_path": r["watch_video_path"] if "watch_video_path" in r.keys() else "",
                "position_sec": pos,
                "duration_sec": dur,
                "percent": pct,
                "completed": bool(r["completed"]) if "completed" in r.keys() else False,
                "last_watched_at": r["last_watched_at"] if "last_watched_at" in r.keys() else "",
            },
        }

    def list_movies(
        self,
        *,
        library_id: str = "all",
        category: str = "",
        scrape_status: str = "all",
        genre: str = "",
        year: str = "",
        query: str = "",
        only_watched: bool = False,
        offset: int = 0,
        limit: int = 40,
    ) -> dict[str, Any]:
        clauses = ["1=1"]
        params: list[Any] = []
        if library_id and library_id != "all":
            clauses.append("m.library_id = ?")
            params.append(library_id)
        if category and category != "all":
            clauses.append("COALESCE(NULLIF(m.category_override, ''), ml.category) = ?")
            params.append(category)
        if scrape_status == "scraped":
            clauses.append("m.nfo_path != ''")
        elif scrape_status == "unscraped":
            clauses.append("m.nfo_path = ''")
        if year:
            clauses.append("m.year = ?")
            params.append(year)
        if genre:
            clauses.append("m.genres_json LIKE ?")
            params.append(f'%"{genre}"%')
        if only_watched:
            clauses.append("wh.last_watched_at IS NOT NULL")
        if query.strip():
            like = f"%{query.strip()}%"
            clauses.append("(m.title LIKE ? OR m.original_title LIKE ? OR m.actors_json LIKE ? OR m.director LIKE ? OR m.folder_path LIKE ?)")
            params.extend([like, like, like, like, like])

        where_sql = "WHERE " + " AND ".join(clauses)
        order_sql = "ORDER BY wh.last_watched_at DESC, m.movie_id DESC" if only_watched else "ORDER BY m.updated_at DESC, m.rating DESC, m.movie_id DESC"
        clean_limit = max(1, min(limit, 120))
        clean_offset = max(0, offset)

        with self._lock, self._connect() as conn:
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
                """
                SELECT m.*, ml.category AS lib_category, wh.video_path AS watch_video_path, wh.position_sec, wh.duration_sec, wh.completed, wh.last_watched_at
                FROM watch_history wh
                JOIN movies m ON m.movie_id = wh.movie_id
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                WHERE wh.position_sec > 5
                ORDER BY wh.last_watched_at DESC
                LIMIT 12
                """
            ).fetchall()

            genre_rows = conn.execute("SELECT genres_json FROM movies WHERE genres_json != '[]'").fetchall()
            year_rows = conn.execute("SELECT DISTINCT year FROM movies WHERE year != '' ORDER BY year DESC").fetchall()

        genres_set: set[str] = set()
        for gr in genre_rows:
            try:
                genres_set.update(json.loads(gr["genres_json"]))
            except Exception:
                pass

        items = [self._row_to_movie(r) for r in rows]
        next_offset = clean_offset + len(items)
        return {
            "total": int(total),
            "offset": clean_offset,
            "next_offset": next_offset,
            "has_more": next_offset < int(total),
            "movies": items,
            "continue_watching": [self._row_to_movie(r) for r in continue_rows] if clean_offset == 0 else [],
            "genres": sorted(genres_set) if clean_offset == 0 else [],
            "years": [r["year"] for r in year_rows] if clean_offset == 0 else [],
        }

    def get_movie(self, movie_id: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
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
            return self._row_to_movie(row) if row else None

    def update_movie_metadata(self, movie_id: int, meta: dict[str, Any]) -> dict[str, Any]:
        """Persist freshly scraped NFO/poster/fanart fields back into `movies` row."""
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE movies SET
                    title = ?, original_title = ?, year = ?, rating = ?, runtime_min = ?,
                    plot = ?, genres_json = ?, director = ?, actors_json = ?,
                    poster_path = COALESCE(NULLIF(?, ''), poster_path),
                    fanart_path = COALESCE(NULLIF(?, ''), fanart_path),
                    nfo_path = ?, updated_at = ?
                WHERE movie_id = ?
                """,
                (
                    meta["title"], meta.get("original_title", ""), meta.get("year", ""),
                    float(meta.get("rating") or 0), int(meta.get("runtime_min") or 0),
                    meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                    meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                    meta.get("poster_path", ""), meta.get("fanart_path", ""),
                    meta.get("nfo_path", ""), now, movie_id,
                ),
            )
        return self.get_movie(movie_id) or {}

    def get_raw_movie_row(self, movie_id: int) -> sqlite3.Row | None:
        with self._lock, self._connect() as conn:
            return conn.execute("SELECT * FROM movies WHERE movie_id = ?", (movie_id,)).fetchone()

    def set_movie_category(self, movie_id: int, category: str) -> dict[str, Any] | None:
        clean = category.strip().lower()
        if clean not in ("", "movie", "series", "anime", "jav"):
            raise ValueError(f"Unsupported category: {category}")
        now = _utc_now()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE movies SET category_override = ?, updated_at = ? WHERE movie_id = ?",
                (clean, now, movie_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_movie(movie_id)

    def delete_movie(self, movie_id: int, *, delete_files: bool = False) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT m.*, ml.root_path AS lib_root
                FROM movies m
                JOIN movie_libraries ml ON ml.library_id = m.library_id
                WHERE m.movie_id = ?
                """,
                (movie_id,),
            ).fetchone()
            if not row:
                raise FileNotFoundError("影片不存在")

            removed_files: list[str] = []
            if delete_files:
                target = Path(row["folder_path"])
                lib_root = Path(row["lib_root"]).resolve()
                try:
                    resolved = target.resolve()
                except OSError:
                    resolved = target
                if target.is_dir():
                    if resolved == lib_root or lib_root not in resolved.parents:
                        raise PermissionError("拒绝删除影视库根目录")
                    shutil.rmtree(target)
                    removed_files.append(str(target))
                else:
                    candidates: set[Path] = set()
                    for vf in json.loads(row["video_files_json"] or "[]"):
                        if vf.get("path"):
                            candidates.add(Path(vf["path"]))
                    for k in ("poster_path", "fanart_path", "nfo_path", "primary_video_path"):
                        if row[k]:
                            candidates.add(Path(row[k]))
                    for fp in candidates:
                        try:
                            rf = fp.resolve()
                            if fp.is_file() and (lib_root in rf.parents or rf == lib_root):
                                fp.unlink()
                                removed_files.append(str(fp))
                        except OSError:
                            continue

            conn.execute("DELETE FROM watch_history WHERE movie_id = ?", (movie_id,))
            conn.execute("DELETE FROM playlist_items WHERE media_kind = 'movie' AND media_id = ?", (movie_id,))
            conn.execute("DELETE FROM movies WHERE movie_id = ?", (movie_id,))
        return {"deleted": True, "movie_id": movie_id, "deleted_files": delete_files, "removed_paths": removed_files}

    def relocate_organized_jav(
        self,
        movie_id: int,
        target_dir: str,
        video_paths: list[str],
        meta: dict[str, Any],
    ) -> dict[str, Any] | None:
        now = _utc_now()
        vlist = []
        total_size = 0
        for vp in video_paths:
            p = Path(vp)
            if p.is_file():
                sz = p.stat().st_size
                total_size += sz
                vlist.append({"name": p.name, "path": str(p), "size": sz})
        primary_vp = vlist[0]["path"] if vlist else ""
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE movies SET
                    folder_path = ?, title = ?, original_title = ?, year = ?, rating = ?,
                    runtime_min = ?, plot = ?, genres_json = ?, director = ?, actors_json = ?,
                    poster_path = COALESCE(NULLIF(?, ''), poster_path),
                    fanart_path = COALESCE(NULLIF(?, ''), fanart_path),
                    nfo_path = ?, video_files_json = ?, primary_video_path = ?, file_size = ?,
                    category_override = 'jav', updated_at = ?
                WHERE movie_id = ?
                """,
                (
                    target_dir,
                    meta.get("title", ""), meta.get("original_title", ""), meta.get("year", ""),
                    float(meta.get("rating") or 0), int(meta.get("runtime_min") or 0),
                    meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                    meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                    meta.get("poster_path", ""), meta.get("fanart_path", ""),
                    meta.get("nfo_path", ""), json.dumps(vlist, ensure_ascii=False), primary_vp,
                    total_size, now, movie_id,
                ),
            )
        return self.get_movie(movie_id)

    def remove_movie_episode(
        self,
        movie_id: int,
        *,
        video_path: str,
        delete_file: bool = False,
    ) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT m.*, ml.root_path AS lib_root FROM movies m JOIN movie_libraries ml ON ml.library_id = m.library_id WHERE m.movie_id = ?",
                (movie_id,),
            ).fetchone()
            if not row:
                raise FileNotFoundError("影片不存在")
            videos = json.loads(row["video_files_json"] or "[]")
            kept = [v for v in videos if v.get("path") != video_path]
            if len(kept) == len(videos):
                raise FileNotFoundError("未找到指定分集文件")

            if delete_file:
                vp = Path(video_path)
                lib_root = Path(row["lib_root"]).resolve()
                if vp.is_file() and (lib_root in vp.resolve().parents):
                    vp.unlink()

            conn.execute("DELETE FROM playlist_items WHERE media_kind = 'movie' AND media_id = ? AND video_path = ?", (movie_id, video_path))

            if not kept:
                conn.execute("DELETE FROM watch_history WHERE movie_id = ?", (movie_id,))
                conn.execute("DELETE FROM movies WHERE movie_id = ?", (movie_id,))
                return {"movie_deleted": True, "movie": None}

            total_sz = sum(int(v.get("size") or 0) for v in kept)
            primary_vp = kept[0]["path"]
            now = _utc_now()
            conn.execute(
                "UPDATE movies SET video_files_json = ?, primary_video_path = ?, file_size = ?, updated_at = ? WHERE movie_id = ?",
                (json.dumps(kept, ensure_ascii=False), primary_vp, total_sz, now, movie_id),
            )
        return {"movie_deleted": False, "movie": self.get_movie(movie_id)}

    def list_playlist(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM playlist_items ORDER BY sort_order ASC, created_at ASC").fetchall()
        return [dict(r) for r in rows]

    def add_playlist_item(
        self,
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
        with self._lock, self._connect() as conn:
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

    def remove_playlist_item(self, item_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM playlist_items WHERE item_id = ?", (item_id,))
            return cur.rowcount > 0

    def clear_playlist(self) -> int:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM playlist_items")
            return cur.rowcount

    def save_watch_progress(
        self,
        movie_id: int,
        *,
        video_path: str,
        position_sec: float,
        duration_sec: float,
        completed: bool | None = None,
    ) -> dict[str, Any]:
        is_done = completed if completed is not None else (duration_sec > 0 and position_sec >= duration_sec * 0.92)
        now = _utc_now()
        with self._lock, self._connect() as conn:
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
        return {"movie_id": movie_id, "position_sec": position_sec, "duration_sec": duration_sec, "completed": is_done, "last_watched_at": now}

    def get_or_build_poster(self, movie_id: int, kind: str = "poster") -> Path | None:
        row = self.get_raw_movie_row(movie_id)
        if not row:
            return None
        field = "fanart_path" if kind == "fanart" else "poster_path"
        img_str = row[field] or row["poster_path"]
        if img_str and Path(img_str).is_file():
            return Path(img_str)

        video_str = row["primary_video_path"]
        if not video_str or not Path(video_str).is_file():
            return None
        key = hashlib.sha1(video_str.encode("utf-8")).hexdigest()
        out = self.thumbs_dir / f"{key}.jpg"
        if out.is_file():
            return out
        for seek in ("15", "2", "0"):
            proc = subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-ss", seek, "-i", video_str, "-frames:v", "1", "-vf", "scale=480:-1", str(out)],
                capture_output=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0 and out.is_file() and out.stat().st_size > 100:
                return out
        return None

"""Movie wall facade delegating domain logic to `spatial_album.cinema.*`."""

from __future__ import annotations

import logging
from pathlib import Path
import sqlite3
import threading
from typing import Any
import uuid

from spatial_album import migrations
from spatial_album.cinema import (
    actors_and_discover,
    catalog_mutations,
    catalog_query,
    downloads,
    file_ops,
    mediainfo,
    races,
    scanner,
    scrape_store,
    user_lists,
)
from spatial_album.cinema.parsing import (  # noqa: F401 - backwards-compatible re-exports
    FANART_NAMES,
    IGNORED_DIRS,
    IGNORED_DIRS_LOW as _IGNORED_DIRS_LOW,
    LANDSCAPE_IMAGE_EXTS,
    POSTER_NAMES,
    SUBTITLE_CLEAN_EXTS,
    _CN_NUM_MAP,
    _CODEC_OR_RES_NUM_RE,
    _CONTAINER_DIR_NAMES,
    _EN_ORD_MAP,
    _EP_CODE_RE,
    _FRANCHISE_RULES,
    _MULTI_DISC_RE,
    _NAMED_SEASON_RE,
    _SEASON_DIR_RE,
    _clean_dir_token,
    _compute_movie_collections,
    _extract_sequel_base,
    _find_season_poster,
    _find_sidecar,
    _natural_key,
    _normalize_collection_name,
    _parse_episode_info,
    _parse_iso_ts,
    _parse_nfo,
    _parse_season_dir,
    _parse_speed_kbps,
    _to_season_int,
    _utc_now,
    parse_ffprobe_fps,
)

logger = logging.getLogger("spatial_album.movies")


class MovieStore:
    """Manage dedicated movie/TV libraries, scraped NFO metadata, posters, and watch history."""

    def __init__(self, db_path: Path, thumbs_dir: Path) -> None:
        self.db_path = db_path
        self.thumbs_dir = thumbs_dir / "movies"
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        # Dedicated persistent asset cache folder & safe video replacement backups
        self.media_cache_dir = self.db_path.parent / "media_cache"
        self.media_cache_dir.mkdir(parents=True, exist_ok=True)
        self.replaced_backup_dir = self.db_path.parent / "replaced_backup"
        self.replaced_backup_dir.mkdir(parents=True, exist_ok=True)
        self.actors_dir = self.media_cache_dir / "actors"
        self.actors_dir.mkdir(parents=True, exist_ok=True)
        self.legacy_actors_dir = self.thumbs_dir / "actors"
        self.actors_cache_file = self.thumbs_dir / "actors_cache.json"
        self.ignored_paths_file = self.db_path.parent / "ignored_movie_paths.json"
        self.search_history_file = self.db_path.parent / "movie_search_history.json"
        self.downloads_file = self.db_path.parent / "movie_downloads.json"
        self.watchlist_file = self.db_path.parent / "movie_watchlist.json"
        self.episode_progress_file = self.db_path.parent / "movie_episode_progress.json"
        self.online_history_file = self.db_path.parent / "movie_online_history.json"
        self.movie_merges_file = self.db_path.parent / "movie_merges.json"
        self.episode_meta_cache_file = self.thumbs_dir / "episode_meta_cache.json"
        self._lock = threading.RLock()
        self._mediainfo_cache: dict[tuple[str, int, int], dict[str, Any]] = {}
        self._acquire_port: Any = None
        self._init_schema()

    def bind_acquire_port(self, port: Any) -> None:
        """Bind built-in AcquirePort for in-process download and race execution."""
        self._acquire_port = port

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            migrations.apply(conn, "movies")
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

    # ---- Library CRUD & Cross-Domain Contract ----

    def list_library_roots(self) -> list[str]:
        """影视库根目录（已 resolve），供相册扫描等跨域调用。"""
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT root_path FROM movie_libraries").fetchall()
        return [str(Path(r["root_path"]).resolve()) for r in rows]

    def list_libraries(self, *, exclude_jav: bool = False) -> list[dict[str, Any]]:
        where_sql = "WHERE LOWER(ml.category) != 'jav'" if exclude_jav else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT ml.*, (SELECT COUNT(*) FROM movies m WHERE m.library_id = ml.library_id) AS movie_count
                FROM movie_libraries ml
                {where_sql}
                ORDER BY ml.created_at ASC
                """
            ).fetchall()
        return [{**dict(r), "exists": Path(r["root_path"]).is_dir(), "movie_count": int(r["movie_count"] or 0)} for r in rows]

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
        self, library_id: str, *, label: str | None = None, root_path: str | None = None, category: str | None = None,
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
            conn.execute("UPDATE movie_libraries SET label = ?, root_path = ?, category = ? WHERE library_id = ?", (new_label, new_path, new_cat, library_id))
            updated = conn.execute("SELECT ml.*, (SELECT COUNT(*) FROM movies m WHERE m.library_id = ml.library_id) AS movie_count FROM movie_libraries ml WHERE ml.library_id = ?", (library_id,)).fetchone()
        return {**dict(updated), "exists": Path(new_path).is_dir()} if updated else None

    def movie_exists(self, movie_id: int) -> bool:
        return catalog_query.movie_exists(self, movie_id)

    # ---- Scanner ----

    def rescan(self, library_id: str | None = None, progress_cb: Any = None) -> dict[str, Any]:
        return scanner.rescan_movies(self, library_id=library_id, progress_cb=progress_cb)

    # ---- Catalog Query ----

    def _row_to_movie(self, r: sqlite3.Row) -> dict[str, Any]:
        return catalog_query._row_to_movie(self, r)

    def list_movies(self, **kwargs: Any) -> dict[str, Any]:
        return catalog_query.list_movies(self, **kwargs)

    def get_movie(self, movie_id: int) -> dict[str, Any] | None:
        return catalog_query.get_movie(self, movie_id)

    def get_raw_movie_row(self, movie_id: int) -> sqlite3.Row | None:
        return catalog_query.get_raw_movie_row(self, movie_id)

    # ---- Catalog Mutations ----

    def update_movie_metadata(self, movie_id: int, meta: dict[str, Any]) -> dict[str, Any]:
        return catalog_mutations.update_movie_metadata(self, movie_id, meta)

    def patch_movie_extra_metadata(self, movie_id: int, *, country: str = "", collection_name: str = "") -> dict[str, Any] | None:
        return catalog_mutations.patch_movie_extra_metadata(self, movie_id, country=country, collection_name=collection_name)

    def set_movie_category(self, movie_id: int, category: str) -> dict[str, Any] | None:
        return catalog_mutations.set_movie_category(self, movie_id, category)

    def delete_movie(self, movie_id: int, *, delete_files: bool = False) -> dict[str, Any]:
        return catalog_mutations.delete_movie(self, movie_id, delete_files=delete_files)

    def relocate_organized_jav(self, movie_id: int, target_dir: str, video_paths: list[str], meta: dict[str, Any]) -> dict[str, Any] | None:
        return catalog_mutations.relocate_organized_jav(self, movie_id, target_dir, video_paths, meta)

    def remove_movie_episode(self, movie_id: int, *, video_path: str, delete_file: bool = False) -> dict[str, Any]:
        return catalog_mutations.remove_movie_episode(self, movie_id, video_path=video_path, delete_file=delete_file)

    def set_user_marks(self, movie_id: int, *, liked: bool | None = None, watched: bool | None = None, user_rating: float | None = None) -> dict[str, Any] | None:
        return catalog_mutations.set_user_marks(self, movie_id, liked=liked, watched=watched, user_rating=user_rating)

    def clear_scrape_metadata(self, movie_id: int, *, clear_artwork: bool = True) -> dict[str, Any] | None:
        return catalog_mutations.clear_scrape_metadata(self, movie_id, clear_artwork=clear_artwork)

    # ---- MediaInfo / Posters / Fanarts ----

    @staticmethod
    def _extract_tech_specs(vpath: Path, title_hint: str = "") -> tuple[str, str, str]:
        return mediainfo.extract_tech_specs(vpath, title_hint=title_hint)

    @staticmethod
    def _parse_ffprobe_fps(rate_str: str) -> float | None:
        return parse_ffprobe_fps(rate_str)

    def get_season_poster_file(self, movie_id: int, season: int) -> Path | None:
        return mediainfo.get_season_poster_file(self, movie_id, season)

    def get_or_build_poster(self, movie_id: int, kind: str = "poster") -> Path | None:
        return mediainfo.get_or_build_poster(self, movie_id, kind=kind)

    def _collect_fanart_paths(self, movie_id: int) -> list[Path]:
        return mediainfo.collect_fanart_paths(self, movie_id)

    def list_fanarts(self, movie_id: int) -> list[dict[str, Any]]:
        return mediainfo.list_fanarts(self, movie_id)

    def get_fanart_file(self, movie_id: int, index: int | None = None) -> Path | None:
        return mediainfo.get_fanart_file(self, movie_id, index=index)

    def get_movie_mediainfo(self, movie_id: int, episode_index: int = 0) -> dict[str, Any] | None:
        return mediainfo.get_movie_mediainfo(self, movie_id, episode_index=episode_index)

    # ---- File Ops ----

    def clean_movie_filenames(self, movie_id: int) -> dict[str, Any] | None:
        return file_ops.clean_movie_filenames(self, movie_id)

    @staticmethod
    def _discover_video_files(paths: list[str], fallback_dir: str = "") -> list[Path]:
        return file_ops.discover_video_files(paths, fallback_dir=fallback_dir)

    def replace_movie_videos(self, movie_id: int, new_video_paths: list[str | Path]) -> dict[str, Any]:
        return file_ops.replace_movie_videos(self, movie_id, new_video_paths)

    # ---- Actors & Discover ----

    def _actor_avatar_path(self, name: str) -> Path:
        return actors_and_discover.actor_avatar_path(self, name)

    def get_actor_avatar_file(self, name: str) -> Path | None:
        return actors_and_discover.get_actor_avatar_file(self, name)

    def _load_actors_cache(self) -> dict[str, dict[str, Any]]:
        return actors_and_discover.load_actors_cache(self)

    def _save_actors_cache(self, cache: dict[str, dict[str, Any]]) -> None:
        actors_and_discover.save_actors_cache(self, cache)

    def get_actor_profile(self, name: str, *, exclude_jav: bool = False, include_remote: bool = True, tmdb_client: Any = None, proxy: str | None = None) -> dict[str, Any]:
        return actors_and_discover.get_actor_profile(self, name, exclude_jav=exclude_jav, include_remote=include_remote, tmdb_client=tmdb_client, proxy=proxy)

    def get_episode_metadata(self, movie_id: int, season: int = 1, *, tmdb_client: Any = None, refresh: bool = False) -> dict[str, Any]:
        return actors_and_discover.get_episode_metadata(self, movie_id, season, tmdb_client=tmdb_client, refresh=refresh)

    def _local_title_index(self, *, exclude_jav: bool = False) -> dict[str, int]:
        return actors_and_discover.local_title_index(self, exclude_jav=exclude_jav)

    @staticmethod
    def _match_in_local(title: str, orig_title: str, local_idx: dict[str, int]) -> int | None:
        return actors_and_discover.match_in_local(title, orig_title, local_idx)

    def get_discover_feed(self, kind: str = "trending", page: int = 1, *, exclude_jav: bool = False, tmdb_client: Any = None, refresh: bool = False) -> dict[str, Any]:
        return actors_and_discover.get_discover_feed(self, kind=kind, page=page, exclude_jav=exclude_jav, tmdb_client=tmdb_client, refresh=refresh)

    def get_collection_missing(self, collection_name: str, *, exclude_jav: bool = False, tmdb_client: Any = None, refresh: bool = False) -> dict[str, Any]:
        return actors_and_discover.get_collection_missing(self, collection_name, exclude_jav=exclude_jav, tmdb_client=tmdb_client, refresh=refresh)

    # ---- User Lists & Merges ----

    @staticmethod
    def _norm_path_key(path_str: str) -> str:
        return user_lists.norm_path_key(path_str)

    def _load_ignored_paths(self) -> set[str]:
        return user_lists.load_ignored_paths(self)

    def _save_ignored_paths_list(self, entries: list[str]) -> None:
        user_lists.save_ignored_paths_list(self, entries)

    def _add_ignored_path(self, folder_path: str) -> None:
        user_lists.add_ignored_path(self, folder_path)

    def list_ignored_paths(self) -> list[str]:
        return user_lists.list_ignored_paths(self)

    def unignore_path(self, folder_path: str) -> bool:
        return user_lists.unignore_path(self, folder_path)

    def clear_ignored_paths(self) -> int:
        return user_lists.clear_ignored_paths(self)

    def list_playlist(self, *, exclude_jav: bool = False) -> list[dict[str, Any]]:
        return user_lists.list_playlist(self, exclude_jav=exclude_jav)

    def add_playlist_item(self, *, media_kind: str, media_id: int, episode_index: int = 0, title: str, subtitle: str = "", video_path: str = "", thumb_url: str = "") -> dict[str, Any]:
        return user_lists.add_playlist_item(self, media_kind=media_kind, media_id=media_id, episode_index=episode_index, title=title, subtitle=subtitle, video_path=video_path, thumb_url=thumb_url)

    def remove_playlist_item(self, item_id: str) -> bool:
        return user_lists.remove_playlist_item(self, item_id)

    def clear_playlist(self) -> int:
        return user_lists.clear_playlist(self)

    def save_watch_progress(self, movie_id: int, *, video_path: str, position_sec: float, duration_sec: float, completed: bool | None = None) -> dict[str, Any]:
        return user_lists.save_watch_progress(self, movie_id, video_path=video_path, position_sec=position_sec, duration_sec=duration_sec, completed=completed)

    def set_skip_intro(self, movie_id: int, seconds: int) -> int:
        return user_lists.set_skip_intro(self, movie_id, seconds)

    def _read_json_list(self, path: Path) -> list[dict[str, Any]]:
        return user_lists.read_json_list(self, path)

    def _write_json_list(self, path: Path, items: list[dict[str, Any]]) -> None:
        user_lists.write_json_list(self, path, items)

    def list_search_history(self, *, exclude_jav: bool = False) -> list[dict[str, Any]]:
        return user_lists.list_search_history(self, exclude_jav=exclude_jav)

    def record_search_history(self, entry: dict[str, Any]) -> list[dict[str, Any]]:
        return user_lists.record_search_history(self, entry)

    def delete_search_history(self, entry_id: str = "") -> list[dict[str, Any]]:
        return user_lists.delete_search_history(self, entry_id=entry_id)

    def _read_json_dict(self, path: Path) -> dict[str, Any]:
        return user_lists.read_json_dict(self, path)

    def _write_json_dict(self, path: Path, data: dict[str, Any]) -> None:
        user_lists.write_json_dict(self, path, data)

    def list_watchlist(self, *, exclude_jav: bool = False) -> list[dict[str, Any]]:
        return user_lists.list_watchlist(self, exclude_jav=exclude_jav)

    def add_watchlist_item(self, payload: dict[str, Any]) -> dict[str, Any]:
        return user_lists.add_watchlist_item(self, payload)

    def remove_watchlist_item(self, item_id: str) -> list[dict[str, Any]]:
        return user_lists.remove_watchlist_item(self, item_id)

    def list_movie_merges(self) -> dict[str, list[str]]:
        return user_lists.list_movie_merges(self)

    def merge_movies(self, primary_id: int, secondary_ids: list[int]) -> dict[str, Any]:
        return user_lists.merge_movies(self, primary_id, secondary_ids)

    def unmerge_movie(self, primary_id: int) -> dict[str, Any]:
        return user_lists.unmerge_movie(self, primary_id)

    # ---- Scrape Cache & History ----

    @staticmethod
    def _parse_iso_ts(val: Any) -> float:
        return _parse_iso_ts(val)

    def get_scrape_cache(self, cache_kind: str, cache_key: str, *, max_age_sec: int = 7 * 86400) -> Any | None:
        return scrape_store.get_scrape_cache(self, cache_kind, cache_key, max_age_sec=max_age_sec)

    def set_scrape_cache(self, cache_kind: str, cache_key: str, payload: Any, *, query_norm: str = "", source: str = "auto") -> None:
        scrape_store.set_scrape_cache(self, cache_kind, cache_key, payload, query_norm=query_norm, source=source)

    def get_scrape_cache_stats(self) -> dict[str, Any]:
        return scrape_store.get_scrape_cache_stats(self)

    def clear_scrape_cache(self, *, cache_kind: str = "", clear_assets: bool = False) -> dict[str, Any]:
        return scrape_store.clear_scrape_cache(self, cache_kind=cache_kind, clear_assets=clear_assets)

    def record_scrape_history(self, *, movie_id: int | None = None, folder_path: str = "", query: str = "", year: str = "", source: str = "auto", action: str = "search", matched_title: str = "", matched_source: str = "", matched_source_id: str = "", candidates: list[dict[str, Any]] | None = None, is_jav: bool = False) -> dict[str, Any]:
        return scrape_store.record_scrape_history(self, movie_id=movie_id, folder_path=folder_path, query=query, year=year, source=source, action=action, matched_title=matched_title, matched_source=matched_source, matched_source_id=matched_source_id, candidates=candidates, is_jav=is_jav)

    def list_scrape_history(self, *, movie_id: int | None = None, query: str = "", exclude_jav: bool = False, limit: int = 40) -> list[dict[str, Any]]:
        return scrape_store.list_scrape_history(self, movie_id=movie_id, query=query, exclude_jav=exclude_jav, limit=limit)

    # ---- Downloads & Races ----

    @staticmethod
    def _parse_speed_kbps(task: dict[str, Any]) -> float:
        return _parse_speed_kbps(task)

    def upsert_movie_download(self, payload: dict[str, Any]) -> dict[str, Any]:
        return downloads.upsert_movie_download(self, payload)

    def list_movie_downloads(self, *, exclude_jav: bool = False, hub_base_url: str = "") -> list[dict[str, Any]]:
        return downloads.list_movie_downloads(self, exclude_jav=exclude_jav, hub_base_url=hub_base_url)

    def remove_movie_download(self, dl_id: str = "") -> list[dict[str, Any]]:
        return downloads.remove_movie_download(self, dl_id=dl_id)

    def _serialize_race_row(self, row: sqlite3.Row) -> dict[str, Any]:
        return downloads.serialize_race_row(self, row)

    @staticmethod
    def _hub_push_candidate(hub_base_url: str, cand: dict[str, Any], save_dir: str, media_type: str = "movie", *, push_fn: Any = None, acquire_port: Any = None) -> tuple[bool, str, str]:
        return downloads.hub_push_candidate(hub_base_url, cand, save_dir, media_type=media_type, push_fn=push_fn, acquire_port=acquire_port)

    @staticmethod
    def _hub_cancel_gid(hub_base_url: str, gid: str, *, cancel_fn: Any = None, acquire_port: Any = None) -> None:
        downloads.hub_cancel_gid(hub_base_url, gid, cancel_fn=cancel_fn, acquire_port=acquire_port)

    @staticmethod
    def _hub_fetch_aria2_tasks(hub_base_url: str, *, acquire_port: Any = None) -> list[dict[str, Any]]:
        return downloads.hub_fetch_aria2_tasks(hub_base_url, acquire_port=acquire_port)

    def create_download_race(self, payload: dict[str, Any], *, hub_base_url: str = "", push_fn: Any = None) -> dict[str, Any]:
        return races.create_download_race(self, payload, hub_base_url=hub_base_url, push_fn=push_fn)

    def get_download_race(self, race_id: str) -> dict[str, Any] | None:
        return races.get_download_race(self, race_id)

    def has_active_download_races(self) -> bool:
        return races.has_active_download_races(self)

    def list_download_races(self, *, exclude_jav: bool = False, include_finished: bool = True, hub_base_url: str = "") -> list[dict[str, Any]]:
        return races.list_download_races(self, exclude_jav=exclude_jav, include_finished=include_finished, hub_base_url=hub_base_url)

    def tick_download_races(self, *, hub_base_url: str = "", live_tasks_override: list[dict[str, Any]] | None = None, push_fn: Any = None, cancel_fn: Any = None, now_ts: float | None = None) -> list[dict[str, Any]]:
        return races.tick_download_races(self, hub_base_url=hub_base_url, live_tasks_override=live_tasks_override, push_fn=push_fn, cancel_fn=cancel_fn, now_ts=now_ts)

    def keep_race_winner(self, race_id: str, gid: str, *, cancel_others: bool = True, hub_base_url: str = "", cancel_fn: Any = None) -> dict[str, Any]:
        return races.keep_race_winner(self, race_id, gid, cancel_others=cancel_others, hub_base_url=hub_base_url, cancel_fn=cancel_fn)

    def switch_race_source(self, race_id: str, gid: str, *, hub_base_url: str = "", push_fn: Any = None, cancel_fn: Any = None) -> dict[str, Any]:
        return races.switch_race_source(self, race_id, gid, hub_base_url=hub_base_url, push_fn=push_fn, cancel_fn=cancel_fn)

    def apply_race_replacement(self, race_id: str, gid: str = "") -> dict[str, Any]:
        return races.apply_race_replacement(self, race_id, gid=gid)

    def cancel_download_race(self, race_id: str, *, delete_tasks: bool = True, hub_base_url: str = "", cancel_fn: Any = None) -> bool:
        return races.cancel_download_race(self, race_id, delete_tasks=delete_tasks, hub_base_url=hub_base_url, cancel_fn=cancel_fn)

"""SQLite data store & filesystem manager for standalone fnOS Spatial Album App."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from spatial_album import album_artifacts, album_duplicates, album_mounts, album_queries, album_scanner, album_transfer, album_trash, migrations
from spatial_album.album_duplicates import (
    _format_size_bytes,
    _photo_keep_priority,
    compute_quick_hash,
    parse_name_copy_stem,
)
from spatial_album.album_mounts import IGNORED_DIR_NAMES
from spatial_album.album_scanner import (
    ALL_MEDIA_EXTS,
    format_date_label,
    format_month_label,
    normalize_photo_date,
)

def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AlbumStore:
    """Manage NAS photo libraries, virtual albums, RAW pair grouping, trash, and 3D artifacts."""

    def __init__(
        self,
        data_dir: Path,
        *,
        default_roots: list[dict[str, str]] | None = None,
        trim_photos_db: Path | None = None,
    ) -> None:
        self.data_dir = Path(data_dir).resolve()
        self.db_path = self.data_dir / "album_app.db"
        self.thumbs_dir = self.data_dir / "thumbs"
        self.view_cache_dir = self.data_dir / "view_cache"
        self.live_cache_dir = self.data_dir / "live_cache"
        self.artifacts_dir = self.data_dir / "artifacts"
        self.default_trash_dir = self.data_dir / "trash"
        self.mounts_dir = self.data_dir / "mounts"
        self.trim_photos_db = trim_photos_db
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)
        self.view_cache_dir.mkdir(parents=True, exist_ok=True)
        self.live_cache_dir.mkdir(parents=True, exist_ok=True)
        self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self.default_trash_dir.mkdir(parents=True, exist_ok=True)
        self.mounts_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._movie_roots_provider: Callable[[], list[str]] | None = None
        self._init_db()
        self._remount_saved_mounts()
        if default_roots:
            self._seed_default_libraries(default_roots)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _init_db(self) -> None:
        """建表与存量补齐统一走 `migrations`，本类不再持有 DDL。

        相册域只建自己 `DOMAIN_TABLES` 里的 8 张表；影视/节点/任务三域的表
        由各自的 Store 建。这样「谁建了这张表」在代码里唯一可查。
        """
        with self._lock, self._connect() as conn:
            migrations.apply(conn, "album")

    def bind_movie_roots_provider(self, provider: Callable[[], list[str]]) -> None:
        """由装配层把影视域的库根目录来源注入进来。

        相册扫描默认要跳过影视库目录（否则海报、花絮会被当照片索引）。
        此前这里直接 `SELECT root_path FROM movie_libraries`——相册域读影视域的表，
        表一改名两边一起坏，且没人说得清这张表有几个所有者。
        现在改为调用对方的方法；没注入就当作"没有影视库"，不再回退去读表。
        """
        self._movie_roots_provider = provider

    def _movie_roots(self) -> list[str]:
        provider = self._movie_roots_provider
        if provider is None:
            return []
        try:
            return [str(Path(p).resolve()) for p in provider()]
        except Exception:  # 影视域异常不能拖垮相册扫描
            return []

    def _seed_default_libraries(self, roots: list[dict[str, str]]) -> None:
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT COUNT(*) FROM libraries").fetchone()[0]
            if existing > 0:
                return
            now = _utc_now_iso()
            for item in roots:
                p = Path(item["root_path"])
                if not p.is_dir():
                    continue
                lid = item.get("library_id") or f"lib_{uuid.uuid4().hex[:8]}"
                conn.execute(
                    "INSERT OR IGNORE INTO libraries (library_id, label, root_path, enabled, created_at) VALUES (?, ?, ?, 1, ?)",
                    (lid, item.get("label") or p.name, str(p.resolve()), now),
                )

    def get_meta(self, key: str) -> str | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else None

    def get_stats(self) -> dict[str, int]:
        with self._lock, self._connect() as conn:
            active = conn.execute("SELECT COUNT(*) FROM photos WHERE trashed = 0 AND has_paired_primary = 0").fetchone()[0]
            total_raw = conn.execute("SELECT COUNT(*) FROM photos WHERE trashed = 0 AND media_kind = 'raw'").fetchone()[0]
            hidden_raw = conn.execute(
                "SELECT COUNT(*) FROM photos WHERE trashed = 0 AND media_kind = 'raw' AND has_paired_primary = 1"
            ).fetchone()[0]
            live_cnt = conn.execute(
                "SELECT COUNT(*) FROM photos WHERE trashed = 0 AND has_paired_primary = 0 AND has_live_photo = 1"
            ).fetchone()[0]
            trashed = conn.execute("SELECT COUNT(*) FROM photos WHERE trashed = 1 AND has_paired_primary = 0").fetchone()[0]
            models = conn.execute("SELECT COUNT(*) FROM artifacts WHERE artifact_kind = 'model_3d'").fetchone()[0]
            videos = conn.execute("SELECT COUNT(*) FROM artifacts WHERE artifact_kind = 'video_export'").fetchone()[0]
            video_count = conn.execute("SELECT COUNT(*) FROM photos WHERE trashed = 0 AND media_kind = 'video'").fetchone()[0]
        return {
            "active_photos": int(active),
            "video_count": int(video_count),
            "total_raw": int(total_raw),
            "paired_raw_hidden": int(hidden_raw),
            "live_photo_count": int(live_cnt),
            "trashed_photos": int(trashed),
            "model_3d_count": int(models),
            "video_export_count": int(videos),
        }

    def _is_path_writable(self, target: Path) -> tuple[bool, str]:
        if not target.is_dir():
            return False, "目录不可用"
        mounts_file = Path("/proc/mounts")
        if mounts_file.is_file():
            try:
                resolved = str(target.resolve())
                best_len = -1
                best_opts: list[str] = []
                for line in mounts_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                    parts = line.split()
                    if len(parts) < 4:
                        continue
                    mp = parts[1].replace("\\040", " ")
                    if resolved == mp or resolved.startswith(mp.rstrip("/") + "/") or mp == "/":
                        if len(mp) > best_len:
                            best_len = len(mp)
                            best_opts = parts[3].split(",")
                if "ro" in best_opts:
                    return False, "只读挂载 (ro)，磁盘需要读写检查或仅支持相册内逻辑移入回收站"
            except OSError:
                pass
        return (os.access(target, os.W_OK), "只读权限" if not os.access(target, os.W_OK) else "可读写")

    def list_libraries(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM libraries ORDER BY created_at ASC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            p = Path(d["root_path"])
            d["exists"] = p.is_dir()
            writable, note = self._is_path_writable(p)
            d["writable"] = writable
            d["mount_note"] = note
            out.append(d)
        return out

    def add_library(self, *, label: str, root_path: str, library_id: str | None = None, source_kind: str = "album") -> dict[str, Any]:
        target = Path(root_path).resolve()
        if not target.is_dir():
            raise FileNotFoundError(f"目录不存在或不可访问: {root_path}")
        lid = (library_id or f"lib_{uuid.uuid4().hex[:8]}").strip()
        sk = source_kind if source_kind in ("album", "phone", "camera") else "album"
        now = _utc_now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO libraries (library_id, label, root_path, enabled, source_kind, created_at)
                VALUES (?, ?, ?, 1, ?, ?)
                ON CONFLICT(root_path) DO UPDATE SET label = excluded.label, source_kind = excluded.source_kind, enabled = 1
                """,
                (lid, label.strip() or target.name, str(target), sk, now),
            )
            row = conn.execute("SELECT * FROM libraries WHERE root_path = ?", (str(target),)).fetchone()
            return dict(row)

    def remove_library(self, library_id: str) -> bool:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT library_id FROM libraries WHERE library_id = ?", (library_id,)).fetchone()
            if row is None:
                return False
            conn.execute("DELETE FROM photos WHERE library_id = ? AND trashed = 0", (library_id,))
            conn.execute("DELETE FROM libraries WHERE library_id = ?", (library_id,))
            return True

    def update_library(
        self,
        library_id: str,
        *,
        label: str | None = None,
        root_path: str | None = None,
        source_kind: str | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM libraries WHERE library_id = ?", (library_id,)).fetchone()
            if row is None:
                return None
            new_label = row["label"] if label is None else (label.strip() or row["label"])
            new_path = row["root_path"]
            if root_path is not None and root_path.strip():
                target = Path(root_path.strip()).resolve()
                if not target.is_dir():
                    raise FileNotFoundError(f"目录不存在或不可访问: {root_path}")
                new_path = str(target)
            new_kind = row["source_kind"]
            if source_kind is not None and source_kind in ("album", "phone", "camera"):
                new_kind = source_kind
            new_enabled = row["enabled"] if enabled is None else (1 if enabled else 0)
            conn.execute(
                "UPDATE libraries SET label = ?, root_path = ?, source_kind = ?, enabled = ? WHERE library_id = ?",
                (new_label, new_path, new_kind, new_enabled, library_id),
            )
            updated = conn.execute("SELECT * FROM libraries WHERE library_id = ?", (library_id,)).fetchone()
        return {**dict(updated), "exists": Path(new_path).is_dir()} if updated else None

    DEFAULT_SETTINGS: dict[str, Any] = {
        "http_proxy": os.environ.get("SPATIAL_HTTP_PROXY", "http://127.0.0.1:7897"),
        "tmdb_api_key": os.environ.get("TMDB_API_KEY", ""),
        "javinfo_api_key": os.environ.get("JAVINFO_API_KEY", ""),
        "media_hub_url": os.environ.get("MEDIA_HUB_BASE_URL", "http://127.0.0.1:8090"),
        "default_hide_raw": True,
        "hide_jav": False,
        "auto_skip_movie_libs": True,
        "album_exclude_globs": "",
        "jav_organize_inplace": True,
        "scraper_sources": ["tmdb", "bangumi", "tvmaze", "jikan", "itunes", "douban", "jav"],
        "auto_play_live_photo": True,
        "video_default_fullscreen": False,
        "video_auto_play_next": True,
        "video_default_speed": 1.0,
        "video_seek_step_sec": 5,
        "video_subtitle_font_size": "md",
        "enable_video_shortcuts": True,
        "bangumi_enabled": True,
        "bangumi_poll_interval_min": 30,
        "bangumi_default_downloader": "aria2",
        "bangumi_default_save_root": "",
        "bangumi_default_rename_mode": "move",
        "bangumi_default_exclude": "720p|合集|BIG5",
        "bangumi_auto_scrape": True,
        "player_shortcuts": {
            "play_pause": "Space",
            "seek_back": "ArrowLeft",
            "seek_fwd": "ArrowRight",
            "vol_up": "ArrowUp",
            "vol_down": "ArrowDown",
            "mute": "m",
            "fullscreen": "f",
            "speed_down": "[",
            "speed_up": "]",
            "toggle_sub": "c",
            "sub_earlier": ",",
            "sub_later": ".",
            "rotate": "r",
            "screenshot": "s",
        },
    }

    def get_settings(self) -> dict[str, Any]:
        raw = self.get_meta("unified_settings")
        merged = {
            **self.DEFAULT_SETTINGS,
            "player_shortcuts": dict(self.DEFAULT_SETTINGS["player_shortcuts"]),
        }
        if raw:
            try:
                loaded = json.loads(raw)
                if isinstance(loaded, dict):
                    ps = loaded.get("player_shortcuts")
                    merged.update(loaded)
                    if isinstance(ps, dict):
                        merged["player_shortcuts"] = {**self.DEFAULT_SETTINGS["player_shortcuts"], **ps}
                    else:
                        merged["player_shortcuts"] = dict(self.DEFAULT_SETTINGS["player_shortcuts"])
            except json.JSONDecodeError:
                pass
        return merged

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        cur = self.get_settings()
        for k in self.DEFAULT_SETTINGS:
            if k in patch:
                cur[k] = patch[k]
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO meta (key, value) VALUES ('unified_settings', ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (json.dumps(cur, ensure_ascii=False),),
            )
        return cur

    def list_system_disks(self) -> list[dict[str, Any]]:
        return album_mounts.list_system_disks()

    def browse_directory(self, target_path: str | None = None) -> dict[str, Any]:
        return album_mounts.browse_directory(self, target_path)

    def list_mounts(self) -> list[dict[str, Any]]:
        return album_mounts.list_mounts(self)

    def get_mount(self, mount_id: str) -> dict[str, Any] | None:
        return album_mounts.get_mount(self, mount_id)

    def create_mount(self, **kwargs: Any) -> dict[str, Any]:
        return album_mounts.create_mount(self, **kwargs)

    def update_mount(self, mount_id: str, **kwargs: Any) -> dict[str, Any]:
        return album_mounts.update_mount(self, mount_id, **kwargs)

    def mount_target(self, mount_id: str) -> dict[str, Any]:
        return album_mounts.mount_target(self, mount_id)

    def unmount_target(self, mount_id: str) -> dict[str, Any]:
        return album_mounts.unmount_target(self, mount_id)

    def delete_mount(self, mount_id: str) -> bool:
        return album_mounts.delete_mount(self, mount_id)

    def add_mount_as_library(self, mount_id: str, label: str | None = None) -> dict[str, Any]:
        return album_mounts.add_mount_as_library(self, mount_id, label)

    def _remount_saved_mounts(self) -> None:
        album_mounts.remount_saved_mounts(self)

    def _load_trim_metadata_lookup(self) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[tuple[int, str]]]:
        return album_scanner.load_trim_metadata_lookup(self)

    def sync_trim_metadata_only(self) -> dict[str, int]:
        return album_scanner.sync_trim_metadata_only(self)

    def rescan_libraries(
        self,
        *,
        import_trim_metadata: bool = True,
        probe_exif_for_new: bool = True,
        progress_cb: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        return album_scanner.rescan_libraries(
            self,
            import_trim_metadata=import_trim_metadata,
            probe_exif_for_new=probe_exif_for_new,
            progress_cb=progress_cb,
        )

    def _recompute_raw_pairs_locked(
        self,
        conn: sqlite3.Connection,
        keys: set[tuple[str, str]] | None = None,
    ) -> None:
        album_scanner.recompute_raw_pairs_locked(conn, keys)

    def create_album(self, name: str, description: str = "") -> dict[str, Any]:
        return album_queries.create_album(self, name, description)

    def update_album_membership(self, album_id: int, photo_ids: list[int], action: str = "add") -> dict[str, Any]:
        return album_queries.update_album_membership(self, album_id, photo_ids, action)

    def list_albums(self, *, hide_paired_raw: bool = True) -> list[dict[str, Any]]:
        return album_queries.list_albums(self, hide_paired_raw=hide_paired_raw)

    def _build_photo_where(self, **kwargs: Any) -> tuple[str, str, list[Any]]:
        return album_queries.build_photo_where(**kwargs)

    def list_locations(self, **kwargs: Any) -> dict[str, Any]:
        return album_queries.list_locations(self, **kwargs)

    def list_timeline(self, **kwargs: Any) -> dict[str, Any]:
        return album_queries.list_timeline(self, **kwargs)

    def list_cameras(self, **kwargs: Any) -> dict[str, Any]:
        return album_queries.list_cameras(self, **kwargs)

    def list_on_this_day(self, **kwargs: Any) -> dict[str, Any]:
        return album_queries.list_on_this_day(self, **kwargs)

    def list_photos(self, **kwargs: Any) -> dict[str, Any]:
        return album_queries.list_photos(self, **kwargs)

    def get_photo(self, photo_id: int) -> dict[str, Any] | None:
        return album_queries.get_photo(self, photo_id)

    def enrich_photo_exif(self, photo_id: int) -> dict[str, Any] | None:
        return album_queries.enrich_photo_exif(self, photo_id)

    def get_live_video_path(self, photo_id: int) -> Path | None:
        return album_queries.get_live_video_path(self, photo_id)

    def set_starred(self, photo_ids: list[int], starred: bool = True) -> int:
        return album_queries.set_starred(self, photo_ids, starred=starred)

    def _format_photo_dict(
        self,
        r: sqlite3.Row | dict[str, Any],
        *,
        copy_tag: str = "",
        is_suggested_keep: bool = False,
    ) -> dict[str, Any]:
        return album_queries.format_photo_dict(r, copy_tag=copy_tag, is_suggested_keep=is_suggested_keep)

    def scan_duplicate_hashes(self, batch_size: int = 2000) -> dict[str, Any]:
        return album_duplicates.scan_duplicate_hashes(self, batch_size=batch_size)

    def _find_name_copy_groups(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        return album_duplicates.find_name_copy_groups(self, conn)

    def get_duplicate_summary(self) -> dict[str, Any]:
        return album_duplicates.get_duplicate_summary(self)

    def list_duplicates(
        self,
        kind: str = "all",
        offset: int = 0,
        limit: int = 20,
    ) -> dict[str, Any]:
        return album_duplicates.list_duplicates(self, kind=kind, offset=offset, limit=limit)

    def collect_redundant_photo_ids(self, kind: str = "all") -> dict[str, Any]:
        return album_duplicates.collect_redundant_photo_ids(self, kind=kind)

    def _trash_target_for_file(self, src_path: Path, lib_root: str | None) -> Path:
        return album_trash.trash_target_for_file(self, src_path, lib_root)

    def batch_delete_photos(
        self,
        photo_ids: list[int],
        *,
        delete_paired_raw: bool = True,
        permanent: bool = False,
    ) -> dict[str, Any]:
        return album_trash.batch_delete_photos(
            self,
            photo_ids,
            delete_paired_raw=delete_paired_raw,
            permanent=permanent,
        )

    def restore_trashed_photos(self, photo_ids: list[int]) -> dict[str, Any]:
        return album_trash.restore_trashed_photos(self, photo_ids)

    def purge_trash(self, photo_ids: list[int] | None = None) -> dict[str, Any]:
        return album_trash.purge_trash(self, photo_ids=photo_ids)

    def list_pending_ro_deletes(self) -> list[dict[str, Any]]:
        return album_trash.list_pending_ro_deletes(self)

    def execute_pending_ro_deletes(self) -> dict[str, Any]:
        return album_trash.execute_pending_ro_deletes(self)

    def clear_pending_ro_deletes(self) -> int:
        return album_trash.clear_pending_ro_deletes(self)

    # --- 3D Models & Edited Videos Artifact Management ---

    def save_artifact(self, **kwargs: Any) -> dict[str, Any]:
        return album_artifacts.save_artifact(self, **kwargs)

    def list_artifacts(self, **kwargs: Any) -> dict[str, Any]:
        return album_artifacts.list_artifacts(self, **kwargs)

    def get_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        return album_artifacts.get_artifact(self, artifact_id)

    def get_artifact_file_path(self, artifact_id: str, filename: str) -> Path:
        return album_artifacts.get_artifact_file_path(self, artifact_id, filename)

    def delete_artifacts(self, artifact_ids: list[str]) -> dict[str, Any]:
        return album_artifacts.delete_artifacts(self, artifact_ids)

    def _serialize_artifact_row(self, row: sqlite3.Row) -> dict[str, Any]:
        return album_artifacts.serialize_artifact_row(row)

    def transfer_photos(
        self,
        photo_ids: list[int],
        target_dir: str,
        *,
        mode: str = "move",
        register_target_library: bool = True,
        target_library_label: str = "",
        target_source_kind: str = "album",
        progress_cb: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        return album_transfer.transfer_photos(
            self,
            photo_ids,
            target_dir,
            mode=mode,
            register_target_library=register_target_library,
            target_library_label=target_library_label,
            target_source_kind=target_source_kind,
            progress_cb=progress_cb,
        )

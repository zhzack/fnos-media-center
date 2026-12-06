"""SQLite data store & filesystem manager for standalone fnOS Spatial Album App."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import threading
import uuid
from datetime import datetime, timezone
import fnmatch
from pathlib import Path
from typing import Any, Callable

from spatial_album.thumbs import IMAGE_EXTS, LIVE_VIDEO_EXTS, RAW_EXTS, VIDEO_EXTS, probe_image_exif_summary, probe_video_summary

ALL_MEDIA_EXTS = IMAGE_EXTS | RAW_EXTS | VIDEO_EXTS
IGNORED_DIR_NAMES = {
    "@eaDir",
    "#recycle",
    "$RECYCLE.BIN",
    "System Volume Information",
    ".spatial_album_trash",
    ".@#local",
    ".Trash",
}

_EXIF_DT_RE = re.compile(
    r"^(\d{4})[:\-/](\d{1,2})[:\-/](\d{1,2})(?:[T\s]+(\d{1,2}:\d{2}:\d{2}))?"
)
_CN_PATH_DATE_RE = re.compile(r"(\d{4})年(\d{1,2})月(\d{1,2})日")
_COMPACT_NAME_DATE_RE = re.compile(r"(?:^|[^0-9])(19\d{2}|20\d{2})([01]\d)([0-3]\d)(?:[-_T ]?(\d{6}))?")
_COPY_SUFFIX_RE = re.compile(
    r"^(.*?)(?:[_\s-]*(?:\(\d+\)|副本|copy|dup)|[_\s-]+(?:\d{1,2}))+$",
    re.IGNORECASE,
)


def parse_name_copy_stem(stem: str) -> tuple[str, str]:
    """Parse stem into (clean_base, copy_tag).

    e.g. 'IMG_7350_2' -> ('IMG_7350', '_2')
         'P9300002 - 副本' -> ('P9300002', ' - 副本')
         'DSC_0001' -> ('DSC_0001', '')
    """
    m = _COPY_SUFFIX_RE.match(stem)
    if m:
        clean = m.group(1).rstrip(" _-")
        if clean:
            return clean, stem[len(clean):]
    return stem, ""


def compute_quick_hash(file_path: Path, file_size: int) -> str:
    """Compute fast content hash: full MD5 if <= 96KB, or sampled 32KB head/mid/tail MD5."""
    try:
        p = Path(file_path)
        if not p.is_file():
            return ""
        if file_size <= 98304:
            with open(p, "rb") as f:
                return hashlib.md5(f.read()).hexdigest()
        h = hashlib.md5()
        h.update(f"{file_size}:".encode("ascii"))
        with open(p, "rb") as f:
            h.update(f.read(32768))
            f.seek(max(0, (file_size - 32768) // 2))
            h.update(f.read(32768))
            f.seek(max(0, file_size - 32768))
            h.update(f.read(32768))
        return h.hexdigest()
    except OSError:
        return ""


def _format_size_bytes(bytes_num: int) -> str:
    if bytes_num < 1024:
        return f"{bytes_num} B"
    if bytes_num < 1024 * 1024:
        return f"{bytes_num / 1024:.1f} KB"
    if bytes_num < 1024 * 1024 * 1024:
        return f"{bytes_num / (1024 * 1024):.1f} MB"
    return f"{bytes_num / (1024 * 1024 * 1024):.2f} GB"


def _photo_keep_priority(p: dict[str, Any]) -> tuple[int, int, int, int, int, str]:
    is_clean = 1 if not p.get("copy_tag") else 0
    res = int(p.get("width") or 0) * int(p.get("height") or 0)
    size = int(p.get("file_size") or 0)
    has_pair = 1 if (p.get("has_paired_primary") or p.get("has_live_photo") or int(p.get("paired_raw_count") or 0) > 0) else 0
    path_len_penalty = -len(str(p.get("file_path") or ""))
    date_val = str(p.get("sort_key") or p.get("date_time") or "")
    return (is_clean, res, size, has_pair, path_len_penalty, date_val)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_photo_date(
    date_time: str | None,
    file_path: str | None = None,
    file_name: str | None = None,
    mtime_epoch: float | None = None,
) -> tuple[str, str, str]:
    """Return `(year_month, photo_day, sort_key)` from EXIF, folder/file patterns, or mtime."""
    dt = (date_time or "").strip()
    m = _EXIF_DT_RE.match(dt)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1970 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
            t = m.group(4) or "00:00:00"
            return f"{y:04d}-{mo:02d}", f"{y:04d}-{mo:02d}-{d:02d}", f"{y:04d}-{mo:02d}-{d:02d}T{t}"

    for cand in (file_name or "", file_path or ""):
        cm = _CN_PATH_DATE_RE.search(cand)
        if cm:
            y, mo, d = int(cm.group(1)), int(cm.group(2)), int(cm.group(3))
            if 1970 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
                pday = f"{y:04d}-{mo:02d}-{d:02d}"
                return f"{y:04d}-{mo:02d}", pday, f"{pday}T00:00:00"
        nm = _COMPACT_NAME_DATE_RE.search(cand)
        if nm:
            y, mo, d = int(nm.group(1)), int(nm.group(2)), int(nm.group(3))
            if 1970 <= y <= 2100 and 1 <= mo <= 12 and 1 <= d <= 31:
                rt = nm.group(4)
                t = f"{rt[0:2]}:{rt[2:4]}:{rt[4:6]}" if rt else "00:00:00"
                pday = f"{y:04d}-{mo:02d}-{d:02d}"
                return f"{y:04d}-{mo:02d}", pday, f"{pday}T{t}"

    if mtime_epoch:
        dobj = datetime.fromtimestamp(mtime_epoch)
        pday = dobj.strftime("%Y-%m-%d")
        return dobj.strftime("%Y-%m"), pday, dobj.strftime("%Y-%m-%dT%H:%M:%S")

    return "unknown", "unknown", "0000-00-00T00:00:00"


def format_date_label(photo_day: str) -> str:
    if not photo_day or photo_day == "unknown":
        return "未知日期"
    parts = photo_day.split("-")
    return f"{parts[0]}年{parts[1]}月{parts[2]}日" if len(parts) == 3 else photo_day


def format_month_label(year_month: str) -> str:
    if not year_month or year_month == "unknown":
        return "未知日期"
    parts = year_month.split("-")
    return f"{parts[0]}年{parts[1]}月" if len(parts) == 2 else year_month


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
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                CREATE TABLE IF NOT EXISTS libraries (
                    library_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    root_path TEXT UNIQUE NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS albums (
                    album_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'user',
                    external_id INTEGER,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS photos (
                    photo_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    library_id TEXT NOT NULL,
                    file_path TEXT UNIQUE NOT NULL,
                    file_dir TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    stem TEXT NOT NULL,
                    ext TEXT NOT NULL,
                    media_kind TEXT NOT NULL,
                    has_paired_primary INTEGER NOT NULL DEFAULT 0,
                    paired_raw_count INTEGER NOT NULL DEFAULT 0,
                    has_live_photo INTEGER NOT NULL DEFAULT 0,
                    file_size INTEGER NOT NULL DEFAULT 0,
                    mtime_ns INTEGER NOT NULL DEFAULT 0,
                    width INTEGER,
                    height INTEGER,
                    date_time TEXT NOT NULL DEFAULT '',
                    year_month TEXT NOT NULL DEFAULT 'unknown',
                    photo_day TEXT NOT NULL DEFAULT 'unknown',
                    sort_key TEXT NOT NULL DEFAULT '0000-00-00T00:00:00',
                    camera_model TEXT NOT NULL DEFAULT '',
                    focal_length TEXT NOT NULL DEFAULT '',
                    city TEXT NOT NULL DEFAULT '',
                    starred INTEGER NOT NULL DEFAULT 0,
                    trashed INTEGER NOT NULL DEFAULT 0,
                    trash_path TEXT,
                    trash_reason TEXT NOT NULL DEFAULT '',
                    trashed_at TEXT,
                    content_hash TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS album_photos (
                    album_id INTEGER NOT NULL,
                    photo_id INTEGER NOT NULL,
                    added_at TEXT NOT NULL,
                    PRIMARY KEY (album_id, photo_id),
                    FOREIGN KEY (album_id) REFERENCES albums(album_id) ON DELETE CASCADE,
                    FOREIGN KEY (photo_id) REFERENCES photos(photo_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    source_photo_id INTEGER,
                    parent_artifact_id TEXT,
                    job_id TEXT,
                    artifact_kind TEXT NOT NULL,
                    method TEXT NOT NULL,
                    title TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    metrics_json TEXT NOT NULL DEFAULT '{}',
                    script_json TEXT NOT NULL DEFAULT '{}',
                    files_json TEXT NOT NULL DEFAULT '[]',
                    storage_dir TEXT NOT NULL,
                    thumb_rel_path TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (source_photo_id) REFERENCES photos(photo_id) ON DELETE SET NULL
                );
                CREATE TABLE IF NOT EXISTS ro_pending_deletes (
                    file_path TEXT PRIMARY KEY,
                    file_name TEXT NOT NULL DEFAULT '',
                    media_kind TEXT NOT NULL DEFAULT 'image',
                    reason TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS mounts (
                    mount_id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    mount_type TEXT NOT NULL,
                    remote_target TEXT NOT NULL,
                    mount_point TEXT NOT NULL,
                    username TEXT NOT NULL DEFAULT '',
                    password TEXT NOT NULL DEFAULT '',
                    options TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'unmounted',
                    error_msg TEXT NOT NULL DEFAULT '',
                    auto_mount INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_alb_photos_active ON photos(trashed, has_paired_primary, sort_key DESC, photo_id DESC);
                CREATE INDEX IF NOT EXISTS idx_alb_photos_ym ON photos(trashed, has_paired_primary, year_month, sort_key DESC);
                CREATE INDEX IF NOT EXISTS idx_alb_photos_pair ON photos(file_dir, stem, trashed);
                CREATE INDEX IF NOT EXISTS idx_alb_ap_album ON album_photos(album_id);
                CREATE INDEX IF NOT EXISTS idx_alb_art_source ON artifacts(source_photo_id, created_at DESC);
                """
            )
            p_cols = {r["name"] for r in conn.execute("PRAGMA table_info(photos)").fetchall()}
            l_cols = {r["name"] for r in conn.execute("PRAGMA table_info(libraries)").fetchall()}
            if "source_kind" not in l_cols:
                conn.execute("ALTER TABLE libraries ADD COLUMN source_kind TEXT NOT NULL DEFAULT 'album'")
                conn.execute("UPDATE libraries SET source_kind = 'phone' WHERE LOWER(root_path) LIKE '%phone%' OR LOWER(label) LIKE '%手机%'")
                conn.execute("UPDATE libraries SET source_kind = 'camera' WHERE (LOWER(root_path) LIKE '%photo%' AND source_kind = 'album') OR LOWER(label) LIKE '%相机%'")
            migrations = [
                ("has_live_photo", "INTEGER NOT NULL DEFAULT 0"),
                ("trash_reason", "TEXT NOT NULL DEFAULT ''"),
                ("camera_make", "TEXT NOT NULL DEFAULT ''"),
                ("lens_model", "TEXT NOT NULL DEFAULT ''"),
                ("f_number", "TEXT NOT NULL DEFAULT ''"),
                ("exposure_time", "TEXT NOT NULL DEFAULT ''"),
                ("iso", "TEXT NOT NULL DEFAULT ''"),
                ("country_code", "TEXT NOT NULL DEFAULT ''"),
                ("geo_text", "TEXT NOT NULL DEFAULT ''"),
                ("latitude", "TEXT NOT NULL DEFAULT ''"),
                ("longitude", "TEXT NOT NULL DEFAULT ''"),
                ("content_hash", "TEXT NOT NULL DEFAULT ''"),
                ("duration_sec", "REAL NOT NULL DEFAULT 0"),
            ]
            for col_name, col_def in migrations:
                if col_name not in p_cols:
                    conn.execute(f"ALTER TABLE photos ADD COLUMN {col_name} {col_def}")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_alb_photos_city ON photos(trashed, has_paired_primary, city)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_alb_photos_size_hash ON photos(trashed, file_size, content_hash)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_alb_photos_stem ON photos(trashed, stem)"
            )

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
        "tmdb_api_key": os.environ.get("TMDB_API_KEY", "f090bb54758cabf231fb605d3e3e0468"),
        "javinfo_api_key": os.environ.get("JAVINFO_API_KEY", ""),
        "media_hub_url": os.environ.get("MEDIA_HUB_BASE_URL", "http://127.0.0.1:8090"),
        "default_hide_raw": True,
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
        """List real mounted physical and volume disks on the host."""
        disks: list[dict[str, Any]] = []
        seen_mounts: set[str] = set()

        proc_mounts = Path("/proc/mounts")
        if proc_mounts.is_file():
            try:
                lines = proc_mounts.read_text(encoding="utf-8", errors="replace").splitlines()
                for line in lines:
                    parts = line.split()
                    if len(parts) >= 3:
                        dev = parts[0]
                        mnt = parts[1].replace("\\040", " ")
                        fstype = parts[2]
                        if fstype in (
                            "proc", "sysfs", "devpts", "tmpfs", "securityfs", "cgroup",
                            "cgroup2", "pstore", "bpf", "autofs", "mqueue", "tracefs",
                            "hugetlbfs", "configfs", "overlay", "squashfs",
                        ):
                            continue
                        if mnt in seen_mounts:
                            continue
                        if not (
                            mnt.startswith("/vol")
                            or mnt.startswith("/media")
                            or mnt.startswith("/mnt")
                            or mnt == "/"
                            or mnt.startswith("/fs")
                        ):
                            continue
                        p = Path(mnt)
                        if not p.is_dir():
                            continue
                        try:
                            du = shutil.disk_usage(mnt)
                            seen_mounts.add(mnt)
                            model = p.name if mnt.startswith("/vol00/") else mnt.lstrip("/")
                            disks.append({
                                "device": dev,
                                "mount_point": mnt,
                                "fs_type": fstype,
                                "label": model or "系统根卷 (/)",
                                "total_bytes": du.total,
                                "used_bytes": du.used,
                                "free_bytes": du.free,
                                "percent_used": round((du.used / du.total) * 100, 1) if du.total > 0 else 0,
                                "writable": os.access(mnt, os.W_OK),
                            })
                        except OSError:
                            continue
            except Exception:
                pass
        else:
            for letter in "CDEFG":
                root = f"{letter}:\\"
                p = Path(root)
                if p.is_dir():
                    try:
                        du = shutil.disk_usage(root)
                        disks.append({
                            "device": root,
                            "mount_point": root,
                            "fs_type": "NTFS",
                            "label": f"本地磁盘 ({letter}:)",
                            "total_bytes": du.total,
                            "used_bytes": du.used,
                            "free_bytes": du.free,
                            "percent_used": round((du.used / du.total) * 100, 1) if du.total > 0 else 0,
                            "writable": True,
                        })
                    except OSError:
                        pass
        return disks

    def browse_directory(self, target_path: str | None = None) -> dict[str, Any]:
        """List subdirectories of target_path for visual folder picker."""
        if not target_path:
            disks = self.list_system_disks()
            items = []
            for d in disks:
                items.append({
                    "name": d["label"],
                    "path": d["mount_point"],
                    "is_dir": True,
                    "has_children": True,
                    "writable": d.get("writable", True),
                    "is_disk_root": True,
                })
            return {"current_path": "", "parent_path": "", "folders": items}

        p = Path(target_path).resolve()
        if not p.is_dir():
            raise FileNotFoundError(f"目录不存在或无访问权限: {target_path}")

        parent_path = str(p.parent) if p.parent != p else ""
        folders = []
        try:
            for child in sorted(p.iterdir(), key=lambda x: x.name.lower()):
                if not child.is_dir():
                    continue
                cname = child.name
                if cname.startswith(".") or cname in IGNORED_DIR_NAMES:
                    continue
                has_sub = False
                try:
                    for sub in child.iterdir():
                        if sub.is_dir() and not sub.name.startswith("."):
                            has_sub = True
                            break
                except OSError:
                    pass
                folders.append({
                    "name": cname,
                    "path": str(child),
                    "is_dir": True,
                    "has_children": has_sub,
                    "writable": os.access(str(child), os.W_OK),
                    "is_disk_root": False,
                })
        except OSError as exc:
            raise PermissionError(f"读取目录失败: {exc}") from exc

        return {
            "current_path": str(p),
            "parent_path": parent_path,
            "folders": folders,
            "writable": os.access(str(p), os.W_OK),
        }

    def list_mounts(self) -> list[dict[str, Any]]:
        """List all configured network and disk mounts with active status."""
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM mounts ORDER BY created_at DESC").fetchall()
        mounts = []
        for r in rows:
            d = dict(r)
            mp = Path(d["mount_point"])
            is_mounted = mp.is_dir() and os.path.ismount(str(mp))
            du_info = {}
            if is_mounted:
                try:
                    du = shutil.disk_usage(str(mp))
                    du_info = {
                        "total_bytes": du.total,
                        "used_bytes": du.used,
                        "free_bytes": du.free,
                        "percent_used": round((du.used / du.total) * 100, 1) if du.total > 0 else 0,
                    }
                except OSError:
                    pass
            d["is_mounted"] = is_mounted
            d["disk_usage"] = du_info
            if d.get("password"):
                d["password"] = "******"
            mounts.append(d)
        return mounts

    def get_mount(self, mount_id: str) -> dict[str, Any] | None:
        mounts = [m for m in self.list_mounts() if m["mount_id"] == mount_id]
        return mounts[0] if mounts else None

    def create_mount(
        self,
        *,
        label: str,
        mount_type: str,
        remote_target: str,
        username: str = "",
        password: str = "",
        options: str = "",
        auto_mount: bool = True,
        perform_mount_now: bool = True,
    ) -> dict[str, Any]:
        mount_id = f"mnt_{uuid.uuid4().hex[:8]}"
        mount_point = self.mounts_dir / mount_id
        mount_point.mkdir(parents=True, exist_ok=True)
        now = _utc_now_iso()

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO mounts (
                    mount_id, label, mount_type, remote_target, mount_point,
                    username, password, options, status, error_msg, auto_mount,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'unmounted', '', ?, ?, ?)
                """,
                (
                    mount_id, label.strip() or mount_id, mount_type.strip().lower(),
                    remote_target.strip(), str(mount_point),
                    username.strip(), password, options.strip(),
                    1 if auto_mount else 0, now, now,
                ),
            )

        if perform_mount_now:
            try:
                return self.mount_target(mount_id)
            except Exception:
                pass

        return self.get_mount(mount_id) or {"mount_id": mount_id}

    def update_mount(
        self,
        mount_id: str,
        *,
        label: str | None = None,
        mount_type: str | None = None,
        remote_target: str | None = None,
        username: str | None = None,
        password: str | None = None,
        options: str | None = None,
        auto_mount: bool | None = None,
        remount: bool = False,
    ) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM mounts WHERE mount_id = ?", (mount_id,)).fetchone()
            if not row:
                raise FileNotFoundError(f"未找到挂载配置: {mount_id}")
            new_label = row["label"] if label is None else (label.strip() or row["label"])
            new_type = row["mount_type"] if mount_type is None else mount_type.strip().lower()
            new_target = row["remote_target"] if remote_target is None else remote_target.strip()
            new_user = row["username"] if username is None else username.strip()
            new_pass = row["password"] if password is None or password == "__KEEP__" else password
            new_opts = row["options"] if options is None else options.strip()
            new_auto = row["auto_mount"] if auto_mount is None else (1 if auto_mount else 0)
            now = _utc_now_iso()
            conn.execute(
                """
                UPDATE mounts
                SET label = ?, mount_type = ?, remote_target = ?, username = ?, password = ?,
                    options = ?, auto_mount = ?, updated_at = ?
                WHERE mount_id = ?
                """,
                (new_label, new_type, new_target, new_user, new_pass, new_opts, new_auto, now, mount_id),
            )
        if remount:
            try:
                self.unmount_target(mount_id)
            except Exception:
                pass
            try:
                return self.mount_target(mount_id)
            except Exception:
                pass
        return self.get_mount(mount_id) or {"mount_id": mount_id}

    def mount_target(self, mount_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM mounts WHERE mount_id = ?", (mount_id,)).fetchone()
            if not row:
                raise ValueError(f"未找到挂载配置: {mount_id}")
            m = dict(row)

        mp = Path(m["mount_point"])
        mp.mkdir(parents=True, exist_ok=True)
        if os.path.ismount(str(mp)):
            with self._lock, self._connect() as conn:
                conn.execute(
                    "UPDATE mounts SET status = 'mounted', error_msg = '', updated_at = ? WHERE mount_id = ?",
                    (_utc_now_iso(), mount_id),
                )
            return self.get_mount(mount_id) or m

        mtype = m["mount_type"].lower()
        target = m["remote_target"].strip()
        opts = m.get("options", "").strip()

        cmd: list[str] = []
        if mtype == "smb":
            if target.startswith("smb://"):
                target = "//" + target[len("smb://"):]
            opt_list = ["iocharset=utf8"]
            if m.get("username"):
                opt_list.append(f"username={m['username']}")
            else:
                opt_list.append("guest")
            if m.get("password"):
                opt_list.append(f"password={m['password']}")
            if opts:
                opt_list.append(opts)
            cmd = ["mount", "-t", "cifs", target, str(mp), "-o", ",".join(opt_list)]
        elif mtype == "nfs":
            opt_list = ["nolock"]
            if opts:
                opt_list.append(opts)
            cmd = ["mount", "-t", "nfs", target, str(mp), "-o", ",".join(opt_list)]
        elif mtype == "local_bind":
            cmd = ["mount", "--bind", target, str(mp)]
        else:
            raise ValueError(f"不支持的挂载类型: {mtype}")

        status = "unmounted"
        error_msg = ""
        try:
            full_cmd = ["sudo"] + cmd if os.name != "nt" else cmd
            res = subprocess.run(full_cmd, capture_output=True, text=True, timeout=15)
            if res.returncode == 0 and os.path.ismount(str(mp)):
                status = "mounted"
                error_msg = ""
            else:
                status = "error"
                error_msg = (res.stderr or res.stdout or f"挂载退出码 {res.returncode}").strip()
        except Exception as exc:
            status = "error"
            error_msg = str(exc)

        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE mounts SET status = ?, error_msg = ?, updated_at = ? WHERE mount_id = ?",
                (status, error_msg, _utc_now_iso(), mount_id),
            )

        if status == "error":
            raise RuntimeError(f"挂载失败: {error_msg}")

        return self.get_mount(mount_id) or m

    def unmount_target(self, mount_id: str) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM mounts WHERE mount_id = ?", (mount_id,)).fetchone()
            if not row:
                raise ValueError(f"未找到挂载配置: {mount_id}")
            m = dict(row)

        mp = Path(m["mount_point"])
        error_msg = ""
        if os.path.ismount(str(mp)):
            cmd = ["sudo", "umount", "-l", str(mp)] if os.name != "nt" else ["umount", str(mp)]
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
                if res.returncode != 0:
                    error_msg = (res.stderr or res.stdout).strip()
            except Exception as exc:
                error_msg = str(exc)

        status = "error" if error_msg else "unmounted"
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE mounts SET status = ?, error_msg = ?, updated_at = ? WHERE mount_id = ?",
                (status, error_msg, _utc_now_iso(), mount_id),
            )

        if status == "error":
            raise RuntimeError(f"卸载失败: {error_msg}")

        return self.get_mount(mount_id) or m

    def delete_mount(self, mount_id: str) -> bool:
        try:
            self.unmount_target(mount_id)
        except Exception:
            pass

        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT mount_point FROM mounts WHERE mount_id = ?", (mount_id,)).fetchone()
            if row:
                mp = Path(row["mount_point"])
                try:
                    if mp.is_dir() and not os.path.ismount(str(mp)):
                        mp.rmdir()
                except OSError:
                    pass
            cur = conn.execute("DELETE FROM mounts WHERE mount_id = ?", (mount_id,))
            return cur.rowcount > 0

    def add_mount_as_library(self, mount_id: str, label: str | None = None) -> dict[str, Any]:
        m = self.get_mount(mount_id)
        if not m:
            raise ValueError(f"未找到挂载配置: {mount_id}")
        lib_label = label or m["label"]
        return self.add_library(label=lib_label, root_path=m["mount_point"])

    def _remount_saved_mounts(self) -> None:
        """On startup, attempt to remount active auto_mount mounts."""
        try:
            with self._lock, self._connect() as conn:
                rows = conn.execute("SELECT mount_id FROM mounts WHERE auto_mount = 1").fetchall()
                for r in rows:
                    try:
                        self.mount_target(str(r["mount_id"]))
                    except Exception:
                        pass
        except Exception:
            pass

    def _load_trim_metadata_lookup(self) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[tuple[int, str]]]:
        """Optionally load read-only EXIF/GPS/location metadata & albums from fnOS trim.photos photo.db."""
        meta_by_path: dict[str, dict[str, Any]] = {}
        trim_albums: list[dict[str, Any]] = []
        album_links: list[tuple[int, str]] = []
        db_file = self.trim_photos_db
        if not db_file or not db_file.is_file():
            return meta_by_path, trim_albums, album_links
        try:
            src = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=10.0)
            src.row_factory = sqlite3.Row
            for r in src.execute(
                """
                SELECT file_path, width, height, date_time, make, model,
                       fumber, exposure_time, ISO_speed_ratings, focal_length,
                       country_code, city, geo, latitude, longitude
                FROM photo WHERE file_path IS NOT NULL
                """
            ):
                meta_by_path[r["file_path"]] = dict(r)
            for r in src.execute("SELECT id, name FROM user_album"):
                trim_albums.append({"external_id": int(r["id"]), "name": str(r["name"] or f"Album {r['id']}")})
            for r in src.execute(
                """
                SELECT DISTINCT aup.album_id, p.file_path
                FROM album_user_photo aup
                JOIN user_photo up ON up.id = aup.user_photo_id
                JOIN photo p ON p.id = up.photo_id
                WHERE p.file_path IS NOT NULL
                """
            ):
                album_links.append((int(r["album_id"]), str(r["file_path"])))
            src.close()
        except Exception:
            pass
        return meta_by_path, trim_albums, album_links

    def sync_trim_metadata_only(self) -> dict[str, int]:
        """Fast SQL backfill of location/GPS/EXIF from fnOS trim.photos photo.db without rescanning disk."""
        meta_by_path, trim_albums, album_links = self._load_trim_metadata_lookup()
        now = _utc_now_iso()
        updated = 0
        with self._lock, self._connect() as conn:
            if meta_by_path:
                db_rows = conn.execute(
                    "SELECT photo_id, file_path FROM photos WHERE file_path IS NOT NULL"
                ).fetchall()
                updates: list[tuple[Any, ...]] = []
                for dr in db_rows:
                    tm = meta_by_path.get(dr["file_path"])
                    if not tm:
                        continue
                    lat_s = str(tm.get("latitude") or "").strip()
                    lon_s = str(tm.get("longitude") or "").strip()
                    if lat_s in ("0", "0.0", ""):
                        lat_s = ""
                    if lon_s in ("0", "0.0", ""):
                        lon_s = ""
                    updates.append(
                        (
                            str(tm.get("make") or ""),
                            str(tm.get("model") or ""),
                            str(tm.get("fumber") or ""),
                            str(tm.get("exposure_time") or ""),
                            str(tm.get("ISO_speed_ratings") or ""),
                            str(tm.get("focal_length") or ""),
                            str(tm.get("country_code") or ""),
                            str(tm.get("city") or ""),
                            str(tm.get("geo") or ""),
                            lat_s,
                            lon_s,
                            int(dr["photo_id"]),
                        )
                    )
                if updates:
                    conn.executemany(
                        """
                        UPDATE photos SET
                            camera_make = COALESCE(NULLIF(?, ''), camera_make),
                            camera_model = COALESCE(NULLIF(?, ''), camera_model),
                            f_number = COALESCE(NULLIF(?, ''), f_number),
                            exposure_time = COALESCE(NULLIF(?, ''), exposure_time),
                            iso = COALESCE(NULLIF(?, ''), iso),
                            focal_length = COALESCE(NULLIF(?, ''), focal_length),
                            country_code = COALESCE(NULLIF(?, ''), country_code),
                            city = COALESCE(NULLIF(?, ''), city),
                            geo_text = COALESCE(NULLIF(?, ''), geo_text),
                            latitude = COALESCE(NULLIF(?, ''), latitude),
                            longitude = COALESCE(NULLIF(?, ''), longitude)
                        WHERE photo_id = ?
                        """,
                        updates,
                    )
                    updated = len(updates)
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('geo_exif_synced', '1')")
        return {"updated": updated, "trim_records": len(meta_by_path)}

    def rescan_libraries(
        self,
        *,
        import_trim_metadata: bool = True,
        probe_exif_for_new: bool = True,
        progress_cb: Callable[[int, int, str], None] | None = None,
    ) -> dict[str, Any]:
        """Walk enabled libraries without holding DB lock, then commit snapshot fast."""
        cfg = self.get_settings()
        skip_movie_libs = bool(cfg.get("auto_skip_movie_libs", True))
        exclude_globs = [g.strip() for g in str(cfg.get("album_exclude_globs") or "").split(",") if g.strip()]

        libs = [lib for lib in self.list_libraries() if lib["enabled"] and lib["exists"]]
        if progress_cb:
            progress_cb(0, max(1, len(libs)), f"准备扫描 {len(libs)} 个相册图库...")
        meta_by_path, trim_albums, album_links = (
            self._load_trim_metadata_lookup() if import_trim_metadata else ({}, [], [])
        )

        with self._lock, self._connect() as conn:
            existing_rows = {
                r["file_path"]: dict(r)
                for r in conn.execute(
                    "SELECT photo_id, library_id, file_path, mtime_ns, file_size, trashed, trash_reason, date_time, width, height FROM photos"
                )
            }
            pending_ro_paths = {
                r[0] for r in conn.execute("SELECT file_path FROM ro_pending_deletes")
            }

        # Perform slow filesystem walk & optional EXIF probing OUTSIDE self._lock so API queries stay responsive!
        seen_paths: set[str] = set()
        to_insert: list[tuple[Any, ...]] = []
        to_update: list[tuple[Any, ...]] = []
        now = _utc_now_iso()

        movie_roots: list[str] = []
        if skip_movie_libs:
            with self._lock, self._connect() as conn:
                try:
                    movie_roots = [
                        str(Path(r["root_path"]).resolve())
                        for r in conn.execute("SELECT root_path FROM movie_libraries").fetchall()
                    ]
                except sqlite3.Error:
                    movie_roots = []

        SCRAPED_ART_NAMES = {"poster.jpg", "poster.jpeg", "poster.png", "fanart.jpg", "fanart.jpeg", "fanart.png", "landscape.jpg", "landscape.png", "folder.jpg", "cover.jpg"}

        for idx_lib, lib in enumerate(libs):
            lid = lib["library_id"]
            root_dir = Path(lib["root_path"])
            if progress_cb:
                progress_cb(idx_lib, len(libs), f"正在扫描图库 [{lib['label']}] ({root_dir})...")
            for dirpath, dirnames, filenames in os.walk(root_dir):
                dirnames[:] = [
                    d for d in dirnames
                    if d not in IGNORED_DIR_NAMES and not d.startswith(".")
                    and not any(fnmatch.fnmatch(d.lower(), pat.lower()) for pat in exclude_globs)
                ]
                if any(fnmatch.fnmatch(dirpath.lower(), f"*{pat.lower()}*") for pat in exclude_globs):
                    dirnames[:] = []
                    continue
                # Skip directories registered as movie libraries or containing movie.nfo
                if skip_movie_libs and any(dirpath == mr or dirpath.startswith(mr.rstrip("/") + "/") for mr in movie_roots):
                    dirnames[:] = []
                    continue
                has_nfo_here = skip_movie_libs and any(fn.lower().endswith(".nfo") for fn in filenames)
                if has_nfo_here:
                    continue
                image_stems = {
                    Path(fn).stem.lower()
                    for fn in filenames
                    if not fn.startswith(".") and Path(fn).suffix.lower() in IMAGE_EXTS
                }
                for fname in filenames:
                    if fname.startswith("."):
                        continue
                    if fname.lower() in SCRAPED_ART_NAMES or fname.lower().endswith(("-poster.jpg", "-fanart.jpg", "-poster.png", "-fanart.png")):
                        continue
                    p = Path(dirpath) / fname
                    ext = p.suffix.lower()
                    stem_low = p.stem.lower()
                    is_live_comp = ext in LIVE_VIDEO_EXTS and stem_low in image_stems
                    if ext not in ALL_MEDIA_EXTS and not is_live_comp:
                        continue
                    fpath_str = str(p)
                    seen_paths.add(fpath_str)
                    media_kind = (
                        "live_video"
                        if is_live_comp
                        else ("raw" if ext in RAW_EXTS else ("video" if ext in VIDEO_EXTS else "image"))
                    )
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    if st.st_size <= 0:
                        continue
                    prev = existing_rows.get(fpath_str)
                    if fpath_str in pending_ro_paths:
                        continue
                    if prev and prev["trashed"] == 1 and (prev.get("trash_reason") or "") == "readonly_logical":
                        continue
                    if prev and prev["trashed"] == 0 and prev["mtime_ns"] == st.st_mtime_ns and prev["file_size"] == st.st_size:
                        continue

                    tmeta = meta_by_path.get(fpath_str) or {}
                    dt_raw = str(tmeta.get("date_time") or "")
                    width = tmeta.get("width")
                    height = tmeta.get("height")
                    duration_sec = float(tmeta.get("duration_sec") or 0.0)
                    make = str(tmeta.get("make") or "")
                    cam = str(tmeta.get("model") or "")
                    lens = ""
                    f_num = str(tmeta.get("fumber") or "")
                    exp_t = str(tmeta.get("exposure_time") or "")
                    iso_s = str(tmeta.get("ISO_speed_ratings") or "")
                    focal = str(tmeta.get("focal_length") or "")
                    cc = str(tmeta.get("country_code") or "")
                    city = str(tmeta.get("city") or "")
                    geo_t = str(tmeta.get("geo") or "")
                    lat_s = str(tmeta.get("latitude") or "")
                    lon_s = str(tmeta.get("longitude") or "")
                    if lat_s in ("0", "0.0"):
                        lat_s = ""
                    if lon_s in ("0", "0.0"):
                        lon_s = ""

                    if (not dt_raw or not cam) and probe_exif_for_new and media_kind == "image":
                        exif_sum = probe_image_exif_summary(p)
                        dt_raw = dt_raw or exif_sum.get("date_time") or ""
                        width = width or exif_sum.get("width")
                        height = height or exif_sum.get("height")
                        make = make or exif_sum.get("camera_make") or ""
                        cam = cam or exif_sum.get("camera_model") or ""
                        lens = lens or exif_sum.get("lens_model") or ""
                        f_num = f_num or exif_sum.get("f_number") or ""
                        exp_t = exp_t or exif_sum.get("exposure_time") or ""
                        iso_s = iso_s or exif_sum.get("iso") or ""
                        focal = focal or exif_sum.get("focal_length") or ""
                        lat_s = lat_s or exif_sum.get("latitude") or ""
                        lon_s = lon_s or exif_sum.get("longitude") or ""
                    elif probe_exif_for_new and media_kind == "video":
                        vsum = probe_video_summary(p)
                        dt_raw = dt_raw or vsum.get("date_time") or ""
                        width = width or vsum.get("width")
                        height = height or vsum.get("height")
                        duration_sec = duration_sec or float(vsum.get("duration_sec") or 0.0)

                    ym, pday, skey = normalize_photo_date(dt_raw, fpath_str, fname, mtime_epoch=st.st_mtime)
                    if prev is None:
                        to_insert.append(
                            (
                                lid, fpath_str, str(Path(dirpath)), fname, p.stem.lower(), ext, media_kind,
                                st.st_size, st.st_mtime_ns, width, height, duration_sec, dt_raw, ym, pday, skey,
                                make, cam, lens, f_num, exp_t, iso_s, focal, cc, city, geo_t, lat_s, lon_s, now,
                            )
                        )
                    else:
                        to_update.append(
                            (
                                lid, st.st_size, st.st_mtime_ns, width, height, duration_sec, dt_raw, ym, pday, skey,
                                make, cam, f_num, exp_t, iso_s, focal, cc, city, geo_t, lat_s, lon_s, now, fpath_str,
                            )
                        )

        active_lib_ids = {lib["library_id"] for lib in libs}
        to_prune = [
            (r["photo_id"],)
            for fpath_str, r in existing_rows.items()
            if r["trashed"] == 0 and r["library_id"] in active_lib_ids and fpath_str not in seen_paths
        ]

        with self._lock, self._connect() as conn:
            if to_insert:
                conn.executemany(
                    """
                    INSERT OR IGNORE INTO photos (
                        library_id, file_path, file_dir, file_name, stem, ext, media_kind,
                        file_size, mtime_ns, width, height, duration_sec, date_time, year_month, photo_day, sort_key,
                        camera_make, camera_model, lens_model, f_number, exposure_time, iso, focal_length,
                        country_code, city, geo_text, latitude, longitude, trashed, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                    """,
                    to_insert,
                )
            if to_update:
                conn.executemany(
                    """
                    UPDATE photos SET
                        library_id = ?, file_size = ?, mtime_ns = ?, width = COALESCE(?, width),
                        height = COALESCE(?, height), duration_sec = COALESCE(NULLIF(?, 0), duration_sec), date_time = ?, year_month = ?, photo_day = ?,
                        sort_key = ?, camera_make = COALESCE(NULLIF(?, ''), camera_make),
                        camera_model = COALESCE(NULLIF(?, ''), camera_model),
                        f_number = COALESCE(NULLIF(?, ''), f_number),
                        exposure_time = COALESCE(NULLIF(?, ''), exposure_time),
                        iso = COALESCE(NULLIF(?, ''), iso),
                        focal_length = COALESCE(NULLIF(?, ''), focal_length),
                        country_code = COALESCE(NULLIF(?, ''), country_code),
                        city = COALESCE(NULLIF(?, ''), city),
                        geo_text = COALESCE(NULLIF(?, ''), geo_text),
                        latitude = COALESCE(NULLIF(?, ''), latitude),
                        longitude = COALESCE(NULLIF(?, ''), longitude),
                        trashed = 0, trash_path = NULL, updated_at = ?
                    WHERE file_path = ?
                    """,
                    to_update,
                )
            if to_prune:
                conn.executemany("DELETE FROM photos WHERE photo_id = ?", to_prune)

            # Import trim.photos albums if available
            if trim_albums:
                ext_to_local_id: dict[int, int] = {}
                for ta in trim_albums:
                    row = conn.execute(
                        "SELECT album_id FROM albums WHERE source = 'fnos_sync' AND external_id = ?",
                        (ta["external_id"],),
                    ).fetchone()
                    if row is None:
                        cur = conn.execute(
                            "INSERT INTO albums (name, description, source, external_id, created_at) VALUES (?, '', 'fnos_sync', ?, ?)",
                            (ta["name"], ta["external_id"], now),
                        )
                        ext_to_local_id[ta["external_id"]] = int(cur.lastrowid)
                    else:
                        conn.execute(
                            "UPDATE albums SET name = ? WHERE album_id = ?",
                            (ta["name"], row["album_id"]),
                        )
                        ext_to_local_id[ta["external_id"]] = int(row["album_id"])

                path_to_pid = {
                    r["file_path"]: int(r["photo_id"])
                    for r in conn.execute("SELECT photo_id, file_path FROM photos WHERE trashed = 0")
                }
                link_rows = []
                for ext_aid, fp in album_links:
                    aid = ext_to_local_id.get(ext_aid)
                    pid = path_to_pid.get(fp)
                    if aid and pid:
                        link_rows.append((aid, pid, now))
                if link_rows:
                    conn.executemany(
                        "INSERT OR IGNORE INTO album_photos (album_id, photo_id, added_at) VALUES (?, ?, ?)",
                        link_rows,
                    )

            self._recompute_raw_pairs_locked(conn)
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('last_scan_at', ?)", (now,))
            conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('live_photo_scanned', '1')")
            total_active = conn.execute("SELECT COUNT(*) FROM photos WHERE trashed = 0").fetchone()[0]
            hidden_raw = conn.execute(
                "SELECT COUNT(*) FROM photos WHERE trashed = 0 AND media_kind = 'raw' AND has_paired_primary = 1"
            ).fetchone()[0]
            live_pairs = conn.execute(
                "SELECT COUNT(*) FROM photos WHERE trashed = 0 AND has_live_photo = 1"
            ).fetchone()[0]

        return {
            "scanned_at": now,
            "added": len(to_insert),
            "updated": len(to_update),
            "pruned": len(to_prune),
            "total_active": int(total_active),
            "paired_raw_hidden": int(hidden_raw),
            "live_photo_count": int(live_pairs),
        }

    def _recompute_raw_pairs_locked(
        self,
        conn: sqlite3.Connection,
        keys: set[tuple[str, str]] | None = None,
    ) -> None:
        if keys is not None:
            for fdir, stem in keys:
                conn.execute(
                    "UPDATE photos SET has_paired_primary = 0, paired_raw_count = 0, has_live_photo = 0 "
                    "WHERE file_dir = ? AND stem = ? AND trashed = 0",
                    (fdir, stem),
                )
                grp = conn.execute(
                    "SELECT photo_id, media_kind FROM photos WHERE file_dir = ? AND stem = ? AND trashed = 0",
                    (fdir, stem),
                ).fetchall()
                if not any(g["media_kind"] == "image" for g in grp):
                    continue
                raw_ids = [(int(g["photo_id"]),) for g in grp if g["media_kind"] == "raw"]
                live_ids = [(int(g["photo_id"]),) for g in grp if g["media_kind"] == "live_video"]
                if raw_ids or live_ids:
                    conn.executemany(
                        "UPDATE photos SET has_paired_primary = 1 WHERE photo_id = ?",
                        raw_ids + live_ids,
                    )
                conn.execute(
                    "UPDATE photos SET paired_raw_count = ?, has_live_photo = ? "
                    "WHERE file_dir = ? AND stem = ? AND trashed = 0 AND media_kind = 'image'",
                    (len(raw_ids), 1 if live_ids else 0, fdir, stem),
                )
            return

        conn.execute(
            "UPDATE photos SET has_paired_primary = 0, paired_raw_count = 0, has_live_photo = 0 WHERE trashed = 0"
        )
        primary_keys = {
            (r["file_dir"], r["stem"])
            for r in conn.execute(
                "SELECT DISTINCT file_dir, stem FROM photos WHERE trashed = 0 AND media_kind = 'image'"
            )
        }
        raw_rows = conn.execute(
            "SELECT photo_id, file_dir, stem FROM photos WHERE trashed = 0 AND media_kind = 'raw'"
        ).fetchall()
        raw_counts: dict[tuple[str, str], int] = {}
        paired_ids: list[tuple[int]] = []
        for rr in raw_rows:
            key = (rr["file_dir"], rr["stem"])
            if key in primary_keys:
                paired_ids.append((int(rr["photo_id"]),))
                raw_counts[key] = raw_counts.get(key, 0) + 1

        live_rows = conn.execute(
            "SELECT photo_id, file_dir, stem FROM photos WHERE trashed = 0 AND media_kind = 'live_video'"
        ).fetchall()
        live_keys: set[tuple[str, str]] = set()
        for lr in live_rows:
            key = (lr["file_dir"], lr["stem"])
            if key in primary_keys:
                paired_ids.append((int(lr["photo_id"]),))
                live_keys.add(key)

        if paired_ids:
            conn.executemany("UPDATE photos SET has_paired_primary = 1 WHERE photo_id = ?", paired_ids)
        if raw_counts:
            img_updates: list[tuple[int, str, str]] = [
                (cnt, fdir, stem) for (fdir, stem), cnt in raw_counts.items()
            ]
            conn.executemany(
                "UPDATE photos SET paired_raw_count = ? WHERE trashed = 0 AND media_kind = 'image' AND file_dir = ? AND stem = ?",
                img_updates,
            )
        if live_keys:
            conn.executemany(
                "UPDATE photos SET has_live_photo = 1 WHERE trashed = 0 AND media_kind = 'image' AND file_dir = ? AND stem = ?",
                [(fdir, stem) for fdir, stem in live_keys],
            )

    def create_album(self, name: str, description: str = "") -> dict[str, Any]:
        clean = name.strip()
        if not clean:
            raise ValueError("相册名称不能为空")
        now = _utc_now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO albums (name, description, source, created_at) VALUES (?, ?, 'user', ?)",
                (clean, description.strip(), now),
            )
            row = conn.execute("SELECT * FROM albums WHERE album_id = ?", (cur.lastrowid,)).fetchone()
            d = dict(row)
            d["photo_count"] = 0
            return d

    def update_album_membership(self, album_id: int, photo_ids: list[int], action: str = "add") -> dict[str, Any]:
        now = _utc_now_iso()
        with self._lock, self._connect() as conn:
            alb = conn.execute("SELECT album_id FROM albums WHERE album_id = ?", (album_id,)).fetchone()
            if alb is None:
                raise KeyError(f"相册不存在: {album_id}")
            if action == "remove":
                conn.executemany(
                    "DELETE FROM album_photos WHERE album_id = ? AND photo_id = ?",
                    [(album_id, int(pid)) for pid in photo_ids],
                )
            else:
                conn.executemany(
                    "INSERT OR IGNORE INTO album_photos (album_id, photo_id, added_at) VALUES (?, ?, ?)",
                    [(album_id, int(pid), now) for pid in photo_ids],
                )
            cnt = conn.execute("SELECT COUNT(*) FROM album_photos WHERE album_id = ?", (album_id,)).fetchone()[0]
        return {"album_id": album_id, "action": action, "photo_count": int(cnt)}

    def list_albums(self, *, hide_paired_raw: bool = True) -> list[dict[str, Any]]:
        raw_clause = "AND p.media_kind != 'live_video' " + ("AND p.has_paired_primary = 0" if hide_paired_raw else "")
        with self._lock, self._connect() as conn:
            all_cnt = conn.execute(
                f"SELECT COUNT(*) FROM photos p WHERE p.trashed = 0 {raw_clause}"
            ).fetchone()[0]
            starred_cnt = conn.execute(
                f"SELECT COUNT(*) FROM photos p WHERE p.trashed = 0 AND p.starred = 1 {raw_clause}"
            ).fetchone()[0]
            trash_cnt = conn.execute("SELECT COUNT(*) FROM photos WHERE trashed = 1").fetchone()[0]
            art_cnt = conn.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0]

            rows = conn.execute(
                f"""
                SELECT a.album_id, a.name, a.description, a.source, a.created_at,
                       SUM(CASE WHEN p.photo_id IS NOT NULL AND p.trashed = 0 {raw_clause.replace('AND ', 'AND ')} THEN 1 ELSE 0 END) AS photo_count
                FROM albums a
                LEFT JOIN album_photos ap ON ap.album_id = a.album_id
                LEFT JOIN photos p ON p.photo_id = ap.photo_id
                GROUP BY a.album_id
                ORDER BY (a.source = 'user') DESC, photo_count DESC, a.album_id ASC
                """
            ).fetchall()

        result: list[dict[str, Any]] = [
            {
                "album_id": "all",
                "name": "全部照片",
                "description": "所有已挂载目录中的照片（默认折叠同名 RAW）",
                "source": "system",
                "photo_count": int(all_cnt),
            },
            {
                "album_id": "starred",
                "name": "已收藏照片",
                "description": "手动星标的照片",
                "source": "system",
                "photo_count": int(starred_cnt),
            },
        ]
        for r in rows:
            cnt = int(r["photo_count"] or 0)
            if r["source"] == "fnos_sync" and cnt == 0:
                continue
            result.append(
                {
                    "album_id": str(r["album_id"]),
                    "name": r["name"],
                    "description": r["description"],
                    "source": r["source"],
                    "photo_count": cnt,
                }
            )
        return result

    def _build_photo_where(
        self,
        *,
        album_id: str | int | None = None,
        year_month: str | None = None,
        photo_day: str | None = None,
        location: str | None = None,
        query: str = "",
        hide_paired_raw: bool = True,
        trashed: bool = False,
        only_with_3d: bool = False,
        only_live: bool = False,
        media_type: str = "all",
        library_id: str | None = None,
    ) -> tuple[str, str, list[Any]]:
        clauses = [f"p.trashed = {1 if trashed else 0}"]
        params: list[Any] = []
        join_sql = ""

        if library_id and library_id != "all":
            clauses.append("p.library_id = ?")
            params.append(library_id)

        aid_str = str(album_id or "").strip()
        if aid_str == "starred":
            clauses.append("p.starred = 1")
        elif aid_str and aid_str not in ("all", "none"):
            try:
                aid_int = int(aid_str)
            except ValueError as exc:
                raise ValueError(f"无效的相册 ID: {album_id}") from exc
            join_sql = "JOIN album_photos ap ON ap.photo_id = p.photo_id"
            clauses.append("ap.album_id = ?")
            params.append(aid_int)

        q_clean = query.strip()
        explicit_album_id_lookup = q_clean.startswith("album:") and q_clean[6:].strip().isdigit()

        if trashed:
            clauses.append("p.media_kind != 'live_video'")
        else:
            clauses.append("p.media_kind != 'live_video'")
            if hide_paired_raw and not explicit_album_id_lookup:
                clauses.append("p.has_paired_primary = 0")
        if year_month:
            ym = year_month.strip()
            if len(ym) == 4 and ym.isdigit():
                clauses.append("p.year_month LIKE ?")
                params.append(f"{ym}-%")
            else:
                clauses.append("p.year_month = ?")
                params.append(ym)
        if photo_day:
            clauses.append("p.photo_day = ?")
            params.append(photo_day.strip())
        if location:
            loc = location.strip()
            if loc == "__none__":
                clauses.append("(p.city = '' AND p.geo_text = '' AND p.latitude = '')")
            elif loc == "__has__":
                clauses.append("(p.city != '' OR p.geo_text != '' OR p.latitude != '')")
            else:
                clauses.append("(p.city = ? OR p.geo_text LIKE ?)")
                params.extend([loc, f"%{loc}%"])
        if query.strip():
            q_clean = query.strip()
            if q_clean.startswith("album:") and q_clean[6:].strip().isdigit():
                clauses.append("p.photo_id = ?")
                params.append(int(q_clean[6:].strip()))
            else:
                like = f"%{q_clean}%"
                clauses.append(
                    "(p.file_path = ? OR p.file_name LIKE ? OR p.file_dir LIKE ? OR p.file_path LIKE ? OR p.camera_model LIKE ? OR p.city LIKE ? OR p.geo_text LIKE ?)"
                )
                params.extend([q_clean, like, like, like, like, like, like])
        if only_with_3d:
            clauses.append("EXISTS (SELECT 1 FROM artifacts art WHERE art.source_photo_id = p.photo_id)")
        if only_live:
            clauses.append("p.has_live_photo = 1")
        mt = (media_type or "all").strip().lower()
        if mt == "video":
            clauses.append("p.media_kind = 'video'")
        elif mt == "photo":
            clauses.append("p.media_kind IN ('image', 'raw')")

        return join_sql, "WHERE " + " AND ".join(clauses), params

    def list_locations(
        self,
        *,
        album_id: str | int | None = None,
        hide_paired_raw: bool = True,
        only_with_3d: bool = False,
        only_live: bool = False,
        media_type: str = "all",
        library_id: str | None = None,
    ) -> dict[str, Any]:
        join_sql, where_sql, params = self._build_photo_where(
            album_id=album_id,
            hide_paired_raw=hide_paired_raw,
            trashed=False,
            only_with_3d=only_with_3d,
            only_live=only_live,
            media_type=media_type,
            library_id=library_id,
        )
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT COALESCE(NULLIF(p.city, ''), CASE WHEN p.latitude != '' THEN '仅含坐标' ELSE '' END) AS loc_city,
                       MAX(p.country_code) AS country_code,
                       MAX(p.geo_text) AS sample_geo,
                       COUNT(DISTINCT p.photo_id) AS cnt
                FROM photos p {join_sql} {where_sql}
                GROUP BY loc_city
                ORDER BY cnt DESC
                """,
                tuple(params),
            ).fetchall()

        locations: list[dict[str, Any]] = []
        total_with_location = 0
        unknown_count = 0
        for r in rows:
            city_lbl = str(r["loc_city"] or "").strip()
            cnt = int(r["cnt"] or 0)
            if not city_lbl:
                unknown_count += cnt
            else:
                total_with_location += cnt
                locations.append(
                    {
                        "city": city_lbl,
                        "country_code": r["country_code"] or "",
                        "sample_geo": r["sample_geo"] or city_lbl,
                        "count": cnt,
                    }
                )
        return {
            "total_with_location": total_with_location,
            "unknown_count": unknown_count,
            "locations": locations,
        }

    def list_timeline(
        self,
        *,
        album_id: str | int | None = None,
        location: str | None = None,
        query: str = "",
        hide_paired_raw: bool = True,
        only_with_3d: bool = False,
        only_live: bool = False,
        media_type: str = "all",
        library_id: str | None = None,
    ) -> dict[str, Any]:
        join_sql, where_sql, params = self._build_photo_where(
            album_id=album_id,
            location=location,
            query=query,
            hide_paired_raw=hide_paired_raw,
            trashed=False,
            only_with_3d=only_with_3d,
            only_live=only_live,
            media_type=media_type,
            library_id=library_id,
        )
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT p.year_month, COUNT(DISTINCT p.photo_id) AS cnt
                FROM photos p {join_sql} {where_sql}
                GROUP BY p.year_month
                """,
                tuple(params),
            ).fetchall()

        months: list[dict[str, Any]] = []
        unknown_entry: dict[str, Any] | None = None
        years_map: dict[str, dict[str, Any]] = {}
        total = 0

        for r in rows:
            ym = str(r["year_month"] or "unknown")
            cnt = int(r["cnt"] or 0)
            total += cnt
            item = {"year_month": ym, "label": format_month_label(ym), "count": cnt}
            if ym == "unknown":
                unknown_entry = item
            else:
                months.append(item)
                yr = ym[:4]
                if yr not in years_map:
                    years_map[yr] = {"year": yr, "label": f"{yr}年", "count": 0, "months": []}
                years_map[yr]["count"] += cnt
                years_map[yr]["months"].append(item)

        months.sort(key=lambda x: x["year_month"], reverse=True)
        for ym_list in years_map.values():
            ym_list["months"].sort(key=lambda x: x["year_month"], reverse=True)
        years = sorted(years_map.values(), key=lambda x: x["year"], reverse=True)
        if unknown_entry:
            months.append(unknown_entry)
            years.append({"year": "unknown", "label": "未知日期", "count": unknown_entry["count"], "months": [unknown_entry]})

        return {"total_photos": total, "years": years, "months": months}

    def list_photos(
        self,
        *,
        album_id: str | int | None = None,
        year_month: str | None = None,
        photo_day: str | None = None,
        location: str | None = None,
        query: str = "",
        hide_paired_raw: bool = True,
        trashed: bool = False,
        only_with_3d: bool = False,
        only_live: bool = False,
        media_type: str = "all",
        library_id: str | None = None,
        offset: int = 0,
        limit: int = 48,
    ) -> dict[str, Any]:
        join_sql, where_sql, params = self._build_photo_where(
            album_id=album_id,
            year_month=year_month,
            photo_day=photo_day,
            location=location,
            query=query,
            hide_paired_raw=hide_paired_raw,
            trashed=trashed,
            only_with_3d=only_with_3d,
            only_live=only_live,
            media_type=media_type,
            library_id=library_id,
        )
        clean_limit = max(1, min(limit, 200))
        clean_offset = max(0, offset)

        with self._lock, self._connect() as conn:
            total = conn.execute(
                f"SELECT COUNT(DISTINCT p.photo_id) FROM photos p {join_sql} {where_sql}",
                tuple(params),
            ).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT p.*,
                       (SELECT COUNT(*) FROM artifacts art WHERE art.source_photo_id = p.photo_id) AS artifact_count
                FROM photos p
                {join_sql}
                {where_sql}
                ORDER BY p.sort_key DESC, p.photo_id DESC
                LIMIT ? OFFSET ?
                """,
                tuple(params + [clean_limit, clean_offset]),
            ).fetchall()

        photos = []
        for r in rows:
            pid = int(r["photo_id"])
            is_live = bool(r["has_live_photo"]) if "has_live_photo" in r.keys() else False
            photos.append(
                {
                    "photo_id": pid,
                    "library_id": r["library_id"],
                    "file_name": r["file_name"],
                    "file_path": r["file_path"],
                    "file_dir": r["file_dir"],
                    "ext": r["ext"],
                    "media_kind": r["media_kind"],
                    "has_paired_primary": bool(r["has_paired_primary"]),
                    "paired_raw_count": int(r["paired_raw_count"] or 0),
                    "has_live_photo": is_live,
                    "live_video_url": f"/api/v1/photos/{pid}/live" if is_live else None,
                    "duration_sec": float(r["duration_sec"] or 0) if "duration_sec" in r.keys() else 0.0,
                    "video_url": f"/api/v1/photos/{pid}/video" if r["media_kind"] == "video" else None,
                    "file_size": int(r["file_size"] or 0),
                    "width": r["width"],
                    "height": r["height"],
                    "date_time": r["date_time"],
                    "year_month": r["year_month"],
                    "photo_day": r["photo_day"],
                    "date_label": format_date_label(r["photo_day"]),
                    "camera_make": r["camera_make"] if "camera_make" in r.keys() else "",
                    "camera_model": r["camera_model"],
                    "lens_model": r["lens_model"] if "lens_model" in r.keys() else "",
                    "f_number": r["f_number"] if "f_number" in r.keys() else "",
                    "exposure_time": r["exposure_time"] if "exposure_time" in r.keys() else "",
                    "iso": r["iso"] if "iso" in r.keys() else "",
                    "focal_length": r["focal_length"] if "focal_length" in r.keys() else "",
                    "country_code": r["country_code"] if "country_code" in r.keys() else "",
                    "city": r["city"] if "city" in r.keys() else "",
                    "geo_text": r["geo_text"] if "geo_text" in r.keys() else "",
                    "latitude": r["latitude"] if "latitude" in r.keys() else "",
                    "longitude": r["longitude"] if "longitude" in r.keys() else "",
                    "starred": bool(r["starred"]),
                    "trashed": bool(r["trashed"]),
                    "trash_reason": r["trash_reason"] if "trash_reason" in r.keys() else "",
                    "artifact_count": int(r["artifact_count"] or 0),
                    "thumb_url": f"/api/v1/photos/{pid}/thumb",
                    "view_url": f"/api/v1/photos/{pid}/view",
                    "original_url": f"/api/v1/photos/{pid}/original",
                }
            )

        next_offset = clean_offset + len(photos)
        return {
            "album_id": str(album_id or "all"),
            "hide_paired_raw": hide_paired_raw,
            "total_photos": int(total),
            "offset": clean_offset,
            "next_offset": next_offset,
            "has_more": next_offset < int(total),
            "limit": clean_limit,
            "photos": photos,
        }

    def get_photo(self, photo_id: int) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM photos WHERE photo_id = ?", (photo_id,)).fetchone()
            return dict(row) if row else None

    def enrich_photo_exif(self, photo_id: int) -> dict[str, Any] | None:
        """Lazily probe and persist native EXIF/GPS details for a single photo when opened."""
        rec = self.get_photo(photo_id)
        if rec is None:
            return None
        if rec.get("f_number") or rec.get("latitude") or rec.get("lens_model"):
            return rec
        src = Path(rec["file_path"])
        if not src.is_file() or rec.get("media_kind") == "live_video":
            return rec
        summary = probe_image_exif_summary(src)
        if not summary:
            return rec
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE photos SET
                    width = COALESCE(?, width),
                    height = COALESCE(?, height),
                    date_time = COALESCE(NULLIF(?, ''), date_time),
                    camera_make = COALESCE(NULLIF(?, ''), camera_make),
                    camera_model = COALESCE(NULLIF(?, ''), camera_model),
                    lens_model = COALESCE(NULLIF(?, ''), lens_model),
                    f_number = COALESCE(NULLIF(?, ''), f_number),
                    exposure_time = COALESCE(NULLIF(?, ''), exposure_time),
                    iso = COALESCE(NULLIF(?, ''), iso),
                    focal_length = COALESCE(NULLIF(?, ''), focal_length),
                    latitude = COALESCE(NULLIF(?, ''), latitude),
                    longitude = COALESCE(NULLIF(?, ''), longitude)
                WHERE photo_id = ?
                """,
                (
                    summary.get("width"),
                    summary.get("height"),
                    summary.get("date_time") or "",
                    summary.get("camera_make") or "",
                    summary.get("camera_model") or "",
                    summary.get("lens_model") or "",
                    summary.get("f_number") or "",
                    summary.get("exposure_time") or "",
                    summary.get("iso") or "",
                    summary.get("focal_length") or "",
                    summary.get("latitude") or "",
                    summary.get("longitude") or "",
                    photo_id,
                ),
            )
            row = conn.execute("SELECT * FROM photos WHERE photo_id = ?", (photo_id,)).fetchone()
            return dict(row) if row else rec

    def get_live_video_path(self, photo_id: int) -> Path | None:
        photo = self.get_photo(photo_id)
        if not photo:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT file_path, trash_path, trashed FROM photos
                WHERE file_dir = ? AND stem = ? AND media_kind = 'live_video'
                ORDER BY trashed ASC, photo_id ASC LIMIT 1
                """,
                (photo["file_dir"], photo["stem"]),
            ).fetchone()
        if row:
            cand = Path(row["trash_path"] if (row["trashed"] and row["trash_path"]) else row["file_path"])
            if cand.is_file():
                return cand
        fdir = Path(photo["file_dir"])
        if fdir.is_dir():
            target_stem = str(photo["stem"]).lower()
            for child in fdir.iterdir():
                if child.is_file() and child.stem.lower() == target_stem and child.suffix.lower() in LIVE_VIDEO_EXTS:
                    return child
        return None

    def set_starred(self, photo_ids: list[int], starred: bool = True) -> int:
        with self._lock, self._connect() as conn:
            conn.executemany(
                "UPDATE photos SET starred = ?, updated_at = ? WHERE photo_id = ?",
                [(1 if starred else 0, _utc_now_iso(), int(pid)) for pid in photo_ids],
            )
            return len(photo_ids)

    def _format_photo_dict(
        self,
        r: sqlite3.Row | dict[str, Any],
        *,
        copy_tag: str = "",
        is_suggested_keep: bool = False,
    ) -> dict[str, Any]:
        pid = int(r["photo_id"])
        is_live = bool(r["has_live_photo"]) if "has_live_photo" in r.keys() else False
        return {
            "photo_id": pid,
            "library_id": r["library_id"],
            "file_name": r["file_name"],
            "file_path": r["file_path"],
            "file_dir": r["file_dir"],
            "stem": r["stem"],
            "ext": r["ext"],
            "media_kind": r["media_kind"],
            "has_paired_primary": bool(r["has_paired_primary"]),
            "paired_raw_count": int(r["paired_raw_count"] or 0),
            "has_live_photo": is_live,
            "live_video_url": f"/api/v1/photos/{pid}/live" if is_live else None,
            "duration_sec": float(r["duration_sec"] or 0) if "duration_sec" in r.keys() else 0.0,
            "video_url": f"/api/v1/photos/{pid}/video" if r["media_kind"] == "video" else None,
            "file_size": int(r["file_size"] or 0),
            "width": r["width"],
            "height": r["height"],
            "date_time": r["date_time"],
            "year_month": r["year_month"],
            "photo_day": r["photo_day"],
            "date_label": format_date_label(r["photo_day"]),
            "camera_make": r["camera_make"] if "camera_make" in r.keys() else "",
            "camera_model": r["camera_model"],
            "content_hash": r["content_hash"] if "content_hash" in r.keys() else "",
            "copy_tag": copy_tag,
            "is_suggested_keep": is_suggested_keep,
            "starred": bool(r["starred"]),
            "trashed": bool(r["trashed"]),
            "thumb_url": f"/api/v1/photos/{pid}/thumb",
            "view_url": f"/api/v1/photos/{pid}/view",
            "original_url": f"/api/v1/photos/{pid}/original",
        }

    def scan_duplicate_hashes(self, batch_size: int = 2000) -> dict[str, Any]:
        """Scan and cache quick hashes for active photos whose file_size collides."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT photo_id, file_path, file_size
                FROM photos
                WHERE trashed = 0 AND file_size > 0 AND (content_hash IS NULL OR content_hash = '')
                  AND file_size IN (
                      SELECT file_size FROM photos WHERE trashed = 0 AND file_size > 0 GROUP BY file_size HAVING COUNT(*) > 1
                  )
                LIMIT ?
                """,
                (batch_size,),
            ).fetchall()

            updates: list[tuple[str, int]] = []
            for r in rows:
                h = compute_quick_hash(Path(r["file_path"]), int(r["file_size"]))
                if h:
                    updates.append((h, int(r["photo_id"])))

            if updates:
                conn.executemany("UPDATE photos SET content_hash = ? WHERE photo_id = ?", updates)

            remaining = conn.execute(
                """
                SELECT COUNT(*)
                FROM photos
                WHERE trashed = 0 AND file_size > 0 AND (content_hash IS NULL OR content_hash = '')
                  AND file_size IN (
                      SELECT file_size FROM photos WHERE trashed = 0 AND file_size > 0 GROUP BY file_size HAVING COUNT(*) > 1
                  )
                """
            ).fetchone()[0]

        return {
            "scanned": len(updates),
            "remaining": int(remaining),
            "done": int(remaining) == 0,
        }

    def _find_name_copy_groups(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        """Find duplicate groups based on naming variants (e.g. _2, - 副本, (1))."""
        rows = conn.execute(
            """
            SELECT *
            FROM photos
            WHERE trashed = 0 AND media_kind != 'live_video'
            """
        ).fetchall()

        by_base: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for r in rows:
            stem = str(r["stem"] or "").lower()
            clean_base, tag = parse_name_copy_stem(stem)
            ext = str(r["ext"] or "").lower()
            item = dict(r)
            item["clean_base"] = clean_base
            item["copy_tag"] = tag
            by_base.setdefault((clean_base, ext), []).append(item)

        groups: list[dict[str, Any]] = []
        for (clean_base, ext), plist in by_base.items():
            if len(plist) < 2:
                continue
            has_tag = any(p["copy_tag"] for p in plist)
            if not has_tag:
                continue

            has_base = any(not p["copy_tag"] for p in plist)
            has_explicit_copy_word = any(
                ("副本" in p["copy_tag"] or "copy" in p["copy_tag"].lower() or "dup" in p["copy_tag"].lower())
                for p in plist
            )
            sizes = [int(p["file_size"] or 0) for p in plist]
            has_size_collision = len(sizes) != len(set(sizes))
            days = [p["photo_day"] for p in plist if p.get("photo_day") and p["photo_day"] != "unknown"]
            has_day_match = len(days) != len(set(days))

            if not (has_base or has_explicit_copy_word or has_size_collision or has_day_match):
                continue

            sorted_photos = sorted(plist, key=_photo_keep_priority, reverse=True)
            formatted_photos: list[dict[str, Any]] = []
            for idx, p in enumerate(sorted_photos):
                is_keep = (idx == 0)
                formatted_photos.append(
                    self._format_photo_dict(
                        p,
                        copy_tag=p["copy_tag"],
                        is_suggested_keep=is_keep,
                    )
                )

            tags = {p["copy_tag"] for p in plist if p["copy_tag"]}
            tag_str = ", ".join(sorted(tags))
            reclaimable = sum(int(p["file_size"]) for p in formatted_photos if not p["is_suggested_keep"])
            groups.append(
                {
                    "group_id": f"name_{clean_base}_{ext.lstrip('.')}",
                    "kind": "name_copy",
                    "match_reason": f"衍生副本命名 ({tag_str})",
                    "base_stem": clean_base,
                    "total_size": sum(int(p["file_size"]) for p in formatted_photos),
                    "reclaimable_size": reclaimable,
                    "count": len(formatted_photos),
                    "photos": formatted_photos,
                }
            )

        groups.sort(key=lambda g: (g["reclaimable_size"], g["count"]), reverse=True)
        return groups

    def get_duplicate_summary(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            exact_stats = conn.execute(
                """
                SELECT COUNT(*) AS group_count,
                       COALESCE(SUM(cnt), 0) AS total_files,
                       COALESCE(SUM(sum_sz - max_sz), 0) AS reclaimable_bytes
                FROM (
                    SELECT file_size, content_hash, COUNT(*) AS cnt, SUM(file_size) AS sum_sz, MAX(file_size) AS max_sz
                    FROM photos
                    WHERE trashed = 0 AND file_size > 0 AND content_hash IS NOT NULL AND content_hash != ''
                    GROUP BY file_size, content_hash
                    HAVING COUNT(*) > 1
                )
                """
            ).fetchone()

            exact_grp_cnt = int(exact_stats["group_count"] or 0)
            exact_dup_files = int(exact_stats["total_files"] or 0)
            exact_reclaimable = int(exact_stats["reclaimable_bytes"] or 0)

            unhashed_cnt = conn.execute(
                """
                SELECT COUNT(*)
                FROM photos
                WHERE trashed = 0 AND file_size > 0 AND (content_hash IS NULL OR content_hash = '')
                  AND file_size IN (
                      SELECT file_size FROM photos WHERE trashed = 0 AND file_size > 0 GROUP BY file_size HAVING COUNT(*) > 1
                  )
                """
            ).fetchone()[0]

            name_dup_res = self._find_name_copy_groups(conn)
            name_grp_cnt = len(name_dup_res)
            name_dup_files = sum(len(g["photos"]) for g in name_dup_res)
            name_reclaimable = sum(g["reclaimable_size"] for g in name_dup_res)

            all_reclaimable_ids: set[int] = set()
            total_reclaimable_bytes = 0

            exact_rows = conn.execute(
                """
                SELECT p.*
                FROM photos p
                JOIN (
                    SELECT file_size, content_hash
                    FROM photos
                    WHERE trashed = 0 AND file_size > 0 AND content_hash IS NOT NULL AND content_hash != ''
                    GROUP BY file_size, content_hash
                    HAVING COUNT(*) > 1
                ) dup ON p.file_size = dup.file_size AND p.content_hash = dup.content_hash
                WHERE p.trashed = 0
                """
            ).fetchall()

            exact_map: dict[tuple[int, str], list[sqlite3.Row]] = {}
            for r in exact_rows:
                key = (int(r["file_size"]), str(r["content_hash"]))
                exact_map.setdefault(key, []).append(r)

            for key, rlist in exact_map.items():
                sorted_r = sorted(rlist, key=lambda x: _photo_keep_priority(dict(x)), reverse=True)
                for r in sorted_r[1:]:
                    pid = int(r["photo_id"])
                    if pid not in all_reclaimable_ids:
                        all_reclaimable_ids.add(pid)
                        total_reclaimable_bytes += int(r["file_size"])

            for g in name_dup_res:
                for p in g["photos"]:
                    if not p["is_suggested_keep"]:
                        pid = int(p["photo_id"])
                        if pid not in all_reclaimable_ids:
                            all_reclaimable_ids.add(pid)
                            total_reclaimable_bytes += int(p["file_size"])

            return {
                "exact_group_count": exact_grp_cnt,
                "exact_duplicate_files": exact_dup_files,
                "exact_reclaimable_bytes": exact_reclaimable,
                "name_copy_group_count": name_grp_cnt,
                "name_copy_duplicate_files": name_dup_files,
                "name_copy_reclaimable_bytes": name_reclaimable,
                "total_group_count": exact_grp_cnt + name_grp_cnt,
                "total_duplicate_files": len(all_reclaimable_ids) + exact_grp_cnt + name_grp_cnt,
                "total_reclaimable_photos": len(all_reclaimable_ids),
                "total_reclaimable_bytes": total_reclaimable_bytes,
                "unhashed_collision_count": int(unhashed_cnt),
            }

    def list_duplicates(
        self,
        kind: str = "all",
        offset: int = 0,
        limit: int = 20,
    ) -> dict[str, Any]:
        """List grouped duplicate photos with keep suggestions and pagination."""
        self.scan_duplicate_hashes(batch_size=100)

        summary = self.get_duplicate_summary()
        all_groups: list[dict[str, Any]] = []

        with self._lock, self._connect() as conn:
            exact_groups: list[dict[str, Any]] = []
            if kind in ("all", "exact"):
                exact_rows = conn.execute(
                    """
                    SELECT p.*
                    FROM photos p
                    JOIN (
                        SELECT file_size, content_hash
                        FROM photos
                        WHERE trashed = 0 AND file_size > 0 AND content_hash IS NOT NULL AND content_hash != ''
                        GROUP BY file_size, content_hash
                        HAVING COUNT(*) > 1
                    ) dup ON p.file_size = dup.file_size AND p.content_hash = dup.content_hash
                    WHERE p.trashed = 0
                    ORDER BY p.file_size DESC
                    """
                ).fetchall()

                exact_map: dict[tuple[int, str], list[sqlite3.Row]] = {}
                for r in exact_rows:
                    key = (int(r["file_size"]), str(r["content_hash"]))
                    exact_map.setdefault(key, []).append(r)

                for (fsize, fhash), rlist in exact_map.items():
                    if len(rlist) < 2:
                        continue
                    p_dicts = []
                    for r in rlist:
                        d = dict(r)
                        _, tag = parse_name_copy_stem(str(d.get("stem") or "").lower())
                        d["copy_tag"] = tag
                        p_dicts.append(d)

                    sorted_dicts = sorted(p_dicts, key=_photo_keep_priority, reverse=True)
                    formatted_photos = [
                        self._format_photo_dict(
                            d,
                            copy_tag=d["copy_tag"],
                            is_suggested_keep=(idx == 0),
                        )
                        for idx, d in enumerate(sorted_dicts)
                    ]
                    reclaimable = sum(p["file_size"] for p in formatted_photos if not p["is_suggested_keep"])
                    has_copy_tags = any(p["copy_tag"] for p in formatted_photos)
                    reason = (
                        f"文件大小与哈希完全一致 ({_format_size_bytes(fsize)})，含副本命名"
                        if has_copy_tags
                        else f"文件大小与哈希完全一致 ({_format_size_bytes(fsize)})"
                    )
                    exact_groups.append(
                        {
                            "group_id": f"exact_{fsize}_{fhash[:12]}",
                            "kind": "exact",
                            "match_reason": reason,
                            "base_stem": formatted_photos[0]["stem"],
                            "total_size": fsize * len(formatted_photos),
                            "reclaimable_size": reclaimable,
                            "count": len(formatted_photos),
                            "photos": formatted_photos,
                        }
                    )

            name_groups: list[dict[str, Any]] = []
            if kind in ("all", "name_copy"):
                name_groups = self._find_name_copy_groups(conn)

            if kind == "exact":
                all_groups = exact_groups
            elif kind == "name_copy":
                all_groups = name_groups
            else:
                exact_photo_id_sets = [
                    {p["photo_id"] for p in eg["photos"]}
                    for eg in exact_groups
                ]
                filtered_name_groups = [
                    ng for ng in name_groups
                    if not any({p["photo_id"] for p in ng["photos"]}.issubset(eset) for eset in exact_photo_id_sets)
                ]
                all_groups = exact_groups + filtered_name_groups

        all_groups.sort(key=lambda g: (g["reclaimable_size"], g["count"]), reverse=True)

        clean_limit = max(1, min(limit, 100))
        clean_offset = max(0, offset)
        page_groups = all_groups[clean_offset : clean_offset + clean_limit]
        has_more = (clean_offset + len(page_groups)) < len(all_groups)

        return {
            "summary": summary,
            "total_groups": len(all_groups),
            "kind": kind,
            "offset": clean_offset,
            "limit": clean_limit,
            "has_more": has_more,
            "next_offset": clean_offset + len(page_groups),
            "groups": page_groups,
        }

    def _trash_target_for_file(self, src_path: Path, lib_root: str | None) -> Path:
        if lib_root and Path(lib_root).is_dir():
            trash_root = Path(lib_root) / ".spatial_album_trash"
        else:
            trash_root = self.default_trash_dir
        trash_root.mkdir(parents=True, exist_ok=True)
        return trash_root / f"{uuid.uuid4().hex[:8]}_{src_path.name}"

    def batch_delete_photos(
        self,
        photo_ids: list[int],
        *,
        delete_paired_raw: bool = True,
        permanent: bool = False,
    ) -> dict[str, Any]:
        """Move selected photos (and paired RAW / Live MOV companions) to trash, handling read-only mounts safely."""
        if not photo_ids:
            return {
                "processed": 0,
                "deleted_raw_companions": 0,
                "deleted_live_companions": 0,
                "physical_moved": 0,
                "logical_only_ro": 0,
                "warnings": [],
                "permanent": permanent,
            }

        now = _utc_now_iso()
        target_ids: set[int] = {int(pid) for pid in photo_ids}
        raw_companion_count = 0
        live_companion_count = 0

        with self._lock, self._connect() as conn:
            lib_roots = {
                r["library_id"]: r["root_path"]
                for r in conn.execute("SELECT library_id, root_path FROM libraries")
            }
            if delete_paired_raw:
                placeholders = ",".join("?" * len(target_ids))
                primaries = conn.execute(
                    f"SELECT file_dir, stem FROM photos WHERE photo_id IN ({placeholders}) AND trashed = 0 AND media_kind = 'image'",
                    tuple(target_ids),
                ).fetchall()
                for pr in primaries:
                    matches = conn.execute(
                        "SELECT photo_id, media_kind FROM photos WHERE file_dir = ? AND stem = ? AND trashed = 0 AND media_kind IN ('raw', 'live_video')",
                        (pr["file_dir"], pr["stem"]),
                    ).fetchall()
                    for m in matches:
                        mid = int(m["photo_id"])
                        if mid not in target_ids:
                            target_ids.add(mid)
                            if m["media_kind"] == "live_video":
                                live_companion_count += 1
                            else:
                                raw_companion_count += 1

            placeholders = ",".join("?" * len(target_ids))
            rows = conn.execute(
                f"SELECT * FROM photos WHERE photo_id IN ({placeholders})",
                tuple(target_ids),
            ).fetchall()

            processed = 0
            physical_moved = 0
            logical_only_ro = 0
            warnings_set: set[str] = set()
            touched_keys: set[tuple[str, str]] = set()

            for r in rows:
                pid = int(r["photo_id"])
                touched_keys.add((str(r["file_dir"]), str(r["stem"])))
                cur_path = Path(r["trash_path"] if (r["trashed"] and r["trash_path"]) else r["file_path"])
                if permanent:
                    if cur_path.is_file():
                        try:
                            cur_path.unlink(missing_ok=True)
                            physical_moved += 1
                        except OSError as exc:
                            if exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
                                logical_only_ro += 1
                                warnings_set.add(
                                    f"所在磁盘 {Path(r['file_path']).parent} 受只读保护 ({exc.strerror})：仅从相册库移除索引，原物理文件未删。"
                                )
                            else:
                                raise
                    conn.execute("DELETE FROM photos WHERE photo_id = ?", (pid,))
                    processed += 1
                elif r["trashed"] == 0:
                    src_file = Path(r["file_path"])
                    dest_str: str | None = None
                    reason = ""
                    if src_file.is_file():
                        try:
                            dest_path = self._trash_target_for_file(src_file, lib_roots.get(r["library_id"]))
                            shutil.move(str(src_file), str(dest_path))
                            dest_str = str(dest_path)
                            physical_moved += 1
                        except OSError as exc:
                            if exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
                                dest_str = None
                                reason = "readonly_logical"
                                logical_only_ro += 1
                                lib_root_lbl = lib_roots.get(r["library_id"]) or str(src_file.parent)
                                warnings_set.add(
                                    f"存储 {lib_root_lbl} 为只读挂载 ({exc.strerror})：已移入相册回收站（列表已隐藏，支持撤销），磁盘原文件未改动。"
                                )
                            else:
                                raise
                    conn.execute(
                        "UPDATE photos SET trashed = 1, trash_path = ?, trash_reason = ?, trashed_at = ?, updated_at = ? WHERE photo_id = ?",
                        (dest_str, reason, now, now, pid),
                    )
                    processed += 1

            self._recompute_raw_pairs_locked(conn, keys=touched_keys)

        return {
            "processed": processed,
            "deleted_raw_companions": raw_companion_count,
            "deleted_live_companions": live_companion_count,
            "physical_moved": physical_moved,
            "logical_only_ro": logical_only_ro,
            "warnings": sorted(warnings_set),
            "permanent": permanent,
        }

    def restore_trashed_photos(self, photo_ids: list[int]) -> dict[str, Any]:
        if not photo_ids:
            return {"restored": 0, "warnings": []}
        now = _utc_now_iso()
        restored = 0
        warnings_set: set[str] = set()
        with self._lock, self._connect() as conn:
            req_ids = {int(x) for x in photo_ids}
            placeholders = ",".join("?" * len(req_ids))
            seed_rows = conn.execute(
                f"SELECT file_dir, stem FROM photos WHERE photo_id IN ({placeholders}) AND trashed = 1",
                tuple(req_ids),
            ).fetchall()
            all_ids = set(req_ids)
            for sr in seed_rows:
                comps = conn.execute(
                    "SELECT photo_id FROM photos WHERE file_dir = ? AND stem = ? AND trashed = 1 AND media_kind IN ('raw', 'live_video')",
                    (sr["file_dir"], sr["stem"]),
                ).fetchall()
                for c in comps:
                    all_ids.add(int(c["photo_id"]))

            placeholders = ",".join("?" * len(all_ids))
            rows = conn.execute(
                f"SELECT * FROM photos WHERE photo_id IN ({placeholders}) AND trashed = 1",
                tuple(all_ids),
            ).fetchall()
            touched_keys: set[tuple[str, str]] = set()
            for r in rows:
                touched_keys.add((str(r["file_dir"]), str(r["stem"])))
                orig = Path(r["file_path"])
                tpath = Path(r["trash_path"]) if r["trash_path"] else None
                if tpath and tpath.is_file():
                    try:
                        orig.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(tpath), str(orig))
                    except OSError as exc:
                        warnings_set.add(f"无法移动还原 {orig.name}: {exc.strerror}")
                conn.execute(
                    "UPDATE photos SET trashed = 0, trash_path = NULL, trash_reason = '', trashed_at = NULL, updated_at = ? WHERE photo_id = ?",
                    (now, r["photo_id"]),
                )
                restored += 1
            self._recompute_raw_pairs_locked(conn, keys=touched_keys)
        return {"restored": restored, "warnings": sorted(warnings_set)}

    def purge_trash(self, photo_ids: list[int] | None = None) -> dict[str, Any]:
        warnings_set: set[str] = set()
        with self._lock, self._connect() as conn:
            if photo_ids:
                req_ids = {int(x) for x in photo_ids}
                placeholders = ",".join("?" * len(req_ids))
                seeds = conn.execute(
                    f"SELECT file_dir, stem FROM photos WHERE photo_id IN ({placeholders}) AND trashed = 1",
                    tuple(req_ids),
                ).fetchall()
                all_ids = set(req_ids)
                for sr in seeds:
                    comps = conn.execute(
                        "SELECT photo_id FROM photos WHERE file_dir = ? AND stem = ? AND trashed = 1 AND media_kind IN ('raw', 'live_video')",
                        (sr["file_dir"], sr["stem"]),
                    ).fetchall()
                    for c in comps:
                        all_ids.add(int(c["photo_id"]))
                placeholders = ",".join("?" * len(all_ids))
                rows = conn.execute(
                    f"SELECT * FROM photos WHERE photo_id IN ({placeholders}) AND trashed = 1",
                    tuple(all_ids),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM photos WHERE trashed = 1").fetchall()
            purged = 0
            queued_ro = 0
            now = _utc_now_iso()
            for r in rows:
                tpath = Path(r["trash_path"]) if r["trash_path"] else None
                if tpath and tpath.is_file():
                    try:
                        tpath.unlink(missing_ok=True)
                    except OSError as exc:
                        warnings_set.add(f"{tpath.name}: {exc.strerror}")
                elif not tpath and Path(r["file_path"]).is_file():
                    try:
                        Path(r["file_path"]).unlink(missing_ok=True)
                    except OSError as exc:
                        if exc.errno in (errno.EROFS, errno.EACCES, errno.EPERM):
                            conn.execute(
                                "INSERT OR REPLACE INTO ro_pending_deletes (file_path, file_name, media_kind, reason, created_at) VALUES (?, ?, ?, ?, ?)",
                                (r["file_path"], r["file_name"], r["media_kind"], str(exc.strerror or "ro"), now),
                            )
                            queued_ro += 1
                            warnings_set.add("只读挂载盘物理文件无法删除，路径已保留在「只读盘待删记录」，待磁盘恢复可写后可一键补删。")
                conn.execute("DELETE FROM photos WHERE photo_id = ?", (r["photo_id"],))
                purged += 1
        return {"purged": purged, "queued_ro": queued_ro, "warnings": sorted(warnings_set)}

    def list_pending_ro_deletes(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT file_path, file_name, media_kind, reason, created_at FROM ro_pending_deletes ORDER BY created_at DESC"
            ).fetchall()
        return [{**dict(r), "exists_on_disk": Path(r["file_path"]).exists()} for r in rows]

    def execute_pending_ro_deletes(self) -> dict[str, Any]:
        deleted = 0
        missing = 0
        still_ro = 0
        warnings_set: set[str] = set()
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT file_path FROM ro_pending_deletes").fetchall()
            for r in rows:
                fp = Path(r["file_path"])
                if not fp.exists():
                    conn.execute("DELETE FROM ro_pending_deletes WHERE file_path = ?", (r["file_path"],))
                    missing += 1
                    continue
                try:
                    fp.unlink()
                    conn.execute("DELETE FROM ro_pending_deletes WHERE file_path = ?", (r["file_path"],))
                    deleted += 1
                except OSError as exc:
                    still_ro += 1
                    warnings_set.add(f"{fp.name}: {exc.strerror}")
        return {"deleted": deleted, "missing": missing, "still_readonly": still_ro, "warnings": sorted(warnings_set)}

    def clear_pending_ro_deletes(self) -> int:
        with self._lock, self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM ro_pending_deletes").fetchone()[0]
            conn.execute("DELETE FROM ro_pending_deletes")
        return int(cnt)

    # --- 3D Models & Edited Videos Artifact Management ---

    def save_artifact(
        self,
        *,
        uploaded_files: list[tuple[str, bytes, str]],
        artifact_kind: str = "model_3d",
        method: str = "",
        title: str = "",
        notes: str = "",
        job_id: str | None = None,
        source_photo_id: int | None = None,
        parent_artifact_id: str | None = None,
        metrics: dict[str, Any] | None = None,
        script: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Store 3D `.ply`, renders, or edited MP4/GIF videos cleanly inside the NAS Album."""
        if not uploaded_files:
            raise ValueError("必须至少上传一个产物文件")

        artifact_id = f"art_{uuid.uuid4().hex[:12]}"
        now = _utc_now_iso()
        ym = now[:7]
        target_dir = self.artifacts_dir / ym / artifact_id
        target_dir.mkdir(parents=True, exist_ok=True)

        files_meta: list[dict[str, Any]] = []
        thumb_rel: str | None = None
        for orig_name, content, kind_role in uploaded_files:
            clean_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", Path(orig_name or "file.bin").name).strip() or "file.bin"
            fpath = target_dir / clean_name
            fpath.write_bytes(content)
            rel_path = fpath.relative_to(self.artifacts_dir).as_posix()
            ext = fpath.suffix.lower().lstrip(".")
            files_meta.append(
                {
                    "kind": kind_role,
                    "filename": clean_name,
                    "rel_path": rel_path,
                    "format": ext,
                    "size_bytes": len(content),
                    "url": f"/api/v1/artifacts/{artifact_id}/files/{clean_name}",
                }
            )
            if kind_role in ("preview_center", "export_poster") or (
                thumb_rel is None and kind_role in ("preview_strip", "preview_gif", "export_gif")
            ):
                thumb_rel = rel_path

        with self._lock, self._connect() as conn:
            valid_pid = source_photo_id
            if valid_pid is not None:
                exists = conn.execute("SELECT 1 FROM photos WHERE photo_id = ?", (valid_pid,)).fetchone()
                if not exists:
                    valid_pid = None

            conn.execute(
                """
                INSERT INTO artifacts (
                    artifact_id, source_photo_id, parent_artifact_id, job_id,
                    artifact_kind, method, title, notes, metrics_json, script_json,
                    files_json, storage_dir, thumb_rel_path, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    artifact_id,
                    valid_pid,
                    parent_artifact_id,
                    job_id,
                    artifact_kind,
                    method,
                    title.strip() or (uploaded_files[0][0] if uploaded_files else artifact_id),
                    notes,
                    json.dumps(metrics or {}, ensure_ascii=False),
                    json.dumps(script or {}, ensure_ascii=False),
                    json.dumps(files_meta, ensure_ascii=False),
                    str(target_dir),
                    thumb_rel,
                    now,
                ),
            )
        return self.get_artifact(artifact_id) or {"artifact_id": artifact_id}

    def list_artifacts(
        self,
        *,
        source_photo_id: int | None = None,
        artifact_kind: str | None = None,
        method: str | None = None,
        query: str = "",
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        clauses: list[str] = []
        params: list[Any] = []
        if source_photo_id is not None:
            clauses.append("a.source_photo_id = ?")
            params.append(source_photo_id)
        if artifact_kind:
            clauses.append("a.artifact_kind = ?")
            params.append(artifact_kind)
        if method:
            clauses.append("a.method = ?")
            params.append(method)
        if query.strip():
            like = f"%{query.strip()}%"
            clauses.append("(a.title LIKE ? OR a.notes LIKE ? OR a.method LIKE ? OR p.file_name LIKE ?)")
            params.extend([like, like, like, like])
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""

        with self._lock, self._connect() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM artifacts a LEFT JOIN photos p ON p.photo_id = a.source_photo_id {where_sql}",
                tuple(params),
            ).fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT a.*, p.file_name AS source_file_name, p.date_time AS source_date_time
                FROM artifacts a
                LEFT JOIN photos p ON p.photo_id = a.source_photo_id
                {where_sql}
                ORDER BY a.created_at DESC
                LIMIT ? OFFSET ?
                """,
                tuple(params + [max(1, min(limit, 300)), max(0, offset)]),
            ).fetchall()

        return {
            "total": int(total),
            "items": [self._serialize_artifact_row(r) for r in rows],
        }

    def get_artifact(self, artifact_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                """
                SELECT a.*, p.file_name AS source_file_name, p.date_time AS source_date_time
                FROM artifacts a
                LEFT JOIN photos p ON p.photo_id = a.source_photo_id
                WHERE a.artifact_id = ?
                """,
                (artifact_id,),
            ).fetchone()
            return self._serialize_artifact_row(row) if row else None

    def get_artifact_file_path(self, artifact_id: str, filename: str) -> Path:
        art = self.get_artifact(artifact_id)
        if art is None:
            raise FileNotFoundError(f"Artifact not found: {artifact_id}")
        base = Path(art["storage_dir"]).resolve()
        target = (base / Path(filename).name).resolve()
        if not target.is_relative_to(base) or not target.is_file():
            raise FileNotFoundError(f"Artifact file not found: {filename}")
        return target

    def delete_artifacts(self, artifact_ids: list[str]) -> dict[str, Any]:
        deleted = 0
        with self._lock, self._connect() as conn:
            for aid in artifact_ids:
                row = conn.execute("SELECT storage_dir FROM artifacts WHERE artifact_id = ?", (aid,)).fetchone()
                if row is None:
                    continue
                sdir = Path(row["storage_dir"]).resolve()
                if sdir.exists() and sdir.is_relative_to(self.artifacts_dir):
                    shutil.rmtree(sdir, ignore_errors=True)
                conn.execute("DELETE FROM artifacts WHERE artifact_id = ?", (aid,))
                deleted += 1
        return {"deleted": deleted}

    def _serialize_artifact_row(self, row: sqlite3.Row) -> dict[str, Any]:
        files = json.loads(row["files_json"] or "[]")
        thumb_url = None
        if row["thumb_rel_path"]:
            fname = Path(row["thumb_rel_path"]).name
            thumb_url = f"/api/v1/artifacts/{row['artifact_id']}/files/{fname}"
        elif row["source_photo_id"]:
            thumb_url = f"/api/v1/photos/{row['source_photo_id']}/thumb"
        return {
            "artifact_id": row["artifact_id"],
            "source_photo_id": row["source_photo_id"],
            "source_file_name": row["source_file_name"] if "source_file_name" in row.keys() else None,
            "parent_artifact_id": row["parent_artifact_id"],
            "job_id": row["job_id"],
            "artifact_kind": row["artifact_kind"],
            "method": row["method"],
            "title": row["title"],
            "notes": row["notes"],
            "metrics": json.loads(row["metrics_json"] or "{}"),
            "script": json.loads(row["script_json"] or "{}"),
            "files": files,
            "storage_dir": row["storage_dir"],
            "thumb_url": thumb_url,
            "created_at": row["created_at"],
        }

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
        """Move or copy selected photos/videos (plus paired RAW/Live companion) to another disk/folder."""
        clean_mode = "copy" if mode == "copy" else "move"
        dest_dir = Path(target_dir.strip()).resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)
        writable, note = self._is_path_writable(dest_dir)
        if not writable:
            raise PermissionError(f"目标目录不可写 ({note}): {dest_dir}")

        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM photos WHERE photo_id IN ({','.join('?' for _ in photo_ids)})" if photo_ids else "SELECT * FROM photos WHERE 1=0",
                tuple(photo_ids),
            ).fetchall()

        target_lib_id: str | None = None
        for lib in self.list_libraries():
            lib_root = Path(lib["root_path"]).resolve()
            if dest_dir == lib_root or lib_root in dest_dir.parents:
                target_lib_id = lib["library_id"]
                break
        if target_lib_id is None and register_target_library:
            created = self.add_library(
                label=target_library_label.strip() or dest_dir.name,
                root_path=str(dest_dir),
                source_kind=target_source_kind,
            )
            target_lib_id = created["library_id"]

        transferred = 0
        errors: list[str] = []
        total = len(rows)
        now = _utc_now_iso()

        for idx, r in enumerate(rows):
            src = Path(r["file_path"])
            if progress_cb:
                progress_cb(idx, total, f"正在{'移动' if clean_mode == 'move' else '复制'} {src.name}...")
            if not src.is_file():
                errors.append(f"源文件不存在: {src.name}")
                continue
            dst = dest_dir / src.name
            if dst.exists():
                dst = dest_dir / f"{src.stem}_{r['photo_id']}{src.suffix}"
            try:
                if clean_mode == "move":
                    shutil.move(str(src), str(dst))
                else:
                    shutil.copy2(str(src), str(dst))

                # Also transfer paired RAW / Live companion in same source folder
                for cand in src.parent.iterdir():
                    if cand == src or not cand.is_file():
                        continue
                    if cand.stem.lower() == src.stem.lower() and cand.suffix.lower() in (RAW_EXTS | LIVE_VIDEO_EXTS):
                        comp_dst = dest_dir / f"{dst.stem}{cand.suffix}"
                        if not comp_dst.exists():
                            if clean_mode == "move":
                                shutil.move(str(cand), str(comp_dst))
                            else:
                                shutil.copy2(str(cand), str(comp_dst))
                            if clean_mode == "move":
                                with self._lock, self._connect() as conn:
                                    conn.execute(
                                        "UPDATE photos SET file_path = ?, file_dir = ?, library_id = COALESCE(?, library_id), updated_at = ? WHERE file_path = ?",
                                        (str(comp_dst), str(dest_dir), target_lib_id, now, str(cand)),
                                    )

                if clean_mode == "move":
                    with self._lock, self._connect() as conn:
                        conn.execute(
                            "UPDATE photos SET file_path = ?, file_dir = ?, library_id = COALESCE(?, library_id), updated_at = ? WHERE photo_id = ?",
                            (str(dst), str(dest_dir), target_lib_id, now, r["photo_id"]),
                        )
                transferred += 1
            except Exception as exc:
                errors.append(f"{src.name}: {exc}")

        if clean_mode == "copy" and target_lib_id and transferred > 0:
            self.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)

        return {
            "mode": clean_mode,
            "target_dir": str(dest_dir),
            "target_library_id": target_lib_id,
            "transferred": transferred,
            "total": total,
            "errors": errors,
        }

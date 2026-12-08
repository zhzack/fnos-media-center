"""统一 schema 入口：表归属登记 + 版本记录。

此前四份 `_init_db`（`store` / `movies` / `nodes` / `tasks_mgr`）各自 `CREATE TABLE`，
带来三个具体问题：

1. **没有所有者**。谁都能建别人的表，改一张表要 grep 全仓才知道有几个写入方；
   `store.py` 里直接 `SELECT ... FROM movie_libraries` 就是这么长出来的。
2. **没有登记点**。新增表不需要任何人同意，CI 也无法发现"建了表但没说属于谁"。
3. **没有版本**。升级只能靠 `ALTER` 前 `PRAGMA table_info` 试探，回滚时不知道
   当前库是哪个版本。

本模块只做三件事：把 DDL 按域收进来、按域记录版本、给静态检查提供登记表。
**表结构一个字段都没动**——这是纯搬家，逐列由 `tests/test_schema_registry.py`
的黄金快照 `tests/fixtures/album_schema_v1.json` 校验。

约定：
- 一个域只能建自己 `DOMAIN_TABLES` 里声明的表；
- 跨域读数据走对方的方法，不读对方表（见 `AGENTS.md`）；
- 新增表必须先登记 `DOMAIN_TABLES`，否则 `scripts/check_schema_registry.py` 报错。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime, timezone

from .migrations_ddl import (
    ALBUM_DDL,
    CORE_DDL,
    DDL,
    MOVIES_DDL,
    NODES_DDL,
    TASKS_DDL,
)

# 全局 schema 版本。每次改动 DDL 或 post 钩子都要 +1，并说明升级方式。
# v2: 影视域新增 scrape_cache、scrape_history、download_races。
# v3: 影视域新增 bangumi_feeds、bangumi_rules、bangumi_items（原生 AutoBangumi 自动追番与重命名归档）。
# v4: 任务域 app_tasks 新增阶段归因与幂等/重试列（stage/error_code/attempts/max_attempts/idempotency_key）。
# v5: 影视域新增 cinema_search_history、cinema_watchlist、cinema_actor_cache（JSON → SQLite 双读迁移）。
SCHEMA_VERSION = 5

# 域 → 拥有的表。CI 用它判断"新表有没有主"，运行时用它做归属断言。
DOMAIN_TABLES: dict[str, tuple[str, ...]] = {
    "core": ("schema_version",),
    "album": (
        "meta",
        "libraries",
        "albums",
        "photos",
        "album_photos",
        "artifacts",
        "ro_pending_deletes",
        "mounts",
    ),
    "movies": (
        "movie_libraries",
        "movies",
        "watch_history",
        "playlist_items",
        "scrape_cache",
        "scrape_history",
        "download_races",
        "bangumi_feeds",
        "bangumi_rules",
        "bangumi_items",
        "cinema_search_history",
        "cinema_watchlist",
        "cinema_actor_cache",
    ),
    "nodes": ("compute_nodes", "node_tokens"),
    "tasks": ("app_tasks",),
}

_TABLE_OWNER: dict[str, str] = {
    table: domain for domain, tables in DOMAIN_TABLES.items() for table in tables
}


def owner_of(table: str) -> str | None:
    """某张表属于哪个域；未登记返回 None（静态检查与排障用）。"""
    return _TABLE_OWNER.get(table)


# DDL 常量已拆分至 `spatial_album/migrations_ddl.py` 并在此重导出。


# ---------------------------------------------------------------- 存量库补齐

def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def _add_missing(conn: sqlite3.Connection, table: str, wanted: list[tuple[str, str]]) -> None:
    existing = _columns(conn, table)
    for name, definition in wanted:
        if name not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def _post_album(conn: sqlite3.Connection) -> None:
    """相册域的列补齐。

    这些列不在初始 DDL 里，是历史增量的结果；保留"先建表后加列"的顺序，
    是为了让存量库（已有 photos 表但没有新列）与新建库走出同一个状态。
    """
    if "source_kind" not in _columns(conn, "libraries"):
        conn.execute("ALTER TABLE libraries ADD COLUMN source_kind TEXT NOT NULL DEFAULT 'album'")
        conn.execute(
            "UPDATE libraries SET source_kind = 'phone' "
            "WHERE LOWER(root_path) LIKE '%phone%' OR LOWER(label) LIKE '%手机%'"
        )
        conn.execute(
            "UPDATE libraries SET source_kind = 'camera' "
            "WHERE (LOWER(root_path) LIKE '%photo%' AND source_kind = 'album') OR LOWER(label) LIKE '%相机%'"
        )
    _add_missing(
        conn,
        "photos",
        [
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
        ],
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_alb_photos_city ON photos(trashed, has_paired_primary, city)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_alb_photos_size_hash ON photos(trashed, file_size, content_hash)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_alb_photos_stem ON photos(trashed, stem)")


def _post_movies(conn: sqlite3.Connection) -> None:
    _add_missing(
        conn,
        "movies",
        [
            ("category_override", "TEXT NOT NULL DEFAULT ''"),
            ("liked", "INTEGER NOT NULL DEFAULT 0"),
            ("user_rating", "REAL NOT NULL DEFAULT 0"),
            ("country", "TEXT NOT NULL DEFAULT ''"),
            ("resolution_tier", "TEXT NOT NULL DEFAULT ''"),
            ("dynamic_range", "TEXT NOT NULL DEFAULT ''"),
            ("audio_spec", "TEXT NOT NULL DEFAULT ''"),
            ("seasons_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("collection_name", "TEXT NOT NULL DEFAULT ''"),
        ],
    )


def _post_tasks(conn: sqlite3.Connection) -> None:
    _add_missing(
        conn,
        "app_tasks",
        [
            ("stage", "TEXT NOT NULL DEFAULT ''"),
            ("error_code", "TEXT NOT NULL DEFAULT ''"),
            ("attempts", "INTEGER NOT NULL DEFAULT 1"),
            ("max_attempts", "INTEGER NOT NULL DEFAULT 1"),
            ("idempotency_key", "TEXT NOT NULL DEFAULT ''"),
        ],
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_idem ON app_tasks(idempotency_key, status)")


POST: dict[str, Callable[[sqlite3.Connection], None]] = {
    "album": _post_album,
    "movies": _post_movies,
    "tasks": _post_tasks,
}


# ---------------------------------------------------------------- 对外接口

def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _record(conn: sqlite3.Connection, domain: str, version: int) -> None:
    conn.execute(
        "INSERT INTO schema_version (domain, version, applied_at) VALUES (?, ?, ?) "
        "ON CONFLICT(domain) DO UPDATE SET version = excluded.version, applied_at = excluded.applied_at",
        (domain, version, _utc_now()),
    )


def has_version_table(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'"
    ).fetchone()
    return row is not None


def current_version(conn: sqlite3.Connection, domain: str) -> int:
    """返回某域已应用的版本；库或行不存在时返回 0（= 从未迁移）。"""
    if not has_version_table(conn):
        return 0
    row = conn.execute("SELECT version FROM schema_version WHERE domain = ?", (domain,)).fetchone()
    return int(row[0]) if row else 0


def apply(conn: sqlite3.Connection, domain: str) -> int:
    """把某域的 DDL 与补齐逻辑应用到 `conn`，并记录版本。

    幂等：DDL 全是 `IF NOT EXISTS`，补齐逻辑先查 `PRAGMA table_info`。
    只建本域的表，不碰别的域——这是"每张表有主"的运行时保证。
    """
    if domain not in DDL:
        raise KeyError(f"未知的 schema 域：{domain}（可选：{', '.join(sorted(DDL))}）")
    conn.executescript(CORE_DDL)
    _record(conn, "core", SCHEMA_VERSION)
    conn.executescript(DDL[domain])
    hook = POST.get(domain)
    if hook is not None:
        hook(conn)
    _record(conn, domain, SCHEMA_VERSION)
    return SCHEMA_VERSION


def apply_all(conn: sqlite3.Connection) -> dict[str, int]:
    """按 `DOMAIN_TABLES` 顺序应用全部域，返回 {域: 版本}。"""
    return {domain: apply(conn, domain) for domain in DOMAIN_TABLES}

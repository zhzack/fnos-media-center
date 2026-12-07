"""schema 归属与版本机制的回归测试。

三件事必须钉住：
1. **表结构没变**——DDL 从四份 `_init_db` 搬到 `migrations.py` 是纯搬家，
   逐列对比黄金快照 `tests/fixtures/album_schema_v1.json`；
2. **每张表有主**——源码里出现的 `CREATE TABLE` 必须登记，登记了就必须真建；
3. **迁移可重复执行**——`apply` 跑两次结果一样，存量库能被补齐到同一状态。
"""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
GOLDEN = Path(__file__).resolve().parent / "fixtures" / "album_schema_v1.json"

if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album import migrations  # noqa: E402
from spatial_album.movies import MovieStore  # noqa: E402
from spatial_album.nodes import NodeManager  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402
from spatial_album.tasks_mgr import TaskManager  # noqa: E402

INFRA_TABLES = {"schema_version"}


def _load_golden() -> dict[str, object]:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def _structure(conn: sqlite3.Connection) -> dict[str, dict[str, object]]:
    """把库里所有业务表的结构导出成可比对的字典（与黄金快照同格式）。"""
    conn.row_factory = sqlite3.Row
    tables = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    out: dict[str, dict[str, object]] = {}
    for table in tables:
        if table in INFRA_TABLES:
            continue
        columns = [
            {
                "name": r["name"],
                "type": (r["type"] or "").upper(),
                "notnull": int(r["notnull"]),
                "default": r["dflt_value"],
                "pk": int(r["pk"]),
            }
            for r in conn.execute(f"PRAGMA table_info({table})")
        ]
        indexes = [
            {
                "name": r["name"],
                "unique": int(r["unique"]),
                "columns": [c["name"] for c in conn.execute(f"PRAGMA index_info({r['name']})")],
            }
            for r in conn.execute(f"PRAGMA index_list({table})")
        ]
        indexes.sort(key=lambda x: x["name"])
        fks = [
            {"from": r["from"], "table": r["table"], "to": r["to"], "on_delete": r["on_delete"]}
            for r in conn.execute(f"PRAGMA foreign_key_list({table})")
        ]
        fks.sort(key=lambda x: (x["from"], x["table"]))
        out[table] = {"columns": columns, "indexes": indexes, "foreign_keys": fks}
    return out


def _build_production_db(tmp_path: Path) -> Path:
    """按真实装配顺序建库：四个 Store 共用同一个 album_app.db。"""
    lib = tmp_path / "lib"
    lib.mkdir()
    store = AlbumStore(
        tmp_path / "data",
        default_roots=[{"library_id": "main", "label": "测试图库", "root_path": str(lib)}],
    )
    MovieStore(store.db_path, store.thumbs_dir)
    NodeManager(store.db_path)
    TaskManager(store.db_path)
    return store.db_path


def test_table_structure_matches_golden_snapshot(tmp_path: Path) -> None:
    db_path = _build_production_db(tmp_path)
    with sqlite3.connect(db_path) as conn:
        actual = _structure(conn)

    golden = _load_golden()
    assert set(actual) == set(golden), "表清单发生变化，请确认后更新黄金快照与 DOMAIN_TABLES"
    for table in sorted(golden):
        assert actual[table]["columns"] == golden[table]["columns"], f"{table} 列定义变了"
        assert actual[table]["indexes"] == golden[table]["indexes"], f"{table} 索引变了"
        assert actual[table]["foreign_keys"] == golden[table]["foreign_keys"], f"{table} 外键变了"


def test_every_registered_table_exists_and_vice_versa(tmp_path: Path) -> None:
    db_path = _build_production_db(tmp_path)
    with sqlite3.connect(db_path) as conn:
        actual = set(_structure(conn))
    registered = {t for tables in migrations.DOMAIN_TABLES.values() for t in tables} - INFRA_TABLES
    assert actual == registered


def test_schema_version_recorded_per_domain(tmp_path: Path) -> None:
    db_path = _build_production_db(tmp_path)
    with sqlite3.connect(db_path) as conn:
        rows = dict(conn.execute("SELECT domain, version FROM schema_version").fetchall())
        # 恢复演练用同一段查询确认"这份备份是哪个版本"（docs/15 §7）
        for domain in migrations.DOMAIN_TABLES:
            assert migrations.current_version(conn, domain) == migrations.SCHEMA_VERSION
    assert rows == {domain: migrations.SCHEMA_VERSION for domain in migrations.DOMAIN_TABLES}


def test_current_version_of_unknown_domain_is_zero(tmp_path: Path) -> None:
    with sqlite3.connect(tmp_path / "empty.db") as conn:
        assert migrations.current_version(conn, "album") == 0
        assert migrations.current_version(conn, "nope") == 0


def test_apply_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "again.db"
    with sqlite3.connect(db_path) as conn:
        first = migrations.apply_all(conn)
        before = _structure(conn)
        second = migrations.apply_all(conn)
        after = _structure(conn)
    assert first == second
    assert before == after


def test_domain_only_creates_its_own_tables(tmp_path: Path) -> None:
    """只应用影视域时，相册/节点/任务的表不该出现——这是"每张表有主"的运行时保证。"""
    db_path = tmp_path / "movies_only.db"
    with sqlite3.connect(db_path) as conn:
        migrations.apply(conn, "movies")
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            )
        }
    assert tables == set(migrations.DOMAIN_TABLES["movies"]) | INFRA_TABLES


def test_unknown_domain_rejected(tmp_path: Path) -> None:
    with sqlite3.connect(tmp_path / "x.db") as conn:
        with pytest.raises(KeyError):
            migrations.apply(conn, "nope")


def test_legacy_database_is_upgraded_in_place(tmp_path: Path) -> None:
    """老库只有初始 DDL 的列，缺 source_kind 与 13 个 photos 列；apply 后补齐。"""
    db_path = tmp_path / "legacy.db"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE libraries (
                library_id TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                root_path TEXT UNIQUE NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );
            CREATE TABLE photos (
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
                trashed_at TEXT,
                updated_at TEXT NOT NULL
            );
            INSERT INTO libraries VALUES ('lib_phone', '手机相册', '/vol1/phone', 1, '2026-01-01T00:00:00+00:00');
            INSERT INTO libraries VALUES ('lib_cam', '相机', '/vol1/gallery', 1, '2026-01-01T00:00:00+00:00');
            INSERT INTO libraries VALUES ('lib_plain', '图库', '/vol1/gallery2', 1, '2026-01-01T00:00:00+00:00');
            """
        )
        migrations.apply(conn, "album")
        lib_cols = {r[1] for r in conn.execute("PRAGMA table_info(libraries)")}
        photo_cols = {r[1] for r in conn.execute("PRAGMA table_info(photos)")}
        kinds = dict(conn.execute("SELECT library_id, source_kind FROM libraries").fetchall())

    assert "source_kind" in lib_cols
    for col in ("has_live_photo", "camera_make", "geo_text", "latitude", "longitude", "duration_sec"):
        assert col in photo_cols, f"缺少补齐列 {col}"
    # 三条分支都要覆盖：路径含 phone → phone；标签含「相机」→ camera；其余 → album
    assert kinds == {"lib_phone": "phone", "lib_cam": "camera", "lib_plain": "album"}


def test_legacy_app_tasks_upgraded_in_place(tmp_path: Path) -> None:
    """v3 老库只有初始 app_tasks 列；apply('tasks') 后应原地补齐 5 列与 idx_tasks_idem。"""
    db_path = tmp_path / "legacy_tasks.db"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE app_tasks (
                task_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'running',
                progress_pct REAL NOT NULL DEFAULT 0,
                current_step TEXT NOT NULL DEFAULT '',
                processed INTEGER NOT NULL DEFAULT 0,
                total INTEGER NOT NULL DEFAULT 0,
                result_json TEXT NOT NULL DEFAULT '{}',
                logs_json TEXT NOT NULL DEFAULT '[]',
                error_msg TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                finished_at TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX idx_tasks_created ON app_tasks(created_at DESC);
            """
        )
        migrations.apply(conn, "tasks")
        cols = {r[1] for r in conn.execute("PRAGMA table_info(app_tasks)")}
        idxs = {r[1] for r in conn.execute("PRAGMA index_list(app_tasks)")}

    for col in ("stage", "error_code", "attempts", "max_attempts", "idempotency_key"):
        assert col in cols, f"app_tasks 缺少补齐列 {col}"
    assert "idx_tasks_idem" in idxs


def test_static_registry_check_passes() -> None:
    """CI 用的静态检查在测试里也跑一遍，避免只有 CI 才发现。"""
    import importlib.util

    script = REPO_ROOT / "scripts" / "check_schema_registry.py"
    spec = importlib.util.spec_from_file_location("check_schema_registry", script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.check() == []

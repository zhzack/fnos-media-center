"""M5 tests: SQLite v5 schema upgrade and idempotent JSON -> SQLite dual-read migration."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album import migrations  # noqa: E402
from spatial_album.movies import MovieStore  # noqa: E402


def _make_store(tmp_path: Path) -> MovieStore:
    data_dir = tmp_path / "data"
    thumbs_dir = tmp_path / "thumbs"
    data_dir.mkdir(parents=True, exist_ok=True)
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    return MovieStore(data_dir / "album_app.db", thumbs_dir)


def test_search_history_dual_read_crud_cap_and_clear_idempotency(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    legacy_payload = [
        {
            "id": "sh_1",
            "query": "奥本海默",
            "search_type": "movie",
            "result_count": 2,
            "meta": {"source": "tmdb"},
            "results": [{"title": "Oppenheimer"}],
            "searched_at": "2026-12-01T10:00:00+00:00",
        },
        {
            "id": "sh_jav",
            "query": "SSIS-001",
            "search_type": "jav",
            "result_count": 1,
            "meta": {},
            "results": [{"title": "SSIS-001"}],
            "searched_at": "2026-12-01T09:00:00+00:00",
        },
    ]
    legacy_raw = json.dumps(legacy_payload, ensure_ascii=False, indent=2)
    store.search_history_file.write_text(legacy_raw, encoding="utf-8")

    # 1. Dual-read imports legacy JSON once into SQLite and keeps order + exclude_jav filtering.
    all_items = store.list_search_history()
    assert [x["id"] for x in all_items] == ["sh_1", "sh_jav"]
    assert all_items[0]["meta"] == {"source": "tmdb"}
    assert [x["id"] for x in store.list_search_history(exclude_jav=True)] == ["sh_1"]

    # 2. Recording a matching (search_type, query) updates in place without touching legacy JSON.
    updated = store.record_search_history(
        {
            "query": "奥本海默",
            "search_type": "movie",
            "result_count": 5,
            "results": [{"title": f"R{i}"} for i in range(20)],
            "searched_at": "2026-12-02T10:00:00+00:00",
        }
    )
    assert len(updated) == 2
    assert updated[0]["result_count"] == 5
    assert len(updated[0]["results"]) == 15
    assert store.search_history_file.read_text(encoding="utf-8") == legacy_raw

    # 3. Single item deletion + 30-item cap enforcement.
    after_del = store.delete_search_history("sh_jav")
    assert len(after_del) == 1
    for i in range(35):
        store.record_search_history({"query": f"Film {i:02d}", "search_type": "movie"})
    assert len(store.list_search_history()) == 30

    # 4. Clearing history does NOT re-import legacy JSON on subsequent reads.
    assert store.delete_search_history("") == []
    assert store.list_search_history() == []
    assert store.search_history_file.is_file()


def test_watchlist_dual_read_crud_and_clear_idempotency(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    legacy_items = [
        {
            "id": "tmdb_movie_100",
            "tmdb_id": 100,
            "media_type": "movie",
            "title": "沙丘2",
            "original_title": "Dune: Part Two",
            "year": "2024",
            "rating": 8.4,
            "poster_url": "https://img/1.jpg",
            "overview": "sci-fi",
            "added_at": "2026-12-01T12:00:00+00:00",
        },
        {
            "id": "jav_200",
            "tmdb_id": 0,
            "media_type": "jav",
            "title": "Demo JAV",
            "year": "2025",
            "rating": 0.0,
            "added_at": "2026-12-01T11:00:00+00:00",
        },
    ]
    store.watchlist_file.write_text(json.dumps(legacy_items, ensure_ascii=False), encoding="utf-8")

    items = store.list_watchlist()
    assert [x["id"] for x in items] == ["tmdb_movie_100", "jav_200"]
    assert [x["id"] for x in store.list_watchlist(exclude_jav=True)] == ["tmdb_movie_100"]

    added = store.add_watchlist_item(
        {
            "tmdb_id": 100,
            "media_type": "movie",
            "title": "沙丘2（重映）",
            "year": "2024",
            "rating": 8.6,
        }
    )
    assert added["id"] == "tmdb_movie_100"
    assert store.list_watchlist()[0]["title"] == "沙丘2（重映）"

    store.remove_watchlist_item("tmdb_movie_100")
    remaining = store.remove_watchlist_item("jav_200")
    assert remaining == []
    assert store.list_watchlist() == []


def test_actors_cache_dual_read_save_and_clear_idempotency(tmp_path: Path) -> None:
    store = _make_store(tmp_path)
    legacy_cache = {
        "Christopher Nolan": {"fetched": True, "person_id": 525, "biography": "Director"},
        "Cillian Murphy": {"fetched": True, "person_id": 2037, "biography": "Actor"},
    }
    store.actors_cache_file.write_text(json.dumps(legacy_cache, ensure_ascii=False), encoding="utf-8")

    loaded = store._load_actors_cache()
    assert loaded == legacy_cache

    loaded["Christopher Nolan"] = {**loaded["Christopher Nolan"], "birthday": "1970-07-30"}
    del loaded["Cillian Murphy"]
    store._save_actors_cache(loaded)

    reloaded = store._load_actors_cache()
    assert list(reloaded.keys()) == ["Christopher Nolan"]
    assert reloaded["Christopher Nolan"]["birthday"] == "1970-07-30"

    store._save_actors_cache({})
    assert store._load_actors_cache() == {}
    assert store.actors_cache_file.is_file()


def test_v4_movies_database_upgrades_in_place_to_v5(tmp_path: Path) -> None:
    db_path = tmp_path / "v4_movies.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE schema_version (
                domain TEXT PRIMARY KEY,
                version INTEGER NOT NULL,
                applied_at TEXT NOT NULL
            );
            CREATE TABLE movie_libraries (
                library_id TEXT PRIMARY KEY,
                label TEXT NOT NULL,
                root_path TEXT UNIQUE NOT NULL,
                category TEXT NOT NULL DEFAULT 'movie',
                created_at TEXT NOT NULL
            );
            CREATE TABLE movies (
                movie_id INTEGER PRIMARY KEY AUTOINCREMENT,
                library_id TEXT NOT NULL,
                folder_path TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                original_title TEXT NOT NULL DEFAULT '',
                year TEXT NOT NULL DEFAULT '',
                rating REAL NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );
            INSERT INTO schema_version VALUES ('movies', 4, '2026-12-06T00:00:00+00:00');
            INSERT INTO movie_libraries VALUES ('mov_1', 'Movies', '/vol00/movies', 'movie', '2026-12-06T00:00:00+00:00');
            INSERT INTO movies (library_id, folder_path, title, updated_at)
            VALUES ('mov_1', '/vol00/movies/Test', 'Test Film', '2026-12-06T00:00:00+00:00');
            """
        )
        ver = migrations.apply(conn, "movies")
        assert ver == 5
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        for tbl in ("cinema_search_history", "cinema_watchlist", "cinema_actor_cache"):
            assert tbl in tables
        row = conn.execute("SELECT title FROM movies WHERE library_id = 'mov_1'").fetchone()
        assert row and row[0] == "Test Film"
    finally:
        conn.close()

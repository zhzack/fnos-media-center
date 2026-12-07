"""Tests for one-click hide_jav privacy mode (8810 & 8090) and new 8090 Media Hub features."""

from __future__ import annotations

import importlib
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
HUB_DIR = REPO_ROOT / "services" / "media-organizer"

if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album import scraper_and_subs  # noqa: E402
from spatial_album.app import create_album_app  # noqa: E402
from spatial_album.movies import MovieStore  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402


def _setup_album_with_jav_and_movie(tmp_path: Path):
    movie_dir = tmp_path / "movies"
    (movie_dir / "Inception").mkdir(parents=True)
    (movie_dir / "Inception" / "Inception.mp4").write_bytes(b"\x00" * 64)

    jav_dir = tmp_path / "jav"
    (jav_dir / "SSIS-001").mkdir(parents=True)
    (jav_dir / "SSIS-001" / "SSIS-001.mp4").write_bytes(b"\x00" * 64)

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("Movies", str(movie_dir), "movie")
    mstore.add_library("JAV", str(jav_dir), "jav")
    mstore.rescan()

    rows = mstore.list_movies(limit=50)["movies"]
    by_title = {m["title"]: m for m in rows}
    mstore.save_watch_progress(
        by_title["SSIS-001"]["movie_id"],
        video_path=by_title["SSIS-001"]["videos"][0]["path"],
        position_sec=120,
        duration_sec=1200,
    )
    mstore.save_watch_progress(
        by_title["Inception"]["movie_id"],
        video_path=by_title["Inception"]["videos"][0]["path"],
        position_sec=120,
        duration_sec=1200,
    )
    mstore.add_playlist_item(media_kind="movie", media_id=by_title["SSIS-001"]["movie_id"], title="SSIS-001")
    mstore.add_playlist_item(media_kind="movie", media_id=by_title["Inception"]["movie_id"], title="Inception")
    return app, by_title


def test_album_hide_jav_filters_libraries_movies_playlist_and_details(tmp_path: Path):
    app, by_title = _setup_album_with_jav_and_movie(tmp_path)
    jav_id = by_title["SSIS-001"]["movie_id"]
    mov_id = by_title["Inception"]["movie_id"]

    with TestClient(app) as client:
        # Initially visible
        assert client.get("/api/v1/settings").json()["settings"]["hide_jav"] is False
        assert len(client.get("/api/v1/movies/libraries").json()["libraries"]) == 2
        assert client.get("/api/v1/movies").json()["total"] == 2
        assert len(client.get("/api/v1/movies").json()["continue_watching"]) == 2
        assert len(client.get("/api/v1/playlist").json()["items"]) == 2

        # Enable hide_jav
        res = client.put("/api/v1/settings", json={"hide_jav": True})
        assert res.status_code == 200
        assert res.json()["settings"]["hide_jav"] is True

        libs = client.get("/api/v1/movies/libraries").json()["libraries"]
        assert [l["category"] for l in libs] == ["movie"]

        list_res = client.get("/api/v1/movies").json()
        assert list_res["total"] == 1
        assert [m["title"] for m in list_res["movies"]] == ["Inception"]
        assert [m["title"] for m in list_res["continue_watching"]] == ["Inception"]
        assert client.get("/api/v1/movies", params={"category": "jav"}).json()["total"] == 0

        pl_res = client.get("/api/v1/playlist").json()["items"]
        assert [x["title"] for x in pl_res] == ["Inception"]

        assert client.get(f"/api/v1/movies/{jav_id}").status_code == 404
        assert client.get(f"/api/v1/movies/{jav_id}/poster").status_code == 404
        assert client.get(f"/api/v1/movies/{mov_id}").status_code == 200
        assert client.post(f"/api/v1/movies/{jav_id}/organize-jav").status_code == 403
        assert client.post("/api/v1/movies/organize-jav-batch", json={}).status_code == 403

        # Restore when toggled back off
        client.put("/api/v1/settings", json={"hide_jav": False})
        assert len(client.get("/api/v1/movies/libraries").json()["libraries"]) == 2
        assert client.get("/api/v1/movies").json()["total"] == 2
        assert len(client.get("/api/v1/playlist").json()["items"]) == 2


def test_scraper_skips_jav_sources_when_hide_jav_enabled(monkeypatch):
    called = []
    monkeypatch.setattr(scraper_and_subs, "_search_jav_candidate", lambda *a, **kw: called.append("jav") or [{"source": "dmm"}])
    monkeypatch.setattr(scraper_and_subs, "_search_javinfo", lambda *a, **kw: called.append("javinfo") or [{"source": "javinfo"}])
    monkeypatch.setattr(scraper_and_subs, "_search_tmdb", lambda *a, **kw: [])
    monkeypatch.setattr(scraper_and_subs, "_search_bangumi", lambda *a, **kw: [])
    monkeypatch.setattr(scraper_and_subs, "_search_tvmaze", lambda *a, **kw: [])
    monkeypatch.setattr(scraper_and_subs, "_search_douban", lambda *a, **kw: [])
    monkeypatch.setattr(scraper_and_subs, "_search_itunes", lambda *a, **kw: [])

    cfg_hidden = scraper_and_subs.ScraperConfig(hide_jav=True)
    assert scraper_and_subs.search_network_candidates("SSIS-001", source="jav", config=cfg_hidden) == []
    assert scraper_and_subs.search_network_candidates("SSIS-001", source="javinfo", config=cfg_hidden) == []
    assert scraper_and_subs.search_network_candidates("SSIS-001", source="auto", media_hint="jav", config=cfg_hidden) == []
    assert called == []


def _get_hub_client(monkeypatch):
    pytest.importorskip("requests")
    if str(HUB_DIR) not in sys.path:
        sys.path.insert(0, str(HUB_DIR))
    aria2_service = importlib.import_module("aria2_service")
    h = importlib.import_module("web_handlers")
    web_api = importlib.import_module("web_api")
    monkeypatch.setattr(aria2_service.Aria2Manager, "ensure_daemon", staticmethod(lambda: True))
    return TestClient(web_api.create_app()), h, aria2_service


def test_hub_compare_scan_and_delete_plus_clean_junk(tmp_path: Path, monkeypatch):
    client, h, _ = _get_hub_client(monkeypatch)
    monkeypatch.setattr(h, "_is_hide_jav", lambda: False)

    disk_a = tmp_path / "disk_a"
    disk_b = tmp_path / "disk_b"
    sub_b = disk_b / "SSIS-001"
    disk_a.mkdir()
    sub_b.mkdir(parents=True)

    big_file = disk_a / "SSIS-001.mp4"
    small_file = sub_b / "SSIS-001.mp4"
    sub_file = sub_b / "SSIS-001.srt"
    junk_file = sub_b / "._SSIS-001.mp4"
    big_file.write_bytes(b"A" * 4096)
    small_file.write_bytes(b"B" * 512)
    sub_file.write_text("1\n00:00:00,000 --> 00:00:01,000\nhi\n", encoding="utf-8")
    junk_file.write_bytes(b"macjunk")

    # Junk scan dry_run -> clean
    dry = client.post("/api/clean_junk", json={"dir": str(disk_b), "dry_run": True}).json()
    assert dry["success"] is True
    assert dry["junk_count"] == 1
    assert junk_file.exists()

    cleaned = client.post("/api/clean_junk", json={"dir": str(disk_b), "dry_run": False}).json()
    assert cleaned["junk_count"] == 1
    assert not junk_file.exists()

    # Compare scan across A and B
    scan = client.post("/api/compare_videos/scan", json={"dirs": [str(disk_a), str(disk_b)]}).json()
    assert scan["success"] is True
    assert scan["group_count"] == 1
    grp = scan["duplicate_groups"][0]
    assert grp["items"][0]["path"] == str(big_file.resolve())
    assert grp["items"][0]["recommended_keep"] is True
    assert grp["items"][1]["path"] == str(small_file.resolve())
    assert grp["items"][1]["recommended_keep"] is False

    # Reject outside-root delete + allow inside-root delete
    outside = tmp_path / "outside.mp4"
    outside.write_bytes(b"x" * 10)
    res_del = client.post(
        "/api/compare_videos/delete",
        json={"paths": [str(outside), str(small_file)], "roots": [str(disk_a), str(disk_b)]},
    ).json()
    assert res_del["success"] is True
    assert res_del["deleted_count"] == 1
    assert outside.exists()
    assert not small_file.exists()
    assert not sub_file.exists()
    assert not sub_b.exists()


def test_hub_verify_trackers_qb_push_and_hide_jav(tmp_path: Path, monkeypatch):
    client, h, _ = _get_hub_client(monkeypatch)
    monkeypatch.setattr(h, "_is_hide_jav", lambda: True)

    # hide_jav blocks JAV search / parse_codes / organize jav / cron jav / history javs
    assert client.post("/api/search", json={"query": "SSIS-123", "type": "jav"}).json()["success"] is False
    assert client.post("/api/parse_codes", json={"text": "SSIS-123"}).json()["success"] is False
    assert client.post("/api/organize_and_scrape", json={"dir": str(tmp_path), "category": "jav"}).json()["success"] is False
    assert client.post("/api/cron_organize", json={"mode": "jav"}).json()["success"] is False

    # Turn off hide_jav and verify verify_trackers & qb_push
    monkeypatch.setattr(h, "_is_hide_jav", lambda: False)
    fake_magnet_mod = types.ModuleType("magnet_downloader")
    fake_magnet_mod.TrackerVerifier = types.SimpleNamespace(
        scrape_hash=lambda ih, **kw: (15, 100, 3) if ih == "abc" else None
    )
    qb_calls = []
    fake_magnet_mod.Downloader = types.SimpleNamespace(
        push_to_qbittorrent=lambda mags, **kw: qb_calls.append((mags, kw)) or True
    )
    monkeypatch.setitem(sys.modules, "magnet_downloader", fake_magnet_mod)

    vt = client.post("/api/verify_trackers", json={"hashes": ["abc", "def"]}).json()
    assert vt["success"] is True
    assert vt["stats"]["abc"]["seeders"] == 15
    assert vt["stats"]["def"] is None

    qb = client.post("/api/qb_push", json={"magnets": ["magnet:?xt=urn:btih:abc"], "category": "Movie"}).json()
    assert qb["success"] is True
    assert qb["count"] == 1
    assert qb_calls[0][0] == ["magnet:?xt=urn:btih:abc"]

    qb_tasks = client.get("/api/qb_tasks").json()
    assert qb_tasks["success"] is True
    assert isinstance(qb_tasks["tasks"], list)

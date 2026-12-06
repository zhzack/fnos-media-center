"""Tests for spatial_album structured logging and removal of album->hub reverse proxy."""

from __future__ import annotations

import importlib.util
import logging
import sys
import time
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
HUB_APP_PY = REPO_ROOT / "apps" / "hub" / "app" / "server" / "app.py"

if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album import scraper_and_subs  # noqa: E402
from spatial_album.app import configure_logging, create_album_app  # noqa: E402
from spatial_album.movies import MovieStore  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402
from spatial_album.tasks_mgr import TaskManager  # noqa: E402


def _load_hub_module():
    spec = importlib.util.spec_from_file_location("fnos_hub_app_test", HUB_APP_PY)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_configure_logging_is_idempotent(tmp_path: Path):
    store = AlbumStore(tmp_path / "data")
    create_album_app(store, auto_scan_on_startup=False)
    create_album_app(store, auto_scan_on_startup=False)
    pkg_logger = logging.getLogger("spatial_album")
    attached = [h for h in pkg_logger.handlers if getattr(h, "_spatial_album_handler", False)]
    assert len(attached) == 1
    assert configure_logging() is pkg_logger


def test_logging_emitted_for_scan_scrape_and_tasks(tmp_path: Path, caplog, monkeypatch):
    caplog.set_level(logging.INFO)

    photo_dir = tmp_path / "photos"
    photo_dir.mkdir()
    Image.new("RGB", (64, 64), (10, 20, 30)).save(photo_dir / "IMG_1.jpg", format="JPEG")

    movie_dir = tmp_path / "movies"
    (movie_dir / "SampleMovie").mkdir(parents=True)
    (movie_dir / "SampleMovie" / "SampleMovie.mp4").write_bytes(b"\x00" * 64)

    store = AlbumStore(
        tmp_path / "data",
        default_roots=[{"library_id": "p1", "label": "Photos", "root_path": str(photo_dir)}],
    )
    store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)

    mstore = MovieStore(store.db_path, store.thumbs_dir)
    mstore.add_library("Movies", str(movie_dir), "movie")
    mstore.rescan()

    monkeypatch.setattr(scraper_and_subs, "_search_tmdb", lambda *a, **kw: [])
    monkeypatch.setattr(scraper_and_subs, "_search_bangumi", lambda *a, **kw: [])
    monkeypatch.setattr(scraper_and_subs, "_search_tvmaze", lambda *a, **kw: [])
    monkeypatch.setattr(scraper_and_subs, "_search_douban", lambda *a, **kw: [])
    monkeypatch.setattr(scraper_and_subs, "_search_itunes", lambda *a, **kw: [])
    scraper_and_subs.search_network_candidates("Inception", config=scraper_and_subs.ScraperConfig())
    scraper_and_subs.apply_candidate_to_folder(
        movie_dir / "SampleMovie",
        movie_dir / "SampleMovie" / "SampleMovie.mp4",
        {"source": "manual", "title": "Inception", "year": "2010", "poster_url": "", "fanart_url": ""},
        config=scraper_and_subs.ScraperConfig(),
    )

    tmgr = TaskManager(store.db_path)
    t = tmgr.submit("scan", "Log check task", lambda ctx: {"ok": True}, total=1)
    for _ in range(40):
        cur = tmgr.get_task(t["task_id"])
        if cur and cur["status"] != "running":
            break
        time.sleep(0.05)

    logger_names = {rec.name for rec in caplog.records}
    assert "spatial_album.scanner" in logger_names
    assert "spatial_album.movies" in logger_names
    assert "spatial_album.scraper" in logger_names
    assert "spatial_album.tasks" in logger_names


def test_album_has_no_hub_proxy_and_hub_shim_preserves_cross_service_paths(tmp_path: Path):
    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    route_paths = {getattr(r, "path", "") for r in app.routes}
    assert not any(p.startswith("/api/v1/hub") for p in route_paths)

    with TestClient(app) as client:
        resp = client.get("/api/v1/hub/paths")
        assert resp.status_code == 404

    hub_mod = _load_hub_module()
    shim = hub_mod.build_proxy_shim("/p/album")
    assert "!u.startsWith('/p/')" in shim
    assert "!u.startsWith(P+'/')" not in shim

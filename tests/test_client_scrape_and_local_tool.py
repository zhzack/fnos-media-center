"""Tests for browser client-side scraping payload persistence and local mounted-disk CLI tool."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
import sys

from fastapi.testclient import TestClient
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
PKG_DIR = REPO_ROOT / "packages"
SCRIPTS_DIR = REPO_ROOT / "scripts"

for _p in (ALBUM_SERVER_DIR, PKG_DIR, SCRIPTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import local_media_core as lmc  # noqa: E402
import local_media_tool as lmt  # noqa: E402
from spatial_album import scraper_and_subs  # noqa: E402
from spatial_album.app import create_album_app  # noqa: E402
from spatial_album.movies import MovieStore  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402


def _make_jpeg_bytes(color: tuple[int, int, int] = (20, 120, 210), size: tuple[int, int] = (200, 300)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def test_client_scrape_apply_writes_nfo_and_artwork_without_server_network(tmp_path: Path, monkeypatch):
    """When browser sends skip_enrich=True + client_assets, NAS MUST NOT make outbound HTTP requests."""
    movie_dir = tmp_path / "movies"
    item_dir = movie_dir / "Interstellar.2014"
    item_dir.mkdir(parents=True)
    (item_dir / "Interstellar.2014.mkv").write_bytes(b"\x00" * 128)

    def _forbid_network(*args, **kwargs):
        raise AssertionError("Server should not access external network during client-side scrape")

    monkeypatch.setattr(scraper_and_subs, "_enrich_candidate", _forbid_network)
    monkeypatch.setattr(scraper_and_subs, "_http_download", _forbid_network)

    poster_bytes = _make_jpeg_bytes((15, 80, 160), (300, 450))
    fanart_bytes = _make_jpeg_bytes((180, 60, 40), (640, 360))
    season_bytes = _make_jpeg_bytes((40, 160, 80), (200, 300))

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("Movies", str(movie_dir), "movie")
    mstore.rescan()

    with TestClient(app) as client:
        # Settings toggle persists client_scrape_enabled
        s0 = client.get("/api/v1/settings").json()["settings"]
        assert s0["client_scrape_enabled"] is False
        s1 = client.put("/api/v1/settings", json={"client_scrape_enabled": True}).json()["settings"]
        assert s1["client_scrape_enabled"] is True

        rows = client.get("/api/v1/movies").json()["movies"]
        assert len(rows) == 1
        mid = rows[0]["movie_id"]

        payload = {
            "mode": "apply",
            "query": "星际穿越",
            "year": "2014",
            "source": "tmdb",
            "skip_enrich": True,
            "candidate": {
                "source": "tmdb",
                "source_id": 157336,
                "media_type": "movie",
                "title": "星际穿越",
                "original_title": "Interstellar",
                "year": "2014",
                "rating": 8.7,
                "runtime_min": 169,
                "overview": "近未来的地球黄沙遍野，小麦、秋葵等基础农作物相继枯萎。",
                "genres": ["科幻", "冒险"],
                "directors": ["克里斯托弗·诺兰"],
                "actors": ["马修·麦康纳", "安妮·海瑟薇"],
                "country": "美国, 英国",
                "poster_url": "https://image.tmdb.org/t/p/w500/poster.jpg",
                "fanart_url": "https://image.tmdb.org/t/p/original/backdrop.jpg",
                "tmdb_seasons": [
                    {"season": 1, "title": "第 1 季", "year": "2014", "poster_url": "https://image.tmdb.org/t/p/w500/s1.jpg"}
                ],
            },
            "client_assets": {
                "poster_b64": "data:image/jpeg;base64," + base64.b64encode(poster_bytes).decode("ascii"),
                "fanart_b64": base64.b64encode(fanart_bytes).decode("ascii"),
                "season_posters_b64": {"1": base64.b64encode(season_bytes).decode("ascii")},
                "fallback_server_download": False,
            },
        }
        resp = client.post(f"/api/v1/movies/{mid}/scrape", json=payload)
        assert resp.status_code == 200, resp.text
        movie = resp.json()["movie"]
        assert movie["title"] == "星际穿越"
        assert movie["year"] == "2014"
        assert movie["country"] == "美国, 英国"
        assert movie["has_nfo"] is True

        assert (item_dir / "movie.nfo").is_file()
        assert (item_dir / "poster.jpg").read_bytes() == poster_bytes
        assert (item_dir / "fanart.jpg").read_bytes() == fanart_bytes
        assert (item_dir / "season01-poster.jpg").read_bytes() == season_bytes


def test_client_scrape_preserves_existing_poster_when_client_art_empty(tmp_path: Path, monkeypatch):
    """If client fails to download an image (empty b64), existing poster.jpg must not be wiped."""
    folder = tmp_path / "Dune"
    folder.mkdir()
    video = folder / "Dune.mp4"
    video.write_bytes(b"\x00" * 128)
    old_poster = _make_jpeg_bytes((200, 100, 50), (160, 240))
    (folder / "poster.jpg").write_bytes(old_poster)

    monkeypatch.setattr(scraper_and_subs, "_http_download", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("no server dl")))

    meta = scraper_and_subs.apply_candidate_to_folder(
        folder,
        video,
        {
            "source": "tmdb",
            "source_id": 438631,
            "media_type": "movie",
            "title": "沙丘",
            "original_title": "Dune",
            "year": "2021",
            "rating": 8.0,
            "overview": "保罗·厄崔迪的旅程",
            "poster_url": "https://image.tmdb.org/t/p/w500/dune.jpg",
            "fanart_url": "",
        },
        skip_enrich=True,
        client_assets={"poster_b64": "", "fanart_b64": "", "fallback_server_download": False},
    )
    assert meta["title"] == "沙丘"
    assert (folder / "poster.jpg").read_bytes() == old_poster
    assert (folder / "movie.nfo").is_file()


def test_local_media_tool_scan_and_organize_movies_and_jav(tmp_path: Path):
    # 1. Movie root with loose file + junk control file + multi-season series folder
    movie_root = tmp_path / "usb_movies"
    movie_root.mkdir()
    (movie_root / "hhd800.com@Inception.2010.1080p.mkv").write_bytes(b"\x00" * 512)
    (movie_root / "hhd800.com@Inception.2010.1080p.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
    (movie_root / "leftover.aria2").write_bytes(b"ctrl")

    show_dir = movie_root / "Breaking Bad"
    (show_dir / "Season 1").mkdir(parents=True)
    (show_dir / "Season 2").mkdir(parents=True)
    (show_dir / "Season 1" / "S01E01.mkv").write_bytes(b"\x00" * 512)
    (show_dir / "Season 2" / "S02E01.mkv").write_bytes(b"\x00" * 512)

    units = lmt.discover_media_units(movie_root)
    assert len(units) == 2
    by_cat = {u.category: u for u in units}
    assert "movie" in by_cat and by_cat["movie"].is_root_file is True
    assert "series" in by_cat and by_cat["series"].episode_count == 2 and by_cat["series"].season_count == 2

    # Dry-run organize does not modify disk
    dry = lmt.run_organize(movie_root, category="movie", apply=False)
    assert dry["apply"] is False
    assert (movie_root / "hhd800.com@Inception.2010.1080p.mkv").is_file()
    assert (movie_root / "leftover.aria2").is_file()

    # Apply organize moves loose movie + subtitle into dedicated folder and quarantines .aria2
    applied = lmt.run_organize(movie_root, category="movie", apply=True)
    assert applied["report"]["moved"] >= 2
    assert applied["report"]["quarantined"] >= 1
    assert not (movie_root / "leftover.aria2").exists()
    assert (movie_root / "Inception (2010)" / "Inception.2010.1080p.mkv").is_file()
    assert (movie_root / "Inception (2010)" / "hhd800.com@Inception.2010.1080p.srt").is_file()

    # 2. JAV root auto-detection & reconcile into <SERIES>/<CODE>/
    jav_root = tmp_path / "usb_jav"
    jav_root.mkdir()
    (jav_root / "4k2.me@SSIS-001.mp4").write_bytes(b"\x00" * 1024)
    assert lmt.detect_organize_category(jav_root, "auto") == "jav"

    jav_res = lmt.run_organize(jav_root, category="auto", apply=True)
    assert jav_res["category"] == "jav"
    assert (jav_root / "SSIS" / "SSIS-001" / "SSIS-001.mp4").is_file()


def test_local_media_tool_scrape_resume_force_and_report(tmp_path: Path, monkeypatch):
    root = tmp_path / "disk_movies"
    m1 = root / "Spirited Away (2001)"
    m2 = root / "Already Scraped (2020)"
    m1.mkdir(parents=True)
    m2.mkdir(parents=True)
    (m1 / "Spirited Away.mkv").write_bytes(b"\x00" * 512)
    (m2 / "Already Scraped.mkv").write_bytes(b"\x00" * 512)
    (m2 / "movie.nfo").write_text("<movie><title>Already</title></movie>", encoding="utf-8")
    (m2 / "poster.jpg").write_bytes(_make_jpeg_bytes())

    fake_img = _make_jpeg_bytes((30, 140, 220), (300, 450))
    calls: list[str] = []

    def _fake_search(query, **kwargs):
        calls.append(query)
        return [{
            "source": "tmdb",
            "source_id": 129,
            "media_type": "movie",
            "title": "千与千寻" if "Spirited" in query else "已刮削重刷",
            "original_title": query,
            "year": "2001",
            "rating": 8.9,
            "overview": "少女千寻的奇幻冒险",
            "poster_url": "https://example.invalid/poster.jpg",
            "fanart_url": "https://example.invalid/fanart.jpg",
            "match_score": 88.0,
        }]

    def _fake_enrich(cand, **kwargs):
        return {**cand, "directors": ["宫崎骏"], "actors": ["柊瑠美"], "genres": ["动画"]}

    def _fake_dl(url, dst: Path, **kwargs):
        dst.write_bytes(fake_img)
        return True

    monkeypatch.setattr(lmc, "search_network_candidates", _fake_search)
    monkeypatch.setattr(scraper_and_subs, "_enrich_candidate", _fake_enrich)
    monkeypatch.setattr(scraper_and_subs, "_http_download", _fake_dl)

    cfg = lmt.resolve_scraper_config(no_proxy=True, tmdb_key="dummy-key")
    assert cfg.http_proxy == ""
    assert cfg.tmdb_api_key == "dummy-key"

    # Dry-run should not write NFO or poster
    dry_summary = lmt.run_scrape(root, config=cfg, dry_run=True, delay_sec=0, verbose=False)
    assert dry_summary.total_units == 2
    assert dry_summary.skipped == 1
    assert dry_summary.dry_run_matched == 1
    assert not (m1 / "movie.nfo").exists()

    # Real run skips m2 (already has nfo+poster) and writes m1
    calls.clear()
    summary = lmt.run_scrape(root, config=cfg, force=False, delay_sec=0, verbose=False)
    assert summary.skipped == 1
    assert summary.ok == 1
    assert len(calls) == 1
    assert (m1 / "movie.nfo").is_file()
    assert (m1 / "poster.jpg").read_bytes() == fake_img
    assert (m1 / "fanart.jpg").read_bytes() == fake_img

    # Second run without --force skips both
    calls.clear()
    summary2 = lmt.run_scrape(root, config=cfg, force=False, delay_sec=0, verbose=False)
    assert summary2.skipped == 2
    assert summary2.attempted == 0
    assert calls == []

    # CLI entry with --json and --report works cleanly
    report_file = tmp_path / "scrape_report.json"
    rc = lmt.main(["scrape", str(root), "--no-proxy", "--tmdb-key", "k", "--force", "--delay", "0", "--json", "--report", str(report_file)])
    assert rc == 0
    rep = json.loads(report_file.read_text(encoding="utf-8"))
    assert rep["ok"] == 2
    assert rep["failed_count"] == 0

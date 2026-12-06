"""Tests for MIDA-573ch JAV parsing, delete persistence across rescan, multi-fanarts, and multi-category filtering."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
PKG_DIR = REPO_ROOT / "packages"
HUB_DIR = REPO_ROOT / "services" / "media-organizer"

for p in (ALBUM_SERVER_DIR, PKG_DIR, HUB_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from media_core.codes import extract_codes_from_text, parse_jav_code  # noqa: E402
from spatial_album.app import create_album_app  # noqa: E402
from spatial_album.movies import MovieStore  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402


def test_parse_jav_code_supports_mida_573ch_and_cjk_suffixes():
    assert parse_jav_code("MIDA-573ch") == ("MIDA", "MIDA-573")
    assert parse_jav_code("4k2.me@MIDA-573CH.mp4") == ("MIDA", "MIDA-573")
    assert parse_jav_code("MIDA-573UC") == ("MIDA", "MIDA-573")
    assert parse_jav_code("MIDA-573中字") == ("MIDA", "MIDA-573")
    assert parse_jav_code("cawd980c") == ("CAWD", "CAWD-980")
    assert extract_codes_from_text("MIDA-573ch and SSIS-001uc") == ["MIDA-573", "SSIS-001"]

    org_videos = importlib.import_module("organize_videos")
    assert org_videos.parse_code_and_prefix("MIDA-573ch") == ("MIDA", "MIDA-573")
    assert org_videos.parse_code_and_prefix("489155.com@MIDA-573ch") == ("MIDA", "MIDA-573")


def test_deleted_movie_not_restored_by_rescan_until_unignored(tmp_path: Path):
    movie_dir = tmp_path / "movies"
    (movie_dir / "Alpha").mkdir(parents=True)
    (movie_dir / "Alpha" / "Alpha.mp4").write_bytes(b"\x00" * 64)
    (movie_dir / "Beta").mkdir(parents=True)
    (movie_dir / "Beta" / "Beta.mp4").write_bytes(b"\x00" * 64)

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("Movies", str(movie_dir), "movie")
    mstore.rescan()

    with TestClient(app) as client:
        all_rows = client.get("/api/v1/movies").json()["movies"]
        by_title = {m["title"]: m for m in all_rows}
        assert set(by_title) == {"Alpha", "Beta"}

        # Soft remove Alpha from wall (keep disk files)
        del_res = client.delete(f"/api/v1/movies/{by_title['Alpha']['movie_id']}?delete_files=false")
        assert del_res.status_code == 200
        assert (movie_dir / "Alpha" / "Alpha.mp4").is_file()

        # Rescan MUST NOT bring Alpha back
        client.post("/api/v1/movies/rescan")
        after_titles = {m["title"] for m in client.get("/api/v1/movies").json()["movies"]}
        assert after_titles == {"Beta"}
        ignored = client.get("/api/v1/movies/ignored").json()["paths"]
        assert len(ignored) == 1

        # Restore ignored path -> rescan brings Alpha back
        client.delete("/api/v1/movies/ignored", params={"path": ignored[0]})
        client.post("/api/v1/movies/rescan")
        restored_titles = {m["title"] for m in client.get("/api/v1/movies").json()["movies"]}
        assert restored_titles == {"Alpha", "Beta"}


def test_multi_fanarts_and_multi_category_filter(tmp_path: Path):
    mov_dir = tmp_path / "m"
    (mov_dir / "Dune").mkdir(parents=True)
    (mov_dir / "Dune" / "Dune.mp4").write_bytes(b"\x00" * 64)
    Image.new("RGB", (640, 360), (10, 20, 30)).save(mov_dir / "Dune" / "fanart.jpg", format="JPEG")
    (mov_dir / "Dune" / "extrafanart").mkdir()
    Image.new("RGB", (640, 360), (40, 50, 60)).save(mov_dir / "Dune" / "extrafanart" / "fanart2.jpg", format="JPEG")
    Image.new("RGB", (300, 450), (70, 80, 90)).save(mov_dir / "Dune" / "poster.jpg", format="JPEG")

    ani_dir = tmp_path / "a"
    (ani_dir / "Frieren").mkdir(parents=True)
    (ani_dir / "Frieren" / "Frieren.mp4").write_bytes(b"\x00" * 64)

    ser_dir = tmp_path / "s"
    (ser_dir / "Andor").mkdir(parents=True)
    (ser_dir / "Andor" / "Andor.mp4").write_bytes(b"\x00" * 64)

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("Movies", str(mov_dir), "movie")
    mstore.add_library("Anime", str(ani_dir), "anime")
    mstore.add_library("Series", str(ser_dir), "series")
    mstore.rescan()

    with TestClient(app) as client:
        # Multi-category comma filtering
        res = client.get("/api/v1/movies", params={"category": "movie,anime"}).json()
        assert {m["title"] for m in res["movies"]} == {"Dune", "Frieren"}

        dune = next(m for m in res["movies"] if m["title"] == "Dune")
        fanarts = client.get(f"/api/v1/movies/{dune['movie_id']}/fanarts").json()["items"]
        assert len(fanarts) >= 2
        assert fanarts[0]["name"] == "fanart.jpg"
        assert fanarts[1]["name"] == "fanart2.jpg"
        assert client.get(f"/api/v1/movies/{dune['movie_id']}/fanart", params={"index": 1}).status_code == 200


def test_category_counts_and_mediainfo_with_hide_jav(tmp_path: Path):
    mov_dir = tmp_path / "mov"
    (mov_dir / "Interstellar").mkdir(parents=True)
    (mov_dir / "Interstellar" / "Interstellar.mp4").write_bytes(b"\x00" * 128)

    jav_dir = tmp_path / "jav"
    (jav_dir / "MIDA-573").mkdir(parents=True)
    (jav_dir / "MIDA-573" / "MIDA-573ch.mkv").write_bytes(b"\x00" * 256)

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("Movies", str(mov_dir), "movie")
    mstore.add_library("JAV", str(jav_dir), "jav")
    mstore.rescan()

    with TestClient(app) as client:
        full = client.get("/api/v1/movies").json()
        assert full["total_all"] == 2
        assert full["category_counts"] == {"movie": 1, "jav": 1}

        mov_id = next(m["movie_id"] for m in full["movies"] if m["title"] == "Interstellar")
        jav_id = next(m["movie_id"] for m in full["movies"] if "MIDA" in m["title"])

        mi_res = client.get(f"/api/v1/movies/{mov_id}/mediainfo")
        assert mi_res.status_code == 200
        mi = mi_res.json()["mediainfo"]
        assert mi["container"] == "MP4"
        assert mi["file_size"] == 128
        assert mi["exists"] is True

        # Enable hide_jav -> JAV hidden from counts and mediainfo returns 404
        assert client.put("/api/v1/settings", json={"hide_jav": True}).status_code == 200
        filtered = client.get("/api/v1/movies").json()
        assert filtered["total_all"] == 1
        assert filtered["category_counts"] == {"movie": 1}
        assert client.get(f"/api/v1/movies/{jav_id}/mediainfo").status_code == 404

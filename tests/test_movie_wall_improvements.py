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


def test_user_marks_rating_actor_profile_and_clear_scrape(tmp_path: Path):
    mov_dir = tmp_path / "movies"
    f_wrong = mov_dir / "RawClip_2025"
    f_wrong.mkdir(parents=True)
    video_file = f_wrong / "RawClip_2025.mp4"
    video_file.write_bytes(b"\x00" * 128)
    nfo_file = f_wrong / "movie.nfo"
    nfo_file.write_text(
        "<movie><title>Wrong Match Movie</title><year>2020</year><rating>8.5</rating>"
        "<director>Christopher Nolan</director>"
        "<actor><name>Robert Downey Jr.</name></actor>"
        "<genre>Sci-Fi</genre></movie>",
        encoding="utf-8",
    )
    poster_file = f_wrong / "poster.jpg"
    Image.new("RGB", (300, 450), (100, 20, 20)).save(poster_file, format="JPEG")

    f_second = mov_dir / "Iron Man"
    f_second.mkdir(parents=True)
    (f_second / "Iron Man.mp4").write_bytes(b"\x00" * 128)
    (f_second / "movie.nfo").write_text(
        "<movie><title>Iron Man</title><year>2008</year><rating>8.4</rating>"
        "<actor><name>Robert Downey Jr.</name></actor>"
        "<genre>Action</genre></movie>",
        encoding="utf-8",
    )

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("Movies", str(mov_dir), "movie")
    mstore.rescan()

    with TestClient(app) as client:
        all_res = client.get("/api/v1/movies").json()
        assert all_res["liked_count"] == 0
        wrong_m = next(m for m in all_res["movies"] if m["title"] == "Wrong Match Movie")
        mid = wrong_m["movie_id"]

        # 1. Actor profile aggregation (acted + directed)
        actor_res = client.get("/api/v1/movies/actor", params={"name": "Robert Downey Jr."})
        assert actor_res.status_code == 200
        prof = actor_res.json()["actor"]
        assert prof["total_works"] == 2
        assert len(prof["acted_movies"]) == 2
        assert prof["avg_rating"] == 8.4

        dir_res = client.get("/api/v1/movies/actor", params={"name": "Christopher Nolan"}).json()["actor"]
        assert len(dir_res["directed_movies"]) == 1

        # 2. Like, Watched & Personal Rating marks
        mark_res = client.patch(
            f"/api/v1/movies/{mid}/marks",
            json={"liked": True, "watched": True, "user_rating": 9.5},
        )
        assert mark_res.status_code == 200
        updated = mark_res.json()["movie"]
        assert updated["liked"] is True
        assert updated["watched"] is True
        assert updated["watch"]["completed"] is True
        assert updated["user_rating"] == 9.5

        liked_list = client.get("/api/v1/movies", params={"only_liked": "true"}).json()
        assert liked_list["liked_count"] == 1
        assert [m["movie_id"] for m in liked_list["movies"]] == [mid]
        assert len(client.get("/api/v1/movies", params={"watch_state": "watched"}).json()["movies"]) == 1
        assert len(client.get("/api/v1/movies", params={"watch_state": "unwatched"}).json()["movies"]) == 1

        # 3. Clear wrong scrape metadata -> restores original file/folder info & keeps user marks + video
        clr_res = client.post(f"/api/v1/movies/{mid}/clear-scrape", json={"clear_artwork": True})
        assert clr_res.status_code == 200
        restored = clr_res.json()["movie"]
        assert restored["title"] == "RawClip_2025"
        assert restored["has_nfo"] is False
        assert restored["actors"] == []
        assert restored["plot"] == ""
        assert restored["rating"] == 0.0
        # User marks & video files preserved!
        assert restored["liked"] is True
        assert restored["watched"] is True
        assert restored["user_rating"] == 9.5
        assert video_file.is_file()
        assert not nfo_file.exists()
        assert not poster_file.exists()


def test_ad_prefix_filename_cleanup_and_duplicate_fanart_dedup(tmp_path: Path):
    from media_core.titles import strip_ad_prefix, suggest_clean_video_filename

    assert strip_ad_prefix("4k688.com@FWAY-104") == "FWAY-104"
    assert suggest_clean_video_filename("4k688.com@FWAY-104.mp4") == "FWAY-104.mp4"
    assert suggest_clean_video_filename("hhd800.com@MIDA-573ch.mkv") == "MIDA-573ch.mkv"
    assert suggest_clean_video_filename("[ThZu.Cc]IPZZ-991-C.mp4") == "IPZZ-991-C.mp4"

    lib = tmp_path / "jav"
    folder = lib / "FWAY-104"
    folder.mkdir(parents=True)
    dirty_video = folder / "4k688.com@FWAY-104.mp4"
    dirty_video.write_bytes(b"\x00" * 128)
    dirty_sub = folder / "4k688.com@FWAY-104.srt"
    dirty_sub.write_text("1\n00:00:01,000 --> 00:00:03,000\nhi\n", encoding="utf-8")

    # Save 3 identical horizontal fanart copies + 1 slightly re-saved copy of the exact same visual image
    base_img = Image.new("RGB", (640, 360), (20, 40, 60))
    for x in range(0, 640, 40):
        for y in range(360):
            base_img.putpixel((x, y), ((x * 3) % 255, (y * 2) % 255, 180))
    base_img.save(folder / "fanart.jpg", format="JPEG", quality=95)
    base_img.save(folder / "FWAY-104-fanart.jpg", format="JPEG", quality=95)
    base_img.save(folder / "landscape.jpg", format="JPEG", quality=92)

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("JAV", str(lib), "jav")
    mstore.rescan()

    with TestClient(app) as client:
        res = client.get("/api/v1/movies").json()
        movie = res["movies"][0]
        # Rescan automatically stripped `4k688.com@` from unscraped title!
        assert movie["title"] == "FWAY-104"
        mid = movie["movie_id"]

        # Duplicate horizontal fanarts collapsed to 1!
        fanarts = client.get(f"/api/v1/movies/{mid}/fanarts").json()["items"]
        assert len(fanarts) == 1

        # Clean video filename + subtitle on disk via endpoint
        clean_res = client.post(f"/api/v1/movies/{mid}/clean-filenames")
        assert clean_res.status_code == 200
        body = clean_res.json()
        assert body["renamed_count"] == 1
        assert body["movie"]["videos"][0]["name"] == "FWAY-104.mp4"
        assert (folder / "FWAY-104.mp4").is_file()
        assert (folder / "FWAY-104.srt").is_file()
        assert not dirty_video.exists()
        assert not dirty_sub.exists()

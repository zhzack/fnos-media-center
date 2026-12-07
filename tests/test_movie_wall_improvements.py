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


def test_tv_season_aggregation_tech_filters_and_hide_jav_country_facet(tmp_path: Path):
    tv_lib = tmp_path / "tv"
    show_dir = tv_lib / "花田少年史"
    s1_dir = show_dir / "Season 1"
    s2_dir = show_dir / "Season 2"
    s1_dir.mkdir(parents=True)
    s2_dir.mkdir(parents=True)

    (show_dir / "tvshow.nfo").write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<tvshow>
  <title>花田少年史</title>
  <year>2002</year>
  <rating>9.1</rating>
  <country>日本</country>
  <genre>动画</genre>
</tvshow>""",
        encoding="utf-8",
    )
    Image.new("RGB", (200, 300), (10, 80, 150)).save(show_dir / "poster.jpg", format="JPEG")
    Image.new("RGB", (200, 300), (20, 160, 40)).save(show_dir / "season01-poster.jpg", format="JPEG")
    Image.new("RGB", (200, 300), (200, 30, 30)).save(show_dir / "season02-poster.jpg", format="JPEG")

    (s1_dir / "S01E01.1080p.AAC.mp4").write_bytes(b"\x00" * 64)
    (s1_dir / "S01E02.1080p.AAC.mp4").write_bytes(b"\x00" * 64)
    (s2_dir / "S02E01.1080p.AAC.mp4").write_bytes(b"\x00" * 64)

    mv_lib = tmp_path / "movies"
    mv_dir = mv_lib / "Avatar.2022"
    mv_dir.mkdir(parents=True)
    (mv_dir / "movie.nfo").write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<movie>
  <title>阿凡达：水之道</title>
  <year>2022</year>
  <rating>8.2</rating>
  <country>美国</country>
  <genre>科幻</genre>
</movie>""",
        encoding="utf-8",
    )
    (mv_dir / "Avatar.2022.2160p.DV.Atmos.mkv").write_bytes(b"\x00" * 128)

    jav_lib = tmp_path / "jav"
    jav_dir = jav_lib / "SSNI-123"
    jav_dir.mkdir(parents=True)
    (jav_dir / "SSNI-123.nfo").write_text(
        "<movie><title>SSNI-123</title><year>2024</year><country>SecretCountry</country></movie>",
        encoding="utf-8",
    )
    (jav_dir / "SSNI-123.mp4").write_bytes(b"\x00" * 64)

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("剧集", str(tv_lib), "series")
    mstore.add_library("电影", str(mv_lib), "movie")
    mstore.add_library("JAV", str(jav_lib), "jav")
    mstore.rescan()

    with TestClient(app) as client:
        # 1. Verify hide_jav blocks JAV and hides SecretCountry from countries facet
        put_res = client.put("/api/v1/settings", json={"hide_jav": True})
        assert put_res.status_code == 200
        res = client.get("/api/v1/movies").json()
        assert res["total"] == 2
        assert "SecretCountry" not in res["countries"]
        assert "日本" in res["countries"]
        assert "美国" in res["countries"]

        shows = [m for m in res["movies"] if m["title"] == "花田少年史"]
        assert len(shows) == 1
        show = shows[0]
        assert show["season_count"] == 2
        assert show["episode_count"] == 3
        assert [s["season"] for s in show["seasons"]] == [1, 2]
        assert [s["episode_count"] for s in show["seasons"]] == [2, 1]
        assert [(v["season"], v["episode"]) for v in show["videos"]] == [(1, 1), (1, 2), (2, 1)]
        assert show["resolution_tier"] == "1080P"
        assert show["audio_spec"] == "AAC"

        # 2. Season poster endpoint returns Season 2 poster image
        sp_res = client.get(f"/api/v1/movies/{show['movie_id']}/season-poster?season=2")
        assert sp_res.status_code == 200
        assert sp_res.headers["content-type"].startswith("image/")

        # 3. Tech spec & country/decade filters
        f4k = client.get("/api/v1/movies?resolution=4K&dynamic_range=DV&audio_spec=Atmos").json()
        assert [m["title"] for m in f4k["movies"]] == ["阿凡达：水之道"]

        f_eu = client.get("/api/v1/movies?country=欧美").json()
        assert [m["title"] for m in f_eu["movies"]] == ["阿凡达：水之道"]

        f_dec = client.get("/api/v1/movies?decade=2000s").json()
        assert [m["title"] for m in f_dec["movies"]] == ["花田少年史"]


def test_rescrape_purges_stale_data_precision_scoring_and_actor_remote_works(tmp_path: Path):
    from media_core.titles import clean_release_title, split_query_variants
    from spatial_album import scraper_and_subs

    # 1. Bracketed year [2024] & technical tags + bilingual query splitting
    cq, yr, kind = clean_release_title("[SubGroup] 攻壳机动队 Ghost in the Shell [2002][S01][1080p][HEVC].mkv")
    assert yr == "2002"
    assert kind == "tv"
    variants = split_query_variants(cq, "Ghost in the Shell")
    assert "攻壳机动队" in variants
    assert "Ghost in the Shell" in variants

    # 2. Candidate precision scoring prefers TV candidate matching year & media_hint
    movie_cand = {"source": "tmdb", "source_id": 1, "media_type": "movie", "title": "攻壳机动队", "year": "1995", "rating": 8.0}
    tv_cand = {"source": "tmdb", "source_id": 2, "media_type": "tv", "title": "攻壳机动队", "year": "2002", "rating": 9.1, "poster_url": "http://x/p.jpg"}
    s_movie = scraper_and_subs.score_scrape_candidate(movie_cand, variants, target_year="2002", media_hint="series", episode_count=12)
    s_tv = scraper_and_subs.score_scrape_candidate(tv_cand, variants, target_year="2002", media_hint="series", episode_count=12)
    assert s_tv > s_movie

    # 3. Re-scrape / manual apply removes stale NFO and competing sidecar posters cleanly
    lib = tmp_path / "shows"
    folder = lib / "OldWrongShow"
    s1 = folder / "Season 1"
    s1.mkdir(parents=True)
    vp = s1 / "Show.S01E01.mp4"
    vp.write_bytes(b"\x00" * 64)
    (folder / "tvshow.nfo").write_text("<tvshow><title>Wrong Show</title><year>1999</year></tvshow>", encoding="utf-8")
    (folder / "Show.S01E01.nfo").write_text("<movie><title>Wrong Legacy</title></movie>", encoding="utf-8")
    Image.new("RGB", (200, 300), (255, 0, 0)).save(folder / "Show.S01E01-poster.jpg", format="JPEG")
    Image.new("RGB", (600, 340), (255, 0, 0)).save(folder / "landscape.jpg", format="JPEG")
    Image.new("RGB", (200, 300), (255, 0, 0)).save(folder / "season01-poster.jpg", format="JPEG")

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("剧集", str(lib), "series")
    mstore.rescan()

    # Apply new candidate WITHOUT fanart_url -> stale landscape.jpg and Show.S01E01-poster.jpg must be purged!
    meta = scraper_and_subs.apply_candidate_to_folder(
        folder,
        vp,
        {
            "source": "douban",
            "source_id": "test-999",
            "media_type": "tv",
            "title": "攻壳机动队 SAC",
            "original_title": "Ghost in the Shell: SAC",
            "year": "2002",
            "rating": 9.1,
            "overview": "Fresh clean overview",
            "directors": ["神山健治"],
            "actors": ["田中敦子"],
            "genres": ["科幻"],
            "poster_url": "",
            "fanart_url": "",
        },
        is_root_file=False,
    )
    mid = mstore.list_movies()["movies"][0]["movie_id"]
    updated = mstore.update_movie_metadata(mid, meta)
    assert updated["title"] == "攻壳机动队 SAC"
    assert updated["year"] == "2002"
    assert updated["poster_path"] if "poster_path" in updated else True
    assert not (folder / "Show.S01E01.nfo").exists()
    assert not (folder / "Show.S01E01-poster.jpg").exists()
    assert not (folder / "landscape.jpg").exists()
    assert not (folder / "season01-poster.jpg").exists()
    assert (folder / "tvshow.nfo").is_file()

    # Subsequent rescan must read the new NFO, NOT stale data
    mstore.rescan()
    after_rescan = mstore.get_movie(mid)
    assert after_rescan["title"] == "攻壳机动队 SAC"

    # 4. Actor profile returns remote_works & marks in_library vs downloadable
    class _FakeTmdb:
        def search_person(self, name: str):
            return {
                "person_id": 777,
                "name": name,
                "original_name": "Atsuko Tanaka",
                "biography": "Bio",
                "birthday": "",
                "place_of_birth": "Japan",
                "profile_url": "",
            }

        def get_person_credits(self, pid: int, *, limit: int = 36):
            return [
                {
                    "tmdb_id": 1001,
                    "media_type": "tv",
                    "title": "攻壳机动队 SAC",
                    "original_title": "Ghost in the Shell: SAC",
                    "year": "2002",
                    "rating": 9.1,
                    "poster_url": "http://x/inlib.jpg",
                    "roles": ["演员"],
                    "character": "Motoko",
                    "overview": "",
                },
                {
                    "tmdb_id": 1002,
                    "media_type": "movie",
                    "title": "攻壳机动队：无罪",
                    "original_title": "Innocence",
                    "year": "2004",
                    "rating": 8.0,
                    "poster_url": "http://x/dl.jpg",
                    "roles": ["演员"],
                    "character": "Motoko",
                    "overview": "",
                },
            ]

    prof = mstore.get_actor_profile("田中敦子", exclude_jav=True, tmdb_client=_FakeTmdb())
    assert prof["person_id"] == 777
    assert len(prof["remote_works"]) == 2
    by_tid = {w["tmdb_id"]: w for w in prof["remote_works"]}
    assert by_tid[1001]["in_library"] is True
    assert by_tid[1001]["local_movie_id"] == mid
    assert by_tid[1002]["in_library"] is False
    assert by_tid[1002]["local_movie_id"] is None


def test_collections_franchise_clustering_search_history_and_downloads(tmp_path: Path):
    mv_lib = tmp_path / "movies"
    for name, title, yr, set_xml in [
        ("IronMan1", "钢铁侠", "2008", ""),
        ("IronMan2", "钢铁侠2", "2010", ""),
        ("IronMan3", "钢铁侠3", "2013", "<set><name>钢铁侠（系列）</name></set>"),
        ("Avengers1", "复仇者联盟", "2012", ""),
        ("OtherMovie", "肖申克的救赎", "1994", ""),
    ]:
        d = mv_lib / name
        d.mkdir(parents=True)
        (d / "movie.nfo").write_text(
            f"<movie><title>{title}</title><year>{yr}</year>{set_xml}</movie>",
            encoding="utf-8",
        )
        (d / f"{name}.mp4").write_bytes(b"\x00" * 64)

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("电影", str(mv_lib), "movie")
    mstore.rescan()

    with TestClient(app) as client:
        all_res = client.get("/api/v1/movies?limit=50").json()
        assert "漫威系列" in all_res["collections"]
        assert "钢铁侠系列" in all_res["collections"]

        by_title = {m["title"]: m for m in all_res["movies"]}
        assert "钢铁侠系列" in by_title["钢铁侠"]["collections"]
        assert "漫威系列" in by_title["钢铁侠"]["collections"]
        assert "钢铁侠系列" in by_title["钢铁侠3"]["collections"]
        assert "漫威系列" in by_title["复仇者联盟"]["collections"]
        assert by_title["肖申克的救赎"]["collections"] == []

        # Filter by Marvel franchise vs Iron Man sequel collection
        marvel_res = client.get("/api/v1/movies?collection=漫威系列").json()
        assert {m["title"] for m in marvel_res["movies"]} == {"钢铁侠", "钢铁侠2", "钢铁侠3", "复仇者联盟"}

        im_res = client.get("/api/v1/movies?collection=钢铁侠系列").json()
        assert {m["title"] for m in im_res["movies"]} == {"钢铁侠", "钢铁侠2", "钢铁侠3"}

        # Search history persistence + hide_jav isolation
        client.post(
            "/api/v1/movies/search-history",
            json={"query": "钢铁侠 2008", "search_type": "movie", "result_count": 2, "results": [{"title": "Iron.Man.2008.4K"}]},
        )
        client.post(
            "/api/v1/movies/search-history",
            json={"query": "SSIS-001", "search_type": "jav", "result_count": 1, "results": [{"title": "SSIS-001"}]},
        )
        assert len(client.get("/api/v1/movies/search-history").json()["items"]) == 2
        client.put("/api/v1/settings", json={"hide_jav": True})
        hist_hidden = client.get("/api/v1/movies/search-history").json()["items"]
        assert [h["query"] for h in hist_hidden] == ["钢铁侠 2008"]

        # Tracked downloads for Movies Wall installing cards + hide_jav guard
        dl_ok = client.post(
            "/api/v1/movies/downloads",
            json={"title": "复仇者联盟4", "year": "2019", "category": "movie", "progress": 38.5, "speed_str": "12.4 MB/s"},
        )
        assert dl_ok.status_code == 200
        dl_id = dl_ok.json()["item"]["id"]
        assert client.post("/api/v1/movies/downloads", json={"title": "SSIS-999", "category": "jav"}).status_code == 403

        dl_list = client.get("/api/v1/movies/downloads").json()["items"]
        assert len(dl_list) == 1
        assert dl_list[0]["title"] == "复仇者联盟4"
        assert dl_list[0]["progress"] == 38.5

        rem = client.delete(f"/api/v1/movies/downloads?dl_id={dl_id}").json()
        assert rem["items"] == []


def test_anime_sps_and_named_season_folding_without_swallowing_category(tmp_path: Path):
    from spatial_album.movies import _extract_sequel_base

    assert _extract_sequel_base("SPSC 26") == ""
    assert _extract_sequel_base("SP 01") == ""
    assert _extract_sequel_base("钢铁侠 2") == "钢铁侠"
    assert _extract_sequel_base("向山进发 第2季") == "向山进发"

    anime_root = tmp_path / "动漫"
    # Show 1: Multi-season named subfolders + nested SPs
    yama = anime_root / "Yama no Susume"
    (yama / "Yama no Susume").mkdir(parents=True)
    (yama / "Yama no Susume" / "Yama no Susume - 01.mkv").write_bytes(b"\x00" * 64)
    (yama / "Yama no Susume" / "Yama no Susume - 02.mkv").write_bytes(b"\x00" * 64)
    (yama / "Yama no Susume" / "tvshow.nfo").write_text(
        "<tvshow><title>向山进发</title><year>2013</year><country>日本</country></tvshow>",
        encoding="utf-8",
    )
    (yama / "Yama no Susume Second Season").mkdir(parents=True)
    (yama / "Yama no Susume Second Season" / "Yama2 - 01.mkv").write_bytes(b"\x00" * 64)
    (yama / "Yama no Susume Second Season" / "SPs").mkdir(parents=True)
    (yama / "Yama no Susume Second Season" / "SPs" / "SPSC 26.mkv").write_bytes(b"\x00" * 64)
    (yama / "Yama no Susume Second Season" / "Scans").mkdir(parents=True)
    (yama / "Yama no Susume Second Season" / "Scans" / "booklet.mp4").write_bytes(b"\x00" * 64)

    # Show 2: Flat episodes + SPs subfolder
    kyokou = anime_root / "Kyokou Suiri"
    (kyokou / "SPs").mkdir(parents=True)
    (kyokou / "Kyokou - 01.mkv").write_bytes(b"\x00" * 64)
    (kyokou / "SPs" / "SPSC 01.mkv").write_bytes(b"\x00" * 64)
    (kyokou / "tvshow.nfo").write_text(
        "<tvshow><title>虚构推理</title><year>2020</year><country>日本</country></tvshow>",
        encoding="utf-8",
    )

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("动漫", str(anime_root), "anime")
    mstore.rescan()

    with TestClient(app) as client:
        res = client.get("/api/v1/movies?limit=50").json()
        titles = [m["title"] for m in res["movies"]]
        assert sorted(titles) == ["向山进发", "虚构推理"]
        assert "SPSC系列" not in res["collections"]

        by_title = {m["title"]: m for m in res["movies"]}
        y = by_title["向山进发"]
        assert [s["season"] for s in y["seasons"]] == [1, 2, 0]
        assert [s["episode_count"] for s in y["seasons"]] == [2, 1, 1]
        assert y["seasons"][-1]["title"] == "特别篇"

        k = by_title["虚构推理"]
        assert [s["season"] for s in k["seasons"]] == [1, 0]
        assert [s["episode_count"] for s in k["seasons"]] == [1, 1]


def test_patch_movie_extra_metadata_and_complete_sync_and_qb_tasks(tmp_path: Path):
    mv_lib = tmp_path / "movies"
    d = mv_lib / "Inception"
    d.mkdir(parents=True)
    nfo = d / "movie.nfo"
    nfo.write_text(
        "<movie><title>盗梦空间</title><year>2010</year><rating>9.4</rating>"
        "<plot>Original Plot</plot><actor><name>Leonardo DiCaprio</name></actor></movie>",
        encoding="utf-8",
    )
    (d / "Inception.mp4").write_bytes(b"\x00" * 128)

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("电影", str(mv_lib), "movie")
    mstore.rescan()

    with TestClient(app) as client:
        mid = client.get("/api/v1/movies").json()["movies"][0]["movie_id"]
        patched = mstore.patch_movie_extra_metadata(mid, country="美国", collection_name="诺兰精选系列")
        assert patched is not None
        assert patched["title"] == "盗梦空间"
        assert patched["plot"] == "Original Plot"
        assert patched["country"] == "美国"
        assert patched["collection_name"] == "诺兰精选系列"

        # Verify NFO updated on disk & survives rescan
        xml_txt = nfo.read_text(encoding="utf-8")
        assert "<country>美国</country>" in xml_txt
        assert "<name>诺兰精选系列</name>" in xml_txt
        mstore.rescan()
        after = mstore.get_movie(mid)
        assert after["country"] == "美国"
        assert after["plot"] == "Original Plot"

        # Backfill endpoint sees 0 remaining targets without country
        bf = client.post("/api/v1/movies/backfill-metadata").json()
        assert bf["queued"] is False
        assert bf["target_count"] == 0

        # Track a completed download and verify complete-sync clears it cleanly
        dl = client.post(
            "/api/v1/movies/downloads",
            json={"title": "盗梦空间", "status": "completed", "progress": 100.0},
        ).json()["item"]
        assert dl["status"] == "completed"
        sync_res = client.post("/api/v1/movies/downloads/complete-sync").json()
        assert sync_res["ok"] is True
        assert sync_res["completed_cleared"] == 1
        assert client.get("/api/v1/movies/downloads").json()["items"] == []


def test_country_norm_fansub_cleaning_season_subs_m3u_merge_watchlist_and_missing(tmp_path: Path):
    from media_clients.tmdb import normalize_country_csv
    from media_core.titles import clean_release_title

    # 1. Country normalization & fansub / glued year cleaning
    assert normalize_country_csv("Soviet Union, HU, PT, Poland, US") == "苏联, 匈牙利, 葡萄牙, 波兰, 美国"
    c1, _, _ = clean_release_title("[POPGO][Hagaren_FA][BDRip]")
    assert "Hagaren FA" in c1
    c2, _, _ = clean_release_title("[KTXP][SLOW LOOP][01-12][GB][1080p][BDrip][HEVC]")
    assert "SLOW LOOP" in c2
    c3, yr3, _ = clean_release_title("Nostalghia 1983DTS 10017")
    assert yr3 == "1983"
    assert "Nostalghia" in c3

    # 2. Multi-season episode subdir subtitles, M3U export, per-episode progress, skip-intro, and manual merge
    anime_dir = tmp_path / "anime"
    s1_dir = anime_dir / "恶魔召唤你 S01"
    s2_dir = anime_dir / "恶魔召唤你 S02"
    (s1_dir / "Subs").mkdir(parents=True)
    s2_dir.mkdir(parents=True)
    ep1 = s1_dir / "Azazel.S01E01.mkv"
    ep1.write_bytes(b"\x00" * 128)
    ep2 = s2_dir / "Azazel.S02E01.mkv"
    ep2.write_bytes(b"\x00" * 128)
    (s1_dir / "Subs" / "Azazel.S01E01.chs.srt").write_text(
        "1\n00:00:01,000 --> 00:00:04,000\n你好世界\n",
        encoding="utf-8",
    )
    (s1_dir / "tvshow.nfo").write_text(
        "<tvshow><title>恶魔阿萨谢尔在召唤你</title><year>2011</year><country>Soviet Union, PT</country></tvshow>",
        encoding="utf-8",
    )
    (s2_dir / "tvshow.nfo").write_text(
        "<tvshow><title>恶魔阿萨谢尔在召唤你 Z</title><year>2013</year><country>JP</country></tvshow>",
        encoding="utf-8",
    )

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("动漫", str(anime_dir), "anime")
    mstore.rescan()

    with TestClient(app) as client:
        all_res = client.get("/api/v1/movies?limit=50").json()
        assert len(all_res["movies"]) == 2
        assert "苏联" in all_res["countries"]
        assert "葡萄牙" in all_res["countries"]
        assert "Soviet Union" not in all_res["countries"]

        by_path = {m["folder_path"]: m for m in all_res["movies"]}
        m1 = by_path[str(s1_dir)]
        m2 = by_path[str(s2_dir)]

        # Merge S02 sibling folder into S01 -> becomes 1 multi-season card with 2 seasons!
        mg = client.post("/api/v1/movies/merge", json={"primary_id": m1["movie_id"], "secondary_ids": [m2["movie_id"]]}).json()
        assert mg["ok"] is True
        merged = mg["movie"]
        assert merged["episode_count"] == 2
        assert [s["season"] for s in merged["seasons"]] == [1, 2]
        assert merged["merged_count"] == 1
        assert len(client.get("/api/v1/movies?limit=50").json()["movies"]) == 1

        # Subs inside `Subs/` are discovered & rendered to VTT!
        subs = client.get(f"/api/v1/movies/{merged['movie_id']}/subtitles?episode_index=0").json()["items"]
        assert len(subs) == 1
        assert "chs.srt" in subs[0]["label"]
        vtt = client.get(
            f"/api/v1/movies/{merged['movie_id']}/subtitle",
            params={"path": subs[0]["path"], "episode_index": 0},
        )
        assert vtt.status_code == 200
        assert "WEBVTT" in vtt.text and "你好世界" in vtt.text

        # M3U playlist export for external players
        m3u = client.get(f"/api/v1/movies/{merged['movie_id']}/playlist.m3u?index=0")
        assert m3u.status_code == 200
        assert "#EXTM3U" in m3u.text and "/stream?index=0" in m3u.text and "/stream?index=1" in m3u.text

        # Per-episode watch progress + skip-intro persistence
        assert client.put(f"/api/v1/movies/{merged['movie_id']}/skip-intro", json={"seconds": 92}).json()["skip_intro_sec"] == 92
        client.post(
            f"/api/v1/movies/{merged['movie_id']}/progress",
            json={"video_path": str(ep1), "position_sec": 1350, "duration_sec": 1440},
        )
        det = client.get(f"/api/v1/movies/{merged['movie_id']}").json()["movie"]
        assert det["skip_intro_sec"] == 92
        assert det["episode_progress"][str(ep1)]["completed"] is True

        # Unmerge restores 2 independent cards
        um = client.delete(f"/api/v1/movies/merge/{merged['movie_id']}").json()
        assert um["unmerged"] is True
        assert len(client.get("/api/v1/movies?limit=50").json()["movies"]) == 2

        # Watchlist CRUD + hide_jav guard
        wl_add = client.post(
            "/api/v1/movies/watchlist",
            json={"tmdb_id": 27205, "media_type": "movie", "title": "盗梦空间", "year": "2010", "rating": 8.4},
        ).json()
        assert wl_add["ok"] is True
        wl_id = wl_add["item"]["id"]
        assert len(client.get("/api/v1/movies/watchlist").json()["items"]) == 1
        assert client.delete(f"/api/v1/movies/watchlist?item_id={wl_id}").json()["items"] == []

    # Discover & Collection Missing-Parts with mock TMDB client
    class _FakeDiscoverTmdb:
        def get_discover_list(self, kind="trending", page=1):
            return [
                {"tmdb_id": 10, "media_type": "tv", "title": "恶魔阿萨谢尔在召唤你", "original_title": "", "year": "2011", "rating": 8.8, "poster_url": "", "overview": ""},
                {"tmdb_id": 20, "media_type": "movie", "title": "全新未入库大片", "original_title": "Brand New", "year": "2026", "rating": 8.5, "poster_url": "", "overview": ""},
            ]

        def search_collection(self, query):
            return {
                "collection_id": 131292,
                "name": "钢铁侠（系列）",
                "overview": "",
                "poster_url": "",
                "backdrop_url": "",
                "parts": [
                    {"tmdb_id": 1726, "media_type": "movie", "title": "恶魔阿萨谢尔在召唤你", "original_title": "", "year": "2011", "rating": 8.8, "poster_url": "", "overview": ""},
                    {"tmdb_id": 10138, "media_type": "movie", "title": "钢铁侠2", "original_title": "Iron Man 2", "year": "2010", "rating": 6.8, "poster_url": "", "overview": ""},
                ],
            }

    disc = mstore.get_discover_feed("trending", 1, tmdb_client=_FakeDiscoverTmdb())
    assert disc["items"][0]["in_library"] is True
    assert disc["items"][1]["in_library"] is False

    miss = mstore.get_collection_missing("钢铁侠系列", tmdb_client=_FakeDiscoverTmdb())
    assert miss["total_parts"] == 2
    assert miss["owned_count"] == 1
    assert [x["title"] for x in miss["missing"]] == ["钢铁侠2"]


def test_photo_cameras_on_this_day_and_pwa_manifest(tmp_path: Path):
    pic_dir = tmp_path / "pics"
    pic_dir.mkdir(parents=True)
    p1 = pic_dir / "a.jpg"
    p2 = pic_dir / "b.jpg"
    Image.new("RGB", (120, 90), (10, 80, 200)).save(p1, format="JPEG")
    Image.new("RGB", (120, 90), (200, 80, 10)).save(p2, format="JPEG")

    store = AlbumStore(tmp_path / "data")
    store.add_library(label="TestPics", root_path=str(pic_dir), source_kind="camera")
    store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)

    # Seed EXIF camera, focal_length, city & prior-year date directly for deterministic check
    with store._connect() as conn:
        conn.execute(
            "UPDATE photos SET camera_model = 'SONY ILCE-7M4', focal_length = '35mm', photo_day = '2023-06-15', year_month = '2023-06', city = '杭州市' WHERE file_name = 'a.jpg'"
        )
        conn.execute(
            "UPDATE photos SET camera_model = 'iPhone 15 Pro', focal_length = '24mm', photo_day = '2024-06-15', year_month = '2024-06', city = '上海市' WHERE file_name = 'b.jpg'"
        )

    app = create_album_app(store, auto_scan_on_startup=False)
    with TestClient(app) as client:
        cams = client.get("/api/v1/photos/cameras").json()
        assert {c["model"] for c in cams["cameras"]} == {"SONY ILCE-7M4", "iPhone 15 Pro"}
        assert {f["focal_length"] for f in cams["focal_lengths"]} == {"35mm", "24mm"}

        filtered = client.get("/api/v1/albums/all/photos", params={"camera_model": "SONY ILCE-7M4", "focal_length": "35mm"}).json()
        assert [p["file_name"] for p in filtered["photos"]] == ["a.jpg"]

        otd = client.get("/api/v1/photos/on-this-day", params={"month_day": "06-15"}).json()
        assert otd["total"] == 2
        assert otd["years"] == ["2024", "2023"]

        mf = client.get("/manifest.webmanifest")
        assert mf.status_code == 200
        assert mf.json()["display"] == "standalone"
        assert client.get("/pwa-icon.svg").status_code == 200
        sw = client.get("/sw.js")
        assert sw.status_code == 200
        assert "serviceworker" in sw.text.lower() or "skipwaiting" in sw.text.lower()


def test_nfo_external_ids_and_auto_adopt_live_downloads_respects_hide_jav(tmp_path: Path, monkeypatch):
    mv_dir = tmp_path / "movies"
    d = mv_dir / "Interstellar"
    d.mkdir(parents=True)
    (d / "Interstellar.mp4").write_bytes(b"\x00" * 64)
    (d / "movie.nfo").write_text(
        "<movie><title>星际穿越</title><year>2014</year><imdbid>tt0816692</imdbid><uniqueid type='tmdb'>157336</uniqueid></movie>",
        encoding="utf-8",
    )

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("电影", str(mv_dir), "movie")
    mstore.rescan()

    with TestClient(app) as client:
        mid = client.get("/api/v1/movies").json()["movies"][0]["movie_id"]
        det = client.get(f"/api/v1/movies/{mid}").json()["movie"]
        assert det["imdb_id"] == "tt0816692"
        assert det["tmdb_id"] == "157336"

    # Mock httpx.Client to simulate untracked external Aria2 + qB tasks (1 movie + 1 JAV)
    import httpx

    class _FakeResp:
        def __init__(self, data):
            self.status_code = 200
            self._data = data

        def json(self):
            return self._data

    class _FakeClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url):
            if url.endswith("/api/tasks"):
                return _FakeResp({
                    "active": [
                        {"gid": "g1", "name": "Dune.Part.Two.2024.2160p", "status": "active", "progress": 42.5, "speed_str": "15 MB/s"},
                        {"gid": "g2", "name": "SSIS-123.mp4", "status": "active", "progress": 10.0, "speed_str": "2 MB/s"},
                    ],
                    "waiting": [],
                    "stopped": [],
                })
            return _FakeResp({
                "tasks": [
                    {"hash": "ABC123", "name": "Oppenheimer.2023.4K", "status": "downloading", "progress": 67.0, "speed_str": "20 MB/s", "category": "Movie"},
                ]
            })

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    adopted_safe = mstore.list_movie_downloads(exclude_jav=True, hub_base_url="http://127.0.0.1:8090")
    titles_safe = [x["title"] for x in adopted_safe]
    assert "Dune.Part.Two.2024.2160p" in titles_safe
    assert "Oppenheimer.2023.4K" in titles_safe
    assert all("SSIS-123" not in t for t in titles_safe)
    assert all(x.get("auto_discovered") is True for x in adopted_safe)

    adopted_all = mstore.list_movie_downloads(exclude_jav=False, hub_base_url="http://127.0.0.1:8090")
    assert any("SSIS-123" in x["title"] for x in adopted_all)


def test_container_dir_loose_movie_and_codec_265_fix(tmp_path: Path):
    from media_core.titles import clean_release_title
    from spatial_album.movies import _parse_episode_info

    # 1. Release title cleanup strips glued year + DVH + 265 cleanly
    clean_t, yr, kind = clean_release_title("Spider Man Across the Spider Verse 2023MA DVH 265.mkv")
    assert clean_t == "Spider Man Across the Spider Verse"
    assert yr == "2023"
    assert kind == ""

    # 2. Codec number `265` must never be parsed as Episode 265
    _, ep_single = _parse_episode_info("Spider Man Across the Spider Verse 2023MA DVH 265.mkv", 1, allow_bare=False)
    assert ep_single is None
    _, ep_bare = _parse_episode_info("Spider Man Across the Spider Verse 2023MA DVH 265.mkv", 1, allow_bare=True)
    assert ep_bare is None
    _, ep_anime = _parse_episode_info("[Group] Show - 05 [HEVC 265 1080p].mkv", 1, allow_bare=True)
    assert ep_anime == 5

    # 3. Container dir `/电影/漫威/` with child subfolder `钢铁侠/` and a loose `.mkv` + stale wrong `movie.nfo`
    lib_root = tmp_path / "cinema"
    marvel = lib_root / "电影" / "漫威"
    ironman = marvel / "钢铁侠"
    ironman.mkdir(parents=True)
    (marvel / "movie.nfo").write_text("<movie><title>漫画威龙</title><year>1992</year></movie>", encoding="utf-8")
    spider_mkv = marvel / "Spider Man Across the Spider Verse 2023MA DVH 265.mkv"
    spider_mkv.write_bytes(b"\x00" * 128)
    (ironman / "Iron Man (2008).mkv").write_bytes(b"\x00" * 128)

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("电影库", str(lib_root), "movie")
    mstore.rescan()

    with TestClient(app) as client:
        rows = client.get("/api/v1/movies?limit=50").json()["movies"]
        assert len(rows) == 2
        by_folder = {m["folder_path"]: m for m in rows}
        assert str(spider_mkv) in by_folder
        assert str(marvel) not in by_folder
        sp = by_folder[str(spider_mkv)]
        assert "漫画威龙" not in sp["title"]
        assert "Spider Man Across the Spider Verse" in sp["title"]
        assert sp["has_nfo"] is False
        assert sp["videos"][0]["episode"] is None


def test_sqlite_scrape_cache_history_and_media_asset_cache(tmp_path: Path, monkeypatch):
    from spatial_album import extra_routes, scraper_and_subs

    mv_dir = tmp_path / "movies"
    d = mv_dir / "Spider-Verse"
    d.mkdir(parents=True)
    (d / "Spider.mkv").write_bytes(b"\x00" * 128)

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("电影", str(mv_dir), "movie")
    mstore.rescan()

    net_calls = {"count": 0}

    def _fake_search(q, year="", source="auto", media_hint="", year_hint="", episode_count=1, config=None):
        net_calls["count"] += 1
        return [
            {
                "source": "tmdb",
                "source_id": "569094",
                "media_type": "movie",
                "title": "蜘蛛侠：纵横宇宙",
                "original_title": "Spider-Man: Across the Spider-Verse",
                "year": "2023",
                "rating": 8.4,
                "overview": "Miles Morales returns.",
                "poster_url": "https://img.example.test/spider.jpg",
                "fanart_url": "",
                "match_score": 130.0,
                "match_confidence": "high",
            }
        ]

    monkeypatch.setattr(extra_routes, "search_network_candidates", _fake_search)

    with TestClient(app) as client:
        mid = client.get("/api/v1/movies").json()["movies"][0]["movie_id"]
        r1 = client.get(f"/api/v1/movies/{mid}/candidates", params={"query": "Spider-Man Across the Spider-Verse"}).json()
        assert r1["from_cache"] is False
        assert net_calls["count"] == 1
        assert r1["items"][0]["title"] == "蜘蛛侠：纵横宇宙"

        # 2nd identical query hits SQLite scrape_cache without hitting network
        r2 = client.get(f"/api/v1/movies/{mid}/candidates", params={"query": "Spider-Man Across the Spider-Verse"}).json()
        assert r2["from_cache"] is True
        assert net_calls["count"] == 1

        # refresh=true forces fresh network search
        r3 = client.get(
            f"/api/v1/movies/{mid}/candidates",
            params={"query": "Spider-Man Across the Spider-Verse", "refresh": "true"},
        ).json()
        assert r3["from_cache"] is False
        assert net_calls["count"] == 2

        # Unified SQLite scrape_history records searches and respects hide_jav
        mstore.record_scrape_history(query="SSIS-888", source="jav", action="search", matched_title="JAV", is_jav=True)
        store.update_settings({"hide_jav": True})
        hist_safe = client.get("/api/v1/movies/scrape-history").json()["items"]
        assert len(hist_safe) == 3
        assert all(h["query"] != "SSIS-888" for h in hist_safe)

        stats = client.get("/api/v1/movies/scrape-cache/stats").json()
        assert stats["total_cache_entries"] >= 1
        assert stats["total_cache_hits"] >= 1
        assert stats["history_count"] >= 4

        cleared = client.delete("/api/v1/movies/scrape-cache").json()
        assert cleared["deleted_rows"] >= 1

    # Verify media_cache local asset reuse avoids repeat HTTP downloads
    dl_calls = {"count": 0}
    fake_jpg = b"\xff\xd8\xff" + b"A" * 2048

    class _FakeImgResp:
        status_code = 200
        content = fake_jpg

    class _FakeImgClient:
        def __init__(self, *a, **kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get(self, url, headers=None):
            dl_calls["count"] += 1
            return _FakeImgResp()

    monkeypatch.setattr(scraper_and_subs.httpx, "Client", _FakeImgClient)
    cfg = scraper_and_subs.ScraperConfig(asset_cache_dir=str(mstore.media_cache_dir))
    dst1 = tmp_path / "p1.jpg"
    dst2 = tmp_path / "p2.jpg"
    assert scraper_and_subs._http_download("https://img.example.test/p.jpg", dst1, config=cfg, cache_subdir="posters") is True
    assert scraper_and_subs._http_download("https://img.example.test/p.jpg", dst2, config=cfg, cache_subdir="posters") is True
    assert dl_calls["count"] == 1
    assert dst1.read_bytes() == fake_jpg and dst2.read_bytes() == fake_jpg


def test_full_library_duplicates_resolve_all(tmp_path: Path):
    pic_dir = tmp_path / "pics"
    pic_dir.mkdir(parents=True)
    # Create 3 exact duplicate groups (each with 2-3 identical images -> 4 redundant total)
    for idx, color in enumerate([(10, 20, 30), (100, 150, 200), (220, 50, 80)]):
        base = pic_dir / f"IMG_{idx:03d}.jpg"
        Image.new("RGB", (180 + idx * 10, 120), color).save(base, format="JPEG", quality=92)
        raw = base.read_bytes()
        (pic_dir / f"IMG_{idx:03d} (1).jpg").write_bytes(raw)
        if idx == 0:
            (pic_dir / f"IMG_{idx:03d}_副本.jpg").write_bytes(raw)

    store = AlbumStore(tmp_path / "data")
    store.add_library(label="Pics", root_path=str(pic_dir), source_kind="camera")
    store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
    store.scan_duplicate_hashes(batch_size=500)

    app = create_album_app(store, auto_scan_on_startup=False)
    with TestClient(app) as client:
        before = client.get("/api/v1/duplicates/summary").json()
        assert before["exact_group_count"] == 3
        assert before["total_reclaimable_photos"] == 4

        # Resolve ALL duplicates across the full DB in one request (without paging/selecting!)
        res = client.post(
            "/api/v1/duplicates/resolve-all",
            json={"kind": "all", "permanent": False, "delete_paired_raw": True, "background": False},
        ).json()
        assert res["queued"] is False
        assert res["target_count"] == 4
        assert res["group_count"] == 3
        assert res["summary"]["total_reclaimable_photos"] == 0
        # All 3 clean originals must survive untouched
        remaining = client.get("/api/v1/albums/all/photos").json()["photos"]
        assert sorted(p["file_name"] for p in remaining) == ["IMG_000.jpg", "IMG_001.jpg", "IMG_002.jpg"]


def test_download_race_failover_winner_cancel_and_safe_movie_replacement(tmp_path: Path):
    mv_dir = tmp_path / "movies"
    mfolder = mv_dir / "Iron Man (2008)"
    mfolder.mkdir(parents=True)
    old_vid = mfolder / "Iron.Man.2008.720p.mkv"
    old_vid.write_bytes(b"OLD_LOW_QUALITY_DATA" * 32)
    (mfolder / "movie.nfo").write_text("<movie><title>钢铁侠</title><year>2008</year><rating>7.9</rating></movie>", encoding="utf-8")
    (mfolder / "poster.jpg").write_bytes(b"\xff\xd8\xff" + b"P" * 2048)

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("电影", str(mv_dir), "movie")
    mstore.rescan()

    mid = mstore.list_movies()["movies"][0]["movie_id"]
    mstore.set_user_marks(mid, liked=True, user_rating=9.5)
    mstore.save_watch_progress(mid, video_path=str(old_vid), position_sec=420.0, duration_sec=7560.0)

    # Start a 2-source concurrent race with 3 candidates targeting `mid` for replacement
    pushed: list[tuple[str, str]] = []
    cancelled: list[str] = []
    gid_seq = {"n": 0}

    def _fake_push(cand, save_dir):
        gid_seq["n"] += 1
        gid = f"gid_{gid_seq['n']}"
        pushed.append((gid, cand["title"]))
        return True, gid, ""

    def _fake_cancel(gid):
        cancelled.append(gid)

    staging_root = tmp_path / "staging"
    race = mstore.create_download_race(
        {
            "title": "钢铁侠",
            "target_movie_id": mid,
            "replace_mode": "manual",
            "save_dir": str(staging_root),
            "concurrency": 2,
            "min_speed_kbps": 150.0,
            "stall_timeout_sec": 60,
            "auto_cancel_others": True,
            "candidates": [
                {"title": "Iron.Man.2008.SlowSource.mkv", "magnet": "magnet:?xt=urn:btih:111", "size": "12 GB"},
                {"title": "Iron.Man.2008.2160p.HDR.Atmos.mkv", "magnet": "magnet:?xt=urn:btih:222", "size": "24 GB"},
                {"title": "Iron.Man.2008.BackupSource.mkv", "magnet": "magnet:?xt=urn:btih:333", "size": "18 GB"},
            ],
        },
        push_fn=_fake_push,
    )
    assert race["status"] == "racing"
    assert len(race["active_tasks"]) == 2
    assert [p[0] for p in pushed] == ["gid_1", "gid_2"]

    # Tick 1: After 120s, gid_1 is stalled at 10 KB/s (< 150 KB/s), gid_2 is fast at 5 MB/s -> gid_1 auto-switches to backup #3 (gid_3)!
    t_base = mstore._parse_iso_ts(race["created_at"])
    mstore.tick_download_races(
        live_tasks_override=[
            {"gid": "gid_1", "status": "active", "progress": 1.2, "download_speed": 10 * 1024, "speed_str": "10 KB/s", "size_done": "100 MB", "size_total": "12 GB"},
            {"gid": "gid_2", "status": "active", "progress": 45.0, "download_speed": 5 * 1024 * 1024, "speed_str": "5 MB/s", "size_done": "10 GB", "size_total": "24 GB"},
        ],
        push_fn=_fake_push,
        cancel_fn=_fake_cancel,
        now_ts=t_base + 120.0,
    )
    assert "gid_1" in cancelled
    assert len(pushed) == 3 and pushed[2][0] == "gid_3"
    r_mid = mstore.get_download_race(race["race_id"])
    assert r_mid["active_tasks"][0]["status"] == "switched_slow"
    assert r_mid["active_tasks"][2]["gid"] == "gid_3"

    # Tick 2: gid_2 finishes with a real 4K HDR Atmos file -> auto-cancels gid_3 & marks ready_to_replace!
    new_dir = staging_root / f"{race['race_id']}_s1"
    new_dir.mkdir(parents=True, exist_ok=True)
    new_vid = new_dir / "Iron.Man.2008.2160p.HDR.Atmos.mkv"
    new_vid.write_bytes(b"NEW_4K_HDR_ATMOS_DATA" * 64)

    mstore.tick_download_races(
        live_tasks_override=[
            {"gid": "gid_2", "status": "complete", "progress": 100.0, "download_speed": 0, "speed_str": "0 B/s", "files": [str(new_vid)], "dir": str(new_dir)},
            {"gid": "gid_3", "status": "active", "progress": 18.0, "download_speed": 1024 * 1024, "speed_str": "1 MB/s"},
        ],
        push_fn=_fake_push,
        cancel_fn=_fake_cancel,
        now_ts=t_base + 240.0,
    )
    assert "gid_3" in cancelled
    r_ready = mstore.get_download_race(race["race_id"])
    assert r_ready["status"] == "ready_to_replace"
    assert r_ready["winner_gid"] == "gid_2"

    # Apply replacement: old video moves safely into replaced_backup/, new 4K video replaces it, metadata & watch history preserved!
    rep = mstore.apply_race_replacement(race["race_id"])
    assert rep["ok"] is True
    assert not old_vid.exists()
    bak_dir = Path(rep["backup_dir"])
    assert (bak_dir / old_vid.name).is_file()
    assert (mfolder / new_vid.name).is_file()
    assert (mfolder / "movie.nfo").is_file()
    assert (mfolder / "poster.jpg").is_file()

    updated = rep["movie"]
    assert updated["title"] == "钢铁侠"
    assert updated["liked"] is True
    assert updated["user_rating"] == 9.5
    assert updated["resolution_tier"] == "4K"
    assert updated["watch"]["position_sec"] == 420.0
    assert updated["watch"]["video_path"] == str(mfolder / new_vid.name)
    assert mstore.get_download_race(race["race_id"])["status"] == "replaced"






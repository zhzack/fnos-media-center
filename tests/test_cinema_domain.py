"""Unit tests for M3a cinema domain parsing, contracts, and backwards-compatible facades."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album import extra_routes, movies  # noqa: E402
from spatial_album.cinema.contract import CinemaQuery  # noqa: E402
from spatial_album.cinema.parsing import (  # noqa: E402
    compute_movie_collections,
    extract_sequel_base,
    parse_episode_info,
    parse_iso_ts,
    parse_nfo,
    parse_season_dir,
    parse_speed_kbps,
)


def test_cinema_parsing_episode_season_and_sequels():
    # Episode parsing: S02E05, bare digits with codec guard, allow_bare=False
    assert parse_episode_info("Show.S02E05.1080p.H265.mkv") == (2, 5)
    assert parse_episode_info("[Group] Show - 08 [1080p][H.265].mp4", default_season=1, allow_bare=True) == (1, 8)
    assert parse_episode_info("Movie.2024.1080p.DVH265.mkv", default_season=1, allow_bare=True) == (1, None)
    assert parse_episode_info("Show - 03.mkv", default_season=1, allow_bare=False) == (1, None)

    # Season directory parsing: standard, Specials, and named season
    assert parse_season_dir("Season 02") == 2
    assert parse_season_dir("Specials") == 0
    assert parse_season_dir("Yama no Susume Second Season", parent_name="Yama no Susume") == 2
    assert parse_season_dir("RandomExtras") is None

    # Sequel clustering & collections (with jav exclusion)
    assert extract_sequel_base("碟中谍5：神秘国度") == "碟中谍"
    assert extract_sequel_base("向山进发 第二季") == "向山进发"
    assert extract_sequel_base("SPSC") == ""

    cols = compute_movie_collections("钢铁侠3", "Iron Man 3", "钢铁侠（系列）", category="movie")
    assert cols[0] == "钢铁侠系列"
    assert "漫威系列" in cols
    assert compute_movie_collections("钢铁侠3", "Iron Man 3", "测试系列", category="jav") == []


def test_cinema_parsing_nfo_speed_and_iso_ts(tmp_path: Path):
    good_nfo = tmp_path / "movie.nfo"
    good_nfo.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<movie>
  <title>测试电影</title>
  <originaltitle>Test Movie</originaltitle>
  <year>2024</year>
  <rating>8.46</rating>
  <runtime>123</runtime>
  <genre>科幻</genre>
  <genre>动作</genre>
  <country>日本</country>
  <director>导演甲</director>
  <actor><name>演员一</name></actor>
  <set><name>测试（系列）</name></set>
  <uniqueid type="tmdb">998877</uniqueid>
  <uniqueid type="imdb">tt1234567</uniqueid>
</movie>""",
        encoding="utf-8",
    )
    parsed = parse_nfo(good_nfo)
    assert parsed["title"] == "测试电影"
    assert parsed["original_title"] == "Test Movie"
    assert parsed["year"] == "2024"
    assert parsed["rating"] == 8.5
    assert parsed["runtime_min"] == 123
    assert parsed["genres"] == ["科幻", "动作"]
    assert parsed["actors"] == ["演员一"]
    assert parsed["tmdb_id"] == "998877"
    assert parsed["imdb_id"] == "tt1234567"

    bad_nfo = tmp_path / "broken.nfo"
    bad_nfo.write_text("<movie><broken", encoding="utf-8")
    assert parse_nfo(bad_nfo) == {}

    assert parse_speed_kbps({"download_speed": 2048}) == 2.0
    assert parse_speed_kbps({"speed_str": "2.5 MB/s"}) == 2560.0
    assert parse_speed_kbps({"speed_str": "512 KB/s"}) == 512.0
    assert parse_speed_kbps({}) == 0.0

    assert parse_iso_ts("2026-12-08T00:00:00Z") > 0
    assert parse_iso_ts("not-a-timestamp") == 0.0


def test_cinema_query_contract_and_facades(tmp_path: Path):
    lib_dir = tmp_path / "cinema_lib"
    movie_dir = lib_dir / "Sample (2024)"
    movie_dir.mkdir(parents=True)
    (movie_dir / "Sample.2024.mp4").write_bytes(b"\x00" * 128)

    mstore = movies.MovieStore(tmp_path / "album.db", tmp_path / "thumbs")
    assert isinstance(mstore, CinemaQuery)

    mstore.add_library("Cinema", str(lib_dir), "movie")
    roots = mstore.list_library_roots()
    assert str(lib_dir.resolve()) in roots
    assert mstore.movie_exists(999999) is False

    res = mstore.rescan()
    assert res["upserted"] == 1
    listed = mstore.list_movies()
    assert listed["total"] == 1
    mid = listed["movies"][0]["movie_id"]
    assert mstore.movie_exists(mid) is True
    detail = mstore.get_movie(mid)
    assert detail is not None and detail["title"] == "Sample"

    # Facade compatibility assertions
    for sym in (
        "MovieStore",
        "_parse_episode_info",
        "_extract_sequel_base",
        "_parse_nfo",
        "_compute_movie_collections",
        "POSTER_NAMES",
        "IGNORED_DIRS",
    ):
        assert hasattr(movies, sym), f"spatial_album.movies missing {sym}"

    for sym in ("register_media_center_routes", "search_network_candidates", "stream_file_with_range"):
        assert hasattr(extra_routes, sym), f"spatial_album.extra_routes missing {sym}"


def test_adopted_downloads_category_library_and_dedup(tmp_path: Path):
    mstore = movies.MovieStore(tmp_path / "album.db", tmp_path / "thumbs")
    series_dir = tmp_path / "series_lib"
    series_dir.mkdir(parents=True)
    lib_row = mstore.add_library("剧集库", str(series_dir), "series")

    class _FakePort:
        def get_aria2_tasks(self):
            bg_dir = "/vol1/@appdata/spatial_album/media_cache/bangumi_staging/bg_1/ep03"
            return {
                "success": True,
                "active": [
                    {
                        "gid": "bg_active",
                        "name": "[Group] Test Anime - 03.mkv",
                        "status": "active",
                        "dir": bg_dir,
                        "progress": 59.5,
                        "speed_str": "1.2 MB/s",
                    },
                    {
                        "gid": "ser_1",
                        "name": "Andor.S02E01.1080p.mkv",
                        "status": "active",
                        "dir": str(series_dir / "Andor"),
                        "progress": 10.0,
                        "speed_str": "2.0 MB/s",
                    },
                ],
                "waiting": [
                    {
                        "gid": "bg_dup_wait",
                        "name": "[Group] Test Anime - 03.mkv",
                        "status": "waiting",
                        "dir": bg_dir,
                        "progress": 0.0,
                        "speed_str": "0.0 B/s",
                    },
                    {
                        "gid": "mov_wait",
                        "name": "Inception.2010.2160p.mkv",
                        "status": "waiting",
                        "dir": "/vol00/movies",
                        "progress": 0.0,
                        "speed_str": "0.0 B/s",
                    },
                ],
                "stopped": [],
            }

        def get_qb_tasks(self, *, exclude_jav: bool = False):
            del exclude_jav
            return {"success": True, "tasks": []}

    mstore.bind_acquire_port(_FakePort())
    dls = mstore.list_movie_downloads(hub_base_url="")
    by_gid = {d["gid"]: d for d in dls}

    assert "bg_dup_wait" not in by_gid
    assert by_gid["bg_active"]["category"] == "anime"
    assert by_gid["bg_active"]["status"] == "downloading"
    assert by_gid["bg_active"]["save_dir"].endswith("ep03")

    assert by_gid["ser_1"]["category"] == "series"
    assert by_gid["ser_1"]["library_id"] == lib_row["library_id"]

    assert by_gid["mov_wait"]["category"] == "movie"
    assert by_gid["mov_wait"]["status"] == "queued"

"""Unit & integration tests for the native AutoBangumi engine (parser, RSS, dedup, v2 upgrade, standard rename & API)."""

from __future__ import annotations

from pathlib import Path
import sys

from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
PACKAGES_DIR = REPO_ROOT / "packages"
for p in (str(ALBUM_SERVER_DIR), str(PACKAGES_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from media_core.bangumi_parser import build_standard_anime_path, parse_bangumi_title  # noqa: E402
from spatial_album.app import create_album_app  # noqa: E402
from spatial_album.autobangumi import AutoBangumiManager, parse_rss_xml  # noqa: E402
from spatial_album.movies import MovieStore  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402


def test_fansub_title_parser_and_standard_renamer():
    p1 = parse_bangumi_title("[LoliHouse] 葬送的芙莉莲 / Sousou no Frieren - 01 [WebRip 1080p HEVC-10bit AAC][简繁日内封字幕]")
    assert p1.group_name == "LoliHouse"
    assert p1.title == "葬送的芙莉莲"
    assert p1.alt_title == "Sousou no Frieren"
    assert p1.season == 1 and p1.episode == 1 and p1.version == 1
    assert p1.resolution == "1080p" and p1.subtitle_lang == "简繁内封"
    assert p1.is_collection is False

    p2 = parse_bangumi_title("【喵萌奶茶屋】★10月新番★[推子 / Oshi no Ko][Season 2][05v2][1080p][简日双语][招募翻译]")
    assert p2.group_name == "喵萌奶茶屋"
    assert p2.title == "推子"
    assert p2.season == 2 and p2.episode == 5 and p2.version == 2
    assert p2.resolution == "1080p" and p2.subtitle_lang == "简日双语"

    p3 = parse_bangumi_title("[桜都字幕组] Re：从零开始的异世界生活 第三季 / Re:Zero 3rd Season [08][1080p][简体内嵌]")
    assert p3.group_name == "桜都字幕组"
    assert p3.season == 3 and p3.episode == 8
    assert "从零开始" in p3.title

    p4 = parse_bangumi_title("[VCB-Studio] Violet Evergarden [01-13 Fin][Ma10p_1080p][x265_flac]")
    assert p4.is_collection is True
    assert p4.episode is None
    assert p4.resolution == "1080p"

    p5 = parse_bangumi_title("[SubsPlease] Solo Leveling S2 - 03 (1080p) [ABC12345].mkv")
    assert p5.group_name == "SubsPlease"
    assert p5.title == "Solo Leveling"
    assert p5.season == 2 and p5.episode == 3

    dst = build_standard_anime_path("/anime", "Re:Zero", 2, 13, ".mkv", ep_offset=-12)
    assert dst.as_posix().endswith("/Re：Zero/Season 02/Re：Zero S02E01.mkv")

    dst_sp = build_standard_anime_path("/anime", "葬送的芙莉莲", 0, 1, ".mkv")
    assert dst_sp.as_posix().endswith("/葬送的芙莉莲/Specials/葬送的芙莉莲 S00E01.mkv")


def test_rss_xml_parsing_mikan_and_nyaa():
    mikan_xml = """<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0">
      <channel>
        <title>Mikan Project - My Bangumi</title>
        <item>
          <guid isPermaLink="false">abc1</guid>
          <link>https://mikanani.me/Home/Episode/1111111111111111111111111111111111111111</link>
          <title>[LoliHouse] 葬送的芙莉莲 / Sousou no Frieren - 01 [WebRip 1080p HEVC-10bit AAC][简繁日内封字幕]</title>
          <torrent xmlns="https://mikanani.me/0.1/">
            <contentLength>524288000</contentLength>
            <pubDate>2026-12-01T12:00:00</pubDate>
          </torrent>
          <enclosure type="application/x-bittorrent" length="524288000" url="https://mikanani.me/Download/20261201/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.torrent" />
        </item>
      </channel>
    </rss>"""
    items = parse_rss_xml(mikan_xml)
    assert len(items) == 1
    it = items[0]
    assert it["info_hash"] == "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    assert it["magnet"].startswith("magnet:?xt=urn:btih:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
    assert it["torrent_url"].endswith(".torrent")
    assert it["file_size"] == "500.0 MB"
    assert it["parsed"]["title"] == "葬送的芙莉莲"
    assert it["parsed"]["episode"] == 1


def test_autobangumi_end_to_end_poll_dedup_v2_upgrade_and_archive(tmp_path: Path):
    anime_root = tmp_path / "anime_lib"
    anime_root.mkdir(parents=True)

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("动漫番剧", str(anime_root), "anime")
    mgr: AutoBangumiManager = app.state.bangumi_mgr

    # Default save_root automatically picks the anime library!
    assert mgr.get_config()["default_save_root"] == str(anime_root.resolve())

    feed = mgr.add_feed(name="Mikan 我的追番", url="https://mikanani.me/RSS/MyBangumi?token=test", aggregate=True)
    assert feed["feed_type"] == "mikan"

    rss_wave_1 = """<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>[LoliHouse] 葬送的芙莉莲 / Sousou no Frieren - 02 [1080p][简繁内封]</title>
        <enclosure url="https://mikanani.me/Download/20261207/2222222222222222222222222222222222222222.torrent" length="510000000" />
      </item>
      <item>
        <title>[LoliHouse] 葬送的芙莉莲 / Sousou no Frieren - 01 [1080p][简繁内封]</title>
        <enclosure url="https://mikanani.me/Download/20261201/1111111111111111111111111111111111111111.torrent" length="500000000" />
      </item>
      <item>
        <title>[LoliHouse] 葬送的芙莉莲 / Sousou no Frieren - 01 [720p][简繁内封]</title>
        <enclosure url="https://mikanani.me/Download/20261201/3333333333333333333333333333333333333333.torrent" length="250000000" />
      </item>
      <item>
        <title>[VCB-Studio] 葬送的芙莉莲 [01-28 Fin][1080p]</title>
        <enclosure url="https://mikanani.me/Download/20261201/4444444444444444444444444444444444444444.torrent" length="999999999" />
      </item>
    </channel></rss>"""

    pushed: list[dict] = []
    gid_counter = {"n": 0}

    def _fake_push(payload):
        gid_counter["n"] += 1
        gid = f"bg_gid_{gid_counter['n']}"
        pushed.append({**payload, "gid": gid})
        return True, gid, ""

    def _fake_enrich(title, alt):
        return {
            "official_title": "葬送的芙莉莲",
            "poster_url": "https://img.example.test/frieren.jpg",
            "bangumi_id": "400602",
            "air_weekday": 5,
            "total_episodes": 28,
        }

    # Wave 1: auto-creates 1 rule, pushes Ep 01 & Ep 02, skips 720p & 01-28 collection
    res1 = mgr.poll_feeds(fetch_rss_fn=lambda _u: rss_wave_1, push_fn=_fake_push, enrich_fn=_fake_enrich)
    assert res1["rules_created"] == 1
    assert res1["pushed_count"] == 2
    rules = mgr.list_rules()
    assert len(rules) == 1
    assert rules[0]["official_title"] == "葬送的芙莉莲"
    assert rules[0]["air_weekday"] == 5
    assert rules[0]["group_name"] == "LoliHouse"

    # Re-polling exact same feed pushes 0 duplicates!
    res1_dup = mgr.poll_feeds(fetch_rss_fn=lambda _u: rss_wave_1, push_fn=_fake_push, enrich_fn=_fake_enrich)
    assert res1_dup["pushed_count"] == 0

    # Simulate Ep 01 finishing in staging dir with a companion .ass subtitle -> auto-rename & archive!
    ep1_item = next(it for it in mgr.list_items() if it["episode"] == 1)
    ep1_stage = Path(ep1_item["staging_dir"])
    ep1_stage.mkdir(parents=True, exist_ok=True)
    raw_mkv = ep1_stage / "[LoliHouse] Frieren - 01.mkv"
    raw_sub = ep1_stage / "[LoliHouse] Frieren - 01.zh.ass"
    raw_mkv.write_bytes(b"EP1_V1_VIDEO_BYTES" * 32)
    raw_sub.write_text("[Script Info]\nTitle: Frieren", encoding="utf-8")

    sync1 = mgr.sync_and_archive(
        live_tasks_override=[
            {"gid": ep1_item["gid"], "status": "complete", "files": [str(raw_mkv)]},
        ],
        run_auto_scrape=False,
    )
    assert sync1["archived"] == 1
    expected_mkv = anime_root / "葬送的芙莉莲" / "Season 01" / "葬送的芙莉莲 S01E01.mkv"
    expected_sub = anime_root / "葬送的芙莉莲" / "Season 01" / "葬送的芙莉莲 S01E01.zh.ass"
    assert expected_mkv.is_file()
    assert expected_sub.is_file()
    assert not raw_mkv.exists()

    # Verify Movies Wall now sees the anime cleanly!
    wall_movies = mstore.list_movies()["movies"]
    assert len(wall_movies) == 1
    assert wall_movies[0]["title"] == "葬送的芙莉莲"
    assert wall_movies[0]["videos"][0]["season"] == 1
    assert wall_movies[0]["videos"][0]["episode"] == 1

    r_after = mgr.get_rule(rules[0]["rule_id"])
    assert r_after["downloaded_episodes"] == 1
    assert r_after["latest_episode"] == 1

    # Wave 2: Ep 01v2 repack arrives -> MUST be pushed, replace v1 safely (backing up v1)!
    rss_wave_2 = """<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel>
      <item>
        <title>[LoliHouse] 葬送的芙莉莲 / Sousou no Frieren - 01v2 [1080p][简繁内封]</title>
        <enclosure url="https://mikanani.me/Download/20261208/5555555555555555555555555555555555555555.torrent" length="505000000" />
      </item>
    </channel></rss>"""
    res2 = mgr.poll_feeds(fetch_rss_fn=lambda _u: rss_wave_2, push_fn=_fake_push, enrich_fn=_fake_enrich)
    assert res2["pushed_count"] == 1

    ep1_v2 = next(it for it in mgr.list_items() if it["episode"] == 1 and it["version"] == 2)
    v2_stage = Path(ep1_v2["staging_dir"])
    v2_stage.mkdir(parents=True, exist_ok=True)
    v2_mkv = v2_stage / "[LoliHouse] Frieren - 01v2.mkv"
    v2_mkv.write_bytes(b"EP1_V2_FIXED_BYTES" * 64)

    sync2 = mgr.sync_and_archive(
        live_tasks_override=[{"gid": ep1_v2["gid"], "status": "complete", "files": [str(v2_mkv)]}],
        run_auto_scrape=False,
    )
    assert sync2["archived"] == 1
    assert expected_mkv.read_bytes() == b"EP1_V2_FIXED_BYTES" * 64
    # Old v1 was safely moved into replaced_backup/
    backups = list(mstore.replaced_backup_dir.rglob("*.mkv"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == b"EP1_V1_VIDEO_BYTES" * 32
    # Old v1 record marked `replaced`
    all_its = {it["item_id"]: it for it in mgr.list_items()}
    assert all_its[ep1_item["item_id"]]["status"] == "replaced"
    assert all_its[ep1_v2["item_id"]]["status"] == "archived"


def test_autobangumi_api_routes_and_quick_subscribe(tmp_path: Path):
    anime_root = tmp_path / "anime"
    anime_root.mkdir(parents=True)
    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    app.state.movie_store.add_library("动漫", str(anime_root), "anime")

    with TestClient(app) as client:
        ov = client.get("/api/v1/bangumi/overview").json()
        assert ov["config"]["default_downloader"] == "aria2"
        assert ov["config"]["default_rename_mode"] == "move"

        cfg = client.put(
            "/api/v1/bangumi/config",
            json={"poll_interval_min": 15, "default_downloader": "qb", "default_rename_mode": "hardlink"},
        ).json()["config"]
        assert cfg["poll_interval_min"] == 15
        assert cfg["default_downloader"] == "qb"
        assert cfg["default_rename_mode"] == "hardlink"

        # Quick-subscribe creates both Mikan RSS feed and rule in one API call
        qs = client.post(
            "/api/v1/bangumi/quick-subscribe",
            json={
                "title": "胆大党",
                "official_title": "胆大党",
                "source": "mikan",
                "bangumi_id": "467461",
                "poster_url": "https://img.example.test/dandadan.jpg",
                "air_weekday": 4,
                "poll_now": False,
            },
        ).json()
        assert qs["ok"] is True
        assert "mikanani.me" in qs["feed"]["url"]
        rid = qs["rule"]["rule_id"]
        fid = qs["feed"]["feed_id"]

        # Update rule offset & downloader
        upd = client.put(
            f"/api/v1/bangumi/rules/{rid}",
            json={"ep_offset": -12, "downloader": "aria2", "enabled": False},
        ).json()["rule"]
        assert upd["ep_offset"] == -12
        assert upd["downloader"] == "aria2"
        assert upd["enabled"] is False

        assert len(client.get("/api/v1/bangumi/rules").json()["items"]) == 1
        assert len(client.get("/api/v1/bangumi/feeds").json()["items"]) == 1

        assert client.delete(f"/api/v1/bangumi/rules/{rid}").status_code == 200
        assert client.delete(f"/api/v1/bangumi/feeds/{fid}").status_code == 200
        assert client.get("/api/v1/bangumi/rules").json()["items"] == []

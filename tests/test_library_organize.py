"""媒体库整理域的单元测试：番号规范化、半截文件闸门、计划幂等、DB 路径同步。"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album.library.apply import apply_plan, sync_db_paths  # noqa: E402
from spatial_album.library.maintenance import (  # noqa: E402
    backup_database,
    health_check_library,
    list_quarantine,
    purge_quarantine,
    quarantine_movie_card,
    restore_quarantine,
    rollback_plan,
)
from spatial_album.library.movie_planner import plan_media_reconcile  # noqa: E402
from spatial_album.library.naming import parse_jav, video_target_name  # noqa: E402
from spatial_album.library.planner import plan_inbox, plan_jav_reconcile  # noqa: E402
from spatial_album.library.series_planner import normalize_show_key, parse_episode  # noqa: E402
from spatial_album.library.stability import unstable_reason  # noqa: E402


def test_parse_jav_strips_release_prefix_and_tags():
    assert parse_jav("hhd800.com@MIDA-175.mp4") == ("MIDA", "MIDA-175", "")
    assert parse_jav("18bt.net_JUQ-589C.mp4") == ("JUQ", "JUQ-589", "")
    assert parse_jav("javbt.net_SONE-760C.mp4") == ("SONE", "SONE-760", "")
    assert parse_jav("MIDA 137ch")[1] == "MIDA-137"
    assert parse_jav("SNOS 197 60FPS FHD CH")[1:] == ("SNOS-197", "60FPS FHD CH")
    assert parse_jav("OFJE-590-A")[1:] == ("OFJE-590", "A")
    assert parse_jav("FC2-PPV-1234567")[1:] == ("FC2-PPV-1234567", "")
    assert parse_jav("Spider-Man.Brand.New.Day.2026.WEB-DL") is None


def test_video_target_name_keeps_part_and_version():
    assert video_target_name("MIDA-175", "", ".mp4") == "MIDA-175.mp4"
    assert video_target_name("OFJE-590", "A", ".mp4") == "OFJE-590-A.mp4"
    assert video_target_name("SNOS-197", "U", ".mp4") == "SNOS-197 - U.mp4"
    assert video_target_name("MIDA-137", "CH", ".mp4") == "MIDA-137.mp4"


def _touch(path: Path, size: int = 1024, age: float = 3600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"0" * size)
    stamp = time.time() - age
    os.utime(path, (stamp, stamp))


def test_unstable_reason_blocks_partial_uploads(tmp_path: Path):
    fresh = tmp_path / "fresh.mp4"
    fresh.write_bytes(b"0" * 100)
    assert "静置" in unstable_reason(fresh, settle_seconds=180)

    control = tmp_path / "half.mp4"
    _touch(control)
    (tmp_path / "half.mp4.aria2").write_bytes(b"")
    assert "控制文件" in unstable_reason(control, settle_seconds=180)

    assert "控制后缀" in unstable_reason(tmp_path / "x.mp4.part", settle_seconds=0)

    ready = tmp_path / "ready.mp4"
    _touch(ready)
    assert unstable_reason(ready, settle_seconds=180) == ""


def _build_library(root: Path) -> None:
    # 已规范的条目：唯一的视频带发布组前缀 + 一套图
    _touch(root / "MIDA" / "MIDA-175" / "hhd800.com@MIDA-175.mp4", 4096)
    _touch(root / "MIDA" / "MIDA-175" / "poster.jpg", 900)
    _touch(root / "MIDA" / "MIDA-175" / "landscape.jpg", 900)
    # 根层散落番号夹，视频还在根层
    _touch(root / "SNOS-064" / "SNOS 064.mp4", 4096)
    _touch(root / "SNOS-064" / "SNOS 064.nfo", 120)
    # 广告视频 + 垃圾文件
    _touch(root / "OFJE" / "OFJE-590" / "OFJE-590-A.mp4", 8192)
    _touch(root / "OFJE" / "OFJE-590" / "18+游戏大全(996gg.cc).mp4", 1024)
    _touch(root / "OFJE" / "OFJE-590" / "_ 1024_ a89.apk", 10)
    # 孤儿附属文件：同名番号片夹里缺 poster
    _touch(root / "MIDA" / "MIDA-612" / "MIDA-612.mp4", 4096)
    _touch(root / "MIDA-612ch-poster.jpg", 800)


def test_plan_then_apply_is_idempotent(tmp_path: Path):
    root = tmp_path / "lib"
    _build_library(root)
    cfg = {"ad_max_bytes": 300 * 1024 * 1024, "quarantine_dir": str(tmp_path / "q"), "backup_dir": str(tmp_path / "b")}
    plan = plan_jav_reconcile(root, library_id="lib", cfg=cfg)
    ops = [a.op for a in plan.actions]
    assert "quarantine" in ops
    assert any(a.src.endswith("hhd800.com@MIDA-175.mp4") for a in plan.actions)
    assert any(
        a.src.endswith("SNOS 064.mp4") and Path(a.dst).as_posix().endswith("SNOS/SNOS-064/SNOS-064.mp4")
        for a in plan.actions
    )
    assert any(a.src.endswith("MIDA-612ch-poster.jpg") and a.op == "adopt" for a in plan.actions)

    report = apply_plan(plan, db_path=None, backup_dir=cfg["backup_dir"], quarantine_dir=cfg["quarantine_dir"], prune_under=root)
    assert not report["failed"], report["failed"]
    assert (root / "MIDA" / "MIDA-175" / "MIDA-175.mp4").is_file()
    assert (root / "SNOS" / "SNOS-064" / "SNOS-064.mp4").is_file()
    assert (root / "MIDA" / "MIDA-612" / "poster.jpg").is_file()
    assert not (root / "MIDA-612ch-poster.jpg").exists()
    assert not (root / "MIDA" / "MIDA-175" / "landscape.jpg").exists()

    again = plan_jav_reconcile(root, library_id="lib", cfg=cfg)
    assert again.actions == [], [a.to_dict() for a in again.actions]


def test_sync_db_paths_moves_rows_and_watch_history(tmp_path: Path):
    db = tmp_path / "album_app.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE movies (
            movie_id INTEGER PRIMARY KEY, folder_path TEXT UNIQUE, primary_video_path TEXT,
            nfo_path TEXT, poster_path TEXT, fanart_path TEXT, video_files_json TEXT, updated_at TEXT
        );
        CREATE TABLE watch_history (movie_id INTEGER, video_path TEXT, position_sec INTEGER);
        """
    )
    conn.execute(
        "INSERT INTO movies VALUES (1, ?, ?, ?, '', '', ?, '')",
        (
            "/lib/MIDA-175",
            "/lib/MIDA-175/hhd800.com@MIDA-175.mp4",
            "/lib/MIDA-175/MIDA-175.nfo",
            json.dumps([{"name": "hhd800.com@MIDA-175.mp4", "path": "/lib/MIDA-175/hhd800.com@MIDA-175.mp4", "size": 1}]),
        ),
    )
    conn.execute("INSERT INTO watch_history VALUES (1, ?, 170)", ("/lib/MIDA-175/hhd800.com@MIDA-175.mp4",))
    conn.commit()
    conn.close()

    path_map = {
        "/lib/MIDA-175/hhd800.com@MIDA-175.mp4": "/lib/MIDA/MIDA-175/MIDA-175.mp4",
    }
    stats = sync_db_paths(db, path_map)
    assert stats["movies"] == 1
    assert stats["watch"] == 1
    conn = sqlite3.connect(db)
    folder, primary, videos = conn.execute("SELECT folder_path, primary_video_path, video_files_json FROM movies").fetchone()
    watch = conn.execute("SELECT video_path, position_sec FROM watch_history").fetchone()
    conn.close()
    assert folder == "/lib/MIDA/MIDA-175"
    assert primary == "/lib/MIDA/MIDA-175/MIDA-175.mp4"
    assert json.loads(videos)[0]["name"] == "MIDA-175.mp4"
    assert watch == ("/lib/MIDA/MIDA-175/MIDA-175.mp4", 170)


def test_parse_episode_handles_tv_anime_and_ignores_movies():
    assert parse_episode("Stranger.Things.S02E05.1080p.WEB-DL") == ("Stranger Things", "", 2, 5, False)
    assert parse_episode("[Nekomoe kissaten] Ikoku Nikki - 07 [1080p]") == ("Ikoku Nikki", "", 1, 7, True)
    assert parse_episode("[Nekomoe][Ikoku Nikki][12][1080p][JPSC]") == ("Ikoku Nikki", "", 1, 12, True)
    assert parse_episode("漫长的季节 第03集 4K") == ("漫长的季节", "", 1, 3, False)
    assert parse_episode("EP04", "Yama no Susume Second Season") == ("Yama no Susume", "", 2, 4, False)
    assert parse_episode("Blade.Runner.2049.2017.1080p.BluRay") is None
    assert parse_episode("Oppenheimer.2023.2160p") is None


def test_plan_inbox_series_offline_existing_and_conflict_guard(tmp_path: Path):
    inbox = tmp_path / "inbox"
    series_root = tmp_path / "series"
    existing_show = series_root / "怪奇物语 (2016)"
    _touch(existing_show / "Season 01" / "怪奇物语 - S01E01.mkv", 4096)
    _touch(inbox / "Stranger.Things.S01E01.1080p.mkv", 4096)
    _touch(inbox / "Stranger.Things.S01E02.1080p.mkv", 4096)

    cfg = {
        "settle_seconds": 0,
        "min_video_bytes": 100,
        "check_open_files": False,
        "inboxes": [{"path": str(inbox), "rule": "auto"}],
    }
    series_index = {
        normalize_show_key("怪奇物语"): existing_show,
        normalize_show_key("Stranger Things"): existing_show,
    }
    plan = plan_inbox(
        cfg,
        library_roots={"mov_series": str(series_root)},
        libraries=[{"library_id": "mov_series", "root_path": str(series_root), "category": "series"}],
        series_index=series_index,
        search_fn=None,
    )
    ops = {Path(a.src).name: a for a in plan.actions}
    assert ops["Stranger.Things.S01E01.1080p.mkv"].op == "hold"
    assert "已存在" in ops["Stranger.Things.S01E01.1080p.mkv"].reason
    e02 = ops["Stranger.Things.S01E02.1080p.mkv"]
    assert e02.op == "move"
    assert Path(e02.dst) == existing_show / "Season 01" / "怪奇物语 - S01E02.mkv"


def test_plan_inbox_new_anime_and_series_search_cache_and_apply(tmp_path: Path):
    inbox = tmp_path / "inbox"
    series_root = tmp_path / "series"
    anime_root = tmp_path / "anime"
    _touch(inbox / "pack" / "[LoliHouse] Frieren - 01 [1080p].mkv", 4096)
    _touch(inbox / "pack" / "[LoliHouse] Frieren - 02 [1080p].mkv", 4096)
    _touch(inbox / "UnknownShow.S01E01.mkv", 4096)

    calls: list[tuple[str, str, str]] = []

    def fake_search(title: str, year: str, media_hint: str = "movie"):
        calls.append((title, year, media_hint))
        if "frieren" in title.lower():
            return [{"title": "葬送的芙莉莲", "year": "2023", "match_score": 92, "source": "tmdb"}]
        return [{"title": "LowMatch", "year": "2020", "match_score": 45, "source": "tmdb"}]

    cfg = {
        "settle_seconds": 0,
        "min_video_bytes": 100,
        "check_open_files": False,
        "inboxes": [{"path": str(inbox), "rule": "auto"}],
    }
    plan = plan_inbox(
        cfg,
        library_roots={"mov_series": str(series_root), "mov_anime": str(anime_root)},
        libraries=[
            {"library_id": "mov_series", "root_path": str(series_root), "category": "series"},
            {"library_id": "mov_anime", "root_path": str(anime_root), "category": "anime"},
        ],
        search_fn=fake_search,
    )
    # 同一部番剧 2 集只触发 1 次搜索（含 media_hint="tv"）
    assert len([c for c in calls if "frieren" in c[0].lower()]) == 1
    assert calls[0][2] == "tv"

    by_name = {Path(a.src).name: a for a in plan.actions}
    assert by_name["UnknownShow.S01E01.mkv"].op == "hold"
    e1 = by_name["[LoliHouse] Frieren - 01 [1080p].mkv"]
    e2 = by_name["[LoliHouse] Frieren - 02 [1080p].mkv"]
    assert e1.op == "ingest" and e2.op == "ingest"
    assert Path(e1.dst) == anime_root / "葬送的芙莉莲 (2023)" / "Season 01" / "葬送的芙莉莲 - S01E01.mkv"
    assert Path(e2.dst) == anime_root / "葬送的芙莉莲 (2023)" / "Season 01" / "葬送的芙莉莲 - S01E02.mkv"

    scraped_folders: list[Path] = []

    def fake_scrape(folder: Path, video: Path, cand: dict, prev: str = ""):
        scraped_folders.append(folder)
        (folder / "tvshow.nfo").write_text("<tvshow/>", encoding="utf-8")
        return {"title": cand["title"]}

    report = apply_plan(plan, backup_dir=tmp_path / "bak", scrape_fn=fake_scrape)
    assert not report["failed"]
    assert report["ingested"] == 2
    # 两集共享同一个 show_dir，只在首集写一次 tvshow.nfo
    assert scraped_folders == [anime_root / "葬送的芙莉莲 (2023)"]
    assert (anime_root / "葬送的芙莉莲 (2023)" / "Season 01" / "葬送的芙莉莲 - S01E01.mkv").is_file()
    assert (anime_root / "葬送的芙莉莲 (2023)" / "Season 01" / "葬送的芙莉莲 - S01E02.mkv").is_file()


def test_plan_media_reconcile_handles_loose_movies_aria2_and_site_prefix(tmp_path: Path):
    root = tmp_path / "movies"
    _touch(root / "Inception.2010.1080p.mkv", 4096)
    _touch(root / "Inception.2010.1080p.srt", 120)
    _touch(root / "half.mkv", 4096)
    _touch(root / "half.mkv.aria2", 32)
    _touch(root / "Matrix (1999)" / "[4ksj.com]Matrix.1999.mkv", 4096)

    plan = plan_media_reconcile(root, library_id="mov_cinema", category="movie")
    by_src = {Path(a.src).name: a for a in plan.actions}
    assert by_src["half.mkv"].op == "quarantine"
    assert by_src["half.mkv.aria2"].op == "quarantine"
    assert by_src["Inception.2010.1080p.mkv"].op == "move"
    assert Path(by_src["Inception.2010.1080p.mkv"].dst) == root / "Inception (2010)" / "Inception.2010.1080p.mkv"
    assert by_src["Inception.2010.1080p.srt"].op == "move"
    assert by_src["[4ksj.com]Matrix.1999.mkv"].op == "rename"
    assert Path(by_src["[4ksj.com]Matrix.1999.mkv"].dst).name == "Matrix.1999.mkv"

    report = apply_plan(plan, backup_dir=tmp_path / "bak", quarantine_dir=tmp_path / "q", prune_under=root)
    assert not report["failed"]
    assert plan_media_reconcile(root, library_id="mov_cinema", category="movie").actions == []

    # 按 plan_id 回滚应恢复原位
    rb = rollback_plan(plan.plan_id, backup_dir=tmp_path / "bak", quarantine_dir=tmp_path / "q")
    assert rb["reverted"] >= 4
    assert (root / "Inception.2010.1080p.mkv").is_file()
    assert (root / "Matrix (1999)" / "[4ksj.com]Matrix.1999.mkv").is_file()


def test_health_check_backup_and_quarantine_card_restore_purge(tmp_path: Path):
    db = tmp_path / "album_app.db"
    lib_root = tmp_path / "cinema"
    f1 = lib_root / "少数派报告"
    f2 = lib_root / "异国日记_MKV"
    f3 = lib_root / "异国日记_MP4"
    _touch(f1 / "少数派报告.mkv", 2048)
    _touch(f2 / "ep01.mkv", 3072)
    _touch(f3 / "ep01.mp4", 2048)
    _touch(f3 / "poster.jpg", 500)

    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE movie_libraries (library_id TEXT PRIMARY KEY, root_path TEXT, category TEXT);
        CREATE TABLE movies (
            movie_id INTEGER PRIMARY KEY, library_id TEXT, title TEXT, original_title TEXT, year TEXT,
            folder_path TEXT, primary_video_path TEXT, poster_path TEXT, fanart_path TEXT, nfo_path TEXT,
            file_size INTEGER, resolution_tier TEXT, video_files_json TEXT, category_override TEXT, updated_at TEXT
        );
        CREATE TABLE watch_history (movie_id INTEGER, video_path TEXT, position_sec REAL);
        """
    )
    conn.execute("INSERT INTO movie_libraries VALUES ('mov_cinema', ?, 'movie')", (str(lib_root),))
    conn.execute(
        "INSERT INTO movies VALUES (1, 'mov_cinema', '围棋少年', '围棋少年', '', ?, ?, '', '', ?, 2048, '1080p', '[]', '', '')",
        (str(f1), str(f1 / "少数派报告.mkv"), str(f1 / "movie.nfo")),
    )
    conn.execute(
        "INSERT INTO movies VALUES (2, 'mov_cinema', '异国日记', 'Ikoku Nikki', '', ?, ?, '', '', '', 3072, '1080p', '[]', 'anime', '')",
        (str(f2), str(f2 / "ep01.mkv")),
    )
    conn.execute(
        "INSERT INTO movies VALUES (3, 'mov_cinema', '异国日记', 'Ikoku Nikki', '', ?, ?, ?, '', '', 2048, '1080p', '[]', 'anime', '')",
        (str(f3), str(f3 / "ep01.mp4"), str(f3 / "poster.jpg")),
    )
    conn.commit()
    conn.close()

    # 1. WAL 热备份
    bak = backup_database(db, tmp_path / "bak")
    assert Path(bak["path"]).is_file() and bak["size"] > 0

    # 2. 体检：检出 1 个错配 NFO + 1 组重复卡片 + 2 个缺海报
    report = health_check_library(db, "mov_cinema")
    assert len(report["mismatched_nfo"]) == 1
    assert report["mismatched_nfo"][0]["movie_id"] == 1
    assert len(report["duplicate_groups"]) == 1
    assert report["duplicate_groups"][0]["count"] == 2
    assert report["missing_poster_count"] == 2

    # 3. 隔离重复卡片 → 隔离区列出 → 还原 → 再隔离并清空
    qres = quarantine_movie_card(db, 2, quarantine_dir=tmp_path / "q", backup_dir=tmp_path / "bak")
    assert not f2.exists() and Path(qres["to"]).is_dir()
    qlist = list_quarantine(tmp_path / "q", backup_dir=tmp_path / "bak")
    assert qlist["count"] == 1
    assert qlist["items"][0]["original_path"] == str(f2)

    rres = restore_quarantine(tmp_path / "q", qlist["items"][0]["rel_path"], backup_dir=tmp_path / "bak", db_path=db)
    assert Path(rres["restored"]) == f2 and f2.is_dir()

    _touch(tmp_path / "q" / "20261214" / "junk.txt", 128)
    pres = purge_quarantine(tmp_path / "q", purge_all=True)
    assert pres["deleted"] >= 1 and pres["freed_bytes"] >= 128


def test_apply_quarantine_never_leaks_quarantine_path_into_movies_db(tmp_path: Path):
    """回归：隔离冗余 <code>-poster.jpg 时，DB 应回指同夹规范 poster.jpg，绝不指向隔离区。"""
    lib = tmp_path / "jav"
    folder = lib / "MIDA" / "MIDA-100"
    _touch(folder / "MIDA-100.mp4", 4096)
    _touch(folder / "poster.jpg", 900)
    _touch(folder / "MIDA-100-poster.jpg", 600)
    _touch(folder / "MIDA-100-fanart.jpg", 800)

    db = tmp_path / "album_app.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE movies (
            movie_id INTEGER PRIMARY KEY, folder_path TEXT UNIQUE, primary_video_path TEXT,
            nfo_path TEXT, poster_path TEXT, fanart_path TEXT, video_files_json TEXT, updated_at TEXT
        );
        CREATE TABLE watch_history (movie_id INTEGER, video_path TEXT, position_sec REAL);
        """
    )
    conn.execute(
        "INSERT INTO movies VALUES (1, ?, ?, '', ?, ?, '[]', '')",
        (str(folder), str(folder / "MIDA-100.mp4"), str(folder / "MIDA-100-poster.jpg"), str(folder / "MIDA-100-fanart.jpg")),
    )
    conn.commit()
    conn.close()

    plan = plan_jav_reconcile(lib, library_id="jav", cfg={})
    qdir = tmp_path / "quarantine"
    report = apply_plan(plan, db_path=db, backup_dir=tmp_path / "bak", quarantine_dir=qdir)
    assert not report["failed"]

    conn = sqlite3.connect(db)
    poster_path, fanart_path = conn.execute("SELECT poster_path, fanart_path FROM movies WHERE movie_id=1").fetchone()
    conn.close()
    assert not Path(poster_path).resolve().is_relative_to(qdir.resolve())
    assert not Path(fanart_path).resolve().is_relative_to(qdir.resolve())
    assert Path(poster_path) == folder / "poster.jpg"
    assert Path(fanart_path) == folder / "fanart.jpg"


def test_hide_jav_and_watch_history_cleanup_on_card_quarantine(tmp_path: Path):
    """回归：exclude_jav=True 必须屏蔽 JAV 体检与隔离；删除卡片须同步清理 watch_history。"""
    db = tmp_path / "album_app.db"
    jav_dir = tmp_path / "jav" / "MIDA" / "MIDA-200"
    mov_dir = tmp_path / "mov" / "TestMovie"
    _touch(jav_dir / "MIDA-200.mp4", 4096)
    _touch(mov_dir / "TestMovie.mkv", 4096)

    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE movie_libraries (library_id TEXT PRIMARY KEY, root_path TEXT, category TEXT);
        CREATE TABLE movies (
            movie_id INTEGER PRIMARY KEY, library_id TEXT, title TEXT, original_title TEXT, year TEXT,
            folder_path TEXT, primary_video_path TEXT, poster_path TEXT, fanart_path TEXT, nfo_path TEXT,
            file_size INTEGER, resolution_tier TEXT, video_files_json TEXT, category_override TEXT, updated_at TEXT
        );
        CREATE TABLE watch_history (movie_id INTEGER, video_path TEXT, position_sec REAL);
        CREATE TABLE playlist_items (movie_id INTEGER, added_at TEXT);
        """
    )
    conn.execute("INSERT INTO movie_libraries VALUES ('lib_jav', ?, 'jav')", (str(tmp_path / "jav"),))
    conn.execute("INSERT INTO movie_libraries VALUES ('lib_mov', ?, 'movie')", (str(tmp_path / "mov"),))
    conn.execute(
        "INSERT INTO movies VALUES (10, 'lib_jav', 'MIDA-200', 'MIDA-200', '', ?, ?, '', '', '', 4096, '', '[]', '', '')",
        (str(jav_dir), str(jav_dir / "MIDA-200.mp4")),
    )
    conn.execute(
        "INSERT INTO movies VALUES (11, 'lib_mov', 'TestMovie', 'TestMovie', '', ?, ?, '', '', '', 4096, '', '[]', '', '')",
        (str(mov_dir), str(mov_dir / "TestMovie.mkv")),
    )
    conn.execute("INSERT INTO watch_history VALUES (11, ?, 99)", (str(mov_dir / "TestMovie.mkv"),))
    conn.execute("INSERT INTO playlist_items VALUES (11, '2026-12-14')")
    conn.commit()
    conn.close()

    hl = health_check_library(db, None, exclude_jav=True)
    assert hl["total_checked"] == 1
    assert all(x["movie_id"] != 10 for x in hl["missing_poster"])

    try:
        quarantine_movie_card(db, 10, quarantine_dir=tmp_path / "q", exclude_jav=True)
        assert False, "expected FileNotFoundError when exclude_jav=True"
    except FileNotFoundError:
        pass

    quarantine_movie_card(db, 11, quarantine_dir=tmp_path / "q", exclude_jav=True)
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM watch_history WHERE movie_id=11").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM playlist_items WHERE movie_id=11").fetchone()[0] == 0
    conn.close()


def test_open_sqlite_pragmas_and_security_middleware_and_async_apply(tmp_path: Path, monkeypatch):
    """P1：验证统一 SQLite 工厂 PRAGMA、CORS/跨站写拦截、可选 API Token 与 library/apply 异步任务。"""
    from fastapi.testclient import TestClient
    from spatial_album.app import create_album_app
    from spatial_album.platform.db import open_sqlite
    from spatial_album.platform.security import is_origin_allowed
    from spatial_album.store import AlbumStore

    # 1. 统一 SQLite 连接工厂 PRAGMA
    probe_db = tmp_path / "probe.db"
    conn = open_sqlite(probe_db)
    try:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
        assert conn.execute("PRAGMA busy_timeout").fetchone()[0] >= 15000
    finally:
        conn.close()

    # 2. Origin 白名单判定
    assert is_origin_allowed("http://192.168.68.146:8899")
    assert is_origin_allowed("http://localhost:5173")
    assert is_origin_allowed("http://100.88.1.2:8810")
    assert not is_origin_allowed("https://evil.example.com")

    # 3. 跨站写拦截 + 可选 Token + async_mode 走 TaskManager
    app = create_album_app(AlbumStore(tmp_path / "data"))
    client = TestClient(app)

    # 恶意外部 Origin 发起 POST 应被 403 拦截
    r_bad = client.post(
        "/api/v1/library/quarantine/purge",
        json={"purge_all": True},
        headers={"Origin": "https://evil.example.com"},
    )
    assert r_bad.status_code == 403

    # 合法局域网 Origin 正常放行
    r_ok = client.post(
        "/api/v1/library/quarantine/purge",
        json={"rel_paths": []},
        headers={"Origin": "http://192.168.68.146:8899"},
    )
    assert r_ok.status_code == 200

    # 启用 SPATIAL_ALBUM_API_TOKEN 后，无令牌 401、带正确 Bearer 令牌 200
    monkeypatch.setenv("SPATIAL_ALBUM_API_TOKEN", "secret-lan-token")
    assert client.post("/api/v1/library/quarantine/purge", json={"rel_paths": []}).status_code == 401
    assert (
        client.post(
            "/api/v1/library/quarantine/purge",
            json={"rel_paths": []},
            headers={"Authorization": "Bearer secret-lan-token"},
        ).status_code
        == 200
    )
    monkeypatch.delenv("SPATIAL_ALBUM_API_TOKEN", raising=False)

    # 4. library/apply async_mode=True 提交 TaskManager 并可轮询至 done
    lib_root = tmp_path / "cinema"
    _touch(lib_root / "Inception.2010.mkv", 4096)
    p_res = client.post("/api/v1/library/plan", json={"mode": "reconcile", "root": str(lib_root)})
    assert p_res.status_code == 200
    plan_id = p_res.json()["plan_id"]

    a_res = client.post("/api/v1/library/apply", json={"plan_id": plan_id, "async_mode": True})
    assert a_res.status_code == 200
    body = a_res.json()
    assert body["async"] is True
    task_id = body["task"]["task_id"]

    final_task = None
    for _ in range(40):
        tr = client.get(f"/api/v1/tasks/{task_id}")
        assert tr.status_code == 200
        final_task = tr.json()["task"]
        if final_task["status"] != "running":
            break
        time.sleep(0.05)
    assert final_task is not None and final_task["status"] == "done"


def test_bt_promo_stubs_and_appledouble_filtered_in_reconcile_and_scanner(tmp_path: Path):
    """BT 站点广告占位文件（如 HDBTHD .MP4/.DOC）与 macOS `._*` 文件应被隔离/忽略，不误伤带前缀正片。"""
    from media_core.titles import is_promo_ad_filename
    from spatial_album.cinema.scanner import _is_incomplete_video

    promo_mp4 = "【更多无水印蓝光原盘请访问 www.HDBTHD.com】【更多无水印蓝光原盘请访问 www.HDBTHD.com】.MP4"
    promo_doc = "【更多无水印蓝光电影请访问 www.HDBTHD.com】【更多无水印蓝光电影请访问 www.HDBTHD.com】.DOC"
    real_prefixed = "【高清影视之家发布 www.HDBTHD.com】乐高复仇者联盟：红色代码.2023.mkv"

    assert is_promo_ad_filename(promo_mp4) is True
    assert is_promo_ad_filename("【www.example.com】.mkv") is True
    assert is_promo_ad_filename("._Ready.Player.One.2018.mkv") is True
    assert is_promo_ad_filename(real_prefixed) is False

    root = tmp_path / "movies"
    film_dir = root / "Lego.2023"
    _touch(film_dir / real_prefixed, 1024 * 1024)
    _touch(film_dir / promo_mp4, 2048)
    _touch(film_dir / promo_doc, 512)
    _touch(film_dir / "._Ready.Player.One.2018.mkv", 4096)

    assert _is_incomplete_video(film_dir / promo_mp4) is True
    assert _is_incomplete_video(film_dir / "._Ready.Player.One.2018.mkv") is True
    assert _is_incomplete_video(film_dir / real_prefixed) is False

    plan = plan_media_reconcile(root, library_id="mov_test", category="movie")
    q_names = {Path(a.src).name for a in plan.actions if a.op == "quarantine"}
    assert promo_mp4 in q_names
    assert promo_doc in q_names
    assert "._Ready.Player.One.2018.mkv" in q_names
    assert real_prefixed not in q_names

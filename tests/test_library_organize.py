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
from spatial_album.library.naming import parse_jav, video_target_name  # noqa: E402
from spatial_album.library.planner import plan_jav_reconcile  # noqa: E402
from spatial_album.library.stability import unstable_reason  # noqa: E402


def test_parse_jav_strips_release_prefix_and_tags():
    assert parse_jav("hhd800.com@MIDA-175.mp4") == ("MIDA", "MIDA-175", "")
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
        "/lib/MIDA-175": "/lib/MIDA/MIDA-175",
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

"""Unit tests for AutoBangumi archive integrity & cross-extension replacement guard."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album.autobangumi import AutoBangumiManager  # noqa: E402
from spatial_album.bangumi import archive_guard  # noqa: E402
from spatial_album.movies import MovieStore  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402


def test_has_incomplete_download_marker_and_verify_playable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stage = tmp_path / "stage"
    stage.mkdir()
    vid = stage / "ep01.mp4"
    vid.write_bytes(b"\x00" * 512)
    marker = stage / "ep01.mp4.aria2"
    marker.write_bytes(b"ctrl")

    assert archive_guard.has_incomplete_download_marker(stage) is True
    ok, reason = archive_guard.verify_video_playable(vid, min_probe_bytes=0)
    assert ok is False and ".aria2" in reason

    marker.unlink()
    assert archive_guard.has_incomplete_download_marker(stage) is False

    # Simulate ffprobe failure (e.g. moov atom not found)
    monkeypatch.setattr(archive_guard.shutil, "which", lambda _name: "/usr/bin/ffprobe")
    monkeypatch.setattr(archive_guard, "run_ffprobe_json", lambda *a, **kw: None)
    ok_bad, reason_bad = archive_guard.verify_video_playable(vid, min_probe_bytes=0)
    assert ok_bad is False and "ffprobe" in reason_bad

    # Simulate valid video + duration
    monkeypatch.setattr(
        archive_guard,
        "run_ffprobe_json",
        lambda *a, **kw: {
            "format": {"duration": "720.5"},
            "streams": [{"codec_type": "video", "codec_name": "h264"}],
        },
    )
    ok_good, _ = archive_guard.verify_video_playable(vid, min_probe_bytes=0)
    assert ok_good is True


def test_backup_same_stem_videos_moves_cross_extension_older_file(tmp_path: Path) -> None:
    season_dir = tmp_path / "Anime" / "Season 01"
    season_dir.mkdir(parents=True)
    old_mp4 = season_dir / "Anime S01E01.mp4"
    old_mp4.write_bytes(b"corrupt-mp4")
    src_mkv = tmp_path / "stage" / "ep01.mkv"
    src_mkv.parent.mkdir(parents=True)
    src_mkv.write_bytes(b"good-mkv")

    dst_mkv = season_dir / "Anime S01E01.mkv"
    bak_dir = tmp_path / "replaced_backup" / "test_bak"
    moved = archive_guard.backup_same_stem_videos(dst_mkv, src_mkv, bak_dir, {".mp4", ".mkv"})

    assert old_mp4 in moved
    assert not old_mp4.exists()
    assert (bak_dir / "Anime S01E01.mp4").is_file()


def test_sync_and_archive_blocks_when_aria2_marker_present(tmp_path: Path) -> None:
    lib_dir = tmp_path / "anime"
    lib_dir.mkdir()
    store = AlbumStore(tmp_path / "data")
    mstore = MovieStore(store.db_path, store.thumbs_dir)
    mstore.add_library("Anime", str(lib_dir), "anime")
    mgr = AutoBangumiManager(store, mstore)

    rule = mgr.create_rule({"official_title": "Test Show", "raw_title": "Test Show", "save_root": str(lib_dir)})
    stage = mgr.staging_root / rule["rule_id"] / "it_1"
    stage.mkdir(parents=True)
    (stage / "Test.mp4").write_bytes(b"incomplete" * 20)
    (stage / "Test.mp4.aria2").write_bytes(b"ctrl")

    with mgr._lock, mgr._connect() as conn:
        conn.execute(
            """
            INSERT INTO bangumi_items
            (item_id, rule_id, raw_title, season, episode, staging_dir, status, created_at, updated_at)
            VALUES (?, ?, ?, 1, 1, ?, 'downloading', '2026-12-08T00:00:00Z', '2026-12-08T00:00:00Z')
            """,
            ("it_1", rule["rule_id"], "[Group] Test - 01", str(stage)),
        )

    # Disappeared from live tasks, but .aria2 marker still exists -> must NOT archive!
    res = mgr.sync_and_archive(live_tasks_override=[], run_auto_scrape=False)
    assert res["archived"] == 0
    assert not (lib_dir / "Test Show" / "Season 01").exists()

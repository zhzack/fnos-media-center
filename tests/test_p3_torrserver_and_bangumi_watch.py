"""Tests for P3 TorrServer torrent streaming proxy and Bangumi wall direct watch links."""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

from fastapi.testclient import TestClient
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
for _p in (str(ALBUM_SERVER_DIR), str(REPO_ROOT / "packages")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from spatial_album.acquire import torrserver_client  # noqa: E402
from spatial_album.app import create_album_app  # noqa: E402
from spatial_album.autobangumi import AutoBangumiManager  # noqa: E402
from spatial_album.movies import MovieStore  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402


class _FakeResp:
    def __init__(self, *, status_code: int = 200, text: str = "", json_data: Any = None, content: bytes = b""):
        self.status_code = status_code
        self.text = text or ("" if json_data is None else "{}")
        self._json = json_data
        self.content = content or self.text.encode("utf-8")
        self.headers: dict[str, str] = {}

    def json(self) -> Any:
        return self._json

    def iter_content(self, chunk_size: int = 65536):
        yield self.content

    def close(self) -> None:
        return None


def test_torrserver_hash_validation_and_prepare_drop(monkeypatch):
    valid_hex = "A" * 40
    assert torrserver_client.validate_info_hash(valid_hex) == "a" * 40
    assert torrserver_client.validate_info_hash("MFRGGZDFMZTWQ2LKNNWG23TPOBYXE43U") == "mfrggzdfmztwq2lknnwg23tpobyxe43u"

    for bad in ("", "not-a-hash", "http://127.0.0.1:8095/shutdown", "../etc/passwd", "abc123"):
        with pytest.raises(ValueError):
            torrserver_client.validate_info_hash(bad)

    calls: list[tuple[str, str, Any]] = []

    class _FakeLocalSess:
        trust_env = True

        def get(self, url: str, timeout: int = 5):
            calls.append(("GET", url, None))
            return _FakeResp(text="MatriX.135")

        def post(self, url: str, json: Any = None, files: Any = None, data: Any = None, timeout: int = 8):
            calls.append(("POST", url, json or data))
            if files is not None:
                return _FakeResp(json_data={"hash": "b" * 40})
            act = (json or {}).get("action")
            if act == "add":
                return _FakeResp(json_data={"hash": "a" * 40})
            if act == "get":
                h = (json or {}).get("hash") or "a" * 40
                return _FakeResp(
                    json_data={
                        "hash": h,
                        "title": "Frieren",
                        "stat": 3,
                        "stat_string": "Torrent working",
                        "active_peers": 6,
                        "total_peers": 12,
                        "download_speed": 2048000,
                        "loaded_size": 1024000,
                        "torrent_size": 512000000,
                        "file_stats": [
                            {"id": 1, "path": "Frieren/cover.jpg", "length": 120000},
                            {"id": 2, "path": "Frieren/[LoliHouse] Frieren - 01 [1080p][HEVC-10bit].mkv", "length": 510000000},
                        ],
                    }
                )
            return _FakeResp(json_data={"ok": True})

    monkeypatch.setattr(torrserver_client.requests, "Session", lambda: _FakeLocalSess())
    monkeypatch.setattr(
        torrserver_client.requests,
        "get",
        lambda url, proxies=None, timeout=8, headers=None: _FakeResp(content=b"d8:announce0:e"),
    )

    ok, _ms, msg = torrserver_client.test_torrserver_connection({"host": "http://127.0.0.1:8095"})
    assert ok is True and "MatriX.135" in msg

    prep_tor = torrserver_client.prepare_torrserver_stream(
        {"host": "http://127.0.0.1:8095", "enabled": True},
        torrent_url="https://mikanani.me/Download/test.torrent",
        magnet="magnet:?xt=urn:btih:" + "a" * 40,
        title="Frieren 01",
    )
    assert prep_tor["hash"] == "b" * 40
    assert prep_tor["ready"] is True
    assert prep_tor["default_file_index"] == 2
    assert prep_tor["files"][1]["suggested_transcode"] is True

    prep_mag = torrserver_client.prepare_torrserver_stream(
        {"host": "http://127.0.0.1:8095", "enabled": True},
        magnet="magnet:?xt=urn:btih:" + "a" * 40,
        title="Frieren Mag",
    )
    assert prep_mag["hash"] == "a" * 40

    dropped = torrserver_client.drop_torrserver_torrent({"host": "http://127.0.0.1:8095"}, "A" * 40)
    assert dropped["success"] is True and dropped["hash"] == "a" * 40
    assert any(c[2] == {"action": "drop", "hash": "a" * 40} for c in calls)
    assert any(c[2] == {"action": "rem", "hash": "a" * 40} for c in calls)


def test_torrserver_routes_and_bangumi_rules_local_movie_link(tmp_path: Path, monkeypatch):
    anime_root = tmp_path / "anime"
    show_dir = anime_root / "葬送的芙莉莲" / "Season 01"
    show_dir.mkdir(parents=True)
    (show_dir / "葬送的芙莉莲 S01E01.mp4").write_bytes(b"MP4DATA" * 64)

    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    mstore: MovieStore = app.state.movie_store
    mstore.add_library("动漫", str(anime_root), "anime")
    mstore.rescan()
    movies = mstore.list_movies()["movies"]
    assert len(movies) == 1
    expected_mid = movies[0]["movie_id"]

    app.state.bangumi_mgr.create_rule(
        {"official_title": "葬送的芙莉莲", "raw_title": "葬送的芙莉莲", "season": 1},
        auto_enrich=False,
    )

    with TestClient(app) as client:
        # 1. Bangumi rules list must attach local_movie_id & in_library
        r_rules = client.get("/api/v1/bangumi/rules")
        assert r_rules.status_code == 200
        rule = r_rules.json()["items"][0]
        assert rule["in_library"] is True
        assert rule["local_movie_id"] == expected_mid

        # 2. Invalid hash must be rejected cleanly with 400 (SSRF guard)
        r_bad = client.get("/api/v1/acquire/torrserver/stream?hash=http://evil&index=1")
        assert r_bad.status_code == 400

        r_drop_bad = client.post("/api/v1/acquire/torrserver/drop", json={"hash": "../../bad"})
        assert r_drop_bad.status_code == 400

        # 3. Direct stream proxy passes bytes cleanly
        fake_upstream = _FakeResp(status_code=206, content=b"FAKEVIDEOSTREAM")
        fake_upstream.headers = {"Content-Type": "video/mp4", "Content-Range": "bytes 0-14/15", "Content-Length": "15"}
        monkeypatch.setattr("spatial_album.acquire.routes.requests.get", lambda *args, **kwargs: fake_upstream)
        r_stream = client.get(f"/api/v1/acquire/torrserver/stream?hash={'c' * 40}&index=1")
        assert r_stream.status_code == 206
        assert r_stream.content == b"FAKEVIDEOSTREAM"

        # 4. Prepare & status routes wire through AcquireService
        monkeypatch.setattr(
            app.state.acquire_svc,
            "torrserver_prepare",
            lambda payload, exclude_jav=None: {"success": True, "hash": "d" * 40, "ready": True, "files": []},
        )
        r_prep = client.post("/api/v1/acquire/torrserver/prepare", json={"magnet": f"magnet:?xt=urn:btih:{'d' * 40}"})
        assert r_prep.status_code == 200 and r_prep.json()["hash"] == "d" * 40


def test_backfill_detects_archived_episode_missing_on_disk(tmp_path: Path):
    anime_root = tmp_path / "anime"
    show_dir = anime_root / "鼠标光标" / "Season 01"
    show_dir.mkdir(parents=True)
    e02_file = show_dir / "鼠标光标 S01E02.mp4"
    e02_file.write_bytes(b"EP2_OK" * 32)
    e01_missing = show_dir / "鼠标光标 S01E01.mp4"

    app = create_album_app(AlbumStore(tmp_path / "data"), auto_scan_on_startup=False)
    mgr: AutoBangumiManager = app.state.bangumi_mgr
    mgr.update_config({"default_save_root": str(anime_root), "default_downloader": "qb"})
    rule = mgr.create_rule({"official_title": "鼠标光标", "raw_title": "鼠标光标", "season": 1, "downloader": "qb"}, auto_enrich=False)
    rid = rule["rule_id"]
    now = "2026-12-08T10:00:00+00:00"
    with mgr._lock, mgr._connect() as conn:
        for iid, ep, tp in (("it_e1_lost", 1, str(e01_missing)), ("it_e2_ok", 2, str(e02_file))):
            conn.execute(
                """
                INSERT INTO bangumi_items (
                    item_id, rule_id, feed_id, raw_title, torrent_url, magnet, info_hash,
                    season, episode, version, downloader, gid, staging_dir, target_path,
                    status, error_msg, created_at, updated_at
                ) VALUES (?, ?, '', ?, '', '', ?, 1, ?, 1, 'aria2', ?, '', ?, 'archived', '', ?, ?)
                """,
                (iid, rid, f"Cursor E{ep:02d}", iid[-4:].upper() * 10, ep, f"g{ep}", tp, now, now),
            )
        mgr._refresh_rule_counters(conn, rid)

    dry = mgr.backfill_missing(dry_run=True, live_snapshot_override=([], {"qb"}))
    assert dry["orphans_cleaned"] == 1 and dry["missing_found"] == 1
    assert dry["details"][0]["missing_episodes"] == [1]

    sample_rss = """<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel><item>
      <title>[LoliHouse] 鼠标光标 - 01 [1080p][简日内嵌]</title>
      <enclosure url="magnet:?xt=urn:btih:eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee" length="1" />
    </item></channel></rss>"""

    res = mgr.backfill_missing(
        dry_run=False,
        live_snapshot_override=([], {"qb"}),
        fetch_rss_fn=lambda _u: sample_rss,
        push_fn=lambda p: (True, f"qb_{p['hash'][:8]}", ""),
    )
    assert res["pushed_count"] == 1 and res["unresolved"] == []
    updated_rule = mgr.get_rule(rid)
    assert updated_rule is not None and updated_rule["downloaded_episodes"] == 1

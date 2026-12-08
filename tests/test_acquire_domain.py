"""Unit and integration tests for M3b spatial_album.acquire domain and in-process cutover."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from typing import Any

from fastapi.testclient import TestClient
import httpx
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
HUB_APP_PY = REPO_ROOT / "apps" / "hub" / "app" / "server" / "app.py"
for _p in (str(ALBUM_SERVER_DIR), str(REPO_ROOT / "packages")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from spatial_album.acquire import AcquirePort, AcquireService, is_inproc_hub_url  # noqa: E402
from spatial_album.acquire import aria2_client, qb_client  # noqa: E402
from spatial_album.acquire.config import AcquireConfigStore  # noqa: E402
from spatial_album.acquire.search_jav import JavMagnetSearcher, TorrentItem, classify_input, is_jav_code  # noqa: E402
from spatial_album.acquire.search_movie import analyze_title, build_magnet, parse_nyaa_size  # noqa: E402
from spatial_album.app import create_album_app  # noqa: E402
from spatial_album.store import AlbumStore  # noqa: E402


def _load_hub_module():
    spec = importlib.util.spec_from_file_location("fnos_hub_m3b_test", HUB_APP_PY)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_acquire_pure_parsing_scoring_and_formatters():
    res, tags, is_zh = analyze_title("Dune.Part.Two.2024.2160p.WEB-DL.DV.Atmos.x265.CHS")
    assert res == "4K"
    assert is_zh is True
    for expected in ("WEB-DL", "DV", "Atmos", "x265", "中字/国语"):
        assert expected in tags

    assert parse_nyaa_size("2.5 GiB") == int(2.5 * 1024**3)
    assert parse_nyaa_size("bad") == 0
    mag = build_magnet("0123456789ABCDEF0123456789ABCDEF01234567", "Sample Movie")
    assert mag.startswith("magnet:?xt=urn:btih:0123456789ABCDEF")

    assert is_jav_code("SSIS-123") is True
    assert is_jav_code("FC2-PPV-1234567") is True
    assert is_jav_code("Inception 2010") is False
    assert classify_input("SSIS-123") == ("jav", ["SSIS-123"])
    assert classify_input("SSIS-123 ABC-001")[0] == "jav_batch"
    assert classify_input("https://example.com/page")[0] == "url"
    assert classify_input("星际穿越 2014")[0] == "movie"

    items = [
        TorrentItem("SSIS-123", "SSIS-123 无码 中字", "a" * 40, "magnet:a", 0, 1, 100, "4 GB", "", is_chinese=True, is_uncensored=True),
        TorrentItem("SSIS-123", "SSIS-123 中字", "b" * 40, "magnet:b", 25, 3, 50, "5 GB", "", is_chinese=True, is_uncensored=False),
        TorrentItem("SSIS-123", "SSIS-123 raw", "c" * 40, "magnet:c", 30, 5, 20, "3 GB", "", is_chinese=False, is_uncensored=False),
    ]
    ranked = JavMagnetSearcher().score_and_sort(items, prefer_zh=True, prefer_un=False)
    assert ranked[0].info_hash == "b" * 40
    assert ranked[-1].info_hash == "a" * 40  # zero-seeder penalized below live seeds

    assert aria2_client.format_bytes(1536) == "1.50 KB"
    assert aria2_client.format_speed(2048 * 1024) == "2.0 MB/s"
    assert is_inproc_hub_url("") is True
    assert is_inproc_hub_url("internal") is True
    assert is_inproc_hub_url("http://127.0.0.1:8090") is False


def test_acquire_config_legacy_import_is_idempotent(tmp_path: Path):
    legacy = tmp_path / "legacy_organizer"
    (legacy / "history").mkdir(parents=True)
    (legacy / "config.json").write_text(
        json.dumps({"search": {"proxy": "http://127.0.0.1:7897", "min_seeders": 3}}, ensure_ascii=False),
        encoding="utf-8",
    )
    (legacy / "history" / "movie_history.csv").write_text("检索时间,电影标题\n2026-01-01,TestMovie\n", encoding="utf-8-sig")
    (legacy / "history" / "all_history.csv").write_text("检索时间,番号\n2026-01-01,SSIS-123\n", encoding="utf-8-sig")
    (legacy / "magnets.txt").write_text("magnet:?xt=urn:btih:1111\n", encoding="utf-8")

    data_dir = tmp_path / "album_data"
    cfg_store = AcquireConfigStore(data_dir, legacy_dir=legacy)
    first = cfg_store.import_legacy_if_needed()
    assert first["imported_config"] is True
    assert set(first["imported_files"]) >= {"movie_history.csv", "all_history.csv", "magnets.txt"}
    loaded = cfg_store.load()
    assert loaded["search"]["proxy"] == "http://127.0.0.1:7897"
    assert loaded["search"]["min_seeders"] == 3
    assert "nyaa" in loaded["indexers"]

    # Mutate acquire config and history, re-run import: must NEVER overwrite existing files
    cfg_store.patch({"search": {"min_seeders": 9}})
    (cfg_store.history_dir / "movie_history.csv").write_text("custom-edited\n", encoding="utf-8")
    second = cfg_store.import_legacy_if_needed()
    assert second["imported_config"] is False
    assert second["imported_files"] == []
    assert cfg_store.load()["search"]["min_seeders"] == 9
    assert (cfg_store.history_dir / "movie_history.csv").read_text(encoding="utf-8") == "custom-edited\n"


def test_acquire_routes_hide_jav_tools_and_mocked_downloaders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    svc: AcquireService = app.state.acquire_svc
    assert isinstance(svc, AcquirePort)

    # Mock aria2 RPC + qb HTTP inside acquire service
    monkeypatch.setattr(svc.aria2, "get_tasks", lambda: {
        "success": True,
        "global_speed": "5.0 MB/s",
        "active": [{"gid": "g100", "name": "Test.2024.1080p", "status": "active", "progress": 55.0, "speed_str": "5.0 MB/s"}],
        "waiting": [],
        "stopped": [],
    })
    monkeypatch.setattr(svc.aria2, "add_uri", lambda magnet, save_dir, title="": {"success": True, "gid": "g999", "dir": save_dir})
    monkeypatch.setattr(svc.aria2, "task_action", lambda action, gid: {"success": True, "action": action, "gid": gid})
    monkeypatch.setattr(qb_client, "requests", SimpleNamespace(Session=lambda: SimpleNamespace()))
    import spatial_album.acquire.service as acquire_svc_mod

    monkeypatch.setattr(acquire_svc_mod, "fetch_qb_tasks", lambda cfg, exclude_jav=False: {
        "success": True,
        "tasks": [] if exclude_jav else [{"hash": "H1", "name": "SSIS-001", "status": "active", "progress": 20.0, "category": "jav"}],
    })
    monkeypatch.setattr(acquire_svc_mod, "push_to_qbittorrent", lambda magnets, **kw: True)

    with TestClient(app) as client:
        assert client.get("/api/v1/acquire/health").json()["mode"] == "inproc"
        assert client.get("/api/v1/acquire/paths").json()["success"] is True
        cfg_get = client.get("/api/v1/acquire/config").json()
        assert cfg_get["success"] is True and cfg_get["config"]["hide_jav"] is False

        # Config sync with hide_jav -> enforces JAV blocks on /search, /parse_codes, /history
        client.post("/api/v1/acquire/config", json={"patch": {"hide_jav": True}})
        assert store.get_settings()["hide_jav"] is True
        assert client.post("/api/v1/acquire/search", json={"query": "SSIS-123", "type": "jav"}).json()["success"] is False
        assert client.post("/api/v1/acquire/parse_codes", json={"text": "SSIS-123"}).json()["success"] is False
        hist = client.get("/api/v1/acquire/history").json()
        assert hist["success"] is True and hist["javs"] == []

        # clean_junk + compare_videos scan & delete
        work = tmp_path / "clean_target"
        sub = work / "empty_sub"
        sub.mkdir(parents=True)
        junk = work / "._junk.mp4"
        junk.write_bytes(b"1234")
        dry = client.post("/api/v1/acquire/clean_junk", json={"dir": str(work), "dry_run": True}).json()
        assert dry["junk_count"] == 1 and dry["empty_dirs"] == 1 and junk.exists()
        real = client.post("/api/v1/acquire/clean_junk", json={"dir": str(work), "dry_run": False}).json()
        assert real["junk_count"] == 1 and not junk.exists() and not sub.exists()

        dup_dir = tmp_path / "dup_scan"
        dup_dir.mkdir()
        f_big = dup_dir / "Sample.Movie.2024.2160p.mkv"
        f_small = dup_dir / "Sample.Movie.2024.720p.mkv"
        f_big.write_bytes(b"a" * 400)
        f_small.write_bytes(b"b" * 100)
        scan = client.post("/api/v1/acquire/compare_videos/scan", json={"dirs": [str(dup_dir)], "include_non_jav": True}).json()
        assert scan["group_count"] == 1
        d_res = client.post("/api/v1/acquire/compare_videos/delete", json={"paths": [str(f_small)], "roots": [str(dup_dir)]}).json()
        assert d_res["deleted_count"] == 1 and not f_small.exists() and f_big.exists()

        # Aria2 + qB endpoints
        dl = client.post("/api/v1/acquire/download", json={"magnet": "magnet:?xt=urn:btih:aaa", "title": "TestMovie", "dir": str(tmp_path)}).json()
        assert dl["gid"] == "g999"
        assert client.get("/api/v1/acquire/tasks").json()["active"][0]["gid"] == "g100"
        assert client.post("/api/v1/acquire/task_action", json={"action": "pause", "gid": "g100"}).json()["success"] is True
        assert client.get("/api/v1/acquire/qb_tasks").json()["tasks"] == []
        assert client.post("/api/v1/acquire/qb_push", json={"magnet": "magnet:?xt=urn:btih:bbb"}).json()["success"] is True


def test_inproc_acquire_dispatch_zero_http_and_portal_proxy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    store = AlbumStore(tmp_path / "data")
    app = create_album_app(store, auto_scan_on_startup=False)
    svc: AcquireService = app.state.acquire_svc
    mstore = app.state.movie_store
    bmgr = app.state.bangumi_mgr

    class _NoHttpClient:
        def __init__(self, *a: Any, **kw: Any) -> None:
            raise AssertionError("External HTTP client must NOT be created in built-in AcquirePort mode")

    monkeypatch.setattr(httpx, "Client", _NoHttpClient)
    pushed: list[dict[str, Any]] = []
    monkeypatch.setattr(svc.aria2, "add_uri", lambda magnet, save_dir, title="": pushed.append({"magnet": magnet, "title": title}) or {"success": True, "gid": "inproc_g1"})
    monkeypatch.setattr(svc.aria2, "get_tasks", lambda: {
        "success": True,
        "active": [{"gid": "inproc_g1", "name": "BuiltIn.Movie.2024", "status": "active", "progress": 33.3, "download_speed": 204800, "speed_str": "200 KB/s"}],
        "waiting": [],
        "stopped": [],
    })
    monkeypatch.setattr(svc, "get_qb_tasks", lambda *, exclude_jav=False: {"success": True, "tasks": []})

    # MovieStore uses in-proc AcquirePort with empty hub_base_url (no HTTP!)
    dls = mstore.list_movie_downloads(hub_base_url="")
    assert any(x["title"] == "BuiltIn.Movie.2024" for x in dls)
    race = mstore.create_download_race(
        {
            "title": "BuiltIn Race",
            "save_dir": str(tmp_path / "race_dl"),
            "candidates": [{"title": "Cand1", "magnet": "magnet:?xt=urn:btih:c1", "seeders": 10}],
        },
        hub_base_url="",
    )
    assert race["active_tasks"][0]["gid"] == "inproc_g1"

    # AutoBangumiManager uses in-proc AcquirePort with zero HTTP
    ok, gid, err = bmgr._push_to_downloader(
        downloader="aria2",
        raw_title="[Group] Ep 01",
        magnet="magnet:?xt=urn:btih:bg1",
        torrent_url="",
        info_hash="BG1",
        staging_dir=tmp_path / "bg_stage",
    )
    assert ok is True and gid == "inproc_g1" and err == ""
    assert len(pushed) == 2

    # Portal hub verification: no 8090 in PROXY_TARGETS and /p/media/api/* maps to album /api/v1/acquire/*
    hub_mod = _load_hub_module()
    assert "media" not in hub_mod.PROXY_TARGETS
    fake_handler = SimpleNamespace(headers={})
    assert hub_mod.HubHandler._detect_proxy_target(fake_handler, "/p/media/api/tasks") == ("album", "/api/v1/acquire/tasks")


def test_aria2_client_dedupes_same_bangumi_staging_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from spatial_album.acquire.aria2_client import Aria2Client
    import requests as req_mod

    client = Aria2Client(torrents_dir=tmp_path / "torrents", fallback_download_dir=tmp_path / "dl")
    monkeypatch.setattr(client, "ensure_daemon", lambda: True)
    stage_dir = str(tmp_path / "bangumi_staging" / "bg_1" / "ep02")
    rpc_calls: list[str] = []

    class _FakeResp:
        def __init__(self, data: Any) -> None:
            self._data = data
            self.status_code = 200

        def json(self) -> Any:
            return self._data

    def _fake_post(url: str, json: dict[str, Any], timeout: float = 5):
        del url, timeout
        rpc_calls.append(json["method"])
        if json["method"] == "aria2.tellActive":
            return _FakeResp({"result": []})
        if json["method"] == "aria2.tellWaiting":
            return _FakeResp({"result": [{"gid": "existing_wait_gid", "dir": stage_dir}]})
        raise AssertionError(f"Unexpected RPC call when deduping: {json['method']}")

    monkeypatch.setattr(req_mod, "post", _fake_post)
    res = client.add_uri("magnet:?xt=urn:btih:1234", stage_dir, title="Ep 02")
    assert res["success"] is True
    assert res["deduped"] is True
    assert res["gid"] == "existing_wait_gid"
    assert "aria2.addUri" not in rpc_calls

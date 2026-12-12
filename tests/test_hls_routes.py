"""Contract tests for HLS status/artifact routes (no ffmpeg, no real app boot)."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER = REPO_ROOT / "apps" / "album" / "app" / "server"
if str(ALBUM_SERVER) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER))

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from media_asset import hls_cache as hc  # noqa: E402
from spatial_album.cinema.routes_media import register_cinema_media_routes  # noqa: E402

SRC = REPO_ROOT / "tests" / "fixtures" / "tiny_video.mkv"


def _build_client(tmp_path: Path, monkeypatch, *, with_ready_cache: bool = False):
    src = tmp_path / "ep.mkv"
    src.write_bytes(b"\x00" * 512)
    movie = {"movie_id": 7, "videos": [{"path": str(src)}]}

    live_cache = tmp_path / "live_cache"
    live_cache.mkdir()
    store = SimpleNamespace(live_cache_dir=live_cache)
    movie_store = SimpleNamespace(
        get_movie_mediainfo=lambda mid, episode_index=0: {"video": {"codec": "hevc"}},
        get_meta=lambda key: None,
    )

    captured: dict[str, Any] = {}

    def fake_ensure(real_src, cache_root, **kw):
        captured["src"] = real_src
        captured["kw"] = kw
        key = hc.cache_key(real_src, audio_index=kw.get("audio_index", 0), profile=kw.get("profile", "passthrough"), source_vcodec=kw.get("source_vcodec", ""))
        out = cache_root / "hls" / key
        out.mkdir(parents=True, exist_ok=True)
        if with_ready_cache:
            (out / "seg_000000.ts").write_bytes(b"\x47" * 188)
            (out / "index.m3u8").write_text("#EXTM3U\n#EXT-X-ENDLIST\n#EXTINF:6.0,\nseg_000000.ts\n", encoding="utf-8")
            status = {"state": hc.STATE_READY, "elapsed_sec": 1.5, "finished_at": 1.0, "hwaccel": "hardware"}
            hc._write_status(out, status)
        else:
            status = {"state": hc.STATE_BUILDING}
        return out, status

    monkeypatch.setattr("spatial_album.cinema.routes_hls.ensure_hls_cache", fake_ensure)

    app = FastAPI()
    register_cinema_media_routes(
        app,
        store=store,
        movie_store=movie_store,
        task_mgr=SimpleNamespace(submit=lambda *a, **k: {}),
        hide_jav=lambda: False,
        scraper_config=lambda: SimpleNamespace(),
        search_candidates_cached=lambda *a, **k: ([], False),
        get_visible_movie=lambda mid: movie,
    )
    return TestClient(app), captured


def test_hls_status_triggers_build_and_returns_urls(tmp_path: Path, monkeypatch) -> None:
    client, captured = _build_client(tmp_path, monkeypatch)
    r = client.get("/api/v1/movies/7/hls/status", params={"index": 0, "audio": 1, "profile": "transcode"})
    assert r.status_code == 200
    d = r.json()
    assert d["state"] == "building" and d["ready"] is False
    assert d["playlist_url"].endswith("/index.m3u8")
    assert captured["kw"]["profile"] == "transcode"
    assert captured["kw"]["audio_index"] == 1
    assert captured["src"].name == "ep.mkv"


def test_hls_status_ready_reports_elapsed(tmp_path: Path, monkeypatch) -> None:
    client, _ = _build_client(tmp_path, monkeypatch, with_ready_cache=True)
    r = client.get("/api/v1/movies/7/hls/status")
    assert r.status_code == 200
    d = r.json()
    assert d["state"] == "ready" and d["ready"] is True
    assert d["elapsed_sec"] == 1.5
    assert d["hwaccel"] == "hardware"


def test_hls_status_prewarm_never_forces_rebuild(tmp_path: Path, monkeypatch) -> None:
    client, captured = _build_client(tmp_path, monkeypatch, with_ready_cache=True)
    r = client.get("/api/v1/movies/7/hls/status", params={"profile": "passthrough"})
    assert r.json()["ready"] is True
    assert captured["kw"]["force"] is False  # prewarm and first play share the same cache


def test_hls_status_rejects_bad_profile_and_index(tmp_path: Path, monkeypatch) -> None:
    client, _ = _build_client(tmp_path, monkeypatch)
    assert client.get("/api/v1/movies/7/hls/status", params={"profile": "wat"}).status_code == 422
    assert client.get("/api/v1/movies/7/hls/status", params={"index": 3}).status_code == 404


def test_hls_artifact_serves_playlist_and_segment(tmp_path: Path, monkeypatch) -> None:
    client, captured = _build_client(tmp_path, monkeypatch, with_ready_cache=True)
    st = client.get("/api/v1/movies/7/hls/status").json()
    key = st["key"]

    pl = client.get(f"/api/v1/movies/7/hls/{key}/index.m3u8")
    assert pl.status_code == 200
    assert "#EXTM3U" in pl.text
    assert "no-cache" in pl.headers["cache-control"]

    seg = client.get(f"/api/v1/movies/7/hls/{key}/seg_000000.ts")
    assert seg.status_code == 200
    assert seg.headers["content-type"].startswith("video/mp2t")
    assert "bytes" in seg.headers.get("accept-ranges", "")

    ranged = client.get(f"/api/v1/movies/7/hls/{key}/seg_000000.ts", headers={"Range": "bytes=0-99"})
    assert ranged.status_code == 206
    assert ranged.headers["content-range"] == "bytes 0-99/188"


def test_hls_artifact_rejects_invalid_key_and_name(tmp_path: Path, monkeypatch) -> None:
    client, _ = _build_client(tmp_path, monkeypatch, with_ready_cache=True)
    assert client.get("/api/v1/movies/7/hls/../index.m3u8").status_code in (400, 404, 422)
    st = client.get("/api/v1/movies/7/hls/status").json()
    key = st["key"]
    assert client.get(f"/api/v1/movies/7/hls/{key}/evil.txt").status_code == 400
    assert client.get(f"/api/v1/movies/7/hls/{key}/seg_999999.ts").status_code == 404

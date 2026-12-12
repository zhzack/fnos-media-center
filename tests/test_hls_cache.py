"""Tests for disk-backed HLS cache: key stability, build command, status, pruning."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_DIR = REPO_ROOT / "packages"
if str(PKG_DIR) not in sys.path:
    sys.path.insert(0, str(PKG_DIR))

import media_asset  # noqa: E402
from media_asset import hls_cache as hc  # noqa: E402


def _touch(path: Path, size: int = 1024) -> Path:
    path.write_bytes(b"\x00" * size)
    return path


def test_cache_key_stable_and_sensitive_to_inputs(tmp_path: Path) -> None:
    vid = _touch(tmp_path / "a.mkv")
    k1 = hc.cache_key(vid, audio_index=0, profile="passthrough")
    assert k1 == hc.cache_key(vid, audio_index=0, profile="passthrough")
    assert len(k1) == 40

    assert hc.cache_key(vid, audio_index=1) != k1
    assert hc.cache_key(vid, profile="transcode") != k1
    # Content change (mtime/size) invalidates the key.
    _touch(vid, size=2048)
    assert hc.cache_key(vid) != k1
    # Missing file still yields a deterministic key without raising.
    assert hc.cache_key(tmp_path / "gone.mkv") == hc.cache_key(tmp_path / "gone.mkv")


def test_build_hls_cmd_passthrough_and_transcode(tmp_path: Path) -> None:
    vid = tmp_path / "a.mkv"
    out = tmp_path / "out"

    cmd = hc.build_hls_cmd(vid, out, audio_index=2, profile="passthrough", source_vcodec="hevc")
    assert "-c:v" in cmd and cmd[cmd.index("-c:v") + 1] == "copy"
    assert "hvc1" in cmd
    assert "0:a:2" in " ".join(cmd)
    assert str(out / "index.m3u8") == cmd[-1]
    assert "-hls_time" in cmd and "-hls_list_size" in cmd
    assert "-ss" not in cmd  # no seek by default

    cmd2 = hc.build_hls_cmd(vid, out, profile="transcode", start_sec=120)
    assert cmd2[cmd2.index("-c:v") + 1] == "libx264"
    assert "720" in " ".join(cmd2)
    assert "-g" in cmd2 and cmd2[cmd2.index("-g") + 1] == "60"
    assert cmd2[cmd2.index("-ss") + 1] == "120.00"


def test_status_roundtrip_and_playlist_valid(tmp_path: Path) -> None:
    out = tmp_path / "cache"
    out.mkdir()
    assert hc.read_status(out) is None

    hc._write_status(out, {"state": hc.STATE_READY, "finished_at": 1.0})
    assert hc.read_status(out)["state"] == hc.STATE_READY
    assert not hc._playlist_valid(out)  # no playlist written yet

    seg = out / "seg_000000.ts"
    seg.write_bytes(b"\x47" * 188)
    (out / "index.m3u8").write_text(
        "#EXTM3U\n#EXT-X-ENDLIST\n#EXTINF:6.0,\nseg_000000.ts\n", encoding="utf-8"
    )
    assert hc._playlist_valid(out)

    # A playlist referencing a missing fragment is not ready.
    (out / "index.m3u8").write_text(
        "#EXTM3U\n#EXT-X-ENDLIST\n#EXTINF:6.0,\nseg_999999.ts\n", encoding="utf-8"
    )
    assert not hc._playlist_valid(out)


def test_ensure_cache_reuses_ready_and_returns_building(tmp_path: Path, monkeypatch) -> None:
    vid = _touch(tmp_path / "a.mkv")
    root = tmp_path / "cache"
    key = hc.cache_key(vid)
    out = root / "hls" / key
    out.mkdir(parents=True)
    seg = out / "seg_000000.ts"
    seg.write_bytes(b"\x47" * 188)
    (out / "index.m3u8").write_text(
        "#EXTM3U\n#EXT-X-ENDLIST\n#EXTINF:6.0,\nseg_000000.ts\n", encoding="utf-8"
    )
    hc._write_status(out, {"state": hc.STATE_READY, "finished_at": 1.0})

    calls: list[list[str]] = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return type("P", (), {"returncode": 0, "stderr": ""})()

    monkeypatch.setattr(hc.subprocess, "run", fake_run)
    _, status = hc.ensure_hls_cache(vid, root)
    assert status["state"] == hc.STATE_READY
    assert calls == []  # ready cache never spawns ffmpeg

    # A failed build is retried (not stuck in failed forever).
    hc._write_status(out, {"state": hc.STATE_FAILED, "error": "boom"})
    monkeypatch.setattr(hc.threading, "Thread", lambda **kw: type("T", (), {"start": lambda self: None})())
    _, status2 = hc.ensure_hls_cache(vid, root)
    assert status2["state"] == hc.STATE_BUILDING
    assert len(calls) == 0  # thread mocked, cmd built but not executed


def test_prewarm_joins_inflight_build_instead_of_rebuilding(tmp_path: Path, monkeypatch) -> None:
    """Two prewarm triggers (detail page + player) start exactly one ffmpeg job."""
    vid = _touch(tmp_path / "a.mkv")
    root = tmp_path / "cache"
    started: list[dict[str, Any]] = []

    class FakeThread:
        def __init__(self, **kwargs: Any) -> None:
            started.append(kwargs)

        def start(self) -> None:
            return None

    monkeypatch.setattr(hc.threading, "Thread", FakeThread)
    first = hc.ensure_hls_cache(vid, root, profile="transcode")
    second = hc.ensure_hls_cache(vid, root, profile="transcode")
    assert first[0] == second[0]
    assert first[1]["state"] == second[1]["state"] == hc.STATE_BUILDING
    assert len(started) == 1
    # Keep the module-level in-flight map clean for later tests.
    hc._BUILDS.pop(started[0]["args"][0], None)


def test_hardware_build_failure_falls_back_to_software(tmp_path: Path, monkeypatch) -> None:
    """A probed encoder can still fail on a real file; software must finish the cache."""
    vid = _touch(tmp_path / "a.mkv")
    root = tmp_path / "cache"
    cfg = hc.HwConfig(mode="vaapi", device="/dev/dri/renderD128")
    monkeypatch.setattr(hc, "resolve_hwaccel", lambda: cfg)

    class SyncThread:
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs

        def start(self) -> None:
            self.kwargs["target"](*self.kwargs["args"], **self.kwargs["kwargs"])

    monkeypatch.setattr(hc.threading, "Thread", SyncThread)

    def fake_run(cmd, **kw):
        if "h264_vaapi" in cmd:
            return type("P", (), {"returncode": 1, "stderr": "driver rejected 10bit"})()
        out = Path(cmd[-1]).parent
        (out / "seg_000000.ts").write_bytes(b"\x47" * 188)
        (out / "index.m3u8").write_text(
            "#EXTM3U\n#EXT-X-ENDLIST\n#EXTINF:6.0,\nseg_000000.ts\n", encoding="utf-8"
        )
        return type("P", (), {"returncode": 0, "stderr": ""})()

    monkeypatch.setattr(hc.subprocess, "run", fake_run)
    out_dir, _ = hc.ensure_hls_cache(vid, root, profile="transcode")
    status = hc.read_status(out_dir) or {}
    assert status["state"] == hc.STATE_READY
    assert status["hwaccel"] == "software-fallback"
    assert hc._playlist_valid(out_dir)


def test_prune_keeps_recent_and_respects_budget(tmp_path: Path) -> None:
    root = tmp_path / "cache"
    hls = root / "hls"
    hls.mkdir(parents=True)
    for i in range(5):
        d = hls / f"key{i}"
        d.mkdir()
        (d / "big.ts").write_bytes(b"\x00" * 100)
        hc._write_status(d, {"state": hc.STATE_READY, "finished_at": float(i)})

    summary = hc.prune_hls_cache(root, max_bytes=150, keep_recent=2)
    assert summary["deleted"] >= 2
    remaining = [d for d in hls.iterdir() if d.is_dir()]
    assert len(remaining) <= 3
    assert (hls / "key4").is_dir()  # newest kept
    assert (hls / "key3").is_dir()


def test_package_exports() -> None:
    for name in ("cache_key", "ensure_hls_cache", "prune_hls_cache", "STATE_READY"):
        assert hasattr(media_asset, name)

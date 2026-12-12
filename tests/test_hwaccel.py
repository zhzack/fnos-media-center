"""Hardware-accelerated ffmpeg command selection: VAAPI/QSV probe + software fallback."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[1]
PKG_DIR = REPO_ROOT / "packages"
if str(PKG_DIR) not in sys.path:
    sys.path.insert(0, str(PKG_DIR))

import media_asset  # noqa: E402
from media_asset import hwaccel as hw  # noqa: E402
from media_asset import hls_cache as hc  # noqa: E402
from media_asset import video as mv  # noqa: E402


def _linux_with_device(monkeypatch) -> None:
    monkeypatch.setattr(hw.platform, "system", lambda: "Linux")
    monkeypatch.setattr(hw, "_render_devices", lambda: ["/dev/dri/renderD128"])
    monkeypatch.setattr(hw.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    hw.reset_probe_cache()


def test_env_off_and_non_linux_return_software(monkeypatch) -> None:
    _linux_with_device(monkeypatch)
    monkeypatch.setenv(hw.ENV_MODE, "off")
    assert hw.resolve_hwaccel() == hw.HwConfig()
    monkeypatch.setenv(hw.ENV_MODE, "auto")
    monkeypatch.setattr(hw.platform, "system", lambda: "Windows")
    assert hw.resolve_hwaccel() == hw.HwConfig()


def test_auto_probe_prefers_vaapi_and_falls_back_to_qsv(monkeypatch) -> None:
    _linux_with_device(monkeypatch)
    monkeypatch.setenv(hw.ENV_MODE, "auto")
    calls: list[str] = []

    def fake_run(cmd, **kwargs):
        if "h264_vaapi" in cmd or "h264_qsv" in cmd:
            calls.append(cmd[cmd.index("-c:v") + 1])
            return SimpleNamespace(returncode=0 if "h264_vaapi" in cmd else 1)
        return SimpleNamespace(returncode=0)  # sample generation

    monkeypatch.setattr(hw.subprocess, "run", fake_run)
    assert hw.resolve_hwaccel() == hw.HwConfig(mode="vaapi", device="/dev/dri/renderD128")
    assert calls == ["h264_vaapi"]

    # Cache hit: no second probe.
    hw.resolve_hwaccel()
    assert len(calls) == 1

    hw.reset_probe_cache()

    def fail_probe(cmd, **kw):
        return SimpleNamespace(returncode=1 if "h264_vaapi" in cmd or "h264_qsv" in cmd else 0)

    monkeypatch.setattr(hw.subprocess, "run", fail_probe)
    assert hw.resolve_hwaccel() == hw.HwConfig()  # neither encoder works -> libx264


def test_hw_command_shapes_for_hls_and_live_remux(tmp_path: Path, monkeypatch) -> None:
    src = tmp_path / "ep.mkv"
    src.write_bytes(b"\x00" * 64)
    monkeypatch.setattr(mv.shutil, "which", lambda name: "/usr/bin/ffmpeg")
    cfg = hw.HwConfig(mode="vaapi", device="/dev/dri/renderD128")

    cmd = hc.build_hls_cmd(src, tmp_path / "out", profile="transcode", hw=cfg)
    text = " ".join(cmd)
    assert "-hwaccel" in cmd and cmd[cmd.index("-hwaccel") + 1] == "vaapi"
    assert "scale_vaapi" in text and "h264_vaapi" in text and "libx264" not in text
    assert "1280" in text and "720" in text

    copied_hls = hc.build_hls_cmd(src, tmp_path / "out-copy", profile="passthrough", hw=cfg)
    assert "-hwaccel" not in copied_hls and "-c:v" in copied_hls
    assert copied_hls[copied_hls.index("-c:v") + 1] == "copy"

    live = mv._build_remux_cmd(str(src), transcode_video=True, hw=cfg)
    assert "h264_vaapi" in " ".join(live)
    copied = mv._build_remux_cmd(str(src), transcode_video=False, hw=cfg)
    assert "-hwaccel" not in copied and "-c:v" in copied and copied[copied.index("-c:v") + 1] == "copy"


def test_package_exports_hwaccel() -> None:
    assert hasattr(media_asset, "HwConfig") and hasattr(media_asset, "resolve_hwaccel")

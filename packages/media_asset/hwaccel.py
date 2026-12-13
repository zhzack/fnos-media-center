"""Runtime VAAPI/QSV detection for ffmpeg transcoding (with software fallback).

The NAS has an HD 630 iGPU and ffmpeg built with vaapi/qsv, but the service
account can only use it after being added to the ``render`` group. A build that
blindly passes ``-hwaccel vaapi`` would then fail hard for every transcode, so
we probe the full encode path once per process (cached) and fall back to the
existing libx264 path whenever the device or encoder is unavailable.

Control with env vars (read at call time, no restart needed for the probe):
  * ``SPATIAL_ALBUM_HWACCEL=auto|vaapi|qsv|off`` (default ``auto``)
  * ``SPATIAL_ALBUM_HWACCEL_DEVICE=/dev/dri/renderD128`` (optional override)
"""

from __future__ import annotations

import glob
import os
import platform
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
import logging

logger = logging.getLogger("media_asset.hwaccel")

MODE_AUTO = "auto"
MODE_OFF = "off"
MODE_VAAPI = "vaapi"
MODE_QSV = "qsv"
ENV_MODE = "SPATIAL_ALBUM_HWACCEL"
ENV_DEVICE = "SPATIAL_ALBUM_HWACCEL_DEVICE"
DEFAULT_DEVICE = "/dev/dri/renderD128"
PROBE_TTL_SEC = 900.0
# Failures are retried quickly: a single busy/cold-start miss must not pin the
# whole process to software encoding for 15 minutes.
PROBE_RETRY_SEC = 60.0
PROBE_TIMEOUT_SEC = 15

_LOCK = threading.Lock()
_PROBES: dict[tuple[str, str], tuple[float, bool]] = {}


@dataclass(frozen=True)
class HwConfig:
    """Empty config means software encoding; otherwise mode + DRM render node."""

    mode: str = ""
    device: str = ""

    @property
    def enabled(self) -> bool:
        return self.mode in (MODE_VAAPI, MODE_QSV)


def configured_mode() -> str:
    raw = os.environ.get(ENV_MODE, MODE_AUTO).strip().lower()
    return raw if raw in (MODE_AUTO, MODE_OFF, MODE_VAAPI, MODE_QSV) else MODE_AUTO


def _render_devices() -> list[str]:
    override = os.environ.get(ENV_DEVICE, "").strip()
    candidates = [override] if override else [DEFAULT_DEVICE, *sorted(glob.glob("/dev/dri/renderD[0-9]*"))]
    seen: set[str] = set()
    devices: list[str] = []
    for dev in candidates:
        if not dev or dev in seen or not os.path.exists(dev):
            continue
        seen.add(dev)
        # char device nodes need both read and write for VAAPI/QSV contexts.
        if os.access(dev, os.R_OK | os.W_OK):
            devices.append(dev)
    return devices


def decode_args(cfg: HwConfig) -> list[str]:
    """Global ffmpeg options placed *before* ``-i`` for hardware decode."""
    if cfg.mode == MODE_VAAPI:
        return [
            "-vaapi_device", cfg.device,
            "-hwaccel", "vaapi", "-hwaccel_device", cfg.device,
            "-hwaccel_output_format", "vaapi",
        ]
    if cfg.mode == MODE_QSV:
        return [
            "-init_hw_device", f"qsv=hw:{cfg.device}", "-filter_hw_device", "hw",
            "-hwaccel", "qsv", "-hwaccel_device", cfg.device,
            "-hwaccel_output_format", "qsv",
        ]
    return []


def _scale_expr(cfg: HwConfig, *, max_width: int, max_height: int) -> str:
    if max_width > 0 and max_height > 0:
        w = f"trunc(min({max_width}\\,iw)/2)*2"
        h = f"trunc(min({max_height}\\,ih)/2)*2"
    else:
        w, h = "trunc(iw/2)*2", "trunc(ih/2)*2"
    return f"w={w}:h={h}"


def encode_args(cfg: HwConfig, *, max_width: int = 0, max_height: int = 0) -> list[str]:
    """Filter + encoder options for hardware H.264 encoding."""
    expr = _scale_expr(cfg, max_width=max_width, max_height=max_height)
    if cfg.mode == MODE_VAAPI:
        return [
            "-vf", f"scale_vaapi={expr}:format=nv12",
            "-c:v", "h264_vaapi", "-qp", "23",
            "-g", "60", "-keyint_min", "60",
        ]
    if cfg.mode == MODE_QSV:
        return [
            "-vf", f"scale_qsv={expr}:format=nv12",
            "-c:v", "h264_qsv", "-global_quality", "23", "-preset", "veryfast",
            "-g", "60", "-keyint_min", "60",
        ]
    return []


def _sample_cmd(ffmpeg: str, sample: Path) -> list[str]:
    return [
        ffmpeg, "-hide_banner", "-v", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=1",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-frames:v", "2", str(sample),
    ]


def _probe_cmd(cfg: HwConfig, sample: Path) -> list[str]:
    """Probe with the *same* decode+filter+encode flags used by real builds."""
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    return [
        ffmpeg, "-hide_banner", "-v", "error", *decode_args(cfg),
        "-i", str(sample),
        *encode_args(cfg, max_width=320, max_height=180),
        "-frames:v", "1", "-f", "null", "-",
    ]


def probe(cfg: HwConfig) -> bool:
    """Return whether a one-frame hardware encode works.

    A success is cached for ``PROBE_TTL_SEC``; a failure only for
    ``PROBE_RETRY_SEC``. Caching a transient miss (device busy, VAAPI cold
    start, a full CPU at that instant) for the full TTL would silently degrade
    every transcode to libx264 for 15 minutes — which is exactly what made the
    realtime stream use software encode while an HLS build in the same process
    used VAAPI.
    """
    if not cfg.enabled:
        return False
    key = (cfg.mode, cfg.device)
    now = time.time()
    with _LOCK:
        hit = _PROBES.get(key)
    if hit:
        ttl = PROBE_TTL_SEC if hit[1] else PROBE_RETRY_SEC
        if now - hit[0] < ttl:
            return hit[1]
    ok = False
    err = ""
    if shutil.which("ffmpeg"):
        try:
            with tempfile.TemporaryDirectory(prefix="hwaccel-probe-") as tmp:
                sample = Path(tmp) / "sample.mp4"
                subprocess.run(
                    _sample_cmd(shutil.which("ffmpeg") or "ffmpeg", sample),
                    capture_output=True, timeout=PROBE_TIMEOUT_SEC, check=False,
                )
                proc = subprocess.run(
                    _probe_cmd(cfg, sample),
                    capture_output=True, timeout=PROBE_TIMEOUT_SEC, check=False,
                )
                ok = proc.returncode == 0
                if not ok:
                    # ``stderr`` may be absent when the runner is stubbed (tests).
                    err = (getattr(proc, "stderr", b"") or b"")[-400:].decode("utf-8", "replace")
        except (OSError, subprocess.SubprocessError) as exc:
            ok = False
            err = f"{type(exc).__name__}: {exc}"
    else:
        err = "ffmpeg not found"
    with _LOCK:
        _PROBES[key] = (now, ok)
    if not ok:
        # A silent fallback is the hardest kind of bug to find: the wall plays,
        # just 2.5x hotter. Log the reason once per probe attempt.
        logger.warning("hwaccel probe failed (mode=%s device=%s): %s", cfg.mode, cfg.device, err[:400])
    return ok


def resolve_hwaccel() -> HwConfig:
    """Pick a working hardware path, or an empty config for libx264."""
    mode = configured_mode()
    if mode == MODE_OFF or platform.system() != "Linux":
        return HwConfig()
    devices = _render_devices()
    if not devices:
        return HwConfig()
    if mode in (MODE_VAAPI, MODE_QSV):
        cfg = HwConfig(mode=mode, device=devices[0])
        return cfg if probe(cfg) else HwConfig()
    for dev in devices:
        # VAAPI is simpler and better supported on the NAS HD 630; QSV second.
        for candidate in (MODE_VAAPI, MODE_QSV):
            cfg = HwConfig(mode=candidate, device=dev)
            if probe(cfg):
                return cfg
    return HwConfig()


def reset_probe_cache() -> None:
    """Forget probe results (tests / explicit re-check after group changes)."""
    with _LOCK:
        _PROBES.clear()

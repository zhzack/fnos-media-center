"""Disk-backed HLS transcoding cache for browser-incompatible videos.

The old live-remux path re-ran ffmpeg on every seek (chunked MP4, no Range),
which both reconnected the browser buffer and re-encoded from scratch. This
module pre-transcodes a movie once into HLS fragments on disk; subsequent
plays and seeks are served by static file reads with HTTP Range, so no ffmpeg
process is spawned at play time.

Two profiles:
  * ``passthrough`` - copy the video bitstream, only re-mux to HLS + AAC audio.
    ~25x realtime on the NAS; used when the video codec is browser-safe.
  * ``transcode``   - scale to 720p and re-encode H.264/AAC. ~4x realtime;
    used as the universal fallback for HEVC-10bit / DV / exotic codecs.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
from typing import Any, Iterator

from media_asset.hwaccel import HwConfig, decode_args, encode_args, resolve_hwaccel

logger = logging.getLogger("media_asset.hls_cache")

STATE_BUILDING = "building"
STATE_READY = "ready"
STATE_FAILED = "failed"

STATUS_FILENAME = "status.json"
PLAYLIST_FILENAME = "index.m3u8"
SEGMENT_PREFIX = "seg_"
SEGMENT_SUFFIX = ".ts"

# Bound concurrent ffmpeg jobs so a burst of "one-click watch" clicks cannot
# saturate the 4-core NAS CPU. Passthrough jobs are cheap; transcode jobs are not.
_BUILD_SEM = threading.Semaphore(2)
_GUARD = threading.Lock()
_BUILDS: dict[str, threading.Event] = {}


def cache_key(
    src_path: Path,
    *,
    audio_index: int = 0,
    profile: str = "passthrough",
    source_vcodec: str = "",
    width: int = 0,
    height: int = 0,
) -> str:
    """Stable cache identity: source content + every knob that changes output bytes."""
    try:
        st = src_path.stat()
        fingerprint = f"{src_path}|{st.st_mtime_ns}|{st.st_size}"
    except OSError:
        fingerprint = f"{src_path}|missing"
    raw = f"{fingerprint}|{audio_index}|{profile}|{str(source_vcodec).lower()}|{width}x{height}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _norm_profile(profile: str) -> str:
    return "transcode" if str(profile).lower() in ("transcode", "h264", "universal") else "passthrough"


def build_hls_cmd(
    src_path: Path,
    out_dir: Path,
    *,
    audio_index: int = 0,
    profile: str = "passthrough",
    source_vcodec: str = "",
    start_sec: float = 0.0,
    universal: bool = False,
    hw: HwConfig | None = None,
) -> list[str]:
    """Build the ffmpeg command that emits an HLS playlist + mpegts fragments."""
    # Do not require ffmpeg to be installed just to *build* the command: CI and
    # unit tests construct commands without a local ffmpeg. The real check
    # happens when the background job runs (missing binary -> failed status).
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    cfg = hw if hw is not None else resolve_hwaccel()
    prof = _norm_profile(profile)
    # Video copy must not run through a hardware decoder (ffmpeg cannot copy
    # vaapi/qsv surfaces), so decode flags only apply to the transcode path.
    hw_decode = decode_args(cfg) if cfg.enabled and (prof == "transcode" or universal) else []
    cmd = [ffmpeg, "-hide_banner", "-v", "error", "-y", "-fflags", "+genpts", *hw_decode]
    if start_sec > 0.5:
        # Accurate seek before input: HLS cache is a full-file artifact built in
        # the background, so a slow pre-input seek is acceptable and keeps A/V sync.
        cmd.extend(["-ss", f"{start_sec:.2f}"])
    cmd.extend(["-i", str(src_path), "-map", "0:v:0", "-map", f"0:a:{max(0, int(audio_index))}?"])

    if prof == "transcode" or universal:
        # 720p forces a uniform 8s fragment grid (-g 60 @ 30fps / 6s target).
        # Hardware path uses the already-probed VAAPI/QSV encoder; software
        # stays as the fallback (and is what CI / unprivileged accounts use).
        if cfg.enabled:
            cmd.extend(encode_args(cfg, max_width=1280, max_height=720))
        else:
            cmd.extend([
                "-vf", "scale='trunc(min(1280,iw)/2)*2':'trunc(min(720,ih)/2)*2'",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                "-g", "60", "-keyint_min", "60", "-sc_threshold", "0",
            ])
    else:
        cmd.extend(["-c:v", "copy"])
        if str(source_vcodec or "").lower() in ("hevc", "h265", "av1"):
            cmd.extend(["-tag:v", "hvc1"])

    cmd.extend([
        "-af", "aresample=async=1:min_hard_comp=0.100000",
        "-c:a", "aac", "-ac", "2", "-b:a", "192k",
        "-max_muxing_queue_size", "1024",
        "-avoid_negative_ts", "make_zero",
        "-f", "hls",
        "-hls_time", "6",
        "-hls_list_size", "0",
        "-hls_flags", "independent_segments",
        "-hls_segment_filename", str(out_dir / f"{SEGMENT_PREFIX}%06d{SEGMENT_SUFFIX}"),
        str(out_dir / PLAYLIST_FILENAME),
    ])
    return cmd


def _write_status(out_dir: Path, payload: dict[str, Any]) -> None:
    """Atomically persist cache status so a mid-write crash cannot corrupt it."""
    tmp = out_dir / f".{STATUS_FILENAME}.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(out_dir / STATUS_FILENAME)


def read_status(out_dir: Path) -> dict[str, Any] | None:
    try:
        data = json.loads((out_dir / STATUS_FILENAME).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _playlist_valid(out_dir: Path) -> bool:
    try:
        text = (out_dir / PLAYLIST_FILENAME).read_text(encoding="utf-8")
    except OSError:
        return False
    if "#EXTM3U" not in text or "#EXT-X-ENDLIST" not in text:
        return False
    segments = [line.strip() for line in text.splitlines() if line.strip().endswith(SEGMENT_SUFFIX)]
    return bool(segments) and all((out_dir / seg).is_file() and (out_dir / seg).stat().st_size > 0 for seg in segments)


def _clear_fragments(out_dir: Path) -> None:
    for stale in out_dir.glob(f"{SEGMENT_PREFIX}*{SEGMENT_SUFFIX}"):
        stale.unlink(missing_ok=True)
    (out_dir / PLAYLIST_FILENAME).unlink(missing_ok=True)


def _run_build(
    key: str,
    out_dir: Path,
    cmd: list[str],
    *,
    src_mtime_ns: int,
    src_size: int,
    fallback_cmd: list[str] | None = None,
) -> None:
    started = time.time()
    status: dict[str, Any] = {
        "state": STATE_BUILDING,
        "key": key,
        "started_at": started,
        "mtime_ns": src_mtime_ns,
        "size": src_size,
    }
    _write_status(out_dir, status)

    def run_one(one_cmd: list[str]) -> None:
        with _BUILD_SEM:
            proc = subprocess.run(one_cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not _playlist_valid(out_dir):
            err = (proc.stderr or "").strip()[-500:]
            raise RuntimeError(f"ffmpeg HLS 生成失败 (rc={proc.returncode}): {err}")

    def mark_ready(engine: str) -> None:
        status.update(
            state=STATE_READY,
            finished_at=time.time(),
            elapsed_sec=round(time.time() - started, 2),
            hwaccel=engine,
        )
        _write_status(out_dir, status)
        logger.info("HLS cache ready: %s (%s, %.1fs)", out_dir, engine, status["elapsed_sec"])

    try:
        run_one(cmd)
        mark_ready("hardware" if fallback_cmd else "software")
    except Exception as exc:  # noqa: BLE001 - background job must never raise to caller
        if fallback_cmd:
            # Hardware probed OK but the real file still failed (e.g. codec not
            # supported by the iGPU). Clean partial fragments and retry software.
            logger.warning("Hardware HLS build failed, retrying libx264: %s", exc)
            _clear_fragments(out_dir)
            try:
                run_one(fallback_cmd)
                mark_ready("software-fallback")
                return
            except Exception as retry_exc:  # noqa: BLE001
                exc = retry_exc
        status.update(state=STATE_FAILED, finished_at=time.time(), error=str(exc)[:500])
        _write_status(out_dir, status)
        logger.warning("HLS cache failed: %s: %s", out_dir, exc)
    finally:
        with _GUARD:
            event = _BUILDS.pop(key, None)
        if event:
            event.set()


def ensure_hls_cache(
    src_path: Path,
    cache_root: Path,
    *,
    audio_index: int = 0,
    profile: str = "passthrough",
    source_vcodec: str = "",
    start_sec: float = 0.0,
    force: bool = False,
) -> tuple[Path, dict[str, Any]]:
    """Return ``(cache_dir, status)``; kick off a background build when needed.

    Status is always a dict with ``state`` ∈ {building, ready, failed}. Callers
    poll this (or the dedicated status endpoint) until ``ready`` before serving
    the playlist, or fall back to the legacy live-remux stream.
    """
    if not src_path.is_file():
        raise FileNotFoundError(f"Video not found: {src_path}")
    st = src_path.stat()
    key = cache_key(src_path, audio_index=audio_index, profile=profile, source_vcodec=source_vcodec)
    out_dir = cache_root / "hls" / key
    out_dir.mkdir(parents=True, exist_ok=True)

    status = read_status(out_dir)
    if not force and status and status.get("state") == STATE_READY and _playlist_valid(out_dir):
        return out_dir, status
    if not force and status and status.get("state") == STATE_BUILDING:
        # Another thread/process owns this build; just report progress.
        if out_dir.joinpath(PLAYLIST_FILENAME).is_file() and _playlist_valid(out_dir):
            return out_dir, {**(status or {}), "state": STATE_READY}
        return out_dir, status

    with _GUARD:
        if not force and key in _BUILDS:
            return out_dir, status or {"state": STATE_BUILDING, "key": key}
        event = threading.Event()
        _BUILDS[key] = event

    # Clear partial fragments from a previous failed/forced attempt.
    _clear_fragments(out_dir)

    hw_cfg = resolve_hwaccel() if _norm_profile(profile) == "transcode" else HwConfig()
    build_kwargs = dict(
        audio_index=audio_index,
        profile=profile,
        source_vcodec=source_vcodec,
        start_sec=start_sec,
    )
    cmd = build_hls_cmd(src_path, out_dir, hw=hw_cfg, **build_kwargs)
    fallback_cmd = (
        build_hls_cmd(src_path, out_dir, hw=HwConfig(), **build_kwargs)
        if hw_cfg.enabled
        else None
    )
    worker = threading.Thread(
        target=_run_build,
        args=(key, out_dir, cmd),
        kwargs={
            "src_mtime_ns": st.st_mtime_ns,
            "src_size": st.st_size,
            "fallback_cmd": fallback_cmd,
        },
        name=f"hls-cache-{key[:8]}",
        daemon=True,
    )
    worker.start()
    return out_dir, {"state": STATE_BUILDING, "key": key, "started_at": time.time()}


def iter_hls_playlist(out_dir: Path) -> Iterator[bytes]:
    """Yield the playlist bytes; caller decides HTTP headers/caching."""
    yield (out_dir / PLAYLIST_FILENAME).read_bytes()


def prune_hls_cache(cache_root: Path, *, max_bytes: int, keep_recent: int = 4) -> dict[str, Any]:
    """Delete oldest ready caches until total disk usage <= ``max_bytes``.

    The ``keep_recent`` newest entries are never touched, so an actively
    watched title is not evicted mid-playback. Returns a summary for logging.
    """
    root = cache_root / "hls"
    if not root.is_dir() or max_bytes <= 0:
        return {"deleted": 0, "freed_bytes": 0, "kept": 0}
    entries: list[tuple[float, int, Path]] = []
    for d in root.iterdir():
        if not d.is_dir():
            continue
        status = read_status(d)
        if not status or status.get("state") != STATE_READY:
            continue
        size = sum(p.stat().st_size for p in d.iterdir() if p.is_file())
        entries.append((float(status.get("finished_at") or 0), size, d))
    entries.sort(key=lambda x: x[0], reverse=True)
    total = sum(e[1] for e in entries)
    freed = 0
    deleted = 0
    for _mtime, size, d in entries[keep_recent:]:
        if total - freed <= max_bytes:
            break
        shutil.rmtree(d, ignore_errors=True)
        freed += size
        deleted += 1
    return {"deleted": deleted, "freed_bytes": freed, "kept": len(entries) - deleted}

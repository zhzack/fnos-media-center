"""Shared ffprobe/ffmpeg media probing, frame extraction, poster caching, and streaming helpers."""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
import shutil
import subprocess
import threading
from typing import Any
import uuid

from media_asset.constants import WEB_NATIVE_VIDEO_MIMES
from media_asset.hwaccel import HwConfig, decode_args, encode_args, resolve_hwaccel

logger = logging.getLogger("media_asset.video")

_LIVE_LOCKS_GUARD = threading.Lock()
_LIVE_LOCKS: dict[str, threading.Lock] = {}
_LIVE_FFMPEG_SEM = threading.Semaphore(2)


def run_ffprobe_json(
    src_path: Path,
    *,
    show_format: bool = True,
    show_streams: bool = True,
    extra_args: list[str] | None = None,
    timeout: int = 8,
) -> dict[str, Any] | None:
    """Invoke `ffprobe` and parse JSON output; return None on missing tool/file or probe error."""
    if not src_path or not src_path.is_file() or src_path.stat().st_size == 0:
        return None
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return None

    cmd = [ffprobe_bin, "-v", "quiet", "-print_format", "json"]
    if show_format:
        cmd.append("-show_format")
    if show_streams:
        cmd.append("-show_streams")
    if extra_args:
        cmd.extend(extra_args)
    cmd.append(str(src_path))

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
        raw = (proc.stdout or "").strip()
        if proc.returncode != 0 or not raw.startswith("{"):
            return None
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        logger.debug("ffprobe failed for %s: %s", src_path, exc)
        return None


def parse_ffprobe_fps(raw_rate: str) -> float:
    """Parse ffprobe `avg_frame_rate` / `r_frame_rate` fraction or number into rounded fps."""
    text = str(raw_rate or "").strip()
    if not text or text == "0/0":
        return 0.0
    if "/" in text:
        num, den = text.split("/", 1)
        try:
            d = float(den)
            return round(float(num) / d, 2) if d > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(text), 2)
    except ValueError:
        return 0.0


def probe_video_summary(src_path: Path) -> dict[str, Any]:
    """Extract dimensions, duration_sec, and creation_time for a video file via ffprobe."""
    data = run_ffprobe_json(src_path, show_format=True, show_streams=True, timeout=8)
    if not data:
        return {}
    try:
        vstream = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
        fmt = data.get("format", {})
        dur_raw = fmt.get("duration") or vstream.get("duration")
        dur_val = round(float(dur_raw), 2) if dur_raw else 0.0
        tags = {**(fmt.get("tags") or {}), **(vstream.get("tags") or {})}
        ctime = str(tags.get("creation_time") or tags.get("com.apple.quicktime.creationdate") or "").strip()
        if "T" in ctime:
            ctime = ctime.split(".")[0].split("+")[0].rstrip("Z").replace("T", " ").replace("-", ":")
        return {
            "width": int(vstream["width"]) if vstream.get("width") else None,
            "height": int(vstream["height"]) if vstream.get("height") else None,
            "duration_sec": dur_val,
            "date_time": ctime,
        }
    except (TypeError, ValueError, KeyError) as exc:
        logger.debug("probe_video_summary parse failed for %s: %s", src_path, exc)
        return {}


def extract_video_frame_jpeg(
    src_path: Path,
    *,
    max_edge: int | None = None,
    scale: str | None = None,
    seeks: tuple[str, ...] = ("1", "0"),
    timeout: int = 15,
) -> bytes | None:
    """Grab a representative video frame as JPEG bytes via ffmpeg."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not src_path.is_file():
        return None
    vf_expr = scale
    if not vf_expr and max_edge:
        vf_expr = f"scale='min({max_edge},iw)':'min({max_edge},ih)':force_original_aspect_ratio=decrease"
    for seek in seeks:
        cmd = [ffmpeg, "-y", "-v", "error", "-ss", seek, "-i", str(src_path), "-frames:v", "1"]
        if vf_expr:
            cmd.extend(["-vf", vf_expr])
        cmd.extend(["-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4", "-"])
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=timeout, check=False)
            if proc.returncode == 0 and proc.stdout.startswith(b"\xff\xd8"):
                return proc.stdout
        except (OSError, subprocess.SubprocessError) as exc:
            logger.debug("ffmpeg frame grab failed for %s (seek=%s): %s", src_path, seek, exc)
            continue
    return None


def get_or_build_video_poster(
    video_path: Path,
    cache_dir: Path,
    *,
    width: int = 480,
    seeks: tuple[str, ...] = ("15", "2", "0"),
) -> Path | None:
    """Extract and cache a movie fallback poster under `cache_dir` keyed by `sha1(str(video_path))`."""
    if not video_path.is_file():
        return None
    cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(str(video_path).encode("utf-8")).hexdigest()
    out = cache_dir / f"{key}.jpg"
    if out.is_file():
        return out

    jpg = extract_video_frame_jpeg(
        video_path,
        scale=f"scale={int(width)}:-1",
        seeks=seeks,
        timeout=15,
    )
    if not jpg or len(jpg) <= 100:
        return None
    tmp = cache_dir / f".tmp_{uuid.uuid4().hex[:6]}_{key}.jpg"
    try:
        tmp.write_bytes(jpg)
        tmp.replace(out)
    finally:
        tmp.unlink(missing_ok=True)
    return out


def get_or_build_live_mp4(mov_path: Path, cache_dir: Path) -> tuple[Path, str]:
    """Transcode iPhone Live Photo (.MOV hevc+pcm) into browser-ready H.264/AAC MP4 with caching."""
    if not mov_path.is_file():
        raise FileNotFoundError(f"Live video not found: {mov_path}")

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        ext = mov_path.suffix.lower()
        return mov_path, ("video/quicktime" if ext == ".mov" else "video/mp4")

    cache_dir.mkdir(parents=True, exist_ok=True)
    st = mov_path.stat()
    key = hashlib.sha1(f"{mov_path}|{st.st_mtime_ns}|{st.st_size}".encode("utf-8")).hexdigest()
    out_path = cache_dir / f"{key}.mp4"
    if out_path.is_file() and out_path.stat().st_size > 1024:
        return out_path, "video/mp4"

    with _LIVE_LOCKS_GUARD:
        lock = _LIVE_LOCKS.setdefault(key, threading.Lock())

    with lock:
        if out_path.is_file() and out_path.stat().st_size > 1024:
            return out_path, "video/mp4"
        tmp_path = cache_dir / f".tmp_{uuid.uuid4().hex[:8]}_{key}.mp4"
        cmd = [
            ffmpeg,
            "-y",
            "-v",
            "error",
            "-threads",
            "2",
            "-i",
            str(mov_path),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "24",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-movflags",
            "+faststart",
            str(tmp_path),
        ]
        try:
            with _LIVE_FFMPEG_SEM:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45, check=False)
            if proc.returncode == 0 and tmp_path.is_file() and tmp_path.stat().st_size > 1024:
                tmp_path.replace(out_path)
                return out_path, "video/mp4"
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning("ffmpeg live transcode failed for %s: %s", mov_path, exc)
        finally:
            tmp_path.unlink(missing_ok=True)

    ext = mov_path.suffix.lower()
    return mov_path, ("video/quicktime" if ext == ".mov" else "video/mp4")


_FALLBACK_VIDEO_MIMES = {
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".ts": "video/mp2t",
    ".mts": "video/mp2t",
    ".m2ts": "video/mp2t",
    ".flv": "video/x-flv",
    ".wmv": "video/x-ms-wmv",
}


def get_or_build_video_stream(src_path: Path, cache_dir: Path) -> tuple[Path, str]:
    """Return browser-playable video path and MIME type, transcoding small non-MP4 clips if needed."""
    if not src_path.is_file():
        raise FileNotFoundError(f"Video not found: {src_path}")
    ext = src_path.suffix.lower()
    if ext in WEB_NATIVE_VIDEO_MIMES:
        return src_path, WEB_NATIVE_VIDEO_MIMES[ext]
    if src_path.stat().st_size <= 150 * 1024 * 1024:
        return get_or_build_live_mp4(src_path, cache_dir)
    return src_path, _FALLBACK_VIDEO_MIMES.get(ext, "application/octet-stream")


def _pump_ffmpeg_remux(cmd: list[str]) -> tuple[int, str]:
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=65536)
    sent_bytes = 0
    err_txt = ""
    try:
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read(65536)
            if not chunk:
                break
            sent_bytes += len(chunk)
            yield chunk
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        # Always reap: a child that already exited on its own (or was killed above)
        # stays a zombie until waited on, and every client disconnect leaks one.
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            logger.warning("ffmpeg pid=%s did not exit after kill", proc.pid)
        if sent_bytes == 0 and proc.stderr is not None:
            try:
                err_txt = proc.stderr.read().decode("utf-8", errors="replace").strip()
            except Exception:
                err_txt = ""
            if err_txt:
                logger.warning("ffmpeg live remux produced 0 bytes (rc=%s): %s", proc.returncode, err_txt[:300])
    return sent_bytes, err_txt


def _stream_ffmpeg_remux_cmd(cmd: list[str], fallback_cmd: list[str] | None = None):
    sent, err = yield from _pump_ffmpeg_remux(cmd)
    # Only retry when nothing was emitted: restarting mid-stream would reset the
    # browser buffer. A failed hardware probe at 0 bytes is safe to fall back.
    if sent == 0 and fallback_cmd and any(k in err.lower() for k in ("vaapi", "qsv", "hwaccel", "hw_device")):
        logger.warning("Hardware live remux failed, retrying libx264")
        yield from _pump_ffmpeg_remux(fallback_cmd)


def _build_remux_cmd(
    source_input: str,
    *,
    audio_index: int = 0,
    start_sec: float = 0.0,
    transcode_video: bool = False,
    network_reconnect: bool = False,
    source_vcodec: str = "",
    hw: HwConfig | None = None,
) -> list[str]:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("服务器未安装 ffmpeg，无法启用实时转封装")
    cfg = hw if hw is not None else resolve_hwaccel()
    cmd = [ffmpeg, "-hide_banner", "-v", "error", "-fflags", "+genpts"]
    if network_reconnect:
        cmd.extend(["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "5"])
    if transcode_video:
        # ``-vaapi_device``/``-hwaccel*`` are *input* options: they must precede
        # ``-i`` or ffmpeg ignores them and the encode is silently software. This
        # was the reason realtime transcode burned ~300% CPU while HLS builds of
        # the same file used the iGPU.
        cmd.extend(decode_args(cfg))
    if start_sec > 0.5:
        # Use FFmpeg's default accurate seek (NOT -noaccurate_seek): with -c:v copy +
        # -c:a aac, -noaccurate_seek copies from an earlier keyframe while trimming
        # audio at start_sec, introducing 0.8-5s A/V desync on MKV/TrueHD streams.
        cmd.extend(["-ss", f"{start_sec:.2f}"])
    cmd.extend(["-i", source_input, "-map", "0:v:0", "-map", f"0:a:{max(0, int(audio_index))}?"])
    if transcode_video:
        if cfg.enabled:
            cmd.extend(encode_args(cfg))
        else:
            cmd.extend([
                "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-pix_fmt", "yuv420p",
            ])
    else:
        cmd.extend(["-c:v", "copy"])
        if str(source_vcodec or "").lower() in ("hevc", "h265"):
            cmd.extend(["-tag:v", "hvc1"])
    cmd.extend([
        "-af", "aresample=async=1:min_hard_comp=0.100000",
        "-c:a", "aac",
        "-ac", "2",
        "-b:a", "192k",
        "-max_muxing_queue_size", "1024",
        "-avoid_negative_ts", "make_zero",
        "-movflags", "frag_keyframe+empty_moov+default_base_moof",
        "-f", "mp4",
        "pipe:1",
    ])
    return cmd


def iter_live_remux_mp4(
    src_path: Path,
    *,
    audio_index: int = 0,
    start_sec: float = 0.0,
    transcode_video: bool = False,
    source_vcodec: str = "",
):
    """Stream on-the-fly fragmented MP4 with selected audio track transcoded to AAC."""
    if not src_path.is_file():
        raise FileNotFoundError(f"Video not found: {src_path}")
    cfg = resolve_hwaccel() if transcode_video else HwConfig()
    opts = dict(audio_index=audio_index, start_sec=start_sec, transcode_video=transcode_video, source_vcodec=source_vcodec)
    cmd = _build_remux_cmd(str(src_path), hw=cfg, **opts)
    fallback = _build_remux_cmd(str(src_path), hw=HwConfig(), **opts) if cfg.enabled and transcode_video else None
    return _stream_ffmpeg_remux_cmd(cmd, fallback)


def iter_live_remux_url(
    stream_url: str,
    *,
    audio_index: int = 0,
    start_sec: float = 0.0,
    transcode_video: bool = False,
):
    """Stream remote HTTP(S) media (e.g. TorrServer) via live fragmented-MP4 remux or H.264/AAC transcode."""
    clean_url = str(stream_url or "").strip()
    if not clean_url.startswith(("http://", "https://")):
        raise ValueError("仅支持 HTTP/HTTPS 媒体流地址")
    cfg = resolve_hwaccel() if transcode_video else HwConfig()
    opts = dict(audio_index=audio_index, start_sec=start_sec, transcode_video=transcode_video, network_reconnect=True)
    cmd = _build_remux_cmd(clean_url, hw=cfg, **opts)
    fallback = _build_remux_cmd(clean_url, hw=HwConfig(), **opts) if cfg.enabled and transcode_video else None
    return _stream_ffmpeg_remux_cmd(cmd, fallback)

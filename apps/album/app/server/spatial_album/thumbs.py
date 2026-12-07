"""Thumbnail & image conversion helpers for standalone fnOS Spatial Album App.

Supports:
- JPEG / PNG / WebP / BMP with automatic EXIF orientation
- Apple iPhone HEIC / HEIF via `pillow_heif.open_heif(..., convert_hdr_to_8bit=True)`
- Camera RAW formats (.orf, .dng, .arw, .cr2, .cr3, .nef, .raf, .rw2) via `exiftool` embedded JPEG preview
"""

from __future__ import annotations

import hashlib
import io
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from typing import Any

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".heic", ".heif"}
RAW_EXTS = {".orf", ".dng", ".arw", ".cr2", ".cr3", ".nef", ".raf", ".rw2", ".pef"}
LIVE_VIDEO_EXTS = {".mov", ".mp4"}
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts", ".mts", ".m2ts", ".flv", ".wmv"}
WEB_NATIVE_VIDEO_MIMES = {
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/mp4",
    ".webm": "video/webm",
}

_LIVE_LOCKS_GUARD = threading.Lock()
_LIVE_LOCKS: dict[str, threading.Lock] = {}
_LIVE_FFMPEG_SEM = threading.Semaphore(2)
_IMG_LOCKS_GUARD = threading.Lock()
_IMG_LOCKS: dict[str, threading.Lock] = {}


def _sniff_image_kind(src_path: Path) -> str:
    """Detect real image container from header magic bytes regardless of filename extension."""
    try:
        with src_path.open("rb") as fh:
            head = fh.read(32)
    except OSError:
        return "unknown"
    if not head:
        return "empty"
    if len(head) >= 12 and b"ftyp" in head[4:16]:
        return "heif"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head[:4] == b"RIFF" and len(head) >= 12 and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head.startswith(b"BM"):
        return "bmp"
    if head.startswith((b"II*\x00", b"MM\x00*")):
        return "raw" if src_path.suffix.lower() in RAW_EXTS else "tiff"
    return "unknown"


def _to_rgb_oriented(img: Any) -> tuple[Any, bytes | None]:
    from PIL import Image, ImageOps

    exif_bytes = img.info.get("exif")
    oriented = ImageOps.exif_transpose(img)
    if oriented.mode.startswith("I;16"):
        oriented = oriented.point(lambda v: v * (1.0 / 256.0)).convert("L").convert("RGB")
    elif oriented.mode != "RGB":
        oriented = oriented.convert("RGB")
    return oriented.copy(), exif_bytes


def decode_image_rgb_with_exif(src_path: Path) -> tuple[Any, bytes | None]:
    """Load image via magic-byte sniffing + multi-decoder fallback (PIL -> HEIF -> EXIF RAW -> ffmpeg)."""
    from PIL import Image, ImageFile

    ImageFile.LOAD_TRUNCATED_IMAGES = True
    if not src_path.is_file():
        raise FileNotFoundError(f"Photo file not found: {src_path}")
    if src_path.stat().st_size == 0:
        raise RuntimeError(f"Empty 0-byte image file: {src_path.name}")

    kind = _sniff_image_kind(src_path)
    ext = src_path.suffix.lower()
    errors: list[str] = []

    def _try_heif() -> tuple[Any, bytes | None] | None:
        try:
            import pillow_heif

            hf = pillow_heif.open_heif(str(src_path), convert_hdr_to_8bit=True)
            img = hf.to_pillow()
            rgb, _ = _to_rgb_oriented(img)
            return rgb, hf.info.get("exif")
        except Exception as exc:
            errors.append(f"heif: {exc}")
            return None

    def _try_pil() -> tuple[Any, bytes | None] | None:
        try:
            with Image.open(src_path) as img:
                return _to_rgb_oriented(img)
        except Exception as exc:
            errors.append(f"pil: {exc}")
            return None

    def _try_raw_exiftool() -> tuple[Any, bytes | None] | None:
        raw_jpeg = extract_raw_embedded_jpeg(src_path)
        if not raw_jpeg:
            errors.append("raw: no embedded preview")
            return None
        try:
            with Image.open(io.BytesIO(raw_jpeg)) as img:
                return _to_rgb_oriented(img)
        except Exception as exc:
            errors.append(f"raw_pil: {exc}")
            return None

    def _try_ffmpeg() -> tuple[Any, bytes | None] | None:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return None
        try:
            proc = subprocess.run(
                [ffmpeg, "-y", "-v", "error", "-i", str(src_path), "-frames:v", "1", "-f", "image2pipe", "-vcodec", "mjpeg", "-"],
                capture_output=True,
                timeout=12,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.startswith(b"\xff\xd8"):
                with Image.open(io.BytesIO(proc.stdout)) as img:
                    return _to_rgb_oriented(img)
        except Exception as exc:
            errors.append(f"ffmpeg: {exc}")
        return None

    order: list[Any]
    if kind == "heif":
        order = [_try_heif, _try_pil, _try_ffmpeg]
    elif kind in {"jpeg", "png", "webp", "gif", "bmp", "tiff"}:
        order = [_try_pil, _try_heif, _try_raw_exiftool, _try_ffmpeg]
    elif kind == "raw" or ext in RAW_EXTS:
        order = [_try_raw_exiftool, _try_pil, _try_heif, _try_ffmpeg]
    else:
        order = [_try_pil, _try_heif, _try_raw_exiftool, _try_ffmpeg]

    for fn in order:
        res = fn()
        if res is not None:
            return res

    raise RuntimeError(f"Could not decode image {src_path.name} ({'; '.join(errors)})")


def _rational_to_float(val: Any) -> float | None:
    try:
        if hasattr(val, "numerator") and hasattr(val, "denominator"):
            return float(val.numerator) / float(val.denominator) if val.denominator else None
        if isinstance(val, (tuple, list)) and len(val) == 2:
            return float(val[0]) / float(val[1]) if val[1] else None
        return float(val)
    except Exception:
        return None


def _parse_gps_decimal(gps_info: dict[Any, Any]) -> tuple[str, str]:
    from PIL import ExifTags

    named = {ExifTags.GPSTAGS.get(k, str(k)): v for k, v in gps_info.items()}

    def _dms(dms_vals: Any, ref: Any) -> str:
        if not isinstance(dms_vals, (tuple, list)) or len(dms_vals) < 3:
            return ""
        d = _rational_to_float(dms_vals[0]) or 0.0
        m = _rational_to_float(dms_vals[1]) or 0.0
        s = _rational_to_float(dms_vals[2]) or 0.0
        deg = d + m / 60.0 + s / 3600.0
        ref_str = str(ref or "").strip().upper()
        if ref_str in {"S", "W"}:
            deg = -deg
        return f"{deg:.6f}"

    lat = _dms(named.get("GPSLatitude"), named.get("GPSLatitudeRef"))
    lon = _dms(named.get("GPSLongitude"), named.get("GPSLongitudeRef"))
    return lat, lon


def extract_raw_embedded_jpeg(raw_path: Path) -> bytes | None:
    """Use exiftool (-PreviewImage / -JpgFromRaw) to extract fast JPEG preview from camera RAW."""
    exiftool = shutil.which("exiftool") or "/usr/local/bin/exiftool"
    if not Path(exiftool).exists():
        return None
    for tag in ("-PreviewImage", "-JpgFromRaw", "-ThumbnailImage", "-OtherImage"):
        try:
            proc = subprocess.run(
                [exiftool, "-b", tag, str(raw_path)],
                capture_output=True,
                timeout=10,
                check=False,
            )
            data = proc.stdout
            if proc.returncode == 0 and len(data) > 512 and data.startswith(b"\xff\xd8"):
                return data
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def probe_image_exif_summary(src_path: Path) -> dict[str, Any]:
    """Quickly extract dimensions, EXIF DateTimeOriginal, camera/lens specs, and GPS coordinates."""
    if not src_path.is_file() or src_path.stat().st_size == 0:
        return {}
    kind = _sniff_image_kind(src_path)
    try:
        from PIL import ExifTags, Image, ImageFile

        ImageFile.LOAD_TRUNCATED_IMAGES = True
        exif = None
        w = h = None
        if kind == "heif" or (kind == "unknown" and src_path.suffix.lower() in (".heic", ".heif")):
            import pillow_heif

            hf = pillow_heif.open_heif(str(src_path), convert_hdr_to_8bit=True)
            im = hf.to_pillow()
            exif = im.getexif()
            w, h = hf.size
        elif kind in {"jpeg", "png", "webp", "gif", "bmp", "tiff"}:
            with Image.open(src_path) as im:
                w, h = im.size
                exif = im.getexif()

        if exif is None and (kind == "raw" or src_path.suffix.lower() in RAW_EXTS):
            exiftool = shutil.which("exiftool") or "/usr/local/bin/exiftool"
            if Path(exiftool).exists():
                import json as _json

                proc = subprocess.run(
                    [exiftool, "-j", "-n", "-ImageWidth", "-ImageHeight", "-DateTimeOriginal", "-Make", "-Model", "-LensModel", "-FNumber", "-ExposureTime", "-ISO", "-FocalLength", "-GPSLatitude", "-GPSLongitude", str(src_path)],
                    capture_output=True,
                    text=True,
                    timeout=8,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout.strip().startswith("["):
                    arr = _json.loads(proc.stdout)
                    if arr:
                        d0 = arr[0]
                        exp_v = d0.get("ExposureTime")
                        exp_s = ""
                        if isinstance(exp_v, (int, float)) and 0 < exp_v < 1:
                            exp_s = f"1/{round(1 / exp_v)}"
                        elif exp_v:
                            exp_s = str(exp_v)
                        lat_v = d0.get("GPSLatitude")
                        lon_v = d0.get("GPSLongitude")
                        return {
                            "width": int(d0["ImageWidth"]) if d0.get("ImageWidth") else None,
                            "height": int(d0["ImageHeight"]) if d0.get("ImageHeight") else None,
                            "date_time": str(d0.get("DateTimeOriginal") or "").strip(),
                            "camera_make": str(d0.get("Make") or "").strip(),
                            "camera_model": str(d0.get("Model") or "").strip(),
                            "lens_model": str(d0.get("LensModel") or "").strip(),
                            "f_number": str(round(float(d0["FNumber"]), 2)) if d0.get("FNumber") else "",
                            "exposure_time": exp_s,
                            "iso": str(d0.get("ISO") or ""),
                            "focal_length": str(round(float(d0["FocalLength"]), 1)) if d0.get("FocalLength") else "",
                            "latitude": f"{float(lat_v):.6f}" if isinstance(lat_v, (int, float)) else "",
                            "longitude": f"{float(lon_v):.6f}" if isinstance(lon_v, (int, float)) else "",
                        }
            return {}

        tag_map = {ExifTags.TAGS.get(k, str(k)): v for k, v in (exif.items() if exif else [])}
        ifd_exif = exif.get_ifd(ExifTags.IFD.Exif) if exif and hasattr(exif, "get_ifd") else {}
        for k, v in (ifd_exif.items() if ifd_exif else []):
            tag_map.setdefault(ExifTags.TAGS.get(k, str(k)), v)

        gps_ifd = exif.get_ifd(ExifTags.IFD.GPSInfo) if exif and hasattr(exif, "get_ifd") else None
        lat, lon = _parse_gps_decimal(dict(gps_ifd)) if gps_ifd else ("", "")

        dt = tag_map.get("DateTimeOriginal") or tag_map.get("DateTimeDigitized") or tag_map.get("DateTime") or ""
        f_val = _rational_to_float(tag_map.get("FNumber"))
        exp_val = _rational_to_float(tag_map.get("ExposureTime"))
        exp_str = (f"1/{round(1.0 / exp_val)}" if exp_val and 0 < exp_val < 0.5 else (f"{exp_val:.2f}".rstrip("0").rstrip(".") if exp_val else ""))
        fl_val = _rational_to_float(tag_map.get("FocalLength"))
        iso_raw = tag_map.get("ISOSpeedRatings") or tag_map.get("PhotographicSensitivity") or ""
        if isinstance(iso_raw, (tuple, list)) and iso_raw:
            iso_raw = iso_raw[0]

        return {
            "width": int(w) if w else None,
            "height": int(h) if h else None,
            "date_time": str(dt).strip(),
            "camera_make": str(tag_map.get("Make") or "").strip(),
            "camera_model": str(tag_map.get("Model") or "").strip(),
            "lens_model": str(tag_map.get("LensModel") or "").strip(),
            "f_number": f"{f_val:.1f}" if f_val else "",
            "exposure_time": exp_str,
            "iso": str(iso_raw).strip(),
            "focal_length": f"{fl_val:.1f}" if fl_val else "",
            "latitude": lat,
            "longitude": lon,
        }
    except Exception:
        return {}


def probe_video_summary(src_path: Path) -> dict[str, Any]:
    """Extract dimensions, duration_sec, and creation_time for a video file via ffprobe."""
    if not src_path.is_file() or src_path.stat().st_size == 0:
        return {}
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return {}
    try:
        import json as _json

        proc = subprocess.run(
            [ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(src_path)],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip().startswith("{"):
            return {}
        data = _json.loads(proc.stdout)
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
    except Exception:
        return {}


def _extract_video_thumb_jpeg(src_path: Path, max_edge: int) -> bytes | None:
    """Grab a representative video frame as JPEG bytes via ffmpeg."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    for seek in ("1", "0"):
        try:
            proc = subprocess.run(
                [
                    ffmpeg,
                    "-y",
                    "-v",
                    "error",
                    "-ss",
                    seek,
                    "-i",
                    str(src_path),
                    "-frames:v",
                    "1",
                    "-vf",
                    f"scale='min({max_edge},iw)':'min({max_edge},ih)':force_original_aspect_ratio=decrease",
                    "-f",
                    "image2pipe",
                    "-vcodec",
                    "mjpeg",
                    "-q:v",
                    "4",
                    "-",
                ],
                capture_output=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.startswith(b"\xff\xd8"):
                return proc.stdout
        except (OSError, subprocess.SubprocessError):
            continue
    return None


def get_or_build_thumbnail(src_path: Path, cache_dir: Path, max_edge: int = 384) -> Path:
    """Generate and cache a clean RGB JPEG thumbnail under `cache_dir`."""
    from PIL import Image

    if not src_path.is_file():
        raise FileNotFoundError(f"Photo file not found: {src_path}")
    cache_dir.mkdir(parents=True, exist_ok=True)
    st = src_path.stat()
    key = hashlib.sha1(f"{src_path}|{st.st_mtime_ns}|{st.st_size}|{max_edge}".encode("utf-8")).hexdigest()
    out_path = cache_dir / f"{key}.jpg"
    if out_path.is_file():
        return out_path

    with _IMG_LOCKS_GUARD:
        lock = _IMG_LOCKS.setdefault(key, threading.Lock())
    with lock:
        if out_path.is_file():
            return out_path
        tmp = cache_dir / f".tmp_{uuid.uuid4().hex[:6]}_{key}.jpg"
        if src_path.suffix.lower() in VIDEO_EXTS:
            jpg = _extract_video_thumb_jpeg(src_path, max_edge)
            if not jpg:
                raise RuntimeError(f"Could not extract video thumbnail for {src_path.name}")
            tmp.write_bytes(jpg)
            tmp.replace(out_path)
            return out_path
        oriented, exif_bytes = decode_image_rgb_with_exif(src_path)
        oriented.thumbnail((max_edge, max_edge), Image.Resampling.BILINEAR)
        save_kw: dict[str, Any] = {"format": "JPEG", "quality": 82}
        if exif_bytes:
            save_kw["exif"] = exif_bytes
        oriented.save(tmp, **save_kw)
        tmp.replace(out_path)
    return out_path


def get_or_build_view_image(src_path: Path, cache_dir: Path, max_edge: int = 2048) -> Path:
    """Serve fast cached screen-sized JPEG for instant Honeyview-style full-screen browsing."""
    from PIL import Image

    if not src_path.is_file():
        raise FileNotFoundError(f"Photo file not found: {src_path}")
    st = src_path.stat()
    if st.st_size == 0:
        raise ValueError(f"Photo file is empty (0 bytes): {src_path.name}")
    kind = _sniff_image_kind(src_path)
    # Small standard web images already load directly at full quality with zero CPU
    if kind in {"jpeg", "png", "webp"} and st.st_size <= 900_000:
        return src_path

    cache_dir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(f"view|{src_path}|{st.st_mtime_ns}|{st.st_size}|{max_edge}".encode("utf-8")).hexdigest()
    out_path = cache_dir / f"{key}.jpg"
    if out_path.is_file():
        return out_path

    with _IMG_LOCKS_GUARD:
        lock = _IMG_LOCKS.setdefault(key, threading.Lock())
    with lock:
        if out_path.is_file():
            return out_path
        oriented, _ = decode_image_rgb_with_exif(src_path)
        if max(oriented.size) > max_edge:
            oriented.thumbnail((max_edge, max_edge), Image.Resampling.BILINEAR)
        tmp = cache_dir / f".tmp_{uuid.uuid4().hex[:6]}_{key}.jpg"
        oriented.save(tmp, format="JPEG", quality=88, optimize=False)
        tmp.replace(out_path)
    return out_path


def convert_to_jpeg_bytes(src_path: Path, quality: int = 95) -> bytes:
    """Decode HEIC/RAW/image and encode as EXIF-preserved JPEG bytes."""
    oriented, exif_bytes = decode_image_rgb_with_exif(src_path)
    buf = io.BytesIO()
    save_kw: dict[str, Any] = {"format": "JPEG", "quality": quality}
    if exif_bytes:
        save_kw["exif"] = exif_bytes
    oriented.save(buf, **save_kw)
    return buf.getvalue()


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
        except (OSError, subprocess.SubprocessError):
            pass
        finally:
            tmp_path.unlink(missing_ok=True)

    ext = mov_path.suffix.lower()
    return mov_path, ("video/quicktime" if ext == ".mov" else "video/mp4")


def get_or_build_video_stream(src_path: Path, cache_dir: Path) -> tuple[Path, str]:
    """Return browser-playable video path and MIME type, transcoding small non-MP4 clips if needed."""
    if not src_path.is_file():
        raise FileNotFoundError(f"Video not found: {src_path}")
    ext = src_path.suffix.lower()
    if ext in WEB_NATIVE_VIDEO_MIMES:
        return src_path, WEB_NATIVE_VIDEO_MIMES[ext]
    if src_path.stat().st_size <= 150 * 1024 * 1024:
        return get_or_build_live_mp4(src_path, cache_dir)
    return src_path, "application/octet-stream"


BROWSER_INCOMPATIBLE_AUDIO_CODECS = {
    "DTS", "DCA", "TRUEHD", "MLP", "AC3", "EAC3", "FLAC", "ALAC",
    "PCM_S16LE", "PCM_S24LE", "PCM_S16BE", "PCM_S24BE", "PCM_BLURAY",
}


def iter_live_remux_mp4(
    src_path: Path,
    *,
    audio_index: int = 0,
    start_sec: float = 0.0,
    transcode_video: bool = False,
):
    """Stream on-the-fly fragmented MP4 with selected audio track transcoded to AAC.

    Uses `-c:v copy` by default for near-zero CPU usage and lossless video quality;
    set `transcode_video=True` to fallback to H.264 8-bit when browser rejects HEVC 10-bit.
    """
    if not src_path.is_file():
        raise FileNotFoundError(f"Video not found: {src_path}")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("服务器未安装 ffmpeg，无法启用实时转封装")

    cmd = [ffmpeg, "-hide_banner", "-v", "error"]
    if start_sec > 0.5:
        cmd.extend(["-ss", f"{start_sec:.2f}"])
    cmd.extend(["-i", str(src_path), "-map", "0:v:0", "-map", f"0:a:{max(0, int(audio_index))}?"])
    if transcode_video:
        cmd.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p"])
    else:
        cmd.extend(["-c:v", "copy"])
    cmd.extend([
        "-c:a", "aac",
        "-ac", "2",
        "-b:a", "192k",
        "-movflags", "frag_keyframe+empty_moov+default_base_moof",
        "-f", "mp4",
        "pipe:1",
    ])

    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=65536)
    try:
        assert proc.stdout is not None
        while True:
            chunk = proc.stdout.read(65536)
            if not chunk:
                break
            yield chunk
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

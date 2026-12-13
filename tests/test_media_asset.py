"""Unit tests for shared `packages/media_asset` and `spatial_album.thumbs` compatibility."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_SERVER_DIR = REPO_ROOT / "apps" / "album" / "app" / "server"
if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

import media_asset  # noqa: E402
from media_asset import images as ma_images  # noqa: E402
from media_asset import video as ma_video  # noqa: E402
from spatial_album import thumbs  # noqa: E402


def test_sniff_image_kind_magic_bytes(tmp_path: Path) -> None:
    jpg = tmp_path / "a.bin"
    jpg.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 20)
    png = tmp_path / "b.bin"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 20)
    webp = tmp_path / "c.bin"
    webp.write_bytes(b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 20)
    heif = tmp_path / "d.bin"
    heif.write_bytes(b"\x00\x00\x00\x18ftypheic" + b"\x00" * 20)
    bmp = tmp_path / "e.bin"
    bmp.write_bytes(b"BM" + b"\x00" * 20)
    empty = tmp_path / "empty.jpg"
    empty.write_bytes(b"")
    unknown = tmp_path / "unk.dat"
    unknown.write_bytes(b"NOT_AN_IMAGE_HEADER_12345")

    assert media_asset.sniff_image_kind(jpg) == "jpeg"
    assert media_asset.sniff_image_kind(png) == "png"
    assert media_asset.sniff_image_kind(webp) == "webp"
    assert media_asset.sniff_image_kind(heif) == "heif"
    assert media_asset.sniff_image_kind(bmp) == "bmp"
    assert media_asset.sniff_image_kind(empty) == "empty"
    assert media_asset.sniff_image_kind(unknown) == "unknown"


def test_image_decode_thumb_view_and_jpeg_conversion(tmp_path: Path) -> None:
    src = tmp_path / "photo.png"
    Image.new("RGB", (1200, 800), (40, 120, 200)).save(src, format="PNG")
    cache = tmp_path / "cache"

    rgb, _ = media_asset.decode_image_rgb_with_exif(src)
    assert rgb.size == (1200, 800)

    thumb = media_asset.get_or_build_thumbnail(src, cache / "thumbs", max_edge=300)
    assert thumb.is_file()
    with Image.open(thumb) as im:
        assert max(im.size) == 300

    # 小于 900KB 的 PNG 直通原文件
    view_small = media_asset.get_or_build_view_image(src, cache / "view", max_edge=600)
    assert view_small == src

    # 转换为 JPEG 字节
    jpg_bytes = media_asset.convert_to_jpeg_bytes(src, quality=85)
    assert jpg_bytes.startswith(b"\xff\xd8\xff")

    # 0 字节文件拒绝
    zero = tmp_path / "zero.jpg"
    zero.write_bytes(b"")
    with pytest.raises(RuntimeError):
        media_asset.decode_image_rgb_with_exif(zero)


def test_parse_ffprobe_fps_edge_cases() -> None:
    assert media_asset.parse_ffprobe_fps("24000/1001") == 23.98
    assert media_asset.parse_ffprobe_fps("30/1") == 30.0
    assert media_asset.parse_ffprobe_fps("25") == 25.0
    assert media_asset.parse_ffprobe_fps("0/0") == 0.0
    assert media_asset.parse_ffprobe_fps("10/0") == 0.0
    assert media_asset.parse_ffprobe_fps("bad/rate") == 0.0
    assert media_asset.parse_ffprobe_fps("") == 0.0


def test_run_ffprobe_json_and_probe_video_summary(tmp_path: Path, monkeypatch) -> None:
    vid = tmp_path / "clip.mp4"
    vid.write_bytes(b"\x00" * 64)

    # 1. 无 ffprobe 时返回 None / {}
    monkeypatch.setattr(ma_video.shutil, "which", lambda _name: None)
    assert media_asset.run_ffprobe_json(vid) is None
    assert media_asset.probe_video_summary(vid) == {}

    # 2. 正常 ffprobe JSON 输出
    payload = {
        "format": {"duration": "12.345", "tags": {"creation_time": "2026-12-01T10:20:30.000000Z"}},
        "streams": [{"codec_type": "video", "width": 1920, "height": 1080}],
    }
    monkeypatch.setattr(ma_video.shutil, "which", lambda name: "/usr/bin/ffprobe" if name == "ffprobe" else None)
    monkeypatch.setattr(
        ma_video.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=0, stdout=json.dumps(payload)),
    )
    summary = media_asset.probe_video_summary(vid)
    assert summary == {
        "width": 1920,
        "height": 1080,
        "duration_sec": 12.35,
        "date_time": "2026:12:01 10:20:30",
    }

    # 3. ffprobe 非零返回
    monkeypatch.setattr(
        ma_video.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=1, stdout=""),
    )
    assert media_asset.run_ffprobe_json(vid) is None


def test_get_or_build_video_poster_uses_sha1_cache_key(tmp_path: Path, monkeypatch) -> None:
    vid = tmp_path / "movie.mkv"
    vid.write_bytes(b"\x00" * 64)
    cache = tmp_path / "posters"
    expected = cache / f"{hashlib.sha1(str(vid).encode('utf-8')).hexdigest()}.jpg"

    calls = 0

    def fake_extract(src: Path, **kw) -> bytes:
        nonlocal calls
        calls += 1
        assert src == vid
        return b"\xff\xd8\xff" + b"\x11" * 200

    monkeypatch.setattr(ma_video, "extract_video_frame_jpeg", fake_extract)
    out1 = media_asset.get_or_build_video_poster(vid, cache)
    assert out1 == expected and out1.is_file()
    assert calls == 1

    # 二次命中缓存不触发 ffmpeg 抽取
    out2 = media_asset.get_or_build_video_poster(vid, cache)
    assert out2 == expected
    assert calls == 1


def test_get_or_build_video_stream_passthrough_mp4(tmp_path: Path) -> None:
    mp4 = tmp_path / "native.mp4"
    mp4.write_bytes(b"\x00" * 32)
    path, mime = media_asset.get_or_build_video_stream(mp4, tmp_path / "live")
    assert path == mp4
    assert mime == "video/mp4"


def test_spatial_album_thumbs_facade_compatibility() -> None:
    assert thumbs._sniff_image_kind is ma_images.sniff_image_kind
    assert thumbs.get_or_build_thumbnail is media_asset.get_or_build_thumbnail
    assert thumbs.probe_video_summary is media_asset.probe_video_summary
    assert thumbs.iter_live_remux_mp4 is media_asset.iter_live_remux_mp4
    assert thumbs.VIDEO_EXTS is media_asset.VIDEO_EXTS


def test_pump_reaps_already_exited_ffmpeg(monkeypatch) -> None:
    """A child that exited on its own must still be waited on, or it stays a zombie.

    Every client disconnect on the realtime remux leaked one defunct ffmpeg; over
    time that eats the NAS pid table.
    """
    import io

    class FakeProc:
        pid = 1
        returncode = 0

        def __init__(self) -> None:
            self.stdout = io.BytesIO(b"")
            self.stderr = io.BytesIO(b"Option hwaccel cannot be applied to output url")
            self.waited = 0

        def poll(self):  # noqa: ANN201 - test stub
            return 0  # already finished by itself

        def wait(self, timeout=None):  # noqa: ANN001, ANN201 - test stub
            self.waited += 1
            return self.returncode

        def terminate(self) -> None:
            raise AssertionError("must not terminate an exited child")

        def kill(self) -> None:
            raise AssertionError("must not kill an exited child")

    proc = FakeProc()
    monkeypatch.setattr(ma_video.subprocess, "Popen", lambda cmd, **kw: proc)
    assert list(ma_video._pump_ffmpeg_remux(["ffmpeg"])) == []
    assert proc.waited >= 1
    assert "hwaccel" in proc.stderr.getvalue().decode()  # stderr still readable


"""Unit tests for 4-type subtitle classification and online subtitle hash/download pipeline."""

from __future__ import annotations

import io
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
for extra_dir in (REPO_ROOT / "packages", REPO_ROOT / "apps" / "album" / "app" / "server"):
    if str(extra_dir) not in sys.path:
        sys.path.insert(0, str(extra_dir))

from spatial_album.platform.observability import configure_logging  # noqa: E402
from spatial_album.subtitle_online import (  # noqa: E402
    compute_shooter_hash,
    compute_thunder_cid,
    download_and_save_subtitle,
    search_assrt_subtitles,
)
from spatial_album.subtitle_tools import (  # noqa: E402
    build_default_subtitle_query,
    has_hardsub_filename_hint,
    inspect_subtitle_context,
    list_subtitles_for_dir,
)


def test_hardsub_filename_detection_distinguishes_chinese_markers_from_english_titles() -> None:
    assert has_hardsub_filename_hint(Path("Movie.2023.中文字幕.mp4")) is True
    assert has_hardsub_filename_hint(Path("SONE-560-C.mp4")) is True
    assert has_hardsub_filename_hint(Path("Anime.EP01.CHS.mkv")) is True
    assert has_hardsub_filename_hint(Path("Film.2024.简英双语.mp4")) is True
    assert has_hardsub_filename_hint(Path("Oppenheimer (2023).mkv")) is False
    assert has_hardsub_filename_hint(Path("Action.Classic.1080p.BluRay.mkv")) is False


def test_inspect_subtitle_context_classifies_all_four_subtitle_regimes(tmp_path: Path) -> None:
    vid = tmp_path / "Oppenheimer (2023).mkv"
    vid.write_bytes(b"0" * 1024)
    movie = {"title": "奥本海默", "original_title": "Oppenheimer", "year": "2023", "country": "美国"}

    # 1. External text subtitle present -> no auto fetch
    with patch("spatial_album.subtitle_tools.probe_media_subtitle_signals", return_value={"bitmap_tracks": [], "audio_langs": ["eng"]}):
        meta = inspect_subtitle_context(tmp_path, vid, [{"path": str(tmp_path / "a.srt"), "embedded": False}], movie)
        assert meta["status"] == "external_text"
        assert meta["should_auto_fetch"] is False

    # 2. Embedded bitmap PGS only (like movieId=43 Blu-ray REMUX) -> auto fetch!
    pgs_signals = {
        "bitmap_tracks": [
            {"stream_index": 2, "codec": "hdmv_pgs_subtitle", "language": "eng", "title": ""},
            {"stream_index": 10, "codec": "hdmv_pgs_subtitle", "language": "chi", "title": ""},
        ],
        "audio_langs": ["eng"],
    }
    with patch("spatial_album.subtitle_tools.probe_media_subtitle_signals", return_value=pgs_signals):
        meta = inspect_subtitle_context(tmp_path, vid, [], movie)
        assert meta["status"] == "embedded_bitmap_only"
        assert meta["bitmap_count"] == 2
        assert meta["bitmap_zh_count"] == 1
        assert meta["should_auto_fetch"] is True
        assert meta["default_query"] == "Oppenheimer 2023"

    # 3. Chinese audio or hardsub filename -> likely_hardsub, skip auto fetch to prevent ghosting
    with patch("spatial_album.subtitle_tools.probe_media_subtitle_signals", return_value={"bitmap_tracks": [], "audio_langs": ["chi"]}):
        meta = inspect_subtitle_context(tmp_path, vid, [], movie)
        assert meta["status"] == "likely_hardsub"
        assert meta["should_auto_fetch"] is False

    # 4. Foreign audio, no tracks, no hardsub hint -> missing, auto fetch!
    with patch("spatial_album.subtitle_tools.probe_media_subtitle_signals", return_value={"bitmap_tracks": [], "audio_langs": ["eng"]}):
        meta = inspect_subtitle_context(tmp_path, vid, [], movie)
        assert meta["status"] == "missing"
        assert meta["should_auto_fetch"] is True


def test_default_query_and_file_hashes_are_deterministic(tmp_path: Path) -> None:
    vid = tmp_path / "sample.mkv"
    vid.write_bytes(b"A" * 100_000)
    cid = compute_thunder_cid(vid)
    shash = compute_shooter_hash(vid)
    assert len(cid) == 40
    assert cid == compute_thunder_cid(vid)
    assert len(shash.split(";")) == 4
    assert build_default_subtitle_query({"title": "奥本海默", "original_title": "Oppenheimer", "year": "2023"}) == "Oppenheimer 2023"


def test_download_and_save_subtitle_handles_srt_zip_collision_and_html_guard(tmp_path: Path) -> None:
    vid = tmp_path / "Oppenheimer (2023).mkv"
    vid.write_bytes(b"video")
    sample_srt = b"1\n00:00:01,000 --> 00:00:03,000\nHello World\n"

    # 1. Plain SRT saves cleanly beside video
    with patch("spatial_album.subtitle_online._http_get_bytes", return_value=sample_srt):
        p1 = download_and_save_subtitle("https://example.test/sub.srt", video_path=vid, lang="zh", ext_hint=".srt", source="thunder")
    assert p1.name == "Oppenheimer (2023).zh.srt"
    assert p1.is_file()

    # 2. Second download does not overwrite existing subtitle
    with patch("spatial_album.subtitle_online._http_get_bytes", return_value=sample_srt):
        p2 = download_and_save_subtitle("https://example.test/sub2.srt", video_path=vid, lang="zh", ext_hint=".srt", source="thunder")
    assert p2.name == "Oppenheimer (2023).zh.thunder1.srt"
    assert p1.is_file() and p2.is_file()

    # 3. ZIP archive extracts best Chinese SRT inside
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("english.srt", b"1\n00:00:01,000 --> 00:00:02,000\nEng\n")
        zf.writestr("movie.chs.srt", sample_srt)
    with patch("spatial_album.subtitle_online._http_get_bytes", return_value=buf.getvalue()):
        p3 = download_and_save_subtitle("https://example.test/sub.zip", video_path=vid, lang="zh", ext_hint=".srt", source="subhd")
    assert p3.suffix == ".srt"
    assert "Hello World" in p3.read_text(encoding="utf-8")

    # 4. HTML error response is rejected cleanly without leaving junk file
    with patch("spatial_album.subtitle_online._http_get_bytes", return_value=b"<!doctype html><html>404</html>"):
        with pytest.raises(ValueError):
            download_and_save_subtitle("https://example.test/bad.srt", video_path=vid, lang="zh", ext_hint=".srt", source="bad")
    assert not list(tmp_path.glob(".tmp_*"))


def test_structured_logging_is_idempotent_and_assrt_skips_without_token() -> None:
    logger1 = configure_logging()
    handler_count = len(logger1.handlers)
    logger2 = configure_logging()
    assert logger1 is logger2
    assert len(logger2.handlers) == handler_count and handler_count >= 1
    assert search_assrt_subtitles("Oppenheimer 2023", token="") == []


def test_embedded_subtitle_ranking_demotes_forced_and_foreign_only_allows_zh_auto_fetch(tmp_path: Path) -> None:
    vid = tmp_path / "Paprika (2006).mkv"
    vid.write_bytes(b"0" * 1024)
    fake_embedded = [
        {"label": "[内封] FORCED (eng) (SUBRIP)", "name": "embedded_2.vtt", "ext": ".subrip", "path": "embedded:2", "embedded": True, "stream_index": 2, "language": "eng"},
        {"label": "[内封] English (SUBRIP)", "name": "embedded_3.vtt", "ext": ".subrip", "path": "embedded:3", "embedded": True, "stream_index": 3, "language": "eng"},
    ]
    with patch("spatial_album.subtitle_tools.probe_embedded_subtitles", return_value=list(fake_embedded)):
        ranked = list_subtitles_for_dir(tmp_path, vid.stem, video_path=vid, include_embedded=True)
    assert [it["path"] for it in ranked] == ["embedded:3", "embedded:2"]

    movie = {"title": "红辣椒", "original_title": "パプリカ", "year": "2006", "country": "日本"}
    with patch("spatial_album.subtitle_tools.probe_media_subtitle_signals", return_value={"bitmap_tracks": [], "audio_langs": ["eng"]}):
        meta_foreign = inspect_subtitle_context(tmp_path, vid, ranked, movie)
        assert meta_foreign["status"] == "embedded_text"
        assert meta_foreign["should_auto_fetch"] is True

        zh_items = [{"label": "[内封] 简体中文 (SUBRIP)", "path": "embedded:4", "embedded": True, "language": "chi"}]
        meta_zh = inspect_subtitle_context(tmp_path, vid, zh_items, movie)
        assert meta_zh["status"] == "embedded_text"
        assert meta_zh["should_auto_fetch"] is False

        # SC/TC ASS labels (e.g. movieId=73) count as Chinese; words like "Description" do not
        sc_items = [{"label": "[内封] SC (ASS)", "path": "embedded:3", "embedded": True, "language": ""}]
        assert inspect_subtitle_context(tmp_path, vid, sc_items, movie)["should_auto_fetch"] is False
        desc_items = [{"label": "[内封] Audio Description (eng) (SUBRIP)", "path": "embedded:5", "embedded": True, "language": "eng"}]
        assert inspect_subtitle_context(tmp_path, vid, desc_items, movie)["should_auto_fetch"] is True

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from PIL import Image

ALBUM_SERVER_DIR = (
    Path(__file__).resolve().parents[1] / "apps" / "album" / "app" / "server"
)
if str(ALBUM_SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(ALBUM_SERVER_DIR))

from spatial_album.store import AlbumStore  # noqa: E402


def _make_jpg(path: Path, color: tuple[int, int, int] = (100, 150, 200)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (128, 96), color).save(path, format="JPEG", quality=90)


def _snapshot_photos(store: AlbumStore, lib_dir: Path) -> list[dict[str, Any]]:
    root_norm = str(lib_dir.resolve()).replace("\\", "/")
    with store._connect() as conn:
        rows = conn.execute(
            """
            SELECT library_id, file_path, file_name, stem, ext, media_kind, file_size,
                   year_month, photo_day, has_paired_primary, paired_raw_count,
                   has_live_photo, trashed, trash_reason
            FROM photos
            ORDER BY file_path
            """
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        fp = str(d["file_path"]).replace("\\", "/")
        if fp.startswith(root_norm + "/"):
            fp = fp[len(root_norm) + 1 :]
        d["rel_path"] = fp
        del d["file_path"]
        out.append(d)
    out.sort(key=lambda x: x["rel_path"])
    return out


def test_rescan_libraries_golden_snapshot(tmp_path: Path) -> None:
    lib_dir = tmp_path / "photos_root"
    movie_dir = tmp_path / "movies_root"
    data_dir = tmp_path / "album_data"

    # 1) Dated JPEG
    _make_jpg(lib_dir / "2025" / "2025年04月02日" / "P4020001.JPG", (210, 110, 70))
    # 2) Paired RAW for P4020001
    (lib_dir / "2025" / "2025年04月02日" / "P4020001.ORF").write_bytes(b"orf-paired")
    # 3) Standalone RAW
    (lib_dir / "2025" / "2025年04月02日" / "SOLO_001.ARW").write_bytes(b"arw-solo")
    # 4) Live photo pair (.jpg + .mov)
    _make_jpg(lib_dir / "2026" / "IMG_20260501_101500.jpg", (40, 160, 110))
    (lib_dir / "2026" / "IMG_20260501_101500.MOV").write_bytes(b"fake-live-mov")
    # 5) Standalone video
    (lib_dir / "2026" / "clip_20260502_120000.mp4").write_bytes(b"fake-mp4-video")
    # 6) Ignored files/dirs and 0-byte guard
    _make_jpg(lib_dir / "@eaDir" / "ignored_thumb.jpg")
    _make_jpg(lib_dir / "#recycle" / "ignored_trash.jpg")
    _make_jpg(lib_dir / "2026" / "poster.jpg")  # scraped poster art skipped
    _make_jpg(lib_dir / "2026" / ".hidden.jpg")
    (lib_dir / "2026" / "zero_size.jpg").write_bytes(b"")
    # 7) Folder with .nfo skipped when auto_skip_movie_libs=True
    _make_jpg(lib_dir / "nfo_movie" / "scene.jpg")
    (lib_dir / "nfo_movie" / "movie.nfo").write_text("<movie/>", encoding="utf-8")
    # 8) Separate movie root bound via provider
    _make_jpg(movie_dir / "film_poster.jpg")

    store = AlbumStore(
        data_dir,
        default_roots=[
            {"library_id": "main", "label": "主图库", "root_path": str(lib_dir)},
            {"library_id": "movies_dup", "label": "影视混入", "root_path": str(movie_dir)},
        ],
    )
    store.bind_movie_roots_provider(lambda: [str(movie_dir)])

    res1 = store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
    assert res1["added"] == 6
    assert res1["updated"] == 0
    assert res1["pruned"] == 0
    assert res1["total_active"] == 6
    assert res1["paired_raw_hidden"] == 1
    assert res1["live_photo_count"] == 1

    snap1 = _snapshot_photos(store, lib_dir)
    expected_snap1 = [
        {
            "library_id": "main",
            "rel_path": "2025/2025年04月02日/P4020001.JPG",
            "file_name": "P4020001.JPG",
            "stem": "p4020001",
            "ext": ".jpg",
            "media_kind": "image",
            "file_size": (lib_dir / "2025" / "2025年04月02日" / "P4020001.JPG").stat().st_size,
            "year_month": "2025-04",
            "photo_day": "2025-04-02",
            "has_paired_primary": 0,
            "paired_raw_count": 1,
            "has_live_photo": 0,
            "trashed": 0,
            "trash_reason": "",
        },
        {
            "library_id": "main",
            "rel_path": "2025/2025年04月02日/P4020001.ORF",
            "file_name": "P4020001.ORF",
            "stem": "p4020001",
            "ext": ".orf",
            "media_kind": "raw",
            "file_size": 10,
            "year_month": "2025-04",
            "photo_day": "2025-04-02",
            "has_paired_primary": 1,
            "paired_raw_count": 0,
            "has_live_photo": 0,
            "trashed": 0,
            "trash_reason": "",
        },
        {
            "library_id": "main",
            "rel_path": "2025/2025年04月02日/SOLO_001.ARW",
            "file_name": "SOLO_001.ARW",
            "stem": "solo_001",
            "ext": ".arw",
            "media_kind": "raw",
            "file_size": 8,
            "year_month": "2025-04",
            "photo_day": "2025-04-02",
            "has_paired_primary": 0,
            "paired_raw_count": 0,
            "has_live_photo": 0,
            "trashed": 0,
            "trash_reason": "",
        },
        {
            "library_id": "main",
            "rel_path": "2026/IMG_20260501_101500.MOV",
            "file_name": "IMG_20260501_101500.MOV",
            "stem": "img_20260501_101500",
            "ext": ".mov",
            "media_kind": "live_video",
            "file_size": 13,
            "year_month": "2026-05",
            "photo_day": "2026-05-01",
            "has_paired_primary": 1,
            "paired_raw_count": 0,
            "has_live_photo": 0,
            "trashed": 0,
            "trash_reason": "",
        },
        {
            "library_id": "main",
            "rel_path": "2026/IMG_20260501_101500.jpg",
            "file_name": "IMG_20260501_101500.jpg",
            "stem": "img_20260501_101500",
            "ext": ".jpg",
            "media_kind": "image",
            "file_size": (lib_dir / "2026" / "IMG_20260501_101500.jpg").stat().st_size,
            "year_month": "2026-05",
            "photo_day": "2026-05-01",
            "has_paired_primary": 0,
            "paired_raw_count": 0,
            "has_live_photo": 1,
            "trashed": 0,
            "trash_reason": "",
        },
        {
            "library_id": "main",
            "rel_path": "2026/clip_20260502_120000.mp4",
            "file_name": "clip_20260502_120000.mp4",
            "stem": "clip_20260502_120000",
            "ext": ".mp4",
            "media_kind": "video",
            "file_size": 14,
            "year_month": "2026-05",
            "photo_day": "2026-05-02",
            "has_paired_primary": 0,
            "paired_raw_count": 0,
            "has_live_photo": 0,
            "trashed": 0,
            "trash_reason": "",
        },
    ]
    assert snap1 == expected_snap1

    # Second rescan with no changes must be a complete no-op
    res2 = store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
    assert res2["added"] == 0
    assert res2["updated"] == 0
    assert res2["pruned"] == 0
    assert _snapshot_photos(store, lib_dir) == expected_snap1

    # Third rescan: add one file, modify one file size, remove one file
    _make_jpg(lib_dir / "2026" / "IMG_20260503_090000.jpg", (90, 90, 90))
    solo_path = lib_dir / "2025" / "2025年04月02日" / "SOLO_001.ARW"
    solo_path.write_bytes(b"arw-solo-updated")
    os.utime(solo_path, ns=(solo_path.stat().st_atime_ns, solo_path.stat().st_mtime_ns + 1_000_000))
    (lib_dir / "2026" / "clip_20260502_120000.mp4").unlink()

    res3 = store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
    assert res3["added"] == 1
    assert res3["updated"] == 1
    assert res3["pruned"] == 1
    assert res3["total_active"] == 6
    snap3 = _snapshot_photos(store, lib_dir)
    assert [row["rel_path"] for row in snap3] == [
        "2025/2025年04月02日/P4020001.JPG",
        "2025/2025年04月02日/P4020001.ORF",
        "2025/2025年04月02日/SOLO_001.ARW",
        "2026/IMG_20260501_101500.MOV",
        "2026/IMG_20260501_101500.jpg",
        "2026/IMG_20260503_090000.jpg",
    ]
    solo_row = next(r for r in snap3 if r["file_name"] == "SOLO_001.ARW")
    assert solo_row["file_size"] == 16


def test_unreadable_media_is_kept_out_and_pruned_when_it_reappears_broken(tmp_path: Path) -> None:
    """Broken/partial downloads must not pollute the gallery, but healing a file re-imports it."""
    lib_dir = tmp_path / "broken_root"
    data_dir = tmp_path / "album_data"
    _make_jpg(lib_dir / "good.jpg")
    broken = lib_dir / "partial.heic"
    broken.write_bytes(b"\x11\x22\x33\x44corrupt_sector" * 20)
    (lib_dir / "empty.jpg").write_bytes(b"")
    # RAW and video use their own probes; an arbitrary header is not filtered here.
    (lib_dir / "solo.ARW").write_bytes(b"arw-solo")
    (lib_dir / "clip.mp4").write_bytes(b"fake-mp4-video")

    store = AlbumStore(
        data_dir,
        default_roots=[{"library_id": "main", "label": "破损图库", "root_path": str(lib_dir)}],
    )
    r1 = store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
    assert r1["added"] == 3
    names1 = {r["file_name"] for r in _snapshot_photos(store, lib_dir)}
    assert names1 == {"good.jpg", "solo.ARW", "clip.mp4"}

    # Healing the broken file: next scan must insert it back.
    good = lib_dir / "good.jpg"
    broken.write_bytes(good.read_bytes())
    r2 = store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
    assert r2["added"] == 1
    assert "partial.heic" in {r["file_name"] for r in _snapshot_photos(store, lib_dir)}

    # Breaking it again: the stale DB row is pruned (file on disk is untouched).
    broken.write_bytes(b"\x11\x22\x33\x44corrupt_sector" * 20)
    r3 = store.rescan_libraries(import_trim_metadata=False, probe_exif_for_new=False)
    assert r3["pruned"] == 1
    assert broken.is_file()  # only the DB row is removed, never the source file
    assert "partial.heic" not in {r["file_name"] for r in _snapshot_photos(store, lib_dir)}

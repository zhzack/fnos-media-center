"""Tests for dataset workspace setup and photo preprocessing."""

import json
from pathlib import Path

from PIL import Image

from spatial_lab.dataset_prep import init_scene_workspace, prepare_image_folder


def test_init_scene_workspace_creates_expected_dirs(tmp_path: Path):
    root = init_scene_workspace("demo/scene", base_dir=tmp_path)
    assert (root / "raw").is_dir()
    assert (root / "images").is_dir()
    assert (root / "sparse").is_dir()
    assert (root / "outputs").is_dir()
    assert (root / "README.txt").is_file()


def test_prepare_image_folder_resizes_transposes_and_writes_manifest(tmp_path: Path):
    raw_dir = tmp_path / "raw"
    out_dir = tmp_path / "images"
    raw_dir.mkdir()

    # Large landscape image -> scaled down to max_edge=800
    large = Image.new("RGBA", (2000, 1000), (120, 180, 240, 255))
    large.save(raw_dir / "photo_a.png")

    # Small portrait image with EXIF Orientation=6 (90 deg CW -> 200x400 becomes 400x200)
    portrait = Image.new("RGB", (200, 400), (10, 20, 30))
    exif = portrait.getexif()
    exif[0x0112] = 6
    portrait.save(raw_dir / "photo_b.jpg", exif=exif)

    # Corrupted file should be skipped cleanly
    (raw_dir / "broken.jpg").write_bytes(b"not-a-jpeg")

    manifest = prepare_image_folder(raw_dir, out_dir, max_edge=800)
    assert manifest.total_processed == 2
    assert manifest.skipped_files == ["broken.jpg"]

    out_files = sorted(out_dir.glob("frame_*.jpg"))
    assert [p.name for p in out_files] == ["frame_0001.jpg", "frame_0002.jpg"]

    with Image.open(out_files[0]) as img1:
        assert img1.size == (800, 400)
    with Image.open(out_files[1]) as img2:
        assert img2.size == (400, 200)

    saved_manifest = json.loads((out_dir / "dataset_manifest.json").read_text(encoding="utf-8"))
    assert saved_manifest["total_processed"] == 2

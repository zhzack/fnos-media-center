"""Dataset workspace initialization, image resizing, and video frame extraction."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

SUPPORTED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}


@dataclass(frozen=True)
class PreparedImageInfo:
    """Metadata for a single normalized dataset image."""

    source: str
    output: str
    width: int
    height: int


@dataclass(frozen=True)
class DatasetManifest:
    """Summary manifest emitted after image preparation."""

    created_at: str
    source_dir: str
    output_dir: str
    max_edge: int
    total_processed: int
    skipped_files: list[str]
    images: list[PreparedImageInfo]


def init_scene_workspace(scene_name: str, base_dir: Path | str = "datasets") -> Path:
    """Create a standard directory structure for a 3D capture scene."""
    clean_name = scene_name.strip().replace("\\", "_").replace("/", "_")
    if not clean_name:
        raise ValueError("scene_name must not be empty")

    root = Path(base_dir) / clean_name
    for sub in ("raw", "images", "sparse", "outputs"):
        (root / sub).mkdir(parents=True, exist_ok=True)

    guide = root / "README.txt"
    if not guide.exists():
        guide.write_text(
            f"Scene workspace: {clean_name}\n"
            "- raw/: Put original camera photos or walkthrough video here.\n"
            "- images/: Put resized/EXIF-corrected photos (via spatial-lab prepare-images or extract-frames).\n"
            "- sparse/: COLMAP sparse output directory.\n"
            "- outputs/: Final .ply / .usdz / .glb / .obj assets.\n",
            encoding="utf-8",
        )
    return root


def _require_pillow():
    try:
        from PIL import Image, ImageOps  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "Pillow is required for image preparation. Install it with: pip install pillow"
        ) from exc
    return Image, ImageOps


def prepare_image_folder(
    input_dir: Path | str,
    output_dir: Path | str,
    max_edge: int = 1600,
    jpeg_quality: int = 95,
) -> DatasetManifest:
    """Normalize EXIF orientation, downscale oversized photos, and write clean RGB JPEGs."""
    if max_edge <= 0:
        raise ValueError("max_edge must be a positive integer")

    Image, ImageOps = _require_pillow()

    src_root = Path(input_dir)
    dst_root = Path(output_dir)
    if not src_root.is_dir():
        raise FileNotFoundError(f"Input directory does not exist: {src_root}")

    dst_root.mkdir(parents=True, exist_ok=True)
    candidates = sorted(
        p for p in src_root.iterdir()
        if p.is_file() and p.suffix.lower() in SUPPORTED_IMAGE_EXTENSIONS
    )

    processed: list[PreparedImageInfo] = []
    skipped: list[str] = []

    for src_path in candidates:
        try:
            with Image.open(src_path) as img:
                oriented = ImageOps.exif_transpose(img)
                rgb = oriented.convert("RGB")
                width, height = rgb.size
                longest = max(width, height)
                if longest > max_edge:
                    scale = max_edge / float(longest)
                    new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
                    rgb = rgb.resize(new_size, Image.Resampling.LANCZOS)
                    width, height = rgb.size

                out_name = f"frame_{len(processed) + 1:04d}.jpg"
                out_path = dst_root / out_name
                rgb.save(out_path, format="JPEG", quality=jpeg_quality, subsampling=0)
                processed.append(
                    PreparedImageInfo(
                        source=src_path.name,
                        output=out_name,
                        width=width,
                        height=height,
                    )
                )
        except Exception:
            skipped.append(src_path.name)

    manifest = DatasetManifest(
        created_at=datetime.now(timezone.utc).isoformat(),
        source_dir=str(src_root.resolve()),
        output_dir=str(dst_root.resolve()),
        max_edge=max_edge,
        total_processed=len(processed),
        skipped_files=skipped,
        images=processed,
    )
    (dst_root / "dataset_manifest.json").write_text(
        json.dumps(asdict(manifest), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return manifest


def extract_frames_from_video(
    video_path: Path | str,
    output_dir: Path | str,
    fps: float = 2.0,
    max_edge: int | None = 1600,
) -> list[Path]:
    """Extract evenly spaced JPEG frames from a walkthrough video using ffmpeg."""
    if fps <= 0:
        raise ValueError("fps must be greater than 0")
    if max_edge is not None and max_edge <= 0:
        raise ValueError("max_edge must be positive when provided")

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg not found in PATH. Please install ffmpeg first.")

    src_video = Path(video_path)
    if not src_video.is_file():
        raise FileNotFoundError(f"Video file does not exist: {src_video}")

    dst_root = Path(output_dir)
    dst_root.mkdir(parents=True, exist_ok=True)

    filters = [f"fps={fps}"]
    if max_edge is not None:
        # Scale proportionally so longest side <= max_edge without upscaling smaller frames
        filters.append(
            f"scale='if(gt(iw,ih),min(iw,{max_edge}),-2)':'if(gt(ih,iw),min(ih,{max_edge}),-2)'"
        )

    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src_video),
        "-vf",
        ",".join(filters),
        "-qscale:v",
        "2",
        str(dst_root / "frame_%04d.jpg"),
    ]
    subprocess.run(cmd, check=True)
    return sorted(dst_root.glob("frame_*.jpg"))

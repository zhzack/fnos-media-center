"""macOS Apple Silicon (M4 / MPS) helper for .ply parallax preview and camera-script export."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT / "src"))

from spatial_lab.gaussian_preview import (  # noqa: E402
    CameraScript,
    generate_parallax_previews,
    render_camera_script,
)
from spatial_lab.ply_inspector import inspect_ply  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="Run .ply parallax preview or camera-script render on MPS.")
    sub = parser.add_subparsers(dest="mode", required=True)

    p_prev = sub.add_parser("preview", help="Inspect .ply and generate parallax strip/depth/GIF.")
    p_prev.add_argument("-i", "--input", required=True, type=Path)
    p_prev.add_argument("-o", "--output", required=True, type=Path)
    p_prev.add_argument("--stem", required=True)
    p_prev.add_argument("--max-edge", type=int, default=720)
    p_prev.add_argument("--no-preview", action="store_true")

    p_scr = sub.add_parser("script", help="Render non-destructive camera script MP4/GIF.")
    p_scr.add_argument("-i", "--input", required=True, type=Path)
    p_scr.add_argument("-s", "--script", required=True, type=Path)
    p_scr.add_argument("-o", "--output", required=True, type=Path)
    p_scr.add_argument("--stem", required=True)

    args = parser.parse_args()
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.mode == "preview":
        ply_report = inspect_ply(args.input).to_dict()
        if not args.no_preview:
            generate_parallax_previews(
                args.input,
                out_dir,
                stem=args.stem,
                device="mps",
                preview_max_edge=args.max_edge,
            )
        metrics = {"platform": "macos-mps-preview", "ply_report": ply_report}
        (out_dir / f"{args.stem}_metrics.json").write_text(
            json.dumps(metrics, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return 0

    script_data = json.loads(Path(args.script).read_text(encoding="utf-8"))
    script = CameraScript.from_dict(script_data)
    render_res = render_camera_script(
        args.input,
        out_dir,
        script,
        stem=args.stem,
        device="mps",
    )
    metrics = {
        "platform": f"macos-mps-script ({render_res.get('device', 'mps')})",
        "render_sec": render_res.get("render_sec"),
        "frame_count": render_res.get("frame_count"),
        "fps": render_res.get("fps"),
        "width": render_res.get("width"),
        "height": render_res.get("height"),
    }
    (out_dir / f"{args.stem}_metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

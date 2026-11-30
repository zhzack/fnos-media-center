"""Windows AMD RX 9070 XT (ROCm) runner for Apple ml-sharp single-image 3DGS."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
for extra in (str(PROJECT_ROOT / "src"), str(PROJECT_ROOT / "scripts")):
    if extra not in sys.path:
        sys.path.insert(0, extra)

from rdna4_gemm_patch import apply_rdna4_gemm_patch  # noqa: E402
from spatial_lab.sharp_common import (  # noqa: E402
    ensure_vendor_sharp_on_path,
    infer_sharp_gaussians,
    load_sharp_predictor,
)

ensure_vendor_sharp_on_path(PROJECT_ROOT)

import torch  # noqa: E402
from sharp.utils.gaussians import save_ply  # noqa: E402
from spatial_lab.gaussian_preview import generate_parallax_previews  # noqa: E402
from spatial_lab.ply_inspector import inspect_ply  # noqa: E402


def run_windows_rocm(
    input_path: Path,
    output_dir: Path,
    checkpoint_path: Path | None = None,
    render_preview: bool = True,
) -> dict[str, object]:
    """Run SHARP inference on Windows ROCm (AMD RX 9070 XT) without gsplat CUDA dependency."""
    if not torch.cuda.is_available():
        raise RuntimeError(
            "PyTorch GPU (ROCm/CUDA) is not available in this Python environment. "
            "Verify torch+rocmsdk installation first."
        )

    device_name = torch.cuda.get_device_name(0)
    rdna4_patched = False
    if any(tag in device_name.lower() for tag in ("9070", "9060", "r9700", "gfx12")):
        rdna4_patched = apply_rdna4_gemm_patch()
    device = torch.device("cuda")
    output_dir.mkdir(parents=True, exist_ok=True)

    predictor, load_sec = load_sharp_predictor(device, checkpoint_path=checkpoint_path)
    torch.cuda.synchronize()

    torch.cuda.reset_peak_memory_stats()
    t_inf0 = time.perf_counter()
    gaussians, f_px, (width, height) = infer_sharp_gaussians(predictor, input_path, device)
    torch.cuda.synchronize()
    infer_sec = time.perf_counter() - t_inf0
    peak_vram_gb = round(torch.cuda.max_memory_allocated() / (1024**3), 2)

    ply_path = output_dir / f"{input_path.stem}.ply"
    save_ply(gaussians, f_px, (height, width), ply_path)
    ply_report = inspect_ply(ply_path).to_dict()

    del predictor, gaussians
    torch.cuda.empty_cache()

    previews = {}
    if render_preview:
        previews = generate_parallax_previews(ply_path, output_dir, stem=input_path.stem, device="cuda")

    summary = {
        "platform": "windows-rocm",
        "torch_version": torch.__version__,
        "device_name": device_name,
        "rdna4_gemm_patch_active": rdna4_patched,
        "input_image": str(input_path.resolve()),
        "input_resolution": [width, height],
        "focal_length_px": round(f_px, 2),
        "model_load_sec": round(load_sec, 3),
        "inference_sec": round(infer_sec, 3),
        "peak_vram_gb": peak_vram_gb,
        "ply_path": str(ply_path.resolve()),
        "ply_report": ply_report,
        "previews": previews,
    }
    (output_dir / f"{input_path.stem}_metrics.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Run ml-sharp on Windows AMD ROCm (RX 9070 XT).")
    parser.add_argument("-i", "--input", required=True, type=Path, help="Input 2D image path.")
    parser.add_argument("-o", "--output", required=True, type=Path, help="Output directory.")
    parser.add_argument("-c", "--checkpoint", type=Path, default=None, help="Local sharp_2572gikvuh.pt path.")
    parser.add_argument("--no-preview", action="store_true", help="Skip rendering parallax previews.")
    args = parser.parse_args()

    result = run_windows_rocm(
        args.input,
        args.output,
        checkpoint_path=args.checkpoint,
        render_preview=not args.no_preview,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

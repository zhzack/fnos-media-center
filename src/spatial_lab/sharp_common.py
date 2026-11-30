"""Shared SHARP tensor preprocessing, unprojection, and checkpoint helpers."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Any

DEFAULT_MODEL_URL = "https://ml-site.cdn-apple.com/models/sharp/sharp_2572gikvuh.pt"


def ensure_vendor_sharp_on_path(project_root: Path) -> None:
    """Add vendored apple/ml-sharp/src and project src/ to sys.path."""
    for candidate in (project_root / "src", project_root / "vendor" / "ml-sharp" / "src"):
        s = str(candidate)
        if s not in sys.path:
            sys.path.insert(0, s)


def load_sharp_predictor(
    device: Any,
    checkpoint_path: Path | None = None,
) -> tuple[Any, float]:
    """Load RGBGaussianPredictor weights onto target PyTorch device and return (predictor, load_sec)."""
    import torch
    from sharp.models import PredictorParams, create_predictor

    t0 = time.perf_counter()
    if checkpoint_path and checkpoint_path.is_file():
        state_dict = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
    else:
        state_dict = torch.hub.load_state_dict_from_url(DEFAULT_MODEL_URL, progress=True)

    predictor = create_predictor(PredictorParams())
    predictor.load_state_dict(state_dict)
    predictor.eval().to(device)
    load_sec = time.perf_counter() - t0
    return predictor, load_sec


def infer_sharp_gaussians(
    predictor: Any,
    image_path: Path,
    device: Any,
) -> tuple[Any, float, tuple[int, int]]:
    """Run single-image SHARP inference and unproject NDC Gaussians into metric coordinates."""
    import torch
    import torch.nn.functional as F
    from sharp.utils import io as sharp_io
    from sharp.utils.gaussians import unproject_gaussians

    image_np, _, f_px = sharp_io.load_rgb(image_path)
    height, width = image_np.shape[:2]
    internal_shape = (1536, 1536)

    with torch.no_grad():
        image_pt = torch.from_numpy(image_np.copy()).float().to(device).permute(2, 0, 1) / 255.0
        disparity_factor = torch.tensor([f_px / width], dtype=torch.float32, device=device)
        resized = F.interpolate(
            image_pt[None],
            size=(internal_shape[1], internal_shape[0]),
            mode="bilinear",
            align_corners=True,
        )
        gaussians_ndc = predictor(resized, disparity_factor)

        intrinsics = torch.tensor(
            [[f_px, 0, width / 2, 0], [0, f_px, height / 2, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
            dtype=torch.float32,
            device=device,
        )
        intrinsics_resized = intrinsics.clone()
        intrinsics_resized[0] *= internal_shape[0] / width
        intrinsics_resized[1] *= internal_shape[1] / height
        gaussians = unproject_gaussians(
            gaussians_ndc,
            torch.eye(4, device=device),
            intrinsics_resized,
            internal_shape,
        )

    return gaussians, float(f_px), (width, height)

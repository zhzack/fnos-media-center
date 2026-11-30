"""Pure-PyTorch 3D Gaussian Splatting parallax preview & depth renderer.

Works across AMD ROCm (Windows/Linux), NVIDIA CUDA, Apple Silicon MPS, and CPU
without requiring CUDA-only ``gsplat`` C++ extensions.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


@dataclass(frozen=True)
class LoadedGaussians:
    """In-memory representation of a SHARP / 3DGS .ply file."""

    xyz: np.ndarray        # (N, 3) float32
    rgb_linear: np.ndarray # (N, 3) float32 in [0, 1]
    opacity: np.ndarray    # (N,) float32 in [0, 1]
    scale: np.ndarray      # (N, 3) float32
    focal_px: float
    width: int
    height: int
    color_space: str
    rot: np.ndarray | None = None      # (N, 4) float32 [qw, qx, qy, qz]
    rgb_srgb: np.ndarray | None = None # (N, 3) float32 in [0, 1]


def _srgb_to_linear(arr: np.ndarray) -> np.ndarray:
    arr = np.clip(arr, 0.0, 1.0)
    return np.where(arr <= 0.04045, arr / 12.92, ((arr + 0.055) / 1.055) ** 2.4)


def _linear_to_srgb(arr: np.ndarray) -> np.ndarray:
    arr = np.clip(arr, 0.0, 1.0)
    return np.where(arr <= 0.0031308, arr * 12.92, 1.055 * (arr ** (1.0 / 2.4)) - 0.055)


def load_gaussians_from_ply(ply_path: Path | str) -> LoadedGaussians:
    """Load centers, colors, opacities, scales, rotations, and camera metadata from a 3DGS .ply."""
    from plyfile import PlyData

    plydata = PlyData.read(str(ply_path))
    vertex = next(el for el in plydata.elements if el.name == "vertex")

    xyz = np.stack([np.asarray(vertex["x"]), np.asarray(vertex["y"]), np.asarray(vertex["z"])], axis=1).astype(np.float32)
    f_dc = np.stack([np.asarray(vertex["f_dc_0"]), np.asarray(vertex["f_dc_1"]), np.asarray(vertex["f_dc_2"])], axis=1).astype(np.float32)

    c0 = math.sqrt(1.0 / (4.0 * math.pi))
    rgb_direct = np.clip(f_dc * c0 + 0.5, 0.0, 1.0).astype(np.float32)

    opacity_logits = np.asarray(vertex["opacity"], dtype=np.float32)
    opacity = 1.0 / (1.0 + np.exp(-np.clip(opacity_logits, -20.0, 20.0)))

    scale_logits = np.stack(
        [np.asarray(vertex["scale_0"]), np.asarray(vertex["scale_1"]), np.asarray(vertex["scale_2"])],
        axis=1,
    ).astype(np.float32)
    scale = np.exp(np.clip(scale_logits, -20.0, 10.0))

    has_rot = all(f"rot_{i}" in vertex for i in range(4))
    if has_rot:
        rot_raw = np.stack(
            [np.asarray(vertex[f"rot_{i}"]) for i in range(4)],
            axis=1,
        ).astype(np.float32)
        qlen = np.linalg.norm(rot_raw, axis=-1, keepdims=True)
        rot = rot_raw / np.maximum(qlen, 1e-6)
    else:
        rot = None

    supplement = {}
    for el in plydata.elements:
        if el.name == "vertex":
            continue
        for key in ("intrinsic", "image_size", "color_space"):
            if key in el and key not in supplement:
                supplement[key] = np.asarray(el[key])

    if "intrinsic" in supplement and len(supplement["intrinsic"]) == 9 and "image_size" in supplement:
        intrinsic_mat = supplement["intrinsic"].reshape(3, 3)
        focal_px = float(intrinsic_mat[0, 0])
        width = int(supplement["image_size"][0])
        height = int(supplement["image_size"][1])
    else:
        focal_px = 512.0
        width, height = 640, 480

    cs_idx = int(supplement["color_space"][0]) if "color_space" in supplement else 1
    color_space = "sRGB" if cs_idx == 1 else "linearRGB"
    rgb_linear = _srgb_to_linear(rgb_direct).astype(np.float32) if color_space == "sRGB" else rgb_direct

    return LoadedGaussians(
        xyz=xyz,
        rgb_linear=rgb_linear,
        opacity=opacity,
        scale=scale,
        focal_px=focal_px,
        width=width,
        height=height,
        color_space=color_space,
        rot=rot,
        rgb_srgb=rgb_direct,
    )


def _select_device(preferred: str = "auto"):
    import torch

    if preferred != "auto":
        return torch.device(preferred)
    if torch.cuda.is_available():
        return torch.device("cuda")
    mps = getattr(getattr(torch, "backends", None), "mps", None)
    if mps is not None and mps.is_available():
        return torch.device("mps")
    return torch.device("cpu")


def _look_at_extrinsics(eye: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Build 4x4 world-to-camera matrix in OpenCV convention (x right, y down, z forward)."""
    forward = target - eye
    forward = forward / np.linalg.norm(forward)
    world_up = np.array([0.0, -1.0, 0.0], dtype=np.float32)
    right = np.cross(forward, world_up)
    right = right / np.linalg.norm(right)
    down = np.cross(forward, right)

    R_cam_to_world = np.stack([right, down, forward], axis=1)
    R_w2c = R_cam_to_world.T
    t_w2c = -R_w2c @ eye
    mat = np.eye(4, dtype=np.float32)
    mat[:3, :3] = R_w2c
    mat[:3, 3] = t_w2c
    return mat


def compute_cov3d_tensors(rot_t, scale_t):
    """Precompute 6 upper-triangular components of 3D covariance Sigma = R S^2 R^T.

    Args:
        rot_t: (N, 4) tensor [qw, qx, qy, qz]
        scale_t: (N, 3) tensor [sx, sy, sz]

    Returns:
        (N, 6) tensor containing (cov00, cov01, cov02, cov11, cov12, cov22).
    """
    import torch

    qlen = torch.norm(rot_t, dim=-1, keepdim=True).clamp(min=1e-6)
    q = rot_t / qlen
    qw, qx, qy, qz = q[:, 0], q[:, 1], q[:, 2], q[:, 3]
    sx, sy, sz = scale_t[:, 0], scale_t[:, 1], scale_t[:, 2]

    r00 = (1.0 - 2.0 * (qy * qy + qz * qz)) * sx
    r01 = 2.0 * (qx * qy - qw * qz) * sy
    r02 = 2.0 * (qx * qz + qw * qy) * sz
    r10 = 2.0 * (qx * qy + qw * qz) * sx
    r11 = (1.0 - 2.0 * (qx * qx + qz * qz)) * sy
    r12 = 2.0 * (qy * qz - qw * qx) * sz
    r20 = 2.0 * (qx * qz - qw * qy) * sx
    r21 = 2.0 * (qy * qz + qw * qx) * sy
    r22 = (1.0 - 2.0 * (qx * qx + qy * qy)) * sz

    cov00 = r00 * r00 + r01 * r01 + r02 * r02
    cov01 = r00 * r10 + r01 * r11 + r02 * r12
    cov02 = r00 * r20 + r01 * r21 + r02 * r22
    cov11 = r10 * r10 + r11 * r11 + r12 * r12
    cov12 = r10 * r20 + r11 * r21 + r12 * r22
    cov22 = r20 * r20 + r21 * r21 + r22 * r22

    return torch.stack([cov00, cov01, cov02, cov11, cov12, cov22], dim=-1)


def render_view_from_tensors(
    xyz_t,
    rgb_t,
    opacity_t,
    radius_3d_t,
    extrinsics_np: np.ndarray,
    fx: float,
    fy: float,
    width: int,
    height: int,
    num_slabs: int = 36,
    cov3d_t=None,
    blend_srgb: bool = True,
) -> tuple[np.ndarray, np.ndarray]:
    """Render RGB (H,W,3 uint8) and Depth (H,W float32) via anisotropic Gaussian splatting."""
    import torch

    device = xyz_t.device
    E = torch.from_numpy(extrinsics_np).to(device=device, dtype=torch.float32)
    W = E[:3, :3]
    t = E[:3, 3]
    xyz_cam = xyz_t @ W.T + t
    z = xyz_cam[:, 2]

    inv_z = 1.0 / z.clamp(min=0.05)
    inv_z2 = inv_z * inv_z
    x_cam = xyz_cam[:, 0]
    y_cam = xyz_cam[:, 1]

    cx = width * 0.5
    cy = height * 0.5
    u = fx * x_cam * inv_z + cx
    v = fy * y_cam * inv_z + cy

    if cov3d_t is not None:
        t00 = (fx * inv_z).unsqueeze(-1) * W[0] - (fx * x_cam * inv_z2).unsqueeze(-1) * W[2]
        t10 = (fy * inv_z).unsqueeze(-1) * W[1] - (fy * y_cam * inv_z2).unsqueeze(-1) * W[2]

        c00 = cov3d_t[:, 0]
        c01 = cov3d_t[:, 1]
        c02 = cov3d_t[:, 2]
        c11 = cov3d_t[:, 3]
        c12 = cov3d_t[:, 4]
        c22 = cov3d_t[:, 5]

        ct0_0 = c00 * t00[:, 0] + c01 * t00[:, 1] + c02 * t00[:, 2]
        ct0_1 = c01 * t00[:, 0] + c11 * t00[:, 1] + c12 * t00[:, 2]
        ct0_2 = c02 * t00[:, 0] + c12 * t00[:, 1] + c22 * t00[:, 2]

        ct1_0 = c00 * t10[:, 0] + c01 * t10[:, 1] + c02 * t10[:, 2]
        ct1_1 = c01 * t10[:, 0] + c11 * t10[:, 1] + c12 * t10[:, 2]
        ct1_2 = c02 * t10[:, 0] + c12 * t10[:, 1] + c22 * t10[:, 2]

        cov_a = t00[:, 0] * ct0_0 + t00[:, 1] * ct0_1 + t00[:, 2] * ct0_2 + 0.3
        cov_b = t00[:, 0] * ct1_0 + t00[:, 1] * ct1_1 + t00[:, 2] * ct1_2
        cov_c = t10[:, 0] * ct1_0 + t10[:, 1] * ct1_1 + t10[:, 2] * ct1_2 + 0.3

        det = cov_a * cov_c - cov_b * cov_b
        mid = 0.5 * (cov_a + cov_c)
        term = torch.sqrt(torch.clamp(mid * mid - det, min=0.01))
        lambda1 = mid + term
        rad = torch.clamp(2.0 * torch.sqrt(lambda1), min=0.8, max=16.0)

        inv_det = 1.0 / det.clamp(min=1e-5)
        conic_a = cov_c * inv_det
        conic_b = -cov_b * inv_det
        conic_c = cov_a * inv_det
        valid = (z > 0.05) & (det > 0.0) & (opacity_t > 0.01) & (u + rad >= 0.0) & (u - rad < width) & (v + rad >= 0.0) & (v - rad < height)
    else:
        sigma_v = torch.clamp(fx * radius_3d_t / z.clamp(min=0.05), min=0.6, max=8.0)
        rad = sigma_v * 2.0
        inv_var = 1.0 / (sigma_v ** 2)
        conic_a = inv_var
        conic_b = torch.zeros_like(inv_var)
        conic_c = inv_var
        valid = (z > 0.05) & (opacity_t > 0.01) & (u + rad >= 0.0) & (u - rad < width) & (v + rad >= 0.0) & (v - rad < height)

    idx = torch.nonzero(valid, as_tuple=False).squeeze(-1)
    if idx.numel() == 0:
        return np.zeros((height, width, 3), dtype=np.uint8), np.zeros((height, width), dtype=np.float32)

    z_v = z[idx]
    order = torch.argsort(z_v, descending=True)  # Far -> Near
    idx = idx[order]
    z_v = z_v[order]
    u_v = u[idx]
    v_v = v[idx]
    rgb_v = rgb_t[idx]
    op_v = opacity_t[idx]
    ca_v = conic_a[idx]
    cb_v = conic_b[idx]
    cc_v = conic_c[idx]

    hw = height * width
    canvas_rgb = torch.zeros((hw, 3), device=device, dtype=torch.float32)
    canvas_depth = torch.zeros((hw,), device=device, dtype=torch.float32)
    canvas_alpha = torch.zeros((hw,), device=device, dtype=torch.float32)

    total = idx.numel()
    slab_size = max(1, math.ceil(total / num_slabs))
    offsets = [(dx, dy) for dy in range(-3, 4) for dx in range(-3, 4) if dx * dx + dy * dy <= 16]

    for start in range(0, total, slab_size):
        end = min(start + slab_size, total)
        u_s = u_v[start:end]
        v_s = v_v[start:end]
        z_s = z_v[start:end]
        op_s = op_v[start:end]
        rgb_s = rgb_v[start:end]
        ca_s = ca_v[start:end]
        cb_s = cb_v[start:end]
        cc_s = cc_v[start:end]

        px0 = torch.round(u_s).to(torch.int64)
        py0 = torch.round(v_s).to(torch.int64)

        slab_tau = torch.zeros((hw,), device=device, dtype=torch.float32)
        slab_rgb = torch.zeros((hw, 3), device=device, dtype=torch.float32)
        slab_z = torch.zeros((hw,), device=device, dtype=torch.float32)

        for dx, dy in offsets:
            px = px0 + dx
            py = py0 + dy
            in_bounds = (px >= 0) & (px < width) & (py >= 0) & (py < height)
            if not torch.any(in_bounds):
                continue
            ib = torch.nonzero(in_bounds, as_tuple=False).squeeze(-1)
            flat_idx = py[ib] * width + px[ib]
            diff_x = px[ib].float() - u_s[ib]
            diff_y = py[ib].float() - v_s[ib]
            r2 = ca_s[ib] * (diff_x * diff_x) + 2.0 * cb_s[ib] * (diff_x * diff_y) + cc_s[ib] * (diff_y * diff_y)
            w_mask = r2 <= 4.0
            if not torch.any(w_mask):
                continue
            ib = ib[w_mask]
            flat_idx = flat_idx[w_mask]
            r2 = r2[w_mask]
            w = torch.exp(-0.5 * r2) * op_s[ib]

            slab_tau.index_add_(0, flat_idx, w)
            slab_rgb.index_add_(0, flat_idx, rgb_s[ib] * w.unsqueeze(-1))
            slab_z.index_add_(0, flat_idx, z_s[ib] * w)

        alpha_slab = 1.0 - torch.exp(-slab_tau)
        denom = slab_tau.clamp(min=1e-6)
        has_mass = slab_tau > 1e-6
        col_slab = torch.where(has_mass.unsqueeze(-1), slab_rgb / denom.unsqueeze(-1), 0.0)
        z_slab = torch.where(has_mass, slab_z / denom, 0.0)

        one_minus_a = 1.0 - alpha_slab
        canvas_rgb = col_slab * alpha_slab.unsqueeze(-1) + canvas_rgb * one_minus_a.unsqueeze(-1)
        canvas_depth = z_slab * alpha_slab + canvas_depth * one_minus_a
        canvas_alpha = alpha_slab + canvas_alpha * one_minus_a

    if blend_srgb:
        rgb_np = (canvas_rgb.view(height, width, 3).detach().cpu().numpy().clip(0.0, 1.0) * 255.0).astype(np.uint8)
    else:
        rgb_lin_np = canvas_rgb.view(height, width, 3).detach().cpu().numpy()
        rgb_np = (_linear_to_srgb(rgb_lin_np) * 255.0).clip(0, 255).astype(np.uint8)
    depth_np = canvas_depth.view(height, width).detach().cpu().numpy()
    return rgb_np, depth_np


def _colorize_depth(depth_np: np.ndarray) -> np.ndarray:
    valid = depth_np > 0.05
    if not np.any(valid):
        return np.zeros((*depth_np.shape, 3), dtype=np.uint8)
    inv_d = np.zeros_like(depth_np)
    inv_d[valid] = 1.0 / np.clip(depth_np[valid], 0.1, 100.0)
    lo = float(np.percentile(inv_d[valid], 2))
    hi = float(np.percentile(inv_d[valid], 98))
    norm = np.clip((inv_d - lo) / max(hi - lo, 1e-5), 0.0, 1.0)
    # Warm-to-cool depth colormap (near=warm orange/yellow, far=deep indigo)
    r = np.clip(1.6 * norm - 0.1, 0.0, 1.0)
    g = np.clip(1.4 * np.sin(math.pi * norm * 0.85), 0.0, 1.0)
    b = np.clip(1.0 - 0.9 * norm + 0.15 * np.sin(math.pi * norm), 0.0, 1.0)
    colored = np.stack([r, g, b], axis=-1)
    colored[~valid] = 0.0
    return (colored * 255.0).astype(np.uint8)


def _vision_pro_wobble_offset(
    phase_rad: float,
    near_depth: float,
    fov_diag: float = 1.8,
    amp: float = 1.0,
) -> np.ndarray:
    """Compute Apple Vision Pro / SHARP `rotate_forward` 3D parallax breathing eye offset."""
    diag = max(1.15, min(2.35, float(fov_diag)))
    max_x = 0.07 * diag * float(near_depth) * float(amp)
    max_z = 0.12 * float(near_depth) * float(amp)
    return np.array(
        [
            max_x * math.sin(phase_rad),
            0.35 * max_x * math.sin(2.0 * phase_rad),
            0.5 * max_z * (1.0 - math.cos(phase_rad)),
        ],
        dtype=np.float32,
    )


def generate_parallax_previews(
    ply_path: Path | str,
    output_dir: Path | str,
    stem: str | None = None,
    device: str = "auto",
    preview_max_edge: int = 720,
    num_gif_frames: int = 24,
) -> dict[str, str]:
    """Render left/center/right strip, depth map, and wobble GIF from a SHARP .ply."""
    import torch

    loaded = load_gaussians_from_ply(ply_path)
    dev = _select_device(device)
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    name = stem or Path(ply_path).stem

    scale_render = min(1.0, preview_max_edge / float(max(loaded.width, loaded.height)))
    rw = max(2, int(round(loaded.width * scale_render)))
    rh = max(2, int(round(loaded.height * scale_render)))
    fx = loaded.focal_px * scale_render
    fy = loaded.focal_px * scale_render

    xyz_t = torch.from_numpy(loaded.xyz).to(dev)
    rgb_feed = torch.from_numpy(loaded.rgb_srgb if loaded.rgb_srgb is not None else loaded.rgb_linear).to(dev)
    op_t = torch.from_numpy(loaded.opacity).to(dev)
    rad_t = torch.from_numpy(np.sqrt(np.mean(loaded.scale ** 2, axis=1)).astype(np.float32)).to(dev)

    cov3d_t = None
    if loaded.rot is not None:
        cov3d_t = compute_cov3d_tensors(
            torch.from_numpy(loaded.rot).to(dev),
            torch.from_numpy(loaded.scale).to(dev),
        )

    z_pos = loaded.xyz[:, 2]
    z_pos = z_pos[z_pos > 0.05]
    near_depth = float(np.percentile(z_pos, 10)) if len(z_pos) else 2.0
    focus_depth = max(1.5, near_depth * 1.15)
    diag = math.sqrt((rw / fx) ** 2 + (rh / fy) ** 2)
    max_x = 0.04 * near_depth
    target = np.array([0.0, 0.0, focus_depth], dtype=np.float32)

    # 1. Left / Center / Right + Depth comparison sheet
    left_rgb, _ = render_view_from_tensors(
        xyz_t, rgb_feed, op_t, rad_t, _look_at_extrinsics(np.array([-max_x, 0.0, 0.0], dtype=np.float32), target), fx, fy, rw, rh,
        cov3d_t=cov3d_t, blend_srgb=True,
    )
    center_rgb, center_depth = render_view_from_tensors(
        xyz_t, rgb_feed, op_t, rad_t, _look_at_extrinsics(np.array([0.0, 0.0, 0.0], dtype=np.float32), target), fx, fy, rw, rh,
        cov3d_t=cov3d_t, blend_srgb=True,
    )
    right_rgb, _ = render_view_from_tensors(
        xyz_t, rgb_feed, op_t, rad_t, _look_at_extrinsics(np.array([max_x, 0.0, 0.0], dtype=np.float32), target), fx, fy, rw, rh,
        cov3d_t=cov3d_t, blend_srgb=True,
    )
    depth_rgb = _colorize_depth(center_depth)

    strip = np.concatenate([left_rgb, center_rgb, right_rgb, depth_rgb], axis=1)
    strip_path = out_root / f"{name}_parallax_strip.png"
    Image.fromarray(strip).save(strip_path)

    center_path = out_root / f"{name}_center.png"
    Image.fromarray(center_rgb).save(center_path)

    depth_path = out_root / f"{name}_depth.png"
    Image.fromarray(depth_rgb).save(depth_path)

    # 2. Animated wobble GIF (rotate_forward style)
    gif_frames: list[Image.Image] = []
    for t in np.linspace(0.0, 1.0, num_gif_frames, endpoint=False):
        angle = 2.0 * math.pi * float(t)
        eye = _vision_pro_wobble_offset(angle, near_depth, diag, amp=1.0)
        frame_rgb, _ = render_view_from_tensors(
            xyz_t, rgb_feed, op_t, rad_t, _look_at_extrinsics(eye, target), fx, fy, rw, rh,
            cov3d_t=cov3d_t, blend_srgb=True,
        )
        gif_frames.append(Image.fromarray(frame_rgb))

    gif_path = out_root / f"{name}_parallax.gif"
    gif_frames[0].save(
        gif_path,
        save_all=True,
        append_images=gif_frames[1:],
        duration=55,
        loop=0,
    )

    return {
        "center_png": str(center_path.resolve()),
        "depth_png": str(depth_path.resolve()),
        "strip_png": str(strip_path.resolve()),
        "parallax_gif": str(gif_path.resolve()),
    }


@dataclass(frozen=True)
class CameraKeyframe:
    """Single camera pose keyframe along a non-destructive render script."""

    t: float
    yaw_deg: float = 0.0
    pitch_deg: float = 0.0
    dolly: float = 0.0
    zoom: float = 1.0
    pan_x: float = 0.0
    pan_y: float = 0.0

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> CameraKeyframe:
        t = float(raw.get("t", 0.0))
        if t < 0.0:
            raise ValueError("Keyframe timestamp `t` must be >= 0.")
        yaw_deg = max(-75.0, min(75.0, float(raw.get("yaw_deg", 0.0))))
        pitch_deg = max(-60.0, min(60.0, float(raw.get("pitch_deg", 0.0))))
        dolly = max(-0.8, min(0.88, float(raw.get("dolly", 0.0))))
        zoom = max(0.25, min(6.0, float(raw.get("zoom", 1.0))))
        pan_x = max(-5.0, min(5.0, float(raw.get("pan_x", 0.0))))
        pan_y = max(-5.0, min(5.0, float(raw.get("pan_y", 0.0))))
        return cls(
            t=t,
            yaw_deg=yaw_deg,
            pitch_deg=pitch_deg,
            dolly=dolly,
            zoom=zoom,
            pan_x=pan_x,
            pan_y=pan_y,
        )


_NAMED_EASINGS = {"linear", "ease_in_out", "ease_in", "ease_out", "cubic_bezier"}
_CURVE_FIELDS = ("yaw_deg", "pitch_deg", "dolly", "zoom", "pan_x", "pan_y")


def _parse_bezier_tuple(raw: Any) -> tuple[float, float, float, float]:
    if not isinstance(raw, (list, tuple)) or len(raw) != 4:
        raise ValueError("Cubic bezier curve must have exactly 4 numbers [x1, y1, x2, y2].")
    x1 = max(0.0, min(1.0, float(raw[0])))
    y1 = max(-0.6, min(1.6, float(raw[1])))
    x2 = max(0.0, min(1.0, float(raw[2])))
    y2 = max(-0.6, min(1.6, float(raw[3])))
    return (round(x1, 4), round(y1, 4), round(x2, 4), round(y2, 4))


def _normalize_curve_spec(raw: Any) -> str | tuple[float, float, float, float]:
    if isinstance(raw, (list, tuple)):
        return _parse_bezier_tuple(raw)
    name = str(raw or "ease_in_out").strip().lower()
    if name not in _NAMED_EASINGS:
        raise ValueError(f"Unsupported curve/easing: {raw}")
    if name == "ease_in":
        return (0.42, 0.0, 1.0, 1.0)
    if name == "ease_out":
        return (0.0, 0.0, 0.58, 1.0)
    return name


def _solve_cubic_bezier(u: float, x1: float, y1: float, x2: float, y2: float) -> float:
    if u <= 0.0:
        return 0.0
    if u >= 1.0:
        return 1.0
    cx = 3.0 * x1
    bx = 3.0 * (x2 - x1) - cx
    ax = 1.0 - cx - bx
    cy = 3.0 * y1
    by = 3.0 * (y2 - y1) - cy
    ay = 1.0 - cy - by

    s = u
    lo, hi = 0.0, 1.0
    for _ in range(8):
        x_est = ((ax * s + bx) * s + cx) * s - u
        if abs(x_est) < 1e-6:
            break
        if x_est < 0.0:
            lo = s
        else:
            hi = s
        dx = (3.0 * ax * s + 2.0 * bx) * s + cx
        if abs(dx) > 1e-6:
            cand = s - x_est / dx
            s = cand if lo < cand < hi else 0.5 * (lo + hi)
        else:
            s = 0.5 * (lo + hi)
    return ((ay * s + by) * s + cy) * s


def _eval_curve_spec(raw_u: float, spec: str | tuple[float, float, float, float]) -> float:
    if isinstance(spec, tuple):
        return _solve_cubic_bezier(raw_u, *spec)
    if spec == "ease_in_out":
        return 0.5 - 0.5 * math.cos(math.pi * raw_u)
    if spec == "ease_in":
        return _solve_cubic_bezier(raw_u, 0.42, 0.0, 1.0, 1.0)
    if spec == "ease_out":
        return _solve_cubic_bezier(raw_u, 0.0, 0.0, 0.58, 1.0)
    return raw_u


@dataclass(frozen=True)
class CameraScript:
    """Editable camera animation script applied read-only to an existing .ply."""

    keyframes: list[CameraKeyframe]
    duration_sec: float = 3.0
    fps: int = 24
    max_edge: int = 720
    easing: str = "ease_in_out"
    wobble_amp: float = 0.0
    wobble_speed: float = 1.0
    bezier: tuple[float, float, float, float] | None = None
    param_curves: dict[str, str | tuple[float, float, float, float]] | None = None
    output_format: str = "mp4"
    notes: str = ""

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> CameraScript:
        raw_kfs = payload.get("keyframes")
        if not isinstance(raw_kfs, list) or len(raw_kfs) < 2:
            raise ValueError("相机脚本至少需要包含 2 个关键帧（keyframes）。")
        kfs = sorted((CameraKeyframe.from_dict(item) for item in raw_kfs), key=lambda k: k.t)
        duration = float(payload.get("duration_sec") or max(kfs[-1].t, 1.0))
        duration = max(0.4, min(30.0, duration))
        fps = max(6, min(60, int(payload.get("fps", 24))))
        max_edge = max(128, min(1440, int(payload.get("max_edge", 720))))
        easing = str(payload.get("easing", "ease_in_out")).strip().lower()
        if easing not in _NAMED_EASINGS:
            raise ValueError("easing 仅支持 'linear'、'ease_in_out'、'ease_in'、'ease_out' 或 'cubic_bezier'。")
        raw_bezier = payload.get("bezier")
        bezier = _parse_bezier_tuple(raw_bezier) if raw_bezier is not None else None
        raw_pc = payload.get("param_curves")
        param_curves: dict[str, str | tuple[float, float, float, float]] | None = None
        if isinstance(raw_pc, dict) and raw_pc:
            cleaned: dict[str, str | tuple[float, float, float, float]] = {}
            for k, v in raw_pc.items():
                if str(k) in _CURVE_FIELDS and v is not None:
                    cleaned[str(k)] = _normalize_curve_spec(v)
            param_curves = cleaned or None
        wobble_amp = max(0.0, min(2.5, float(payload.get("wobble_amp", 0.0))))
        wobble_speed = max(0.25, min(4.0, float(payload.get("wobble_speed", 1.0))))
        out_fmt = str(payload.get("output_format", "mp4")).strip().lower()
        if out_fmt not in {"mp4", "gif", "both"}:
            raise ValueError("output_format 仅支持 'mp4'、'gif' 或 'both'。")
        notes = str(payload.get("notes", "") or "")
        return cls(
            keyframes=kfs,
            duration_sec=duration,
            fps=fps,
            max_edge=max_edge,
            easing=easing,
            wobble_amp=wobble_amp,
            wobble_speed=wobble_speed,
            bezier=bezier,
            param_curves=param_curves,
            output_format=out_fmt,
            notes=notes,
        )

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "keyframes": [asdict(k) for k in self.keyframes],
            "duration_sec": self.duration_sec,
            "fps": self.fps,
            "max_edge": self.max_edge,
            "easing": self.easing,
            "wobble_amp": self.wobble_amp,
            "wobble_speed": self.wobble_speed,
            "output_format": self.output_format,
            "notes": self.notes,
        }
        if self.bezier is not None:
            out["bezier"] = list(self.bezier)
        if self.param_curves:
            out["param_curves"] = {
                k: (list(v) if isinstance(v, tuple) else v)
                for k, v in self.param_curves.items()
            }
        return out


def _interp_scalar(a: float, b: float, u: float) -> float:
    return a + (b - a) * u


def evaluate_camera_pose(
    script: CameraScript,
    time_sec: float,
    *,
    near_dist: float,
    focus_dist: float,
    fov_diag: float = 1.8,
) -> tuple[np.ndarray, float, CameraKeyframe]:
    """Interpolate camera extrinsics + optical zoom magnification at `time_sec`."""
    kfs = script.keyframes
    if time_sec <= kfs[0].t:
        kf = kfs[0]
    elif time_sec >= kfs[-1].t:
        kf = kfs[-1]
    else:
        lo = kfs[0]
        hi = kfs[-1]
        for idx in range(len(kfs) - 1):
            if kfs[idx].t <= time_sec <= kfs[idx + 1].t:
                lo, hi = kfs[idx], kfs[idx + 1]
                break
        span = max(1e-6, hi.t - lo.t)
        raw_u = min(1.0, max(0.0, (time_sec - lo.t) / span))
        global_spec: str | tuple[float, float, float, float] = (
            script.bezier if (script.easing == "cubic_bezier" and script.bezier is not None) else script.easing
        )
        pc = script.param_curves or {}

        def _u_for(field: str) -> float:
            spec = pc.get(field) if pc.get(field) is not None else global_spec
            return _eval_curve_spec(raw_u, spec)

        kf = CameraKeyframe(
            t=time_sec,
            yaw_deg=_interp_scalar(lo.yaw_deg, hi.yaw_deg, _u_for("yaw_deg")),
            pitch_deg=_interp_scalar(lo.pitch_deg, hi.pitch_deg, _u_for("pitch_deg")),
            dolly=_interp_scalar(lo.dolly, hi.dolly, _u_for("dolly")),
            zoom=_interp_scalar(lo.zoom, hi.zoom, _u_for("zoom")),
            pan_x=_interp_scalar(lo.pan_x, hi.pan_x, _u_for("pan_x")),
            pan_y=_interp_scalar(lo.pan_y, hi.pan_y, _u_for("pan_y")),
        )

    yaw = math.radians(kf.yaw_deg)
    pitch = math.radians(kf.pitch_deg)
    target = np.array([kf.pan_x, kf.pan_y, focus_dist], dtype=np.float32)
    radius = max(0.25, focus_dist * (1.0 - kf.dolly))

    wx = wy = wz = 0.0
    if script.wobble_amp > 0.0 and script.duration_sec > 0.0:
        phase = 2.0 * math.pi * (time_sec / script.duration_sec) * script.wobble_speed
        off = _vision_pro_wobble_offset(phase, near_dist, fov_diag, amp=script.wobble_amp)
        wx, wy, wz = float(off[0]), float(off[1]), float(off[2])

    eye = np.array(
        [
            target[0] + math.sin(yaw) * math.cos(pitch) * radius + wx,
            target[1] + math.sin(pitch) * radius + wy,
            target[2] - math.cos(yaw) * math.cos(pitch) * radius + wz,
        ],
        dtype=np.float32,
    )
    return _look_at_extrinsics(eye, target), kf.zoom, kf


def render_camera_script(
    ply_path: Path | str,
    output_dir: Path | str,
    script: CameraScript,
    *,
    stem: str | None = None,
    device: str = "auto",
) -> dict[str, Any]:
    """Render MP4 video and/or animated GIF from a camera script without modifying `.ply`."""
    import torch

    t_start = time.perf_counter()
    src_ply = Path(ply_path).resolve()
    loaded = load_gaussians_from_ply(src_ply)
    dev = _select_device(device)
    out_root = Path(output_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    name = stem or src_ply.stem

    scale_render = min(1.0, script.max_edge / float(max(loaded.width, loaded.height)))
    # Ensure even pixel dimensions for H.264 yuv420p compatibility
    rw = max(2, int(round(loaded.width * scale_render)) & ~1)
    rh = max(2, int(round(loaded.height * scale_render)) & ~1)
    # Subtle 1.04x overscan framing during wobble/pan prevents clipping single-view boundary
    overscan = 1.04 if (script.wobble_amp > 0.0 or any(kf.yaw_deg != 0 or kf.pitch_deg != 0 or kf.pan_x != 0 or kf.pan_y != 0 for kf in script.keyframes)) else 1.0
    base_fx = loaded.focal_px * (rw / max(loaded.width, 1)) * overscan
    base_fy = loaded.focal_px * (rh / max(loaded.height, 1)) * overscan

    xyz_t = torch.from_numpy(loaded.xyz).to(dev)
    rgb_feed = torch.from_numpy(loaded.rgb_srgb if loaded.rgb_srgb is not None else loaded.rgb_linear).to(dev)
    op_t = torch.from_numpy(loaded.opacity).to(dev)
    rad_t = torch.from_numpy(np.sqrt(np.mean(loaded.scale ** 2, axis=1)).astype(np.float32)).to(dev)

    cov3d_t = None
    if loaded.rot is not None:
        cov3d_t = compute_cov3d_tensors(
            torch.from_numpy(loaded.rot).to(dev),
            torch.from_numpy(loaded.scale).to(dev),
        )

    z_pos = loaded.xyz[:, 2]
    z_pos = z_pos[z_pos > 0.05]
    near_dist = float(np.percentile(z_pos, 10)) if len(z_pos) else 1.8
    focus_dist = max(1.5, near_dist * 1.15)
    fov_diag = math.hypot(rw / base_fx, rh / base_fy) if base_fx > 0 and base_fy > 0 else 1.8

    total_frames = max(2, int(round(script.duration_sec * script.fps)))
    timestamps = np.linspace(0.0, script.duration_sec, total_frames, endpoint=True)

    frames_rgb: list[np.ndarray] = []
    for ts in timestamps:
        extrinsics, zoom_mag, _ = evaluate_camera_pose(
            script, float(ts), near_dist=near_dist, focus_dist=focus_dist, fov_diag=fov_diag
        )
        frame_rgb, _ = render_view_from_tensors(
            xyz_t,
            rgb_feed,
            op_t,
            rad_t,
            extrinsics,
            base_fx * zoom_mag,
            base_fy * zoom_mag,
            rw,
            rh,
            cov3d_t=cov3d_t,
            blend_srgb=True,
        )
        frames_rgb.append(frame_rgb)

    script_path = out_root / f"{name}_script.json"
    script_path.write_text(
        json.dumps(script.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    poster_path = out_root / f"{name}_poster.png"
    Image.fromarray(frames_rgb[len(frames_rgb) // 2]).save(poster_path)

    result: dict[str, Any] = {
        "script_json": str(script_path),
        "poster_png": str(poster_path),
        "frame_count": len(frames_rgb),
        "width": rw,
        "height": rh,
        "fps": script.fps,
        "duration_sec": script.duration_sec,
        "device": dev.type,
    }

    if script.output_format in {"mp4", "both"}:
        import imageio.v2 as imageio

        mp4_path = out_root / f"{name}.mp4"
        with imageio.get_writer(
            str(mp4_path),
            format="FFMPEG",
            mode="I",
            fps=script.fps,
            codec="libx264",
            pixelformat="yuv420p",
            macro_block_size=1,
            ffmpeg_params=["-movflags", "+faststart", "-crf", "18"],
        ) as writer:
            for frame in frames_rgb:
                writer.append_data(frame)
        result["video_mp4"] = str(mp4_path)

    if script.output_format in {"gif", "both"}:
        gif_path = out_root / f"{name}.gif"
        pil_frames = [Image.fromarray(f) for f in frames_rgb]
        frame_ms = max(20, int(round(1000.0 / script.fps)))
        pil_frames[0].save(
            gif_path,
            save_all=True,
            append_images=pil_frames[1:],
            duration=frame_ms,
            loop=0,
            optimize=True,
        )
        result["export_gif"] = str(gif_path)

    result["render_sec"] = round(time.perf_counter() - t_start, 3)
    return result

"""Tests for pure-PyTorch Gaussian parallax preview rendering and viewer server."""

import json
import struct
import threading
import urllib.request
from pathlib import Path

import pytest

from spatial_lab.gaussian_preview import generate_parallax_previews
from spatial_lab.viewer_server import create_viewer_server, list_ply_models

# torch 不写进依赖：wheel 随平台/加速器而变（CPU / CUDA / ROCm / MPS）。
# 需要它的用例在函数内 importorskip，缺失时跳过而不是让整个套件变红。


def _write_sample_3dgs_ply(path: Path) -> None:
    props = ["x", "y", "z", "f_dc_0", "f_dc_1", "f_dc_2", "opacity", "scale_0", "scale_1", "scale_2", "rot_0", "rot_1", "rot_2", "rot_3"]
    header = [
        "ply",
        "format binary_little_endian 1.0",
        "element vertex 3",
        *(f"property float {p}" for p in props),
        "element intrinsic 9",
        "property float intrinsic",
        "element image_size 2",
        "property uint image_size",
        "element color_space 1",
        "property uchar color_space",
        "end_header\n",
    ]
    rows = [
        [-0.2, 0.0, 2.0, 1.0, -0.5, -0.5, 2.0, -3.5, -3.5, -3.5, 1.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, 2.5, -0.5, 1.0, -0.5, 2.0, -3.5, -3.5, -3.5, 1.0, 0.0, 0.0, 0.0],
        [0.2, 0.1, 3.5, -0.5, -0.5, 1.0, 2.0, -3.5, -3.5, -3.5, 1.0, 0.0, 0.0, 0.0],
    ]
    buf = bytearray("\n".join(header).encode("ascii"))
    fmt = "<" + "f" * len(props)
    for r in rows:
        buf.extend(struct.pack(fmt, *r))
    buf.extend(struct.pack("<9f", 120.0, 0.0, 64.0, 0.0, 120.0, 48.0, 0.0, 0.0, 1.0))
    buf.extend(struct.pack("<2I", 128, 96))
    buf.extend(struct.pack("<B", 1))
    path.write_bytes(bytes(buf))


def test_generate_parallax_previews_cpu(tmp_path: Path):
    pytest.importorskip("torch", reason="需要 torch 才能渲染高斯视差预览")
    ply_path = tmp_path / "mini.ply"
    _write_sample_3dgs_ply(ply_path)
    out_dir = tmp_path / "out"

    artifacts = generate_parallax_previews(
        ply_path,
        out_dir,
        device="cpu",
        preview_max_edge=128,
        num_gif_frames=4,
    )
    assert Path(artifacts["center_png"]).is_file()
    assert Path(artifacts["depth_png"]).is_file()
    assert Path(artifacts["strip_png"]).is_file()
    assert Path(artifacts["parallax_gif"]).is_file()


def test_anisotropic_gaussian_script_render_cpu(tmp_path: Path):
    pytest.importorskip("torch", reason="需要 torch 才能渲染高斯相机脚本")
    from spatial_lab.gaussian_preview import CameraKeyframe, CameraScript, load_gaussians_from_ply, render_camera_script

    ply_path = tmp_path / "aniso.ply"
    _write_sample_3dgs_ply(ply_path)
    loaded = load_gaussians_from_ply(ply_path)
    assert loaded.rot is not None
    assert loaded.rot.shape == (3, 4)
    assert loaded.rgb_srgb is not None

    script = CameraScript(
        keyframes=[
            CameraKeyframe(t=0.0, yaw_deg=0.0, pitch_deg=0.0, dolly=0.0, zoom=1.0, pan_x=0.0, pan_y=0.0),
            CameraKeyframe(t=1.0, yaw_deg=5.0, pitch_deg=0.0, dolly=0.0, zoom=1.0, pan_x=0.0, pan_y=0.0),
        ],
        duration_sec=1.0,
        fps=4,
        max_edge=128,
        wobble_amp=0.5,
        output_format="gif",
    )
    res = render_camera_script(ply_path, tmp_path / "out_script", script, device="cpu")
    assert Path(res["poster_png"]).is_file()
    assert Path(res["export_gif"]).is_file()
    assert res["width"] % 2 == 0
    assert res["height"] % 2 == 0


def test_viewer_server_lists_and_serves_ply(tmp_path: Path):
    (tmp_path / "viewer").mkdir()
    (tmp_path / "viewer" / "index.html").write_text("<html>viewer</html>", encoding="utf-8")
    (tmp_path / "outputs").mkdir()
    ply_path = tmp_path / "outputs" / "demo.ply"
    _write_sample_3dgs_ply(ply_path)

    models = list_ply_models(tmp_path)
    assert len(models) == 1
    assert models[0]["name"] == "outputs/demo.ply"

    server = create_viewer_server(tmp_path, host="127.0.0.1", port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/models") as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            assert payload["models"][0]["url"] == "/files/outputs/demo.ply"
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/files/outputs/demo.ply") as resp:
            assert resp.read().startswith(b"ply\n")
    finally:
        server.shutdown()
        server.server_close()

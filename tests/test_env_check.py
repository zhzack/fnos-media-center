"""Tests for environment inspection and solution readiness logic."""

from spatial_lab.env_check import TorchInfo, evaluate_solutions, inspect_environment


def test_evaluate_solutions_windows_amd_rdna4():
    torch_info = TorchInfo(
        installed=True,
        version="2.9.1+rocmsdk20260116",
        backend="rocm",
        device_name="AMD Radeon RX 9070 XT",
        vram_gb=16.0,
        is_rdna4_gfx12=True,
    )
    solutions = {
        s.id: s
        for s in evaluate_solutions("Windows", "AMD64", 32.0, {"colmap": None, "brush": None}, torch_info)
    }

    assert solutions["1_single_image_sharp"].status == "recommended"
    assert solutions["2_apple_object_capture"].status == "unsupported"
    assert solutions["3_colmap_brush_3dgs"].status == "recommended"
    assert solutions["4_vggt"].status == "recommended"
    assert solutions["5_colmap_openmvs"].status == "supported"
    assert "rdna4_gemm_patch.py" in solutions["6_sparse_ai_mesh"].reason


def test_evaluate_solutions_macos_apple_silicon():
    torch_info = TorchInfo(
        installed=True,
        version="2.6.0",
        backend="mps",
        device_name="Apple Silicon (arm64)",
    )
    solutions = {
        s.id: s
        for s in evaluate_solutions("Darwin", "arm64", 24.0, {"xcodebuild": "/usr/bin/xcodebuild"}, torch_info)
    }

    assert solutions["1_single_image_sharp"].status == "recommended"
    assert solutions["2_apple_object_capture"].status == "recommended"
    assert solutions["3_colmap_brush_3dgs"].status == "recommended"
    assert "vggt-mps" in solutions["4_vggt"].reason


def test_inspect_environment_smoke():
    report = inspect_environment()
    payload = report.to_dict()
    assert payload["cpu_count"] >= 1
    assert len(payload["solutions"]) == 6

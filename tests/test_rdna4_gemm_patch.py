"""Tests for the RDNA4 large-row and large-batch FP32 GEMM chunking patch."""

import sys
from pathlib import Path

import pytest

torch = pytest.importorskip("torch", reason="torch 未安装（按平台自行安装，见 pyproject.toml）")
import torch.nn.functional as F  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rdna4_gemm_patch import apply_rdna4_gemm_patch, remove_rdna4_gemm_patch  # noqa: E402


def test_rdna4_gemm_patch_matches_unpatched_outputs():
    remove_rdna4_gemm_patch()
    torch.manual_seed(42)

    a = torch.randn(37, 16, dtype=torch.float32)
    b = torch.randn(16, 8, dtype=torch.float32)
    w = torch.randn(8, 16, dtype=torch.float32)
    bias_1d = torch.randn(8, dtype=torch.float32)
    bias_2d = torch.randn(37, 8, dtype=torch.float32)
    a3 = torch.randn(4, 15, 16, dtype=torch.float32)
    b3 = torch.randn(4, 16, 8, dtype=torch.float32)
    m3 = torch.randn(3, 3, dtype=torch.float32)
    cov4 = torch.randn(1, 25, 3, 3, dtype=torch.float32)
    pts3 = torch.randn(1, 25, 3, dtype=torch.float32)

    ref_matmul = torch.matmul(a, b)
    ref_at_3d2d = pts3 @ m3
    ref_at_4d = m3 @ cov4 @ m3.T
    ref_linear = F.linear(a3, w, bias_1d)
    ref_addmm_1d = torch.addmm(bias_1d, a, b)
    ref_addmm_2d = torch.addmm(bias_2d, a, b)
    ref_bmm = torch.bmm(a3, b3)

    assert apply_rdna4_gemm_patch(max_rows=10, chunk_rows=7, max_batch=6, chunk_batch=4) is True
    assert apply_rdna4_gemm_patch(max_rows=10, chunk_rows=7, max_batch=6, chunk_batch=4) is False
    try:
        assert torch.allclose(torch.matmul(a, b), ref_matmul, atol=1e-6)
        assert torch.allclose(pts3 @ m3, ref_at_3d2d, atol=1e-6)
        assert torch.allclose(m3 @ cov4 @ m3.T, ref_at_4d, atol=1e-6)
        assert torch.allclose(F.linear(a3, w, bias_1d), ref_linear, atol=1e-6)
        assert torch.allclose(torch.addmm(bias_1d, a, b), ref_addmm_1d, atol=1e-6)
        assert torch.allclose(torch.addmm(bias_2d, a, b), ref_addmm_2d, atol=1e-6)
        assert torch.allclose(torch.bmm(a3, b3), ref_bmm, atol=1e-6)
    finally:
        assert remove_rdna4_gemm_patch() is True
        assert remove_rdna4_gemm_patch() is False

"""Workaround for AMD RDNA4 (gfx120x / RX 9070 XT) ROCm large-row & large-batch FP32 GEMM bugs.

Empirically observed on RX 9070 XT (torch 2.9.1+rocmsdk):
1. 3D/2D FP32 GEMM/linear ops exceeding 524,288 rows silently zero/corrupt trailing rows.
2. Batched 3D/4D FP32 matmul/bmm exceeding 65,536 batch elements silently corrupt trailing matrices.

Call ``apply_rdna4_gemm_patch()`` at the top of Windows/Linux ROCm inference scripts
(e.g. SHARP unprojection, Hunyuan3D-2 texture painting) to chunk oversized ops safely.
"""

from __future__ import annotations

import math
from typing import Any, Callable

DEFAULT_MAX_ROWS = 262_144
DEFAULT_CHUNK_ROWS = 131_072
DEFAULT_MAX_BATCH = 32_768
DEFAULT_CHUNK_BATCH = 16_384

_ORIGINAL_OPS: dict[str, Any] = {}


def _is_fp32_tensor(value: Any) -> bool:
    import torch  # type: ignore[import-not-found]

    return isinstance(value, torch.Tensor) and value.dtype == torch.float32


def _chunk_dim0(
    fn: Callable[..., Any],
    tensor_a: Any,
    chunk_size: int,
    build_args: Callable[[Any, int, int], tuple[tuple[Any, ...], dict[str, Any]]],
) -> Any:
    import torch  # type: ignore[import-not-found]

    total = tensor_a.shape[0]
    outputs = []
    for start in range(0, total, chunk_size):
        end = min(start + chunk_size, total)
        args, kwargs = build_args(tensor_a[start:end], start, end)
        outputs.append(fn(*args, **kwargs))
    return torch.cat(outputs, dim=0)


def _chunked_matmul(
    orig_matmul: Callable[..., Any],
    input: Any,
    other: Any,
    max_rows: int,
    chunk_rows: int,
    max_batch: int,
    chunk_batch: int,
) -> Any:
    import torch  # type: ignore[import-not-found]

    if not (_is_fp32_tensor(input) and _is_fp32_tensor(other)):
        return orig_matmul(input, other)

    # Case 1: 2D @ 2D exceeding max_rows
    if input.ndim == 2 and other.ndim == 2 and input.shape[0] > max_rows:
        return _chunk_dim0(orig_matmul, input, chunk_rows, lambda c, _s, _e: ((c, other), {}))

    # Case 2: ND (N>=3) @ 2D where flattened leading rows exceed max_rows
    if input.ndim >= 3 and other.ndim == 2:
        lead = math.prod(input.shape[:-1])
        if lead > max_rows:
            flat = input.reshape(lead, input.shape[-1])
            res = _chunk_dim0(orig_matmul, flat, chunk_rows, lambda c, _s, _e: ((c, other), {}))
            return res.reshape(*input.shape[:-1], other.shape[1])

    # Case 3: General batched matmul (ndim >= 3 on either operand) exceeding max_batch or max_rows
    if input.ndim >= 3 or other.ndim >= 3:
        b_in = input.shape[:-2] if input.ndim >= 2 else ()
        b_ot = other.shape[:-2] if other.ndim >= 2 else ()
        if b_in or b_ot:
            bcast_batch = torch.broadcast_shapes(b_in, b_ot)
            total_batch = math.prod(bcast_batch)
            m_dim = input.shape[-2] if input.ndim >= 2 else 1

            if total_batch > max_batch:
                in_b = input.broadcast_to(*bcast_batch, *input.shape[-2:]).reshape(total_batch, *input.shape[-2:])
                ot_b = other.broadcast_to(*bcast_batch, *other.shape[-2:]).reshape(total_batch, *other.shape[-2:])
                chunks = [
                    orig_matmul(in_b[s : min(s + chunk_batch, total_batch)], ot_b[s : min(s + chunk_batch, total_batch)])
                    for s in range(0, total_batch, chunk_batch)
                ]
                out = torch.cat(chunks, dim=0)
                return out.reshape(*bcast_batch, out.shape[-2], out.shape[-1])

            if m_dim > max_rows and input.ndim >= 2:
                if input.ndim == 3:
                    chunks = [
                        orig_matmul(input[..., s : min(s + chunk_rows, m_dim), :], other)
                        for s in range(0, m_dim, chunk_rows)
                    ]
                    return torch.cat(chunks, dim=-2)

    return orig_matmul(input, other)


def apply_rdna4_gemm_patch(
    max_rows: int = DEFAULT_MAX_ROWS,
    chunk_rows: int = DEFAULT_CHUNK_ROWS,
    max_batch: int = DEFAULT_MAX_BATCH,
    chunk_batch: int = DEFAULT_CHUNK_BATCH,
) -> bool:
    """Monkey-patch PyTorch FP32 GEMM ops (including Tensor.__matmul__) for RDNA4 ROCm.

    Returns True when newly applied, False if already active.
    """
    if max_rows <= 0 or chunk_rows <= 0 or max_batch <= 0 or chunk_batch <= 0:
        raise ValueError("Threshold and chunk parameters must be positive")
    if _ORIGINAL_OPS:
        return False

    import torch  # type: ignore[import-not-found]
    import torch.nn.functional as F  # type: ignore[import-not-found]

    orig_linear = F.linear
    orig_matmul = torch.matmul
    orig_tensor_matmul = torch.Tensor.__matmul__
    orig_addmm = torch.addmm
    orig_bmm = torch.bmm

    _ORIGINAL_OPS.update(
        {
            "linear": orig_linear,
            "matmul": orig_matmul,
            "tensor_matmul": orig_tensor_matmul,
            "addmm": orig_addmm,
            "bmm": orig_bmm,
        }
    )

    def patched_linear(input: Any, weight: Any, bias: Any = None) -> Any:
        if _is_fp32_tensor(input) and _is_fp32_tensor(weight) and input.ndim >= 2:
            lead = math.prod(input.shape[:-1])
            if lead > max_rows:
                flat = input.reshape(lead, input.shape[-1])
                out = _chunk_dim0(
                    orig_linear,
                    flat,
                    chunk_rows,
                    lambda chunk, _s, _e: ((chunk, weight, bias), {}),
                )
                return out.reshape(*input.shape[:-1], weight.shape[0])
        return orig_linear(input, weight, bias)

    def patched_matmul(input: Any, other: Any, *, out: Any = None) -> Any:
        if out is not None:
            return orig_matmul(input, other, out=out)
        return _chunked_matmul(orig_matmul, input, other, max_rows, chunk_rows, max_batch, chunk_batch)

    def patched_tensor_matmul(self: Any, other: Any) -> Any:
        return _chunked_matmul(orig_matmul, self, other, max_rows, chunk_rows, max_batch, chunk_batch)

    def patched_addmm(input: Any, mat1: Any, mat2: Any, *, beta: float = 1, alpha: float = 1, out: Any = None) -> Any:
        if out is None and _is_fp32_tensor(mat1) and _is_fp32_tensor(mat2) and mat1.shape[0] > max_rows:
            slice_bias = isinstance(input, torch.Tensor) and input.ndim == 2 and input.shape[0] == mat1.shape[0]

            def build(chunk: Any, start: int, end: int) -> tuple[tuple[Any, ...], dict[str, Any]]:
                bias_part = input[start:end] if slice_bias else input
                return (bias_part, chunk, mat2), {"beta": beta, "alpha": alpha}

            return _chunk_dim0(orig_addmm, mat1, chunk_rows, build)
        if out is None:
            return orig_addmm(input, mat1, mat2, beta=beta, alpha=alpha)
        return orig_addmm(input, mat1, mat2, beta=beta, alpha=alpha, out=out)

    def patched_bmm(input: Any, mat2: Any, *, out: Any = None) -> Any:
        if out is None and _is_fp32_tensor(input) and _is_fp32_tensor(mat2) and input.ndim == 3:
            if input.shape[0] > max_batch:
                chunks = [
                    orig_bmm(input[s : min(s + chunk_batch, input.shape[0])], mat2[s : min(s + chunk_batch, input.shape[0])])
                    for s in range(0, input.shape[0], chunk_batch)
                ]
                return torch.cat(chunks, dim=0)
            if input.shape[1] > max_rows:
                chunks = [
                    orig_bmm(input[:, s : min(s + chunk_rows, input.shape[1]), :], mat2)
                    for s in range(0, input.shape[1], chunk_rows)
                ]
                return torch.cat(chunks, dim=1)
        if out is None:
            return orig_bmm(input, mat2)
        return orig_bmm(input, mat2, out=out)

    F.linear = patched_linear
    torch.matmul = patched_matmul
    torch.Tensor.__matmul__ = patched_tensor_matmul  # type: ignore[method-assign]
    torch.addmm = patched_addmm
    torch.bmm = patched_bmm
    return True


def remove_rdna4_gemm_patch() -> bool:
    """Restore original PyTorch functions if currently patched."""
    if not _ORIGINAL_OPS:
        return False

    import torch  # type: ignore[import-not-found]
    import torch.nn.functional as F  # type: ignore[import-not-found]

    F.linear = _ORIGINAL_OPS["linear"]
    torch.matmul = _ORIGINAL_OPS["matmul"]
    torch.Tensor.__matmul__ = _ORIGINAL_OPS["tensor_matmul"]  # type: ignore[method-assign]
    torch.addmm = _ORIGINAL_OPS["addmm"]
    torch.bmm = _ORIGINAL_OPS["bmm"]
    _ORIGINAL_OPS.clear()
    return True

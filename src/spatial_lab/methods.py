"""Generation method catalog and real-time platform capability probing."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from spatial_lab.env_check import detect_torch

_MAC_PROBE_CACHE: dict[str, Any] = {"ts": 0.0, "result": None}
_MAC_CACHE_TTL_SEC = 30.0


@dataclass(frozen=True)
class MethodSpec:
    """Description and live readiness of a 3D generation method."""

    id: str
    name: str
    category: str
    input_kind: str  # "image" | "ply"
    min_files: int
    max_files: int
    available: bool
    platform_target: str
    estimated_time: str
    output_formats: list[str]
    description: str
    unavailable_reason: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def probe_remote_mac_sharp(force_refresh: bool = False) -> tuple[bool, str]:
    """Check whether the LAN Mac mini M4 is reachable and has SHARP venv + checkpoint ready."""
    if platform.system() == "Darwin" and platform.machine().lower() in {"arm64", "aarch64"}:
        return False, "local_macos"

    now = time.monotonic()
    cached = _MAC_PROBE_CACHE.get("result")
    if not force_refresh and cached is not None and (now - float(_MAC_PROBE_CACHE["ts"])) < _MAC_CACHE_TTL_SEC:
        return cached

    mac_host = os.environ.get("SPATIAL_LAB_MAC_HOST", "mac").strip()
    mac_dir = os.environ.get("SPATIAL_LAB_MAC_DIR", "~/spatial-3d-lab").strip()
    if not mac_host or not shutil.which("ssh"):
        res = (False, "未检测到 ssh 客户端或未配置 SPATIAL_LAB_MAC_HOST")
        _MAC_PROBE_CACHE.update({"ts": now, "result": res})
        return res

    probe_cmd = (
        f"test -x {mac_dir}/.venv/bin/python && "
        f"test -f {mac_dir}/platforms/macos-m4/run_sharp_mps.py && "
        f"test -f {mac_dir}/models/sharp_2572gikvuh.pt"
    )
    try:
        proc = subprocess.run(
            ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=2", mac_host, probe_cmd],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            res = (True, f"局域网节点 {mac_host} 就绪（MPS 极速模式）")
        else:
            err_detail = (proc.stderr or proc.stdout or "").strip()
            if err_detail:
                res = (False, f"SSH 连接节点 {mac_host} 失败: {err_detail.splitlines()[-1]}")
            else:
                res = (False, f"局域网节点 {mac_host} 缺少 .venv / 脚本或模型权重")
    except (OSError, subprocess.SubprocessError) as exc:
        res = (False, f"无法连接局域网节点 {mac_host}: {exc}")

    _MAC_PROBE_CACHE.update({"ts": now, "result": res})
    return res


def _local_sharp_deps_ready() -> tuple[bool, str | None]:
    for mod in ("timm", "plyfile", "pillow_heif", "scipy"):
        try:
            __import__(mod)
        except ImportError:
            return False, f"缺少 Python 依赖: {mod}"
    return True, None


def _local_render_deps_ready() -> tuple[bool, str | None]:
    for mod in ("plyfile", "numpy", "PIL"):
        try:
            __import__(mod)
        except ImportError:
            return False, f"缺少 Python 依赖: {mod}"
    return True, None


def list_available_methods(project_root: Path, force_refresh: bool = False) -> list[MethodSpec]:
    """Return all supported generation modes with live availability checks."""
    os_name = platform.system()
    machine = platform.machine().lower()
    torch_info = detect_torch()
    ckpt_exists = (project_root / "models" / "sharp_2572gikvuh.pt").is_file()
    deps_ok, deps_err = _local_sharp_deps_ready()

    # Check Mac M4 readiness (either running directly on macOS M-series or via LAN SSH)
    is_local_mac_mps = os_name == "Darwin" and machine in {"arm64", "aarch64"} and torch_info.backend == "mps"
    if is_local_mac_mps:
        mac_ok = ckpt_exists and deps_ok
        mac_reason = None if mac_ok else (deps_err or "缺少 models/sharp_2572gikvuh.pt 权重")
    else:
        mac_ok, mac_status = probe_remote_mac_sharp(force_refresh=force_refresh)
        mac_reason = None if mac_ok else mac_status

    # Check Windows RX 9070 XT / CUDA readiness
    win_rocm_ok = (
        os_name == "Windows"
        and torch_info.backend in {"rocm", "cuda"}
        and ckpt_exists
        and deps_ok
        and (project_root / "platforms" / "windows-rocm" / "run_sharp_rocm.py").is_file()
    )
    if os_name != "Windows":
        win_reason: str | None = f"仅 Windows 主机可用（当前系统为 {os_name}）"
    elif torch_info.backend not in {"rocm", "cuda"}:
        win_reason = "当前 PyTorch 未启用 ROCm / CUDA GPU"
    elif not ckpt_exists:
        win_reason = "缺少本地权重 models/sharp_2572gikvuh.pt"
    elif not deps_ok:
        win_reason = deps_err
    else:
        win_reason = None

    auto_ok = mac_ok or win_rocm_ok
    auto_target = "Mac mini M4 (MPS)" if mac_ok else ("Windows RX 9070 XT (ROCm)" if win_rocm_ok else "无可用加速节点")

    render_deps_ok, render_deps_err = _local_render_deps_ready()
    local_render_ok = torch_info.installed and render_deps_ok
    render_ok = local_render_ok or mac_ok
    render_target = (
        f"本机 ({torch_info.backend.upper()})"
        if local_render_ok
        else ("Mac mini M4 (MPS 远程渲染)" if mac_ok else "需要本机 PyTorch 或 Mac M4")
    )
    render_reason = None if render_ok else (render_deps_err or "需要本机 PyTorch 或局域网 Mac mini M4")

    # External multi-view tool checks
    has_colmap = bool(shutil.which("colmap"))
    has_brush = bool(shutil.which("brush"))
    colmap_brush_ok = has_colmap and has_brush
    missing_cb = [name for name, ok in (("colmap", has_colmap), ("brush", has_brush)) if not ok]

    has_vggt = (project_root / "vendor" / "vggt").is_dir() or (project_root / "vendor" / "vggt-mps").is_dir()

    methods = [
        MethodSpec(
            id="sharp-auto",
            name="方案 1 · 智能极速（单图 → 3D 高斯）",
            category="single_image",
            input_kind="image",
            min_files=1,
            max_files=1,
            available=auto_ok,
            platform_target=auto_target,
            estimated_time="~10s (M4) / ~80s (ROCm)",
            output_formats=[".ply", ".png", ".gif"],
            description="自动优先调度局域网 Mac mini M4（~10秒），不可达时自动回退本机 RX 9070 XT。",
            unavailable_reason=None if auto_ok else "Mac M4 与本机 GPU 均未就绪",
        ),
        MethodSpec(
            id="sharp-mac-m4",
            name="方案 1 · Mac mini M4 MPS（单图 → 3D 高斯）",
            category="single_image",
            input_kind="image",
            min_files=1,
            max_files=1,
            available=mac_ok,
            platform_target="Mac mini M4 (Apple Silicon MPS)",
            estimated_time="~10 秒",
            output_formats=[".ply", ".png", ".gif"],
            description="远程/本地调用 Apple Silicon MPS 加速执行 SHARP 单图转 3D 高斯，速度最快。",
            unavailable_reason=mac_reason,
        ),
        MethodSpec(
            id="sharp-win-rocm",
            name="方案 1 · 本机 RX 9070 XT ROCm（单图 → 3D 高斯）",
            category="single_image",
            input_kind="image",
            min_files=1,
            max_files=1,
            available=win_rocm_ok,
            platform_target=f"Windows ({torch_info.device_name or 'AMD ROCm'})",
            estimated_time="~80 秒",
            output_formats=[".ply", ".png", ".gif"],
            description="在本机 RX 9070 XT 上直接运行（自动启用 RDNA4 GEMM 分块补丁），不依赖局域网 Mac。",
            unavailable_reason=win_reason,
        ),
        MethodSpec(
            id="ply-preview",
            name="3D 高斯 .ply 视差渲染与结构检视",
            category="preview",
            input_kind="ply",
            min_files=1,
            max_files=1,
            available=render_ok,
            platform_target=render_target,
            estimated_time="~2～8 秒",
            output_formats=[".png", ".gif", ".json"],
            description="上传已有 .ply 文件，直接检视高斯统计信息并渲染左右视差条、深度图与动图。",
            unavailable_reason=render_reason,
        ),
        MethodSpec(
            id="ply-script-render",
            name="运镜脚本非破坏性导出（MP4 / GIF）",
            category="edit_export",
            input_kind="ply",
            min_files=1,
            max_files=1,
            available=render_ok,
            platform_target=render_target,
            estimated_time="~3～18 秒",
            output_formats=[".mp4", ".gif", ".json"],
            description="基于已有 .ply 只读渲染自定义视角与放大倍率关键帧脚本，不修改原产物。",
            unavailable_reason=render_reason,
        ),
        MethodSpec(
            id="colmap-brush-3dgs",
            name="方案 3 · COLMAP + Brush（多角度照片 → 3D 高斯）",
            category="multi_view",
            input_kind="image",
            min_files=8,
            max_files=200,
            available=colmap_brush_ok,
            platform_target="本机 CPU + Vulkan/Metal",
            estimated_time="3～15 分钟",
            output_formats=[".ply", ".png", ".gif"],
            description="上传同一物品的多角度环拍照片（建议 20～60 张），提取稀疏位姿后训练照片级 3DGS。",
            unavailable_reason=None if colmap_brush_ok else f"缺少外部工具: {', '.join(missing_cb)}（请安装并加入 PATH）",
        ),
        MethodSpec(
            id="object-capture-mac",
            name="方案 2 · Apple Object Capture（多角度照片 → USDZ 网格）",
            category="multi_view",
            input_kind="image",
            min_files=10,
            max_files=200,
            available=False,
            platform_target="Mac mini M4 (Xcode PhotogrammetrySession)",
            estimated_time="2～8 分钟",
            output_formats=[".usdz"],
            description="上传环拍照片调度 Mac M4 生成带 PBR 贴图的 3D 网格模型。",
            unavailable_reason="尚未编译部署 HelloPhotogrammetry CLI 到 Mac mini M4（参见 docs/04-setup-apple-object-capture.md）",
        ),
        MethodSpec(
            id="vggt-reconstruct",
            name="方案 4 · VGGT 多图几何大模型（多图 → 点云/位姿）",
            category="multi_view",
            input_kind="image",
            min_files=2,
            max_files=60,
            available=has_vggt,
            platform_target="Windows ROCm / Mac MPS",
            estimated_time="~5～20 秒",
            output_formats=[".ply", ".glb"],
            description="秒级从多角度照片直接推理相机位姿与稠密三维点云。",
            unavailable_reason=None if has_vggt else "尚未克隆 vendor/vggt 或 vendor/vggt-mps（参见 docs/06-setup-vggt-openmvs-hunyuan3d.md）",
        ),
    ]
    return methods

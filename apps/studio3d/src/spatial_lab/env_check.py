"""Hardware, PyTorch backend, and external CLI readiness checks."""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class TorchInfo:
    """Detected PyTorch runtime and accelerator details."""

    installed: bool
    version: str | None = None
    backend: str = "none"
    device_name: str | None = None
    vram_gb: float | None = None
    rocm_hip_version: str | None = None
    is_rdna4_gfx12: bool = False


@dataclass(frozen=True)
class SolutionStatus:
    """Compatibility verdict for one local 3D pipeline."""

    id: str
    name: str
    status: str  # "recommended", "supported", "limited", "unsupported"
    reason: str


@dataclass(frozen=True)
class EnvironmentReport:
    """Full host capability summary."""

    os_name: str
    os_release: str
    machine: str
    python_version: str
    cpu_count: int
    ram_gb: float | None
    pillow_installed: bool
    tools: dict[str, str | None] = field(default_factory=dict)
    torch: TorchInfo = field(default_factory=lambda: TorchInfo(installed=False))
    solutions: list[SolutionStatus] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        """Serialize report into a JSON-compatible dictionary."""
        return asdict(self)


def get_total_ram_gb() -> float | None:
    """Return total system RAM in GiB across Windows, macOS, and Linux."""
    system = platform.system()
    if system == "Windows":
        class MemoryStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatusEx()
        status.dwLength = ctypes.sizeof(MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return round(status.ullTotalPhys / (1024**3), 1)
        return None

    if system == "Darwin":
        try:
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=3)
            return round(int(out.strip()) / (1024**3), 1)
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    if os.path.exists("/proc/meminfo"):
        try:
            with open("/proc/meminfo", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        kb = int(line.split()[1])
                        return round(kb / (1024**2), 1)
        except (OSError, ValueError):
            return None
    return None


def detect_tools() -> dict[str, str | None]:
    """Locate common external binaries used across the 3D pipelines."""
    candidates = {
        "git": ["git"],
        "ffmpeg": ["ffmpeg"],
        "colmap": ["colmap"],
        "brush": ["brush"],
        "openmvs_densify": ["DensifyPointCloud"],
        "xcodebuild": ["xcodebuild"],
        "cargo": ["cargo"],
    }
    return {
        key: next((shutil.which(cmd) for cmd in names if shutil.which(cmd)), None)
        for key, names in candidates.items()
    }


def detect_torch() -> TorchInfo:
    """Inspect installed PyTorch and GPU accelerator without failing if absent."""
    try:
        import torch  # type: ignore[import-not-found]
    except ImportError:
        return TorchInfo(installed=False)

    version = getattr(torch, "__version__", None)
    hip_version = getattr(getattr(torch, "version", None), "hip", None)

    if torch.cuda.is_available():
        device_name = torch.cuda.get_device_name(0)
        props = torch.cuda.get_device_properties(0)
        vram_gb = round(props.total_memory / (1024**3), 1)
        is_rocm = bool(hip_version) or ("rocm" in (version or "").lower()) or ("amd" in device_name.lower())
        backend = "rocm" if is_rocm else "cuda"
        is_rdna4 = "9070" in device_name or "r9700" in device_name.lower() or "gfx12" in device_name.lower()
        return TorchInfo(
            installed=True,
            version=version,
            backend=backend,
            device_name=device_name,
            vram_gb=vram_gb,
            rocm_hip_version=hip_version,
            is_rdna4_gfx12=is_rdna4,
        )

    mps_backend = getattr(getattr(torch, "backends", None), "mps", None)
    if mps_backend is not None and mps_backend.is_available():
        return TorchInfo(
            installed=True,
            version=version,
            backend="mps",
            device_name=f"Apple Silicon ({platform.machine()})",
            vram_gb=None,
        )

    return TorchInfo(installed=True, version=version, backend="cpu", device_name="CPU only")


def evaluate_solutions(
    os_name: str,
    machine: str,
    ram_gb: float | None,
    tools: dict[str, str | None],
    torch_info: TorchInfo,
) -> list[SolutionStatus]:
    """Evaluate readiness of each of the 6 documented local 3D approaches."""
    is_macos_arm = os_name == "Darwin" and machine.lower() in {"arm64", "aarch64"}
    has_gpu_torch = torch_info.backend in {"cuda", "rocm", "mps"}
    vram_or_unified = torch_info.vram_gb if torch_info.vram_gb is not None else (ram_gb or 0.0)
    colmap_note = "已检测到 COLMAP" if tools.get("colmap") else "需先安装 COLMAP"
    brush_note = "已检测到 Brush" if tools.get("brush") else "需下载或编译 Brush"

    # 1. Single-image SHARP / Depth Pro
    if has_gpu_torch:
        s1 = SolutionStatus(
            "1_single_image_sharp",
            "方案 1：单图 3D (ml-sharp / ml-depth-pro)",
            "recommended",
            f"检测到 PyTorch {torch_info.backend.upper()} ({torch_info.device_name})，可直接推理生成 .ply；查看建议用 Brush 或网页查看器（勿传 --render）。",
        )
    else:
        s1 = SolutionStatus(
            "1_single_image_sharp",
            "方案 1：单图 3D (ml-sharp / ml-depth-pro)",
            "limited",
            "当前未检测到 GPU 加速版 PyTorch（仅 CPU 较慢，可安装对应 ROCm/MPS/CUDA 版 PyTorch）。",
        )

    # 2. Apple Object Capture
    if is_macos_arm:
        mem_hint = f"当前统一内存 {ram_gb}GB" if ram_gb else "建议 16GB+ 统一内存"
        xcode_hint = "已检测到 xcodebuild" if tools.get("xcodebuild") else "需安装 Xcode"
        status = "recommended" if (ram_gb is None or ram_gb >= 16) else "limited"
        s2 = SolutionStatus(
            "2_apple_object_capture",
            "方案 2：Apple Object Capture (Mac 原生摄影测量)",
            status,
            f"Apple Silicon 原生支持，{mem_hint}，{xcode_hint}，出标准带贴图 .usdz 最稳妥。",
        )
    else:
        s2 = SolutionStatus(
            "2_apple_object_capture",
            "方案 2：Apple Object Capture (Mac 原生摄影测量)",
            "unsupported",
            "仅支持 macOS（建议 M1/M4 Mac mini），Windows/Linux 不可用。",
        )

    # 3. COLMAP + Brush (3DGS via Vulkan / Metal)
    if os_name in {"Windows", "Darwin", "Linux"}:
        gpu_desc = torch_info.device_name or ("Apple Metal" if is_macos_arm else "Vulkan GPU")
        s3 = SolutionStatus(
            "3_colmap_brush_3dgs",
            "方案 3：COLMAP + Brush 跨平台 3DGS (Vulkan/Metal)",
            "recommended" if (is_macos_arm or vram_or_unified >= 12) else "supported",
            f"绕开 CUDA 依赖，通过 Vulkan/Metal ({gpu_desc}) 训练渲染 .ply；{colmap_note}，{brush_note}。",
        )
    else:
        s3 = SolutionStatus("3_colmap_brush_3dgs", "方案 3：COLMAP + Brush", "limited", "请检查图形驱动是否支持 Vulkan/Metal。")

    # 4. VGGT / vggt-mps
    if torch_info.backend in {"cuda", "rocm"}:
        s4 = SolutionStatus(
            "4_vggt",
            "方案 4：VGGT 秒级多图几何大模型",
            "recommended" if vram_or_unified >= 15 else "limited",
            f"可通过 PyTorch {torch_info.backend.upper()} 运行；16GB 显存建议单次 10~30 张图并控制分辨率。",
        )
    elif is_macos_arm:
        s4 = SolutionStatus(
            "4_vggt",
            "方案 4：VGGT / vggt-mps (Apple Silicon 优化版)",
            "supported",
            "建议使用 jmanhype/vggt-mps（含 float32 修复与稀疏注意力，适配 MPS）。",
        )
    else:
        s4 = SolutionStatus(
            "4_vggt",
            "方案 4：VGGT 秒级多图几何大模型",
            "limited",
            "需要 GPU 加速版 PyTorch（CUDA / ROCm / MPS）。",
        )

    # 5. COLMAP + OpenMVS
    if torch_info.backend == "rocm" and os_name == "Windows":
        s5 = SolutionStatus(
            "5_colmap_openmvs",
            "方案 5：COLMAP + OpenMVS 开源网格重建",
            "supported",
            f"Windows 下建议 COLMAP 跑稀疏位姿 + OpenMVS 多核 CPU 跑稠密（{colmap_note}）；若切 Ubuntu+ROCm 可启用 COLMAP HIP 显卡加速。",
        )
    elif os_name == "Linux" and torch_info.backend == "rocm":
        s5 = SolutionStatus(
            "5_colmap_openmvs",
            "方案 5：COLMAP + OpenMVS (ROCm HIP)",
            "recommended",
            "Linux 下可编译带 -DHIP_ENABLED=ON 的 COLMAP 启用 AMD GPU 稠密加速。",
        )
    else:
        s5 = SolutionStatus(
            "5_colmap_openmvs",
            "方案 5：COLMAP + OpenMVS 开源网格重建",
            "supported",
            f"{colmap_note}；稠密重建在无 CUDA 时可走 OpenMVS 多核 CPU 模式。",
        )

    # 6. InstantMesh / Hunyuan3D-2
    if torch_info.backend == "cuda":
        s6 = SolutionStatus(
            "6_sparse_ai_mesh",
            "方案 6：InstantMesh / Hunyuan3D-2 (1~4 张图生成 3D)",
            "recommended" if vram_or_unified >= 16 else "limited",
            "NVIDIA CUDA 原生兼容最好；完整 Hunyuan3D-2 推荐 16~24GB 显存。",
        )
    elif torch_info.backend == "rocm":
        rdna4_warn = "检测到 RDNA4(RX 9070 XT)，跑 Hunyuan3D-2 需启用 scripts/rdna4_gemm_patch.py 并替换 CUDA 版 custom_rasterizer。" if torch_info.is_rdna4_gfx12 else "需注意替换 CUDA 专属 custom_rasterizer 扩展。"
        s6 = SolutionStatus(
            "6_sparse_ai_mesh",
            "方案 6：InstantMesh / Hunyuan3D-2 (AMD ROCm)",
            "limited",
            f"InstantMesh 纯 PyTorch 较易跑通；{rdna4_warn}",
        )
    else:
        s6 = SolutionStatus(
            "6_sparse_ai_mesh",
            "方案 6：InstantMesh / Hunyuan3D-2",
            "limited",
            "此类生成模型强依赖高显存 NVIDIA/AMD GPU，不建议在基础版 Mac 或纯 CPU 上硬跑。",
        )

    return [s1, s2, s3, s4, s5, s6]


def inspect_environment() -> EnvironmentReport:
    """Gather all environment metrics and evaluate scheme readiness."""
    os_name = platform.system()
    machine = platform.machine()
    ram_gb = get_total_ram_gb()
    tools = detect_tools()
    torch_info = detect_torch()

    try:
        import PIL  # type: ignore[import-not-found]
        _ = PIL.__version__
        pillow_ok = True
    except ImportError:
        pillow_ok = False

    solutions = evaluate_solutions(os_name, machine, ram_gb, tools, torch_info)
    return EnvironmentReport(
        os_name=os_name,
        os_release=platform.release(),
        machine=machine,
        python_version=sys.version.split()[0],
        cpu_count=os.cpu_count() or 1,
        ram_gb=ram_gb,
        pillow_installed=pillow_ok,
        tools=tools,
        torch=torch_info,
        solutions=solutions,
    )

# Windows AMD RX 9070 XT (ROCm) 平台专有实现

本目录存放 **Windows 11 + AMD Radeon RX 9070 XT (`gfx1201`) + ROCm PyTorch** 的平台专有运行脚本。

## 为什么需要与 macOS 区分目录？

1. **PyTorch 后端与依赖冲突隔离**：
   - `apple/ml-sharp` 原生 `requirements.txt` 绑定 `torch==2.8.0` 与 CUDA 专属扩展 `gsplat==1.5.3`。
   - 直接安装会覆盖本机已装好的 `torch+rocmsdk`（ROCm HIP 后端），并且 `gsplat` 无法在 Windows + AMD 显卡上编译。
2. **渲染方式差异**：
   - 本目录的 `run_sharp_rocm.py` 通过 `RGBGaussianPredictor` 直接在 RX 9070 XT (`device="cuda"` / ROCm HIP) 上推理并导出标准 3DGS `.ply`，绕开 `sharp.cli.render` 中对 CUDA `gsplat` 的硬依赖。
   - 随后的多视角视差图/GIF 渲染由纯 PyTorch GPU 光栅化（`spatial_lab.gaussian_preview`）或跨平台 WebGL2 查看器（`viewer/`）/ Brush（Vulkan）完成。

## 使用方法

```powershell
# 1. 仅安装缺失的纯 Python 依赖（不覆盖 torch+rocmsdk，也不装 CUDA 版 gsplat）
.\platforms\windows-rocm\setup_rocm.ps1

# 2. 对单张图片生成 3D 高斯 .ply + 多视角视差预览图 + 视差动图
python .\platforms\windows-rocm\run_sharp_rocm.py `
  --input .\samples\mug.jpg `
  --output .\outputs\win-rocm\mug `
  --checkpoint .\models\sharp_2572gikvuh.pt
```

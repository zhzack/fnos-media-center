# macOS Apple Silicon (Mac mini M4 / MPS) 平台专有实现

本目录存放 **macOS + Apple Silicon (M4 / Metal Performance Shaders)** 的平台专有运行脚本。

## 为什么需要与 Windows 区分目录？

1. **后端与内存管理不同**：
   - Apple Silicon 通过 PyTorch 的 **`mps`（Metal Performance Shaders）** 加速，使用统一内存共享机制，需显式调用 `torch.mps.synchronize()` 做精准计时与 `torch.mps.empty_cache()` 及时释放显存压力（16GB M4 机型尤为重要）。
2. **硬盘空间精简策略**：
   - 针对内置 SSD 剩余空间有限的 Mac mini M4（实测可用约 20 GiB），安装脚本采用 `--no-cache-dir` 且跳过 `gsplat` CUDA 扩展，并将模型权重统一从 `models/` 或局部缓存加载，避免额外缓存堆积。
3. **视图预览路径不同**：
   - 推理完成后同样跳过 `gsplat`（macOS 不支持 CUDA），由 `spatial_lab.gaussian_preview`（支持 MPS）生成多视角视差预览与动图，或使用 macOS 原生 Metal / 浏览器 WebGL2 查看器交互浏览。

## 使用方法

```bash
# 1. 创建精简虚拟环境并安装 MPS 依赖
bash ./platforms/macos-m4/setup_macos.sh

# 2. 对单张图片执行 MPS 加速推理并导出 .ply + 视差预览
~/spatial-3d-lab/.venv/bin/python ./platforms/macos-m4/run_sharp_mps.py \
  --input ./samples/mug.jpg \
  --output ./outputs/mac-m4/mug \
  --checkpoint ./models/sharp_2572gikvuh.pt
```

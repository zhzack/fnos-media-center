# 05. 方案 3 部署手册：COLMAP + Brush 跨平台 3D 高斯泼溅（9070 XT & M4 通用）

传统 3D 高斯泼溅（3DGS）强依赖 NVIDIA CUDA，但在 **`ArthurBrussee/brush`** 出现后，Windows 下的 **AMD RX 9070 XT（Vulkan）** 与 macOS 的 **Apple Silicon（Metal）** 都可以**直接原生训练和实时渲染 `.ply` 高斯模型**，彻底避开 CUDA/ROCm 编译坑。

---

## 一、完整流程概览

```text
环拍视频 / 照片
   │
   ▼  (spatial-lab 抽帧 + 缩图到长边 <= 1600px)
images/
   │
   ▼  (COLMAP 稀疏位姿重建，仅需 CPU 即可跑得很快)
sparse/0/{cameras.bin, images.bin, points3D.bin}
   │
   ▼  (Brush 通过 Vulkan / Metal 直接训练并实时预览)
output_model.ply (照片级真实感 3DGS)
```

---

## 二、Step 1：素材预处理（使用本项目 CLI）

为了防止 16GB 显存/内存爆掉，建议先把 4K 原图或视频统一整理成 **30～60 张、长边不超过 1600px** 的图片集：

```bash
# 初始化场景目录
spatial-lab init-scene sneaker-01

# 如果是环拍视频（例如 30 秒，每秒抽 2 帧得 60 张）
spatial-lab extract-frames ./sneaker.mp4 datasets/sneaker-01/images --fps 2.0 --max-edge 1600

# 如果是已有手机/相机照片
spatial-lab prepare-images datasets/sneaker-01/raw datasets/sneaker-01/images --max-edge 1600
```

---

## 三、Step 2：用 COLMAP 提取相机位姿（SfM）

注意：**3DGS 训练只需要 COLMAP 的“稀疏重建（`sparse/0/`）”和去畸变图像，不需要耗费巨长时间跑 COLMAP 稠密 MVS！** 因此在你的 **9800X3D CPU** 或 **Mac M4** 上运行非常快。

1. **下载安装 COLMAP**：
   * **Windows**：从 COLMAP 官方 GitHub Releases 下载预编译 `no-cuda` 或通用版解压并加入 `PATH`。
   * **macOS**：`brew install colmap`
2. **运行本项目自带脚本**（已配置 `--SiftExtraction.use_gpu 0` 兼容无 CUDA 机器）：
   * **Windows PowerShell**：
     ```powershell
     .\scripts\run_colmap_sfm.ps1 -DatasetPath .\datasets\sneaker-01
     ```
   * **macOS / Linux**：
     ```bash
     ./scripts/run_colmap_sfm.sh ./datasets/sneaker-01
     ```

执行完毕后，`datasets/sneaker-01/dense/` 目录中会包含标准的：
* `images/`（去畸变后的图片）
* `sparse/`（包含 `cameras.bin`, `images.bin`, `points3D.bin`）

*(注：若 Brush 期望 `sparse/0/` 结构，可确保 `dense/sparse/0/` 下存在这三个 `.bin` 文件，本仓库脚本会自动整理好目录结构。)*

---

## 四、Step 3：用 Brush 训练并实时预览 3D 高斯泼溅

1. **获取 Brush**：
   * GitHub：`https://github.com/ArthurBrussee/brush`
   * 可以直接从 Releases 下载对应平台（Windows / macOS）预编译二进制文件，或安装 Rust 工具链后在仓库根目录编译：`cargo build --release`。
2. **启动训练与实时交互窗口**：
   ```bash
   # 在 Windows (自动调用 RX 9070 XT Vulkan) 或 macOS (自动调用 M4 Metal)
   brush ./datasets/sneaker-01/dense --with-viewer --export-every 5000
   ```
   * 加上 `--with-viewer` 后，窗口会实时显示训练中的 3D 物体逐渐从模糊变得纤毫毕现，你可以随时用鼠标拖拽旋转检查死角。
   * 训练一般 10,000～30,000 步（几分钟内即可看到极佳效果），会自动导出 `.ply` 文件。
3. **加载已导出的 `.ply` 预览**：
   ```bash
   brush ./output_model.ply
   ```
   也可以运行 `spatial-lab inspect-ply ./output_model.ply` 查看导出的高斯球数量、球谐阶数（SH Degree）与边界范围。

# 02. 六大本地方案全景对比与硬件适配矩阵

在将单图或“多角度环拍物体照片”转换为 3D 资产时，不同方案在**照片数量、硬件依赖（CUDA / ROCm / Metal / Vulkan）、最终输出形态与商用协议**上有巨大差异。

---

## 一、六大方案技术与效果对比总览

| 方案 | 典型输入 | 核心工具链 | 输出产物 | 几何与视觉效果 | 商用许可要点 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1. 单图 3D 高斯 / 深度** | 1 张图 | `ml-sharp` / `ml-depth-pro` | `.ply` (3DGS) / 深度图 | 正面视差效果极惊艳，接近 Vision Pro；**不可 360° 看背面** | **仅限非商业科研**（苹果研究权重协议） |
| **2. 苹果原生摄影测量** | 30～80 张环拍 | Apple **Object Capture** (`PhotogrammetrySession`) | `.usdz`（可转 `.obj/.glb`） | 360° 带高精度 PBR 贴图网格，几何扎实、开箱即用 | 可正常用于商业资产生产 |
| **3. 跨平台无痛 3DGS** | 30～60 张环拍 | **COLMAP** (SfM 位姿) + **Brush** | `.ply` (3DGS) | **照片级真实光影**，还原反光/绒毛/环境光，Vulkan/Metal 直跑 | 开源（Brush Apache-2.0 / MIT 类许可，以仓库为准） |
| **4. 新一代 AI 几何大模型** | 5～50+ 张 | **VGGT** / `vggt-mps` | 相机位姿 + 深度 + `.ply/.glb/.obj` 点云/粗模 | **几秒出全局点云与位姿**，省去 COLMAP 慢匹配；常作 3DGS 前置底座 | 原权重非商用；Meta 另提供可申请的 `VGGT-1B-Commercial` |
| **5. 传统开源摄影测量** | 40～100+ 张环拍 | **COLMAP** + **OpenMVS** | `.obj` / `.ply` + UV 贴图 | 工业级精度网格，可进 Blender / 3D 打印；怕纯白/玻璃表面 | 完全开源可商用 |
| **6. 稀疏图 AI 生成式 3D** | 1～4 张 | **InstantMesh** / **Hunyuan3D-2** | `.glb` / `.obj` 封闭网格 | 图少即可“脑补”完整物体与贴图；未拍视角属 AI 推理，非 100% 物理保真 | 各开源项目协议不同，部署前查阅对应 Model Card |

---

## 二、AMD 显卡（RX 9070 XT）兼容性真相

你的台式机配置为 **Ryzen 7 9800X3D + AMD RX 9070 XT（16GB, RDNA 4 / `gfx1201`）+ 32GB RAM**。

### 1. 哪些能直接跑？
* **纯 PyTorch 模型（ROCm 支持良好）**：Windows 11 下已支持 AMD 官方原生 ROCm PyTorch（例如 `torch 2.9+rocmsdk`），能正常识别 `AMD Radeon RX 9070 XT`，运行 `ml-sharp` 推理、`ml-depth-pro`、`VGGT` 等纯 PyTorch 模型完全没有问题。
* **Vulkan 跨平台计算引擎（Zero-pain！）**：**`ArthurBrussee/brush`** 基于 Rust `wgpu` 直接走 **Vulkan**，在 Windows 下无需 CUDA 也不需要编译 ROCm 扩展即可全速训练并实时渲染 3DGS。

### 2. 哪些在 Windows + AMD 上会踩坑？
* **自定义 `.cu` CUDA 扩展**：`gsplat`、`Meshroom (AliceVision)`、以及 `Hunyuan3D-2` 贴图阶段依赖的 `custom_rasterizer` 均重度绑定 NVIDIA CUDA C++ 内核。
  * 在 **Windows** 下基本无法直接编译运行这些扩展；且 RDNA 4（`gfx1201`）在 ROCm 下跑大于 524,288 行的 FP32 矩阵乘法时存在已知的数值溢出 Bug，跑 Hunyuan3D-2 等大模型需打分块补丁（本仓库 `scripts/rdna4_gemm_patch.py` 已提供参考实现）。
  * 在 **Linux (Ubuntu) + ROCm** 下可用性显著提高：例如 COLMAP 主线支持 `-DHIP_ENABLED=ON` 跑 AMD 稠密重建，`gsplat` 也提供 Linux ROCm/HIP 后端（`GSPLAT_BACKEND=rocm_radeon`）。

---

## 三、你手里 3 台机器的性能评估与分工建议

| 机器 | 核心瓶颈与优势 | 最推荐跑的方案 | 不推荐硬跑的场景 |
| :--- | :--- | :--- | :--- |
| **Mac mini M4** | 原生支持硬件光追、Metal MPS 生态成熟、无需折腾环境；**16GB 机型可用显存约 11.5GB**，24GB+ 更佳 | **方案 2 (Object Capture)**<br>**方案 1 (`ml-sharp`/`depth-pro`)**<br>**方案 4 (`vggt-mps`)**<br>**方案 3 (Brush Metal)** | 超大规模百张 4K 原图硬怼（需先缩图）；Hunyuan3D-2 完整贴图 |
| **Win 9800X3D + RX 9070 XT 32G** | 9800X3D 多核极强、32GB RAM 充足、9070 XT 16GB VRAM 达甜点门槛；受限于部分 CUDA-only 扩展 | **方案 3 (COLMAP CPU + Brush Vulkan)**<br>**方案 1 (`ml-sharp` 推理)**<br>**方案 4 (`VGGT`)**<br>**方案 5 (COLMAP + OpenMVS)** | Windows 下硬编 `gsplat` 或官方 `Meshroom`；不打补丁跑 Hunyuan3D-2 贴图 |
| **MacBook M1** | 若为 8GB 内存极其受限；16GB 可作轻量实验 | **方案 1 (单图深度/SHARP 推理)**<br>小图集 Object Capture 尝鲜 | 大量多图 3DGS 训练、AI 生成式大网格 |

---

## 四、通用性能基准线（防踩坑标准）

1. **显存（VRAM / 统一内存）**：
   * 单图推理（SHARP / Depth Pro）：`8GB～12GB` 够用。
   * 多图 3DGS / VGGT：`16GB` 是稳定甜点线（**务必把手机 4K/12MP 原图长边先缩放到 `1600px` 左右**，质量几乎无损但显存占用直降一半以上）。
   * AI 生成式网格（Hunyuan3D-2 完整版）：通常需 `16GB～24GB`。
2. **系统内存（RAM）**：
   * 30～100 张照片同时做特征提取和网格重建时，**`32GB` 是安全舒适线**；16GB 机器跑大图集应减少照片数量并提前缩图。

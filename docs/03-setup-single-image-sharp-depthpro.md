# 03. 方案 1 部署手册：单张照片转 3D（SHARP & Depth Pro）

本方案用于本地复现苹果的单图 3D 视角与高锐度单目深度估计能力。

> ⚠️ **协议提醒**：`ml-sharp` 与 `ml-depth-pro` 的预训练模型权重采用 `Apple Machine Learning Research Model License`，**仅限非商业科研和学术使用**。

---

## 一、`ml-sharp`（单图 1 秒生成 3D 高斯 `.ply`）

* 官方仓库：`https://github.com/apple/ml-sharp`
* 推荐环境：Python 3.12～3.14（Windows 复用本机 `torch+rocmsdk`；Mac 使用精简虚拟环境）

### 1. 本项目已分离平台专用实现目录

因 Windows（AMD ROCm）与 macOS（Apple Silicon MPS）在 PyTorch 驱动栈、内存释放与渲染依赖上存在差异，项目已分别提供独立目录：

* **macOS（Mac mini M4 / MPS）**：见 [platforms/macos-m4/README.md](../apps/studio3d/platforms/macos-m4/README.md)
  ```bash
  bash ./platforms/macos-m4/setup_macos.sh
  ~/spatial-3d-lab/.venv/bin/python ./platforms/macos-m4/run_sharp_mps.py \
    -i ./samples/mug.jpg -o ./outputs/mac-m4/mug -c ./models/sharp_2572gikvuh.pt
  ```
* **Windows（9800X3D + RX 9070 XT ROCm）**：见 [platforms/windows-rocm/README.md](../apps/studio3d/platforms/windows-rocm/README.md)
  ```powershell
  .\platforms\windows-rocm\setup_rocm.ps1
  python .\platforms\windows-rocm\run_sharp_rocm.py `
    -i .\samples\mug.jpg -o .\outputs\win-rocm\mug -c .\models\sharp_2572gikvuh.pt
  ```

### 2. 如何查看生成的 `.ply` 3D 视角效果？（重要）

* `ml-sharp` 原生的 `sharp predict ... --render` 渲染视频选项强依赖 **`gsplat` CUDA 扩展**，在 Mac 和 AMD 显卡上不可用。
* **本项目提供的两种跨平台替代方案**：
  1. **离线多视角视差条 + 深度图 + 视差动图（GIF）**：运行上面的 `run_sharp_*.py` 会自动调用 `spatial_lab.gaussian_preview`（纯 PyTorch GPU 渲染，同时支持 ROCm 与 MPS）在输出目录生成 `*_parallax_strip.png`、`*_depth.png` 与 `*_parallax.gif`。
  2. **本地 WebGL2 3D 高斯交互查看器（推荐）**：
     ```bash
     python -m spatial_lab serve
     # 浏览器打开 http://127.0.0.1:8765/ 支持 Vision Pro 视差呼吸模式与鼠标自由旋转
     ```
  3. 也可使用 **Brush**（`brush path/to/output.ply`）或开源网页工具 SuperSplat 查看。

---

## 二、`ml-depth-pro`（单图高精度真实尺度深度图）

* 官方仓库：`https://github.com/apple-aiml-research/ml-depth-pro`

```bash
git clone https://github.com/apple-aiml-research/ml-depth-pro.git
cd ml-depth-pro

python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS:   source .venv/bin/activate

pip install -e .
```

最小 Python 推理脚本示例：

```python
import torch
from PIL import Image
import depth_pro

device = "cuda" if torch.cuda.is_available() else ("mps" if torch.backends.mps.is_available() else "cpu")
model, transform = depth_pro.create_model_and_transforms(device=torch.device(device))
model.eval()

image, _, f_px = depth_pro.load_rgb("example.jpg")
prediction = model.infer(transform(image), f_px=f_px)

depth_meters = prediction["depth"]          # 单位为米的稠密深度图
focal_px = prediction["focallength_px"]     # 估计焦距（像素）
print("Depth shape:", depth_meters.shape, "Focal(px):", focal_px)
```

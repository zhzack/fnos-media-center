# 04. 方案 2 部署手册：Apple Object Capture（Mac mini M4 首选）

**Apple Object Capture**（基于 RealityKit `PhotogrammetrySession`）是你在 Mac mini M4 上生成**高精度、带 PBR 贴图标准 3D 物品模型（`.usdz`）**最稳妥且零环境折腾的方案。

---

## 一、硬件与环境要求

* **系统**：macOS + Apple Silicon（M1 及以上，M4 原生自带硬件光线追踪加速）。
* **内存参考**：
  * **16GB 统一内存**：可流畅处理 20～50 张手机照片（推荐 `-d medium` 或 `-d reduced`）。
  * **24GB / 32GB+ 统一内存**：可开启 `-d full` / `-d raw` 处理上百张高清相机图片。
* **软件依赖**：安装 **Xcode** 即可（不需要任何 Python、CUDA 或 Docker）。

---

## 二、三种免费本地使用方式

### 方式 A：直接运行官方 CLI 示例 `HelloPhotogrammetry`
1. 在 Apple Developer 官方文档搜索下载 **"Creating a Photogrammetry Command-Line App"**（`HelloPhotogrammetry` 示例工程）。
2. 用 Xcode 打开并编译（`Product -> Build` 或 `xcodebuild`），得到可执行文件 `HelloPhotogrammetry`。
3. 在终端执行：

```bash
# 基本用法：输入照片目录 -> 输出 .usdz 模型
./HelloPhotogrammetry /path/to/images /path/to/output/model.usdz -d full
```

可选细节级别（`-d`）：
* `preview`：极速预览草模
* `reduced` / `medium`：适合 16GB Mac mini M4 快速生成轻量化网页/AR 模型
* `full` / `raw`：高精度模型与高分辨率 PBR 贴图（建议 24GB+ 内存，或图片数量控制在 50 张内）

### 方式 B：使用 Apple Reality Composer Pro / Mac 图形化工具
* Xcode 自带的 **Reality Composer Pro** 及 App Store 中基于 Object Capture 的工具（如 *RealityScan* / *PhotoCatch* 等）可以直接可视化导入图片生成 `.usdz`，并进一步调整缩放比例、材质与物理属性。

---

## 三、拍摄物品照片的黄金法则（直接决定成败）

1. **数量与角度**：绕物品拍摄 **30～80 张**。建议分 **3 个高度**（平视一圈、45° 俯视一圈、较高俯视一圈），每相邻两张保持 **60%～70% 重叠**。
2. **光线均匀柔和**：在阴天室外或室内漫反射灯光下拍摄，**避免强烈的硬阴影和高光直射**（否则模型表面会把阴影一起烤进贴图里）。
3. **固定焦距与清晰度**：关闭自动切换微距镜头，保证每张照片对焦清晰不糊；**不要把物品放在转盘上转而相机不动**（或者转盘的话背景必须是纯白无特征，否则软件会把静止的背景当成参照物导致匹配失败！）。
4. **避开天敌材质**：纯透明玻璃、镜面镀铬金属、完全纯白无纹理塑料壳极难提取特征点。若想扫描这类物体，可喷一层可水洗的显像哑光喷雾或贴少量标记点。

---

## 四、生成后怎么用？

* **Mac / iPhone 查看**：生成 `.usdz` 后在 Finder 中按 **空格键** 即可直接 3D 旋转查看，传到 iPhone 上点击即可在 AR 中放到桌面上。
* **转成 `.glb` / `.obj` 导入 Blender**：可用 **Blender**（支持 USD 导入）直接导入 `.usdz` 后导出为 `.glb` / `.obj`。

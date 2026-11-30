# Spatial 3D Lab（单图 3D 视角 & 多角度物体三维重建实验台）

本项目整理了苹果 **Vision Pro 单图 3D 视角效果**的技术原理，以及面向 **Windows（AMD RX 9070 XT / CPU）** 与 **macOS（Mac mini M4 / MacBook M1）** 的 **6 套本地可部署三维重建方案**，并提供跨平台的环境探测、素材预处理、`.ply` 点云/高斯模型检视工具与实操脚本。

## 目录结构

```text
spatial-3d-lab/
├── README.md
├── pyproject.toml
├── docs/                                   # 技术原理与 6 套方案本地部署手册
│   ├── 01-vision-pro-architecture.md       # Vision Pro 单图 3D 视角原理与 API
│   ├── 02-solutions-and-hardware-matrix.md # 6 套方案全景对比与硬件适配矩阵
│   ├── 03-setup-single-image-sharp-depthpro.md # 方案 1：SHARP + Depth Pro
│   ├── 04-setup-apple-object-capture.md    # 方案 2：Apple Object Capture (Mac M4)
│   ├── 05-setup-colmap-and-brush-3dgs.md   # 方案 3：COLMAP + Brush 跨平台 3DGS
│   ├── 06-setup-vggt-openmvs-hunyuan3d.md  # 方案 4/5/6：VGGT、OpenMVS、Hunyuan3D-2
│   ├── 07-http-api-guide.md                # HTTP 上传生成接口与在线工作台说明
│   ├── 08-nas-photos-and-history.md        # 方案产物映射、作品相册与非破坏性运镜剪辑说明
│   └── 09-fnos-album-app-and-api.md        # 飞牛独立「空间相册」fnOS App (.fpk) 与纯 API 对接
├── fnos-apps/                              # 飞牛私有云原生桌面应用源码
│   └── spatial_album/                      # 「空间相册」App (RAW折叠/批删/回收站/3D产物库)
├── platforms/                              # 按平台隔离的专有实现目录（不可共用代码拆开）
│   ├── windows-rocm/                       # Windows 11 + AMD RX 9070 XT (ROCm) 方案 1 实现
│   │   ├── README.md
│   │   ├── setup_rocm.ps1
│   │   └── run_sharp_rocm.py
│   └── macos-m4/                           # macOS Apple Silicon (M4 MPS) 方案 1 实现
│       ├── README.md
│       ├── setup_macos.sh
│       └── run_sharp_mps.py
├── viewer/                                 # 上传生成 + 飞牛相册 + 历史映射 + WebGL2 查看器
│   └── index.html
├── samples/                                # 方案 1 单图测试样例（mug.jpg / koala.jpg / pier.jpg）
├── src/spatial_lab/                        # 跨平台共用工作台核心库与 CLI
│   ├── cli.py                              # 统一命令行入口
│   ├── api_app.py                          # FastAPI HTTP 接口（上传/NAS/历史映射/Swagger）
│   ├── job_manager.py                      # 后台生成队列、设备锁与产物管理
│   ├── catalog.py                          # 源照片 -> 方案 -> 产物 SQLite 关系目录与历史库
│   ├── album_client.py                     # 飞牛独立「空间相册」App HTTP 客户端（读图与回传产物）
│   ├── nas_photos.py                       # 飞牛相册回退适配器（仅未配置相册 API 时启用）
│   ├── methods.py                          # 多方案/跨节点能力探测与注册表
│   ├── env_check.py                        # 硬件/PyTorch(ROCm/CUDA/MPS)/外部工具探测
│   ├── dataset_prep.py                     # 视频抽帧、图片EXIF纠正与分辨率缩放预处理
│   ├── sharp_common.py                     # SHARP 共用张量预处理与反投影逻辑
│   ├── gaussian_preview.py                 # 纯 PyTorch 多视角视差条/深度图/动图渲染器
│   ├── ply_inspector.py                    # ASCII / Binary .ply 文件结构与包围盒检视器
│   └── viewer_server.py                    # .ply 模型扫描与轻量静态服务辅助
├── scripts/                                # 辅助脚本与补丁
│   ├── rdna4_gemm_patch.py                 # AMD RDNA4 (gfx1201) 大矩阵 FP32 分块补丁
│   ├── run_colmap_sfm.ps1                  # Windows COLMAP 稀疏位姿提取脚本
│   └── run_colmap_sfm.sh                   # macOS/Linux COLMAP 稀疏位姿提取脚本
└── tests/                                  # 单元测试
```

## 快速开始

### 1. 检测当前机器支持哪些方案

```bash
# 直接通过 PYTHONPATH=src 或安装后运行
set PYTHONPATH=src          # Windows CMD
$env:PYTHONPATH="src"       # Windows PowerShell
export PYTHONPATH=src       # macOS / Linux

python -m spatial_lab check
```

也可直接以可编辑模式安装 CLI：

```bash
pip install -e ".[imaging,dev]"
spatial-lab check
```

### 2. 初始化一个采集场景目录

```bash
spatial-lab init-scene figure-01
```

会生成 `datasets/figure-01/{raw,images,sparse,outputs}`，方便存放原图、预处理后图像、COLMAP 位姿与输出模型。

### 3. 预处理环拍照片或视频（推荐先缩图避免 16GB 显存/内存溢出）

```bash
# 从视频每秒抽取 2 帧并缩放到长边 <= 1600px
spatial-lab extract-frames ./video.mp4 datasets/figure-01/images --fps 2.0 --max-edge 1600

# 或直接对已有照片修正 EXIF 旋转并统一缩放
spatial-lab prepare-images datasets/figure-01/raw datasets/figure-01/images --max-edge 1600
```

### 4. 检视与交互查看生成的 `.ply` 模型（支持 SHARP / Brush / VGGT / COLMAP 导出）

```bash
# 查看点云/高斯球统计信息与空间范围
spatial-lab inspect-ply outputs/model.ply

# 渲染多视角视差对比条、深度图与视差动图 (GIF)
spatial-lab render-preview outputs/model.ply -o outputs/previews

# 启动上传生成接口 + WebGL2 3D 高斯交互查看器
spatial-lab api --host 127.0.0.1 --port 8765
# 浏览器打开 http://127.0.0.1:8765/ 上传图片选择生成形式并查看 3D 效果
# 接口文档 Swagger UI: http://127.0.0.1:8765/docs（详见 docs/07-http-api-guide.md）
```

## 上手推荐顺序（按你的硬件分工）

1. **Mac mini M4**：先试 [Apple Object Capture](docs/04-setup-apple-object-capture.md)（零折腾出高质量带贴图 `.usdz`）与 [SHARP 单图 3D](docs/03-setup-single-image-sharp-depthpro.md)。
2. **Win 9800X3D + RX 9070 XT 32G**：先试 [COLMAP + Brush](docs/05-setup-colmap-and-brush-3dgs.md)（通过 Vulkan 直接发挥 9070 XT 算力训出照片级 3DGS `.ply`，无需 CUDA/ROCm 编译坑）。
3. **进阶极速几何与 AI 生成**：再试 [VGGT / OpenMVS / Hunyuan3D-2](docs/06-setup-vggt-openmvs-hunyuan3d.md)。

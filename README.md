# Feiniu Media Center & Spatial 3D Lab（飞牛媒体中心 · 空间相册 · 影视墙 · 搜片下载 · 3D 算力联动）

本项目是一套完整的 **飞牛 NAS（fnOS）多媒体中枢与多机 3D 重建工作台**：将 **空间相册与自拍视频管理、专业播放器、多源影视海报墙与单部刮削、JAV 编号整理、搜片下载、飞牛综合运维（含 Clash/Mihomo 控制）** 与 **Spatial 3D Lab（Windows RX 9070 XT / macOS M4 Apple Silicon / 远程 GPU 节点一键配对）** 统一整合在一个完整仓库中。

## 仓库目录结构

```text
spatial-3d-lab/
├── apps/
│   ├── album/                              # 🎞️ 飞牛媒体中心主 App (:8810 · FastAPI + Vue 3)
│   │   ├── app/server/spatial_album/       #   相册图库、影视墙、多源刮削器、字幕转码、后台任务中心、算力节点管理
│   │   ├── frontend/                       #   Vue 3 + TypeScript + Vite 前端源码
│   │   └── scripts/                        #   deploy.py（一键部署）+ autostart
│   ├── hub/                                # 🛠️ 飞牛综合运维与 Clash 控制中枢 App (:8899 · .fpk)
│   └── studio3d/                           # 🧊 Spatial 3D Lab（8765）
│       ├── src/spatial_lab/                #   核心库与 CLI（SHARP/Brush/VGGT/PLY）
│       ├── platforms/                      #   跨平台本地推理脚本（Windows ROCm / macOS M4 MPS）
│       └── viewer/                         #   WebGL2 3DGS 点云与视差预览器（8765 的首页）
├── packages/                               # 跨服务共享包：media_core（纯函数）、media_clients（TMDB/相册客户端）
├── services/
│   └── media-organizer/                    # 🧲 Media Hub 搜片检索下载器 & 影视/JAV 批处理 CLI (:8090)
├── scripts/                                # deploy_studio3d.py、studio3d/（启动自检）、CI 检查脚本
├── docs/                                   # 技术文档（索引见 docs/README.md）
├── tests/                                  # 单元测试
└── AGENTS.md                               # 在本仓库工作前必读：铁律、验证命令、约定
```

> 三个服务的端口、代码位置、部署与回滚方式见 [`docs/14-deploy-runbook.md`](docs/14-deploy-runbook.md)；
> 文档从哪读起见 [`docs/README.md`](docs/README.md)。

## 核心特性

1. **空间相册 & 自拍视频管理**
   - 独立图库来源标记（手机备份 / 相机拍摄 / 一般相册），自动屏蔽影视库与 `.nfo` / 海报壁纸防混扫；
   - 默认折叠同名 RAW 原片，完整支持 Apple Live Photo 动态画面（可在设置页配置是否自动播放）；
   - 支持**一键将照片/视频（含同名 RAW 与 Live 伴生文件）移动或复制到其他挂载硬盘目录**。
2. **多分区影视墙 · 7 站并联刮削 · JAV 归档**
   - 分区筛选（电影 / 剧集 / 动漫 / JAV / 待刮削），支持单部影片独立标记类型（电影 vs 剧集）、移除或彻底删除文件/分集；
   - 并联聚合 **TMDB、Bangumi、TVMaze、MyAnimeList(Jikan)、Apple iTunes、豆瓣、R18.dev / DMM**，支持单部刮削、手动网络候选匹配与 JAV 单片/批量目录规整及 2:3 双封面裁切。
3. **专业 HTML5 视频播放器 & 待播清单**
   - 播放倍速（0.5x–3.0x）、外挂字幕（`.srt/.ass/.ssa/.vtt` 自动转 WebVTT、支持 ±0.5s 时间微调与字号切换）、旋转 0°–270°、镜像、PiP、PNG 截图、全屏与网页全屏兜底；
   - 持久化 **视频待播清单** 与自动连播下一集/下一项，支持全局偏好与键盘快捷键完全自定义。
   - **播放器内分屏**：不再有单独的「多屏播放」页。在播放页右侧播放列表里按住任意一行**拖到画面**，
     松手就多一格（触屏用画面右上角「+ 分屏」）；第 1 格仍是主播放器，副格各自独立音量/进度/画质，
     数字键 1~n 切焦点，快捷键只作用于焦点格。
   - **动态布局（VS Code 式分割树）**：可任意嵌套分割，格间分隔线拖动改比例、双击重新自动填充；
     工具栏预设含「等分网格 / 左大·右侧竖排 / 上大·下方横排 / 横向并排 / 纵向堆叠」。
     点「⛶ 填充」按每部片的真实宽高比评分，选出黑边最少的排法（4 个 16:9 片 = 田字，零黑边）。
     硬件加速（VAAPI `h264_vaapi`）已生效：4 路并发实时转码总 CPU 约 166%、load 1.1（4 核）。
4. **统一设置中心 & 后台任务中心**
   - 将 **存储磁盘/SMB/NFS 挂载编辑、目录子文件夹归类、播放与相册偏好、快捷键绑定、网络代理与刮削配置** 集中于 `⚙️ 系统设置`；
   - `📋 任务中心` 实时追踪扫描、批量刮削、JAV 整理与跨盘文件转移的百分比进度、日志与执行结果。
5. **Spatial 3D Lab 多设备算力互联**
   - 支持一键生成 Windows/Linux/macOS Worker 安装脚本或 SSH 主动推送配对远程 GPU 算力机，从相册直发 3D 重建并回传结果。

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

> 依赖清单是残缺的：`numpy`、`plyfile`、`pillow-heif`（以及仅测试用的 `torch`）被代码 import
> 但没写进 `pyproject.toml`。装完 extras 仍报 `ModuleNotFoundError` 时，单独补装即可，
> 不要以为是代码坏了。详见 [`AGENTS.md`](AGENTS.md) §4。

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

## 本地开发与验证

```bash
# 1) 环境：Python 3.12（生产 NAS 是 3.11.2），Node 20+
py -3.12 -m venv ../_venv-s3l                      # 建在仓库外，避免污染工作区
../_venv-s3l/Scripts/pip install -e ".[imaging,ply,api,dev]" \
    --index-url https://pypi.org/simple

# 2) 后端测试（基线：82 passed / 3 skipped / 1 xfailed）
../_venv-s3l/Scripts/python -m pytest -q

# 3) 前端类型检查与构建（产物写入 app/server/spatial_album/static/，已 gitignore）
cd apps/album/frontend && npm ci && npm run build

# 4) 文档链接
python scripts/check_doc_links.py

# 5) 部署前只读检查（不改任何东西）
python apps/album/scripts/deploy.py --check-only   # 相册 8810
python scripts/deploy_studio3d.py --check                       # 3D 工作台 8765
```

**`skipped` 与 `xfailed` 都不是你的改动造成的**：3 条 skip 需要 `torch`（按平台自行安装），
1 条 xfail 是「0 字节文件该不该入库」的待决策冲突。明细见 [`AGENTS.md`](AGENTS.md) §3，
CI 配置见 [`.github/workflows/ci.yml`](.github/workflows/ci.yml)。

部署与回滚见 [`docs/14-deploy-runbook.md`](docs/14-deploy-runbook.md)。

## 上手推荐顺序（按你的硬件分工）

1. **Mac mini M4**：先试 [Apple Object Capture](docs/04-setup-apple-object-capture.md)（零折腾出高质量带贴图 `.usdz`）与 [SHARP 单图 3D](docs/03-setup-single-image-sharp-depthpro.md)。
2. **Win 9800X3D + RX 9070 XT 32G**：先试 [COLMAP + Brush](docs/05-setup-colmap-and-brush-3dgs.md)（通过 Vulkan 直接发挥 9070 XT 算力训出照片级 3DGS `.ply`，无需 CUDA/ROCm 编译坑）。
3. **进阶极速几何与 AI 生成**：再试 [VGGT / OpenMVS / Hunyuan3D-2](docs/06-setup-vggt-openmvs-hunyuan3d.md)。

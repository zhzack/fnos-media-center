# 08 · 飞牛 NAS 相册直连、方案产物映射与生成历史管理

> **状态：当前仍在运行的旧路径，计划在 M4 收口为适配层。**
> 本文描述的是 8765 侧**直连 NAS** 的实现（SMB 直读、SSH 拉 `photo.db`、`/api/nas/*` 11 个端点）。
> 文档认可的集成方式其实是相册的 HTTP API（`apps/studio3d/src/spatial_lab/album_client.py` → `:8810/api/v1/*`），
> 两条路径目前并行、各自维护一份索引（见 `docs/09` §1.1）。
> 新代码不要再往这里加直连逻辑；M4 会保留 URL、替换实现，新旧结果逐字段对比后再下线。

## 1. 架构概览

为了直接从 **飞牛 NAS（fnOS `trim.photos`）** 挑照片并管理每次不同方案生成的 3D 产物，项目新增了三层结构：

1. **NAS 照片访问层（`apps/studio3d/src/spatial_lab/nas_photos.py`）**：
   - **SMB / 本机挂载目录直读**：支持配置飞牛共享目录（如 Windows SMB UNC 路径 `\\<NAS_IP>\外接存储-...\photo` 或 `\\<NAS_IP>\Photos`），直接安全浏览子文件夹、搜索、分页，并按需生成轻量级 JPEG 缩略图缓存到 `outputs/catalog/nas_thumbs/`。
   - **飞牛相册只读索引（`nas_album_index.db`）**：支持从飞牛 `trim.photos` 的 `photo.db` 提取只读元数据快照（`user_album`、`photo`、`album_user_photo`），在无 SpatiaLite 扩展的 Windows 环境下按相册（如「猫咪」「Screenshots」「相机」等）和拍摄日期秒级筛选，再通过 `nas_prefix -> local_path` 前缀映射定位原图。
   - **苹果 iPhone HEIC 自动转码**：若 NAS 照片为 `.heic`/`.heif`，送入推理任务前会自动利用 `pillow-heif` 保留 EXIF（含方向与焦距）转为 `.jpg`。

2. **源图片 ↔ 方案 ↔ 产物关系库（`apps/studio3d/src/spatial_lab/catalog.py`）**：
   - 持久化存储于 `outputs/catalog/history.db`（SQLite WAL），核心表结构为：
     - `sources`：每张源照片的全局唯一标识 `source_id`（`src_<sha256前16位>`）、来源类型（`nas_photos` / `upload` / `sample`）、原始路径或相册名、分辨率、相机型号、缓存缩略图与复用原图。
     - `generations`：每次生成任务（请求方案 `requested_method`、实际执行方案 `resolved_method`、状态、耗时/显存/点云指标、用户备注 `notes`、标签 `tags`、置顶 `pinned`）。
     - `generation_sources`：任务与源图的多对多关联表（既支持单图方案，也兼容未来的多视角 20～80 张照片重建）。
     - `artifacts`：每次运行产出的全部文件（`.ply`、主视角渲染、深度图、三视角对比条、摆动 GIF）及其下载 URL 和大小。

3. **REST API 与 Web 工作台（`api_app.py` + `viewer/index.html`）**：
   - 支持直接传文件、传 NAS 引用（`nas_refs`）或传已入库 `source_ids` 复用同图尝试不同生成方案。
   - Web 工作台顶部包含四个面板：**上传生成**、**飞牛相册**、**历史映射**、**模型浏览**。

---

## 2. 飞牛 NAS 接入配置方式

### 方式一：在 Web 界面配置（推荐）

打开 `http://127.0.0.1:8765/` → **飞牛相册** → **⚙️ 配置/同步**：
1. 添加 SMB 共享或本机路径（配置自动保存在被 gitignore 的 `outputs/catalog/nas_config.json`）：
   - 例 1：名称 `外接盘照片`，UNC 路径 `\\<NAS_IP>\外接存储-ST1000DM010-2EP102\photo`，NAS 前缀 `/vol00/ST1000DM010-2EP102/photo`
   - 例 2：名称 `飞牛 Photos`，UNC 路径 `\\<NAS_IP>\Photos`，NAS 前缀 `/vol2/1000/Photos`
2. （可选）填写 NAS SSH 地址/账号同步飞牛相册分类与 EXIF 索引（密码仅用于当次只读拉取 `photo.db` 快照，不会写入仓库源码）。

### 方式二：环境变量配置

```powershell
$env:SPATIAL_LAB_NAS_ROOTS = '外接盘相册=\\192.168.68.146\外接存储-ST1000DM010-2EP102\photo;飞牛Photos=\\192.168.68.146\Photos'
```

---

## 3. 核心接口清单

| 接口 | 说明 |
| --- | --- |
| `GET /api/nas/status` | 查看 NAS 挂载连通性、HEIC 支持与相册索引状态 |
| `GET/POST /api/nas/config` | 读取 / 添加 / 移除 SMB 目录与 SSH 参数 |
| `GET /api/nas/browse` | 浏览 NAS 目录树与图片列表（支持关键词、分页与 `has_more` 懒加载） |
| `GET /api/nas/timeline` | 获取按年、年-月分组的时间线数量桶（支持相册与关键词筛选） |
| `GET /api/nas/albums` / `GET /api/nas/photos` | 列出相册及按时间线分组懒加载的照片列表（支持 `year_month`/`photo_day`/`only_accessible`） |
| `POST /api/nas/sync-albums` | 通过 SSH 只读快照或本地 `photo.db` 同步相册索引 |
| `GET /api/nas/thumbnail?ref=...` | 按需生成并缓存 NAS 照片缩略图 |
| `POST /api/jobs` / `POST /api/jobs/from-source` | 通过上传文件、`nas_refs` 或 `source_ids` 提交 3D 生成任务 |
| `GET /api/catalog/sources` | 返回每张源图对应的所有已运行方案与全部产物映射 |
| `GET /api/gallery` | 获取已生成的 `.ply` 3D 作品相册列表（含衍生视频/GIF 关联） |
| `POST /api/exports/camera-script` | 基于已有 `.ply` 只读渲染自定义视角/放大倍率运镜脚本导出 MP4 或 GIF |
| `POST /api/catalog/sync` | 将历史 `outputs/api_jobs` 与基线示例对比产物回填进目录库 |
| `GET /api/history` | 按源图、方案、来源、状态、关键词检索生成历史 |
| `PATCH /api/history/{job_id}` | 更新置顶（`pinned`）、备注（`notes`）与标签（`tags`） |
| `DELETE /api/history/{job_id}` | 删除生成记录及对应任务产物目录（不影响共享源图缓存） |

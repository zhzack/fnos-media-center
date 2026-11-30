# 飞牛独立「空间相册」fnOS App 与纯 API 解耦架构说明

为了实现 **相册管理归 NAS（飞牛端）**、**3D 生成/运镜剪辑归工作站工具（Windows / Mac）** 的清晰分层，本项目在 [`fnos-apps/spatial_album/`](../fnos-apps/spatial_album/) 实现了可打包安装为飞牛原生 `.fpk` 的独立桌面应用 **「空间相册 (`spatial_album`)」**，同时让 `spatial-3d-lab` 彻底改为仅通过 HTTP REST API 与该相册交互。

---

## 1. 架构分工

```text
+--------------------------------------------+       HTTP REST API (:8810)        +-------------------------------------+
|   飞牛 NAS (fnOS) — 「空间相册」App (.fpk)  | <==================================> |   spatial-3d-lab 工作台 (Win / Mac)  |
|   http://192.168.68.146:8810               |  GET albums / timeline / photos      |   http://127.0.0.1:8765             |
|                                            |  GET original?convert_for_3d=true    |                                     |
| - 多目录照片扫描 + 飞牛 photo.db 只读导入    |  POST /api/v1/artifacts              | - 选择相册图片提交 SHARP / M4 生成    |
| - 默认折叠同名 RAW（仅保留主图 +RAW 徽标）  |                                      | - WebGL2 3DGS 查看与非破坏性运镜剪辑 |
| - 按年月时间轴 + 懒加载 + 灯箱键盘快速切换  |                                      | - 完成后自动归档 .ply 与 MP4/GIF     |
| - 批量多选删除（可连带删除 RAW）与回收站还原 |                                      | - 不再直接挂载或操作 NAS SMB 文件    |
| - 浏览与下载已归档的 3D 模型与运镜 MP4/GIF  |                                      |                                     |
+--------------------------------------------+                                      +-------------------------------------+
```

---

## 2. 飞牛「空间相册」App 核心能力（v1.1.0）

1. **自动折叠同名 RAW 与苹果 Live Photo 实况识别播放**
   - 当同一目录存在同文件名主图（`.JPG`/`.PNG`/`.HEIC`/`.WEBP`）和 RAW 文件（`.ORF`/`.DNG`/`.ARW`/`.CR2`/`.CR3`/`.NEF`/`.RAF`/`.RW2`）时，主图会标记 `+RAW`，同名 RAW 在默认视图自动隐藏，避免同一张照片在列表里出现两次；
   - 若同目录存在同名 `.MOV`/`.MP4` 实况短视频（iPhone Live Photo 配对文件），会自动将其折叠归并到主图上并标记 **`◉ LIVE`**，不产生重复条目；网格悬停即可静音循环预览，全屏看图器自动转码缓存为兼容所有浏览器的 H.264/AAC MP4（`GET /api/v1/photos/{photo_id}/live`）并支持 `L` / `Space` 重播实况；
   - 批量删除时默认连同配对 RAW 与 Live 视频一起移入回收站；若所在存储盘被系统以只读挂载（`ro`），会安全转入相册内部回收站隐藏并明确提示，避免报错崩溃。
2. **类 Honeyview 极速看图与多种删除交互**
   - **快捷按键**：网格内 `Delete` / `Backspace` / `X` 直接删除所选或悬停图，`Ctrl+A` 全选，`Ctrl+Z` 一键撤销；全屏看图支持 `←`/`→`、鼠标滚轮（支持一键切换「切图」或「缩放」模式）、`Delete` 免弹窗删图并顺滑跳到下一张、`1`/双击切换 `适应窗口 / 1:1 原图`、`Q`/`E` 旋转、`I` 开关 EXIF 悬浮 HUD、`S` 星标收藏，以及底部缩略图胶片条；
   - **鼠标拖拽与框选**：支持空白区/框选模式左键拉框批量多选，也支持将单张或多选照片直接拖拽投放到右下角悬浮回收站立即删除（附 8 秒撤销提示条）。
3. **原生 Web 相册浏览与 3D 成品库**
   - 顶部/侧边切换系统相册（`全部照片`、`已收藏照片`、飞牛原有相册、自定义虚拟相册）、`◉ 只看 Live 图`、`🧊 只看 3D` 筛选；
   - 独立的「3D 与视频成品」频道可直接播放工作站回传的 `.mp4` / `.gif` 并下载 `.ply`。

---

## 3. 开放给生成工具的相册 HTTP API（v1）

| 方法与路径 | 说明 |
| :--- | :--- |
| `GET /api/v1/health` | 健康检查与统计数据（活跃照片数、折叠 RAW 数、回收站、3D/视频成品数） |
| `GET /api/v1/libraries` / `POST /api/v1/index/rescan` | 查看/增删索引根目录，或触发重新扫描图库与飞牛 `photo.db` 相册关系 |
| `GET /api/v1/albums?hide_paired_raw=true` | 列出系统相册与自定义虚拟相册及其照片计数 |
| `POST /api/v1/albums` / `POST /api/v1/albums/{id}/items` | 新建虚拟相册、向相册批量添加或移出照片 |
| `GET /api/v1/timeline?album_id=all&hide_paired_raw=true` | 获取按年、按月聚合的照片数量时间轴 |
| `GET /api/v1/albums/{album_id}/photos?offset=0&limit=48` | 分页懒加载相册照片（支持 `year_month`、`photo_day`、`query`、`hide_paired_raw`、`only_with_3d`） |
| `GET /api/v1/photos/{photo_id}/thumb?max_edge=384` | 获取或按需生成 JPEG 缩略图（支持 HEIC 与 RAW 内嵌预览提取） |
| `GET /api/v1/photos/{photo_id}/live` | 获取并按需转码缓存苹果 Live Photo 的 H.264/AAC MP4 动态视频流 |
| `GET /api/v1/photos/{photo_id}/original?convert_for_3d=true` | 下载原始文件；加 `convert_for_3d=true` 时自动把 HEIC/RAW 转为保留 EXIF 焦距信息的 JPEG |
| `POST /api/v1/photos/star` / `batch-delete` | 批量星标、批量软删（可选 `delete_paired_raw`）或永久删除 |
| `GET /api/v1/trash` / `POST /api/v1/trash/restore` / `purge` | 查看回收站、还原误删文件或永久清理 |
| `POST /api/v1/artifacts` | 上传并归档生成的 3D 模型（`.ply` + 预览图）或运镜导出视频（`.mp4`/`.gif`，可关联 `parent_artifact_id` 与 `source_photo_id`） |
| `GET /api/v1/artifacts` / `GET /api/v1/artifacts/{id}/files/{filename}` | 检索已归档的 3D 与视频产物并下载文件 |

---

## 4. `spatial-3d-lab` 工具端对接配置

在工作台 `飞牛相册` 标签页点击右上角 `⚙️ 配置`，填入飞牛空间相册地址（如 `http://192.168.68.146:8810`）并保存，或写入 `outputs/catalog/album_config.json`：

```json
{
  "base_url": "http://192.168.68.146:8810",
  "auto_publish": true
}
```

也可以通过环境变量覆盖：`SPATIAL_LAB_ALBUM_API=http://192.168.68.146:8810`。

配置后：
- 所有相册浏览、时间线、缩略图和原图拉取均通过 [`RemoteAlbumClient`](../src/spatial_lab/album_client.py) 经 HTTP 完成；
- 从相册选中照片生成 3D 高斯模型、或对当前 `.ply` 做非破坏性运镜剪辑导出 `.mp4`/`.gif` 时，完成后会自动通过 `POST /api/v1/artifacts` 归档回飞牛空间相册；
- 「历史映射」与「作品相册」面板会显示 `☁️ 已归档`，也可随时点击 `☁️ 存相册` 手动补传。

---

## 5. 打包与部署 `.fpk` 到飞牛 NAS

```bash
# 在飞牛 NAS 上的 fnos-apps/spatial_album 目录执行：
fnpack build
sudo appcenter-cli install-fpk spatial_album.fpk
sudo appcenter-cli list
```

服务源码与图标、权限清单、安装脚本均位于 [`fnos-apps/spatial_album/`](../fnos-apps/spatial_album/)，持久化数据（SQLite 数据库、缩略图缓存、回传产物和回收站）保存在 `/vol1/@appdata/spatial_album/`，升级重装 `.fpk` 时不会丢失图库索引与产物。

# 飞牛独立「空间相册」fnOS App 与纯 API 解耦架构说明

为了实现 **相册管理归 NAS（飞牛端）**、**3D 生成/运镜剪辑归工作站工具（Windows / Mac）** 的清晰分层，本项目在 [`apps/album/`](../apps/album/) 实现了可打包安装为飞牛原生 `.fpk` 的独立桌面应用 **「空间相册 (`spatial_album`)」**，同时让 `spatial-3d-lab` 彻底改为仅通过 HTTP REST API 与该相册交互。

---

## 1. 架构分工

> ⚠️ **下面这张图是设计意图，不是当前的运行时事实。**
> 实测（2026-12-06）发现两处偏差：① 8765 **并不在** Win/Mac 上跑，它就在这台 NAS 上；
> ② 「不再直接挂载或操作 NAS SMB 文件」**尚未成立**——`apps/studio3d/src/spatial_lab/nas_photos.py`
> 仍在 SMB 直读与 SSH 拉库，`api_app.py` 仍对外暴露 11 个 `/api/nas/*`。
> 真实拓扑见 §1.1，收口计划见 V2.1 的 M4。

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

## 1.1 运行时拓扑（2026-12-06 实测）

四个进程、一台机器（hostname `grey`，192.168.68.146），没有"工作站"这一层：

| 服务 | 端口 | 代码位置（NAS） | 启动方式 | 解释器 |
|---|---:|---|---|---|
| 空间相册 | 8810 | `/vol1/@appcenter/spatial_album/server/spatial_album` | `cmd/main` → `-m spatial_album.app` | `/vol1/@appdata/spatial_album/.venv/bin/python`（3.11.2） |
| 综合运维 hub | 8899 | `/vol1/@appcenter/fnos_hub` | `fnos-apps-autostart` | 同上 |
| Media Hub | 8090 | `/vol1/1000/tools/media-organizer` | `fnos-media-hub.service` | `/usr/bin/python3` |
| 3D 工作台 | 8765 | `/vol1/@appdata/spatial-3d-lab/src/spatial_lab` | `spatial-3d-lab.service` → `run_studio3d.sh` | **借用相册的 venv** |

三个隐藏耦合，改之前必须知道：

1. **8765 的源码是第三份副本**（仓库 → NAS appdata），不是 git 检出，靠 `scripts/deploy_studio3d.py` 同步。
2. **8765 与 8899 共用相册的 venv**。相册卸载/重装会清掉 `@appdata/spatial_album`，两个服务一起起不来。
3. **8090 跑在用户 home**（`/vol1/1000/...`），不受应用中心备份覆盖，也没有部署脚本。

### 数据归属：一个库，四个所有者

`/vol1/@appdata/spatial_album/album_app.db`（WAL 模式，约 20 MB）被四个类共用，
每张表的 `CREATE TABLE` 分散在各自的 `_init_db` 里：

| 所有者 | 表 | 说明 |
|---|---|---|
| `store.py`（AlbumStore） | `meta` `libraries` `albums` `photos` `album_photos` `artifacts` `ro_pending_deletes` `mounts` | 相册域 |
| `movies.py` | `movie_libraries` `movies` `watch_history` `playlist_items` | 影视域 |
| `nodes.py` | `compute_nodes` `node_tokens` | 算力节点 |
| `tasks_mgr.py` | `app_tasks` | 后台任务 |

已知越界：`store.py:1076` 的 `rescan_libraries` 直接 `SELECT ... FROM movie_libraries`——
相册域读影视域的表。schema 集中化与去越界是 V2.1 的 M3。

### 照片访问的两条并行路径

| 路径 | 入口 | 事实来源 | 状态 |
|---|---|---|---|
| A（文档认可） | `apps/studio3d/src/spatial_lab/album_client.py` → `:8810/api/v1/*` | 相册索引 | 零测试覆盖，M4 前先补契约测试 |
| B（仍在用） | `apps/studio3d/src/spatial_lab/nas_photos.py` → SMB 直读 / 飞牛 `photo.db` / SSH | NAS 文件系统 | 1,422 行，`/api/nas/*` 11 个端点仍在服务 |

`viewer/index.html` 有 8 处 `fetch('/api/nas/...')` 撑起飞牛相册面板，所以 B 不能直接删；
M4 的做法是**保留 URL、替换实现**（Adapter），新旧结果逐字段对比后再下线直连代码。


---

## 2. 飞牛「空间相册」App 核心能力（当前版本见 [`VERSION`](../apps/album/VERSION)）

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
| `GET /api/v1/tasks` / `GET /api/v1/tasks/{task_id}` | 列出后台任务或按 ID 查询单个任务详情（含 `stage`、`error_code`、`attempts`、`max_attempts`、`idempotency_key`） |
| `POST /api/v1/tasks/{task_id}/cancel` / `DELETE /api/v1/tasks` | 请求取消运行中任务 / 清理已结束任务 |
| `GET /api/v1/movies/remote-detail?tmdb_id=&media_type=movie\|tv` | 拉取并缓存（24h）未入库 TMDB 影片/剧集完整详情（横版背景、简介、类型、国家、时长、导演、演职员列表及本地入库关联），供统一影院详情页直接渲染在线片源 |
| `POST /api/v1/movies/{movie_id}/scrape` | 单部影片刮削落盘（`mode=auto\|apply`）。支持客户端浏览器网络刮削扩展字段：`skip_enrich: bool`（跳过服务端二次联网详情查询）与 `client_assets: {poster_b64, fanart_b64, season_posters_b64, fallback_server_download}`（直接落盘浏览器侧上传的 Base64 海报/背景图/季海报，绕过 NAS 代理）；配合 `settings.client_scrape_enabled` 控制前端默认开关。离线/挂载硬盘场景可直接在本机运行 [`local_media_tool.py`](../scripts/local_media_tool.py) 完成整理与刮削 |
| `GET/POST/DELETE /api/v1/movies/online-history`、`GET /api/v1/movies/resolve-local` | 跨设备在线观看续播历史（保存当前集/秒数/单集进度与上次源信息，读取时实时关联 `in_library`/`local_movie_id`）及按片名秒查已归档入库的本地 `MovieItem`（用于边下完自动切本地） |
| `GET /api/v1/movies/{movie_id}/hls/status`、`GET /api/v1/movies/{movie_id}/hls/{key}/{name}` | 落盘 HLS 缓存触发/状态查询与 `.m3u8`/`.ts` 分片 Range 服务（支持 `profile=passthrough\|transcode`、`index`、`audio`、`force`；结合 VAAPI/QSV 硬解探测与软件回退，详见 [`21-video-playback-performance.md`](21-video-playback-performance.md)） |
| `GET /api/v1/movies/{movie_id}/subtitles`、`GET /subtitle`、`POST /subtitles/{search,download,auto-match}`、`POST /api/v1/movies/subtitles/backfill` | 4 类字幕自动诊断（外挂文本 / 内封文本 / 内封图形 PGS·VobSub / 疑似硬压防重影）、WebVTT 转换输出、免手打多源在线字幕检索（迅雷/射手文件哈希 + SubtitleCat + OpenSubtitles + 可选 ASSRT）落盘挂载与全库外语片后台批量补齐 |
| `GET/PUT/POST /api/v1/library/*` | 媒体库目录规范整理与安全运维域（`/status`、`/config`、`/audit`、`/plan` 支持 JAV 与电影/剧集/番剧库 `reconcile` 及 `inbox` 自动归并、`/plans/{plan_id}`、`/apply`、`/verify`、`/repair-watch`、`/scrape`、`/health` NFO 错配与重复卡片体检、`/backup` WAL 热备份、`/rollback` 按计划回滚、`/quarantine` / `/quarantine/restore` / `/quarantine/purge` / `/quarantine-card`；详见 [`22-media-library-layout.md`](22-media-library-layout.md)） |
| `GET/POST /api/v1/acquire/*` | M3b+P1–P3 内置搜片、下载、边下边播与在线播放域（`/paths`、`/routing`、`/tasks`、`/qb_tasks`、`/qb_action`、`/torrserver/*`、`/online/rules*`、`/online/search|chapters|resolve|proxy`（搜索结果按「API 直链规则优先 → 标题精确匹配」排序；`chapterApiConfig.format` 支持 `delimited` 与 `nested`）、`/search`、`/verify_trackers`、`/download`、`/qb_push`、`/task_action`、`/history*`、`/config*`、`/clean_junk`、`/compare_videos/*`、`/parse_codes`、`/refresh_feiniu`、`/organize_and_scrape`、`/cron_organize`）；由 `AcquirePort` 供影视与追番域进程内调用 |
| `GET/POST/PUT /api/v1/bangumi/*` | AutoBangumi 自动追番域（`/overview`、`PUT /config` 支持 `apply_downloader_to_rules`、`/feeds*`、`/calendar`、`/search` 全年代检索、`/subject/{bangumi_id}` 番剧详情（Bangumi.tv v0 简介/标签/制作信息，24h 缓存，附带 `subscribed`/`rule_id`/`in_library`/`local_movie_id`；非数字 ID 返回 400、上游失败返回 502）、`/rules*` 自动附带 `local_movie_id`/`in_library`、`/rules/switch-downloader` 批量切换下载器、`/quick-subscribe` 支持 `mikan/acgnx/nyaa/sukebei/dmhy`、`/poll`、`/sync`、`/backfill` 缺失集与孤儿任务一键补齐、`/items/{id}/retry?switch_source=true` 自动换源） |

> **请求追踪与统一错误体（M1）**：所有响应头均返回 `X-Request-Id`（支持调用方透传）；4xx/5xx 错误响应在保留旧 `detail` 字段的同时统一附带 `error: {code, message, request_id}`。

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
- 所有相册浏览、时间线、缩略图和原图拉取均通过 [`RemoteAlbumClient`](../apps/studio3d/src/spatial_lab/album_client.py) 经 HTTP 完成；
- 从相册选中照片生成 3D 高斯模型、或对当前 `.ply` 做非破坏性运镜剪辑导出 `.mp4`/`.gif` 时，完成后会自动通过 `POST /api/v1/artifacts` 归档回飞牛空间相册；
- 「历史映射」与「作品相册」面板会显示 `☁️ 已归档`，也可随时点击 `☁️ 存相册` 手动补传。

---

## 5. 打包与部署 `.fpk` 到飞牛 NAS

```bash
# 在应用包目录（apps/album）执行，需飞牛打包环境（fnpack）：
fnpack build
sudo appcenter-cli install-fpk spatial_album.fpk
sudo appcenter-cli list
```

服务源码与图标、权限清单、安装脚本均位于 [`apps/album/`](../apps/album/)，持久化数据（SQLite 数据库、缩略图缓存、回传产物和回收站）保存在 `/vol1/@appdata/spatial_album/`，升级重装 `.fpk` 时不会丢失图库索引与产物。

## 6. 从工作站快速更新前端（只改 Vue 时无需重新打包 `.fpk`）

NAS 上的实际代码目录是 `/vol1/@appcenter/spatial_album/`，前端静态资源位于
`/vol1/@appcenter/spatial_album/server/spatial_album/static/`。该目录对配置中的 SSH 账号可写，
因此只改前端时可以直接构建后覆盖静态文件，无需 `fnpack build` 和 `appcenter-cli install-fpk`。

```bash
# 1. 本地构建（产物写入 apps/album/app/server/spatial_album/static/）
cd apps/album/frontend
npm run build

# 2. 备份 NAS 上的入口文件（可选但建议）
ssh <user>@<nas-ip> 'cd /vol1/@appcenter/spatial_album/server/spatial_album/static && \
  cp -p index.html "index.html.bak.$(date +%Y%m%d%H%M%S)"'

# 3. 上传 index.html 与构建生成的新 hash 资源
scp apps/album/app/server/spatial_album/static/index.html \
    apps/album/app/server/spatial_album/static/assets/<新hash>.js \
    apps/album/app/server/spatial_album/static/assets/<新hash>.css \
    <user>@<nas-ip>:/vol1/@appcenter/spatial_album/server/spatial_album/static/

# 4. 把 JS/CSS 移入 assets 子目录
ssh <user>@<nas-ip> 'cd /vol1/@appcenter/spatial_album/server/spatial_album/static && \
  mv <新hash>.js <新hash>.css assets/'

# 5. 验证（index.html 是每次请求实时读取，无需重启服务）
curl -s http://<nas-ip>:8810/ | grep -o 'assets/[^"]*'
curl -s -o /dev/null -w '%{http_code}\n' http://<nas-ip>:8810/assets/<新hash>.js
```

SSH 地址与账号保存在 `outputs/catalog/nas_config.json`（`ssh_host` / `ssh_user`），密码不入库；
工作站已配置免密 SSH 密钥时可直接连接。若改了 Python 后端代码，则仍需走 `.fpk` 打包安装流程。

## 7. 应用生命周期：一律走 appcenter

两个 Web 入口都是飞牛应用中心注册的应用，**不要再用 `nohup` 手动拉起**（会与应用中心抢端口，
`app.pid` 也对不上，典型症状是「代码已替换但行为没变」）。

| 应用 ID | 显示名 | 端口 | 说明 |
|---|---|---|---|
| `spatial_album` | 空间相册 | 8810 | 相册本体：API、静态资源、刮削、播放器 |
| `fnos_hub` | 飞牛总控中心 | 8899 | 外壳，用 `iframe` 内嵌 8810，不做业务 |

```bash
# 查看与启停（官方流程）
sudo appcenter-cli list
sudo appcenter-cli status spatial_album
sudo appcenter-cli stop  spatial_album && sudo appcenter-cli start spatial_album

# 改了后端 Python（store.py / scraper_and_subs.py / extra_routes.py / app.py）后必须重启应用；
# 只改前端静态资源（index.html + assets/*.js|css）不需要重启。
```

运行态体检：

```bash
ss -lntp | grep -E ':8810|:8899'          # 监听 PID 应等于 /vol1/@appdata/<app>/app.pid
tail -f /var/log/apps/spatial_album.log    # 应用中心日志
tail -f /vol1/@appdata/spatial_album/info.log
```

若当前账号 `sudo` 需要密码但在 `docker` 组，可用一次性特权容器等价 root 执行（不要在容器内常驻进程）：

```bash
docker run --rm --privileged --pid=host -v /:/host alpine:3.19 \
  chroot /host /usr/trim/bin/appcenter-cli start spatial_album
```

`spatial-3d-lab.service`（8765）不属于 fpk 应用，仍是独立 systemd 单元，服务于 3D 工作站，
与相册无关——排查相册问题时不要重启它。

## 8. 一键部署与开机自启

`VERSION` 是唯一版本号来源，部署脚本会把它同步进 `manifest`、`app/server/spatial_album/app.py`
（FastAPI + `/api/v1/health`）和 `frontend/package.json`：

```bash
cd apps/album
python scripts/deploy.py                    # patch 版本 +1 → 构建 → 上传 → appcenter 重启 → 校验
python scripts/deploy.py --bump minor       # minor +1
python scripts/deploy.py --bump none        # 版本不变，重新发布
python scripts/deploy.py --install-autostart # 顺带安装/更新开机自启单元
```

脚本做的事：

1. 版本号 +1 并同步 4 处（不一致会导致「页面显示旧版本 / 健康检查对不上」）；
2. `npm run build`（产物直接写入 `app/server/spatial_album/static`）；
3. 上传 `index.html`、被引用的 `assets/*.js|css`（含 chunk 依赖闭包）与全部后端 `.py`，
   本地与远端的过期 hash 产物一起清掉，不再产生 `*.bak` 垃圾；
4. `appcenter-cli stop/start spatial_album`（官方流程，不用 kill / nohup）；
5. 轮询 `/api/v1/health` 直到 `version` 等于新版本，再逐个校验静态资源可达，任一失败即非 0 退出；
6. `--install-autostart` 时安装下面的开机自启单元。

开机自启（默认不装，装了才生效）：

```bash
python scripts/deploy.py --bump none --install-autostart
```

- `/usr/local/sbin/fnos-apps-autostart`：按 `appcenter-cli start` 依次拉起
  `spatial_album:8810`、`fnos_hub:8899`；端口已在监听则跳过（幂等），日志 `/var/log/fnos-apps-autostart.log`。
- `/etc/systemd/system/fnos-apps-autostart.service`：`After=trim_main.service`，`Type=oneshot` +
  `RemainAfterExit=yes`，`WantedBy=multi-user.target`——与 fnOS 自己的 `system_startup.service` 同一时序段。
- 验证是否生效：`systemctl stop` 应用后执行 `systemctl start fnos-apps-autostart`，端口应在数秒内恢复。

> 应用中心显示的版本号来自安装包元数据，直接改文件不会变；要让它同步需重新 `fnpack build` +
> `appcenter-cli install-fpk`。日常判断是否生效以 `/api/v1/health` 的 `version` 为准。

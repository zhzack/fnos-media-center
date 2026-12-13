# 视频播放性能诊断与整改（2026-12-13）

> 诊断基线：线上 8810 = 1.8.2（`feat/next-gen-v2` / HEAD `593e9e2`），四服务全 200。
> 诊断数字来自 NAS 实机（`192.168.68.146`）与线上接口；文末「七、整改实现」记录已落地的代码改动。

## 解码分工速览

播放有三条路径，**只有第三条是服务端解码**：

| 路径 | 视频解码位置 | 服务端做什么 | 速度 |
|---|---|---|---|
| ① 直接播放（H.264 原生） | 浏览器 | 只发文件（Range 206） | 19 MB/s ✅ |
| ② 视频直通 `remux=1` | 浏览器 | `-c:v copy` + 音频转 AAC | 30s/1.2s ≈ 25× ✅ |
| ③ 全兼容 `transcode_video=1` | **服务端 libx264** | 解码 + 720p 重编码 | 30s/7.4s ≈ 4×（优化后） |

用户问「能不能放客户端」——答案：视频解码本来就在客户端，只有浏览器解不了 HEVC 10bit 时才落到 ③。
多设备混合场景下，整改做了两件事：**让支持的设备稳走 ②**（持久化解码偏好）+ **让 ③ 的缓存落盘分片**（seek 不重跑 ffmpeg）。

## 一、结论先行

| 现象 | 根因 | 证据 |
|---|---|---|
| 播放卡顿 | 1080p 10bit HEVC → H.264 走**纯软件**转码，只有 0.29× 实时速度 | 10s 片段耗时 3.40s（CPU 310%）；线上转码 TTFB 6.1s / 吞吐 2.6 MB/s |
| 拖动进度条卡顿 | `remuxMode` 下每次 seek 都改 `remuxStartSec` → 重建 video src → **重启 ffmpeg 重新拉流**；且转码流是 chunked，无 Range，浏览器缓冲全部作废 | `streamSrc` computed 依赖 `remuxStartSec`；实测 remux 请求 30s 推了 446MB 仍未结束 |
| 需要手动选解码 | 自动降级只在 `media error code 3/4` 或 `canPlayType` 命中时触发；Chrome 对 10bit HEVC 黑屏**不触发 error**，自动检测落空，只能靠用户手动点「音轨/解码」 | `MoviePlayerPage.vue:148-180, 268-291`；git 提交 `4ae30a7` 已记录该现象 |
| 硬件加速曾未生效 | `/dev/dri/renderD128` 属 `root:render`；`b1ue` 交互 shell 无权限，早期误判为「服务也无法访问」。实际 8810 以 root 运行，加运行时探测后直接用了 VAAPI | `ps -eo user -p <pid>` = root；ffmpeg 命令含 `-vaapi_device`；单路 101% vs 软编 254% |

**一句话**：NAS 有核显（HD 630）却没用上，所有兼容转码都靠 CPU 硬扛；再叠加「seek 即重启转码」的设计，卡顿是必然结果。

## 二、硬件与实测数据

- CPU：Intel i5-7300HQ @ 2.50GHz，4 核（2017 年移动端），load average 1.15
- 内存：15 GiB，可用 12 GiB（不是瓶颈）
- ffmpeg：8.1.1-mediasrv，已编译 `qsv / vaapi / cuda / vulkan`，`/dev/dri/{card1,renderD128}` 存在
- 样本：`[VCB-Studio] Inou Battle ... [02][Ma10p_1080p][x265_flac].mkv`，1920×1080 HEVC Main10 + FLAC，900 MB / 24 分钟

| 路径 | 命令 / 请求 | 实测 |
|---|---|---|
| 直连播放（无转码） | `GET /api/v1/movies/61/stream` + `Range: bytes=0-1M` | **206**，19 MB/s，TTFB 即时 ✅ |
| 软件转码 10s | `libx264 -preset ultrafast -crf 22` | **3.40s**，CPU 310% → 0.29× 实时 ❌ |
| QSV 转码 | `-c:v h264_qsv` | `Failed to create a VAAPI device` ❌ |
| VAAPI 转码 | `-vaapi_device /dev/dri/renderD128` | `No VA display found` ❌ |
| 线上转码流 | `?remux=1&transcode_video=1&start=600` | **TTFB 6.1s**，2.6 MB/s ❌ |
| 线上视频直通流 | `?remux=1&start=600` | chunked，30s 推 446MB 未结束（无 Range） |

## 三、链路分析

### 1. 为什么会卡

`MoviePlayerPage.vue` 的自动降级链：

```
fetchMediaInfo()
  ├─ 10bit HEVC / DV / VC1 / MPEG4 → isUnsafeVideo → switchStreamMode(转码 H.264)
  ├─ MKV + HEVC / 多声道音轨       → switchStreamMode(视频直通 + 音频转 AAC)
  └─ 直接播放                       → Range 流式，最快
```

一旦进入转码分支：`streamSrc` 带上 `remux=1&transcode_video=1&start=N`
→ `routes_media.py:106` 命中 `iter_live_remux_mp4`
→ `_build_remux_cmd` 用 `libx264 -preset ultrafast` 现转
→ 0.29× 实时速度，浏览器边下边播必然缓冲、卡顿。

### 2. 为什么拖动进度条更卡

```
拖动进度条
  → ProVideoPlayer.emit('remux-seek')
  → onRemuxSeek() 改 remuxStartSec
  → streamSrc computed 重新计算（新 URL）
  → <video src> 变更 → 浏览器丢弃缓冲、重新连接
  → 后端起新 ffmpeg 进程、-ss 到目标点、重新编码
  → 等 6 秒首帧，期间画面冻结
```

而直连模式（`remuxMode=false`）改的是 `v.currentTime`，走 HTTP Range，浏览器只需要请求一小段，秒开。**两种模式的 seek 体验差一个数量级**，根源就在这里。

### 3. 为什么"需要手动选解码"

- `canPlayHevc10Native()` 用 `canPlayType(codecs="hvc1.2.4.L120.B0")` 判断，Chrome/Edge 在 Windows 上常返回空（取决于系统是否装 HEVC 扩展），判定为不支持 → 自动转码 → 卡。
- 提交 `4ae30a7` 已记录：**Chrome 10-bit HEVC 黑屏不触发 media error**，所以 `onPlayerMediaError` 的兜底（code 3/4）也救不了。
- 结果：自动策略要么误判转码（卡），要么漏判黑屏，用户只能进「🔊 音轨/解码」菜单手动试三个选项。

## 四、其他功能性能扫描

| 功能面 | 发现 | 风险 |
|---|---|---|
| 直链 / Range | `stream_file_with_range` 返回 206 + `Accept-Ranges`，实测 19 MB/s | 低 ✅ |
| 缩略图 / 海报 | `get_or_build_video_poster` ffmpeg 抓帧 + 缓存落盘 | 低（有缓存） |
| 小视频流 | `get_or_build_video_stream` 对 ≤150MB 非 MP4 预转 MP4 缓存 | 中：>150MB 直接 fallback，**大文件每次现转** |
| 扫片 / 刮削 | `cinema/scanner.py` 563 行，扫描走后台线程 | 中：网络刮削依赖外部站点 |
| 下载竞赛 | `routes_downloads.py` 的 monitor 每 12s 一轮 | 低 |
| 追番轮询 | 默认 30 分钟，后台 60s 检查 | 低 |
| 巨型组件 | `MovieDetailPage.vue` 1839 行、`ProVideoPlayer.vue` 1352 行、`MovieActorPage.vue` 1253 行 | 中：影响首屏渲染，不是播放卡顿主因 |

## 五、修复建议（按优先级）

### P0 — 启用硬件加速（已上线生效）

`packages/media_asset/hwaccel.py` 已实现：按 `auto → VAAPI → QSV → libx264` 顺序，
用真实 H.264 样本做一次完整「解码 + scale + 编码」探测（成功缓存 15 分钟、失败只缓存 60 秒），
探测失败自动回退软件，视频直通（`copy`）路径不会被塞硬件解码参数。
HLS 缓存若硬件编码中途失败，也会清掉分片改用 libx264 重试一次。

**8810 以 root 运行**，本来就对 `root:render` 的 `/dev/dri/renderD128` 有权限，
所以部署后即生效：实测 HLS 构建与实时转码命令都带 `-vaapi_device` + `h264_vaapi`，单路约 101% CPU（软编码约 254%）。
不需要 `usermod -aG render b1ue`——用 `b1ue` 交互登录跑 `vainfo` 看不到设备是正常的，服务进程不是这个用户。

可用环境变量微调：`SPATIAL_ALBUM_HWACCEL=auto|vaapi|qsv|off`、`SPATIAL_ALBUM_HWACCEL_DEVICE=/dev/dri/renderD128`。
> ⚠️ QSV 还依赖 oneVPL 运行时；代码会先探测再决定，探测不通过仍走软件，不会让播放挂掉。

### P0 — 修 seek 重建连接

两种思路：
1. **短期**：转码/remux 模式下拖动进度条时，先在当前 `<video>` 上做本地快进（如果缓冲覆盖），或在松手后一次性发请求，并加 loading 遮罩，避免多次重建。
2. **彻底**：把转码结果**落盘缓存**（像 ≤150MB 的小视频那样），后续 seek 走 Range；或引入 HLS 分片（`-f hls -hls_segment_type fmp4`），让浏览器按片请求而非整流重推。

### P1 — 改进自动解码检测

- 不再只信 `canPlayType`；播放后检测 `videoWidth === 0` + `readyState >= 1` 时立即降级（代码里已有一处，但触发太晚）
- 对 HEVC 10bit + MKV，优先尝试「视频直通 + hvc1 标记 + AAC 音频」，失败再全转码，减少不必要的 H.264 重编码
- 给用户一个持久化的「解码偏好」设置（自动 / 直通优先 / 兼容优先），记住选择而不是每次手动点

### P2 — 外部播放器兜底

播放器里已有 PotPlayer / IINA / MPV / Infuse 入口和直链复制。对 4K 原盘 / 杜比视界这类浏览器搞不定的片，引导用外部播放器是成本最低的路径。

## 六、复测清单

改完后按下面几条验：

- [x] 线上实时转码与 HLS 构建均带 `-vaapi_device` + `h264_vaapi`，单路约 101% CPU（软编同片 254%）
- [x] 转码缓存生成一次后，二次播放不再起 ffmpeg
- [x] HLS 模式拖动进度条走分片，不重建 video src
- [x] 解码偏好持久化，不再每部片手动选
- [x] 直连模式的 206 Range 不受影响

## 七、整改实现（已落地）

### 1. 落盘 HLS 缓存（`packages/media_asset/hls_cache.py`）

- 两个 profile：**passthrough**（`-c:v copy` + AAC，实测 25× 实时）/ **transcode**（720p H.264 + AAC，实测 4× 实时）。
  降到 720p 是关键——原分辨率 1080p 10bit 重编码只有 0.29×，一部番要 80 分钟；720p 后全片约 6 分钟。
- 缓存 key = `sha1(路径 + mtime_ns + size + audio_index + profile + 源编码 + 分辨率)`，源文件变了自动失效。
- 后台线程转码，per-key 去重 + 全局并发上限 2，防止批量点播打满 4 核 CPU。
- 状态机 `building → ready / failed` 落盘到 `status.json`；manifest 含 `EXT-X-ENDLIST` 且分片都非空才算 ready。
- LRU 清理：`prune_hls_cache()` 按 `hls_cache_max_bytes` 限额删最旧缓存，保留最近 4 个，每 5 分钟最多跑一次。
- `-g 60 -keyint_min 60 -sc_threshold 0` 强制 8 秒均匀分片，seek 粒度可控。

### 2. 路由（`cinema/routes_hls.py`）

- `GET /api/v1/movies/{id}/hls/status` —— 检查/触发缓存，返回 `{key, state, ready, playlist_url}`。
- `GET /api/v1/movies/{id}/hls/{key}/{name}` —— 服务 manifest（`no-cache`）与 `.ts` 分片（Range 206 + 长缓存头）。
- key 严格校验 40 位 hex、分片名白名单，防止路径穿越；两个端点都走 `get_visible_movie` 鉴权（JAV 隐藏生效）。
- 从 `routes_media.py` 抽出独立模块，保持该文件在「只降不升」门禁内（694 → 582 行）。

### 3. 前端（`useHlsCache.ts` + `MoviePlayerPage.vue`）

- 进入 remux/transcode 模式即后台触发缓存；期间继续用原实时流转码播放（首播不等），就绪后 src 切到 HLS manifest。
- HLS 模式 `stream-type=hls`、`remux-mode=false` —— seek 走 hls.js 原生分片请求，**不再改 `remuxStartSec` 重建 src**。
- 切换瞬间记住播放进度（`hlsResumeSec`），通过 `initial-time` 续播，不回退到片头。
- 新增持久化「解码偏好」：自动 / 直通优先 / 兼容优先，存 `localStorage`，自动应用到后续视频；
  Safari 等能硬解 HEVC 的设备选「直通优先」即可不触发服务端重编码。
- 播放信息卡片显示当前模式与缓存进度提示。

### 4. 验证

- `pytest`：257 passed（HLS 缓存 8 条 + 路由契约 6 条 + 硬解探测 4 条 + 扫描守卫 1 条 + 门禁相关；另修掉历史零字节 xfail，见 `docs/13`）。
- 前端 `vue-tsc -b && vite build` 通过；文件体积门禁与模块边界门禁均通过。
- NAS 实测（30s 样本）：直通 HLS 1.21s、转码 HLS 7.36s，分片 `EXT-X-TARGETDURATION` 8s、分片可 ffprobe 解析。
- **线上 1.8.3 实测**（movie 41《赛博朋克：边缘行者》HEVC-10bit，24 分钟）：
  - passthrough：45.31s 完成，落盘 612 MB；manifest `EXT-X-TARGETDURATION:15`，分片 Range 请求返回 206 ✅
  - transcode：261.14s（约 4.3 分钟）完成，落盘 233 MB；`EXT-X-TARGETDURATION:8` 均匀分片 ✅
  - 二次命中 status 调用 0.18s 瞬时返回 `ready` 且 elapsed 保留——**确认不再起 ffmpeg** ✅
  - 直连 `?index=0` 仍返回 206 Range，未受新路由影响 ✅
  - 按默认 8 GB 上限，约可缓存 13 部直通片或 34 部转码片，LRU 自动淘汰最旧的（保留最近 4 个）

### 5. 预热（首播前不重建）

- 入口：打开影片详情或点击分集/直接播放时，`useHlsPrewarm.ts` 用与播放器**相同的降级规则**选出 profile
  （自动 / 直通优先 / 兼容优先 + 设备能否硬解 HEVC10），1 秒防抖后调用 `/hls/status` 提前建缓存。
- 去重：`INFLIGHT` / `WARMED` 阻止详情页与播放器重复请求；后端 `ensure_hls_cache` 的 per-key 锁再兜底，
  无论多少入口只会起一个 ffmpeg；`force` 始终为 `false`，预热命中的缓存不会被首播重建。
- 首播：播放器进入转换模式时**立即**（取消原 1.2s 延迟）查状态；预热已 ready 就直接把 `src` 切到 m3u8，
  不走实时 remux/转码，拖动进度条从第一帧起就是原生分片 seek。
- 防浪费：只对需要 remux/转码的片预热（10bit HEVC / DV / 特殊编码 / 多声道音轨 / MKV+HEVC），
  H.264+AAC 直连片不建缓存；未下完的占位文件跳过；失败状态不写入 `WARMED`，下次进入可重试。

### 6. 硬件加速（已在线上生效）

- `packages/media_asset/hwaccel.py`：探测顺序 `VAAPI → QSV → libx264`，用生成的 320×180 H.264 样本跑完整
  「解码 + scale + 编码」命令；**成功结果缓存 15 分钟，失败只缓存 60 秒**。
  失败短缓存是必须的：一个瞬时的探测失败（设备忙、VAAPI 冷启动、那一刻 CPU 满载）若按 15 分钟缓存，
  会让整个进程的转码长时间退化成 libx264 —— 线上真实出现过「HLS 构建走 VAAPI、同一进程的实时流却走软编码」。
- HLS 缓存：`profile=transcode` 使用探测到的 HW 编码器；硬件中途失败会清分片并用 libx264 重试一次，
  状态里多一个 `hwaccel` 字段（`hardware` / `software` / `software-fallback`）。`passthrough` 不加硬件解码参数。
- 实时转码流：`_build_remux_cmd` 的 `transcode_video=True` 走同一套参数；0 字节且报硬件错误时回退软件流，
  已发出数据则不重启，避免打断浏览器缓冲。
- **踩过的坑（根因，v1.8.10 修）**：`decode_args()` 返回的 `-vaapi_device/-hwaccel/-hwaccel_output_format`
  是**输入侧**选项，必须放在 `-i` **之前**。v1.8.9 之前这段被拼在 `-map` 之后，ffmpeg 直接报
  `Option hwaccel cannot be applied to output url pipe:1 ... Move this option before the file it belongs to.`
  然后 0 字节 → 静默回落 libx264。表现极具误导性：HLS 构建（顺序正确）走 VAAPI，同一进程的实时流却烧 325% CPU，
  探测本身完全正常。把 `decode_args` 移到 `-i` 之前后，同一部片实时转码 **325% → 88%**，
  4 路并发实时转码总 CPU 约 165%（load 1.13），软编码时代单路就 325%。
  教训：任何「输入侧参数」拼接都要有断言钉住它出现在 `-i` 之前（`tests/test_hwaccel.py` 已加）。
- `media_asset.*` 的日志现在与 `spatial_album.*` 共用同一个 `info.log` handler（`configure_logging` 同时装配两个
  命名空间），此前只靠 Python 兜底输出，**没有 logger 前缀**，上面的 0 字节警告混在访问日志里很难发现。
- **子进程回收**：`_pump_ffmpeg_remux` 现在对**已自行退出**的 ffmpeg 也调用 `wait()`。此前只在 `poll() is None`
  时才 wait，客户端断开一次就留一个 `<defunct>`（实测 4 路测试后残留 4 个），长期会耗光 pid 表。
- 开关：`SPATIAL_ALBUM_HWACCEL=auto|vaapi|qsv|off`、`SPATIAL_ALBUM_HWACCEL_DEVICE=...`。
- **线上已生效**：8810 以 `root` 运行（`ps -eo user -p <pid>` 可证），对 `root:render` 的
  `/dev/dri/renderD128` 有读写权限，HLS 构建与实时转码命令都含 `-vaapi_device ... -hwaccel ... -i ... -c:v h264_vaapi`
  （注意顺序），单路实时转码约 88% CPU（软编码同片约 325%）。**不需要** `usermod -aG render b1ue`——那只影响交互 shell，
  服务进程从来不是 `b1ue`。用 `b1ue` 登录手工跑 `vainfo` 看不到设备属于正常现象。

### 7. 播放器内分屏（多画面）

分屏是播放器的一个**视图状态**，不是独立页面。原先的 `/wall` 路由、侧边栏「多屏播放」、移动端「多屏」
按钮以及 `VideoWallView / WallFullscreenHud / WallEpPicker / WallSplitter / useWallReorder` 已全部下线——
同一个播放器、同一个播放列表，拖一行就多一格。

- **入口**：播放页右侧「播放列表」→ 按住任意一行拖到画面松手即分屏。载荷只带 `mediaId + epIdx`
  （`useSplitDrag.ts` 的 `application/x-sa-split`），落地后再拉一次详情，不把整棵 `videos` 塞进 dataTransfer。
  本片剧集、待播清单、历史播放都可拖；触屏没有 HTML5 拖拽，用画面右上角「+ 分屏」打开挑选抽屉。
  行内缩略图必须 `draggable="false"`，否则从海报按下会变成「拖图片」，`dataTransfer` 里根本没有我们的类型；
  `isSplitDrag()` 还要认 `text/plain` 标记——Firefox 在 `dragover` 阶段不暴露自定义 MIME，只看自定义类型
  会导致 `preventDefault` 不执行、drop 直接被拒。
  片卡悬停的 `⊞` 仍然走 `addMovieToWall()`，语义变成「先放进分屏队列，进播放器即可见」。
- **落点决定添加还是替换**（`useSplitDrop.ts`）：拖到某一副格上 = **替换这一格的片**（格位不变、播放器重建）；
  拖到主画面（或按住 `Shift`） = **新增一格**。判定用指针在宿主内的归一化坐标去命中 `flatten()` 出的矩形，
  不依赖子元素冒泡，格子上浮层提示「⇄ 替换这一格 / ＋ 新增一格」，Shift 提示会反过来写。
  替换复用同一 `slotId` 以保住树里的位置，同时把 `rev + 1`——`WallPanePlayer` 以 `rev` 作 key，
  换片必须重挂：旧的 `<video>`、HLS 挂载和转码占位都不该被新片继承。换片后宽高比回到 16:9 等 mediainfo 回填。
- **每格是同一个播放器，没有主格特权**：副格不再是精简版 `VideoWallTile`，而是 `WallPanePlayer`
  ——它只负责「片源从哪来」（mediainfo / HLS 缓存 / 实时转码许可 / 进度上报），把播放交给同一个
  `ProVideoPlayer`。所以字幕轨、音轨、倍速、截图、画中画、旋转镜像、右键菜单、设置面板在**每一格**都有，
  只有一份实现。页面级按钮（上一集/下一集/待播/剧场）用 `page-actions="false"` 关掉，副格不显示无效入口。
  `PlayerSplitHost.vue` 用绝对定位 + `slotId` 作 key 渲染，拖动分隔线只改矩形，组件不重建、播放不断；
  单格时退回普通文档流，否则绝对定位的格子没有固有高度、播放器会塌成 0。
- **布局是一棵分割树**（`useWallLayout.ts`），不是固定网格：叶子是画面，`split` 节点带方向与比例、可任意嵌套，
  「左一 + 右三竖」「上大 + 下三横」都是某棵树。关掉一格由兄弟节点顶替父节点（VS Code 的规则）。
- **自动填充按宽高比算**：`scoreLayout()` 用每格真实分辨率（mediainfo 的 `width/height`，由 tile 回填）
  算 contain 后的有效面积占比，再乘格面积求和；`layoutFor('auto')` 生成 5 种候选
  （平衡网格 / 主格+竖排 / 主格+横排 / 全横排 / 全竖排）取总分最高的。
  实测：**4 个 16:9 → 田字，fill 1.000**（零黑边）；3 个竖屏片 → 3 竖排 0.949；
  2 个 2.39:1 宽片 → 上下排（0.67；左右排只有 0.37）。
- **预设覆盖自动**：工具栏下拉可选「等分网格 / 左大·右侧竖排 / 上大·下方横排 / 横向并排 / 纵向堆叠」，
  主格固定 62%（`HERO_RATIO`），选完即锁定；手动拖过分隔线也算锁定（`manual`）。
  锁定后新增格子只分割**当前焦点格**，不重排整墙；点「⛶ 填充」回到自动。
- **分隔线**：`flatten()` 把树拍平成矩形 + 分隔条，条宽 10px、命中区覆盖边界，拖动按所在区域换算比例，
  并限制每格不小于 110px（`MIN_PANE_PX`），拖不出塌陷格；双击分隔线 = 重新自动填充。
- **键盘跟随焦点**：每个 `ProVideoPlayer`（包括副格）都在 `window` 的 capture 阶段监听快捷键，
  所以只有焦点格拿到 `keyboard-muted=false`，其余全部置 true，否则空格会同时暂停多格、方向键会同时 seek。
  数字键 1 = 主格、2..n = 副格，由宿主统一处理。
- **双击 = 独占，整墙全屏另有一条命令**：双击**任意一格**（含第 1 格）都让该格铺满播放区，
  其余格 `v-show` 隐藏但**保持挂载与播放**，`Esc` 或工具栏「▣ 还原」恢复——所有格行为一致，
  不会出现「第 1 格双击是全墙、别的格双击是自己」的割裂。整墙浏览器全屏由工具栏「⛶ 全屏」触发，
  各格控制条的全屏按钮与 `F` 键都指向同一个元素 `#player-split-stage`，所以按钮语义也一致。
  `.psh-root:fullscreen` 显式 `100vw/100vh`，否则 `.is-split` 的 `min(68vh,54vw)` 会让全屏变成屏幕中间一条。
- **一键全部播放/暂停**：工具栏「⏸ 全部暂停」一次作用于所有格（主格 + 副格），再点变「▶ 全部播放」。
  每格由 `usePaneControl()` 注册自己的 `play/pause/paused`；主格在 `primary` slot 里，通过
  `PlayerSplitHost` provide 的 `SPLIT_PANE_BUS` 注册（页面不需要知道 slot id），非分屏时注入为空、完全惰性。
  **副格必须把自己的 `slot.id` 作为 `pane-id` 传给播放器**，否则它会落到主格那条总线上、把主格的注册覆盖掉，
  表现为「全墙开关只暂停最后一格」——这是副格重构成 `WallPanePlayer` 时最容易漏的一根线。
  文案由 `allPaused` 推导——所有格都暂停才提示「播放」，所以单独点某一格也会同步按钮状态。
  **快捷键 `Shift+Space`** 同一动作（含单画面）：`ProVideoPlayer` 在 capture 阶段直接 `return` 让位，
  否则空格会先切换当前格再全墙切换。
- **声音各格独立**：不设音频焦点，每格自己管静音/音量，可以同时出声（对着两版同一场戏比对时就是这么用）。
  `ProVideoPlayer` 里 `effMuted = silent || muted`，而 `silent` 只有一种来源——**独占时被隐藏的格**
  （看不到却还在播，出声是纯粹的困惑）。所以点击、换焦点、拖入新格都不会改动任何一格的声音状态。
  每格在 `usePaneControl` 注册 `muted`，宿主用 `audibleIds` 统计「当前有几格在响」，工具栏显示「🔊 n」
  （全静音时显示 🔇），角标对在响的格变绿。独占不写回 `muted`，退出独占后各格恢复各自的选择。
- **每一格都续播**：副格不再是「从 0 开始」。`WallPanePlayer` 挂载时用 `episode_progress[episodePath]`
  取该集上次位置（单片走 `watch.position_sec`），在 `metaLoaded` 置真、也就是播放器 mount 之前写进
  `resumeSec`——`initial-time` 只在 mount 时读一次。这里有个坑：`useHlsCache.onReady` 过去无条件写
  `resumeSec = curSec - 1`，在一格刚加进来、还没播时会把历史位置抹成 0，所以它只在 `curSec > 1` 时覆盖。
- **第一格也能关**：主格右侧有 `✕`（只在分屏时出现，独占时不显示）。主格承载的是页面本身，所以关掉它
  必须让位：页面切到某个副格的影片并直接播放（`useCinemaPlayback.promotePane`），那个副格随即移出。
  挑选接管者时会跳过与主格同片同集的格——切过去等于没切；若所有副格都是同一部片，则只移除该格、页面不动。
- **拖角标换位**：每格的数字角标就是拖拽手柄（左上的 `⠿ n`），拖到另一格松手 = 两格互换位置
  （`swapLeaves`，片子和播放器都跟着 slot 走，两边都不重载）。这条用 pointer 事件实现而不是 HTML5 拖拽：
  手柄压在 `<video>` 上，某些内嵌/无头渲染器根本不会启动原生 drag，手势会静默退化成「点击视频」。
  移动超过 6px 才算拖拽，落点提示「⇄ 交换到这一格」，交换后 `manual = true`——换位是一次显式的布局编辑，
  下一次宽高比回填不该把它冲掉。
- **格数不限**：`MAX_LIVE_TRANSCODES = 4` 只限制**实时转码并发**，第 5 格起等 HLS 缓存就绪后自动接上。
  硬编实测 4 路实时转码总 CPU 166%、load 1.11（4 核）。
- **进度条不常显，单画面也一样**：`floatingControls` 对电影页恒为真（`SPLIT_CHROME` 由宿主恒 provide），
  控制条是浮层，静止 1.5s 后淡出**包括暂停状态**；鼠标一动就回来，暂停时中央留 `▶` 提示。
  单画面与分屏因此是同一套观感，也不再有「单画面 564px、分屏 505px」的高度跳变。
  其他页面（相册查看器等）不经过宿主，仍保持 docked 常显。
- 缓存仍由后端 `Semaphore(2)` 串行构建，per-key 去重，多格命中同一 key 只起一个 ffmpeg。
- **播放列表里能看到分屏**：侧栏顶部「分屏中 · n」分组列出每一格（行号与画面角标一致，
  第 1 格是 1），点击聚焦、双击独占、`✕` 移出，行本身仍可拖到画面做替换。
- 持久化：`spatial_album_player_split_v2` 存 `{ slots, tree, preset, manual }`，刷新后分屏与比例都在；
  主格固定 `main`，所以换片不会丢布局。独占状态**不持久化**，避免刷新后莫名其妙少了三格。

### 8. 仍未做

- 首播窗口内如果预热尚未完成，仍会先走实时流转码（约 6 分钟窗口），就绪后自动切 HLS。
- 多格同时出声是浏览器层面的线性叠加，没有混音总线：没有自动增益/削波保护，各路默认都是 100%，
  同时响时的实际响度要用户自己调。要做真正的混音台得走 WebAudio `GainNode`，是另一个量级的工程。
- 分屏只支持本地库影片：在线播放的 `movie_id <= 0`，副格拿不到 mediainfo 与 HLS 缓存，故直接提示不支持。

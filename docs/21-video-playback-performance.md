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
| 硬件加速为何没生效 | `/dev/dri/renderD128` 属 `root:render`（gid 105），服务账号 `b1ue` 不在 render 组 → ffmpeg `Failed to create a VAAPI device` | `id b1ue` 无 105 组；`vainfo` 打不开设备 |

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

### P0 — 启用硬件加速（收益最大）

把 `b1ue` 加入 `render` 组（gid 105），让 ffmpeg 能打开 `/dev/dri/renderD128`：

```bash
# 需 root，改完重新登录生效
usermod -aG render b1ue
```

然后在 `_build_remux_cmd` 里优先用 QSV/VAAPI：
- 解码：`-hwaccel vaapi -hwaccel_device /dev/dri/renderD128 -hwaccel_output_format vaapi`
- 编码：`-c:v h264_vaapi`（或 QSV 路径）
- 失败时回退现有 `libx264`

> ⚠️ HD 630 支持 HEVC 10bit 硬解与 H.264 硬编，但 QSV 初始化还依赖 oneVPL 运行时；改权限后**必须实测**确认可用再合入，不要直接假定成功。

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

- [ ] `ffmpeg -hwaccel vaapi ... -c:v h264_vaapi` 在 NAS 上 10s 片段 < 2s（硬解，本次未做）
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

- `pytest`：248 passed / 1 xfailed（新增 HLS 缓存 6 条 + 路由契约 5 条 + 门禁相关）。
- 前端 `vue-tsc -b && vite build` 通过；文件体积门禁与模块边界门禁均通过。
- NAS 实测（30s 样本）：直通 HLS 1.21s、转码 HLS 7.36s，分片 `EXT-X-TARGETDURATION` 8s、分片可 ffprobe 解析。
- **线上 1.8.3 实测**（movie 41《赛博朋克：边缘行者》HEVC-10bit，24 分钟）：
  - passthrough：45.31s 完成，落盘 612 MB；manifest `EXT-X-TARGETDURATION:15`，分片 Range 请求返回 206 ✅
  - transcode：261.14s（约 4.3 分钟）完成，落盘 233 MB；`EXT-X-TARGETDURATION:8` 均匀分片 ✅
  - 二次命中 status 调用 0.18s 瞬时返回 `ready` 且 elapsed 保留——**确认不再起 ffmpeg** ✅
  - 直连 `?index=0` 仍返回 206 Range，未受新路由影响 ✅
  - 按默认 8 GB 上限，约可缓存 13 部直通片或 34 部转码片，LRU 自动淘汰最旧的（保留最近 4 个）

### 5. 仍未做

- 硬件加速：把 `b1ue` 加入 `render` 组（gid 105）启用 QSV/VAAPI，可进一步降低 ③ 的 CPU 与首片等待；需 root 实测。
- 首播体验：缓存 ready 前 seek 仍重建（约 6 分钟窗口），之后全程走 HLS。真要首播也无感，需预转码策略（点片前预热）。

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
| 硬件加速为何没生效 | `/dev/dri/renderD128` 属 `root:render`（gid 105），服务账号 `b1ue` 不在 render 组 → ffmpeg `Failed to create a VAAPI device`；代码已加入运行时探测+软件兜底，授权后自动启用 | `id b1ue` 无 105 组；`vainfo` 打不开设备 |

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

### P0 — 启用硬件加速（代码已就绪，差一次 NAS 授权）

`packages/media_asset/hwaccel.py` 已实现：按 `auto → VAAPI → QSV → libx264` 顺序，
用真实 H.264 样本做一次完整「解码 + scale + 编码」探测（结果缓存 15 分钟），
探测失败自动回退软件，视频直通（`copy`）路径不会被塞硬件解码参数。
HLS 缓存若硬件编码中途失败，也会清掉分片改用 libx264 重试一次。

要真正启用，仍需把 `b1ue` 加入 `render` 组（gid 105）。`b1ue` 的 `sudo` 需要密码，
所以脚本不能自动完成；请在 NAS 上以 root 执行一次，然后重启 8810 让进程拿到新组：

```bash
sudo usermod -aG render b1ue
id b1ue                         # 应能看到 render(105)
sudo appcenter-cli stop spatial_album && sudo appcenter-cli start spatial_album
```

可用环境变量微调：`SPATIAL_ALBUM_HWACCEL=auto|vaapi|qsv|off`、`SPATIAL_ALBUM_HWACCEL_DEVICE=/dev/dri/renderD128`。
> ⚠️ QSV 还依赖 oneVPL 运行时；代码会先探测再决定，授权后若探测失败仍走软件，不会让播放挂掉。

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

- [ ] NAS 执行 `usermod -aG render b1ue` 并重启 8810 后，`h264_vaapi` 10s 片段 < 2s（代码已就绪，待 root 授权实测）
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

### 6. 硬件加速（已实现，等 NAS 授权）

- `packages/media_asset/hwaccel.py`：探测顺序 `VAAPI → QSV → libx264`，用生成的 320×180 H.264 样本跑完整
  「解码 + scale + 编码」命令，结果缓存 15 分钟；`/dev/dri/renderD128` 不可读写时直接判为软件，不会盲试。
- HLS 缓存：`profile=transcode` 使用探测到的 HW 编码器；硬件中途失败会清分片并用 libx264 重试一次，
  状态里多一个 `hwaccel` 字段（`hardware` / `software` / `software-fallback`）。`passthrough` 不加硬件解码参数。
- 实时转码流：`_build_remux_cmd` 的 `transcode_video=True` 走同一套参数；0 字节且报硬件错误时回退软件流，
  已发出数据则不重启，避免打断浏览器缓冲。
- 开关：`SPATIAL_ALBUM_HWACCEL=auto|vaapi|qsv|off`、`SPATIAL_ALBUM_HWACCEL_DEVICE=...`。
- **当前 NAS 仍是软件路径**：`b1ue` 不在 `render` 组，探测必然失败并安全回退；按上面 P0 的 root 命令授权并重启 8810 后自动生效。

### 7. 仍未做

- NAS 上执行 `sudo usermod -aG render b1ue` 并重启 8810，实测 HD 630 的 VAAPI/QSV 是否真能跑通。
- 首播窗口内如果预热尚未完成，仍会先走实时流转码（约 6 分钟窗口），就绪后自动切 HLS。

# 媒体库目录规范与整理记录

影视墙对目录结构的依赖只有一句话：**目录就是条目身份，同时也是元数据（nfo / 海报）的命名空间**。
一旦一个目录里塞进多部影片，`poster.jpg`、`movie.nfo` 这些单数语义的文件就必然互相覆盖，
扫描器只能靠启发式猜"这是一部还是多部"，猜错的方向有两个：花絮被当成影片，或两部片被并成一张卡。

## 1. 规范

| 场景 | 形态 | 说明 |
|---|---|---|
| 电影 | `库根/分类/片名 (年份)/`<br>`片名 (年份).mkv` + `movie.nfo` + `poster.jpg` + `fanart.jpg` | 一影一夹。`(年份)` 是识别置信度的关键 |
| 电影多版本 | 同夹，文件名加后缀：`片名 (年份) - 1080p.mkv`、`- 导演剪辑版.mkv` | 唯一合法的"电影一夹多视频" |
| 剧集 / 番剧 | `剧名 (年份)/tvshow.nfo`<br>`Season 01/剧名 - S01E01 - 集名.mkv` | 季用 `season.nfo`；`Specials`/`SPs` 走第 0 季 |
| 合集 / 系列 | **不用目录表达** | 靠 nfo 的 `<set>`、TMDB collection、`collection_name`。前端已有「📚 按系列合集分组」 |
| 花絮 / 样片 | 片夹内的 `Extras/`、`Featurettes/`、`Sample/` | 扫描器忽略，不进墙 |

反例（已清理）：`电影/变形金刚/` 放 8 部片、`电影/漫威/钢铁侠/Iron.Man.2008-TERMiNAL/` 保留发布组目录。
前者让刮削把 2/3/5 部的标题全部写成「变形金刚」；后者让 `Sample/Sample.mkv` 变成一张影片卡片。

## 2. 扫描器如何判定

- `os.walk` 跳过 `IGNORED_DIRS`（含 `Extras`/`Featurettes`/`Sample`/`Trailers`/`Bonus`/`BDMV`/`Subs`）与 `.` 开头的目录。
- 有 `tvshow.nfo` 或存在季目录 → 剧集，整夹折叠成一张卡，季内视频按 `SxxExx` 分集。
- 否则若视频直接位于库根、分类夹、或"看起来是容器"的目录 → 逐文件成卡（`folder_path` = 视频路径）。
  容器判定：目录下还有子目录且子目录含视频；或目录名命中 `_CONTAINER_DIR_NAMES`；
  或同目录 ≥2 个视频且都不带集号/分碟号（`S01E01`、`CD1`、`part 1`、`上/下`）。
- 否则整夹成一部电影，nfo 优先 `movie.nfo`，其次 `<视频名>.nfo`。
- 重扫时 `folder_path` 不在本次扫描结果里的行会被 `DELETE`，并级联删除 `watch_history`。

**推论**：搬家必须同时改 DB，否则进度/看完/收藏会跟着旧行一起消失。第 3 节的迁移就是这么做的。

## 3. 2026-12-13 迁移记录

范围：`/vol00/ST1000NM0033-9ZM173/电影`（电影库）。26 个视频、63 个附属文件迁入 26 个新夹，
另外隔离了 1 个重复片、9 个错误 nfo、若干目录级 `movie.nfo`/`poster.jpg`。

| 原目录 | 处理 |
|---|---|
| `变形金刚/`（8 部） | 拆成 8 夹；`变形金刚2 (2009).mp4` 与 `变形金刚2.mp4` 同片同长（9025s）、码率更低 → 隔离 |
| `碟中谍/`（7 部） | 拆成 7 夹；`碟中谍4.nfo` 写的是 1996 版 → 隔离后按目录名回落 |
| `谍影重重/`（5 部） | 拆成 5 夹，nfo 全部正确，直接保留 |
| `指环王/`（`zhw1..3`） | 按片长确认是加长版 228/235/263 分钟 → 护戒使者(2001) / 双塔奇兵(2002) / 王者无敌(2003) |
| `漫威/钢铁侠/Iron.Man.*/` | 三个发布组目录规范为 `钢铁侠 (2008/2010/2013)`，`Sample/`、`RARBG.txt` 隔离 |
| `Hotel Rwanda (2004)/Featurettes/` | 改名 `Extras/`，配合忽略规则后不再成卡 |

标题/年份用片长与 nfo 交叉校验（例如 `h (2018).mp4` 6833s = 114min → 大黄蜂）。

DB 侧对 26 行执行了原地 `UPDATE`（`folder_path`、`primary_video_path`、`video_files_json`、
`nfo_path`、`poster_path`、`fanart_path`）并同步 `watch_history.video_path`，
所以 `movie_id`、进度、收藏、评分都保留（实测 碟中谍2 170s、钢铁侠 55s 未丢）。

备份与隔离物在 `库根/.migrate_backup/20261213/`（点开头，扫描器不进入）：
`album_app.db.bak`、`manifest.json`（逐条 from/to）、`quarantine/`、`duplicates/`。

结果：244 → 238 张卡；电影库重名卡 0 组；`Sample` / `Featurettes` / `zhw*` 卡片全部消失。

## 4. 已知遗留与 2026-12-14 收尾记录

- **无海报的条目暂时补不了（待恢复代理）**：电影库 28 / Hitachi 23 / DM003 1 / 番剧 1 个夹里没有 `poster.jpg`。
  根因不是代码：NAS 上 mihomo 的 `媒体库` fallback 组所有节点都不可用
  （日志 `rejected username/password` 与 `i/o timeout`，逐节点 delay 测试全部失败），
  `api.themoviedb.org` / `image.tmdb.org` 的 TLS 握手被中断。
  需先恢复该代理组的节点/订阅，再在整理面板点「补刮削」即可批量回填。
  相关缺陷已修：`_write_movie_sidecars` 原本"先删旧图再下载"，下载失败会永久丢图；
  现在统一走 `cinema/art_sync.py::sync_art`：先攥住现有图片，下载失败时回填（`scraper_and_subs.py`）。
- **已收尾（2026-12-14，备份与隔离位于各盘 `.migrate_backup/20261214/`）**：
  - `异国日记`：保留 MP4 简日硬字版（`id=35`，13 集，2.17 GB，直连免转码），MKV 版已安全隔离；
  - `向山进发 / Yama no Susume`：原两套目录各缺几季导致 5 张卡，现已合并为 1 张标准多季卡 `向山进发 (2013)/Season 01~04 + Specials`（`id=15086`，72 集），残缺 S2 与重复 OVA 已隔离；
  - 3 处错误 NFO：`少数派报告`（原误写围棋少年）、`超能陆战队`（原误写巨神战击队）、`The Machinist (2004)`（原误写 snap, crack, pop…）已备份旧 NFO/错图并重写准确 NFO 重扫；
  - `网剧/` 独立迁出：电影库 `mov_cinema` 根路径收窄至 `/vol00/ST1000NM0033-9ZM173/电影`（盘根 4 部散片迁入并同步 DB 路径，保留观看进度；残留 `.aria2` 已隔离），`/vol00/ST1000NM0033-9ZM173/网剧` 已独立注册为 `剧集库 (mov_series, category=series)`。

## 5. JAV 库：统一为 `<片商>/<番号>/`

两块 JAV 盘都采用同一形态，与「一影一夹」规范其实是一回事，只是把"片名"换成"番号"：

```
<库根>/<片商>/<番号>/<番号>.mp4       多段：<番号>-A.mp4 / <番号>-B.mp4
                       <番号>.nfo + movie.nfo
                       poster.jpg + fanart.jpg
```

**为什么用 `<片商>/<番号>/` 而不是按片名/年份**：JAV 的稳定身份就是番号，
目录名可离线解析、无需联网识别；片商前缀天然把上千个番号分成几十个小目录，
避免单目录几万项；`movie.nfo` 与 `poster.jpg` 这类单数文件在同一夹里只有一套。
这也与 `organize_jav_movie` 的产物、TMDB/JAV 刮削器的写入目标一致。合集/版本仍不靠目录表达：
`OFJE-590-A/B`、`SNOS-197 - 60FPS FHD CH.mp4` / `SNOS-197 - U.mp4` 都是同夹多版本，
扫描器对 `category=jav` 不做「≥2 视频就逐文件成卡」的容器判定，所以它们仍是一张卡。

`ST1000DM003-1CH162`（原 44 部）已按此规范对齐，并做了**盘库一致性校验**
（`db_rows=43 / disk_codes=43 / 无丢失路径`）：

| 偏差 | 处理 |
|---|---|
| 根层散落番号夹、发布组前缀 | 归入 `<片商>/<番号>/`，剥掉 `hhd800.com@` 等前缀 |
| 3 个广告/引流视频、`.apk`/`.rar` | 隔离到 `/vol1/@appdata/spatial_album/library_quarantine/20261213/`（104MB） |
| 23 个 `hhd800.com@` 孤儿附属（视频已不在） | 同上，隔离 |
| 番号夹缺 `<番号>.nfo` / 双海报 | 补齐为 `<番号>.nfo` + `movie.nfo` + `poster.jpg` + `fanart.jpg` |
| `MIDA-840` 两块盘各一份（同大小 7.84GB、同时长 9834.6s） | 保留 Hitachi 版（附属更全），DM003 版隔离；把 DM003 卡上更新的进度 8571s 合并到保留卡 |

数据库侧用「移文件 + 同事务原地 UPDATE 路径」保证进度/收藏不丢。隔离物在各盘
`.migrate_backup/20261214/` 与应用数据目录 `library_quarantine/20261213/`（点开头/应用目录，扫描器不进）。

结果：电影库 101 → 100 卡、DM003 44 → 43 卡、全库 238 → 236 卡；`乡愁` 与
`Nostalghia 1983DTS 10017` 确认同片（12.59GB，两个独立 inode）后保留前者并写入正确 nfo
（1983 / 塔可夫斯基 / 125min）。

## 6. 自动整理：现在是有的（收件箱 + 轮询）

之前是缺的：`refresh_feiniu()` / `organize_and_scrape()` 只调 `movie_store.rescan`
（只扫描，不搬文件、不改名、不刮削），下载完成没有回调钩子，唯一的 `cron_organize` 是 HTTP 接口且无 crontab。

现在后端新增 `spatial_album/library/` 域，把流程拆成可单步执行的六段：
`audit`（只读审计）→ `plan`（只读生成动作）→ `apply`（写入 + 同事务改 DB 路径）→
`verify`（盘库一致性）→ `scrape`（补 nfo/海报）→ `inbox`（增量自动整理）。
前端在 Media Hub 的「目录整理」面板可操作；配置在 `/api/v1/library/config`，
对应 `library_organize.json`，计划落盘在 `library_plans/`。

**铁律**：`reconcile`（存量修正）永远手动点；只有 `inbox`（新落地文件）允许自动轮询。
已合规的目录只允许新增，不改名、不移动既有文件。

### 自动链路

1. 收件箱：`/vol1/1000/tools/media-organizer/downloads`（平台下载/手动上传）、
   `/vol1/1000/bt`（qBittorrent 默认落点）；`interval_seconds=300`。
2. 先判「传完」：控制后缀（`.aria2`/`.!qB`/`.part`…）、同目录控制文件、
   静置 180s、进程占用（`lsof`）四条证据，任一命中就 `hold` 不动。
3. 番号（离线、确定性）：`parse_jav` 解析 → 剥前缀 → `<片商>/<番号>/<番号>.mp4` →
   查 `jav_code_index` 防止同番号重复入库 → 移动 → 重扫入库。
   目标库 `default_jav_library_id = mov_fbd0a32f`（剩余空间更大）。
4. 电影：解析发布名 → 复用影视墙的候选搜索与打分 → **≥72 分**才建 `片名 (年份)/`、
   改名 `片名 (年份).mkv`、写 `movie.nfo`+海报（识别结果直接落盘）→ 全库重扫。
   分数不够就 `hold`，文件留在收件箱，面板里能看到原因；绝不靠目录名猜。
5. 剧集/番剧（`series_planner.py`）：解析 `SxxExx` / `第XX集` / `EPxx` 及字幕组 `[Sub] Title - 05` 命名；
   **优先离线匹配库内已有剧集/番剧目录**（`existing_series_index`，不依赖 TMDB），直接追加到 `<已有剧目录>/Season XX/<剧名> - SxxExx.ext`；
   新剧则按番剧/剧集路由至对应目标库，经 `search_fn(..., media_hint="tv")` 识别且 **≥72 分**才创建 `<剧名 (年份)>/Season XX/` 并在首集落盘 `tvshow.nfo`+海报；
   已有同季同集或识别不确定一律 `hold`，绝不覆盖、绝不瞎猜。
6. 广告/碎片（<20MB 或命中引流关键词且 <300MB）隔离到 `library_quarantine`，不进墙。
7. 每次 `apply` 写备份 manifest（`library_backup/<日期>/<plan_id>.json`），
   并在同一事务里把 `movies` / `watch_history` 的路径一起改掉。

实测（1.8.40）：投放 `hhd800.com@MIDV-777.mp4` → 计划 `move` 到
`/vol00/ST1000DM003-1CH162/MIDV/MIDV-777/MIDV-777.mp4` → 执行 + 重扫入库 → 清理测试文件后
`verify` 无残留；投放 `Oppenheimer.2023…mkv` → 因 TMDB 不可达正确落到 `hold`
「识别不确定（无候选），请人工确认或补 TMDB 代理」。后台日志
`library inbox watcher started (interval=300s)` / `library inbox tick: {'move': 0, 'hold': 0}`。

**当前限制**：电影的自动识别依赖 TMDB，而第 4 节的代理组故障会让它退化成 `hold`；
恢复代理节点后电影才会真正自动入库。番号整理完全离线，不受影响。

# 10 · 架构体检与 AI-Ready 检查报告（2026-12-06）

> 本文件是一次只读诊断的产物，未修改任何业务代码。可安全删除。
> 事实均标注 `文件:行号`；无法验证的内容标注为「假设」。
> **路径说明**：本文记录的是**重组前**的结构（`fnos-apps/`、`src/`、`viewer/`）。M7a 已把这些目录搬到 `apps/` 下（映射见 `docs/14` §1），但**本文路径按原样保留**——审计报告是当时的事实，跟着改路径等于篡改证据。行号不受影响（文件内容未变）。

---

## 一、现状摘要与范围边界

**范围**：整仓 `G:\code\backend\spatial-3d-lab`，分支 `master`，4 次提交。

**规模**（`os.walk` 统计，排除 `vendor/`、`node_modules/`）：

| 区域 | 行数 | 文件数 | 说明 |
|---|---:|---:|---|
| `src/spatial_lab/` | 6 626 | 15 | 3D Lab 库 + CLI + API 工作台 |
| `fnos-apps/spatial_album/app/server/` | 7 619 | 10 | 飞牛相册 FastAPI 服务（主 UI） |
| `fnos-apps/fnos_hub/` | 799 | 1 | 飞牛总控（`http.server` 单文件） |
| `services/media-organizer/` | 6 160 | 15 | 搜片下载 CLI + `http.server` Web |
| `fnos-apps/spatial_album/frontend/src/` | 9 698 | 31 | Vue 3 + TS |
| `tests/` | 2 205 | 9 | 仅覆盖前两个区域 |
| 合计 | **33 107** | 81 | |

**实际运行拓扑**（代码证据，非文档）：

| 进程 | 端口 | 入口 | 证据 |
|---|---|---|---|
| spatial_album | 8810 | `python -m spatial_album.app` | `manifest:10`、`app.py:866` |
| fnos_hub | 8899 | `HubHandler` | `manifest:10`、`fnos_hub/app/server/app.py:509` |
| media-organizer | 8090 | `ThreadingHTTPServer` | `web_app.py:576`、`extra_routes.py:28` |
| spatial_lab 工作台 | 8765 | `python -m spatial_lab.api_app` | `api_app.py`、前端 `HoneyviewLightbox.vue:70` |

> **注（后补）**：上表是 2026-12-06 审计当时的快照，其中的 `ThreadingHTTPServer` 与
> `web_app.py:576` 行号是历史事实，保留不改。M6（同日 10:44）之后 8090 已迁到
> FastAPI + uvicorn，入口文件名与 systemd 的 `ExecStart` 未变，见 `docs/14` §4。

> 8765 的部署位置需注意：`docs/09:158` 称 `spatial-3d-lab.service`（8765）「服务于 3D 工作站」，但同一文档的架构图（:12）把 8765 画在 Win/Mac 侧。两种形态都可能存在（NAS 上一份 + 工作站一份），因此实际是 **3–4 个进程、跨 1–2 台机器**。这一点文档没有说清，属未确认项。

**基线状态（重要）**：本次**未能执行测试**。当前解释器 Python 3.13.14 未安装 `pytest`/`fastapi`/`PIL`，仓库内无 venv、无 Python lockfile（`pyproject.toml:11` `dependencies = []`）。`.pytest_cache` 最后写入时间为 11-28，早于绝大多数代码（12-06），`lastfailed` 为空但已失效。因此下文中「测试是否通过」一律为**未验证**，不臆测。

**Git 状态**：35 项未提交（27 修改 + 8 新增），其中前端 2 个旧构建产物被删、3 个新产物未跟踪，`frontend/src` 正在改动中。4 次提交意味着**提交历史无法作为热点信号**，本次热点判定改用结构指标（体积、方法数、扇入扇出、测试缺口）。

---

## 二、问题清单

置信度：高＝有直接代码/文档证据；中＝证据充分但影响需推断；低＝假设。

### A1. 相册访问存在两条并行路径，且与架构文档直接矛盾 —— 高

**证据**
- `docs/09-fnos-album-app-and-api.md:3` 与第 1 节示意图明确写：`spatial-3d-lab` **「彻底改为仅通过 HTTP REST API 与该相册交互」「不再直接挂载或操作 NAS SMB 文件」**。
- 但 `src/spatial_lab/nas_photos.py:363` 的 `NasPhotoManager`（1 422 行）仍在直连：`browse_folder`（:522）、`import_fnos_photo_db_file`（:1126，直读飞牛 `trim.photos/photo.db`）、`sync_fnos_index_via_ssh`（:1186，Paramiko SSH 拉库）。
- `src/spatial_lab/api_app.py` 仍对外暴露 **11 个** `/api/nas/*` 路由（:271–:452）。
- 与之并行的「文档认可路径」`album_client.py`（290 行）**没有任何测试引用**（`grep album_client tests/` 为空）。

**影响**
- 同一份照片元数据有两个事实来源：`outputs/catalog/nas_album_index.db`（Lab 侧）与 `album_app.db`（相册侧）。任何元数据规则变更必须改两处。
- 文档承诺的边界与实际边界不一致，接手者会按文档删错东西或改错地方。
- 唯一被文档化的集成契约（`album_client`）零测试覆盖，回归无保护。

### A2. `AlbumStore` 是 58 个方法的上帝类 —— 高

**证据**：`store.py:158`，2 787 行 / 58 个方法。按方法名聚类，至少混合 10 类职责：

| 职责 | 代表方法 |
|---|---|
| 建库与迁移 | `_init_db`（141 行） |
| 图库增删改 | `add_library` / `update_library` / `remove_library` |
| 系统磁盘与目录浏览 | `list_system_disks` / `browse_directory` |
| **SMB/NFS 挂载生命周期** | `create_mount` / `mount_target` / `unmount_target` / `_remount_saved_mounts` |
| 扫描与索引 | `rescan_libraries`（**269 行**）/ `_recompute_raw_pairs_locked` |
| 查询与视图 | `list_photos` / `list_timeline` / `_build_photo_where` |
| 去重 | `scan_duplicate_hashes` / `get_duplicate_summary` / `list_duplicates` |
| 回收站与物理删除 | `batch_delete_photos` / `restore_trashed_photos` / `purge_trash` |
| 3D 产物 | `save_artifact` / `get_artifact_file_path` |
| 跨盘转移 | `transfer_photos` |

**影响**：改扫描逻辑要在一个 2 787 行类里定位，且与挂载、回收站共享同一个 `RLock` 与同一份 `_connect()`；任何测试都必须构造完整 store 才能验证单个行为，这是 `test_spatial_album_app.py` 只有 10 个用例却长达 1 086 行的直接原因。

### A3. SQLite 是隐式集成契约，schema 无单一所有者 —— 高

**证据**：4 个类共用同一个 `album_app.db`，各自在自己的 `_init_db` 里 `CREATE TABLE`：

| 类 | 建表 | 位置 |
|---|---|---|
| `AlbumStore` | meta / libraries / albums / photos / album_photos / artifacts / ro_pending_deletes / mounts | `store.py:197` |
| `MovieStore` | movie_libraries / movies / watch_history / playlist_items | `movies.py:124` |
| `NodeManager` | compute_nodes / node_tokens | `nodes.py:80` |
| `TaskManager` | app_tasks | `tasks_mgr.py:68` |

装配处：`app.py:191` 建 `TaskManager(store.db_path)`；`extra_routes.py:154-162` 再建 `MovieStore(store.db_path, store.thumbs_dir)`、`NodeManager(store.db_path)`。

**越界访问**：`store.py:1076` 在照片扫描中直接 `SELECT root_path FROM movie_libraries` —— 相册域读影视域的表，接口靠表名而非函数。

**影响**：schema 演进无归属者；改列名只会在运行时炸，不会在导入期炸；无法做有序迁移（当前是 `CREATE TABLE IF NOT EXISTS` + 到处 `PRAGMA`）。

### A4. 同一份媒体逻辑存在 2–3 份实现 —— 高

| 逻辑 | 实现 A | 实现 B | 差异 |
|---|---|---|---|
| 日期归一化 | `nas_photos.py:37 _normalize_photo_date` | `store.py:105 normalize_photo_date` | B 多 `mtime_epoch` 兜底；**A 已是 B 的过期分支** |
| 日期标签 | `nas_photos.py:75/84` | `store.py:144/151` | 逐字符等价 |
| JAV 编号解析 | `scraper_and_subs.py:53 parse_jav_code` | `services/media-organizer/code_parser.py:53 normalize_code` | 两套正则、两套忽略前缀表 |
| 发布组/技术标签噪音 | `scraper_and_subs.py:_NOISE_RE` | `media-organizer/movie_parser.py:22 CLEAN_PATTERNS` | 一处正则，一处 80+ 条正则列表 |
| TMDB 搜索 + NFO 生成 | `scraper_and_subs.py:501 _search_tmdb` | `media-organizer/scrape_movies.py:71 search_tmdb` + `:206 build_movie_nfo` | 同一 API 两套客户端 |

**影响**：一个在相册里能被正确识别的番号，在 CLI 里可能识别不了；反之亦然。修刮削 bug 需要同步 2 处，且没有测试提示遗漏。

### A5. 约 9 900 行 Python 零测试，且全仓 0 条日志 —— 高

**无测试的模块**（`tests/` 中无任何 import 或端点覆盖）：

| 模块 | 行数 | 备注 |
|---|---:|---|
| `services/media-organizer/*`（15 文件） | 6 160 | 完全无测试目录 |
| `scraper_and_subs.py` | 1 013 | 7 站刮削 + 字幕转码 |
| `movies.py` | 837 | 影视墙 + 待播清单 |
| `fnos_hub/app/server/app.py` | 799 | 含 `subprocess` 系统操作 |
| `nodes.py` | 575 | 算力节点 + Worker 打包 |
| `album_client.py` | 290 | **文档化的集成契约** |
| `tasks_mgr.py` | 253 | 后台任务队列 |

**日志**：首方代码 `logging` / `logger.` 出现次数 **0**（`vendor/` 内有 8 个文件使用，不计）；`except Exception` 出现 **162 次**，按目录分布：`media-organizer` 82、相册服务 51、`src/spatial_lab` 26、`fnos_hub` 2、`scripts` 1。

> 更正（2026-12-06 复核）：初版写「66 次」，是逐文件计数时只覆盖了部分文件导致的低估。全仓实测 162 次。`scraper_and_subs.py:170 _http_get_json` 的失败路径是 `except Exception: continue`，最终 `return None`。

**影响**：NAS 上长期驻留的服务出问题时，只能看 `nohup` 重定向的 stdout；刮削失败无法区分「网络不通」「代理挂了」「API key 过期」「解析规则变了」。这是可观测性缺口，不是风格问题。

### A6. 启动与验证不可复现 —— 高

- 无 venv、无 `requirements.lock`/`uv.lock`/`poetry.lock`；`pyproject.toml:11` 主依赖为空，仅 optional extras。
- 相册 App 的本地启动命令（`PYTHONPATH=app/server python -m spatial_album.app`）**未出现在 README 或任何文档**；只有 `cmd/main`（NAS 上的 bash）与 `docs/09` 的打包流程。
- `pytest` 在 README 与全部 docs 中**一次都没出现**，虽然 `pyproject.toml:24` 配了 `[tool.pytest.ini_options]`。
- 无 CI（无 `.github/`）。
- `services/media-organizer/README.md` 链接了 6 个**不存在**的启动器：`search.bat`、`run.bat`、`start_web.bat`、`movie.bat`、`run.ps1`（`find services -name "*.bat"` 为空）。

**影响**：新 AI 无法判断「我改完是否破坏了什么」；这也是本次审计无法给出通过/失败基线的原因。

### A7. 前端两个巨型组件承担编排职责 —— 中

| 文件 | 行数 | script 行数 | `ref/reactive` | 顶层函数 | 直接调用的 API |
|---|---:|---:|---:|---:|---:|
| `MoviesWallView.vue` | 2 287 | 1 300 | 38 | 78 | 19 个不同端点 |
| `ProVideoPlayer.vue` | 1 812 | 1 132 | 20 | — | — |

**影响**：影视墙的一个筛选改动需要加载刮削、批量整理、待播清单、分类、播放器跳转的全部状态；无法对单个行为写组件测试。

### A8. 文档导航缺失与事实漂移 —— 中

- `docs/08`、`docs/09` **未被任何文件引用**（`grep 08-nas\|09-fnos` 无命中），从 README 无法到达——而这两篇恰是唯一描述相册域架构的文档。
- `docs/08` 把「直连 NAS」写成设计，`docs/09` 宣布它被移除；两篇同时存在于仓库。
- `docs/09:130-131` 的端口表只列了 `spatial_album:8810` 与 `fnos_hub:8899` 两个；8765 仅在示意图（:12）与 §7 尾部（:158）顺带提及，**8090（media-organizer）全篇缺席**——而它正是 `extra_routes.py:711` Media Hub 桥接的上游。

### A9. 配置安全：可提交文件同时是运行时状态 —— 中

- `services/media-organizer/config.json` **被 git 跟踪**（`git ls-files` 命中），而 `config_manager.py:15` 把 `CONFIG_FILE` 指向它，`:103 save_config` 直接写回。
- 该文件含敏感字段 `/indexers/torznab/api_key`、`/search/proxy`，当前值为空。
- 后果：用户在 Web 界面填入 key → 工作区立刻变脏 → 下一次 `git add -A` 会把密钥提交。

其余配置面较干净：`outputs/`（含 `nas_config.json`）、`models/`、`vendor/`、`*.db` 均已在 `.gitignore`；SSH 密码不入盘（`nas_photos.py:1203` 仅从入参或 `SPATIAL_LAB_NAS_PASSWORD` 读取）。

> **补记（定稿后发现，比上述更严重）**：一个 TMDB API key 明文硬编码在 4 处——`store.py:484`、`scraper_and_subs.py:19`、`movie_downloader.py:41`、`scrape_movies.py:25`（`（已脱敏）`），并已进入 3 次提交（`742635c`、`09a5cc2`、`1cc6d3c`）。它同时是「可提交文件里带凭据」的最坏形态：删掉工作区副本不能清除历史，需重置该 key。处置见 [`docs/11`](./11-refactor-plan.md) T1.8。

### A10. 模块级可变全局 + 硬编码本地代理 —— 中

`scraper_and_subs.py:20-29` 定义 `PROXY_URL` / `TMDB_API_KEY` / `JAVINFO_API_KEY` / `_JAVINFO_CACHE` 四个模块全局；`:38 configure_scraper` 用 `global` 改写它们，调用点有两处：应用启动（`app.py`）与每次 `PUT /api/v1/settings`（`extra_routes.py:172`）。

`PROXY_URL` 默认值是硬编码的 `http://127.0.0.1:7897`——一个本地开发代理。`_http_get_json` 会先试直连再试代理（或反之），失败即 `continue`，所以不会报错，但每个请求都会多一次注定失败的本机连接尝试。

**影响**：刮削模块无法在测试中隔离（这是它零测试的直接原因）；请求期改写全局意味着并发设置变更会互相影响。

### A11. 构建产物入库 + 忽略规则失效 —— 低（但会持续制造噪音）

- `static/assets/index-*.js|css` 被跟踪（本次 2 个已删、3 个未跟踪），`static/index.html` 被跟踪 → `frontend/src` 与 `static/` 是两份可编辑真相。
- `vite.config.js`、`vite.config.d.ts`、`tsconfig.tsbuildinfo` 被跟踪；`.gitignore` 里虽写了 `*.tsbuildinfo`，但对**已跟踪**文件无效。

---

## 三、方案比较

| | 最小方案 | **推荐方案** | 长期方案 |
|---|---|---|---|
| 内容 | ①文档对齐（08 标 legacy / 09 补全进程拓扑）②补 `AGENTS.md` + 验证命令 ③`config.json` 拆模板 ④删除死链 | 最小方案 + ⑤抽出 `media_core`（日期/编号/噪音/TMDB 单一实现）⑥schema 集中到一个 `migrations.py` ⑦`AlbumStore` 拆 4 个协作者 ⑧NAS 双路径收口为「适配层」⑨刮削改配置注入 + 加日志 | 推荐方案 + ⑩`media-organizer` 从 `http.server` 迁 FastAPI，与相册统一契约 ⑪前端巨型组件拆 composables ⑫拆 4 个可独立安装的包 |
| 收益 | 接手成本↓；不再按错文档改代码 | 修 bug 只需改 1 处；新行为有测试位；schema 可演进 | 三服务同一套契约与可观测性；前端可测 |
| 成本 | ~0.5 天 | ~3–5 天（可分批，每批独立可回滚） | ~2 周 |
| 失败模式 | 文档改了代码没改，漂移会复发 | ⑥⑦同时动会短暂出现两套写入路径 → 必须串行、每步只动一个边界 | 迁移期双栈并存，需灰度；`http.server` 的隐式路由容易被漏迁 |
| 建议 | 立即做 | **本次推荐落地** | 待 A1 决策后再评估 |

**明确不建议现在做**：
- 不要重写 `viewer/index.html`（182 KB 单文件是刻意的零构建交付，收益低风险高）。
- 不要在 `AlbumStore` 拆分前引入 ORM（会同时改数据访问与业务逻辑，无法回滚）。
- 不要为 `fnos_hub` 补架构分层——它只有 799 行且是系统操作外壳，加抽象得不偿失；只需补测试。

---

## 四、分阶段迁移计划

> 本节是**初版草案**；可执行的版本（含前置约束、部署白名单、回滚粒度、验证矩阵）已落到 [`docs/11-refactor-plan.md`](./11-refactor-plan.md)，两者冲突时以 11 为准。

每步只改一个边界，均可独立提交与回滚。

| # | 步骤 | 改动 | 验证 | 回滚 |
|---|---|---|---|---|
| 0 | 恢复可验证基线 | 建 venv，`pip install -e ".[imaging,api,dev]"`，README 增「本地开发与验证」段 | `python -m pytest -q` 全绿 | 删 venv |
| 1 | 文档对齐 | `docs/08` 顶部加 `> 状态：legacy，已被 09 取代`；`docs/09` 拓扑补 8090/8765；README 链接 08/09 | 人工走查：从 README 可到达两篇 | `git revert` |
| 2 | 消除日期函数重复 | `nas_photos.py:37/75/84` 改为从单一模块导入（以 `store.py:105` 版为准，含 mtime 兜底） | `test_nas_and_catalog.py` + `test_spatial_album_app.py` | 还原单文件 |
| 3 | schema 单一所有者 | 新建 `migrations.py`，把 4 处 `CREATE TABLE` 搬入，各 `_init_db` 改为调用它；**不改任何表结构** | 起服务 + 跑测试；对比 `PRAGMA table_info` 前后一致 | 还原 4 文件 |
| 4 | 拆分 `AlbumStore`（先挂载） | `mounts`（`create_mount`…`delete_mount`、`_remount_saved_mounts`）迁至 `MountManager`，`AlbumStore` 保留转发方法 | `test_spatial_album_app.py` 中 mounts 相关 3 处用例 | 还原 2 文件 |
| 5 | 拆分 `AlbumStore`（再回收站/产物） | `batch_delete_photos`/`restore`/`purge`/`save_artifact` 迁至 `TrashService`/`ArtifactService` | 同上 + 手工跑一次删除/还原 | 同上 |
| 6 | 收口 NAS 双路径 | 让 `/api/nas/*` 改为内部转发到 `album_client`（保留 URL，改实现），再删 `NasPhotoManager` 的扫描/索引方法 | `test_spatial_album_app.py` 中 3 处 `/api/nas/photos` | 保留旧类 1 个版本，用环境变量开关 |
| 7 | 刮削去全局化 | `configure_scraper` 改为 `ScraperConfig` 注入；`_http_get_json` 失败改为 `logger.warning` | 新增 `test_scraper.py`：编号解析、噪音清洗、代理回退 | 单文件还原 |
| 8 | 配置模板化 | `config.json` → `config.example.json`（空值）+ `.gitignore` 加 `config.json`；`config_manager` 首次运行自动从模板复制 | 手工：删 `config.json` 后启动应自动生成 | 还原 git 跟踪 |

**验证命令**（第 0 步之后可用；本次未执行，属未验证）：

```bash
# 全部 Python 测试
python -m pytest -q

# 仅相册服务（需要 sys.path 注入，见 tests/test_spatial_album_app.py:13-18）
python -m pytest tests/test_spatial_album_app.py -q

# 前端唯一的静态检查（vue-tsc）与构建
cd fnos-apps/spatial_album/frontend && npm run build
```

**注意**：第 4–6 步之前建议先给 `rescan_libraries` 补一个「小目录 → 索引结果」的黄金用例，否则拆分期间没有安全网。

---

## 五、AI-Ready 八维检查

| 维度 | 状态 | 证据 | 对 AI 接手的影响 |
|---|---|---|---|
| 版本管理 | **警告** | git 仓库存在，`master` 单分支，4 次提交；无分支/提交约定说明；35 项未提交（27 改 + 8 新增） | 无法区分「稳定基线」与「进行中的改动」，容易在别人未提交的改动上叠加 |
| 项目概览 | **警告** | `README.md` 完整（用途/特性/目录/CLI 快速开始）；但相册 App 本地启动命令缺失，`pytest` 从未提及，`docs/08`、`docs/09` 未链接 | 能跑通 Lab CLI，但跑不起主 UI 服务 |
| 工作指令 | **失败** | 全仓无 `AGENTS.md` / `CLAUDE.md` / `.cursorrules`（`find -maxdepth 3` 无命中） | 不知道哪些区域可改、文档是否需同步、验证责任在谁 |
| 架构 | **警告** | `docs/01`、`08`、`09` 覆盖局部；无一篇覆盖全部进程与主机的整体拓扑；无 DB 归属表；`08` 与 `09` 结论互斥 | 会按 `docs/09` 删掉仍在使用的 `/api/nas/*` |
| 环境 | **警告** | `pyproject.toml` optional extras、`app/server/requirements.txt`、`frontend/package.json` 齐全；但无 Python lockfile、无 dev 引导脚本；环境变量名（`SPATIAL_ALBUM_DATA_DIR`、`MEDIA_HUB_BASE_URL`、`SPATIAL_LAB_NAS_PASSWORD`、`JAVINFO_API_KEY`）只散落在代码里 | 无法一次装出可运行环境；不知道需要哪些 env |
| 验证 | **警告** | `pyproject.toml:24` 有 `testpaths=["tests"]`；9 个测试文件存在；但无文档化命令、无 CI、约 46% 生产 Python 无覆盖（9 927 / 21 720 行） | 改完不知道是否破坏；无法自证 |
| 规格 | **警告** | 版本号机制本身良好：`VERSION` 为单一来源，`scripts/deploy.py:148` 同步 manifest / `app.py` / `package.json`。但无 CHANGELOG / ROADMAP / ADR；需求只以散文形式散落在 `docs/` 各篇；全仓 0 个 TODO 标记，无「进行中变更」记录位 | 不知道哪些是「做完了」、哪些是「计划中」，新需求无处登记，改动理由随时间丢失 |
| 配置安全 | **警告** | `.gitignore` 覆盖 `outputs/`、`models/`、`*.db`、`vendor/`；但 `services/media-organizer/config.json` 被跟踪且被 `save_config` 写回，含 `api_key` 字段；无 `.env.example` | 填一次 key 就可能把密钥提交 |

**冷启动验收**（新 AI 仅凭项目文件能否回答 8 问）：

| 问题 | 现状 |
|---|---|
| 1 解决什么问题 | 能（README） |
| 2 技术与运行时 | 部分（Python 3.10+ / Vue 3 / SQLite / FastAPI，但 `fnos_hub` 与 `media-organizer` 两个 `http.server` 未点明） |
| 3 主要模块与边界 | **不能**（08/09 互斥，8090 桥接无文档） |
| 4 如何安装/启动 | 部分（Lab 可以，相册服务不行） |
| 5 修改时遵守什么规则 | **不能**（无指令文件） |
| 6 如何验证 | **不能**（pytest 未文档化，无 CI） |
| 7 需求记录在哪 | **不能**（无规格/变更记录） |
| 8 哪些配置只在本地 | 部分（`outputs/` 清楚，`config.json` 相反） |

---

## 六、AI-Ready 最小整改清单

按「补现有文档，不新建同类文件」原则排序。**本次未执行任何一项**，需用户确认。

| 优先级 | 动作 | 目标文件 | 解决维度 |
|---|---|---|---|
| P0 | 新建 AI 工作规则：可改区域、必须同步的文档、验证命令、禁止事项（勿直连 NAS、勿改 `static/` 手写） | `AGENTS.md`（新建） | 工作指令 |
| P0 | README 增「本地开发与验证」：相册服务启动、pytest、前端 build、依赖安装 | `README.md`（增量） | 概览 / 验证 / 环境 |
| P0 | 在 README 目录树后补一行文档索引，链到 `docs/08`、`docs/09` | `README.md`（增量） | 概览 / 架构 |
| P1 | `docs/09` 补「运行时拓扑」小节：全进程端口表 + DB 归属表 + 8090 桥接说明 | `docs/09`（增量） | 架构 |
| P1 | `docs/08` 顶部加 legacy 声明，指向 09 | `docs/08`（增量 1 行） | 架构 |
| P1 | 修复 `media-organizer/README.md` 的 6 个死链（改为 `.py` 入口或注明 `.bat` 不在仓库） | 该 README | 概览 |
| P2 | `config.json` → `config.example.json` + 忽略真实文件 | `services/media-organizer/` | 配置安全 |
| P2 | 新建 `CHANGELOG.md`，从 4 次提交与 `VERSION` 回填 | 新建 | 规格 |
| 不做 | 不引入 OpenSpec / CI / Docker / ADR 流程 | — | — |

---

## 七、待确认的关键决策

1. **`/api/nas/*` 与 `NasPhotoManager` 是保留还是移除？** 这决定 A1 的处置是「收口为适配层」（第 6 步）还是「直接删除」。删除会减少 1 422 行与一个事实来源，但工作台「飞牛相册」面板将只能通过 8810 取图——需要确认 8765 与 8810 是否总在同一网络可达。
2. **`services/media-organizer` 是继续独立部署，还是并入 `spatial_album`？** 若并入，A4 的重复实现可直接合并；若保留，则必须为 8090 定义显式契约（当前是透明代理，`extra_routes.py:711`）。
3. **是否授权落地 P0 两项**（`AGENTS.md` + README 增量）？这是本次投入产出比最高、风险最低的改动。
4. **第 0 步是否允许我建 venv 并安装依赖**（`pip install -e ".[imaging,api,dev]"`）？不装则本报告所有「验证」结论保持未验证状态。

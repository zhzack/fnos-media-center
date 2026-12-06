# 飞牛 NAS 媒体中心｜整体架构调整与全量整改实施计划

> 文档版本：**V2.1**
> 编制日期：2026-12-06
> 替代关系：取代 V2.0（同日）。V2.0 保留为历史版本，不再作为执行依据。
> 项目定位：部署于飞牛 NAS 的个人媒体中心
> 原项目名称：空间 3D Lab / spatial-3d-lab

**证据等级**：`L1` 现场实测（ssh 只读采集、进程与端口）｜`L2` 代码核对（`文件:行号`）｜`L3` 推断，执行前需核实。

---

## 0. V2.1 相对 V2.0 改了什么

| V2.0 章节 | V2.1 处理 | 原因 |
|---|---|---|
| §2.2「8765 部署位置待确认」 | 改为实测结论：**在 NAS 上** | `L1` `spatial-3d-lab.service` active、`0.0.0.0:8765` |
| §3.2 新建 `Gateway / Portal` 层 | 改为「Portal 已由 `fnos_hub` 承担」 | `L2` `fnos_hub/app/server/app.py:44-47`、`:621` |
| §4 目标仓库结构 | **整节替换**为飞牛兼容结构 | 六条硬编码假设（§4.2），照原结构会在 M4 卡死 |
| §7 M4 拆 `AlbumStore` → M7 才升级部署 | 插入 **M3.5 部署能力升级**，置于 M4 之前 | `deploy.py:238` 只上传白名单扁平文件，不支持子包 |
| §7 M7 目录迁移 | 拆为 **M7a 纯搬迁**（早做）与 **M7b 内部重排**（最后） | 两者性质不同，混在一起会"搬两次、改两次" |
| §8 工期 18–30 人日 | 改为 **13–17**（不含 M6/M7b）／**19–26**（全量），并分期 | 去掉重复建设，补上实测依据 |
| §11「8765 部署模式待确认」 | 改为已确认项，新增 3 条隐藏耦合验收 | `L1` |

V2.1 只做三件事：**把"待确认"换成实测、把结构换成能部署的、把顺序换成不会白干的**。产品定位、模块划分、验收口径、AI 规范沿用 V2.0。

---

## 1. 产品定位

### 1.1 产品层级

| 层级 | 定位 | 职责 |
|---|---|---|
| 产品 | 飞牛 NAS 媒体中心 | 统一入口、媒体资产管理、功能集成、服务编排 |
| 一级业务模块 | 相册、影视库、媒体整理、空间 3D Lab | 面向用户提供完整业务能力 |
| 基础能力 | 媒体索引、元数据、刮削、缩略图、任务、存储适配 | 为多个业务模块提供通用能力 |
| 系统集成 | 飞牛 NAS 适配、挂载、系统信息、服务启停 | 对接飞牛系统 |
| 可选算力 | Mac 计算节点 | 承担 3D 重计算，不是核心服务的强依赖 |

### 1.2 空间 3D Lab 的定位

保留为一级业务模块，但不再拥有产品命名权和架构中心地位。职责限定：

- 照片空间信息分析与组织；
- 3D 数据处理、空间可视化与产物管理；
- 面向浏览器的工作台（`:8765`）；
- 通过 `album_client` 与相册模块交互，**不维护第二套相册事实数据**。

### 1.3 架构决策

| 决策 | 选择 | 说明 |
|---|---|---|
| D1 NAS 双路径 | **Adapter** | 保留 `/api/nas/*` URL，实现逐步转发到 8810；确认调用方后再删旧实现 |
| D2 media-organizer | **独立** | 不并入相册服务；通过 `media_core` 复用领域能力 |
| D3 整改范围 | **Full 为目标、分期交付**（V2.1 修订） | 第一批只做到 M3.5；M4 之后动生产路径，验收通过再决定 |

> D3 的修订理由：M0–M3.5 的产出全部可逆（文档、配置、迁移机制、部署脚本）；M4 之后（拆 store、抽 `media_core`、前端重写）每一步都在改生产路径。先做完可逆的部分，再决定要不要付不可逆的代价。

---

## 2. 现场事实

> 2026-12-06 08:2x 通过 `ssh b1ue@192.168.68.146` 只读采集。未修改配置、未重启服务。

### 2.1 四服务实测

| 服务 | 端口 | 进程 | 代码位置 | 数据位置 | 启动方式 |
|---|---:|---|---|---|---|
| 相册 | 8810 | `root`，`-m spatial_album.app` | `/vol1/@appcenter/spatial_album/server/spatial_album` | `/vol1/@appdata/spatial_album/` | `cmd/main` ← `fnos-apps-autostart.service` |
| Hub | 8899 | `fnos_hub` | `/vol1/@appcenter/fnos_hub` | 未采集 | 同上（unit 描述含 8899） |
| Media Hub | 8090 | `b1ue`，`web_app.py --port 8090` | `/vol1/1000/tools/media-organizer` | 同左（含 `downloads/`） | `fnos-media-hub.service` |
| 3D Lab | 8765 | `root`，`-m spatial_lab.api_app` | `/vol1/@appdata/spatial-3d-lab/src` | 同目录 `outputs/` 149 MB | `spatial-3d-lab.service` |

四条都在同一台机器（hostname `grey`），全部监听 `0.0.0.0`，没有 TLS、没有统一鉴权。`fnos_hub` 是唯一的聚合入口，它把 `/p/album`、`/p/media`、`/p/3d` 反代到 `127.0.0.1` 的三个端口（`L2` `app.py:44-47`、`:621`）。

**因此 V2.0 §3.2 的 Gateway/Portal 不需要新建**——它已经存在，只是名字叫 `fnos_hub`、文档里被写成"外壳"。V2.1 把它正名为 Portal，工作量为重命名 + 重写 README + 补端口说明。

### 2.2 三条隐藏耦合（V2.0 与 `docs/11` 都没有）

1. **8765 借用 8810 的 venv**：`ExecStart=/vol1/@appdata/spatial_album/.venv/bin/python`。相册若被卸载并清理 appdata，8765 一起失效。
2. **8765 源码是第三份副本**：仓库 → `/vol1/@appdata/spatial-3d-lab/src`（15 个 `.py`），无脚本、无版本号、无校验。本次核对 md5 与仓库一致（`api_app.py` `8036ab…`、`viewer/index.html` `ccfb96…`），但同步靠手工。
3. **8090 在用户 home**：`/vol1/1000/tools/media-organizer`，不在 `@appcenter`，不受应用备份策略覆盖，也没有部署脚本。

### 2.3 数据资产与备份口径

| 资产 | 位置 | 规模 | 备注 |
|---|---|---:|---|
| 主库 | `@appdata/spatial_album/album_app.db` | 20.5 MB + `-wal` 404 KB + `-shm` | root `0700`；**必须三件一起备，或用 `sqlite3 .backup`** |
| 干扰项 | 同目录 `album.db` | 0 字节 | 属主 `b1ue`，备份脚本易抓错 |
| 3D 产物 | `@appdata/spatial-3d-lab/outputs` | 149 MB | 不在仓库 |
| 运行日志 | `@appdata/spatial_album/info.log` | 3.78 MB | 仅 `cmd/main` 的 shell 重定向，应用层 0 条 logging |
| 历史备份 | `fsck_backup_20261129/`、`deleted_receipt_20261129.json` | — | 11-29 做过一次删除/修复，保留 |

### 2.4 代码规模（`L2`）

> 行数为 M7a 搬迁前的统计；目录搬迁不改内容，数字仍然成立，只是路径前缀变了。

| 区域 | 行数 | 文件 | 说明 |
|---|---:|---:|---|
| `apps/studio3d/src/spatial_lab/` | 6,626 | 15 | 3D 库、CLI、API 工作台（34 个端点） |
| `apps/album/app/server/` | 7,618 | 9 | 相册服务（93 个端点） |
| `apps/hub/` | 799 | 1 | Portal / 反代 |
| `services/media-organizer/` | 6,160 | 15 | 搜片下载 CLI + Web |
| `apps/album/frontend/src/` | 10,059 | 31 | Vue 3 + TS |
| `tests/` | 2,205 | 9 | 覆盖不足 |
| **合计** | **33,467** | **80** | 不含 `vendor`、`node_modules` |

### 2.5 工程健康度（`L2`）

- 首方代码 `logging` 出现 **0** 次；`except Exception` **162** 处（`media-organizer` 82、相册 51、`spatial_lab` 26、hub 2、scripts 1）。
- 无 CI；`pytest` 在全部文档中出现 **0** 次。
- `numpy` 未出现在任何依赖清单，但 `gaussian_preview.py:16` 顶层 import——按"安装声明依赖"跑测试会在**收集阶段**失败。
- TMDB key `（已脱敏）` 明文硬编码在 **4 个文件**（`store.py:484`、`scraper_and_subs.py:19`、`movie_downloader.py:41`、`scrape_movies.py:25`），已进入 **3 次提交历史**。
- 两个巨型组件：`MoviesWallView.vue` 2,287 行、`ProVideoPlayer.vue` 2,173 行。

---

## 3. 目标架构

### 3.1 原则

1. 产品入口统一：用户感知的是媒体中心，不是四个工具。
2. 业务模块独立：相册、影视、媒体整理、3D Lab 各有清晰职责。
3. 领域能力共享：编号解析、标签清洗、日期、TMDB、NFO 不重复实现。
4. 服务边界明确：跨进程只走 HTTP 或明确客户端，**不跨域读对方数据库**。
5. NAS 优先：核心服务全部跑在飞牛上；算力可外挂。
6. 渐进迁移：先建新边界，再迁调用方，最后删旧实现。

### 3.2 逻辑边界（现状即目标骨架）

```mermaid
flowchart TB
    U[浏览器] --> HUB[fnos_hub :8899<br/>入口 / 反代 / 应用注册]
    HUB -->|/p/album| A[相册 :8810]
    HUB -->|/p/media| M[Media Hub :8090]
    HUB -->|/p/3d| L[3D Lab :8765]
    A -.->|/api/v1/hub/* 反代，待收口| M
    L -->|album_client HTTP| A
    L -.->|远程算力| MAC[Mac 计算节点]
    A --> DB[(album_app.db)]
```

两处虚线是**现状缺陷**，不是目标：相册反代 Media Hub（方向反了，应由 Portal 直连），3D Lab 直连 NAS（应只走 `album_client`）。

### 3.3 部署形态

单机四进程 + 一个远程算力节点。**不做进程合并**：8810 的依赖是 fastapi/pillow/httpx（数十 MB），8765 需要 numpy 与 `sharp`/`colmap`/`vggt` 等外部二进制，合并只会把重依赖压到相册上。

---

## 4. 目标仓库结构

### 4.1 结构树

```text
media-center/                       # 仓库根名暂不改（见 §4.4）
├── README.md                       # 媒体中心为主叙事
├── AGENTS.md                       # 修改边界与验证责任
├── VERSION / CHANGELOG.md
├── pyproject.toml
│
├── apps/
│   ├── album/                      # 飞牛应用包，整包搬，内部不重排
│   │   ├── manifest                # appname=spatial_album（不可改）
│   │   ├── cmd/                    # 7 个平台钩子脚本（不可改结构）
│   │   ├── app/server/spatial_album/   # 后端（9 个 .py，扁平）
│   │   ├── app/ui/  config/        # 平台约定
│   │   ├── frontend/               # Vue 源码（构建后进 app/server/.../static）
│   │   └── scripts/deploy.py
│   ├── hub/                        # fnos_hub，Portal
│   └── studio3d/                   # 3D Lab
│       ├── src/spatial_lab/
│       ├── viewer/
│       ├── platforms/
│       └── scripts/
│
├── services/
│   └── media-organizer/            # 原地不动（8090）
│
├── packages/                       # 预留，M5 起填充
│   ├── media_core/
│   └── media_clients/
│
├── tests/  docs/  samples/  outputs/  models/  datasets/  vendor/
```

### 4.2 六条不可动约束（违反任一条，部署即失效）

| # | 约束 | 证据 | 后果 |
|---|---|---|---|
| A1 | `apps/<app>` 必须是 **2 层** | `deploy.py:31-32` 用 `APP_DIR.parents[1]` 反推仓库根 | 3 层会把 `outputs/` 指到 `apps/` 下 |
| A2 | 前端必须在应用包内（`apps/album/frontend`） | `deploy.py:31`、`:184-190` | 外置则构建找不到 `package.json` |
| A3 | 后端目录必须是 `app/server/spatial_album` | `deploy.py:33` | 改 `api/domain/repositories` 则上传源为空 |
| A4 | 后端模块**扁平**且与 `SERVER_PY` 一致 | `deploy.py:52-62`、`:238` | 子包不会被上传；漏登记即 `ImportError` |
| A5 | `requirements.txt` 必须留在 `app/server/` | `cmd/main`：`pip install $APP_ROOT/server/requirements.txt` | 根级 `requirements/` 在 NAS 上永不被读 |
| A6 | `manifest appname = spatial_album` | `manifest:1`、`cmd/main:4` | 改 id 即换数据目录 = 丢库 |

> A1 的"2 层"是巧合而非设计。M3.5 应把 `deploy.py` 的根目录推导改为显式查找（向上找 `outputs/` 或读环境变量），把巧合变成契约。

### 4.3 旧 → 新映射

状态：**已全部执行（M7a，2026-12-06）**，见 §7 M7a 执行记录。

| 当前 | 目标 | 方式 | 状态 |
|---|---|---|---|
| `fnos-apps/spatial_album/` | `apps/album/` | 整包 `git mv`，内部零改动 | ✅ |
| `fnos-apps/fnos_hub/` | `apps/hub/` | 整包 `git mv` | ✅ |
| `src/spatial_lab/`、`viewer/`、`platforms/` | `apps/studio3d/` 下对应位置 | `git mv`；`src/` 内部拆分留 M7b | ✅ |
| `services/media-organizer/` | 不动 | 目录改名晚于部署脚本治理 | 未动（有意） |
| `fnos-apps/spatial_album/frontend/` | 随包进 `apps/album/frontend/` | 不独立成 `frontend/`（A2） | ✅ |
| `docs/*.md` | 原地 + 新增索引 | 不重排文件，先建导航 | 未动（有意） |

`scripts/` 也没动：`deploy_studio3d.py` 与 `check_*.py` 都是**仓库级运维工具**，不是某个应用包的一部分。
搬进 `apps/studio3d/` 会让它的 `parents[1]` 从「仓库根」变成「apps/」，多一层依赖——M7a 的目标是消除层数耦合，不是增加。

### 4.4 明确不做的三件事

1. **不新建 `apps/media_center`**：Portal 已存在（`fnos_hub`），新建等于重写一遍反代与启停。
2. **不重排 `apps/album` 内部**：`api/domain/repositories` 是通用 Web 项目的形状，与飞牛应用包约定冲突；真要分层，在 M7b 用**扁平模块 + 前缀**（`domain_photos.py`）实现，而不是目录。
3. **不改仓库根目录名**：会打断 IDE 工作区、NAS unit 里的绝对路径与文档引用；要做也是最后单独一次。

---

## 5. 模块职责与依赖方向

### 5.1 允许的依赖

| 从 | 到 | 方式 |
|---|---|---|
| `hub` | album / media / 3d | HTTP 反代（`PROXY_TARGETS`） |
| `studio3d` | album | `album_client`（HTTP），带超时与降级 |
| 任意模块 | `packages/media_core` | 纯函数导入 |
| 任意模块 | `packages/media_clients` | 客户端类，注入 base_url |

### 5.2 现状违规（M3/M5 要清掉的）

| # | 违规 | 证据 | 处理批次 |
|---|---|---|---|
| 1 | ~~相册域直查影视域表~~ | ~~`store.py:1076` `SELECT … FROM movie_libraries`~~ | **M3 已修**：改注入 `movie_store.list_library_roots` |
| 2 | ~~相册反代 Media Hub（方向反了）~~ | ~~`extra_routes.py:28`、`:711`~~ | **已修**：移除 8810 `/api/v1/hub/*` 反代，Portal (`/p/media/api/*`) 与直连 `:8090` CORS 直连（`client.ts` + `fnos_hub` shim） |
| 3 | 3D Lab 直连 NAS（SMB / SSH / 读 `photo.db`） | `nas_photos.py:1126`、`:1186` | M4 后收口到 Adapter |
| 4 | 3D Lab 依赖相册的 venv（进程级） | `spatial-3d-lab.service` `ExecStart` | M3.5 文档化 + 自检，M6 独立 |
| 5 | 编号/日期/刮削三处各写一遍 | `nas_photos.py:37`、`store.py:105`、`movie_parser.py`、`scraper_and_subs.py` | M5 |

---

## 6. 数据与服务边界

### 6.1 15 张表的归属

| 领域 | 表 | 所有者 |
|---|---|---|
| 相册 | `meta` `libraries` `albums` `photos` `album_photos` `artifacts` `ro_pending_deletes` `mounts` | Album |
| 影视 | `movie_libraries` `movies` `watch_history` `playlist_items` | Movies |
| 节点 | `compute_nodes` `node_tokens` | Nodes |
| 任务 | `app_tasks` | Tasks |

第一阶段仍用同一个 SQLite 文件，但必须做到：统一迁移入口（`migrations.py` + `schema_version` 表）、每域只建自己的表、跨域走接口、变更可回滚。

### 6.2 备份口径（写进 `AGENTS.md`）

- 备份前先 `sqlite3 album_app.db ".backup /tmp/x.db"`，**不要**直接 `cp` 主库文件（WAL 未合并会丢最近写入）。
- 明确只认 `album_app.db`；`album.db`（0 字节）应删除或改名，避免脚本抓错。
- 恢复演练至少做一次，记录耗时与校验方式（表数量 + 关键表行数）。

### 6.3 NAS 双路径收口

保留 `/api/nas/*` 的 URL 与响应格式，实现改为 `NAS Adapter → album_client → 8810`。前置条件是**先给 `album_client` 补契约测试**（`ASGITransport` 直连内存里的相册应用），因为它是文档唯一认可的集成契约，目前零覆盖。

---

## 7. 实施路线

### M0 保护现状与建立基线（1 人日）

- [ ] `git bundle create ../spatial-3d-lab-$(date +%F).bundle --all`，并 `git bundle verify`。
- [ ] 记录 `git status --short`（当前 40 项：27 改 / 2 删 / 11 新）、分支、HEAD。
- [ ] 建 venv：`python -m venv .venv && .venv/Scripts/pip install -e ".[imaging,api,dev]" numpy`。
- [ ] 跑 `pytest -q`，把通过/失败/收集错误分类记录（**允许有历史失败**）。
- [ ] `npm ci && npm run build`，记录产物 hash。
- [ ] 按 §2.1 复核四服务端口与 unit，按 §2.3 备份数据库（用 `.backup`）。

验收：能 `git bundle` 还原；依赖安装步骤可复制；测试有真实数字；数据库备份可打开。

### M1 文档与定位（1 人日）

- [ ] 重写 README：媒体中心为主叙事，四服务拓扑表 + 端口 + 启动方式。
- [ ] 新增 `AGENTS.md`：可改区域、必须同步的文档、验证命令、禁止直连 NAS、备份口径。
- [ ] `docs/08` 标记 legacy，`docs/09` 补「运行时拓扑」与 8090 桥接说明。
- [ ] 建立文档索引（`docs/README.md`），把 01–12 全部挂上。

验收：新人只读 README + 索引，能说出四个服务各自跑在哪、怎么启动、数据在哪。

### M2 工程卫生与配置安全（2 人日）

- [x] 补 `numpy` 到依赖；生成 lockfile。（`7d6fc53`）
- [x] `config.json` 拆 `config.example.json` + 本地运行时配置（`.gitignore`）。（`85eff2b`）
- [ ] **轮换 TMDB key**（4 个文件 + 3 次提交历史），代码侧改为只读环境变量、无默认值。
- [x] 建立最小 CI：`pytest` + `vue-tsc` + `npm run build`。（`628ef9f`，三个作业）
- [x] 修 `media-organizer` README 的死链（`.bat` 文件实际不存在）。（`05a9078`）
- [x] 构建产物移出 Git（`static/assets/*`），改为发布时生成。（`85eff2b`）

验收：新环境按文档能起；填 key 不改 Git 跟踪文件；CI 三命令全绿或失败原因明确。

**执行记录（2026-12-06）**

| 项 | 实际情况 |
|---|---|
| `numpy` | 是模块级 import，不是可选能力，放进 base `dependencies`；`pillow-heif` / `plyfile` 各立 extra；`torch` 刻意不声明 |
| lockfile | `requirements.lock.txt` 是本地 Windows/py3.12 快照，CI 不读（含 `colorama` 等 Windows 专属包），NAS 走 `app/server/requirements.txt` |
| **计划外发现** | `services/media-organizer` 整个目录**没有依赖清单**，`requests`/`bs4`/`rich`/`PIL` 全靠环境里恰好装过。已补 `requirements.txt` |
| **计划外发现** | README 引用的 10 个 `.bat` 与 3 个 `.ps1` **在 git 全历史与 NAS 副本上都不存在**，不是"某个链接写错"，是整套 Windows 交互从未入库 |
| **计划外发现** | 移出 `static/` 后暴露一条隐藏依赖：UI 服务用例读仓库里真实的 `index.html`，全新检出会 404。已加 `skipif` + CI 先构建 |
| 零字节用例 | 与 `store.py:1131` 的守卫冲突，标 `xfail(strict=True)` 待决策，未修 |
| 未做 | TMDB key 轮换——需在 TMDB 后台重置，且改代码会让现有刮削立刻失效，必须与设置环境变量同步进行 |

CI 落地后基线：**40 passed / 3 skipped / 1 xfailed**（无构建产物时 39/4/1）。

### M3 数据所有权（2–3 人日）

- [x] 建 `migrations.py` + `schema_version`，把 4 处 `_init_db` 的 15 张表收进统一入口（表结构不变）。
- [x] 清掉 `store.py:1076` 的跨域查询，改调影视域接口。
- [x] 给 `album_client` 补契约测试（至少：列表、时间线、单张、404、超时）。
- [x] 写 §6.1 的所有权清单进文档，并在 CI 加一条"新 `CREATE TABLE` 必须登记"的检查。

验收：每张表有主；迁移可重复执行；跨域 SQL 归零；`album_client` 有测试。

**执行记录（2026-12-06）**

| 项 | 实际情况 |
|---|---|
| `migrations.py` | 5 个域（`core`/`album`/`movies`/`nodes`/`tasks`）16 张表；`apply(conn, domain)` 只建本域的表；`schema_version` 逐域记版本 |
| 表结构 | 纯搬家。`before/after` 的 `sqlite_master` 逐条比对，差异只有 DDL 缩进；另加 `tests/fixtures/album_schema_v1.json` 黄金快照逐列/逐索引/逐外键锁定 |
| 存量库 | 13 个 `photos` 列 + `libraries.source_kind` 的补齐从 `store.py` 移入 `migrations.POST["album"]`，`movies.category_override` 同理；老库升级有专门用例 |
| 跨域查询 | `store.py` 不再读 `movie_libraries`，改为装配层注入 `movie_store.list_library_roots`（`extra_routes.py:160`）。**未注入时按"没有影视库"处理，不回退读表** |
| 契约测试 | 12 条，用 `TestClient` 把真实 FastAPI 应用挂到 `httpx.get/post` 上——断言的是真 URL + 真路由 + 真数据，不是 mock |
| **计划外发现** | `album_client.health()` 在未配置时返回 `configured=False` 而不抛异常，但其余方法都抛 `RuntimeError`；两种风格并存，已在测试里分别钉住，未统一（改动会影响 3D 工作台的错误提示文案） |
| **计划外发现** | `store._init_db` 里的 `ALTER TABLE photos` 依赖"先建表后加列"的顺序；如果只把 DDL 搬走、把 ALTER 留在原地，新建库会因为列已存在而报错。所以 DDL 与补齐钩子必须一起搬 |
| 未做 | 拆库（每域一个 `.db`）。跨库事务成本高于收益，所有权靠代码约束而非文件系统；见 `docs/15` §6 |
| 基线 | 本机 65 passed / 3 skipped / 1 xfailed，CI 口径 64/4/1（无构建产物 63/5/1），新增 25 条 |
| 部署 | 2026-12-06 **09:04:43 CST** 重启 8810（PID 402614，版本 1.4.15，部署总耗时 26.2s）。生产库 `schema_version` 5 个域均为 1，`applied_at` = 09:04:44 CST；photos 23,984 / movies 202 与备份一致，`integrity_check = ok` |

### M3.5 部署能力升级（1–2 人日，**新增，必须在 M4 之前**）

- [x] `deploy.py` 改为**目录枚举**而非白名单，上传前断言"本地模块数 = 远端模块数"。（`3a81fcc`）
- [x] 根目录推导改为显式查找（去掉对 `parents[1]` 层数的依赖，改以 `pyproject.toml` + `AGENTS.md` 为根标记）。
- [x] 新增 `scripts/deploy_studio3d.py`：`rsync` 仓库 → `/vol1/@appdata/spatial-3d-lab/`，带 md5 校验与回滚目录。（`10ba810`）
- [x] 记录 8090 的部署方式（当前无脚本，跑在用户 home），至少写清"改完怎么生效"。（`docs/14-deploy-runbook.md`）
- [x] 给 8765 加启动自检：venv 不存在时日志告警，而不是静默 `ModuleNotFoundError`。（`10ba810`）

验收：改一个模块名 → 部署 → 远端 `python -c "import ..."` 通过；8765 同步后 md5 一致；三处部署动作都有脚本或文档。

### M4 相册服务拆分与 NAS 收口（3–4 人日）

- [x] 先给 `rescan_libraries` 补黄金用例（`tests/test_rescan_golden.py`）：临时目录树 → 索引全表快照与增量重扫校验。
- [x] 按挂载（`album_mounts.py`）/ 扫描索引（`album_scanner.py`）/ 查询（`album_queries.py`）/ 查重与回收站（`album_duplicates.py`、`album_trash.py`）/ 产物（`album_artifacts.py`）/ 跨盘转移（`album_transfer.py`）拆分扁平协作者（A4），`AlbumStore` 原方法保留转发，核心文件从 2,666 行降至 ~500 行。
- [x] `/api/nas/*` 收口到 `apps/studio3d/src/spatial_lab/nas_adapter.py`（`NasPhotoAdapter`），启用 `album_api` 时全部读/浏览/缩略图走 8810 HTTP，保留离线 SMB 测试兼容回退。
- [ ] 确认离线调用方全部清理后，再彻底移除 `NasPhotoManager` 的直连实现。

验收：`store.py` 降到 ~1,200 行；黄金用例全绿；旧接口响应 diff 为空。

### M5 共享媒体能力（2–3 人日）

- [x] `packages/media_core`：日期归一化、编号识别、噪音清洗、标题解析、NFO 生成（纯函数）。
- [x] `packages/media_clients`：TMDB 客户端（注入 key/base_url，可 mock）、`album_client`。
- [x] 历史样例回归：同一输入在四个模块输出一致（`tests/test_media_core_and_clients.py`）。
- [x] 配置从模块全局改为显式注入（`scraper_and_subs.py` 的 `ScraperConfig`、`TmdbClient(api_key=..., proxy=...)`，去除源码硬编码 TMDB Key）。

验收：重复实现归零；共享库不依赖任何 Web 服务；测试不依赖真实 key。

### M6 服务现代化与统一前端（4–6 人日，可延后）

- [x] `media-organizer` 按路由从 `http.server` 迁 FastAPI，临时端口并行验证，保留旧入口。
      **2026-12-06 完成并上线**，执行记录见下方《M6 执行记录》。
- [x] 拆 `MoviesWallView.vue`（2,287 行 → 1,355 行状态编排 + `components/movies/` 9 个子模块）：工具栏/筛选/历史条/海报卡/详情舞台/待播/匹配/目录管理独立，并重整界面分级布局。
- [x] 拆 `ProVideoPlayer.vue`（2,173 行 → 1,300 行核心视频与字幕状态 + `components/player/` 设置面板/右键菜单/控制栏）：播放、控制、字幕、快捷键与浮窗逻辑解耦。
- [x] API 调用收敛到模块级客户端（`api/{http,albumApi,movieApi,hubApi,systemApi}.ts`，`api/client.ts` 统一聚合并保持兼容导出）。
- [ ] 8765 独立 venv，解除对相册 venv 的依赖。

**M6 执行记录（2026-12-06 10:44 首次上线，10:48:44 CST 归一化重部署为最终版本）**

| 项 | 结果 |
|---|---|
| 拆分 | `web_app.py` 606 行 → 入口 76 行；新增 `web_api.py`（路由/CORS/404）、`web_handlers.py`（业务，纯函数）、`aria2_service.py`、`pkg_path.py` |
| 兼容 | systemd `ExecStart` 一字未改；`web/index.html` 一字未改；字段、CORS、业务失败 200、非法 JSON 当空 body、404 形状全部保持 |
| 入口 | `python3 web_app.py --port 8090`（unit 不变），新增 `GET /api/health` 供部署验收 |
| 共享包 | `pkg_path.py` 统一解析 `media_core` 位置；部署时把 `packages/media_core` 落到服务目录下 `packages/`，`/api/parse_codes` 线上实测通过 |
| 部署 | 新增 `scripts/deploy_media_hub.py`（白名单同步、备份、md5、依赖自检、重启轮询、三层验收）；此前"没有脚本、靠手工 scp"的坑关闭 |
| 依赖 | `fastapi` / `uvicorn` 装到 b1ue 的 user site（`/usr/bin/python3` 受 PEP 668 管理，需 `--user --break-system-packages`），漏装时服务以 78 退出并打印修复命令 |
| 密钥 | 仓库版 `movie_downloader.py` 只读 `TMDB_API_KEY`；线上旧 key 迁入 root 所有、0600 的 systemd drop-in，**仓库无明文**；轮换仍需用户决策 |
| 测试 | `tests/test_media_hub_api.py` 38 条（契约）+ `tests/test_deploy_media_hub.py` 9 条（同步白名单）；本机 143 passed / 1 xfailed |
| 线上 | 8090 `active`，`NRestarts=0`，最终重启 `10:48:44 CST`（PID 477282），`/api/health` version=2.0.0 |

**后续补充（前端拆解与界面重排，2026-12-06）**：`HeaderNav.vue` 改为主模块 / 维护 / 系统分组导航；`MoviesWallView.vue` 拆出 `components/movies/*` 并重整双行工具栏与悬停卡片操作；`ProVideoPlayer.vue` 拆出 `components/player/*`；`api/client.ts` 拆为 `http` / `albumApi` / `movieApi` / `hubApi` / `systemApi`；仅 `8765` 独立 venv 仍待 NAS 联网条件成熟后推进。
8765 独立 venv 需联网装轮子（相册 venv 无 pip 权限、缺 plyfile），仍未解决。

### M7a 纯搬迁（1 人日，可提前到 M2 之后）

- [x] 按 §4.3 执行 `git mv`，包名不变、包内结构不变。
- [x] 改 `deploy.py` 的路径常量（若 M3.5 已做显式推导，此处应为零改动）。
- [x] 改 systemd unit 的 `PYTHONPATH`（`/vol1/@appdata/spatial-3d-lab/src` 不受影响，但要确认 `WorkingDirectory`）。
- [x] 改 README/文档中的路径引用。

验收：`git diff --stat -M` 全是 rename；测试结果与 M0 基线逐字一致；`curl :8765` 与 `:8810` 均 200。

**执行记录（2026-12-06）**

| 项 | 结果 |
|---|---|
| 搬迁规模 | 133 个 rename（132×R100 + `deploy.py` R098，后者只改注释） |
| `deploy.py` | **零逻辑改动**，只改注释——`lab_root()` 在 M3.5 已改为向上查找 `pyproject.toml` + `AGENTS.md` |
| systemd unit | 未改。`run_studio3d.sh` 的 `APP_ROOT` 是 NAS 绝对路径（`/vol1/@appdata/spatial-3d-lab`），与仓库结构无关 |
| 基线 | 83 passed / 3 skipped / 1 xfailed（搬迁前 82/3/1，多的 1 条是新加的远端布局用例）；模拟 CI 82/4/1 |
| 静态检查 | check_doc_links 49 条全通；check_schema_registry 5 域 16 表；ruff F821 全通 |
| 部署干跑 | 相册 17 模块 + 共享包 8 个，远端 import 通过；3D 同步清单 25 文件，落点 `src/` + `packages/` + `viewer/` |

**两个计划外发现**

1. **`SYNC_DIRS` 不能直接改路径。** `deploy_studio3d.py` 原本用 `p.relative_to(REPO_ROOT)` 当归档内路径，搬迁后照搬会让源码落到 `REMOTE_ROOT/apps/studio3d/src/...`，而 `run_studio3d.sh` 的 `PYTHONPATH=src:packages` 找不到——**md5 校验、备份、重启全都"成功"，服务起来 ModuleNotFoundError**。改为 `(仓库内源, 归档内落点)` 二元组，并加用例 `test_studio3d_payload_keeps_remote_layout_out_of_repo_structure` 钉住。
2. **8765 线上仍是 M4 之前的代码。** `deploy_studio3d.py --check` 报 `nas_adapter.py` 与两个共享包在远端缺失。M4/M5/M6 只部署过 8810，3D 侧从未同步。M7a 部署时会一并带上（会重启 8765）。

**层数耦合（已在 M7b 消除）**：原先 `api_app.main()` 在没设 `SPATIAL_LAB_ROOT` 时用 `parents[2]` 反推项目根，`run_studio3d.sh` 自己算 `APP_ROOT` 却不导出。现改为 `run_studio3d.sh` 的 `exec env` 带上 `SPATIAL_LAB_ROOT="${APP_ROOT}"`，Python 侧统一走 `spatial_lab/paths.py:app_root()`（环境变量 → 标记文件向上找 → 旧层数兜底），并由 `tests/test_app_root.py` 的 7 条用例钉住。

### M7b 内部重排（2–3 人日，最后）

- [ ] `apps/album` 内部按前缀分层（`domain_*.py` / `repo_*.py`），仍保持扁平。
- [ ] `apps/studio3d/src` 拆 core / pipeline / workstation。
- [ ] 前端按模块组织目录（若 M6 未做则合并进来）。

---

## 8. 依赖与工期

```mermaid
flowchart LR
    M0 --> M1 --> M2 --> M3 --> M35[M3.5 部署能力]
    M35 --> M4 --> M5
    M2 --> M7a
    M5 --> M6 --> M7b
    M7a --> M7b
```

| 阶段 | 人日 | 累计 |
|---|---:|---:|
| M0 基线 | 1 | 1 |
| M1 文档 | 1 | 2 |
| M2 卫生 | 2 | 4 |
| M3 数据边界 | 2–3 | 6–7 |
| M3.5 部署能力 | 1–2 | 7–9 |
| M4 相册拆分 | 3–4 | 10–13 |
| M5 media_core | 2–3 | 12–16 |
| M7a 纯搬迁 | 1 | 13–17 |
| M6 现代化 | 4–6 | 17–23 |
| M7b 内部重排 | 2–3 | 19–26 |

**分期建议**：第一批 M0–M3.5（7–9 人日），全部可逆；验收后再决定是否进 M4。

---

## 9. AI Agent 协作规范（写入 `AGENTS.md`）

**改前**：读 README + 索引 + 目标模块文档；`git status --short` 识别用户改动；确认属于哪个模块；确认是否触及 API / Schema / 部署 / 目录。

**改中**：一次只改一个边界；不为整洁做无业务价值的搬迁；不跨服务读私有表；不在模块全局存可变配置；不提交真实 key；不手改构建产物；兼容接口必须留迁移路径。

**改后**：跑对应测试；涉及 API 跑集成；涉及前端跑 `vue-tsc` + build；涉及 Schema 验证前后结构与行数；涉及部署验证启动、健康、日志、重启；更新文档与 CHANGELOG；提交前列出变更文件、命令、结果、未解决风险。

**特别条款**：
- 文档与现场冲突时，**以现场为准**，并立即改文档。
- 改 `src/` 后必须同步 `/vol1/@appdata/spatial-3d-lab/`，否则 8765 跑的是旧代码。
- 新增后端模块必须同时登记 `SERVER_PY`（M3.5 前）或确认目录枚举生效（M3.5 后）。

---

## 10. 风险登记

| 风险 | 概率 | 影响 | 控制 | 回滚 |
|---|---|---|---|---|
| 拆 store 后部署不生效 | 高 | 高 | M3.5 前置 + 上传断言 + 远端 import 自检 | 回退上一版模块文件 |
| 8765 与仓库失同步 | 中 | 中 | `deploy_studio3d.py` + md5 校验 | 恢复上一份镜像目录 |
| 相册卸载导致 8765 失效 | 低 | 高 | M3.5 文档化 + 启动自检；M6 独立 venv | 重建 venv |
| 数据库备份抓到 0 字节 `album.db` | 中 | 高 | 备份脚本硬编码 `album_app.db` + `.backup` | 用 `-wal` 合并恢复 |
| key 已在历史中 | 已发生 | 中 | M2 轮换 + 环境变量 | 旧 key 作废 |
| 目录搬迁打断 unit | 中 | 高 | M7a 单独提交 + `curl` 验收 | 回退该 commit |
| 前端拆分引入回归 | 中 | 中 | 先补 e2e/截图基线，再拆 | 回退模块 |

---

## 11. 验收标准

### 产品
- [ ] README 与导航统一为"飞牛 NAS 媒体中心"。
- [ ] 四个一级模块边界清晰；3D Lab 不是其他模块的基础依赖。
- [ ] 核心功能不依赖 Mac 算力在线。

### 架构
- [ ] 四服务的端口、进程、代码位置、数据位置、启动方式有唯一可信文档（§2.1 可直接用）。
- [ ] Portal 明确为 `fnos_hub`，不再新建。
- [ ] 15 张表有主；跨域 SQL 归零。
- [ ] 三条隐藏耦合全部消除或有显式说明与自检。

### 工程
- [ ] 依赖可复现（含 `numpy`）；lockfile 存在。
- [ ] CI 三命令可跑；测试有真实基线。
- [x] 首方代码有日志（`spatial_album` 已在 `app.py` / `album_scanner.py` / `movies.py` / `scraper_and_subs.py` / `tasks_mgr.py` 接入 `logging`，覆盖扫描、刮削、任务三条主链路）。
- [ ] 无明文 key；`config.json` 不再被跟踪。
- [ ] 构建产物不在 Git 中形成第二真相。

### 部署
- [ ] 三条部署通道（album / studio3d / media-organizer）都有脚本或明确步骤。
- [ ] 改一个模块 → 部署 → 远端 import 通过。
- [ ] NAS 重启后四服务自启；`systemctl` 无 failed 残留单元。
- [ ] 数据库备份与恢复演练各做过一次，有记录。

### AI-Ready
- [ ] 新 Agent 仅凭仓库能回答：项目是什么、四服务在哪、怎么起、怎么测、怎么部署、改哪里不能碰。

---

## 12. 第一批任务（可直接执行）

### T0-01 冻结与备份（30 分钟）

```bash
cd G:/code/backend/spatial-3d-lab
git bundle create ../spatial-3d-lab-$(date +%F).bundle --all
git bundle verify ../spatial-3d-lab-$(date +%F).bundle
git status --short > ../baseline-status.txt
git rev-parse HEAD >> ../baseline-status.txt
```

### T0-02 环境与基线（1 小时）

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -U pip
.venv/Scripts/pip install -e ".[imaging,api,dev]" numpy
.venv/Scripts/python -m pytest -q 2>&1 | tail -30
cd apps/album/frontend && npm ci && npm run build
```

### T0-03 现场核对（20 分钟，只读）

```bash
ssh b1ue@192.168.68.146 'ss -ltn | grep -E ":(8810|8899|8090|8765)"; \
  systemctl is-active spatial-3d-lab fnos-media-hub fnos-apps-autostart; \
  systemctl cat spatial-3d-lab.service | grep -E "ExecStart|PYTHONPATH"'
```

### T0-04 数据库备份（10 分钟）

```bash
ssh b1ue@192.168.68.146 'sudo -n true 2>/dev/null || echo "需要 root 密码"'
```

以 root 执行备份（不要直接 `cp` 主库）：

```bash
sqlite3 /vol1/@appdata/spatial_album/album_app.db ".backup /vol1/@appdata/spatial_album/backup-$(date +%F).db"
```

### T0-05 文档骨架（2 小时）

`README.md`、`AGENTS.md`、`docs/README.md`（索引）、`docs/09` 补运行时拓扑。

### T0-06 部署能力改造（M3.5，1–2 天）

`deploy.py` 目录枚举 + 断言；`deploy_studio3d.py`；8765 启动自检。

---

## 13. 证据索引

| 结论 | 证据 |
|---|---|
| Portal 已存在 | `fnos_hub/app/server/app.py:44-47`、`:621` |
| 部署白名单 | `deploy.py:52-62`、`:238` |
| 根目录推导 | `deploy.py:31-32` |
| 启动与 venv | `cmd/main`（`PYTHONPATH`、`-m spatial_album.app`、`requirements.txt`） |
| 应用 id | `manifest:1`、`cmd/main:4` |
| 跨域 SQL | `store.py:1076`（M3 已删，改为 `extra_routes.py:160` 注入） |
| schema 归属 | `spatial_album/migrations.py:32` `DOMAIN_TABLES`、`scripts/check_schema_registry.py` |
| 相册反代 8090 | `extra_routes.py:28`、`:711` |
| 3D 直连 NAS | `nas_photos.py:1126`、`:1186` |
| 硬编码 key | `store.py:484`、`scraper_and_subs.py:19`、`movie_downloader.py:41`、`scrape_movies.py:25` |
| 现场拓扑 | 2026-12-06 08:2x ssh 只读采集（§2.1） |
| 完整审计 | `docs/10-architecture-audit-2026-12.md` |
| V2.0 评审 | `docs/12-plan-v2-review.md` |

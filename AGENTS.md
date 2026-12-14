# AGENTS.md · 在本仓库工作前先读这一页

本仓库是**飞牛 NAS（fnOS）媒体中心**，外加一个 3D 重建工作台。四个服务同机运行，
其中三个由本仓库的代码驱动，各自有独立的部署路径与重启方式。

先读 [`docs/README.md`](docs/README.md) 找文档，再读 [`docs/14-deploy-runbook.md`](docs/14-deploy-runbook.md) 了解怎么让改动生效。
架构现状与已知问题见 [`docs/10-architecture-audit-2026-12.md`](docs/10-architecture-audit-2026-12.md)，
整改计划见 [`docs/飞牛NAS媒体中心_整体架构调整与全量整改实施计划_V2.1.md`](docs/飞牛NAS媒体中心_整体架构调整与全量整改实施计划_V2.1.md)。

## 1. 四个服务（同一台 NAS，hostname `grey`）

| 服务 | 端口 | 代码 | 进程/单元 | 重启 |
|---|---:|---|---|---|
| 空间相册（主产品） | 8810 | `apps/album/` | `cmd/main` → `-m spatial_album.app` | `appcenter-cli stop/start spatial_album` |
| 综合运维外壳（Portal） | 8899 | `apps/hub/` | `fnos-apps-autostart` | `systemctl restart` |
| Media Hub 搜片下载 | 8090 | `services/media-organizer/` | `fnos-media-hub.service` | `systemctl restart fnos-media-hub` |
| 3D 工作台 | 8765 | `apps/studio3d/src/spatial_lab/` + `apps/studio3d/viewer/` | `run_studio3d.sh` → `-m spatial_lab.api_app` | `systemctl restart spatial-3d-lab` |

> **8090 已迁 FastAPI（M6）**：`web_app.py` 仍是入口、`web_app.py --port 8090` 仍是 unit 的
> `ExecStart`（没动 unit），但部署**必须**走 `python scripts/deploy_media_hub.py`——手工 scp
> 单文件已经造成过 5 个模块漂移。服务用 `/usr/bin/python3`，`fastapi`/`uvicorn` 装在 b1ue
> 的 user site（PEP 668，见 `docs/14` §4）；TMDB key 在 systemd drop-in 里，不在仓库。

`fnos_hub` 不是"外壳"而已：它的 `PROXY_TARGETS` 已把 album/media/3d 反代到 8810/8090/8765，
`/p/album|media|3d` 就是统一入口。**不要再新建一个 Portal 应用**。

## 2. 铁律（改之前先确认，改错了会丢数据或部署失败）

1. **`apps/album/manifest` 的 `appname = spatial_album` 不能改。**
   它决定数据目录 `/vol1/@appdata/spatial_album/`，里面有 23,984 张照片索引与 202 部影片。
   改 app id = 换数据目录 = 丢库。
2. **相册包内结构不能重排。** `manifest` / `cmd/main` / `app/server/spatial_album/` / `config/`
   是飞牛平台约定，`cmd/main` 用 `PYTHONPATH=$APP_ROOT/server` 启动，并从包内
   `app/server/requirements.txt` 建 venv。只允许整包搬迁，不允许改成 `api/domain/repositories`。
3. **`outputs/` 必须留在仓库根。** `deploy.py` 从 `lab_root()/outputs/catalog/nas_config.json`
   读 SSH 地址；`catalog.py`、`job_manager.py` 也往这里写。
4. **`viewer/` 必须与 `src/` 同级。** 即 `apps/studio3d/{src,viewer}` 这样的相对位置。
   根目录解析统一在 `spatial_lab/paths.py:app_root()`：`SPATIAL_LAB_ROOT` 环境变量优先，
   否则向上找同时含 `src/spatial_lab` 与 `viewer/index.html` 的目录（M7b 起不再数层数）。
   `run_studio3d.sh` 用 `$APP_ROOT` 并把同一个值导出给进程。
   **只动其中一个就会 404**（API 仍可用，所以不会在测试里暴露）——`tests/test_app_root.py` 钉住了这条。
5. **不要手改版本号。** 相册版本号由 `deploy.py` 基于 Git Tag（`vX.Y.Z`）自动递增，并在上传归档时注入远端 `spatial_album/VERSION`（`app.py` 运行期动态读取），验证通过后自动打 Tag，不再改脏本地文件或产生额外 `chore(release)` 提交；仅打包 `.fpk` 时用 `deploy.py --sync-files` 同步 `VERSION`/`manifest`/`package.json`。
6. **不要 `cp` 数据库。** 库在 WAL 模式，直接拷贝会丢最近写入。用
   `sqlite3 ... ".backup"`（见 `docs/14` §6）。
7. **8765 借用相册的 venv**（`/vol1/@appdata/spatial_album/.venv`）。相册卸载/重装会带走它，
   8765 随即起不来——`run_studio3d.sh` 会把这句话写进日志。

## 3. 验证（改完必跑，别凭感觉）

```bash
# 后端：260 passed 是装齐 torch+plyfile、前端产物已构建时的本机基线（2026-12-13 实测，含 HLS/硬解/多屏相关 21 条；零字节用例已按实现语义修正，无 xfail）
# 缺 torch 或没构建 UI 会显示为 skipped，先确认是不是环境问题再怀疑代码
py -3.12 -m venv ../_venv-s3l          # 建在仓库外，避免污染工作区
../_venv-s3l/Scripts/pip install -e ".[imaging,ply,api,dev]" \
    --index-url https://pypi.org/simple
../_venv-s3l/Scripts/python -m pytest -q

# 前端：类型检查 + 构建（产物被 gitignore，不会污染工作区）
cd apps/album/frontend && npm ci && npm run build

# 文档链接 / schema 归属
python scripts/check_doc_links.py
python scripts/check_schema_registry.py

# 未定义名 / 重复定义（拆分模块后必跑，见下面「漏 import」那条）
ruff check --select F821,F811,F822,F823 apps packages services scripts tests

# 部署前只读检查（不改任何东西）
python apps/album/scripts/deploy.py --check-only
python scripts/deploy_studio3d.py --check
```

**拆分模块时最容易犯的错：漏 import。** 静态 import 检查（pytest 收集）只覆盖
被 import 的模块，函数体里用到的名字要真的执行到才会炸。M4 拆 `store.py` 时
`import json` 丢了，而 `get_settings()` 里 `json.loads` 只在"库里已有设置"时才
走到——测试库全是空的，78 条全绿，生产一启动就 NameError，8810 直接起不来。
`ruff --select F821` 是不执行代码就能抓这类问题的唯一便宜办法，已进 CI。

**判断标准：新增失败才是回归。** 三种非失败状态：

| 状态 | 含义 |
|---|---|
| `skipped`（0～5 条） | 4 条需要 `torch`：高斯预览 2 条 + `test_rdna4_gemm_patch.py` 整模块 1 条（函数内/模块级 `importorskip`），运镜导出 1 条（`requires_render`，本机有 torch+plyfile 即可，**Mac 不再影响**——`SPATIAL_LAB_MAC_HOST=nonexistent.invalid` 实测仍是 260 passed）；还有 1 条 UI 服务用例，**没有前端构建产物时跳过**（先 `npm run build` 就会跑）。本机全齐时 **0 skipped** |
| `xfailed` | 无。历史遗留的零字节用例（`test_magic_byte_mismatch_decoding_and_zero_byte_guard`）已按实现语义修正：0 字节文件由扫描守卫跳过、不入库；非空损坏文件入库后缩略图降级为占位 SVG（200）、view 返回 400。见 `docs/13` §3.1 |
| `warnings`（1 条） | `starlette.testclient` 的 httpx 弃用提示，上游问题 |

四种合法基线（取决于「有没有前端构建产物」×「有没有 torch+plyfile」）。下表按 260 的本机基线换算，
CI 具体数字以 `.github/workflows/ci.yml` 输出为准。

| 构建产物 | torch+plyfile | 结果 |
|---|---|---|
| 有 | 有 | `260 passed`（本机全环境，实测） |
| 有 | 无 | `256 passed / 4 skipped`（**CI 走这条**，CI 先构建再跑测试） |
| 无 | 有 | `259 passed / 1 skipped` |
| 无 | 无 | `255 passed / 5 skipped` |

`SPATIAL_LAB_MAC_HOST=nonexistent.invalid pytest -q` 实测仍是 260 passed——Mac 可达性已不是 skip 条件。

CI 在 `.github/workflows/ci.yml`，三个作业：pytest（py3.11 + 3.12，含 schema 归属检查）、前端构建、文档链接与换行符。

## 4. 依赖声明

`[project].dependencies` 现在有 `numpy`（`gaussian_preview.py` 是模块级 import，不是可选能力）。
extras：`imaging`（pillow + pillow-heif）、`ply`（plyfile）、`api`、`dev`。

**`torch` 刻意不声明**——wheel 随 CPU / CUDA / ROCm / MPS 而变，写死会让 pip 拉一个跑不起来的版本，
由使用方按平台自行安装；缺失时相关用例 skip。`media-organizer` 的依赖在它自己的 `requirements.txt`。
`requirements.lock.txt` 是本地 Windows/py3.12 的快照，CI 不读它。

## 5. 改代码时遵守的约定

- **保持扁平模块。** 相册后端是 `app/server/spatial_album/*.py` 平铺，`deploy.py` 按目录枚举
  `*.py` 上传；新增模块直接放进去就会被发布，**不需要登记**（旧的白名单 `SERVER_PY` 已删除）。
- **不要新增直连 NAS 的代码。** `apps/studio3d/src/spatial_lab/nas_photos.py` 的 SMB/SSH 直读是待收口的旧路径
  （M4 已加 `nas_adapter.py` 收口，直连实现本身还没删，离线场景仍在用）。
  新功能走相册 HTTP API：`packages/media_clients/album_client.py`（`spatial_lab.album_client` 是薄转发）。
- **schema 有单一入口。** 4 个类共用 `album_app.db`，但建表只在
  `spatial_album/migrations.py` 里发生（`DOMAIN_TABLES` 声明归属，`DDL` 存语句）。
  新增表**必须**先登记 `DOMAIN_TABLES`，否则 `scripts/check_schema_registry.py` 报错。
  跨域要数据就调对方的方法，**不要读对方的表**——`store.py` 曾经直接
  `SELECT ... FROM movie_libraries`，M3 已改为注入 `movie_store.list_library_roots`。
  细则见 [`docs/15-data-ownership.md`](docs/15-data-ownership.md)。
- **日志现状是 0 条 `logging`、162 处 `except Exception`。** 新增代码不要继续吞异常；
  统一日志是计划里的独立批次，别顺手大改。
- **不要硬编码密钥。** 代码侧已清干净（M5/M6），配置走 `ScraperConfig.from_settings()` /
  `DEFAULT_SETTINGS` 注入。`tests/test_media_core_and_clients.py` 里有全仓哨兵，会拦下
  "含 tmdb 的 32 位十六进制字面量"和"`TMDB_API_KEY` 非空兜底"。
  ⚠️ **旧 TMDB key 仍在 3 次历史提交里**（`742635c` / `09a5cc2` / `1cc6d3c`），
  必须去 TMDB 后台重置；重置后同步改设置里的值，否则刮削继续用旧 key。
- **前端**：`apps/album/frontend/`，Vue 3 + TS + Vite。构建产物写入
  `app/server/spatial_album/static/`，`index.html` 由后端实时读取（已加 `no-store`）。
  `static/index.html` 与 `static/assets/` **已移出版本控制**（`.gitignore`），
  由 `npm run build` 生成、由 `deploy.py` 上传；`static/splat_viewer.html` 是手写页面，仍在库里。
  也就是说：新克隆的仓库没有可用的 UI，先构建再启动，或直接用 `deploy.py`（它默认先构建）。
  `MoviesWallView.vue`（2,287 行）与 `ProVideoPlayer.vue`（2,173 行）是已知巨型组件，
  改它们之前先想清楚边界，别在里面继续堆逻辑。

## 6. 改完必须同步的文档

| 改了什么 | 必须更新 |
|---|---|
| 部署方式、端口、启动命令、单元文件 | `docs/14-deploy-runbook.md` |
| 相册 HTTP API 的路径/参数/响应 | `docs/09-fnos-album-app-and-api.md` §3 |
| NAS 直连路径、产物映射、历史库 | `docs/08-nas-photos-and-history.md` |
| 3D 方案、CLI 命令 | `docs/01`–`docs/07` 对应篇 |
| 表结构、表归属、跨域访问 | `docs/15-data-ownership.md`（并更新 `tests/fixtures/album_schema_v1.json`） |
| 架构决策、边界调整 | 追加到 `docs/10` 或计划文档，不要只写在提交信息里 |

## 7. 提交

- 一个提交只改一个边界；结构搬迁与逻辑改动**分开提交**，否则 `git diff -M` 看不出是搬家还是改逻辑。
  schema 变更（建表/加列/改类型）也单独一次提交，并写清"改了哪张表、为什么"。
- 提交信息用中文，首行 `type(scope): 摘要`，正文写"为什么"和"怎么验证的"。
- 不提交大文件与生成物：`models/`、`outputs/`、`vendor/`、`datasets/`、
  `static/index.html`、`static/assets/` 已在 `.gitignore`。
- `*.sh` / `*.service` / `cmd/main` 由 `.gitattributes` 钉为 LF。**CRLF 会让 shebang 变成
  `#!/bin/sh\r`，报错是 `bad interpreter`**，别去改这条规则。

# 11 · 修改计划（rev.2 · 按「飞牛媒体中心为主产品」重排）

> **已归档（2026-12-06）**：本文件的批次划分已被 `docs/飞牛NAS媒体中心_整体架构调整与全量整改实施计划_V2.1.md` 取代。
> 保留原因：B0–B9 的任务级细节（文件 / 改法 / 验证 / 回滚）仍可作执行参考；但**结构方案与顺序以 V2.1 为准**。
> 已知偏差：本文件把「纯搬迁」与「内部重排」合进 B1，且未覆盖 8765 的第三份源码副本与 venv 耦合。
> **路径说明**：文中 `fnos-apps/spatial_album`、`src/spatial_lab`、`viewer/` 等是搬迁前的位置。
> M7a 已完成搬迁（`apps/album`、`apps/studio3d/src/spatial_lab`、`apps/studio3d/viewer`），
> 本文路径按原样保留，换算见 [`docs/14`](./14-deploy-runbook.md) §1。

> 依据 [`docs/10-architecture-audit-2026-12.md`](./10-architecture-audit-2026-12.md)。
> rev.1 把仓库当成「3D Lab 带两个附属应用」来排，与你的定位相反。rev.2 先定结构，再定重构。
> 本文件只定计划，不含代码改动。每条任务给四件事：**动哪个文件 / 改成什么 / 怎么验证 / 怎么回滚**。

---

## 零、定位变更带来的三个结论

| # | 结论 | 依据 | 对计划的影响 |
|---|---|---|---|
| 1 | **主产品是媒体中心（8810），3D 工作台（8765）是能力之一** | `apps/album` 是唯一注册在飞牛应用中心、有完整 UI/API/影视/刮削的服务；8765 只有 3D 生成与查看 | 目录、文档、命名都以媒体中心为主叙事；3D 从「仓库主角」降为 `services/studio3d` |
| 2 | **依赖方向需要反转** | 现在「媒体中心的客户端」`album_client.py` 住在 3D 包里（`src/spatial_lab/album_client.py`），即 3D 功能持有对主产品的契约 | 结构批次只搬位置；真正的拆包放在 B9（可选，见 T9.3） |
| 3 | **「小功能」体现在入口，不体现在进程合并** | 8810 依赖 fastapi/pillow/httpx（数十 MB）；8765 需要 numpy + 外部二进制（sharp/brush/colmap/vggt）与 GPU | 不把 8765 塞进 8810（见 §1.3），否则等于把 GPU 执行器搬到无 GPU 的 NAS |

---

## 一、目标结构

```
media-center/                         # 仓库根（本地目录名暂不改，见 D4）
├── apps/                             # 部署单元：飞牛应用包，内部结构由平台约定
│   ├── album/                        # ★ 主产品：媒体中心（8810）
│   │   ├── manifest                  #   appname 必须保持 spatial_album
│   │   ├── cmd/main                  #   平台入口（appcenter 调它）
│   │   ├── app/server/spatial_album/ #   FastAPI 服务（9 个模块）
│   │   ├── frontend/                 #   Vue 3 源码 → 构建进 static/
│   │   ├── config/  ICON*.PNG  VERSION
│   │   └── scripts/deploy.py         #   构建 → 上传 → appcenter 重启
│   └── hub/                          # 入口外壳（8899，iframe 内嵌 8810）
├── services/                         # 独立进程，可被 apps 调用
│   ├── media-organizer/              # 搜片下载 CLI + 8090 Web
│   └── studio3d/                     # 3D 工作台（8765）
│       ├── src/spatial_lab/          #   Python 包（包名不改，见 §1.4）
│       ├── viewer/index.html         #   零构建 WebGL2 查看器
│       ├── platforms/                #   macOS M4 / Windows ROCm 适配
│       └── scripts/                  #   colmap / rdna4 patch
├── packages/                         # 共享代码（当前为空；B9 起可放 media-client）
├── tests/                            # 跨应用测试（10 个文件）
├── docs/
├── samples/  models/  datasets/  outputs/  vendor/   # 数据目录留在根
├── pyproject.toml                    # 只打包 services/studio3d/src
└── README.md
```

### 1.1 旧 → 新 映射

| 现在 | 之后 | 说明 |
|---|---|---|
| `fnos-apps/spatial_album/` | `apps/album/` | **保持 2 层深度**，使 `deploy.py:31-32` 的 `parents[1]` 数学不变 |
| `fnos-apps/fnos_hub/` | `apps/hub/` | 同上 |
| `src/` | `services/studio3d/src/` | |
| `viewer/` | `services/studio3d/viewer/` | |
| `platforms/` | `services/studio3d/platforms/` | |
| `scripts/` | `services/studio3d/scripts/` | 现有 3 个文件全是 3D（colmap / rdna4） |
| `services/media-organizer/` | **不动** | 名字已准确；改名是无收益 churn |
| `tests/ docs/ samples/ outputs/ models/ datasets/ vendor/` | **不动** | 见 §1.2 |

### 1.2 三条不可动

1. **`apps/album/` 内部结构不可改**：`manifest` / `cmd/main` / `app/` / `config/` 是飞牛平台约定，只能整包搬，不能重排。
2. **`manifest` 的 `appname = spatial_album` 不能改**：应用数据目录是 `/vol1/@appdata/spatial_album/`，里面是 202 部影片的库。改 app id = 换数据目录 = 丢库。`display_name` 可以改（B2）。
3. **`outputs/` 必须留在仓库根**：`deploy.py:33` 读 `outputs/catalog/nas_config.json`（SSH 地址），`catalog.py` / `job_manager.py` / `album_client.py` 都往 `outputs/` 写。挪进 `studio3d` 会让部署脚本找不到配置。

### 1.3 为什么 3D 不并进 8810 进程

| 维度 | 8810（NAS） | 8765（工作站） |
|---|---|---|
| 运行依赖 | fastapi / uvicorn / pillow / httpx，数十 MB | numpy + 外部二进制 `sharp` / `brush` / `colmap` / `vggt`，GB 级 |
| 硬件 | NAS 无 GPU | ROCm（RX 9070 XT）/ MPS（M4） |
| 更新节奏 | 随 appcenter 打包（`deploy.py` 一次约 35 s） | 改代码重启即可 |

结论：「3D 只是一个小功能」应体现在**入口与文档主次**——媒体中心里一个「3D 工作台」Tab（已有 `Compute3DView.vue` + `/api/v1/nodes`），而不是把 GPU 执行器塞进 NAS 上的相册进程。

### 1.4 包名不改

`spatial_lab` 保持原名。重命名包要动 30 处 import、6 个测试文件、`pyproject`、`deploy` 注释，换不来任何功能收益。文档层面统一称「3D 工作台」，代码层面保留 `spatial_lab`。

---

## 二、开工前必须处理的三件事（路径已按新结构）

| # | 约束 | 证据 | 后果 | 处置 |
|---|---|---|---|---|
| 1 | **工作区未冻结** | `git status` 35 项未提交，其中 `store.py`(+1)、`app.py`(+18)、`extra_routes.py`(+18)、`scraper_and_subs.py`(+119) 正是 B5–B9 要改的文件 | 任何 `git revert` / `git checkout --` 都会连在途改动一起销毁 | B0 先提交基线 |
| 2 | **部署有硬编码白名单** | `apps/album/scripts/deploy.py:52` 的 `SERVER_PY` 只列 9 个模块，`:238` 按名单上传 | 新增模块漏登记 = NAS 上 `ImportError`，症状是「代码已替换但行为没变」 | 每新增模块同 commit 登记 + T0.5 断言测试 |
| 3 | **验证当前不可执行** | 无 venv、无 lockfile、`pyproject.toml:11` `dependencies=[]`；`numpy` 不在任何依赖清单，但 `gaussian_preview.py:16` 顶层 `import numpy` | 所有「验证通过」都是纸面结论 | B0 建 venv 并冻结基线数字 |

---

## 三、五个决策（已给默认值，不阻塞开工）

| 编号 | 决策 | 选项 | **默认** | 最晚决策点 |
|---|---|---|---|---|
| D1 | `/api/nas/*` 与 `NasPhotoManager` 的归宿 | A 适配层（保留 URL 换实现）／ B 直接删 | **A** | B9 开工前 |
| D2 | `media-organizer` 是否并入相册 | 并入／保持独立 + 显式契约 | **保持独立** | B8 开工前 |
| D3 | 是否允许建 venv 装依赖 | 允许／不允许 | **允许** | B0 |
| D4 | 仓库根目录改名（`spatial-3d-lab` → `media-center`） | 改／不改 | **不改**（会打断 IDE 工作区与 NAS 上 8765 单元的写死路径；要改就单独做一次，先改单元再改目录） | B1 前 |
| D5 | 3D 是否并入 8810 进程 | 并入／独立服务 | **独立**（理由见 §1.3） | — |

**D1 选 A 的理由**：`viewer/index.html` 有 8 处 `fetch('/api/nas/...')` 撑起「飞牛相册」面板，直接删等于删功能；而相册侧这 8 个端点**全部有对应物**（映射表见 T9.1）。「保留 URL、换实现」是唯一不需要动 182 KB 零构建查看器的路径。

---

## 四、批次总览

| 批次 | 目标 | 主要文件 | 预估 | 依赖 | 回滚粒度 |
|---|---|---|---|---|---|
| **B0** | 冻结基线 + 让验证可执行 | 无业务代码 | 1 h | — | 分支 |
| **B1** | **结构重组（纯移动，零逻辑改动）** | 122 个已跟踪文件（fnos-apps 96 / src 15 / platforms 7 / scripts 3 / viewer 1） | 3 h | B0 | 单 commit（`git mv` 保留历史） |
| **B2** | 定位改写（README / manifest / AGENTS / 文档索引） | 文档与元数据 | 3 h | B1 | 单 commit |
| **B3** | 配置与产物卫生 | config / key / static / 死链 | 2 h | B1 | 单 commit |
| **B4** | 消除过期实现（日期归一化） | `nas_photos.py` + 新 `photo_dates.py` | 1 h | B1 | 单 commit |
| **B5** | schema 单一所有者 | 新 `migrations.py` + 4 处 `_init_db` | 4 h | B3 | 单 commit |
| **B6** | 拆 `AlbumStore`（5 步） | `store.py` → 5 个协作者 | 1.5–2 d | B5 | 每步 1 commit |
| **B7** | 可观测性（日志） | 新 `logging_setup.py` + 4 个热文件 | 4 h | B5 | 单 commit |
| **B8** | 刮削去全局化 + 首批单测 | `scraper_and_subs.py` + `test_scraper.py` | 4 h | B7 | 单 commit |
| **B9** | NAS 双路径收口（需 D1=A） | `api_app.py` + `album_client.py` | 1 d | B8 | 环境变量开关 |
| B10 | 前端巨型组件拆分 | `MoviesWallView.vue` / `ProVideoPlayer.vue` | 2–3 d | — | 本轮不做 |

B0–B9 合计约 **4.5–5 个工作日**。**B1 必须在所有代码批次之前**：否则 B5/B6 拆出来的文件还要再搬一次，两次 diff 无法分辨「搬家」与「改逻辑」。

---

## 五、逐批任务卡

### B0 · 冻结与基线（1 h）

#### T0.1 提交在途改动（拆 3 个 commit）

```bash
# A：前端 24 个文件 + 构建产物
git add fnos-apps/spatial_album/frontend fnos-apps/spatial_album/app/server/spatial_album/static
git commit -m "chore(frontend): 影视墙/播放器重构、主题与滚动条组件、重新构建静态产物"

# B：后端与运维脚本
git add fnos-apps/spatial_album/app/server/spatial_album/*.py \
        fnos-apps/spatial_album/manifest fnos-apps/spatial_album/VERSION \
        fnos-apps/spatial_album/scripts docs/09-fnos-album-app-and-api.md
git commit -m "feat(album): 刮削源扩展、设置/任务路由调整、部署脚本与 appcenter 生命周期文档"

# C：诊断与计划
git add docs/10-architecture-audit-2026-12.md docs/11-refactor-plan.md
git commit -m "docs: 架构体检、修改计划"
```

**验收**：`git status --short` 无业务文件残留。
**注意**：`static/index.html` 与 `static/assets/*` 是构建产物，A 里先纳入；B3 再「停止跟踪」——先提交是为了让停止跟踪这一步本身可回滚。

#### T0.2 建 venv 并冻结基线

```bash
python -m venv .venv
.venv/Scripts/python -m pip install -U pip
.venv/Scripts/python -m pip install -e ".[imaging,api,dev]"
.venv/Scripts/python -m pip install numpy pillow-heif
.venv/Scripts/python -m pip install -r fnos-apps/spatial_album/app/server/requirements.txt
.venv/Scripts/python -m pytest -q
```

**产出**：`passed / failed` 数字填入附录 A。
**预期坑**：`numpy` 必须显式装（§0-3）；`test_spatial_album_app.py` 需要 `fastapi` + `PIL`；`paramiko` 是函数内 import（`nas_photos.py:1197`），不会阻塞收集。
**若出现既有失败**：**不修**，逐条登记为「基线失败」。后续每批只要求「不新增失败」。

#### T0.3 统一测试的 `sys.path`

新建 `tests/conftest.py`，把 `fnos-apps/spatial_album/app/server` 注入 `sys.path`；删掉 `test_spatial_album_app.py:13-18` 的 6 行 hack。
**验收**：`pytest --collect-only -q` 用例数不变。

#### T0.4 写死「不新增失败」门禁

在 `AGENTS.md`（T2.3）中明确：每批提交前跑 `.venv/Scripts/python -m pytest -q`，失败数必须 ≤ 附录 A 基线。

#### T0.5 新增部署白名单断言（5 行，防 §0-2）

`tests/test_deploy_manifest.py`：解析 `deploy.py` 的 `SERVER_PY`，断言 `spatial_album/*.py` 集合与名单完全相等。
B5–B6 会新增 6 个模块，漏登记一次就是一次 NAS 事故。

---

### B1 · 结构重组（3 h，零逻辑改动）

**唯一原则**：这个 commit 只允许出现「路径变了、内容没变」。任何一行逻辑改动都不许混进来。

#### T1.1 移动目录

```bash
mkdir -p apps services/studio3d
git mv fnos-apps/spatial_album apps/album
git mv fnos-apps/fnos_hub      apps/hub
git mv src        services/studio3d/src
git mv viewer     services/studio3d/viewer
git mv platforms  services/studio3d/platforms
git mv scripts    services/studio3d/scripts
```

**注意**：`fnos-apps/` 下若残留 `__pycache__` 等未跟踪目录，`rmdir fnos-apps` 会失败；先 `git status` 确认，再手工删空目录。

#### T1.2 `pyproject.toml` 两处

```toml
[tool.setuptools.packages.find]
where = ["services/studio3d/src"]

[tool.pytest.ini_options]
pythonpath = ["services/studio3d/src"]
```

#### T1.3 新增 `paths.py`，让 `viewer/` 与 `outputs/` 分家

问题：`create_api_app(project_root)` 用同一个 `root` 既找 `root/viewer/index.html`（:635），又找 `root/<rel>` 提供 `/files/`（:629）。搬完之后 viewer 在 `services/studio3d/`、outputs 在仓库根，一个 root 服务不了两边。

做法：
1. 新建 `services/studio3d/src/spatial_lab/paths.py`：
   ```python
   # 环境变量 SPATIAL_LAB_ROOT 优先 → 向上找 .git / pyproject.toml → 兜底 parents[3]
   PROJECT_ROOT: Path          # 仓库根，给 outputs/ samples/ 用
   FEATURE_ROOT = PROJECT_ROOT / "services" / "studio3d"   # 给 viewer/ 用
   ```
2. `create_api_app(project_root, job_manager=None, *, feature_root=None)`：`/` 用 `(feature_root or project_root) / "viewer" / "index.html"`；`/files/` 仍用 `project_root`。
   **默认值让现有测试零改动**（`test_viewer_server_lists_and_serves_ply` 传 `tmp_path`）。
3. `api_app.main()`（:654-655）与 `cli.py:163` 改为 `run_api_server(PROJECT_ROOT, feature_root=FEATURE_ROOT)`；`run_api_server` 签名同步加参数。

#### T1.4 测试里的 3 处写死路径

| 文件:行 | 现在 | 改为 |
|---|---|---|
| `tests/test_spatial_album_app.py:14` | `parents[1] / "fnos-apps" / "spatial_album" / "app" / "server"` | `parents[1] / "apps" / "album" / "app" / "server"` |
| `tests/test_spatial_album_app.py:699` | `parents[1] / "viewer" / "index.html"` | `parents[1] / "services" / "studio3d" / "viewer" / "index.html"` |
| `tests/test_rdna4_gemm_patch.py:9` | `parents[1] / "scripts"` | `parents[1] / "services" / "studio3d" / "scripts"` |

`apps/album/scripts/deploy.py:31-32` **不用改**：`APP_DIR.parents[1]` 在新旧结构下都指向仓库根（因为都是 2 层深度）。这是选 `apps/album` 而不是 `apps/media/album` 的原因。

#### T1.5 文档与注释里的路径

```bash
grep -rn "fnos-apps/\|src/spatial_lab\|\./viewer/\|^├── scripts/" README.md docs/ apps/ services/
```
逐条替换为 `apps/album/`、`services/studio3d/src/spatial_lab/`、`services/studio3d/viewer/`。
**注意**：`docs/08`、`docs/10` 是历史文档，**不改路径**，只在其顶部加一行「路径以 rev.2 结构为准，见 docs/11 附录 B」——改历史报告会让它对不上当时的证据行号。

#### T1.6 仓库外的三处（必须人工确认，否则 8765 起不来）

| 位置 | 现状 | 改为 |
|---|---|---|
| NAS `/etc/systemd/system/spatial-3d-lab.service` | `Environment=PYTHONPATH=/vol1/@appcenter/spatial-3d-lab/src` | `.../services/studio3d/src` |
| NAS `/usr/local/sbin/fnos-apps-autostart` | 若写死 `src` 路径 | 同步 |
| Windows 工作站启动脚本/快捷方式 | `PYTHONPATH=src` | `services\studio3d\src` |

验证：`systemctl restart spatial-3d-lab && curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8765/` 应为 200。
**若 8765 只跑在工作站**，则只改本机启动方式，NAS 上那两项跳过。

#### T1.7 等价性验收（这是 B1 的唯一验收标准）

```bash
git diff --stat -M | grep -v "=>"      # 期望为空：全是 rename，没有内容改动
.venv/Scripts/python -m pytest -q      # 结果必须与附录 A 基线逐字一致
.venv/Scripts/python -m spatial_lab.cli env-check    # 冒烟
```

任何一条不满足 → `git reset --hard` 回 B0 的 commit，重做。
**回滚**：单 commit `git revert`（rename 全部可逆）。

---

### B2 · 定位改写（3 h）

| 任务 | 文件 | 具体改动 | 验证 |
|---|---|---|---|
| T2.1 | `README.md` | 首段改为「部署在飞牛的媒体中心」；能力表 4 项（相册 / 影视墙 / 搜片下载 / 3D 工作台），3D 明确标「能力之一」；目录树换成 §1 的结构；末尾加文档索引 | 通读：第一屏能看出主产品是什么 |
| T2.2 | `apps/album/manifest` | `display_name` 空间相册 → 飞牛媒体中心；`desc` 重写（媒体中心 + 相册/影视/3D 产物）；`maintainer` 改。**`appname` 一个字都不能动** | `appcenter-cli list` 显示名变化，应用仍能启停 |
| T2.3 | `AGENTS.md`（新建） | 五段：①产品定位（媒体中心为主，3D 为能力）②可改区域 ③**依赖方向规则**（`apps/*` 不得 import `services/*`；共享走 `packages/*`）④必须同步的文档（manifest / README / docs 索引）⑤验证命令与「不新增失败」门禁 | 人工通读 |
| T2.4 | `docs/README.md`（新建） | 四组索引：产品与架构 / 部署与运维 / 能力分册 / 历史（08 legacy、10 体检、11 计划）。**不重命名现有文件**，避免断链 | 从 README 能两跳到达任一篇 |
| T2.5 | `docs/08` | 首行加 `> 状态：legacy（已被 09 取代；直连 NAS 路径的问题见 10-A1）` | — |
| T2.6 | `docs/09` | 追加「运行时拓扑」：4 进程端口表 + DB 归属表（11 张表 → 4 个所有者）+ 8090 桥接说明。**增量追加，勿覆盖未提交的 +109 行** | 对照 `deploy.py` / `manifest` |
| T2.7 | `docs/01` | 顶部加一行「本文只描述 3D 能力，产品定位见 README」 | — |

> **T2.2 的风险**：`display_name` 是用户可见变更（应用中心里的名字）。若你只想改文档不想动应用中心，把 `display_name` 留着，只改 `desc` 与 `maintainer`。

---

### B3 · 配置与产物卫生（2 h）

| 任务 | 文件 | 具体改动 | 验证 |
|---|---|---|---|
| T3.1 | `services/media-organizer/config.json` | `git mv` → `config.example.json`（清空敏感值）；新建 `config.json` 并加 `.gitignore`；`config_manager.py:15` 首次运行从模板复制 | 删 `config.json` 启动应自动生成 |
| T3.2 | 4 处硬编码 key | `store.py:484`、`scraper_and_subs.py:19`、`movie_downloader.py:41`、`scrape_movies.py:25` 的 `f090bb…0468` 改为空默认值，只从设置/环境读 | `grep f090bb` 无命中 |
| T3.3 | `static/` | `git rm --cached static/index.html static/assets/*`；`.gitignore` 加 `static/assets/`、`static/index.html`；**保留手写的 `splat_viewer.html`**。`deploy.py:183` 每次部署都会重建，故安全 | `npm run build` 后 `git status` 干净 |
| T3.4 | `services/media-organizer/README.md` | 6 个死链（`search.bat` / `run.bat` / `start_web.bat` / `movie.bat` / `run.ps1`）改为 `.py` 入口或删除 | `grep "\.bat"` 无命中 |
| T3.5 | `CHANGELOG.md`（新建） | 从 4 次提交 + `VERSION` 回填到 1.4.14，之后每批追加一行 | — |

> **T3.2 是本次新增发现**（`docs/10` 未收录）：同一个 TMDB key 硬编码在 4 个文件，已进入 3 次提交历史（`742635c` / `09a5cc2` / `1cc6d3c`）。
> 从工作区删除**不等于**从历史删除。若该 key 属于你的账号，请到 TMDB 后台重置；代码侧只保证「不再新增泄漏」。

---

### B4 · 消除过期实现（1 h，行为中性）

**现状**：`services/studio3d/src/spatial_lab/nas_photos.py:37` 的 `_normalize_photo_date` 是 `store.py:105` 的旧版本——少了 `mtime_epoch` 兜底，其余逐字符等价。

**做法**

1. 新建 `services/studio3d/src/spatial_lab/photo_dates.py`：`normalize_photo_date(date_time, file_path=None, file_name=None, mtime_epoch=None)` + `format_date_label` + `format_month_label`。实现以 `store.py:105-156` 为准，`mtime_epoch` 默认 `None` → **不改变现有输出**（本批只搬家，不改行为）。
2. `nas_photos.py` 删掉 `:30-90` 的三个正则与两个函数，改为 `from spatial_lab.photo_dates import ...`；调用点 `:703` `:956` `:959` `:975` `:1363` 签名不变。
3. 新建 `tests/test_photo_dates.py`（8 例）：EXIF 标准格式 / 斜杠格式 / `2025年04月02日` / `IMG_20260918_100000` / 无日期 / 非法月日 / mtime 兜底（传参才生效）/ 月份标签。

**不改 `store.py`**：跨可部署单元（工作站 8765 vs NAS 8810）共用代码需要 vendoring 或拆包，按 D2 在 B8 之后再定，本批不引入生成代码。

**验证**：`pytest tests/test_photo_dates.py tests/test_nas_and_catalog.py -q`
**回滚**：还原 `nas_photos.py` + 删新文件。

---

### B5 · schema 单一所有者（4 h）

**现状**：11 张表由 4 个类各自 `CREATE TABLE`；另有 13 条 `ALTER TABLE photos`（`store.py:311-328`）、1 条 `ALTER TABLE movies`（`movies.py:198`）、1 条 `ALTER TABLE libraries`（`store.py:307`），全靠 `PRAGMA table_info` 探测，**无版本号**。

**做法**

1. 新建 `apps/album/app/server/spatial_album/migrations.py`：
   - `SCHEMA_VERSION = 1`
   - `BASELINE_SQL`：11 张表 + 6 个索引的 `CREATE ... IF NOT EXISTS`（逐字搬运，不改结构）
   - `_ensure_column(conn, table, name, ddl)`：封装现有探测逻辑
   - `ADDITIVE_MIGRATIONS`：15 条 ALTER 按表归组，幂等
   - `ensure_schema(conn)`：基线 → 增量 → `PRAGMA user_version = SCHEMA_VERSION`
   - **旧库兼容**：`user_version == 0` 且 `photos` 已存在时不重建、只跑幂等增量，然后 stamp。NAS 上那个库正是这个状态。
2. `store.py:197-337`（141 行）→ `ensure_schema(self._connect())`；`movies.py:124-199`、`nodes.py:80`、`tasks_mgr.py:68` 同样处理。
3. 解耦 `store.py:1076` 的跨域查询：`AlbumStore.__init__` 增加 `movie_roots_provider: Callable[[], list[str]] | None = None`；`extra_routes.py:154` 建完 `MovieStore` 后 `store.bind_movie_roots(movie_store.list_root_paths)`；未绑定时保留旧 SQL 并 `logger.warning` 一次（一版后删）。
4. 新建 `tests/test_migrations.py`：空库建表快照 / 旧库升级后快照不变 / 重复调用幂等。

**必须同 commit**：`deploy.py:52` 加 `"migrations.py"`（T0.5 的断言会失败提醒你）。

**验证**：`pytest tests/test_migrations.py tests/test_spatial_album_app.py -q`；起服务后 `PRAGMA user_version` 为 1。
**回滚**：还原 4 文件 + 删 `migrations.py`（DB 只多了 `user_version`，无害）。

---

### B6 · 拆 `AlbumStore`（1.5–2 d，5 步）

#### 前置：安全网（必须最先做）

`tests/test_rescan_golden.py`：构造 8 个文件的临时目录树（JPG+ORF 配对 / 单 ORF / live photo 的 mp4+jpg / 含 `.nfo` 的目录 / 隐藏文件 / 0 字节文件 / `@eaDir` 忽略目录 / `2025年04月02日` 中文目录），跑 `rescan_libraries()`，对 `photos` 全表快照断言（`file_path` `media_kind` `has_paired_primary` `paired_raw_count` `year_month` `photo_day` `trashed`）。

没有这个用例，后面 5 步都是在没有安全网的 2 787 行上做手术——而 `rescan_libraries` 单函数就有 269 行。

#### 拆分顺序（每步 1 commit；`AlbumStore` 保留同名转发方法，调用方零改动）

| 步 | 抽出模块 | 源码范围（`store.py`） | 行数 | 依赖 |
|---|---|---|---:|---|
| 1 | `MountManager` | 679–935 `list_mounts` … `_remount_saved_mounts` + `mounts_dir` | 257 | 无（`__init__:186` 的调用一起搬） |
| 2 | `TrashService` | 2236–2492 `_trash_target_for_file` … `clear_pending_ro_deletes` | 257 | 无 |
| 3 | `ArtifactService` | 2496–2687 `save_artifact` … `_serialize_artifact_row` | 192 | 无 |
| 4 | `PhotoQuery` | 1471–1918 `_build_photo_where` … `_format_photo_dict` | 448 | 读 `photos`/`albums`；`enrich_photo_exif` 会写库，留在 store |
| 5 | `PhotoIndexer` | 937–1380 `_load_trim_metadata_lookup` … `_recompute_raw_pairs_locked` | 444 | 依赖步 1/4 的读取接口，最后做 |

拆完 `store.py` 预计 2 787 → **约 1 200 行**；`AlbumStore` 保留：连接与 `RLock`、libraries CRUD、settings/meta、`_format_photo_dict` 等共享底层。

**约束**
- 不做 ORM（`docs/10` §三已明确：会同时改数据访问与业务逻辑，无法回滚）。
- 新模块全部登记 `deploy.py:52 SERVER_PY`。
- 共享 `_connect()` 与 `RLock` 的方式：把 `store` 实例传进协作者（`MountManager(store)`），暂不引入 Repository 抽象。

**验证**：每步 `pytest tests/test_rescan_golden.py tests/test_spatial_album_app.py -q` + 手工点一次对应页面（挂载 / 回收站 / 产物 / 时间线）。
**回滚**：单步 `git revert`；转发方法保证旧调用路径仍然通。

---

### B7 · 可观测性（4 h）

**现状**：全仓 `logging` 出现 **0 次**，`except Exception` **66 次**；NAS 上只能看 `nohup` 重定向的 stdout。

**做法**
1. 新建 `logging_setup.py`：`setup_logging(data_dir)` → `RotatingFileHandler(data_dir/info.log, 5 MB × 3)` + `StreamHandler`，级别读 `SPATIAL_ALBUM_LOG_LEVEL`（默认 INFO）；在 `create_album_app` 开头调用。
2. 热文件改用 `logger = logging.getLogger(__name__)`：`store.py`、`app.py`、`extra_routes.py`、`nodes.py`、`scraper_and_subs.py`。优先替换「吞掉后 `return None` / `continue`」的分支——`scraper_and_subs.py:170` 是典型。
3. `_http_get_json` 分级：连接失败 / 超时 / 4xx-5xx / JSON 解析失败，四类 `warning` 带 `url` 与 `source`；同一 URL 连续失败 60 s 去重（代理回退会让请求翻倍，不去重会刷爆日志）。
4. 启动时打一条 `INFO` 汇总：`data_dir`、`db_path`、port、schema 版本、settings 中非敏感项。

**验收**：手工触发一次刮削失败（断网或错 key），`info.log` 能看出「哪个源、哪个 URL、什么原因」。

---

### B8 · 刮削去全局化（4 h）

**现状**：`scraper_and_subs.py:20-29` 四个模块全局；`:38 configure_scraper` 用 `global` 改写，调用点两处（应用启动 + 每次 `PUT /api/v1/settings`，`extra_routes.py:172`）；`PROXY_URL` 默认硬编码 `http://127.0.0.1:7897`。

**做法**
1. `@dataclass(frozen=True) ScraperConfig(proxy_url, tmdb_api_key, javinfo_api_key, sources, timeout)`；`configure_scraper(cfg)` 原子替换 `_CONFIG`；旧的 kwargs 签名保留一版（`DeprecationWarning`）。
2. `proxy_url` 默认 `None`，不再默认 7897，由设置项注入。
3. 新增 `tests/test_scraper.py`（**不联网**）：`parse_jav_code` 8 例（含 FC2、带后缀、全角）；`_NOISE_RE` 清洗 5 例；代理回退用 `monkeypatch` 替换 httpx 客户端，断言「先直连后代理」的顺序。
4. 同 commit 更新 `docs/09` 的设置项说明。

**验收**：`pytest tests/test_scraper.py -q`；用两份 config 交叉调用，断言不串 key。

---

### B9 · NAS 双路径收口（1 d，需 D1=A）

**现状**：11 个 `/api/nas/*` 由 `NasPhotoManager`（1 422 行）直连 SMB / SSH / `photo.db`；`viewer/index.html` 有 8 处调用；`album_client.py`（290 行）零测试。

#### T9.1 端点映射（相册侧全部已有——这是「适配层」可行的依据）

| 旧（8765） | 新（8810） | 备注 |
|---|---|---|
| `/api/nas/status` | `/api/v1/health` | |
| `/api/nas/browse` | `/api/v1/storage/browse` | |
| `/api/nas/albums` | `/api/v1/albums` | |
| `/api/nas/locations` | `/api/v1/locations` | |
| `/api/nas/timeline` | `/api/v1/timeline` | |
| `/api/nas/photos` | `/api/v1/photos` | |
| `/api/nas/sync-albums` | `/api/v1/index/rescan` | 长任务：改后台 + 轮询 |
| `/api/nas/thumbnail` | `/api/v1/photos/{id}/thumb` | `ref=album:{pid}` → `photo_id`（`album_client.py:181` 已在用这个约定） |
| `/api/nas/config` | — | 保留，读写 `album_client` 配置 |
| `/api/nas/refresh-accessibility` | — | 保留（本地磁盘探测） |

#### T9.2 步骤

1. `album_client.py` 补 `browse()`、`rescan()`，并加 `client_factory` 注入口（测试用）。
2. `tests/test_album_client.py`：用 `httpx.ASGITransport(app=create_album_app(...))` 直连内存应用，覆盖 6 个读端点 + 1 个写端点。**这是 B9 的前置条件**——先有契约测试，再改路由。
3. `api_app.py:271-452` 的 11 个 handler 改为薄适配（URL / query / 响应结构不变），`viewer/index.html` 零改动。
4. 观察一版（`SPATIAL_NAS_LEGACY=1` 可切回旧实现），再删 `NasPhotoManager` 的扫描/索引方法（`browse_folder` 之后约 1 100 行）。

#### T9.3 可选：把客户端上移到 `packages/media-client`（依赖方向修正）

`album_client.py` 目前住在 3D 包里，等于 3D 功能持有主产品的契约。上移到 `packages/media-client/src/media_client/` 后：`spatial_lab` 改为 `from media_client import RemoteAlbumClient`；`pyproject` 的 `where` 加一条。
**代价**：8765 的 `PYTHONPATH` 要变成 `services/studio3d/src:packages/media-client/src`（NAS 单元与 Windows 启动脚本各改一次）。
**建议**：收益是依赖方向正确，代价是一次外部配置变更。若你近期不打算让别的服务复用这个客户端，**可以不做**，把 `album_client` 留在 `spatial_lab` 也不影响运行。

**回滚**：环境变量切回旧实现；旧类保留一版。

---

## 六、验证矩阵

| 改动 | 守卫用例 | 命令 |
|---|---|---|
| 任何提交 | 不新增失败 | `.venv/Scripts/python -m pytest -q` |
| B1 结构 | 等价性 | `git diff --stat -M \| grep -v "=>"` 为空 + 测试结果与基线逐字一致 |
| 新增模块 | `test_deploy_manifest.py` | 同上 |
| B4 日期 | `test_photo_dates.py` + `test_nas_and_catalog.py` | `pytest tests/test_photo_dates.py tests/test_nas_and_catalog.py -q` |
| B5 schema | `test_migrations.py` + `test_spatial_album_app.py` | `pytest tests/test_migrations.py tests/test_spatial_album_app.py -q` |
| B6 拆分 | `test_rescan_golden.py` | `pytest tests/test_rescan_golden.py -q` |
| B8 刮削 | `test_scraper.py` | `pytest tests/test_scraper.py -q` |
| B9 客户端 | `test_album_client.py` | `pytest tests/test_album_client.py -q` |
| 前端 | 类型检查 + 构建 | `cd apps/album/frontend && npm run build` |

---

## 七、风险登记

| 风险 | 触发条件 | 影响 | 缓解 |
|---|---|---|---|
| **B1 搬完 8765 起不来** | NAS/工作站单元的 `PYTHONPATH` 还指 `src` | `ModuleNotFoundError: spatial_lab`，8765 直接 502 | T1.6 列了三个位置；搬完立刻 `curl 8765` |
| **B1 把逻辑改动混进 rename commit** | 顺手「改一点」 | 无法判断回归来自搬家还是改逻辑 | T1.7 的 `git diff --stat -M` 门禁 |
| B5 旧库误判 | NAS 上 `user_version == 0` 且表已存在 | 重复 ALTER 报错，服务起不来 | `_ensure_column` 幂等；先在库副本上跑 |
| B6 拆分期双入口 | 两步之间有人部署 | 索引写入路径不一致 | 每步独立可部署；转发方法保证单入口 |
| 部署漏登记 | 新增模块未进 `SERVER_PY` | NAS 上 `ImportError`，表现为「改了没生效」 | T0.5 断言测试 |
| B9 缩略图 404 | `ref` → `photo_id` 映射错 | 相册面板整屏空白 | 灰度开关 + 保留旧实现一版 |
| 在途改动被覆盖 | B0 未做就开工 | 3 426 行前端改动丢失 | B0 是硬门槛 |

---

## 八、明确不做

- **不重写** `viewer/index.html`（182 KB 单文件是刻意的零构建交付，收益低风险高）。
- **不把 8765 并进 8810 进程**（§1.3：GPU 依赖与部署位置不同）。
- **不改 `spatial_lab` 包名**（§1.4：无功能收益，纯 diff）。
- **不重命名现有 docs 文件**（B2 只加索引，避免断链）。
- **不在拆分前引入 ORM**（会同时改数据访问与业务逻辑，无法回滚）。
- **不给 `fnos_hub` 加分层**（799 行系统外壳，只补测试）。
- **本轮不做** CI / Docker / OpenSpec / ADR。
- **本轮不动**前端巨型组件（B10）。

---

## 九、完成定义

**B1 结束时**（结构生效）
1. `git diff --stat -M` 全为 rename；测试结果与基线逐字一致。
2. 8765 与 8810 都能起（`curl` 各返回 200）。
3. 从 README 第一屏能看出「媒体中心是主产品，3D 是能力之一」。

**B9 结束时**（重构收口）
1. `pytest -q` 失败数 ≤ 附录 A 基线；新增 5 个测试文件（`test_photo_dates` / `test_migrations` / `test_scraper` / `test_rescan_golden` / `test_deploy_manifest`）。
2. `store.py` ≤ 1 300 行，`AlbumStore` 方法数 ≤ 30（当前 58）。
3. 任何 schema 变更只改 `migrations.py` 一处。
4. `info.log` 能定位一次刮削失败的原因（源 / URL / 错误类型）。
5. `/api/nas/*` 的实现只剩适配层，`NasPhotoManager` 不再直连 SMB。

---

## 附录 A · 基线数字（待 T0.2 填写）

| 项 | 值 |
|---|---|
| Python | 3.13.14 |
| 安装方式 | `.venv` + `pip install -e ".[imaging,api,dev]"` + `numpy` `pillow-heif` |
| `pytest -q` 结果 | 待填 |
| 既有失败（不修） | 待填 |
| `store.py` 行数 | 2 787 |
| `AlbumStore` 方法数 | 58 |

## 附录 B · 路径速查（旧 → 新）

| 旧 | 新 |
|---|---|
| `fnos-apps/spatial_album/` | `apps/album/` |
| `fnos-apps/fnos_hub/` | `apps/hub/` |
| `src/spatial_lab/` | `services/studio3d/src/spatial_lab/` |
| `viewer/index.html` | `services/studio3d/viewer/index.html` |
| `platforms/` | `services/studio3d/platforms/` |
| `scripts/` | `services/studio3d/scripts/` |
| `services/media-organizer/` | 不变 |
| `tests/ docs/ samples/ outputs/ models/ datasets/ vendor/` | 不变 |

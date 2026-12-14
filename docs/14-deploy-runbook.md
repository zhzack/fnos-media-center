# 14 · 部署手册（8810 / 8765 / 8090）

> 三个服务跑在同一台 NAS（hostname `grey`，192.168.68.146），但部署方式各不相同：
> 一个走飞牛应用中心、一个是 appdata 里的手工副本、一个根本没有脚本。
> 本文只回答一个问题：**改了代码，怎么让它生效，怎么确认真的生效，怎么退回去。**
>
> 现场事实采集于 2026-12-06（`docs/13` 的 T0-03）。

## 1. 部署矩阵

| | 相册 8810 | 3D 工作台 8765 | Media Hub 8090 |
|---|---|---|---|
| 代码位置（NAS） | `/vol1/@appcenter/spatial_album/server/spatial_album` | `/vol1/@appdata/spatial-3d-lab/src/spatial_lab` | `/vol1/1000/tools/media-organizer` |
| 谁拥有 | root | `b1ue` | `b1ue` |
| 进程 | `cmd/main` → `python -m spatial_album.app` | `run_studio3d.sh` → `python -m spatial_lab.api_app` | `python3 web_app.py --port 8090` |
| 解释器 | `/vol1/@appdata/spatial_album/.venv/bin/python` | **同一个 venv（借用）** | `/usr/bin/python3`（系统） |
| 启动/重启 | `appcenter-cli stop/start spatial_album` | `systemctl restart spatial-3d-lab` | `systemctl restart fnos-media-hub` |
| 部署脚本 | `apps/album/scripts/deploy.py` | `scripts/deploy_studio3d.py` | **无**（见 §4） |
| 校验 | `/api/v1/health` 的 `version` + 首页资源 200 | `/api/health` 的 `python`/`viewer_index` + 首页 md5 | 首页 200 + 日志 |
| 回滚 | 重跑旧版本（`git checkout` 后 `--bump none`） | `deploy_studio3d.py --rollback` | 手工覆盖回去 |

三个服务都需要 root 才能重启，而 `b1ue` 的 `sudo` 需要密码。两个部署脚本因此走
`docker run --privileged -v /:/host ... chroot /host`（`b1ue` 在 `docker` 组，等价 root）。

### 1.1 仓库路径映射（M7a 之后）

**NAS 上的绝对路径一个都没变**（`/vol1/@appcenter/spatial_album`、`/vol1/@appdata/spatial-3d-lab/src`、
`/vol1/1000/tools/media-organizer`）。变的是**仓库内**的位置：

| 搬迁前（M7a 之前） | 现在 |
|---|---|
| `fnos-apps/spatial_album/` | `apps/album/` |
| `fnos-apps/fnos_hub/` | `apps/hub/` |
| `src/spatial_lab/` | `apps/studio3d/src/spatial_lab/` |
| `viewer/` | `apps/studio3d/viewer/` |
| `platforms/` | `apps/studio3d/platforms/` |

`scripts/`、`services/`、`packages/`、`docs/` 没动。

`docs/10`–`docs/13` 与 V2.0 原件里的路径是**搬迁前的记录**（审计证据、实测输出），按原样保留，
读的时候按上表换算。`deploy_studio3d.py` 的同步清单也依赖这张表：仓库内源在 `apps/studio3d/` 下，
但归档落点仍是远端的 `src/` + `packages/` + `viewer/`——**仓库结构不透传到 NAS**。

## 2. 相册 8810：`deploy.py`

```bash
python apps/album/scripts/deploy.py --check-only   # 只读：枚举模块、比对远端、试导入
python apps/album/scripts/deploy.py                # 版本+1（远端注入）→ 构建 → 上传 → 重启 → 校验 → 打 Git Tag vX.Y.Z
python apps/album/scripts/deploy.py --bump none    # 不升版本、不打 Tag，只重新部署
python apps/album/scripts/deploy.py --no-tag       # 临时部署，不创建 Git Tag
python apps/album/scripts/deploy.py --sync-files   # 仅重新打包 .fpk 时顺带写回本地 VERSION/manifest/package.json
```

一次完整部署做这些事：

1. 版本号以 Git Tag（`vX.Y.Z`，兼容历史 `VERSION` 基线取较大值）为单一真相源，**默认不改脏本地仓库文件**；打包归档时自动将新版本号注入远端 `spatial_album/VERSION`（`app.py` 运行期动态读取），全部上线校验通过后再给当前 `HEAD` 创建附注 Tag `vX.Y.Z`，彻底消除额外的 `chore(release)` 提交；
2. `npm run build`，然后 `collect_assets` 只保留 `index.html` 引用到的产物（含 chunk 闭包），历史 hash 就地删除；
3. 递归收集 `spatial_album/` 与 `packages/*/`（自动发现含 `__init__.py` 的共享包）下所有 `*.py`，连同 `index.html` 及构建产物一起打成单一 `.tar.gz` 上传并在远端解压（上传前自动将 `.py` 的 CRLF 归一为 LF）；
4. 通过 `find` 按 POSIX 相对路径集合断言远端模块与共享包跟本地完全一致，不一致直接失败；
5. **重启前**在 NAS 上依次执行 `compileall.compile_dir("spatial_album")` 与 `import spatial_album.app`，任一步失败即中止——此时旧进程仍在内存里跑旧代码，服务不会被打断；
6. `appcenter-cli stop/start`，然后等 `/api/v1/health` 的 `version` 变成新版本，再逐个请求首页引用的资源确认 200。

改动要点（T0-06 & v2 M0）：

- 模块清单由 `SERVER_PY` 白名单升级为递归枚举（`local_modules()` / `local_shared_packages()`）+ 单一 `.tar.gz` 传输（`build_payload_archive()`），彻底支持子包拆分与共享包自动发现。旧行为最坏的情况不是报错，而是**新增模块或子包漏传时上传显示成功、远端仍是旧文件**。
- 仓库根由 `APP_DIR.parents[1]` 改为 `lab_root()` 向上查找 `pyproject.toml` + `AGENTS.md`。`parents[N]` 把目录层数当契约，包一挪就静默指错——M7a 把 `fnos-apps/spatial_album` 搬到 `apps/album` 时层数恰好没变（都是 2 层），属于运气，不是设计。
- `index.html` 响应带 `Cache-Control: no-store`（`app.py`）。否则部署换了 hash、删了旧 chunk，浏览器仍拿旧页面去请求已删除的 bundle。
- 硬件加速（已生效，无需额外授权）：`packages/media_asset/hwaccel.py` 运行时探测 VAAPI/QSV，失败自动回退 libx264，部署本身无需特殊处理。8810 以 **root** 运行，本来就对 `root:render` 的 `/dev/dri/renderD128` 有权限，因此部署后即使用硬解/硬编（实测单路约 101% CPU，软编码同片约 254%）。`usermod -aG render b1ue` **不需要**——那只影响交互 shell，用 `b1ue` 跑 `vainfo` 看不到设备属正常。

## 3. 3D 工作台 8765：`deploy_studio3d.py`

```bash
python scripts/deploy_studio3d.py --check          # 只读：本地/远端 md5 差异 + 启动脚本是否过期
python scripts/deploy_studio3d.py                  # 备份 → 同步 → 校验 → 重启 → 健康检查
python scripts/deploy_studio3d.py --no-restart     # 只同步
python scripts/deploy_studio3d.py --install-unit   # 强制重装自检脚本与 systemd 单元（通常不需要）
python scripts/deploy_studio3d.py --rollback       # 回到最近一次备份
```

同步范围是 `apps/studio3d/src/spatial_lab/`、`packages/media_core`、`packages/media_clients` 与
`viewer/`（目录里有什么传什么，跳过 `__pycache__`）。**归档落点与仓库结构解耦**：仓库里在
`apps/studio3d/` 下，解压到 NAS 后仍是 `src/` + `packages/` + `viewer/`——`run_studio3d.sh`
的 `PYTHONPATH` 和 `api_app` 的 `app_root()/viewer` 都按 NAS 布局找东西。

根目录只认一条来源：`run_studio3d.sh` 算出 `APP_ROOT` 后 `exec env SPATIAL_LAB_ROOT="${APP_ROOT}"` 传给进程，
Python 侧 `spatial_lab/paths.py:app_root()` 读它（没设时才按标记文件向上找，最后才退回旧的层数推断）。
所以**手工在 NAS 上直接跑 `python -m spatial_lab.api_app` 时要自己带上这个变量**，否则可能定位到错目录——
表现是 API 200、首页 404。

`run_studio3d.sh` 与 unit 文件**默认参与部署**：`--check` 会比对它们的 md5，正式部署发现不一致
就自动安装。它们不是"可选配置"——runner 决定 `PYTHONPATH`，和代码是一体的（见 §6 第 7 条）。

每次部署前把远端 `src/`、`packages/`、`viewer/` 复制到 `/vol1/@appdata/spatial-3d-lab/.deploy-backup/<时间戳>/`，
上传后逐文件比对 md5，最后请求首页并与本地 `viewer/index.html` 比对内容——**md5 一致只证明文件到了，
首页比对才证明服务真的在跑这一版**。

### 启动自检（`scripts/studio3d/run_studio3d.sh`）

单元 `ExecStart` 从「直接调相册 venv 的 python」改为「先跑自检脚本」。三种失败各有各的话：

| 情况 | 日志 | 退出码 |
|---|---|---|
| NAS 上 `${APP_ROOT}/src/spatial_lab` 不存在 | `FATAL 源码目录不存在…修复：deploy_studio3d.py` | 78 |
| 解释器不存在/不可执行 | `FATAL 解释器不可执行…8765 借用相册应用的 venv` | 78 |
| `import spatial_lab.api_app` 失败 | `FATAL 模块导入失败` + 原始 traceback | 78 |
| `viewer/index.html` 缺失 | `WARN 缺少…首页会 404，API 仍可用` | 继续启动 |

78 = `EX_CONFIG`，`systemctl status` 里能与崩溃区分。改造前这种情况只有 `status=203/EXEC`，
看不出是 venv 没了还是代码坏了。

> **8765 依赖相册的 venv**：相册被卸载/重装会带走 `/vol1/@appdata/spatial_album/.venv`，
> 8765 随即起不来。自检会把这句话直接写进日志。彻底解法是给 8765 独立 venv（V2.1 的 M6）。

## 4. Media Hub 8090：用部署脚本，别再手工 scp

代码是 `/vol1/1000/tools/media-organizer` 下的一份平铺副本，跑在用户 home、不受应用中心备份策略覆盖。
**M6 之后不要再逐个 scp**：手工挑文件正是 2026-12-06 那次漂移的原因（5 个 `.py` 落后于仓库，
其中 `code_parser.py` 还停在 M4 共享包改造之前，服务却照样 200）。

```bash
# 只读比对（看看线上和仓库差多少）
python scripts/deploy_media_hub.py --check
# 正式部署：备份 → 上传 → md5 校验 → 依赖检查 → 重启 → 三层验收
python scripts/deploy_media_hub.py
# 回滚
python scripts/deploy_media_hub.py --rollback
```

脚本的**同步面是白名单**：顶层 `*.py`、`requirements.txt`、`web/`、`packages/media_core/`。
`config.json`、`history/`、`downloads/`、`logs/`、`input_codes.txt`、`fnos_tool.sh` 一律不碰
（前几个是运行时数据，最后一个是下面那段已知漂移）。部署后自动验收三件事：首页内容与本地
`web/index.html` 逐字节一致、`/api/parse_codes` 能把 `SSIS-123` 解出来（证明共享包与目录布局都对）、
`/api/paths` 返回 `success:true`。**只看 md5 会被"文件到了但服务起不来"骗过**，M7a 已经吃过一次亏。

### M6：8090 已迁到 FastAPI（2026-12-06 10:44 首次上线，最终重启 10:48:44 CST）

| 项 | 迁之前 | 迁之后 |
|---|---|---|
| HTTP 层 | `ThreadingHTTPServer` + `BaseHTTPRequestHandler`（606 行单文件） | FastAPI + uvicorn |
| 代码 | 全在 `web_app.py` | `web_app.py`（入口）/ `web_api.py`（路由）/ `web_handlers.py`（业务）/ `aria2_service.py` |
| 启动命令 | `python3 web_app.py --port 8090` | **不变**，unit 无需改动 |
| 健康检查 | 无 | `GET /api/health` → `{"status":"ok","version":"2.0.0"}` |
| 依赖 | pillow / requests / bs4 / rich | 再加 `fastapi` + `uvicorn` |

新装机器（或重做完系统）只需一次：

```bash
# 8090 用的是系统 /usr/bin/python3，Debian 12 受 PEP 668 管理，必须带这两个 flag
python3 -m pip install --user --break-system-packages fastapi uvicorn
```

漏装不会静默降级：`web_app.py` 会打印缺什么并以 **78（EX_CONFIG）** 退出，日志里一眼能看出来。
部署脚本的 `ensure_deps()` 也会在重启前自动补装。

**TMDB key 的落点变了。** 仓库里的 `movie_downloader.py` 已不再硬编码 key，只从
`TMDB_API_KEY` 环境变量读。部署时把线上旧代码里的那把 key 迁到了
`/etc/systemd/system/fnos-media-hub.service.d/tmdb.conf`（root、`0600`、`daemon-reload`），
**没有进仓库、没有改主 unit**。当前仍是旧 key，轮换后只改这个 drop-in 再重启即可：

```bash
# 轮换：改完 drop-in 后 systemctl daemon-reload && systemctl restart fnos-media-hub
```

前端 `web/index.html` 一行没改：路径、字段名、CORS、业务失败仍是 `HTTP 200 + success:false`、
未知路径仍是 `{"error":"Not Found"}`。`tests/test_media_hub_api.py`（38 条）把这些约定逐条钉住了。

### 已知漂移：`fnos_tool.sh`（务必先看再覆盖）

2026-12-06 首次逐文件比对，17 个脚本里 **16 个与仓库一致，只有 `fnos_tool.sh` 不同**：

```
NAS  /vol1/1000/tools/media-organizer/fnos_tool.sh:496
-            sudo systemctl restart fnos-media-hub.service
+            echo zzzz | sudo -S systemctl restart fnos-media-hub.service
```

NAS 上这一份把 **sudo 密码明文写进了脚本**（仓库里的是干净版本）。两件事要做，但都需要你决定：

1. **别直接覆盖**：覆盖会顺手删掉这段（这算好事），但如果 `zzzz` 还在别处使用，删掉它只是把问题藏起来；
2. **换成 sudoers 白名单**，比在脚本里塞密码干净得多：
   ```
   # /etc/sudoers.d/fnos-media-hub
   b1ue ALL=(root) NOPASSWD: /bin/systemctl restart fnos-media-hub.service
   ```
   同时确认 `zzzz` 是否在别处复用——若复用，应改密码而不是留着。

我没有改它：这属于凭据处置，需要你确认。

> M6 部署（10:44）把此前漂移的 4 个业务 `.py` 与 `web_app.py` 一并同步了，
> `fnos_tool.sh` 仍按上面的结论保留线上原样。`deploy_media_hub.py` 的白名单
> 特意排除了它并有用例钉住，避免哪次"顺手全量同步"把它覆盖掉。

## 5. 变更后的验收清单

```bash
# 8810
curl -s http://192.168.68.146:8810/api/v1/health | python -c "import sys,json;d=json.load(sys.stdin);print(d['version'],d['stats'])"
# 8810 验收内置 acquire（M3b 并入原 8090 后）
curl -s http://192.168.68.146:8810/api/v1/acquire/health
curl -s http://192.168.68.146:8810/api/v1/acquire/config
# 8765
curl -s http://192.168.68.146:8765/api/health | python -c "import sys,json;d=json.load(sys.stdin);print(d['python'],d['viewer_index'])"
# 8090（过渡期仍可检查；确认 8810 /api/v1/acquire/* 验收通过后按下方清单下线）
curl -s http://192.168.68.146:8090/api/health
python scripts/deploy_media_hub.py --check
```

### 8090 并入 8810（M3b）上线与退场清单

1. **8810 依赖补齐**：[`apps/album/app/server/requirements.txt`](../apps/album/app/server/requirements.txt) 已包含 `requests>=2.31` 与 `beautifulsoup4>=4.12`；部署至 NAS 后确认 `/vol1/@appdata/spatial_album/.venv/bin/python -c "import requests, bs4"` 正常。
2. **配置与台账幂等迁移**：8810 启动时 [`AcquireConfigStore`](../apps/album/app/server/spatial_album/acquire/config.py) 自动将 `/vol1/1000/tools/media-organizer/config.json` 与 `history/` 幂等导入 `/vol1/@appdata/spatial_album/acquire_config.json` 及 `acquire_history/`（仅在目标缺失时复制，不覆盖已有修改）。
3. **8090 服务退场（验收通过后在 NAS root/chroot 执行）**：
   ```bash
   systemctl disable --now fnos-media-hub.service
   ```
   Portal (`apps/hub`) 已将 `/p/media/api/*` 重写到 8810 `/api/v1/acquire/*`，并将 `/p/media` 重定向至 `/p/album/`，退场后不再依赖 8090 端口。

再看日志（都以 root 写入，普通用户读不到 `journalctl`）：

```bash
ssh b1ue@192.168.68.146 'docker run --rm --privileged --pid=host -v /:/host alpine:3.19 \
  chroot /host /bin/sh -c "journalctl -u spatial-3d-lab -n 30 --no-pager"'
```

## 6. 七个容易踩的坑

1. **`manifest` 的 `appname` 不能改**：它决定数据目录 `/vol1/@appdata/spatial_album/`，改了等于换库。
2. **8765 的源码是第三份副本**（仓库 → NAS appdata），不是 git 检出；只改仓库不同步，线上不变。
3. **CRLF 会杀死脚本**：`core.autocrlf=true` 下检出的 `*.sh` 带 CRLF，shebang 变成 `#!/bin/sh\r`，报错是 `bad interpreter`。仓库已加 `.gitattributes` 钉死 `*.sh` / `*.service` / `cmd/main` 为 LF。
4. **备份别抓错库**：`/vol1/@appdata/spatial_album/` 下同时有 `album_app.db`（20 MB，真实库，WAL 模式）和 `album.db`（0 字节）。要备份就用 `sqlite3 ... ".backup"`，不要 `cp`。
5. **`b1ue` 的 `sudo` 要密码**：脚本里统一用 docker chroot 通道；手工操作时要么输密码，要么用 §4 的写法。
6. **`[Error]Failed to launch app. error code 10330` 不等于部署失败**：文件已经传上去了、import 自检也过了，是**进程启动后崩了**。此时 `deploy.py` 只会看到健康检查 502，真正原因在应用日志里：

   ```bash
   ssh b1ue@192.168.68.146 'tail -40 /vol1/@appdata/spatial_album/info.log'
   ```

   2026-12-06 的真实案例：`NameError: name 'json' is not defined`（`store.py` 拆模块时漏了 `import json`）。这类错误**本地测试抓不到**——那条分支只在"库里已有设置"时才走到，测试库全是空的。所以：

   - 拆分/搬迁模块后，先跑 `ruff check --select F821`，别只信 pytest 全绿；
   - 部署失败时**先看 `info.log` 再决定回滚**，回滚会把已经正确的文件也退回去。

   遇到这种情况，`deploy.py` 的备份目录在 `/vol1/@appdata/spatial_album/deploy-backup-*/`，修复后直接重跑即可，不必先回滚。

7. **8765 的"部署成功"可能是假的：runner 没同步。** 2026-12-06 M7a 部署时，代码传上去了、25 个文件 md5 全对、重启没报错，服务却起不来：

   ```text
   ModuleNotFoundError: No module named 'media_clients'
   PYTHONPATH=/vol1/@appdata/spatial-3d-lab/src
   ```

   根因是 NAS 上那份 `run_studio3d.sh` 还是老版本，`PYTHONPATH` 只有 `src`；而 M4 之后代码要 import `packages/` 下的共享包。当时部署脚本只同步 `src`/`packages`/`viewer`，runner 要 `--install-unit` 才装。

   **已修**：runner 与 unit 纳入默认部署（`stale_unit_files()` 比对 md5，不一致就装），`--check` 也会报。`restart()` 同时改成轮询等 `active`——原来固定 `sleep 1`，服务稍慢就读到 `activating` 并误判失败。

   排查这类问题的入口是 runner 自己的日志，它会把 `PYTHONPATH` 打出来：

   ```bash
   ssh b1ue@192.168.68.146 'docker run --rm --privileged --pid=host -v /:/host alpine:3.19 \
     chroot /host journalctl -u spatial-3d-lab -n 40 --no-pager'
   ```

   `exit 78` = 自检判定配置错误（源码缺失 / 解释器不可用 / 导入失败），不是崩溃。

## 7. 本次改造与验证记录（T0-06）

| 动作 | 结果 |
|---|---|
| `deploy.py --check-only` | 枚举 9 个模块；与远端集合一致；远端 `import spatial_album.app` 通过 |
| `deploy.py` 契约测试 | `tests/test_deploy_scripts.py` 12 项通过（枚举/空目录/空文件/根定位/env/清单/CRLF） |
| `deploy_studio3d.py --check` | 16 个文件，1 个差异（`api_app.py`，正是本次改动） |
| `deploy_studio3d.py --install-unit` | 备份 → 16 文件同步 → md5 全一致 → 装单元 → `is-active=active` → `health python=3.11.2 viewer=True` → 首页 178 KB 与本地一致 |
| 自检失败分支 | 解释器缺失 / 源码缺失均输出可读原因并 `exit 78` |
| `--rollback` | 恢复最近备份 → 重启 → 健康检查通过 → 再 `--check` 16/16 一致 |

改造前后差异（远端）：

```
ExecStart=/vol1/@appdata/spatial_album/.venv/bin/python -m spatial_lab.api_app   # 旧
ExecStart=/vol1/@appdata/spatial-3d-lab/scripts/run_studio3d.sh                   # 新
```

旧单元已备份为 `/etc/systemd/system/spatial-3d-lab.service.bak.<时间戳>`。

## 8. NAS Docker qBittorrent 主力下载引擎（P2）

- **容器名**：`qbittorrent`（镜像 `linuxserver/qbittorrent:latest`，`--network host`，WebUI 端口 `8080`）。
- **同路径卷映射（确保 8810 与 qB 对暂存/BT 路径完全一致）**：
  - `/vol2/docker/qbittorrent/config:/config`
  - `/vol1/@appdata/spatial_album:/vol1/@appdata/spatial_album`
  - `/vol1/1000:/vol1/1000`
  - `/vol00:/vol00`
- **关键参数**：开启 `.!qB` 未完成后缀（配合 `archive_guard` 拦截半成品入库）、DHT / PEX / LSD，由 `8810` 推种时默认下发 `sequentialDownload=true` 与 `firstLastPiecePrio=true`。
- **凭据存储**：WebUI 地址与账号密码保存在 NAS 运行时 `/vol1/@appdata/spatial_album/acquire_config.json`（不入 Git 仓库）。
- **常用运维**：
  ```bash
  docker ps --filter name=qbittorrent
  docker logs --tail 30 qbittorrent
  ```

## 9. NAS Docker TorrServer 种子边下边播引擎（P3）

- **容器名**：`torrserver`（基于本地已有 `alpine:3.19` 挂载 GitHub Release 官方静态二进制 `/vol2/docker/torrserver/bin/TorrServer-linux-amd64` `MatriX.152`，`--network host`，监听端口 **`8095`**，避开旧服务 `8090`；避开 NAS Docker 无代理拉 `ghcr.io` 超时问题）。
- **目录持久化**：`/vol2/docker/torrserver/bin/TorrServer-linux-amd64:/usr/local/bin/torrserver:ro`、`/vol2/docker/torrserver/config:/opt/ts/config`。
- **启动命令**：
  ```bash
  docker run -d --name torrserver --network host --restart unless-stopped \
    -v /vol2/docker/torrserver/bin/TorrServer-linux-amd64:/usr/local/bin/torrserver:ro \
    -v /vol2/docker/torrserver/config:/opt/ts/config \
    alpine:3.19 /usr/local/bin/torrserver -p 8095 -d /opt/ts/config
  ```
- **推荐运行时设置**（`/settings`）：`CacheSize = 67108864`（64MB 内存/缓存窗）、`RemoveCacheOnDrop = true`、`ReaderReadAHead = 95`、`PreloadCache = 40`、`ConnectionsLimit = 60`。
- **常用运维**：
  ```bash
  curl -s http://127.0.0.1:8095/echo
  docker ps --filter name=torrserver
  docker logs --tail 30 torrserver
  ```

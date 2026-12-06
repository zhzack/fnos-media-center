# V2.0 计划评审：骨架可采纳，目标结构必须替换

> 评审对象：`docs/飞牛NAS媒体中心_整体架构调整与全量整改实施计划_V2.0.md`（939 行）
> 评审日期：2026-12-06
> 评审方式：静态核对，未执行代码、未连 NAS。结论均标注 `文件:行号`，可逐条复核。
> 关联：`docs/10`（审计事实）、`docs/11`（执行批次）
> **路径说明**：评审时仓库还是 `fnos-apps/` + `src/` 布局。M7a 已搬到 `apps/` 下，
> 本文路径按原样保留（评审结论针对的是当时的行号与文件），换算见 [`docs/14`](./14-deploy-runbook.md) §1。

---

## 0. 结论

1. **产品定位、层级划分、M0 优先、验收清单、AI 协作规范**——这五块比 `docs/11` 写得好，应当作为"产品宪法"采纳。
2. **§4 目标结构与飞牛应用包的运行约定正面冲突**。照它执行，M4 拆完 `AlbumStore` 之后**无法部署**，而症状是"代码已替换、行为没变"——这正是本项目历史上反复踩的坑。
3. **§7 把"纯搬迁"和"内部重排"合并成 M7 一件事**，导致 M3–M6 的所有改动落在旧路径上，最后再整体搬一次。应拆成两个动作、两个时点。

一句话：V2.0 回答"要建成什么"，`docs/11` 回答"明天先动哪一行"。两者不是替代关系，但 V2.0 的 §4 与 §7 必须被工程约束修正后才能执行。

---

## 1. 三份文档的分工

| 文档 | 层级 | 回答的问题 | 可信度 |
|---|---|---|---|
| `docs/10` | 事实层 | 现在是什么样、证据在哪 | 高（逐条 `file:line`） |
| `docs/11` | 执行层 | 先改哪、怎么改、怎么回滚 | 中（工期偏乐观，见 §8） |
| V2.0 | 产品层 | 产品是什么、模块怎么分、验收什么 | 定位高 / 结构低 |

V2.0 §2 明确写了"以下数据是快照，实施前必须重新核实"，§13 又单列"尚待核实事项"，并声明"不擅自把未确认能力写成已实现功能"。这个自我约束是对的，比多数计划文档诚实。

---

## 2. 数据核对

| 区域 | V2.0 | 实测 | 判定 |
|---|---:|---:|---|
| `src/spatial_lab/` | 6,626 / 15 | 6,626 / 15 | 一致 |
| `app/server/` | 7,619 / 10 | 7,618 / 9 | 文件数多算 1 |
| `fnos_hub/` | 799 / 1 | 799 / 1 | 一致 |
| `media-organizer/` | 6,160 / 15 | 6,160 / 15 | 一致 |
| `frontend/src/` | 9,698 / 31 | 10,059 / 31 | 少算 361 行 |
| `tests/` | 2,205 / 9 | 2,205 / 9 | 一致 |
| **合计** | **33,107 / 81** | **33,467 / 80** | 量级可信 |

误差来自快照时点，不影响结论。但有一处值得注意：V2.0 §2.4 说"35 项未提交变更（27 修改、8 新增）"，而评审时实测已是 **40 项（27 修改、2 删除、11 未跟踪）**——修改数完全一致，新增项在文档写完后增加了 3 份文档 + `VERSION` + `scripts/`，另有 2 个旧构建产物被新构建替换成删除状态。

**这个数字在文档写完后一小时内就失效了**，恰好证明它自己第 2.4 节的告诫是对的：基线必须现场重取，不能引用。

---

## 3. 六条硬编码假设：照 §4 结构会踩的坑

V2.0 §4 把 `apps/album/` 画成 `api/ domain/ repositories/ main.py`，把 `requirements/` 提到仓库根，把前端提到 `frontend/media-center-web/`。这三笔改动分别撞上部署链路上的六条硬编码假设：

| # | 假设 | 位置 | §4 若照做 | 后果 |
|---|---|---|---|---|
| A1 | `APP_DIR = __file__.parents[1]`，`LAB_ROOT = APP_DIR.parents[1]` | `deploy.py:31-32` | `apps/album`（2 层）可以；`apps/media/album`（3 层）不行 | `LAB_ROOT` 指到 `apps/`，找不到 `outputs/` |
| A2 | `FRONTEND = APP_DIR / "frontend"` | `deploy.py:31`、`:184-190` | 前端外置到 `frontend/` | 构建时找不到 `package.json` |
| A3 | `SERVER_DIR = APP_DIR/"app"/"server"/"spatial_album"` | `deploy.py:33` | 改成 `api/domain/repositories` | 上传源目录为空 |
| A4 | `SERVER_PY` 9 个扁平文件名白名单，逐个 `cp` 到远端同一目录 | `deploy.py:52-62`、`:238-253` | 拆成子包 | 子目录**根本不会被上传**；漏登记一个就 `ImportError` |
| A5 | `PYTHONPATH=$APP_ROOT/server` + `-m spatial_album.app` + `pip install $APP_ROOT/server/requirements.txt` | `cmd/main` | 根目录 `requirements/base.txt`、内部重排 | NAS 上装不到依赖、启动失败 |
| A6 | `appname = spatial_album` → `DATA_DIR=/vol1/@appdata/spatial_album` | `manifest:1`、`cmd/main:4` | 产品改名时顺手改 app id | **换数据目录 = 丢库**（202 部影片的库在里面） |

### 3.1 A4 是其中最危险的一条，且 V2.0 的顺序让它必然发生

`deploy.py:238` 的语义是：**只上传 `SERVER_PY` 里列出的 9 个 `.py`，平铺到远端一个目录**。它不支持子目录，也不做目录枚举。

V2.0 的顺序是 M4 拆 `AlbumStore`（`store.py:158`，2,787 行 / 58 方法）→ M7 才"更新飞牛部署脚本"。也就是说：**拆分发生在部署能力升级之前**。若 M4 按 §4 的 `domain/repositories` 落盘，`deploy.py` 会上传 0 个新文件，NAS 上仍是旧代码——表现为"改了、传了、没生效"，而日志里只会有一行 `upload` 成功。

这不是理论风险。`docs/11` 的 B0 之所以要加一条"清单与目录一致性断言"，就是因为这个脚本的可观测性几乎为零。

### 3.2 A1 的 2 层深度是巧合，不是设计

`apps/album` 与 `fnos-apps/spatial_album` 都是 2 层，所以 `parents[1]` 恰好都指向仓库根。`docs/11` 的 rev.2 正是靠这个巧合做到"deploy.py 一行不改"。但这是**巧合**：任何人日后想加一层 `apps/media/album` 就会静默失效。应在 `deploy.py` 里改成显式 `find_upwards("outputs")` 或读环境变量，而不是继续依赖层级数。

### 3.3 一个反例：`cmd/main` 其实完全不受仓库目录影响

`cmd/main` 用的是飞牛注入的 `TRIM_APPDEST` / `TRIM_PKGVAR`，与仓库路径无关。所以"搬到 `apps/album`"对 NAS 运行时是零影响，**只有 `deploy.py` 和文档路径需要跟着改**。这降低了纯搬迁的风险，也说明纯搬迁可以早做。

---

## 4. `apps/media_center` 是重复建设

V2.0 §3.2 画了一个 `Gateway / Portal` 层，§4 新建 `apps/media_center/`，§13-2 自问"是否需要新建独立 Portal"。

**答案倾向：不需要，因为它已经存在。**

`fnos-apps/fnos_hub/app/server/app.py:44-47`：

```python
PROXY_TARGETS: dict[str, tuple[str, int]] = {
    "album": ("127.0.0.1", 8810),
    "media": ("127.0.0.1", 8090),
    "3d":    ("127.0.0.1", 8765),
}
```

`:621` 已实现 `/p/album`、`/p/media`、`/p/3d` 三条反代路由，`:99` 还有带 `tab`/`desc` 的应用注册表。也就是说：**8899 已经承担了 Portal + BFF 的全部职责**（统一入口、应用注册、反向代理、启停），只是名字叫 `fnos_hub`、文档里被描述成"外壳"。

所以"建立统一入口"的真实工作量是**重命名 + 重写 README**，不是新建一个 app。V2.0 的 18–30 人日里，有一部分是在造已经有的东西。

**顺带一条可用的判据**：hub 假设 8765 在 `127.0.0.1`。如果 8765 实际跑在 Windows/Mac 工作站上，hub 的 `3d` tab 现在就是坏的。T0-02 核实 8765 位置时，直接看 hub 的 3D 入口是否可用即可，不必先登机器。

---

## 5. 顺序之争的裁决：把"搬家"和"重排"拆成两件事

V2.0 把目录调整放最后（M7），`docs/11` 放最前（B1）。**两边都错在同一处：把两种不同性质的操作当成了一件事。**

| 操作 | 内容 | 应放在 | 理由 |
|---|---|---|---|
| **(a) 纯搬迁** | `src/` `fnos-apps/` `services/` → `apps/`；包名 `spatial_lab`/`spatial_album` 不变；包内结构一字不动 | **早**（M2 之后） | 成本固定、`git diff -M` 可验证、越晚冲突越多；做完后所有后续 diff 落在终态路径 |
| **(b) 内部重排** | `apps/album/{api,domain,repositories}`、`spatial_lab` 拆 core/workstation、前端模块化 | **晚**（M7b） | 需要先知道边界（拆完 store 才知道有几个协作者）；且必然破坏飞牛包约定，必须伴随 deploy 升级 |

V2.0 的 M7 = (a)+(b)，太晚：M3–M6 改的全是旧路径，最后整体再搬一次，`git log` 上会出现"同一段逻辑改两次、位置变一次"。
`docs/11` 的 B1 = (a)+(b)，太早：过早承诺了内部结构，而结构应该由 M4/M5 的拆分结果决定。

**正确形态**：B1 只做 (a)，M7 只做 (b)。这也是对 `docs/11` rev.2 的自我修正——它把 `apps/studio3d` 的内部布局也一并定了，属于越界。

---

## 6. V2.0 强于 `docs/11` 的地方（应吸收）

1. **三层产品分层**（产品 / 一级业务模块 / 基础能力 / 系统集成）比批次表更利于对外沟通，`docs/11` 缺这一层。
2. **M0 要求"备份 → 校验可恢复 → 再开工"**。`docs/11` 的 B0 只写了"提交三个 commit"，没有校验备份可恢复这一步，是真缺口。
3. **§9 AI Agent 协作规范**（改前/改中/改后三段）比 `docs/11` 里的 `AGENTS.md` 草案完整，可直接落地。
4. **§11 验收清单可勾选**，且分了产品/架构/工程/部署/AI-Ready 五组，比 `docs/11` 的"验收标准"更可执行。
5. **§13 明确列出未核实事项**，拒绝把猜测写成事实。`docs/11` 在 8765 部署位置上写得比 V2.0 武断。

---

## 7. V2.0 遗漏的已核实事实

| # | 事实 | 证据 | V2.0 | 影响 |
|---|---|---|---|---|
| 1 | TMDB key `（已脱敏）` 明文硬编码在 **4 个文件**，且已进入 **3 次提交历史** | `store.py:484`、`scraper_and_subs.py:19`、`movie_downloader.py:41`、`scrape_movies.py:25`；`git log -S` 命中 3 条 | 0 次提及（全文无 `f090`） | §10 只防"config.json 泄漏风险"，漏掉**已经发生**的泄漏；需轮换 key，删工作区副本无用 |
| 2 | `numpy` 未出现在任何依赖清单，但 `gaussian_preview.py:16` 顶层 import | `pyproject.toml`、`requirements.txt` 均无 | 0 次提及 | M0 "安装声明依赖 → 跑 pytest" 会**收集阶段直接失败**，被误判为"代码坏了" |
| 3 | 首方代码 **0 条 logging**、**162 处 `except Exception`**（`media-organizer` 82、相册 51、`spatial_lab` 26） | 全仓 grep，排除 `vendor/` | 仅"统一日志配置" | 无量化基线，M2 的"关键服务有日志"无法验收 |
| 4 | **无 CI**（无 `.github/`），`pytest` 在全部文档中 0 次出现 | 仓库根 | 0 次提及 | 所有"验证责任"靠人肉；M2 应顺手加最小 CI |
| 5 | `docs/08` 与 `docs/09` 结论**互斥**（前者说工作台已改为纯 API，后者仍在用 `/api/nas/*`） | `docs/08`、`docs/09`、`api_app.py:271-452` | 泛化为"文档存在矛盾" | 执行者会按 `docs/09` 删掉仍在使用的接口 |
| 6 | 8810 **反向代理** 8090（`/api/v1/hub/*`） | `extra_routes.py:28`、`:711`、`:730` | 拓扑图把 Organizer 画成并列模块 | 真实依赖是"相册核心功能依赖 media-organizer"，与"保持独立"表面一致、实际耦合 |
| 7 | `rescan_libraries` 单函数 **269 行** | `store.py:1034` 起 | 只说"拆分 AlbumStore" | 拆分缺安全网；`docs/11` 的 B4 第 0 步（黄金用例）应保留 |
| 8 | `media-organizer` 的 README 引用的 `.bat` 启动器**实际不存在** | `services/media-organizer/README.md` | 未提 | M2 说"修复失效链接"，但没指出是缺文件而非写错路径 |

第 1、2 条是会直接让 M0/M2 卡住的，建议合并进 V2.1。

---

## 8. 工期差异的真实原因

| 口径 | 估算 | 含哪些 |
|---|---|---|
| V2.0 | 18–30 人日 | M0–M7 全量：含新建 Portal、FastAPI 迁移、前端模块化、文档体系重建 |
| `docs/11` | 4.5–5 天 | 只做结构 + 边界 + 安全网，不含 M6/M7b |

**不是速度差，是范围差**。但需要承认：`docs/11` 的估算偏乐观，缺了三件事——NAS 侧验证、数据库备份/恢复演练、回滚演练。按 V2.0 的口径（含验证）重估：

- 去掉 M6（Portal 新建 + 前端 1 万行模块化 + FastAPI 迁移）与 M7b：**12–20 人日**更可信。
- 只做 P0/P1（M0 + M1 + M2 + M3 + 纯搬迁）：**6–9 人日**。
- 若坚持 Full 且包含 M6：18–30 偏紧，M6 单独就值 5–8 天（`MoviesWallView.vue`、`ProVideoPlayer.vue` 两个巨型组件的拆分，加上 1 万行前端的模块边界重划）。

---

## 9. 建议的合并动作

1. **采纳 V2.0 的 §1 / §3.1 / §5 / §9 / §11 / §13** 作为产品基线；把 `docs/11` 降级为"执行附录"，不再单独主张结构。
2. **替换 §4 结构**为飞牛兼容版：
   - `apps/album/` = 整个飞牛应用包（`manifest` `cmd/` `app/` `config/` `frontend/` `scripts/` 原样整包搬），**内部不得重排**。
   - `apps/studio3d/` = `src/spatial_lab` + `viewer/` + `platforms/` + `scripts/`（`src` 内部拆分留到 M7b）。
   - `apps/hub/` = `fnos-apps/fnos_hub`。
   - `services/media-organizer/` 原地不动。
   - `outputs/` `models/` `vendor/` `samples/` 留仓库根。
3. **在 §4.1 增加"不可动清单"**：`appname=spatial_album`、`DATA_DIR`、`requirements.txt` 必须留在 `app/server/`、`SERVER_PY` 与目录内容一致、`outputs/` 在根、`apps/<app>` 必须 2 层。
4. **M0 增两项**：`numpy` 缺失、硬编码 TMDB key（含轮换，不只是移出 Git）。
5. **M2 增一项**：最小 CI（`pytest` + `vue-tsc --noEmit` + `npm run build` 三条命令）。
6. **M4 之前插入 M3.5「部署能力升级」**：`deploy.py` 改为目录枚举 + 子包支持 + 上传后断言（远端文件数/模块可导入），否则 M4 的拆分无法上线。
7. **M7 拆为 M7a（纯搬迁，可提前到 M2 之后）/ M7b（内部重排，保持最后）**。
8. **删除 `apps/media_center` 新建项**，改为"8899 正名为 Portal + README 重写 + `PROXY_TARGETS` 补 8765 部署说明"。

---

## 10. 待决定的一件事

V2.0 的 D3 是 **Full**。建议改为 **"Full 为目标、分期交付"**：第一批只做到 M3.5（保护现状 + 文档 + 卫生 + 数据边界 + 部署能力），验收通过后再决定是否进 M4–M6。

理由：M0–M3.5 的产出是**可逆的**（文档、配置、schema 迁移机制、部署脚本），而 M4 之后（拆 store、抽 media_core、前端重写）每一步都在动生产路径。先把可逆的部分做完，再决定要不要付不可逆的代价。

---

## 11. 现场核实补充（评审后追加，只读采集）

上机只读采集（`ssh b1ue@192.168.68.146`，未改任何配置、未重启任何服务），**推翻了本评审的两条判断**：

| 项 | 此前判断 | 现场实测 |
|---|---|---|
| 8765 位置 | "待确认"（V2.0 §2.2、§13-1） | **在 NAS 上**：`spatial-3d-lab.service` active running，`0.0.0.0:8765` |
| 8090 位置 | 本评审推测"Windows 侧 CLI" | **在 NAS 上**：`fnos-media-hub.service`，属主 `b1ue`，工作目录 `/vol1/1000/tools/media-organizer` |
| 服务拓扑 | 可能跨 2 台机器 | **同机四进程**（hostname `grey`），hub 的 `127.0.0.1` 代理假设成立 |
| 8765 源码 | 假设来自仓库 `src/` | 实际运行 `/vol1/@appdata/spatial-3d-lab/src` 的**手工镜像**；md5 与仓库一致（`api_app.py` `8036ab…`、`viewer/index.html` `ccfb96…`） |

### 11.1 三条隐藏耦合（V2.0 与 `docs/11` 都没有）

1. **8765 借用 8810 的 venv**：`ExecStart=/vol1/@appdata/spatial_album/.venv/bin/python`。相册若被卸载并清理 appdata，8765 一起失效。
2. **8765 源码是第三份副本**：仓库 → `/vol1/@appdata/spatial-3d-lab/src`，无脚本、无版本号、无校验。改 `src/` 后必须手工再同步，否则"改了没生效"。
3. **8090 在用户 home**：`/vol1/1000/tools/media-organizer`，不在 `@appcenter`，不受应用备份策略覆盖，也没有部署脚本。

### 11.2 其他实测

- `album_app.db` **20.5 MB**，且带 `-wal`（404 KB）/ `-shm`；同目录还有一个 **0 字节的 `album.db`**（属主 `b1ue`）——备份脚本很容易抓错。
- `outputs/` **149 MB**，在 appdata 而非仓库；`info.log` 3.78 MB，但只是 `cmd/main` 的 shell 重定向，应用层仍是 0 条 logging。
- 存在一个 `spatial-album.service` 处于 `failed / not-found`，`/etc/systemd/system/` 下无任何 unit 引用它——属历史残留，不影响运行，但会污染 `systemctl` 输出。
- `SPATIAL_LAB_MAC_HOST=mac`：8765 在 NAS 上，重计算指向 Mac。所谓"工作站模式"是**同机 API + 远程算力**，不是两套部署。

### 11.3 本评审自身的更正

- 第 7 节第 3 行原写"66 处 `except Exception`"，实测 **162 处**（`media-organizer` 82、相册 51、`spatial_lab` 26、hub 2、scripts 1）。`docs/10` 已同步更正。
- 口头判断"media-organizer 是 Windows 侧工具"错误，它以 `b1ue` 身份常驻 NAS。V2.0 §3.3 把它标为"飞牛 NAS"是**对的**。

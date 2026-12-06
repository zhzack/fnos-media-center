# 文档索引

> 这个仓库的文档分四类：**现状**（代码现在是什么样）、**决策**（为什么这么改）、
> **计划**（还没做的）、**手册**（怎么做某件事）。混着读容易把"计划"当成"现状"，
> 所以每篇都标了状态。**找不到该读哪篇时，先看这张表。**

## 1. 先读这三篇（新人/新会话入口）

| 文档 | 内容 | 状态 |
|---|---|---|
| [`../AGENTS.md`](../AGENTS.md) | 在本仓库工作前必读：铁律、验证命令、约定、已知陷阱 | 权威 |
| [`14-deploy-runbook.md`](14-deploy-runbook.md) | 三个服务怎么部署、怎么确认生效、怎么回滚 | 权威 |
| [`10-architecture-audit-2026-12.md`](10-architecture-audit-2026-12.md) | 架构体检：8 类问题、证据行号、方案对比 | 现状快照（2026-12） |

## 2. 现状：代码现在是什么样

| 文档 | 内容 | 备注 |
|---|---|---|
| [`09-fnos-album-app-and-api.md`](09-fnos-album-app-and-api.md) | 相册 App 的能力、HTTP API、打包部署、**运行时拓扑（实测）** | API 契约以 §3 为准 |
| [`15-data-ownership.md`](15-data-ownership.md) | 15 张表归谁、`migrations.py` 怎么用、跨域为什么不许读表 | 改表结构前必读 |
| [`08-nas-photos-and-history.md`](08-nas-photos-and-history.md) | 3D 侧直连 NAS 照片（SMB / 飞牛 `photo.db`）、产物映射、生成历史库 | 旧路径，计划 M4 收口为适配层 |
| [`07-http-api-guide.md`](07-http-api-guide.md) | 8765 的 REST 接口与工作台用法 | |
| [`13-baseline-2026-12-06.md`](13-baseline-2026-12-06.md) | T0 基线：备份、环境、测试结果、前端构建、NAS 拓扑、数据库备份校验 | 改动前对照用 |

## 3. 决策与计划

| 文档 | 内容 | 状态 |
|---|---|---|
| [`飞牛NAS媒体中心_整体架构调整与全量整改实施计划_V2.1.md`](飞牛NAS媒体中心_整体架构调整与全量整改实施计划_V2.1.md) | **当前有效的整改计划**：现场事实、六条不可动约束、M0–M7 批次、验收清单 | **权威** |
| [`12-plan-v2-review.md`](12-plan-v2-review.md) | 对 V2.0 的逐条评审：数据核对、六条硬编码假设、重复建设、顺序裁决、遗漏事实 | 过程记录 |
| [`飞牛NAS媒体中心_整体架构调整与全量整改实施计划_V2.0.md`](飞牛NAS媒体中心_整体架构调整与全量整改实施计划_V2.0.md) | 初版计划 | **已被 V2.1 取代**，勿按它执行 |
| [`11-refactor-plan.md`](11-refactor-plan.md) | 按「媒体中心为主产品」重排的修改计划 | **已被 V2.1 取代**，保留为过程记录 |

> 为什么保留被取代的两份：它们记录了"为什么不是那个方案"（例如为什么不新建 `apps/media_center`、
> 为什么不能把 `apps/album` 内部改成 `api/domain/repositories`）。删掉就会有人重新提一遍。

## 4. 3D 方案手册（按硬件分工）

| 文档 | 场景 |
|---|---|
| [`01-vision-pro-architecture.md`](01-vision-pro-architecture.md) | 整体设想与架构 |
| [`02-solutions-and-hardware-matrix.md`](02-solutions-and-hardware-matrix.md) | 方案 × 硬件对照表 |
| [`03-setup-single-image-sharp-depthpro.md`](03-setup-single-image-sharp-depthpro.md) | 单图 → 3D（SHARP / DepthPro） |
| [`04-setup-apple-object-capture.md`](04-setup-apple-object-capture.md) | Mac：Apple Object Capture |
| [`05-setup-colmap-and-brush-3dgs.md`](05-setup-colmap-and-brush-3dgs.md) | Windows + RX 9070 XT：COLMAP + Brush（3DGS） |
| [`06-setup-vggt-openmvs-hunyuan3d.md`](06-setup-vggt-openmvs-hunyuan3d.md) | VGGT / OpenMVS / Hunyuan3D-2 |

## 5. 状态标记约定

- **权威**：与代码同步维护，冲突时以它为准。
- **现状快照**：某次只读诊断的产物，会随代码漂移；引用前先核对行号。
- **已被取代**：保留作决策依据，不要按它执行。

## 6. 新增文档时

- 编号接在 `15` 之后；一次性诊断用 `YYYY-MM` 后缀（如 `10-architecture-audit-2026-12.md`）。
- 结论必须带 `文件:行号`，无法验证的写「假设」，不要写成事实。
- 加进本索引，并标注状态——**没有索引的文档等于不存在**。
- 提交前跑 `python scripts/check_doc_links.py`（CI 也会跑），断链会直接让流水线失败。

## 7. 自动化

| 位置 | 作用 |
|---|---|
| `.github/workflows/ci.yml` | pytest（py3.11 + 3.12）、前端类型检查与构建、文档链接与换行符 |
| `scripts/check_doc_links.py` | 检查 Markdown 相对链接（跳过代码块与 http 链接） |
| `scripts/check_schema_registry.py` | 新增 `CREATE TABLE` 必须登记归属，否则 CI 失败 |
| `scripts/deploy_studio3d.py --check` | 8765 源码同步的只读比对 |
| `fnos-apps/spatial_album/scripts/deploy.py --check-only` | 8810 模块枚举与远端导入自检 |

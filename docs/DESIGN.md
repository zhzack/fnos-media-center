# 飞牛 NAS 媒体中心设计系统契约（DESIGN.md）

> **状态**：权威（v2.2） · 对应令牌源码 [`apps/album/frontend/src/design/tokens.css`](../apps/album/frontend/src/design/tokens.css) · 配套 Skill：`.agents/skills/media-center-ui-design/SKILL.md`

## 1. 产品气质与视觉方向（Operate + Cinema）

本产品是**暗色优先的高密度个人媒体中心**（相册 · 影视墙 · 追番 · 搜片下载 · 3D 重建），视觉定位遵循三条核心原则：

1. **内容主角化（Media-First）**：界面骨架采用中性低饱和深灰层级（`--bg-app: #101214` → `--bg-surface: #17191c` → `--bg-raised: #1e2124`），把色彩空间让渡给海报、剧照与视频画面。
2. **语义色彩克制**：全局主色统一为 `--brand`（深色 `#4fb8c9` / 浅色 `#0f7b8a`），辅以语义状态色（`--success` / `--warning` / `--danger` / `--info`）与六个域标识色（`--domain-photo|cinema|bangumi|acquire|recon|platform`）。**禁止在组件中混用未登记的 Tailwind 蓝色 `#38bdf8`、亮紫 `#7c5cff` 或硬编码暗底 `#0b101b`**。
3. **双主题对等**：默认暗色，同时完整支持 `[data-theme="light"]`。除视频黑底与海报叠加半透明蒙层外，所有文字、边框、徽章、卡片底色必须通过语义 CSS 变量自适应双主题。

## 2. 核心设计令牌速查

| 用途 | 令牌变量 | 规范 |
|---|---|---|
| 页面 / 卡片 / 浮层底色 | `--bg-app`, `--bg-surface`, `--bg-raised`, `--bg-sunken`, `--bg-hover`, `--bg-chip` | 严禁写死 `#0b101b`、`#101724`、`#161b26` 等背景 |
| 文本层级 | `--fg-default`, `--fg-muted`, `--fg-subtle`, `--fg-inverse` | 常规正文用 `--fg-default`，元信息用 `--fg-muted` |
| 边框 | `--border-subtle`, `--border-default`, `--border-strong` | 卡片默认 `1px solid var(--border-subtle)`，悬停/激活切 `--brand` |
| 语义状态 | `--brand`, `--brand-surface`, `--success`, `--warning`, `--danger`, `--info` | 评分用 `--warning`，个人评分用 `--brand`，喜欢用 `--danger`，已看用 `--success` |
| 间距 / 圆角 / 动效 | `--sp-1..12`（4px 网格），`--radius-xs..full`，`--dur-fast/base/slow` | 动效只过渡 `opacity` / `transform` / `border-color` / `background-color` |

## 3. 页面布局与用户动线规范

1. **单侧边栏与高画布占比**：全站仅有左侧 `AppSidebar` 一根主导航栏，子页面禁止再叠加第二根常驻侧边栏；影视墙通过顶部单行胶囊条（`MoviesNavStrip`）与媒体库下拉筛选释放横向海报画布（桌面多显 1–2 列海报，移动端零双侧栏堆叠）。
2. **高频观影 vs 低频运维分层**：
   - 影视墙工具栏只保留筛选/排序/分组/密度/横竖版/待播，扫描、批量刮削、补封面、JAV 整理、目录管理收纳进 `⚙ 库管理 ▾`。
   - 影片详情操作栏只保留播放/喜欢/已看/评分/连播/待播/外部播放，刮削/匹配/换源/分类/合并/清理/删除收纳进 `⚙ 影片管理 ▾`。
   - 搜片追番中心收敛为 4 个一级入口（`全网搜片` · `自动追番` · `下载队列` · `🧰 运维工具箱 ▾`）。
3. **全局统一找片动线（`⌘K`）**：顶部搜索框在任意页面输入片名/演员/番号即可实时联动本地片库（详情 + 一键直播）、演员主页与一键跳转全网搜片（`#/hub?tab=search&q=...`）。

## 4. 媒体卡片与导航交互规范

1. **统一双链接卡片契约（影视墙、演员页、详情关联作品全站一致）**：
   - **封面区域**：真实 `<a :href="#/movies?movieId=X&play=1">` —— 左键直接播放（并把当前筛选/分组/演员列表加入播放列表），中键 / Ctrl+点击 / 右键「新标签页打开」在新标签页直接播放。
   - **标题区域**：真实 `<a :href="#/movies?movieId=X">` —— 左键打开详情页（不自动播），中键 / Ctrl+点击 / 右键在新标签页打开详情页。
2. **统一影片详情 + 内嵌播放页**：
   - 详情页点击播放后，顶部展开内嵌播放器舞台，下方**持久保留完整详情内容**（操作栏、简介、演职人员、选季选集、文件与技术规格），绝不销毁详情上下文。
3. **全屏沉浸铁律**：
   - 唯一全屏宿主为 `#movie-player-stage`（包含播放器与右侧滑出播放列表）。
   - 单屏双击切换全屏/退出全屏；分屏双击切换窗格独占/还原。
   - 全屏空闲（`stage-idle`）时隐藏鼠标指针、底部控制条与分屏工具条；单屏模式不展示多屏网格顶栏。
4. **顶部导航回主页**：
   - 任何子视图（详情 / 播放 / 演员 / 发现 / 追番）点击左侧「影视墙」均立即重置回到影视墙主页并清理临时分屏会话。

## 4. 自动化视觉令牌门禁

运行 `python scripts/check_ui_tokens.py` 检查前端 `.vue` 文件中的**硬编码色值（`#hex`）**与**模板内联颜色 `style="...background/color..."`**，与 `scripts/file_size_baseline.json` 一样采用**只降不升基线门禁**，防止视觉债回流。

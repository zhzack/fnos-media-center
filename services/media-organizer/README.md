# JAV 番号智能嗅探、磁力检索与自动下载工具箱

一套专为 JAV 资源收集打造的全流程、一体化自动化工具。从**网页番号提取**、**健康度智能选种**、**中字/无码偏好过滤**，到**实时 Tracker 探针校验**、**历史多版本自动归档**以及**内置免安装命令行极速下载**，一条命令搞定全流程。

---

## 🌟 核心功能特性

- 🔍 **万能智能搜索 (番号 / 电影名自动分流)**：
  - **一体化检索入口**：无需区分命令，直接在 [search.bat](search.bat) 或 `search.py` 中输入任意内容；
  - **全自动类型判断**：输入 `CAWD-980` / `cawd069` / `FC2-PPV-1234567` 自动走 JAV 专属引擎；输入 `流浪地球` / `奥本海默` / `Inception` 自动走 TMDB + 电影多源引擎；输入网址自动抓取页面番号；
  - 亦支持在主菜单 [run.bat](run.bat) 中按 `9` 随时使用。
- 🌐 **全自动番号智能嗅探**：
  - **网址直接解析**：支持直接输入网页 URL（如 `x18r.com` 演员作品页、影视论坛等），自动提取整页全部番号；
  - **剪贴板一键读取**：针对部署了 Cloudflare 人机防护的网站（如 `Jable.tv`），提供专属控制台 1 秒提取脚本，结合剪贴板一键完成秒级导入；
  - **智能格式规整**：自动将 `cawd980`、`prwf_010` 规整为国际标准大写格式 `CAWD-980`、`PRWF-010`，兼容 FC2 及一本道/加勒比等系列。
- 🎯 **智能评分与死种规避**：
  - 自动读取发布做种数与下载量进行加权排序，永远优先选择当前健康度最高的种子；
  - **防死种保护**：对全网 0 做种的“假中字/死种”进行自动降权，自动回退到健康做种的原版高清资源，防止下载卡在 0%；
  - 支持一键优先匹配**中文字幕版（`-zh`）**或**无码破解/高清还原版（`-un`）**。
- ⚡ **原生 UDP Tracker 实时探针（`-v`）**：
  - 深度集成原生 BitTorrent UDP 协议探测器，运行前可毫秒级向全球顶级 Tracker（如 `tracker.opentrackr.org:1337`）发送探测包，精确汇报**全网实时在线做种人数（Live Seeders）**。
- 🚀 **种子直通与内置命令行极速下载（`--download`）**：
  - **0 秒跳过元数据等待**：自动通过 HTTP 预下载原版 `.torrent` 种子文件，彻底告别普通磁力漫长的 `[METADATA]` 协商等待；
  - **内置绿色 Aria2**：预置免安装、单文件原生 `aria2c.exe`，无需安装任何客户端，终端内直接呈现实时下载速度、节点数与动态进度条，支持随时 `Ctrl+C` 断点续传。
- 📂 **三重历史归档防丢机制**：
  - 杜绝多次检索导致之前辛苦找出的磁链被覆盖；
  - 每次检索自动生成**时间戳独立快照**，并维护一份可用 Excel 直接打开的 **`all_history.csv` 全局历史台账**与全量去重的 **`all_magnets_history.txt` 磁链库**。
- 🔌 **多生态下载客户端无缝对接**：
  - 导出纯磁链列表（直接全选粘贴进迅雷、115网盘、BitComet、PikPak）；
  - 一键唤醒本地 Windows 默认 BT 客户端（`--launch`）；
  - 自动推送到 **qBittorrent WebUI** 或 **Aria2 RPC** 下载服务端。

---

## 📁 目录与文件架构

```text
jav-magnet-downloader/
│
├── bin/
│   └── aria2c.exe              # 内置免安装纯命令行极速下载核心
│
├── history/                    # 三重历史归档目录（永不丢失记录）
│   ├── all_history.csv         # 全局番号历史台账 (带精确时间/番号/做种数/大小/标签，Excel双击即看)
│   ├── movie_history.csv       # 全局电影历史台账 (带片名/年份/分辨率/体积/做种数/来源/Hash)
│   ├── all_magnets_history.txt # 全局历史磁力链接库 (全量累加自动去重)
│   ├── magnets_2026xxxx.txt    # 每次运行生成的独立时间戳纯磁链快照
│   └── results_2026xxxx.md     # 每次运行生成的独立时间戳详细Markdown报告快照
│
├── torrents/                   # 自动预下载的 .torrent 种子文件库
│
├── web_app.py                  # 飞牛 NAS 影视中枢 Web 服务核心 (REST API + 磁盘扫描 + Aria2调度)
├── web/
│   └── index.html              # 现代化单页 Web 控制台 (自适应手机/平板/电脑，支持任意选盘下载)
├── start_web.bat               # Windows 本地一键启动 Web 服务脚本 (http://127.0.0.1:8090)
├── search.py                   # 智能万能检索入口 (输入番号/电影名/网址均可，自动识别类型并调度对应引擎)
├── search.bat                  # 智能万能搜索 Windows 双击一键启动脚本
├── movie_downloader.py         # 智能电影/影视多源磁力检索与自动下载引擎 (TMDB识别 + 4K/1080p/中字)
├── movie.bat                   # 电影磁力检索 Windows 双击一键启动脚本
├── code_parser.py              # 番号智能解析与网页/剪贴板嗅探脚本
├── magnet_downloader.py        # 核心全自动磁力检索、健康校验与下载调度引擎
├── movie_parser.py             # 常规电影名称智能解析器 (自动过滤压制组与噪音词，提取片名与年份)
├── organize_movies.py          # 常规电影智能整理核心脚本 (规范为 电影名 (年份) 独立目录并清除垃圾)
├── organize_movies.bat         # 常规电影整理 Windows 双击一键执行脚本
├── scrape_movies.py            # 常规电影元数据与海报智能刮削脚本 (TMDB官方源 + 豆瓣双引擎)
├── scrape_movies.bat           # 常规电影刮削 Windows 双击一键执行脚本
├── organize_videos.py          # JAV/番号文件智能归类、规范化与垃圾清理核心脚本
├── organize.bat                # 整理工具 Windows 双击一键执行脚本 (支持拖拽文件夹)
├── organize.ps1                # 整理工具 PowerShell 启动器
├── compare_videos.py           # 多目录/多硬盘智能比对、查重与版本优选核心脚本
├── compare.bat                 # 比对去重 Windows 双击一键执行脚本 (支持拖拽两目录)
├── scrape_feiniu.py            # 飞牛影视 (fnOS) JAV 智能刮削脚本 (DMM官方源直连，生成横版+竖版双海报)
├── scrape.bat                  # 飞牛影视刮削 Windows 双击一键执行脚本
├── scrape.ps1                  # 飞牛影视刮削 PowerShell 启动器
├── feiniu_reader.py            # 自动读取飞牛影视 App (trimmedia.db) 媒体库配置目录脚本
├── feiniu_refresher.py         # 飞牛影视 (trim-media API) 媒体库实时扫描与元数据刷新触发器 (带 authx 签名与会话自动识别)
├── fnos_tool.sh                # 飞牛 NAS 原生终端交互式控制台菜单 (支持挂载盘一键选择)
├── cron_organize_and_scrape.sh # 飞牛 NAS Web 计划任务后台全自动整理+刮削执行脚本
├── sync_to_nas.py              # 飞牛 NAS 一键远程同步与部署脚本 (支持创建全局软链接)
├── sync_nas.bat                # Windows 双击一键同步部署到飞牛 NAS 脚本
├── input_codes.txt             # 待检索的番号清单文件 (一行一个，随时修改)
├── magnets.txt                 # 当前最新批次纯磁力链接 (一行一条，方便批量复制)
├── results.md                  # 当前最新批次格式化 Markdown 结果报告
├── results.json                # 当前最新批次 JSON 元数据
├── run.ps1                     # 原生 PowerShell 彩色交互式导航菜单
├── run.bat                     # Windows 双击快速启动脚本
└── README.md                   # 完整说明文档
```

---

## 🚀 常见使用场景实战指南

### 场景零：飞牛影视全能中枢 Web 控制台（手机/电脑浏览器直接访问，自由选盘下载）

已将全套工具打包为常驻后台的现代化 Web 控制台，并已作为系统服务部署在飞牛 NAS 内部（开机自启）：

- **访问地址**：
  - 飞牛 NAS（局域网内任意手机/平板/电脑）：**`http://192.168.68.146:8090`**
  - 本地运行：双击 [start_web.bat](start_web.bat) 打开 `http://127.0.0.1:8090`
- **核心特色**：
  1. **万能智能搜索**：输入片名、番号或网址，自动识别并多源聚合检索，电影自动匹配 TMDB 官方海报与评分；
  2. **自由挑选 NAS 存储位置**：自动扫描并列出飞牛影视已配置的媒体库文件夹（电影库/网剧库/动漫库/番号库）与所有外接硬盘，点击即可切换，亦支持手动输入任意自定义路径；
  3. **一键直下到 NAS 对应盘**：点击「🚀 下载到所选盘」，直接下发至飞牛 NAS 原生 `aria2c`，完全不消耗手机或电脑的流量与存储；
  4. **实时下载任务管理**：实时查看下载网速、进度条、做种节点，并支持暂停/恢复/删除任务；
  5. **一键联动飞牛影视**：提供「🔄 一键刷新飞牛影视」与「🧹 智能整理刮削」按钮，下载完成直接完成媒体库建档。

---

### 场景一：在 Jable.tv 等网站浏览演员/分类页，一键批量提取并查找磁链

由于 `Jable.tv` 部署了 Cloudflare Turnstile 验证盾，外部脚本无法直接联网爬取，但通过**控制台一秒复制 + 本地一键读取**，体验最为丝滑：

1. 在浏览器打开目标 Jable 网页（如模特页面或影片列表页）；
2. 键盘按 **`F12`** 打开开发者工具，切换到 **Console（控制台）**；
3. 粘贴以下代码并回车：
   ```javascript
   (() => {
     let found = [];
     document.querySelectorAll('a').forEach(a => {
       let url = a.getAttribute('href') || a.href || '';
       let m = url.match(/\/videos?\/([a-zA-Z0-9-_]+)/i);
       if (m && m[1] && m[1].length >= 4) found.push(m[1]);
     });
     if (found.length === 0) {
       let matches = document.documentElement.innerHTML.match(/[a-zA-Z]{2,6}[-_]\d{3,5}/g) || [];
       found.push(...matches);
     }
     let list = [...new Set(found.map(x => {
       x = x.toUpperCase();
       let m = x.match(/^([A-Z]{2,6})(\d{3,5})$/);
       return m ? `${m[1]}-${m[2]}` : x;
     }))];
     let ignore = new Set(['1080P', '720P', '4K', 'UTF-8', 'WIDTH', 'HEIGHT', 'MODELS', 'ACTORS']);
     list = list.filter(x => !ignore.has(x) && x.length >= 5);
     if (list.length > 0) {
       copy(list.join('\n'));
       console.log(`%c🎉 成功提取到 ${list.length} 个番号并已自动复制到剪贴板！`, 'color: green; font-size: 14px; font-weight: bold;');
     }
     return list;
   })();
   ```
4. 看到绿色成功提示后，直接切回 PowerShell 终端执行**一步到位命令**：
   ```powershell
   python magnet_downloader.py -cb -zh
   ```
   > 自动完成：从剪贴板提取全部番号 -> 存入 `input_codes.txt` -> 立即查找所有最佳做种磁链 -> 导出清单与历史归档！

---

### 场景二：在 x18r.com 或其他常规影视网站，直接输入网址全自动搞定

对于无强力 Cloudflare 盾的页面（如 x18r 演员作品列表、论坛贴等），直接传入网址即可一步直达磁链：

```powershell
python magnet_downloader.py -u "https://x18r.com/browse?actor=6352&page_size=12" -zh
```
> 工具会自动访问网页 -> 嗅探出全部番号 -> 自动开始逐一寻找高健康度磁力并保存！

---

### 场景三：手头已有若干番号，想快速找资源

直接在命令行传入番号查询：
```powershell
python magnet_downloader.py -c CAWB-069 CAWD-980 SNOS-477 -zh
```
或者直接在 [input_codes.txt](input_codes.txt) 中每行写一个番号，然后直接运行：
```powershell
python magnet_downloader.py -zh
```

---

### 场景四：不打开任何第三方软件，直接在终端里前台极速下载

加上 `--download` 参数即可无缝调起内置的 `aria2c`：
```powershell
# 1. 对 input_codes.txt 中的番号进行检索并直接在终端前台下载
python magnet_downloader.py -zh --download

# 2. 自定义视频下载保存目录 (默认保存在 ./downloads)
python magnet_downloader.py -zh --download --dir "D:\Movies\JAV"
```
终端会呈现高频刷新的下载仪表盘（实时显示真实文件名、下载网速、已连接做种人数 `SD:xx`、剩余时间 `ETA`），随时按 `Ctrl + C` 可安全暂停，下次再次启动会自动**断点续传**。

---

### 场景五：推送到远程或本机的下载器（qBittorrent / Aria2 RPC）

```powershell
# 推送到 qBittorrent WebUI (需在 qB 选项中开启 WebUI，默认端口 8080)
python magnet_downloader.py --qb --qb-host http://127.0.0.1:8080 --qb-user admin --qb-pass adminadmin

# 推送到 Aria2 RPC 服务端
python magnet_downloader.py --aria2 --aria2-rpc http://127.0.0.1:6800/jsonrpc --aria2-secret your_token
```

---

### 场景六：全网电影/大片智能搜索与磁力获取 (支持中英文片名、4K/1080p、中文字幕)

不仅能搜番号，还可以全网搜索**华语院线热片、欧美大片、动漫剧场版**等常规影视资源：

- **TMDB 智能识别**：联动 TMDB 官方电影数据库，自动匹配影片官方中文名、外文原名、上映年份与评分；
- **全球多源聚合**：同时聚合 **SolidTorrents**（华语资源极佳）、**ThePirateBay**（欧美大片做种数破千）与 **Nyaa**（动漫与亚洲片源）；
- **画质音轨多维标签**：自动提取识别 `4K UHD`、`1080p`、`BluRay`、`REMUX`、`WEB-DL`、`杜比视界 (DV)`、`杜比全景声 (Atmos)` 等关键标签；
- **专属中字国语优选 (`-zh`)**：智能匹配内嵌中字、简繁双语字幕、国语音轨版本，自动排查并降权纯外语生肉；
- **全流程生态集成**：支持交互式选种、直接保存 `magnets.txt`、内置命令行 `aria2c` 极速下载、唤醒迅雷/系统默认客户端以及推送到 qBittorrent；
- **专属历史台账**：每次搜索自动存入 `history/movie_history.csv`（可用 Excel 直接查阅）及时间戳快照。

#### 1. 快速使用
- **双击 [movie.bat](movie.bat)**：直接输入电影名即可进入交互选种；
- 或者运行 [run.bat](run.bat) / [run.ps1](run.ps1) 主菜单，输入 **`M`**。

#### 2. 常用命令行示例
```powershell
# 1. 智能搜索并进入交互选种界面 (支持中文、英文、拼音)
python movie_downloader.py -q "奥本海默"

# 2. 优先匹配中文字幕/国语音轨版本，自动选择前 3 条磁力
python movie_downloader.py -q "奥本海默" -zh --top 3

# 3. 搜索并限定 4K UHD 超高清画质
python movie_downloader.py -q "流浪地球" --res 4k

# 4. 搜索并直接在终端调用内置命令行工具 (aria2c) 极速下载
python movie_downloader.py -q "周处除三害" --download

# 5. 搜索后直接唤醒本地系统默认BT客户端 (迅雷 / BitComet / qB 等)
python movie_downloader.py -q "Inception" --launch

# 6. 自定义做种数排序并过滤死种
python movie_downloader.py -q "沙丘" --min-seeds 5 --sort seeds
```

---

### 场景七：视频下载完成后，一键智能归类与规范化整理（媒体库刮削整理）

视频下载完成后，通常会包含网站广告前缀（如 `489155.com@`、`4k2.me@`）、各种中文字幕/无码修饰后缀（`-C`、`-UC`、`_FHD_CH`）以及散落的 `.torrent`、`.nfo` 垃圾文件。

使用本工具箱内置的整理套件，可一键完成**清洗、重命名为纯正番号、按系列分文件夹归类**并**彻底清理垃圾文件**：

#### 方式一：双击一键执行（最方便）
- 直接双击运行 **`organize.bat`**。
- 脚本会先以 **Dry-Run 预演模式** 列出所有待重命名与归类的文件，提示您确认 `(Y/N)` 后安全执行。
- **支持拖拽文件夹**：也可以将任意包含视频的文件夹直接拖动到 `organize.bat` 上进行整理！

#### 方式二：在总控菜单中运行
- 双击运行 **`run.bat`** 或在终端执行 `.\run.ps1`，输入选项 **`O`** 即可调起整理程序。

#### 方式三：命令行自由调度
```powershell
# 1. 默认对外接存储共享盘进行整理 (预演模式，仅查看不改动)
python organize_videos.py --dry-run

# 2. 确认无误后正式执行整理
python organize_videos.py

# 3. 指定任意其他本地或网络目录整理
python organize_videos.py -d "D:\Downloads\JAV"
```

---

### 场景七：多目录/多硬盘智能比对与查重挑选（跨盘去重与画质优选）

当您拥有多块硬盘（例如两块 500GB 外接硬盘 `X:\` 与 `Y:\`，或本地盘与网络盘），各盘可能下载了相同番号的资源，且画质/大小各不相同。

使用比对工具可自动扫描所有重复番号，对比体积与修改时间，帮您一键或人工选择保留哪一份：

#### 方式一：双击一键执行（最方便）
- 直接双击运行 **`compare.bat`**。
- 按提示输入目录 A（如 `X:\`）和目录 B（如 `Y:\`），或直接把两个文件夹同时拖拽到 `compare.bat` 上。
- 提供 3 种模式：
  1. **交互挑选模式**：逐个呈现彩色对比表格，输入 `[1]` 保留 A、`[2]` 保留 B、`[K]` 跳过、`[A]` 全局自动保留最大；
  2. **自动优选模式**：一键自动保留体积更大（画质更高）的一份，清理较小多余版本；
  3. **仅预演报告**：仅扫描并输出重复对比清单，不删除任何文件。

#### 方式二：在总控菜单中运行
- 双击运行 **`run.bat`** 或在终端执行 `.\run.ps1`，输入选项 **`D`** 即可调起比对去重工具。

#### 方式三：命令行灵活调用
```powershell
# 1. 跨盘对比 X: 与 Y: 两个硬盘 (预演预览)
python compare_videos.py "X:\" "Y:\" --dry-run

# 2. 交互式比对两个目录
python compare_videos.py "X:\" "Y:\"

# 3. 自动保留体积最大者，清理冗余副本
python compare_videos.py "X:\" "Y:\" -a

# 4. 单盘内部自查重 (检查 X: 内部同番号多版本)
python compare_videos.py "X:\"
```

---

## 🖥️ 交互式菜单一览（PowerShell 启动）

双击 [run.bat](run.bat) 或在 PowerShell 中输入：
```powershell
.\run.ps1
```
将打开彩色控制台导航面板：

| 快捷键 | 模式说明 | 适用场景 |
| :---: | :--- | :--- |
| **`U`** | **网址一键直达** | 输入网页 URL -> 自动解析番号 -> 自动查找磁力并归档 |
| **`C`** | **剪贴板一键直达** | Jable 控制台复制后直接按此项，一键提取并查找磁力 |
| **`1`** | **默认推荐模式** | 直接读取 `input_codes.txt`，自动匹配最高做种数磁链 |
| **`2`** | **中文字幕优先** | 自动优先挑选带 `中文字幕` / `-C` / `中字` 标签的版本 |
| **`3`** | **追加模式检索** | 检索结果追加到现有 `magnets.txt` 末尾，不覆盖原文件 |
| **`4`** | **实时 Tracker 探测** | 开启原生 UDP 探针向全球 Tracker 实测当前活跃在线做种人数 |
| **`5`** | **终端极速下载** | 检索后无缝调起内置 `aria2c` 直接在终端高速下载 |
| **`6`** | **交互挑选模式** | 每个番号展示候选表格（包含大小/做种数/标题），由您手动挑选 |
| **`7`** | **唤醒本地客户端** | 检索后直接唤醒 Windows 默认关联的迅雷 / BitComet 等工具 |
| **`8`** | **推送到 qBittorrent** | 自动登录并推送到本机 qBittorrent WebUI 队列 |
| **`9`** | **自定义临时输入** | 临时在命令行输入几个番号进行检索 |
| **`O`** | **视频归类与清洗** | 剥离网址前缀/保留纯番号/系列前缀建文件夹/清理种子与垃圾 |
| **`D`** | **跨盘比对与去重** | 扫描两个根目录/智能按番号比对/画质优选/选择保留哪一份 |
| **`0`** | **打开历史文件夹** | 直接在 Windows 资源管理器中打开 `history` 归档文件夹 |

---

## ⚙️ 完整命令行参数速查表

`python magnet_downloader.py [OPTIONS]`

| 参数 | 缩写 | 默认值 | 功能说明 |
| :--- | :---: | :---: | :--- |
| `--codes` | `-c` | - | 命令行直接指定一个或多个待检索番号 |
| `--url` | `-u` | - | 传入网页网址，自动提取番号并无缝衔接查找磁力 |
| `--clipboard` | `-cb` | - | 读取剪贴板文本，自动提取番号并无缝衔接查找磁力 |
| `--file` | `-f` | `input_codes.txt` | 读取待检索番号的文件路径 |
| `--prefer-zh` | `-zh` | `False` | 优先推荐中文字幕版本 |
| `--prefer-un` | `-un` | `False` | 优先推荐无码/破解/还原版 |
| `--verify` | `-v` | `False` | 开启向全球公共 Tracker 发送 UDP 探测包，校验真实做种人数 |
| `--download` | `--cli` | `False` | 检索后在终端调起内置命令行下载器 (aria2c) 高速下载 |
| `--dir` | - | `downloads` | 指定命令行下载的文件保存目录 |
| `--append` | `-app` | `False` | 以追加模式写入 `magnets.txt`（自动去重），防止覆盖 |
| `--all` | `-a` | `False` | 导出所有匹配到的有效磁力（而非仅选最佳的一个） |
| `--interactive`| `-i` | `False` | 交互模式，逐个番号以表格形式呈现供人工挑选 |
| `--output` | `-o` | `magnets.txt` | 纯磁力链接导出文件路径 |
| `--report` | - | `results.md` | 格式化 Markdown 报告导出路径 |
| `--json` | - | `results.json`| 格式化 JSON 数据导出路径 |
| `--launch` | - | `False` | 调用本地系统默认关联的 BT 客户端打开磁力 |
| `--qb` | - | `False` | 自动推送到 qBittorrent WebUI |
| `--qb-host` | - | `http://127.0.0.1:8080` | qBittorrent WebUI 地址 |
| `--qb-user` | - | `admin` | qBittorrent 用户名 |
| `--qb-pass` | - | `adminadmin` | qBittorrent 密码 |
| `--aria2` | - | `False` | 自动推送到 Aria2 RPC |
| `--aria2-rpc` | - | `http://127.0.0.1:6800/jsonrpc` | Aria2 RPC 服务地址 |
| `--proxy` | - | - | 配置 HTTP/SOCKS 代理（例如 `http://127.0.0.1:7890`） |
| `--mirror` | - | `https://sukebei.nyaa.si` | 自定义数据源镜像站网址 |

---

## 🐮 飞牛 NAS (fnOS) 原生部署与运行指南

本工具集已原生部署于飞牛 NAS 服务器（`192.168.68.146`），安装路径为 `/vol1/1000/tools/media-organizer`。无需在 Windows 电脑上挂载运行，NAS 自身即可实现**视频自动规范化整理**、**DMM官方源极速刮削生成海报/NFO**与**多目录查重比对**！

### 方式一：SSH 终端交互式控制台（推荐）

通过 SSH 登录飞牛 NAS 后，直接运行交互式控制台菜单：
```bash
ssh b1ue@192.168.68.146
fnos-tool
# 或者直接执行：bash /vol1/1000/tools/media-organizer/fnos_tool.sh
```
控制台会自动联动飞牛影视 APP 数据库，秒级读取已绑定的媒体库文件夹，并提供分类清晰的 14 项全能数字菜单：

#### 🔍 磁力检索与极速下载专区 (内置多源聚合 + aria2c)
- `[1]` **智能万能搜索 (输入番号或电影名，自动识别调度对应引擎)**：随手输入番号或电影片名，自动识别并调用对应引擎，可直接调用飞牛本地 aria2c 高速下载至 NAS；
- `[2]` **电影多源磁力检索 (TMDB双语联动 + 4K/1080p/中字优选)**：聚合 SolidTorrents + ThePirateBay + Nyaa，智能提取 4K/1080p/中字资源；
- `[3]` **番号专属磁力检索 (Sukebei + 防死种算法 + Tracker探针)**：自动剔除死种，优先中文字幕与无码破解版；

#### 🎬 常规电影媒体库管理 (TMDB + 豆瓣双引擎)
- `[4]` **一键全流程：常规电影 自动整理 + 智能刮削**：一键自动将散落的电影规范为 `电影名 (年份)` 独立目录，自动过滤压制组并直连 TMDB 下载官方中文高清海报、横版背景壁纸与 NFO；
- `[5]` **智能整理常规电影**：规范单片目录结构，同步迁移伴随字幕，自动清除 macOS 产生的 `._*` 隐藏文件与残留种子；
- `[6]` **智能刮削常规电影**：多候选词深度匹配 TMDB / 豆瓣，生成标准本地 `movie.nfo` 并下载 2:3 官方竖版海报 (`poster.jpg`) 与 16:9 横版全景壁纸 (`fanart.jpg`)；

#### 🔞 番号 / JAV 媒体库管理 (DMM 官方引擎)
- `[7]` **一键全流程：番号视频 自动整理 + 智能刮削**：按 `系列/番号/番号.mp4` 独立分层并极速刮削生成双规格封面；
- `[8]` **智能整理番号视频**：规范番号大小写，剥离广告前缀，同步字幕与周边文件；
- `[9]` **智能刮削番号视频**：DMM 原生高精裁剪引擎，同时生成无黑边 2:3 竖版海报 (`poster.jpg`) 与展开式横版封面 (`fanart.jpg`)；

#### 🛠️ 辅助管理与飞牛影视联动
- `[10]` **多盘/多目录影视查重比对**：跨盘检测重复影片，智能保留高画质大文件，清理冗余副本；
- `[11]` **执行后台计划任务**：一键触发跨库自动整理与刮削任务；
- `[12]` **深度清理 macOS 隐藏垃圾**：彻底扫描并清除整个目录下的 `._*` 苹果隐藏缓存与空文件夹；
- `[13]` **实时刷新飞牛影视元数据**：秒级直连飞牛影视 internal API（带安全 authx 动态签名），下发目录扫描与元数据重载任务，立竿见影；
- `[14]` **查看飞牛影视 APP 媒体库配置**：在终端直接查看飞牛影视已配置的全部媒体库名称、分类及关联存储路径。

> [!TIP]
> **全自动元数据刷新机制**：在执行刮削任务（无论是常规电影还是番号 JAV，或是 Web 计划任务后台自动执行）后，系统会**全自动通知飞牛影视 APP 实时重新加载媒体库与元数据**，您完全无需在飞牛手机 App 或网页端手动点击“刷新”，打开即可秒级看到更新后的海报与简介！

### 方式二：飞牛 fnOS Web 界面「计划任务」自动执行（100% 全自动跨库联动）

本工具已全面联动飞牛影视数据库（`trimmedia.db`），**无需手动填写任何文件夹路径**！脚本运行时会自动区分常规电影库与番号库进行自动化分类增量整理与刮削：
1. 打开浏览器登录飞牛 NAS Web 管理后台（`http://192.168.68.146`）；
2. 打开 **控制面板** -> **计划任务** -> 点击 **创建计划任务**；
3. 配置如下：
   - **任务名称**：`影视全自动整理与刮削`
   - **执行用户**：`b1ue` (或 `root`)
   - **触发频率**：每天一次（例如 `03:00`）或每 6 小时一次
   - **运行脚本命令**：
     ```bash
     bash /vol1/1000/tools/media-organizer/cron_organize_and_scrape.sh
     ```
     *(可选参数: `--all` 全量处理, `--movie` 仅处理电影库, `--jav` 仅处理番号库)*
4. 点击 **保存**。以后只要您在飞牛影视 APP 中添加了新的媒体库或路径，脚本下次运行时都会**全自动识别并整理刮削**，并在 `/vol1/1000/tools/media-organizer/logs/` 下保留详细的执行流水！

---

## ❓ 常见问题与排查指南 (FAQ)

#### Q1: 在控制台执行 Jable 提取脚本时，显示 `undefined` 是出错了么？
- **A**: 不是出错。`undefined` 是 Chrome/Edge 控制台对无直接返回值语句的默认显示机制。只要代码执行完毕，剪贴板中就已经完整存入了提取出的番号。**请注意切勿用鼠标去选中控制台的文字按 Ctrl+C，否则会把剪贴板刚提取的番号冲掉！**

#### Q2: 为什么控制台显示 `Array(0)`，一个番号都没提取到？
- **A**: 这是因为之前使用了单纯扫描文字的代码，而 Jable 等网站的视频卡片在前端经常只展示日文/中文翻译标题，**根本不展示英文字母番号**，番号其实只存在于 `<a>` 标签的 `href` 属性中（如 `/videos/cawd-980/`）。请务必使用本文档**场景一**中提供的专属代码，它能 100% 穿透提取链接中的真实番号。

#### Q3: 为什么有的磁力链接在第三方下载器中会卡在 0%？
- **A**: 
  1. **缺少 Tracker**：普通的裸磁链没有 Tracker 地址，受内网穿透限制难以发现节点。本工具已内置了 10 个高可用国际公共 Tracker，并自动拼接到磁链中；
  2. **死种**：全网无人上传。本工具具有**防死种保护机制**，做种数为 0 的资源会自动被降权，优先为您匹配拥有数十个健康做种者的可用资源。

#### Q4: 本地网络无法直连海外数据源或 Tracker 怎么办？
- **A**: 如果您的网络环境受限，只需在任意命令末尾追加 `--proxy` 参数即可使用本地代理：
  ```powershell
  python magnet_downloader.py -zh --proxy http://127.0.0.1:7890
  ```

# 数据所有权与 schema 变更流程

> 状态：**权威**（与代码同步维护）
> 建立时间：2026-12-06（M3 数据所有权）
> 适用范围：`apps/album`（8810 相册服务）持有的 `album_app.db`

一个 SQLite 文件被四个模块同时建表，是这次整改里最容易反复退化的地方：
谁都能 `CREATE TABLE`，谁都能 `SELECT` 别人的表，改名时没人说得清影响面。
这篇文档把"哪张表属于谁"写成可执行的规则，而不是口头约定。

---

## 1. 一张表一个所有者

24 张业务表分 4 个域，加 1 张基础设施表（共 5 个域 / 25 张表）。所有者 = **唯一有权建表、改表、直接读写的模块**。

| 域 | 表 | 所有者模块 | 建表位置 |
|---|---|---|---|
| `album` | `meta` `libraries` `albums` `photos` `album_photos` `artifacts` `ro_pending_deletes` `mounts` | `store.py`（`AlbumStore`） | `migrations_ddl.ALBUM_DDL` |
| `movies` | `movie_libraries` `movies` `watch_history` `playlist_items` `scrape_cache` `scrape_history` `download_races` `bangumi_feeds` `bangumi_rules` `bangumi_items` `cinema_search_history` `cinema_watchlist` `cinema_actor_cache` | `movies.py`（`MovieStore`）及 `cinema/` | `migrations_ddl.MOVIES_DDL` |
| `nodes` | `compute_nodes` `node_tokens` | `nodes.py`（`NodeManager`） | `migrations_ddl.NODES_DDL` |
| `tasks` | `app_tasks`（含 v4 新增阶段归因/重试/幂等列：`stage` `error_code` `attempts` `max_attempts` `idempotency_key`） | `tasks_mgr.py`（`TaskManager`） | `migrations_ddl.TASKS_DDL`（当前 `SCHEMA_VERSION = 5`） |
| `core` | `schema_version` | `migrations.py` | `migrations_ddl.CORE_DDL` |

登记表是唯一真相：`spatial_album/migrations.py` 的 `DOMAIN_TABLES`（DDL 常量拆分在 `spatial_album/migrations_ddl.py`）。
文档与代码冲突时以它为准，并且**先改代码再改这张表**。

第一阶段仍是同一个数据库文件——物理隔离留到拆库时做。所有权先解决"谁能动"，
不解决"存在哪"。

---

## 2. 统一入口：`migrations.py`

四个 `_init_db` / `_init_schema` 现在都只剩一行：

```python
with self._lock, self._connect() as conn:
    migrations.apply(conn, "album")   # 或 "movies" / "nodes" / "tasks"
```

`apply(conn, domain)` 做三件事，顺序固定：

1. 建 `schema_version`（`IF NOT EXISTS`），记录 `core` 版本；
2. `executescript` 本域 DDL（全部 `IF NOT EXISTS`，可重复执行）；
3. 跑本域的存量补齐钩子 `POST[domain]`（`ALTER TABLE` 加列等），再记录本域版本。

**只建本域的表**。`migrations.apply(conn, "movies")` 在空库上只会得到
`movies` 域登记的 13 张表 + `schema_version`，
这条有测试钉住（`tests/test_schema_registry.py::test_domain_only_creates_its_own_tables`）。

### 为什么 `ALTER TABLE` 不写在 DDL 里

`photos` 有 13 个列是历史上陆续加的。新建库由 DDL 一次建全，老库缺列要靠
`PRAGMA table_info` 判断后补。把两件事混在一个 `executescript` 里，新建库会因为
"列已存在"报错，老库会因为 DDL 不完整而缺列。所以：**DDL 描述目标形态，`POST` 负责追赶**。

---

## 3. 变更流程

### 加一张表

1. 在 `migrations.py` 的 `DOMAIN_TABLES` 里声明归属；
2. 在对应域的 DDL 常量里写 `CREATE TABLE IF NOT EXISTS`；
3. `SCHEMA_VERSION += 1`；
4. 跑 `python scripts/check_schema_registry.py` 和 `pytest tests/test_schema_registry.py`。

漏第 1 步会被 CI 拦住（`ci.yml` 的「schema 归属检查」）。这不是形式主义：
上一轮 `store.py` 里那句 `SELECT root_path FROM movie_libraries` 就是因为
"建表不需要谁同意"长出来的。

### 加一列

- 只改 DDL → 只对新库生效，老库缺列，运行时报 `no such column`；
- 只改 `POST` → 新库建表时没有这一列，同样报错。

**两边都要改**，且 `POST` 里的判断必须是 `if col not in existing`。
`tests/test_schema_registry.py::test_legacy_database_is_upgraded_in_place` 用一个
"缺列的老库"验证这条路径。

### 改表结构（重命名/删列/改类型）

SQLite 的 `ALTER` 能力有限，这类改动必须写成"建新表 → 搬数据 → 换名"，
并且**单独一次提交**、带前后行数对比。不要混在功能改动里。

---

## 4. 跨域访问：调方法，不读表

| 场景 | 做法 | 反例 |
|---|---|---|
| 相册扫描要跳过影视库目录 | 装配层注入 `movie_store.list_library_roots`，相册调 `store._movie_roots()` | ~~`store.py` 里 `SELECT root_path FROM movie_libraries`~~（M3 已删） |
| 影视墙要显示照片 | 目前不需要；将来走 `AlbumStore` 的公开方法或 HTTP | 直接 `SELECT ... FROM photos` |
| 任务进度要写别的域 | 通过对方的公开方法 | 直接 `UPDATE movies` |

注入点是 `extra_routes.py:160`：

```python
store.bind_movie_roots_provider(movie_store.list_library_roots)
```

放在 `register_media_center_routes` 里而不是 `AlbumStore.__init__` 里，原因是
`AlbumStore` 不该知道影视域存在。注入晚于构造、早于启动扫描线程，顺序是安全的
（`create_album_app` 先注册路由，`lifespan` 才起扫描线程）。

**没注入时按"没有影视库"处理，不回退去读表**。回退读表看起来更"稳"，实际是把
刚拆掉的耦合悄悄装回去——真出问题会表现成"扫描突然把影视目录的照片也索引了"，
而不是一个明显的报错。

M3 之后，`store.py` / `movies.py` / `nodes.py` / `tasks_mgr.py` / `extra_routes.py`
之间**没有任何跨域 SQL**（已 grep 验证，见 §6）。

---

## 5. 检查手段

| 手段 | 拦什么 | 位置 |
|---|---|---|
| 静态登记检查 | 源码里有 `CREATE TABLE` 但没登记；登记了但没人建；域没有 DDL | `scripts/check_schema_registry.py`（CI 必跑） |
| 黄金快照 | 表结构被无意改动（列/类型/默认值/索引/外键逐项比对） | `tests/fixtures/album_schema_v1.json` |
| 域隔离用例 | 一个域偷偷建了别人的表 | `tests/test_schema_registry.py` |
| 幂等用例 | `apply` 跑两次结果不同 | 同上 |
| 存量库升级用例 | 老库补齐路径断了 | 同上 |

**改表结构时黄金快照会失败，这是设计如此**：先确认改动是有意的，再重新生成快照，
并在提交信息里写清"改了哪张表的哪一列、为什么"。

重新生成快照的方式：按 `tests/test_schema_registry.py::_build_production_db` 建一个
全新库，导出 `PRAGMA table_info / index_list / foreign_key_list` 结果。
不要手改 JSON。

---

## 6. 已知未解决

诚实清单，避免把"已经做了一半"当成"已经做完"：

1. **物理上仍是同一个文件**。拆库（每个域一个 `.db`）会带来跨库事务问题，
   收益不明确，暂不做。所有权靠代码约束，不靠文件系统。
2. **`extra_routes.py` 一个文件装了两个域的 HTTP 层**（影视墙 + 任务队列 + 节点）。
   路由拆分的成本低于收益之前不动——它是"扁平模块"约束（A4）下的合理妥协。
3. **`store.py` 仍是 2,666 行的上帝类**，58 个方法。schema 收口只是让它不再持有 DDL，
   真正的拆分在 M4（按挂载/扫描/查询/回收站/产物/跨盘转移六组职责）。
4. **`album.db`（0 字节）还躺在 NAS 数据目录里**，备份脚本仍可能抓错。
   删除需要 root 且属于用户决策，见 `docs/13-baseline-2026-12-06.md`。

---

## 7. 与备份的关系

备份口径不变，见 `AGENTS.md`：先 `sqlite3 album_app.db ".backup /tmp/x.db"`，
不要直接 `cp`（WAL 未合并会丢最近写入）。`schema_version` 让恢复后能立刻确认
"这份备份是哪个版本"，比对比表数量更直接：

```bash
sqlite3 /tmp/restore-check.db "SELECT domain, version FROM schema_version;"
```

预期输出 5 行（`core` / `album` / `movies` / `nodes` / `tasks`），版本均为当前 `SCHEMA_VERSION`。

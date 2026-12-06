#!/usr/bin/env python3
"""检查"建表必须先登记归属"。

规则来自 `migrations.DOMAIN_TABLES`：一张表属于哪个域，必须在登记表里写明。
本脚本做三件事：

1. 扫相册服务源码里所有 `CREATE TABLE`，表名不在登记表 → 报错；
2. 登记表里有、但源码里没人建 → 报错（防止改名后留下僵尸登记）；
3. 登记表里的域必须是 `migrations.DDL` 认识的域。

不检查别的数据库（`apps/studio3d/src/spatial_lab/catalog.py` 用的是 3D 工作台自己的 catalog.db，
与相册库无关）。

用法：
    python scripts/check_schema_registry.py

退出码：0 = 通过；1 = 有未登记或僵尸登记。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ALBUM_PKG = REPO_ROOT / "apps" / "album" / "app" / "server" / "spatial_album"

_CREATE_TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"\[]?(\w+)[`\"\]]?",
    re.IGNORECASE,
)


def load_migrations():
    sys.path.insert(0, str(ALBUM_PKG.parent))
    from spatial_album import migrations  # noqa: PLC0415

    return migrations


def scan_created_tables(pkg: Path = ALBUM_PKG) -> dict[str, list[str]]:
    """返回 {表名: [出现的文件...]}。"""
    found: dict[str, list[str]] = {}
    for path in sorted(pkg.glob("*.py")):
        text = path.read_text(encoding="utf-8")
        for name in _CREATE_TABLE_RE.findall(text):
            found.setdefault(name, []).append(path.name)
    return found


def check() -> list[str]:
    migrations = load_migrations()
    registered = {t for tables in migrations.DOMAIN_TABLES.values() for t in tables}
    created = scan_created_tables()

    problems: list[str] = []
    for table, files in sorted(created.items()):
        if table not in registered:
            problems.append(
                f"未登记的表 {table}（出现在 {', '.join(files)}）："
                f"请在 spatial_album/migrations.py 的 DOMAIN_TABLES 里声明归属"
            )
    for table in sorted(registered - set(created)):
        problems.append(
            f"登记了但没有任何 DDL 建它：{table}（登记归属 {migrations.owner_of(table)}）"
        )
    for domain in migrations.DOMAIN_TABLES:
        if domain not in migrations.DDL:
            problems.append(f"域 {domain} 在 DOMAIN_TABLES 里但没有对应 DDL")
    return problems


def main() -> int:
    problems = check()
    if problems:
        print("schema 登记检查未通过：", file=sys.stderr)
        for item in problems:
            print(f"  - {item}", file=sys.stderr)
        return 1
    migrations = load_migrations()
    total = sum(len(v) for v in migrations.DOMAIN_TABLES.values())
    print(f"schema 登记检查通过：{len(migrations.DOMAIN_TABLES)} 个域 / {total} 张表")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

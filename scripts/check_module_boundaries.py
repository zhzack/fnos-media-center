#!/usr/bin/env python3
"""模块边界与异常捕获静态门禁（AST 检查）。

检查三条规则：
1. `packages/**` 不得 import `spatial_album` 或 `services`。
2. `spatial_album/<domain>/**`（domain ∈ photo/cinema/bangumi/acquire/nodes）
   不得直接 import 其它业务域的内部模块（仅允许 `spatial_album.<other>.contract`、
   `spatial_album.platform` 与 `packages/*`）。
3. 域子包 `spatial_album/{platform,photo,cinema,bangumi,acquire,nodes}/**` 内
   禁止无日志且无回退的裸 `except Exception: pass` / `except: pass`。

用法：
    python scripts/check_module_boundaries.py

退出码：0 = 通过；1 = 存在越界或裸捕获。
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DOMAIN_PACKAGES = ("photo", "cinema", "bangumi", "acquire", "nodes")
SUBPACKAGES = ("platform", *DOMAIN_PACKAGES)
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", "static"}


def _iter_py(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    files: list[Path] = []
    for path in sorted(directory.rglob("*.py")):
        rel_parts = path.relative_to(directory).parts
        if any(part in SKIP_DIRS or part.startswith(".") for part in rel_parts):
            continue
        files.append(path)
    return files


def _resolve_import_targets(node: ast.AST, pkg_parts: tuple[str, ...]) -> list[str]:
    """把 Import / ImportFrom 节点解析为完整点分模块目标列表。"""
    targets: list[str] = []
    if isinstance(node, ast.Import):
        targets.extend(alias.name for alias in node.names)
    elif isinstance(node, ast.ImportFrom):
        if node.level == 0:
            base = node.module or ""
        else:
            # level=1 表示当前包，level=2 表示上一级包
            trim = node.level - 1
            if trim > len(pkg_parts):
                base_parts: tuple[str, ...] = ()
            elif trim == 0:
                base_parts = pkg_parts
            else:
                base_parts = pkg_parts[:-trim]
            base = ".".join((*base_parts, node.module)) if node.module else ".".join(base_parts)
        if base:
            targets.append(base)
        for alias in node.names:
            if alias.name != "*":
                targets.append(f"{base}.{alias.name}" if base else alias.name)
    return targets


def _is_bare_pass_handler(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        is_broad = True
    elif isinstance(handler.type, ast.Name) and handler.type.id in {"Exception", "BaseException"}:
        is_broad = True
    else:
        is_broad = False
    if not is_broad or not handler.body:
        return False
    return all(
        isinstance(stmt, ast.Pass)
        or (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis)
        for stmt in handler.body
    )


def _pkg_parts_for(path: Path, server_root: Path) -> tuple[str, ...]:
    rel = path.relative_to(server_root)
    # 位于 spatial_album/<subpkg>/... -> 所在包路径部件
    if rel.name == "__init__.py":
        return rel.parent.parts
    return rel.parent.parts


def check(root: Path = REPO_ROOT) -> list[str]:
    problems: list[str] = []

    # 1. packages/** 禁止依赖 spatial_album 或 services
    pkg_dir = root / "packages"
    for path in _iter_py(pkg_dir):
        rel = path.relative_to(root).as_posix()
        pkg_parts = path.relative_to(pkg_dir).parent.parts
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            for target in _resolve_import_targets(node, pkg_parts):
                head = target.split(".", 1)[0]
                if head in {"spatial_album", "services"}:
                    problems.append(f"{rel}:{node.lineno} 共享包禁止导入上层模块 {target!r}")

    # 2 & 3. spatial_album 域子包隔离 + 禁止裸 except Exception: pass
    album_root = root / "apps" / "album" / "app" / "server"
    spatial_pkg = album_root / "spatial_album"
    for sub in SUBPACKAGES:
        sub_dir = spatial_pkg / sub
        for path in _iter_py(sub_dir):
            rel = path.relative_to(root).as_posix()
            pkg_parts = _pkg_parts_for(path, album_root)
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)) and sub in DOMAIN_PACKAGES:
                    for target in _resolve_import_targets(node, pkg_parts):
                        parts = target.split(".")
                        if len(parts) >= 2 and parts[0] == "spatial_album":
                            other = parts[1]
                            if other in DOMAIN_PACKAGES and other != sub:
                                # 仅允许 spatial_album.<other>.contract（或子模块）
                                allowed = len(parts) >= 3 and parts[2] == "contract"
                                if not allowed:
                                    problems.append(
                                        f"{rel}:{node.lineno} 域 {sub} 禁止直接导入域 {other} 内部模块 {target!r}（仅允许 contract）"
                                    )
                elif isinstance(node, ast.ExceptHandler):
                    if _is_bare_pass_handler(node):
                        problems.append(
                            f"{rel}:{node.lineno} 子包内禁止裸 except Exception: pass，请记录日志并处理或抛出"
                        )

    return problems


def main() -> int:
    problems = check(REPO_ROOT)
    if problems:
        print("模块边界与异常门禁未通过：", file=sys.stderr)
        for item in problems:
            print(f"  - {item}", file=sys.stderr)
        return 1
    print("模块边界与异常门禁通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

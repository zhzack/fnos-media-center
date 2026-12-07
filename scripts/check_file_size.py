#!/usr/bin/env python3
"""文件行数门禁（白名单 + 只降不升）。

扫描 `apps/`、`packages/`、`services/`、`scripts/` 下的 `.py`（上限 600 行）
与 `.vue`（上限 500 行）：
- 未登记在 `scripts/file_size_baseline.json` 中且超出上限 → 报错；
- 已登记的存量超限文件若行数继续增长（> 基线）→ 报错；
- 行数持平或下降 → 通过。

用法：
    python scripts/check_file_size.py
    python scripts/check_file_size.py --update-baseline
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = Path(__file__).resolve().parent / "file_size_baseline.json"

SCAN_ROOTS = ("apps", "packages", "services", "scripts")
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "node_modules",
    "dist",
    "build",
    "static",
    "vendor",
}
LIMITS: dict[str, int] = {
    ".py": 600,
    ".vue": 500,
}


def collect_line_counts(root: Path = REPO_ROOT) -> dict[str, int]:
    """收集受管目录下全部 .py / .vue 文件的 POSIX 相对路径与行数。"""
    counts: dict[str, int] = {}
    for top in SCAN_ROOTS:
        base = root / top
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix not in LIMITS:
                continue
            rel_parts = path.relative_to(root).parts
            if any(part in SKIP_DIRS or part.startswith(".") for part in rel_parts):
                continue
            rel = path.relative_to(root).as_posix()
            counts[rel] = len(path.read_text(encoding="utf-8", errors="ignore").splitlines())
    return counts


def compute_baseline(root: Path = REPO_ROOT) -> dict[str, int]:
    """返回当前所有超出上限的文件及其实测行数（只包含超限文件）。"""
    counts = collect_line_counts(root)
    return {
        rel: lines
        for rel, lines in sorted(counts.items())
        if lines > LIMITS[Path(rel).suffix]
    }


def check(root: Path = REPO_ROOT, baseline_path: Path = BASELINE_PATH) -> tuple[list[str], list[str]]:
    """执行行数门禁检查，返回 (errors, notices)。"""
    baseline: dict[str, int] = {}
    if baseline_path.is_file():
        raw = json.loads(baseline_path.read_text(encoding="utf-8"))
        baseline = {str(k): int(v) for k, v in raw.items()}

    counts = collect_line_counts(root)
    errors: list[str] = []
    notices: list[str] = []

    for rel, lines in sorted(counts.items()):
        limit = LIMITS[Path(rel).suffix]
        if lines <= limit:
            if rel in baseline:
                notices.append(f"已达标（可移出基线）：{rel}（{lines} <= {limit}）")
            continue
        if rel not in baseline:
            errors.append(f"新增或未登记超限文件：{rel}（{lines} 行 > 上限 {limit} 行）")
        elif lines > baseline[rel]:
            errors.append(
                f"存量超限文件继续膨胀：{rel}（当前 {lines} 行 > 基线 {baseline[rel]} 行，要求只降不升）"
            )
        elif lines < baseline[rel]:
            notices.append(f"行数已下降：{rel}（{baseline[rel]} → {lines}）")

    return errors, notices


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="检查文件行数（只降不升白名单门禁）")
    ap.add_argument("--update-baseline", action="store_true", help="将当前超限文件刷新到基线文件")
    args = ap.parse_args(argv)

    if args.update_baseline:
        data = compute_baseline(REPO_ROOT)
        BASELINE_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"已更新行数基线：{len(data)} 个超限文件 → {BASELINE_PATH}")
        return 0

    errors, notices = check(REPO_ROOT, BASELINE_PATH)
    for note in notices:
        print(f"[info] {note}")
    if errors:
        print("文件行数门禁未通过：", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    total = len(collect_line_counts(REPO_ROOT))
    print(f"文件行数门禁通过：已检查 {total} 个文件（基线只降不升）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

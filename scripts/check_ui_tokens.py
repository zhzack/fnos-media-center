#!/usr/bin/env python3
"""前端视觉令牌一致性门禁（只降不升基线）。

扫描 `apps/album/frontend/src/**/*.vue` 中的两类设计债：
1. 非黑白硬编码十六进制色值（如 `#38bdf8`、`#0b101b`、`#7c5cff`；放行纯黑 `#000`/`#000000`
   与纯白 `#fff`/`#ffffff` 及路由 hash `#/movies`）；
2. 模板内联颜色样式 `style="...background/color..."`（破坏浅色/深色主题一致性）。

规则：
- 新增 `.vue` 文件默认要求 0 项违规；
- 存量已登记文件只允许持平或下降，禁止新增硬编码色值或内联颜色样式。

用法：
    python scripts/check_ui_tokens.py
    python scripts/check_ui_tokens.py --report
    python scripts/check_ui_tokens.py --update-baseline
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_SRC = REPO_ROOT / "apps" / "album" / "frontend" / "src"
BASELINE_PATH = Path(__file__).resolve().parent / "ui_tokens_baseline.json"

ALLOWED_HEX = {"#000", "#000000", "#fff", "#ffffff"}
HEX_COLOR_RE = re.compile(r"(?<![A-Za-z0-9_/&])#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
INLINE_COLOR_STYLE_RE = re.compile(r"""style\s*=\s*["'][^"']*\b(?:background(?:-color)?|color)\s*:[^"']*["']""", re.IGNORECASE)
CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)


def analyze_vue_file(path: Path) -> tuple[int, int]:
    """返回 (hex_count, inline_color_style_count)。"""
    text = path.read_text(encoding="utf-8", errors="ignore")
    clean = HTML_COMMENT_RE.sub("", CSS_COMMENT_RE.sub("", text))

    hex_count = 0
    for m in HEX_COLOR_RE.finditer(clean):
        token = m.group(0).lower()
        if token in ALLOWED_HEX:
            continue
        # 跳过 CSS var() 里的合法兜底值 `var(--foo, #xxx)`
        prefix = clean[max(0, m.start() - 40) : m.start()]
        if "var(" in prefix and ")" not in prefix.split("var(")[-1]:
            continue
        hex_count += 1

    inline_count = len(INLINE_COLOR_STYLE_RE.findall(clean))
    return hex_count, inline_count


def collect_metrics(root: Path = REPO_ROOT) -> dict[str, dict[str, int]]:
    src = root / "apps" / "album" / "frontend" / "src"
    if not src.is_dir():
        return {}
    metrics: dict[str, dict[str, int]] = {}
    for path in sorted(src.rglob("*.vue")):
        rel = path.relative_to(root).as_posix()
        hx, inl = analyze_vue_file(path)
        total = hx + inl
        if total > 0:
            metrics[rel] = {"hex": hx, "inline": inl, "total": total}
    return metrics


def check(root: Path = REPO_ROOT, baseline_path: Path = BASELINE_PATH) -> tuple[list[str], list[str], dict[str, dict[str, int]]]:
    baseline: dict[str, int] = {}
    if baseline_path.is_file():
        raw = json.loads(baseline_path.read_text(encoding="utf-8"))
        baseline = {str(k): int(v) for k, v in raw.items()}

    metrics = collect_metrics(root)
    errors: list[str] = []
    notices: list[str] = []

    for rel, m in sorted(metrics.items()):
        total = m["total"]
        if rel not in baseline:
            errors.append(
                f"新增文件含硬编码色值/内联颜色样式：{rel}（hex={m['hex']}, inline={m['inline']}, total={total}）"
            )
        elif total > baseline[rel]:
            errors.append(
                f"视觉令牌债上升：{rel}（当前 {total} > 基线 {baseline[rel]}；hex={m['hex']}, inline={m['inline']}）"
            )
        elif total < baseline[rel]:
            notices.append(f"视觉令牌已收敛：{rel}（{baseline[rel]} → {total}）")

    for rel in sorted(baseline):
        if rel not in metrics:
            notices.append(f"已清零（可移出基线）：{rel}（{baseline[rel]} → 0）")

    return errors, notices, metrics


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="检查前端 Vue 视觉令牌一致性（只降不升）")
    ap.add_argument("--report", action="store_true", help="按违规数倒序打印各文件详情")
    ap.add_argument("--update-baseline", action="store_true", help="刷新 scripts/ui_tokens_baseline.json")
    args = ap.parse_args(argv)

    metrics = collect_metrics(REPO_ROOT)
    if args.report:
        ranked = sorted(metrics.items(), key=lambda kv: (-kv[1]["total"], kv[0]))
        total_sum = sum(v["total"] for v in metrics.values())
        print(f"UI 令牌审计报告：{len(ranked)} 个文件含硬编码色值/内联颜色，共 {total_sum} 处")
        for rel, m in ranked[:25]:
            print(f"  {m['total']:3d}  (hex={m['hex']:2d}, inline={m['inline']:2d})  {rel}")
        return 0

    if args.update_baseline:
        data = {rel: m["total"] for rel, m in sorted(metrics.items())}
        BASELINE_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"已更新 UI 令牌基线：{len(data)} 个文件，共 {sum(data.values())} 处 → {BASELINE_PATH}")
        return 0

    errors, notices, _ = check(REPO_ROOT, BASELINE_PATH)
    for note in notices:
        print(f"[info] {note}")
    if errors:
        print("UI 令牌一致性门禁未通过：", file=sys.stderr)
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    total_sum = sum(v["total"] for v in metrics.values())
    print(f"UI 令牌一致性门禁通过：{len(metrics)} 个存量文件共 {total_sum} 处（基线只降不升）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

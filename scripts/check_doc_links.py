#!/usr/bin/env python3
"""检查 Markdown 内部链接是否指向真实存在的文件。

只查相对路径链接；http(s)、mailto、页内锚点（#xxx）一律跳过。
代码块内的内容会被剔除，避免把示例里的路径当成链接。

用法：
    python scripts/check_doc_links.py [根目录]

退出码：0 = 全部有效；1 = 存在断链（逐条打印 file:line -> target）。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from urllib.parse import unquote

SKIP_DIRS = {
    ".git",
    "node_modules",
    "__pycache__",
    "vendor",
    ".venv",
    "venv",
    "dist",
    "build",
    ".pytest_cache",
    ".mypy_cache",
}

# [text](target) 或 [text](<target>)；排除图片语法 ![...](...)
LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(\s*(<[^>]+>|[^)\s]+)(?:\s+\"[^\"]*\")?\s*\)")
FENCE_RE = re.compile(r"^(```|~~~).*?^\1", re.S | re.M)
INLINE_CODE_RE = re.compile(r"`[^`\n]*`")


def strip_code(text: str) -> str:
    """把代码块与行内代码替换为等长空白，保持行号不变。"""
    def blank(m: re.Match[str]) -> str:
        return "\n" * m.group(0).count("\n") + " " * (len(m.group(0)) - m.group(0).count("\n"))

    text = FENCE_RE.sub(blank, text)
    return INLINE_CODE_RE.sub(blank, text)


def iter_markdown(root: Path):
    for path in root.rglob("*.md"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        yield path


def main(argv: list[str]) -> int:
    root = Path(argv[1]).resolve() if len(argv) > 1 else Path(__file__).resolve().parents[1]
    broken: list[tuple[Path, int, str]] = []
    checked = 0

    for md in iter_markdown(root):
        text = strip_code(md.read_text(encoding="utf-8", errors="ignore"))
        for lineno, line in enumerate(text.splitlines(), start=1):
            for match in LINK_RE.finditer(line):
                raw = match.group(1)
                target = raw[1:-1] if raw.startswith("<") and raw.endswith(">") else raw
                target = target.split("#", 1)[0].strip()
                if not target:
                    continue
                if target.startswith(("http://", "https://", "mailto:", "tel:", "//")):
                    continue
                if "{{" in target or "<" in target:  # 模板占位符
                    continue
                checked += 1
                resolved = (md.parent / unquote(target)).resolve()
                if not resolved.exists():
                    broken.append((md, lineno, target))

    if broken:
        for md, lineno, target in broken:
            rel = md.relative_to(root)
            print(f"{rel}:{lineno} -> {target}")
        print(f"\n断链 {len(broken)} 条 / 共检查 {checked} 条相对链接", file=sys.stderr)
        return 1

    print(f"OK：{checked} 条相对链接全部有效")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

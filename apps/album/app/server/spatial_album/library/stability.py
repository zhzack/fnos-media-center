"""半截文件判定：正在上传/下载的文件绝不移动。

四条独立证据，任意一条命中就 `hold`：

1. 文件名本身带下载器控制后缀（`.aria2`、`.!qB`、`.part`、`.crdownload` …）；
2. 同目录存在 `<同名>.aria2` / `.part` 控制文件（aria2 写完前一直存在）；
3. 大小或 mtime 还没静置到 `settle_seconds`（默认 180 秒）——SMB 上传时 mtime 一直在变；
4. 进程还开着这个文件（`lsof`，只在 inbox 规模下启用，不扫全库）。

零字节文件一律不算"传完"，零字节视频会被 planner 当垃圾隔离。
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import time

from .model import CONTROL_SUFFIXES, VIDEO_EXTS

_LSOF_TIMEOUT = 25.0


def _control_suffix_hit(name: str) -> str:
    low = name.lower()
    for suffix in CONTROL_SUFFIXES:
        if low.endswith(suffix):
            return suffix
    return ""


def control_sibling(path: Path) -> str:
    """同目录里同一份文件留下的控制文件（aria2/qB 的 `.!qB`）。"""
    parent = path.parent
    stem = path.name
    candidates = []
    for suffix in (".aria2", ".part", ".!qB", ".!qb", ".crdownload"):
        candidates.append(stem + suffix)
        candidates.append(path.stem + suffix)
    try:
        names = set(os.listdir(parent))
    except OSError:
        return ""
    for cand in candidates:
        if cand != path.name and cand in names:
            return cand
    return ""


def busy_paths(root: Path | str) -> set[str]:
    """`lsof` 一次性列出目录下被进程打开的文件（真做不了就返回空集，不阻塞整理）。"""
    target = str(root)
    try:
        proc = subprocess.run(
            ["lsof", "-w", "-F", "n", "+D", target],
            capture_output=True, text=True, timeout=_LSOF_TIMEOUT, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return set()
    opened: set[str] = set()
    for line in proc.stdout.splitlines():
        if line.startswith("n") and len(line) > 1:
            opened.add(line[1:])
    return opened


def unstable_reason(
    path: Path,
    *,
    settle_seconds: int,
    now: float | None = None,
    busy: set[str] | None = None,
) -> str:
    """返回""= 可以动；否则返回人类可读的"为什么还不能动"。"""
    if _control_suffix_hit(path.name):
        return f"带下载控制后缀 {_control_suffix_hit(path.name)}"
    sibling = control_sibling(path)
    if sibling:
        return f"存在未完成控制文件 {sibling}"
    try:
        stat = path.stat()
    except OSError as exc:
        return f"读不到状态（{exc.__class__.__name__}）"
    if stat.st_size == 0:
        return "零字节，尚未写入"
    settle = max(0, int(settle_seconds))
    age = (now if now is not None else time.time()) - stat.st_mtime
    if age < settle:
        return f"写入仅静置 {int(max(age, 0))}s，未到 {settle}s"
    if busy and str(path) in busy:
        return "仍被进程占用"
    return ""


def is_stable(
    path: Path,
    *,
    settle_seconds: int,
    now: float | None = None,
    busy: set[str] | None = None,
) -> bool:
    return not unstable_reason(path, settle_seconds=settle_seconds, now=now, busy=busy)


def video_needs_settle(path: Path) -> bool:
    return path.suffix.lower() in VIDEO_EXTS

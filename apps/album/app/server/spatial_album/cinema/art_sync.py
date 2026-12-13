"""海报/背景图的"取新不丢旧"同步：下载失败时回填现有图片。

只做一件事：给一张目标图，能下就下；下不下来就把已有的那份写回去，
绝不让一次失败的刮削把旧图删掉。`apply_candidate_to_folder` 在清理旧图之前
先把现有图片读进 `kept`，这里只负责回填。
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable


def unlink_quiet(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def sync_art(
    url: str,
    dest: Path,
    *,
    fetch: Callable[[str, Path, str], bool],
    kept: dict[Path, bytes],
    cache_subdir: str,
) -> bool:
    """`fetch(url, dest, cache_subdir)` 成功即 True；失败则回填 `kept[dest]`。"""
    ok = fetch(url, dest, cache_subdir) if url else False
    if ok:
        return True
    if dest.is_file():
        unlink_quiet(dest)
    if dest in kept:
        dest.write_bytes(kept[dest])
        return True
    return False

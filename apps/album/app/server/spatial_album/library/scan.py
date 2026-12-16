"""文件系统扫描：只读、可预期、不碰隐藏目录与系统目录。"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
from typing import Iterable, Iterator

from media_core.titles import is_promo_ad_filename

from .model import (
    AD_KEYWORDS,
    IMAGE_EXTS,
    JUNK_EXTS,
    SKIP_DIR_NAMES,
    SUB_EXTS,
    VIDEO_EXTS,
)


@dataclass
class FileRec:
    path: Path
    rel: str
    size: int
    mtime: float

    @property
    def ext(self) -> str:
        return self.path.suffix.lower()

    @property
    def is_video(self) -> bool:
        return self.ext in VIDEO_EXTS

    @property
    def is_image(self) -> bool:
        return self.ext in IMAGE_EXTS

    @property
    def is_nfo(self) -> bool:
        return self.ext == ".nfo"

    @property
    def is_sub(self) -> bool:
        return self.ext in SUB_EXTS


def iter_files(root: Path, *, skip_names: Iterable[str] = SKIP_DIR_NAMES) -> Iterator[Path]:
    skip = set(skip_names)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip and not d.startswith(".")]
        for name in filenames:
            if name.startswith(".") and not name.startswith("._") and not name.lower().endswith(".nfo"):
                continue
            yield Path(dirpath) / name


def collect(root: Path) -> list[FileRec]:
    root = Path(root)
    out: list[FileRec] = []
    for path in iter_files(root):
        try:
            stat = path.stat()
        except OSError:
            continue
        out.append(FileRec(path=path, rel=str(path.relative_to(root)), size=stat.st_size, mtime=stat.st_mtime))
    out.sort(key=lambda r: r.rel)
    return out


def is_ad_like(rec: FileRec, *, keywords: tuple[str, ...] = AD_KEYWORDS, max_bytes: int) -> bool:
    """广告视频：文件名命中引流关键词或纯域名广告括号，且体积明显小于正片。"""
    if not rec.is_video:
        return False
    return bool(rec.size < max_bytes and is_promo_ad_filename(rec.path.name, keywords=keywords))


def is_junk(rec: FileRec) -> bool:
    if rec.path.name.startswith("._"):
        return True
    if rec.ext in JUNK_EXTS:
        return True
    if rec.size == 0:
        return True
    return False


def prune_empty_dirs(root: Path, *, protect: Iterable[Path] = ()) -> list[Path]:
    """自底向上删掉空目录（只删"整理后变空"的，不动库根）。"""
    root = Path(root)
    keep = {Path(p).resolve() for p in protect}
    removed: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        cur = Path(dirpath)
        if cur.resolve() == root.resolve() or cur.resolve() in keep:
            continue
        try:
            if not any(cur.iterdir()):
                cur.rmdir()
                removed.append(cur)
        except OSError:
            continue
    return removed

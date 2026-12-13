"""电影 / 剧集 / 番剧库的存量整理计划（只读）。

与 `plan_jav_reconcile` 互补：当用户在面板选中非 JAV 库点击「生成整理计划」时走本模块。
保持保守原则：
- 清理明确的垃圾文件、残留 `.aria2` / `.part` / `.!qB` 及配套半截媒体、广告小视频；
- 电影库根层散落的单视频自动归入 `<片名 (年份)>/` 独立片夹（携带同名 nfo / 字幕 / 图）；
- 剥离视频文件名开头明显的发布站点前缀（如 `hhd800.com@`、`18bt.net_`、`[4ksj.com]`）；
- 已经处于片夹内的合规条目不乱改名、不乱搬动，保证幂等。
"""

from __future__ import annotations

from pathlib import Path
import re
import uuid
from typing import Any

from .model import Action, AD_KEYWORDS, CONTROL_SUFFIXES, Plan, VIDEO_EXTS
from .naming import guess_movie_title, strip_release_prefix
from .scan import FileRec, collect, is_ad_like, is_junk
from .series_planner import safe_dirname

_SITE_PREFIX_RE = re.compile(
    r"^(?:(?:www\.)?[A-Za-z0-9][A-Za-z0-9-]*\.(?:com|net|org|cc|cn|tv|me|io|xyz|top|vip)[_\-\s@]+|\[(?:4ksj\.com|dygod\.org|ygdy8\.com|btbtt\.\w+|ThZu\.Cc)\]\s*|阳光电影dygod\.org\.)",
    re.IGNORECASE,
)


def _has_control_pair(path: Path) -> bool:
    name_low = path.name.lower()
    if any(name_low.endswith(suf) for suf in CONTROL_SUFFIXES):
        return True
    for suf in (".aria2", ".!qb", ".part", ".crdownload", ".downloading"):
        if path.with_name(path.name + suf).exists():
            return True
    return False


def _strip_site_prefix(name: str) -> str:
    out = str(name or "").strip()
    for _ in range(3):
        before = out
        out = _SITE_PREFIX_RE.sub("", out).strip(" ._")
        if out == before:
            break
    return out


def plan_media_reconcile(
    root: Path | str,
    *,
    library_id: str = "",
    category: str = "movie",
    cfg: dict[str, Any] | None = None,
) -> Plan:
    """为电影 / 剧集 / 番剧库生成保守的存量整理计划（只读，幂等）。"""
    cfg = cfg or {}
    root = Path(root)
    plan = Plan(
        plan_id=f"rec-{uuid.uuid4().hex[:10]}",
        mode="reconcile",
        library_id=library_id,
        root=str(root),
    )
    if not root.is_dir():
        plan.notes.append(f"库根不存在：{root}")
        return plan

    cat = str(category or "movie").lower()
    ad_max = int(cfg.get("ad_max_bytes") or 300 * 1024 * 1024)
    keywords = tuple(cfg.get("ad_keywords") or AD_KEYWORDS)
    files = collect(root)
    seen_targets: set[str] = set()
    quarantined_srcs: set[Path] = set()

    # 1. 垃圾文件、残留控制文件（.aria2 / .part 等）及配套未下完媒体、广告视频
    for rec in files:
        name_low = rec.path.name.lower()
        if any(name_low.endswith(suf) for suf in CONTROL_SUFFIXES):
            plan.actions.append(Action(op="quarantine", src=str(rec.path), reason="残留下载控制文件", size=rec.size))
            quarantined_srcs.add(rec.path)
            continue
        if is_junk(rec):
            plan.actions.append(Action(op="quarantine", src=str(rec.path), reason="垃圾/零字节文件", size=rec.size))
            quarantined_srcs.add(rec.path)
            continue
        if rec.is_video and _has_control_pair(rec.path):
            plan.actions.append(Action(op="quarantine", src=str(rec.path), reason="存在 .aria2/.part 控制文件（未下完半截视频）", size=rec.size))
            quarantined_srcs.add(rec.path)
            continue
        if rec.is_video and is_ad_like(rec, keywords=keywords, max_bytes=ad_max):
            plan.actions.append(Action(op="quarantine", src=str(rec.path), reason="广告/引流小视频", size=rec.size))
            quarantined_srcs.add(rec.path)
            continue

    # 2. 电影库根层散落单视频 → 归入独立片夹（携带同名附属 nfo / 字幕 / 图）
    root_resolved = root.resolve()
    moved_root_stems: dict[str, Path] = {}
    if cat == "movie":
        for rec in files:
            if rec.path in quarantined_srcs or not rec.is_video:
                continue
            if rec.path.parent.resolve() != root_resolved:
                continue
            cleaned_stem = _strip_site_prefix(strip_release_prefix(rec.path.stem)) or rec.path.stem
            title, year = guess_movie_title(cleaned_stem)
            folder_name = safe_dirname(title or cleaned_stem, year)
            if not folder_name:
                continue
            target_dir = root / folder_name
            target_file = target_dir / f"{cleaned_stem}{rec.ext}"
            if target_file.exists() or str(target_file) in seen_targets:
                plan.actions.append(
                    Action(op="hold", src=str(rec.path), reason=f"目标片夹已存在同名文件：{target_file.name}", size=rec.size)
                )
                continue
            seen_targets.add(str(target_file))
            moved_root_stems[rec.path.stem.lower()] = target_dir
            plan.actions.append(
                Action(
                    op="move",
                    src=str(rec.path),
                    dst=str(target_file),
                    reason=f"根层散片归入独立片夹 {folder_name}/",
                    size=rec.size,
                )
            )
        # 同名根层附属（nfo / 字幕 / 图）跟随迁入新片夹
        for rec in files:
            if rec.path in quarantined_srcs or rec.is_video:
                continue
            if rec.path.parent.resolve() != root_resolved:
                continue
            stem_low = rec.path.stem.lower()
            target_dir = moved_root_stems.get(stem_low)
            if target_dir is None:
                for vstem, tdir in moved_root_stems.items():
                    if stem_low.startswith(vstem + "-") or stem_low.startswith(vstem + "."):
                        target_dir = tdir
                        break
            if target_dir is None:
                continue
            dst = target_dir / rec.path.name
            if dst.exists() or str(dst) in seen_targets:
                continue
            seen_targets.add(str(dst))
            plan.actions.append(
                Action(op="move", src=str(rec.path), dst=str(dst), reason="附属文件跟随根层散片入夹", size=rec.size)
            )

    # 3. 已在子目录内的视频：仅剥离明显站点前缀（不重排目录、不破坏既有结构）
    for rec in files:
        if rec.path in quarantined_srcs or not rec.is_video:
            continue
        if rec.path.parent.resolve() == root_resolved:
            continue
        cleaned_stem = _strip_site_prefix(rec.path.stem)
        if not cleaned_stem or cleaned_stem == rec.path.stem:
            continue
        dst = rec.path.with_name(f"{cleaned_stem}{rec.ext}")
        if dst.exists() or str(dst) in seen_targets:
            continue
        seen_targets.add(str(dst))
        plan.actions.append(
            Action(op="rename", src=str(rec.path), dst=str(dst), reason="剥离站点发布前缀", size=rec.size)
        )

    if not plan.actions:
        plan.notes.append(f"{cat} 库未发现散片、垃圾文件或前缀偏差，已符合规范")
    return plan

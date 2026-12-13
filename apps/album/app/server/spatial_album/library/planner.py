"""计划生成：只读。把磁盘偏差翻译成动作列表，先看清再做。

两种模式：

- `reconcile`：修正存量库的偏差（散落番号夹、发布组前缀、孤儿附属文件、广告、重复图）。
  永远手动触发。已经合规的条目不会产生任何动作，所以可以反复跑。
- `inbox`：只处理"新进来且已经传完"的文件，追加到目标库，**不碰库里既有内容**。
"""

from __future__ import annotations

from collections import defaultdict
import hashlib
from pathlib import Path
import re
import uuid
from typing import Any, Iterable

from .model import Action, AD_KEYWORDS, DEFAULT_SETTLE_SECONDS, Plan, VIDEO_EXTS, utc_now_iso
from .naming import dirs_for_code, guess_movie_title, parse_jav, strip_release_prefix, video_target_name
from .scan import FileRec, collect, is_ad_like, is_junk
from .series_planner import plan_series_ingest
from .stability import busy_paths, unstable_reason


def _new_plan(mode: str, *, library_id: str = "", root: str = "") -> Plan:
    return Plan(plan_id=f"{mode[:3]}-{uuid.uuid4().hex[:10]}", mode=mode, library_id=library_id, root=root)


def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def _same_asset(a: FileRec, b_path: Path) -> bool:
    try:
        if a.size != b_path.stat().st_size:
            return False
    except OSError:
        return False
    return _sha1(a.path) == _sha1(b_path) if a.size < 64 * 1024 * 1024 else True


def _asset_kind(rec: FileRec, code: str) -> str:
    name = rec.path.name.lower()
    stem = rec.path.stem.lower()
    if rec.is_nfo:
        if stem in ("movie", "tvshow"):
            return "nfo_movie"
        parsed = parse_jav(rec.path.stem)
        if parsed and parsed[1] == code:
            return "nfo_code"
        return "extra_nfo"
    if not rec.is_image:
        return "other"
    if "poster" in name or "cover" in name or "jacket" in name:
        return "poster"
    if "fanart" in name or "backdrop" in name or "landscape" in name or "thumb" in name:
        return "fanart"
    return "extra_image"


class _Group:
    __slots__ = ("code", "series", "videos", "assets", "subs", "junk", "src_dirs")

    def __init__(self, code: str, series: str) -> None:
        self.code = code
        self.series = series
        self.videos: list[tuple[FileRec, str]] = []
        self.assets: list[FileRec] = []
        self.subs: list[FileRec] = []
        self.junk: list[FileRec] = []
        self.src_dirs: set[Path] = set()


def _group_by_code(files: list[FileRec], root: Path) -> tuple[dict[str, _Group], list[FileRec], list[FileRec]]:
    groups: dict[str, _Group] = {}
    loose: list[FileRec] = []
    junk: list[FileRec] = []

    parsed_videos: list[tuple[FileRec, str, str, str]] = []
    for rec in files:
        if is_junk(rec):
            junk.append(rec)
            continue
        if not rec.is_video:
            continue
        parsed = parse_jav(rec.path.stem) or parse_jav(rec.path.parent.name)
        if parsed:
            parsed_videos.append((rec, *parsed))
        else:
            loose.append(rec)

    for rec, series, code, tag in parsed_videos:
        group = groups.get(code) or _Group(code, series)
        groups[code] = group
        group.videos.append((rec, tag))
        group.src_dirs.add(rec.path.parent)

    for rec in files:
        if rec.is_video or is_junk(rec):
            continue
        owner = _match_owner(rec, groups)
        if owner is None:
            loose.append(rec)
            continue
        group = groups[owner]
        if rec.is_sub:
            group.subs.append(rec)
        else:
            group.assets.append(rec)
        group.src_dirs.add(rec.path.parent)
    return groups, loose, junk


def _match_owner(rec: FileRec, groups: dict[str, _Group]) -> str | None:
    """附属文件归属：先看文件名里的番号，再看同目录里的视频。"""
    parsed = parse_jav(rec.path.stem)
    if parsed and parsed[1] in groups:
        return parsed[1]
    for code, group in groups.items():
        if any(v.path.parent == rec.path.parent for v, _ in group.videos):
            return code
    # 目录名就是番号（如 `MIDA 612ch/` 里的 poster.jpg）
    parsed_dir = parse_jav(rec.path.parent.name)
    if parsed_dir and parsed_dir[1] in groups:
        return parsed_dir[1]
    return None


def plan_jav_reconcile(
    root: Path | str,
    *,
    library_id: str = "",
    cfg: dict[str, Any] | None = None,
) -> Plan:
    cfg = cfg or {}
    root = Path(root)
    plan = _new_plan("reconcile", library_id=library_id, root=str(root))
    if not root.is_dir():
        plan.notes.append(f"库根不存在：{root}")
        return plan

    ad_max = int(cfg.get("ad_max_bytes") or 300 * 1024 * 1024)
    keywords = tuple(cfg.get("ad_keywords") or AD_KEYWORDS)
    files = collect(root)
    groups, loose, junk = _group_by_code(files, root)

    for rec in junk:
        plan.actions.append(Action(op="quarantine", src=str(rec.path), reason="垃圾/零字节文件", size=rec.size))

    for code, group in sorted(groups.items()):
        target_dir = dirs_for_code(root, group.series, code)
        _plan_group(plan, root, group, target_dir, keywords=keywords, ad_max=ad_max)

    loose_dirs = {rec.path.parent for rec in loose if rec.is_video}
    for rec in loose:
        if rec.is_video:
            plan.actions.append(
                Action(op="hold", src=str(rec.path), reason="无法识别番号，需人工确认（疑似电影或合集）", size=rec.size)
            )
        elif rec.path.parent in loose_dirs:
            plan.actions.append(Action(op="hold", src=str(rec.path), reason="跟随未识别视频，暂不处理", size=rec.size))
        elif rec.is_image or rec.is_nfo:
            plan.actions.append(Action(op="quarantine", src=str(rec.path), reason="孤儿附属文件（没有对应番号视频）", size=rec.size))
        else:
            plan.actions.append(Action(op="quarantine", src=str(rec.path), reason="未归属的散落文件", size=rec.size))

    if not plan.actions:
        plan.notes.append("没有发现偏差，库已符合规范")
    return plan


def _plan_group(
    plan: Plan,
    root: Path,
    group: _Group,
    target_dir: Path,
    *,
    keywords: tuple[str, ...],
    ad_max: int,
) -> None:
    code = group.code
    videos = sorted(group.videos, key=lambda item: (-item[0].size, item[0].rel))
    kept: list[tuple[FileRec, str, Path]] = []
    seen_names: dict[str, FileRec] = {}

    for idx, (rec, tag) in enumerate(videos):
        if is_ad_like(rec, keywords=keywords, max_bytes=ad_max):
            plan.actions.append(Action(op="quarantine", src=str(rec.path), reason="广告/引流视频", code=code, size=rec.size))
            continue
        name = video_target_name(code, tag, rec.ext)
        if name in seen_names:
            first = seen_names[name]
            if _same_asset(rec, first.path):
                plan.actions.append(
                    Action(op="quarantine", src=str(rec.path), reason=f"与 {first.path.name} 完全重复", code=code, size=rec.size)
                )
            else:
                plan.actions.append(
                    Action(op="hold", src=str(rec.path), reason=f"与同名不同内容的 {first.path.name} 冲突", code=code, size=rec.size)
                )
            continue
        seen_names[name] = rec
        dst = target_dir / name
        if dst.exists() and dst != rec.path:
            if _same_asset(rec, dst):
                plan.actions.append(Action(op="quarantine", src=str(rec.path), reason=f"目标已存在同内容 {dst.name}", code=code, size=rec.size))
                continue
            existing_size = dst.stat().st_size
            if existing_size >= rec.size:
                plan.actions.append(
                    Action(op="quarantine", src=str(rec.path), reason=f"目标已有更大文件 {dst.name}", code=code, size=rec.size)
                )
                continue
            plan.actions.append(Action(op="quarantine", src=str(dst), reason="被更大版本替换", code=code, size=existing_size))
        op = "rename" if rec.path.parent == target_dir else "move"
        if rec.path.resolve() != dst.resolve():
            plan.actions.append(Action(op=op, src=str(rec.path), dst=str(dst), reason="规范化视频文件名", code=group.series + "/" + code, size=rec.size))
        kept.append((rec, tag, dst))

    # 附属文件：一个夹只保留一套 poster/fanart/nfo
    best: dict[str, FileRec] = {}
    for rec in group.assets:
        kind = _asset_kind(rec, code)
        if kind in ("nfo_movie", "nfo_code"):
            target = target_dir / ("movie.nfo" if kind == "nfo_movie" else f"{code}.nfo")
            _plan_asset(plan, rec, target, best, code, kind)
            continue
        if kind == "extra_nfo":
            plan.actions.append(Action(op="quarantine", src=str(rec.path), reason="多余的 nfo", code=code, size=rec.size))
            continue
        if kind == "other":
            plan.actions.append(Action(op="quarantine", src=str(rec.path), reason="未识别附属文件", code=code, size=rec.size))
            continue
        if kind == "extra_image":
            plan.actions.append(Action(op="quarantine", src=str(rec.path), reason="多余图片（landscape/重复截图）", code=code, size=rec.size))
            continue
        target = target_dir / ("poster.jpg" if kind == "poster" else "fanart.jpg")
        _plan_asset(plan, rec, target, best, code, kind)

    # 字幕跟随主视频改名
    for sub in group.subs:
        match = next((dst for rec, _tag, dst in kept if rec.path.stem.lower() in sub.path.stem.lower()), None)
        if not match:
            plan.actions.append(Action(op="quarantine", src=str(sub.path), reason="字幕没有可对应的视频", code=code, size=sub.size))
            continue
        dst = target_dir / f"{match.stem}{sub.path.suffix.lower()}"
        if sub.path.resolve() != dst.resolve():
            plan.actions.append(Action(op="move", src=str(sub.path), dst=str(dst), reason="字幕跟随视频命名", code=code, size=sub.size))


def _plan_asset(
    plan: Plan,
    rec: FileRec,
    target: Path,
    best: dict[str, FileRec],
    code: str,
    kind: str,
) -> None:
    current = best.get(kind)
    if current is not None:
        try:
            same_path = rec.path.resolve() == current.path.resolve()
        except OSError:
            same_path = False
        if same_path:
            return
    if current is None:
        try:
            already = rec.path.resolve() == target.resolve()
        except OSError:
            already = False
        if already:
            best[kind] = rec
            return
        if target.exists():
            existing = target.stat()
            if existing.st_size >= rec.size:
                best[kind] = FileRec(path=target, rel=target.name, size=existing.st_size, mtime=existing.st_mtime)
                plan.actions.append(Action(op="quarantine", src=str(rec.path), reason=f"已有 {target.name}", code=code, size=rec.size))
                return
            # 新文件更大：先挪走旧的，再 adopt（执行器不允许覆盖）
            plan.actions.append(Action(op="quarantine", src=str(target), reason=f"被更清晰的 {rec.path.name} 替换", code=code, size=existing.st_size))
        best[kind] = rec
        if rec.path.resolve() != target.resolve():
            plan.actions.append(Action(op="adopt", src=str(rec.path), dst=str(target), reason=f"补齐 {target.name}", code=code, size=rec.size))
        return
    if rec.size > current.size:
        plan.actions.append(Action(op="quarantine", src=str(current.path), reason=f"被更清晰的 {rec.path.name} 替换", code=code, size=current.size))
        best[kind] = rec
        if rec.path.resolve() != target.resolve():
            plan.actions.append(Action(op="adopt", src=str(rec.path), dst=str(target), reason=f"替换 {target.name}", code=code, size=rec.size))
    elif rec.size == current.size and _same_asset(rec, current.path):
        plan.actions.append(Action(op="quarantine", src=str(rec.path), reason=f"与 {current.path.name} 完全重复", code=code, size=rec.size))
    else:
        if kind.startswith("nfo"):
            # 库内已有 nfo（DB 用它），外层这份内容不同 → 隔离，避免一个夹两套元数据
            plan.actions.append(Action(op="quarantine", src=str(rec.path), reason=f"已有 {target.name}（内容不同，保留库内版本）", code=code, size=rec.size))
        else:
            # 同类但内容不同的图：两张都留，不赌哪个对
            plan.notes.append(f"{code} 有同类但内容不同的图，未处理：{rec.path.name}")


_EPISODE_RE = re.compile(r"(?:S\d{1,2}[\s._-]?E\d{1,3}|EP?\d{1,3}|第\s*\d{1,3}\s*[集话期]|\b(?:19|20)\d{2}\s*[-_.]\s*\d{1,3}\b)", re.I)
_BAD_NAME_CHARS = re.compile(r'[\\/:*?"<>|\n\r\t]+')


def _safe_dirname(title: str, year: str) -> str:
    name = _BAD_NAME_CHARS.sub(" ", str(title or "")).strip(" .-_")
    name = re.sub(r"\s+", " ", name)
    if year:
        name = f"{name} ({year})"
    return name[:120].strip(" .-_")


def _plan_movie_ingest(
    plan: Plan,
    rec: FileRec,
    movie_root: Path,
    *,
    inbox_base: Path,
    search_fn: Any,
    seen_targets: set[str],
) -> None:
    """电影：先让识别结果说话，识别不确定就不动文件（留在收件箱等人工）。"""
    stem = strip_release_prefix(rec.path.stem)
    if _EPISODE_RE.search(stem) or _EPISODE_RE.search(rec.path.parent.name):
        plan.actions.append(Action(op="hold", src=str(rec.path), reason="带集号，疑似剧集/番剧，需人工归入剧集库", size=rec.size))
        return
    # 只有"收件箱里的子文件夹"才算一个资源包；平铺的收件箱里同层文件是各自独立的下载
    if rec.path.parent.resolve() != Path(inbox_base).resolve():
        peers = [p for p in rec.path.parent.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS]
        if len(peers) > 1:
            plan.actions.append(
                Action(
                    op="hold",
                    src=str(rec.path),
                    reason=f"同目录还有 {len(peers) - 1} 个视频，疑似合集/多版本，需人工确认",
                    size=rec.size,
                )
            )
            return
    title, year = guess_movie_title(stem)
    if not title:
        plan.actions.append(Action(op="hold", src=str(rec.path), reason="文件名里没有可用片名", size=rec.size))
        return
    cands: list[dict[str, Any]] = []
    if callable(search_fn):
        try:
            cands = list(search_fn(title, year) or [])
        except Exception as exc:  # noqa: BLE001 - 识别失败不能挡住整理
            plan.actions.append(Action(op="hold", src=str(rec.path), reason=f"识别失败：{exc.__class__.__name__}", size=rec.size))
            return
    top = cands[0] if cands else None
    score = float((top or {}).get("match_score") or 0)
    if not top or score < 72:
        best = f"{top.get('title')} / {top.get('year')} = {score:.0f}分" if top else "无候选"
        plan.actions.append(
            Action(op="hold", src=str(rec.path), reason=f"识别不确定（{best}），请人工确认或补 TMDB 代理", size=rec.size)
        )
        return
    cand_year = str(top.get("year") or year or "")
    dir_name = _safe_dirname(str(top.get("title") or title), cand_year)
    if not dir_name:
        plan.actions.append(Action(op="hold", src=str(rec.path), reason="识别出的片名不可用", size=rec.size))
        return
    target_dir = movie_root / dir_name
    dst = target_dir / f"{dir_name}{rec.ext}"
    if str(dst) in seen_targets:
        plan.actions.append(Action(op="hold", src=str(rec.path), reason="同一批里目标重名", size=rec.size))
        return
    if target_dir.exists():
        plan.actions.append(
            Action(op="hold", src=str(rec.path), reason=f"库内已有同名目录 {dir_name}（多版本请手工放进同夹）", size=rec.size)
        )
        return
    seen_targets.add(str(dst))
    plan.actions.append(
        Action(
            op="ingest",
            src=str(rec.path),
            dst=str(dst),
            reason=f"识别为 {dir_name}（{score:.0f}分 / {top.get('source')}）",
            code=dir_name,
            size=rec.size,
            meta={"candidate": top},
        )
    )


def plan_inbox(
    cfg: dict[str, Any],
    *,
    library_roots: dict[str, str] | None = None,
    libraries: list[dict[str, Any]] | None = None,
    code_index: dict[str, str] | None = None,
    series_index: dict[str, Path] | None = None,
    search_fn: Any = None,
) -> Plan:
    """把 inbox 里已稳定的新文件追加到目标库；未稳定的只记录 hold，不动。

    - 番号（JAV）：解析即定位，<片商>/<番号>/，离线确定性高 → 全自动。
    - 剧集/番剧：优先离线匹配库内已有剧集目录追加新集；新剧需识别 >= 72 分后落盘至 `剧名 (年份)/Season XX/`，否则 hold。
    - 电影：靠识别（`search_fn`）拿片名+年份，高置信才搬，否则留在原地并列入「待定」。
    """
    plan = _new_plan("inbox")
    settle_raw = cfg.get("settle_seconds")
    settle = DEFAULT_SETTLE_SECONDS if settle_raw is None else int(settle_raw)
    min_bytes = int(cfg.get("min_video_bytes") or 20 * 1024 * 1024)
    roots = library_roots or {}
    lib_list = list(libraries or [])
    codes = {str(k).upper(): str(v) for k, v in (code_index or {}).items() if k and v}
    shows = {str(k): Path(v) for k, v in (series_index or {}).items() if k and v}
    seen_targets: set[str] = set()
    series_search_cache: dict[tuple[str, str], list[dict[str, Any]]] = {}

    def _root_of(lib_id: str) -> Path | None:
        raw = roots.get(lib_id)
        return Path(raw) if raw else None

    def _first_by_cat(cat: str) -> Path | None:
        for lib in lib_list:
            if str(lib.get("category") or "").lower() == cat:
                p = _root_of(str(lib.get("library_id") or "")) or (Path(str(lib.get("root_path"))) if lib.get("root_path") else None)
                if p:
                    return p
        return None

    default_jav_root = _root_of(str(cfg.get("default_jav_library_id") or ""))
    default_movie_root = _root_of(str(cfg.get("default_movie_library_id") or ""))
    default_series_root = _root_of(str(cfg.get("default_series_library_id") or "")) or _first_by_cat("series")
    default_anime_root = _root_of(str(cfg.get("default_anime_library_id") or "")) or _first_by_cat("anime")

    for inbox in cfg.get("inboxes") or []:
        if not isinstance(inbox, dict):
            continue
        path = str(inbox.get("path") or "")
        if not path:
            continue
        base = Path(path)
        if not base.is_dir():
            plan.notes.append(f"inbox 不存在：{base}")
            continue
        rule = str(inbox.get("rule") or "auto")
        inbox_lib = str(inbox.get("library_id") or "")
        jav_root = _root_of(inbox_lib) if inbox_lib else default_jav_root
        movie_root = _root_of(inbox_lib) if inbox_lib else default_movie_root
        series_root = _root_of(inbox_lib) if inbox_lib else default_series_root
        anime_root = _root_of(inbox_lib) if inbox_lib else default_anime_root
        busy = busy_paths(base) if cfg.get("check_open_files") else set()
        for rec in collect(base):
            if not rec.is_video:
                continue
            reason = unstable_reason(rec.path, settle_seconds=settle, busy=busy)
            if reason:
                plan.actions.append(Action(op="hold", src=str(rec.path), reason=f"未传完：{reason}", size=rec.size))
                continue
            if rec.size < min_bytes:
                plan.actions.append(Action(op="quarantine", src=str(rec.path), reason="体积过小，疑似广告或碎片", size=rec.size))
                continue
            parsed = parse_jav(rec.path.stem) or parse_jav(rec.path.parent.name)
            if parsed and rule in ("auto", "jav") and jav_root is not None:
                series, code, tag = parsed
                canonical = dirs_for_code(jav_root, series, code)
                if rec.path.parent.resolve() == canonical.resolve():
                    # 已经位于 <片商>/<番号>/ 的成品：库根也可以当收件箱，不产生噪音动作
                    continue
                owner = codes.get(code.upper())
                if owner and inbox_lib and owner != inbox_lib:
                    plan.actions.append(
                        Action(op="hold", src=str(rec.path), reason=f"同番号已在库 {owner} 里，避免重复", code=code, size=rec.size)
                    )
                    continue
                if owner:
                    plan.actions.append(
                        Action(
                            op="hold",
                            src=str(rec.path),
                            reason=f"同番号已入库（{code}）但位置不规范，需人工执行一次 reconcile",
                            code=code,
                            size=rec.size,
                        )
                    )
                    continue
                dst = canonical / video_target_name(code, tag, rec.ext)
                if str(dst) in seen_targets:
                    plan.actions.append(Action(op="hold", src=str(rec.path), reason="同一批里目标重名", code=code, size=rec.size))
                    continue
                seen_targets.add(str(dst))
                plan.actions.append(
                    Action(op="move", src=str(rec.path), dst=str(dst), reason="新番号入库", code=f"{series}/{code}", size=rec.size)
                )
                codes[code.upper()] = inbox_lib or str(cfg.get("default_jav_library_id") or "")
                continue
            if rule in ("auto", "series", "anime") and plan_series_ingest(
                plan,
                rec,
                inbox_base=base,
                series_root=series_root,
                anime_root=anime_root,
                series_index=shows,
                search_fn=search_fn,
                search_cache=series_search_cache,
                seen_targets=seen_targets,
                rule=rule,
            ):
                continue
            if rule in ("auto", "movie") and movie_root is not None:
                _plan_movie_ingest(
                    plan,
                    rec,
                    movie_root,
                    inbox_base=base,
                    search_fn=search_fn,
                    seen_targets=seen_targets,
                )
                continue
            tip = "无法识别番号" if rule in ("auto", "jav") else "该收件箱只收番号"
            plan.actions.append(Action(op="hold", src=str(rec.path), reason=f"{tip}，需人工分类", size=rec.size))
    if not plan.actions:
        plan.notes.append("收件箱里没有待整理的新文件")
    return plan

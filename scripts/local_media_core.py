"""Core discovery, organize planning, and local-network scraping helpers for mounted drives."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
for _extra in (REPO_ROOT / "packages", REPO_ROOT / "apps" / "album" / "app" / "server"):
    _s = str(_extra)
    if _extra.is_dir() and _s not in sys.path:
        sys.path.insert(0, _s)

import httpx  # noqa: E402

from media_core.codes import parse_jav_code  # noqa: E402
from media_core.titles import clean_release_title  # noqa: E402
from spatial_album.library.apply import apply_plan  # noqa: E402
from spatial_album.library.model import SKIP_DIR_NAMES, VIDEO_EXTS  # noqa: E402
from spatial_album.library.movie_planner import plan_media_reconcile  # noqa: E402
from spatial_album.library.planner import plan_jav_reconcile  # noqa: E402
from spatial_album.scraper_and_subs import (  # noqa: E402
    ScraperConfig,
    apply_candidate_to_folder,
    search_network_candidates,
)

SEASON_DIR_RE = re.compile(
    r"^(?:season[\s._-]*\d+|s\d{1,2}|第\s*[0-9一二三四五六七八九十]+\s*季|specials?|sp)$",
    re.IGNORECASE,
)
EXTRA_SUBDIR_NAMES = {
    "subs",
    "subtitles",
    "extras",
    "extra",
    "featurettes",
    "sample",
    "samples",
    "trailers",
    "behind the scenes",
    "extrafanart",
    "extrathumbs",
}
LOCAL_SKIP_DIRS = set(SKIP_DIR_NAMES) | {
    ".organize_quarantine",
    ".organize_backup",
    "System Volume Information",
    "$RECYCLE.BIN",
    "RECYCLER",
    "lost+found",
}
POSTER_NAMES = ("poster.jpg", "poster.jpeg", "poster.png", "poster.webp", "folder.jpg", "cover.jpg")
NFO_NAMES = ("movie.nfo", "tvshow.nfo")


@dataclass
class MediaUnit:
    """磁盘上一个独立的影片/剧集/番号刮削单元。"""

    folder: Path
    primary_video: Path
    video_paths: list[Path]
    is_root_file: bool
    category: str
    query: str
    year_hint: str = ""
    jav_code: str = ""
    nfo_path: str = ""
    poster_path: str = ""
    total_bytes: int = 0
    episode_count: int = 1
    season_count: int = 0

    @property
    def has_nfo(self) -> bool:
        return bool(self.nfo_path and Path(self.nfo_path).is_file())

    @property
    def has_poster(self) -> bool:
        return bool(self.poster_path and Path(self.poster_path).is_file())

    def to_summary(self) -> dict[str, Any]:
        return {
            "folder": str(self.folder),
            "primary_video": str(self.primary_video),
            "is_root_file": self.is_root_file,
            "category": self.category,
            "query": self.query,
            "year_hint": self.year_hint,
            "jav_code": self.jav_code,
            "episode_count": self.episode_count,
            "season_count": self.season_count,
            "size_mb": round(self.total_bytes / (1024 * 1024), 1),
            "has_nfo": self.has_nfo,
            "has_poster": self.has_poster,
        }


@dataclass
class ScrapeSummary:
    root: str
    total_units: int = 0
    attempted: int = 0
    ok: int = 0
    skipped: int = 0
    dry_run_matched: int = 0
    failed: list[dict[str, Any]] = field(default_factory=list)
    items: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": self.root,
            "total_units": self.total_units,
            "attempted": self.attempted,
            "ok": self.ok,
            "skipped": self.skipped,
            "dry_run_matched": self.dry_run_matched,
            "failed_count": len(self.failed),
            "failed": self.failed,
            "items": self.items,
        }


def _is_skipped_dirname(name: str) -> bool:
    return not name or name.startswith(".") or name in LOCAL_SKIP_DIRS or name.lower() in EXTRA_SUBDIR_NAMES


def _direct_videos(folder: Path) -> list[Path]:
    out: list[Path] = []
    try:
        for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
            if entry.is_file() and not entry.name.startswith(".") and entry.suffix.lower() in VIDEO_EXTS:
                out.append(entry)
    except OSError:
        return []
    return out


def _find_sidecars(folder: Path, primary: Path, *, is_root_file: bool) -> tuple[str, str]:
    stem = primary.stem
    nfo_path = ""
    poster_path = ""

    if is_root_file:
        cand_nfo = folder / f"{stem}.nfo"
        if cand_nfo.is_file():
            nfo_path = str(cand_nfo)
        for p in (
            *(folder / f"{stem}-poster{ext}" for ext in (".jpg", ".jpeg", ".png", ".webp")),
            folder / f"{stem}.jpg",
            folder / f"{stem}.png",
        ):
            if p.is_file():
                poster_path = str(p)
                break
        return nfo_path, poster_path

    for name in (*NFO_NAMES, f"{stem}.nfo"):
        cand = folder / name
        if cand.is_file():
            nfo_path = str(cand)
            break
    if not nfo_path:
        try:
            for entry in folder.iterdir():
                if entry.is_file() and entry.suffix.lower() == ".nfo":
                    nfo_path = str(entry)
                    break
        except OSError:
            pass

    for name in (*POSTER_NAMES, f"{stem}-poster.jpg", f"{stem}-poster.png"):
        cand = folder / name
        if cand.is_file():
            poster_path = str(cand)
            break
    return nfo_path, poster_path


def _build_unit(
    folder: Path,
    videos: list[Path],
    *,
    is_root_file: bool,
    category_hint: str,
    season_count: int = 0,
) -> MediaUnit:
    primary = (
        max(videos, key=lambda p: p.stat().st_size if p.is_file() else 0)
        if len(videos) > 1 and season_count == 0
        else videos[0]
    )
    total_bytes = sum((p.stat().st_size for p in videos if p.is_file()), 0)
    raw_name = primary.stem if is_root_file else folder.name
    jav = parse_jav_code(raw_name) or parse_jav_code(primary.stem)
    clean_q, detected_year, inferred_kind = clean_release_title(raw_name)

    cat = (category_hint or "auto").strip().lower()
    if cat == "auto":
        if jav:
            resolved_cat = "jav"
        elif season_count > 0 or len(videos) > 1 or inferred_kind == "tv":
            resolved_cat = "series"
        else:
            resolved_cat = "movie"
    else:
        resolved_cat = cat

    query = jav[1] if (resolved_cat == "jav" and jav) else (clean_q or raw_name)
    nfo_path, poster_path = _find_sidecars(folder, primary, is_root_file=is_root_file)
    return MediaUnit(
        folder=folder,
        primary_video=primary,
        video_paths=videos,
        is_root_file=is_root_file,
        category=resolved_cat,
        query=query,
        year_hint=detected_year,
        jav_code=jav[1] if jav else "",
        nfo_path=nfo_path,
        poster_path=poster_path,
        total_bytes=total_bytes,
        episode_count=len(videos),
        season_count=season_count,
    )


def discover_media_units(root: Path | str, *, category: str = "auto") -> list[MediaUnit]:
    """扫描目录，返回可刮削的独立影片/剧集/番号单元列表（兼容多季目录与根层散片）。"""
    root_path = Path(root)
    if not root_path.is_dir():
        raise FileNotFoundError(f"目标目录不存在：{root_path}")

    units: list[MediaUnit] = [
        _build_unit(root_path, [vid], is_root_file=True, category_hint=category)
        for vid in _direct_videos(root_path)
    ]

    def _walk(folder: Path) -> None:
        try:
            children = sorted(folder.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        subdirs = [c for c in children if c.is_dir() and not _is_skipped_dirname(c.name)]
        season_dirs = [d for d in subdirs if SEASON_DIR_RE.match(d.name.strip())]
        direct_vids = _direct_videos(folder)

        if season_dirs:
            season_vids: list[Path] = list(direct_vids)
            active_seasons = 0
            for sd in season_dirs:
                sv = _direct_videos(sd)
                if sv:
                    active_seasons += 1
                    season_vids.extend(sv)
            if season_vids:
                units.append(
                    _build_unit(
                        folder,
                        season_vids,
                        is_root_file=False,
                        category_hint=category if category != "auto" else "series",
                        season_count=max(active_seasons, 1),
                    )
                )
                for sd in subdirs:
                    if sd not in season_dirs:
                        _walk(sd)
                return

        if direct_vids:
            units.append(_build_unit(folder, direct_vids, is_root_file=False, category_hint=category))
            for sd in subdirs:
                _walk(sd)
            return

        for sd in subdirs:
            _walk(sd)

    for child in sorted(root_path.iterdir(), key=lambda p: p.name.lower()):
        if child.is_dir() and not _is_skipped_dirname(child.name):
            _walk(child)
    return units


def detect_organize_category(root: Path, requested: str) -> str:
    cat = (requested or "auto").strip().lower()
    if cat != "auto":
        return cat
    units = discover_media_units(root, category="auto")
    if not units:
        return "movie"
    jav_cnt = sum(1 for u in units if u.jav_code)
    return "jav" if (jav_cnt > 0 and jav_cnt / len(units) >= 0.6) else "movie"


def build_organize_plan(root: Path | str, *, category: str = "auto") -> tuple[str, Any]:
    root_path = Path(root)
    resolved_cat = detect_organize_category(root_path, category)
    if resolved_cat == "jav":
        return resolved_cat, plan_jav_reconcile(root_path, library_id="local", cfg={})
    return resolved_cat, plan_media_reconcile(root_path, library_id="local", category=resolved_cat, cfg={})


def run_organize(
    root: Path | str,
    *,
    category: str = "auto",
    apply: bool = False,
    quarantine_dir: str = "",
    backup_dir: str = "",
) -> dict[str, Any]:
    """生成目录整理计划；当 apply=True 时安全落盘，隔离垃圾文件不直接删除。"""
    root_path = Path(root)
    if not root_path.is_dir():
        raise FileNotFoundError(f"目标目录不存在：{root_path}")

    resolved_cat, plan = build_organize_plan(root_path, category=category)
    summary: dict[str, Any] = {
        "root": str(root_path),
        "category": resolved_cat,
        "plan_id": plan.plan_id,
        "apply": apply,
        "counts": plan.counts(),
        "notes": list(plan.notes),
        "actions": [a.to_dict() for a in plan.actions],
    }
    if not apply or not plan.actions:
        return summary

    qdir = Path(quarantine_dir) if quarantine_dir else (root_path / ".organize_quarantine")
    bdir = Path(backup_dir) if backup_dir else (root_path / ".organize_backup")
    summary["report"] = apply_plan(
        plan,
        db_path=None,
        backup_dir=bdir,
        quarantine_dir=qdir,
        prune_under=root_path,
    )
    return summary


def fetch_nas_settings(nas_url: str, *, timeout: float = 6.0) -> dict[str, Any]:
    base = (nas_url or "").strip().rstrip("/")
    if not base:
        return {}
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as cli:
            r = cli.get(f"{base}/api/v1/settings")
            if r.status_code == 200:
                data = r.json()
                return data.get("settings") if isinstance(data, dict) and isinstance(data.get("settings"), dict) else {}
    except Exception as exc:
        print(f"⚠️ 无法从 NAS ({base}) 拉取配置，将仅使用本地参数/环境变量: {exc}", file=sys.stderr)
    return {}


def notify_nas_rescan(nas_url: str, *, background: bool = True, timeout: float = 10.0) -> dict[str, Any]:
    base = (nas_url or "").strip().rstrip("/")
    if not base:
        return {"ok": False, "error": "未提供 --nas-url"}
    try:
        with httpx.Client(timeout=timeout, follow_redirects=True) as cli:
            r = cli.post(f"{base}/api/v1/movies/rescan", params={"background": str(background).lower()})
            if r.status_code == 200:
                return {"ok": True, "response": r.json()}
            return {"ok": False, "status_code": r.status_code, "error": r.text[:200]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def resolve_scraper_config(
    *,
    proxy: str | None = None,
    no_proxy: bool = False,
    tmdb_key: str = "",
    javinfo_key: str = "",
    nas_url: str = "",
    asset_cache_dir: str = "",
) -> ScraperConfig:
    nas_cfg = fetch_nas_settings(nas_url) if nas_url and (not tmdb_key or not javinfo_key) else {}
    if no_proxy:
        resolved_proxy = ""
    elif proxy:
        resolved_proxy = proxy.strip()
    else:
        resolved_proxy = (
            os.environ.get("SPATIAL_HTTP_PROXY")
            or os.environ.get("HTTPS_PROXY")
            or os.environ.get("https_proxy")
            or os.environ.get("HTTP_PROXY")
            or os.environ.get("http_proxy")
            or ""
        ).strip()

    return ScraperConfig(
        http_proxy=resolved_proxy,
        tmdb_api_key=(tmdb_key.strip() or os.environ.get("TMDB_API_KEY", "").strip() or str(nas_cfg.get("tmdb_api_key") or "").strip()),
        javinfo_api_key=(javinfo_key.strip() or os.environ.get("JAVINFO_API_KEY", "").strip() or str(nas_cfg.get("javinfo_api_key") or "").strip()),
        hide_jav=False,
        asset_cache_dir=asset_cache_dir.strip(),
    )


def _scrape_single_unit(
    unit: MediaUnit,
    *,
    config: ScraperConfig,
    source: str,
    dry_run: bool,
    min_score: float,
) -> dict[str, Any]:
    effective_source = "jav" if (source == "auto" and unit.category == "jav") else source
    cands = search_network_candidates(
        unit.query,
        year="",
        source=effective_source,
        media_hint=unit.category,
        year_hint=unit.year_hint,
        episode_count=unit.episode_count,
        config=config,
    )
    if not cands:
        return {"status": "failed", "folder": str(unit.folder), "query": unit.query, "reason": "未找到匹配候选"}

    top = cands[0]
    score = float(top.get("match_score") or 0.0)
    if min_score > 0 and score < min_score:
        return {
            "status": "failed",
            "folder": str(unit.folder),
            "query": unit.query,
            "reason": f"最高匹配分 {score:.1f} 低于阈值 {min_score:.1f} (候选: {top.get('title')})",
        }

    if dry_run:
        return {
            "status": "dry_run",
            "folder": str(unit.folder),
            "query": unit.query,
            "matched_title": top.get("title") or "",
            "year": top.get("year") or "",
            "source": top.get("source") or "",
            "score": score,
        }

    meta = apply_candidate_to_folder(
        unit.folder,
        unit.primary_video,
        top,
        is_root_file=unit.is_root_file,
        previous_nfo=unit.nfo_path,
        config=config,
    )
    return {
        "status": "ok",
        "folder": str(unit.folder),
        "query": unit.query,
        "matched_title": meta.get("title") or "",
        "year": meta.get("year") or "",
        "source": top.get("source") or "",
        "score": score,
        "nfo_path": meta.get("nfo_path") or "",
        "poster_ok": bool(meta.get("poster_path")),
        "fanart_ok": bool(meta.get("fanart_path")),
    }


def run_scrape(
    root: Path | str,
    *,
    config: ScraperConfig,
    category: str = "auto",
    source: str = "auto",
    force: bool = False,
    limit: int = 0,
    workers: int = 1,
    dry_run: bool = False,
    min_score: float = 0.0,
    delay_sec: float = 0.2,
    verbose: bool = True,
) -> ScrapeSummary:
    """利用本机网络批量刮削挂载盘/本地目录中的影片，写入 NFO 与海报。"""
    root_path = Path(root)
    units = discover_media_units(root_path, category=category)
    summary = ScrapeSummary(root=str(root_path), total_units=len(units))

    targets: list[MediaUnit] = []
    for unit in units:
        if not force and unit.has_nfo and unit.has_poster:
            summary.skipped += 1
            continue
        targets.append(unit)
        if limit > 0 and len(targets) >= limit:
            break

    summary.attempted = len(targets)
    if not targets:
        return summary

    def _record(idx: int, total: int, res: dict[str, Any]) -> None:
        summary.items.append(res)
        st = res.get("status")
        if st == "ok":
            summary.ok += 1
            if verbose:
                art = f"海报={'✅' if res.get('poster_ok') else '❌'} 背景={'✅' if res.get('fanart_ok') else '❌'}"
                print(f"[{idx}/{total}] ✅ {res['query']} -> 「{res['matched_title']}」 ({res.get('year') or '-'}) [{res.get('source')}] {art}")
        elif st == "dry_run":
            summary.dry_run_matched += 1
            if verbose:
                print(f"[{idx}/{total}] 🔎 [预演] {res['query']} -> 「{res['matched_title']}」 ({res.get('year') or '-'}) [{res.get('source')} · 分数 {res.get('score', 0):.1f}]")
        else:
            summary.failed.append(res)
            if verbose:
                print(f"[{idx}/{total}] ❌ {res['query']} -> {res.get('reason')}")

    max_workers = max(1, min(int(workers or 1), 6))
    if max_workers == 1:
        for idx, unit in enumerate(targets, start=1):
            try:
                res = _scrape_single_unit(unit, config=config, source=source, dry_run=dry_run, min_score=min_score)
            except Exception as exc:
                res = {"status": "failed", "folder": str(unit.folder), "query": unit.query, "reason": f"{exc.__class__.__name__}: {exc}"}
            _record(idx, len(targets), res)
            if delay_sec > 0 and idx < len(targets):
                time.sleep(delay_sec)
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = {
                pool.submit(_scrape_single_unit, unit, config=config, source=source, dry_run=dry_run, min_score=min_score): unit
                for unit in targets
            }
            for done_cnt, fut in enumerate(as_completed(futs), start=1):
                unit = futs[fut]
                try:
                    res = fut.result()
                except Exception as exc:
                    res = {"status": "failed", "folder": str(unit.folder), "query": unit.query, "reason": f"{exc.__class__.__name__}: {exc}"}
                _record(done_cnt, len(targets), res)
    return summary

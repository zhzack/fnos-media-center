"""执行计划：安全移动 + 数据库路径原地同步（绝不重扫建新行）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sqlite3
import uuid

from spatial_album.platform.db import open_sqlite

from .model import Plan, utc_now_iso
from .scan import prune_empty_dirs


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    stem, suffix = path.stem, path.suffix
    for idx in range(1, 1000):
        cand = path.with_name(f"{stem}-{idx}{suffix}")
        if not cand.exists():
            return cand
    return path.with_name(f"{stem}-{uuid.uuid4().hex[:6]}{suffix}")


def move_file(src: Path, dst: Path) -> None:
    """同盘 `rename`（瞬时、原子）；跨盘退化为 `copy2 + 校验 + unlink`。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(src, dst)
        return
    except OSError as exc:
        if getattr(exc, "errno", None) != 18:  # EXDEV
            raise
    shutil.copy2(src, dst)
    if dst.stat().st_size != src.stat().st_size:
        raise OSError(f"跨盘复制后大小不一致：{src} -> {dst}")
    src.unlink()


def _apply_quarantine(src: Path, quarantine_dir: Path) -> Path:
    day = utc_now_iso()[:10].replace("-", "")
    dst = _unique(quarantine_dir / day / src.name)
    if src.is_dir():
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
    else:
        move_file(src, dst)
    return dst


def _build_remap(path_map: dict[str, str]):
    ordered = sorted(((k, v) for k, v in path_map.items() if k), key=lambda kv: len(kv[0]), reverse=True)

    def remap(value: str) -> str:
        if not value:
            return value
        for old, new in ordered:
            if value == old:
                return new
            if value.startswith(old + os.sep):
                return new + value[len(old):]
        return value

    return remap


def _canonical_sidecar(folder: str, kind: str) -> str:
    """当某附属文件被隔离时，优先回指片夹内已存在的规范同名文件，否则清空（绝不指进隔离区）。"""
    if not folder:
        return ""
    base = Path(folder)
    candidates = {
        "poster": ("poster.jpg", "poster.png", "poster.webp"),
        "fanart": ("fanart.jpg", "fanart.png", "fanart.webp"),
        "nfo": ("movie.nfo", "tvshow.nfo"),
    }.get(kind, ())
    for name in candidates:
        cand = base / name
        if cand.is_file():
            return str(cand)
    return ""


def sync_db_paths(
    db_path: str | Path | None,
    path_map: dict[str, str],
    *,
    quarantined_srcs: set[str] | None = None,
) -> dict[str, int]:
    """把库里的路径改成新位置：`movies` + `watch_history` 一个事务内完成。

    被隔离（quarantine）的路径**绝不**写进数据库；若原 poster/fanart/nfo 被隔离，
    优先回指片夹内已存在的规范 `poster.jpg`/`fanart.jpg`/`movie.nfo`，否则置空。
    """
    stats = {"movies": 0, "videos_json": 0, "watch": 0, "conflicts": 0}
    qset = set(quarantined_srcs or ())
    if not db_path or not Path(db_path).is_file() or (not path_map and not qset):
        return stats
    remap = _build_remap(path_map)
    conn = open_sqlite(db_path, timeout=25.0)
    try:
        rows = conn.execute(
            "SELECT movie_id, folder_path, primary_video_path, nfo_path, poster_path, fanart_path, video_files_json FROM movies"
        ).fetchall()
        changes = []
        for row in rows:
            old_folder = row["folder_path"] or ""
            old_primary = row["primary_video_path"] or ""
            new_folder = remap(old_folder)
            new_primary = remap(old_primary)
            # 当单文件被搬迁到新片夹（如散片归位到 <片商>/<番号>/）而 path_map 只含文件级映射时，
            # 若原 folder_path 就是原视频本身或其父目录，须一并同步为新视频的父目录，避免留下失效 folder_path。
            if new_primary and new_primary != old_primary and new_folder == old_folder:
                old_dir = old_primary.rsplit("/", 1)[0] if "/" in old_primary else os.path.dirname(old_primary)
                new_dir = new_primary.rsplit("/", 1)[0] if "/" in new_primary else os.path.dirname(new_primary)
                if new_dir and old_folder in (old_primary, old_dir):
                    new_folder = new_dir
            old_nfo = row["nfo_path"] or ""
            old_poster = row["poster_path"] or ""
            old_fanart = row["fanart_path"] or ""
            new_nfo = _canonical_sidecar(new_folder, "nfo") if old_nfo in qset else remap(old_nfo)
            new_poster = _canonical_sidecar(new_folder, "poster") if old_poster in qset else remap(old_poster)
            new_fanart = _canonical_sidecar(new_folder, "fanart") if old_fanart in qset else remap(old_fanart)
            videos = []
            try:
                videos = json.loads(row["video_files_json"] or "[]")
            except ValueError:
                videos = []
            videos_changed = False
            for item in videos:
                if not isinstance(item, dict):
                    continue
                old_path = str(item.get("path") or "")
                new_path = remap(old_path)
                if new_path != old_path:
                    item["path"] = new_path
                    item["name"] = Path(new_path).name
                    videos_changed = True
            if (
                new_folder != (row["folder_path"] or "")
                or new_primary != (row["primary_video_path"] or "")
                or new_nfo != (row["nfo_path"] or "")
                or new_poster != (row["poster_path"] or "")
                or new_fanart != (row["fanart_path"] or "")
                or videos_changed
            ):
                changes.append(
                    (new_folder, new_primary, new_nfo, new_poster, new_fanart,
                     json.dumps(videos, ensure_ascii=False), videos_changed, row["movie_id"])
                )
        watch_rows = conn.execute("SELECT movie_id, video_path FROM watch_history").fetchall()
        watch_changes = []
        for row in watch_rows:
            old_path = row["video_path"] or ""
            new_path = remap(old_path)
            if new_path != old_path:
                watch_changes.append((new_path, row["movie_id"], old_path))
        with conn:
            for new_folder, new_primary, new_nfo, new_poster, new_fanart, videos_json, videos_changed, movie_id in changes:
                try:
                    conn.execute(
                        """
                        UPDATE movies SET folder_path=?, primary_video_path=?, nfo_path=?, poster_path=?,
                            fanart_path=?, video_files_json=?, updated_at=? WHERE movie_id=?
                        """,
                        (new_folder, new_primary, new_nfo, new_poster, new_fanart, videos_json, utc_now_iso(), movie_id),
                    )
                except sqlite3.IntegrityError:
                    stats["conflicts"] += 1
                    continue
                stats["movies"] += 1
                if videos_changed:
                    stats["videos_json"] += 1
            for new_path, movie_id, old_path in watch_changes:
                conn.execute("UPDATE watch_history SET video_path=? WHERE movie_id=? AND video_path=?", (new_path, movie_id, old_path))
                stats["watch"] += 1
    finally:
        conn.close()
    return stats


def apply_plan(
    plan: Plan,
    *,
    db_path: str | Path | None = None,
    backup_dir: str | Path | None = None,
    quarantine_dir: str | Path | None = None,
    prune_under: str | Path | None = None,
    rescan_fn=None,
    scrape_fn=None,
    progress_cb=None,
) -> dict:
    """按计划执行。每个动作独立成败，失败不影响其余动作。"""
    report: dict = {
        "plan_id": plan.plan_id,
        "mode": plan.mode,
        "started_at": utc_now_iso(),
        "moved": 0,
        "renamed": 0,
        "adopted": 0,
        "ingested": 0,
        "quarantined": 0,
        "skipped": 0,
        "failed": [],
        "db": {},
        "manifest": "",
    }
    qdir = Path(quarantine_dir) if quarantine_dir else None
    if qdir:
        qdir.mkdir(parents=True, exist_ok=True)

    if backup_dir:
        bdir = Path(backup_dir) / utc_now_iso()[:10].replace("-", "")
        bdir.mkdir(parents=True, exist_ok=True)
        manifest = bdir / f"{plan.plan_id}.json"
        manifest.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        report["manifest"] = str(manifest)

    path_map: dict[str, str] = {}
    quarantined_srcs: set[str] = set()
    total_actions = len(plan.actions)
    for idx, action in enumerate(plan.actions, start=1):
        if callable(progress_cb):
            progress_cb(idx, total_actions, f"{action.op}: {Path(action.src).name}")
        if action.op in ("hold", "skip"):
            report["skipped"] += 1
            continue
        src = Path(action.src)
        try:
            if action.op == "quarantine":
                if not src.exists():
                    report["skipped"] += 1
                    continue
                if qdir is None:
                    raise OSError("未配置隔离目录")
                _apply_quarantine(src, qdir)
                report["quarantined"] += 1
                quarantined_srcs.add(str(src))
                continue
            dst = Path(action.dst)
            if not src.exists():
                report["skipped"] += 1
                continue
            if dst.exists():
                report["failed"].append({"src": str(src), "reason": f"目标已存在：{dst}"})
                continue
            move_file(src, dst)
            path_map[str(src)] = str(dst)
            if action.op == "rename":
                report["renamed"] += 1
            elif action.op == "adopt":
                report["adopted"] += 1
            elif action.op == "ingest":
                report["ingested"] += 1
                cand = (action.meta or {}).get("candidate")
                if scrape_fn is not None and isinstance(cand, dict) and cand:
                    show_dir_raw = str((action.meta or {}).get("show_dir") or "")
                    scrape_folder = Path(show_dir_raw) if show_dir_raw else dst.parent
                    # 剧集多集同批入库：若根目录已有 tvshow.nfo，无需重复刮削下载海报
                    if show_dir_raw and (scrape_folder / "tvshow.nfo").is_file():
                        continue
                    try:
                        apply = scrape_fn(scrape_folder, dst, cand, str(action.meta.get("previous_nfo") or ""))
                        report.setdefault("scraped", []).append({"dst": str(dst), "ok": True, "title": (apply or {}).get("title", "")})
                    except Exception as exc:  # noqa: BLE001 - 刮削失败不回滚搬移
                        report.setdefault("scraped", []).append({"dst": str(dst), "ok": False, "error": f"{exc.__class__.__name__}: {exc}"})
            else:
                report["moved"] += 1
        except Exception as exc:  # noqa: BLE001 - 单条失败要继续
            report["failed"].append({"src": str(src), "reason": f"{exc.__class__.__name__}: {exc}"})

    report["db"] = sync_db_paths(db_path, path_map, quarantined_srcs=quarantined_srcs)
    if prune_under and plan.mode == "reconcile":
        report["pruned_dirs"] = [str(p) for p in prune_empty_dirs(Path(prune_under))]
    if rescan_fn is not None and plan.mode == "inbox" and (report["moved"] or report["ingested"]):
        try:
            report["rescan"] = rescan_fn(plan.library_id or None)
        except Exception as exc:  # noqa: BLE001
            report["rescan_error"] = f"{exc.__class__.__name__}: {exc}"
    report["finished_at"] = utc_now_iso()
    return report

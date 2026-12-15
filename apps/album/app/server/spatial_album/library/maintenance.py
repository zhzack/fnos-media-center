"""媒体库安全运维与体检：WAL 备份、隔离区管理、按计划回滚、NFO 错配与重复卡片体检。"""

from __future__ import annotations

from collections import defaultdict
import json
from pathlib import Path
import re
import shutil
import sqlite3
from typing import Any

from spatial_album.platform.db import open_sqlite

from .apply import move_file, sync_db_paths
from .model import Plan, utc_now_iso
from .naming import parse_jav
from .scan import prune_empty_dirs
from .series_planner import normalize_show_key

_TOKEN_RE = re.compile(r"[a-z0-9]{2,}|[\u4e00-\u9fff]{2,}", re.I)


def _safe_under(base: Path, rel_path: str) -> Path:
    base_res = base.resolve()
    target = (base_res / rel_path).resolve()
    try:
        target.relative_to(base_res)
    except ValueError as exc:
        raise ValueError(f"路径越界：{rel_path}") from exc
    if target == base_res:
        raise ValueError("不允许直接操作隔离区根目录")
    return target


def backup_database(db_path: str | Path | None, backup_dir: str | Path) -> dict[str, Any]:
    """使用 sqlite3 .backup API 对 WAL 模式数据库做一致热备份。"""
    src_path = Path(str(db_path or ""))
    if not src_path.is_file():
        raise FileNotFoundError(f"数据库不存在：{src_path}")
    out_dir = Path(backup_dir) / "db"
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = utc_now_iso().replace("-", "").replace(":", "").replace("T", "_")[:15]
    dst_path = out_dir / f"album_app_{stamp}.db"
    idx = 1
    while dst_path.exists():
        dst_path = out_dir / f"album_app_{stamp}_{idx}.db"
        idx += 1
    src_conn = open_sqlite(src_path, timeout=30.0)
    dst_conn = sqlite3.connect(str(dst_path))
    try:
        with dst_conn:
            src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    return {
        "path": str(dst_path),
        "name": dst_path.name,
        "size": dst_path.stat().st_size,
        "created_at": utc_now_iso(),
    }


def list_backups(backup_dir: str | Path, limit: int = 20) -> list[dict[str, Any]]:
    out_dir = Path(backup_dir) / "db"
    if not out_dir.is_dir():
        return []
    items = []
    for p in sorted(out_dir.glob("*.db"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
        st = p.stat()
        items.append({"name": p.name, "path": str(p), "size": st.st_size, "mtime": st.st_mtime})
    return items


def list_recent_plans(backup_dir: str | Path, limit: int = 12) -> list[dict[str, Any]]:
    base = Path(backup_dir)
    if not base.is_dir():
        return []
    manifests = sorted(
        (p for p in base.rglob("*.json") if p.is_file() and p.parent.name != "db"),
        key=lambda x: x.stat().st_mtime,
        reverse=True,
    )
    out: list[dict[str, Any]] = []
    for p in manifests[:limit]:
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict) or not raw.get("plan_id"):
            continue
        out.append(
            {
                "plan_id": raw.get("plan_id"),
                "mode": raw.get("mode", ""),
                "library_id": raw.get("library_id", ""),
                "created_at": raw.get("created_at", ""),
                "counts": raw.get("counts", {}),
                "manifest": str(p),
            }
        )
    return out


def _quarantine_origin_map(backup_dir: str | Path | None) -> dict[str, str]:
    """从备份 manifest 反查被隔离文件/目录的原始路径（按文件名+日期匹配）。"""
    origins: dict[str, str] = {}
    if not backup_dir:
        return origins
    base = Path(backup_dir)
    if not base.is_dir():
        return origins
    for p in sorted(base.rglob("*.json"), key=lambda x: x.stat().st_mtime):
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        day = p.parent.name
        for act in raw.get("actions") or []:
            if isinstance(act, dict) and act.get("op") == "quarantine" and act.get("src"):
                src = str(act["src"])
                key = f"{day}/{Path(src).name}"
                origins[key] = src
                if act.get("dst"):
                    origins[str(Path(act["dst"]).name)] = src
        # 兼容单卡隔离 manifest
        if raw.get("kind") == "quarantine_card" and raw.get("src") and raw.get("dst"):
            origins[str(raw["dst"])] = str(raw["src"])
    return origins


def _entry_size(path: Path) -> int:
    if path.is_file():
        try:
            return path.stat().st_size
        except OSError:
            return 0
    total = 0
    for child in path.rglob("*"):
        try:
            if child.is_file():
                total += child.stat().st_size
        except OSError:
            continue
    return total


def list_quarantine(
    quarantine_dir: str | Path,
    *,
    backup_dir: str | Path | None = None,
    limit: int = 200,
) -> dict[str, Any]:
    qdir = Path(quarantine_dir)
    if not qdir.is_dir():
        return {"total_bytes": 0, "count": 0, "items": []}
    origins = _quarantine_origin_map(backup_dir)
    entries: list[Path] = []
    # 按日期子目录展示第一层隔离项（支持文件或整个隔离片夹）
    for child in sorted(qdir.iterdir(), reverse=True):
        if child.is_dir() and re.match(r"^\d{8}$", child.name):
            for sub in sorted(child.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                if sub.is_dir() and sub.name == "cards":
                    for card in sorted(sub.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
                        entries.append(card)
                else:
                    entries.append(sub)
        else:
            entries.append(child)

    items = []
    total_bytes = 0
    for entry in entries:
        sz = _entry_size(entry)
        total_bytes += sz
        if len(items) < limit:
            rel = entry.relative_to(qdir).as_posix()
            orig = origins.get(str(entry)) or origins.get(rel) or origins.get(entry.name) or ""
            items.append(
                {
                    "rel_path": rel,
                    "name": entry.name,
                    "is_dir": entry.is_dir(),
                    "size": sz,
                    "mtime": entry.stat().st_mtime,
                    "original_path": orig,
                }
            )
    return {"total_bytes": total_bytes, "count": len(entries), "items": items}


def restore_quarantine(
    quarantine_dir: str | Path,
    rel_path: str,
    *,
    backup_dir: str | Path | None = None,
    db_path: str | Path | None = None,
    target_path: str = "",
) -> dict[str, Any]:
    qdir = Path(quarantine_dir)
    src = _safe_under(qdir, rel_path)
    if not src.exists():
        raise FileNotFoundError(f"隔离项不存在：{rel_path}")
    origins = _quarantine_origin_map(backup_dir)
    dest_str = target_path or origins.get(str(src)) or origins.get(rel_path) or origins.get(src.name) or ""
    if not dest_str:
        raise ValueError("未找到原始路径记录，无法自动还原（请手动指定目标路径）")
    dst = Path(dest_str)
    if dst.exists():
        raise FileExistsError(f"原位置已存在同名文件/目录，拒绝覆盖：{dst}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.move(str(src), str(dst))
    else:
        move_file(src, dst)
    db_stats = sync_db_paths(db_path, {str(src): str(dst)})
    prune_empty_dirs(qdir)
    return {"restored": str(dst), "from": rel_path, "db": db_stats}


def purge_quarantine(
    quarantine_dir: str | Path,
    *,
    rel_paths: list[str] | None = None,
    purge_all: bool = False,
) -> dict[str, Any]:
    qdir = Path(quarantine_dir)
    if not qdir.is_dir():
        return {"deleted": 0, "freed_bytes": 0}
    targets: list[Path] = []
    if purge_all:
        targets = [p for p in qdir.iterdir()]
    else:
        for rel in rel_paths or []:
            p = _safe_under(qdir, rel)
            if p.exists():
                targets.append(p)
    deleted = 0
    freed = 0
    for target in targets:
        freed += _entry_size(target)
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink(missing_ok=True)
        deleted += 1
    prune_empty_dirs(qdir)
    return {"deleted": deleted, "freed_bytes": freed}


def rollback_plan(
    plan_id: str,
    *,
    backup_dir: str | Path,
    quarantine_dir: str | Path | None = None,
    db_path: str | Path | None = None,
) -> dict[str, Any]:
    """按备份 manifest 逆序回滚一次已执行的整理计划（不覆盖已有文件）。"""
    base = Path(backup_dir)
    manifest_path = next((p for p in base.rglob(f"{plan_id}.json") if p.is_file()), None)
    if manifest_path is None:
        raise FileNotFoundError(f"未找到计划备份清单：{plan_id}")
    plan = Plan.from_dict(json.loads(manifest_path.read_text(encoding="utf-8")))
    qdir = Path(quarantine_dir) if quarantine_dir else None
    day = manifest_path.parent.name

    reverted = 0
    skipped = 0
    failed: list[dict[str, str]] = []
    path_map: dict[str, str] = {}

    for act in reversed(plan.actions):
        if act.op in ("move", "rename", "adopt", "ingest") and act.src and act.dst:
            src = Path(act.src)
            dst = Path(act.dst)
            if not dst.exists() or src.exists():
                skipped += 1
                continue
            try:
                move_file(dst, src)
                path_map[str(dst)] = str(src)
                reverted += 1
            except Exception as exc:  # noqa: BLE001
                failed.append({"path": str(dst), "reason": f"{exc.__class__.__name__}: {exc}"})
        elif act.op == "quarantine" and qdir is not None and act.src:
            src = Path(act.src)
            q_cand = qdir / day / src.name
            if not q_cand.exists() or src.exists():
                skipped += 1
                continue
            try:
                if q_cand.is_dir():
                    src.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(q_cand), str(src))
                else:
                    move_file(q_cand, src)
                path_map[str(q_cand)] = str(src)
                reverted += 1
            except Exception as exc:  # noqa: BLE001
                failed.append({"path": str(q_cand), "reason": f"{exc.__class__.__name__}: {exc}"})

    db_stats = sync_db_paths(db_path, path_map)
    return {
        "plan_id": plan_id,
        "reverted": reverted,
        "skipped": skipped,
        "failed": failed,
        "db": db_stats,
    }


_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")
_LATIN_WORD_RE = re.compile(r"[a-z]{3,}", re.I)
_FOLDER_YEAR_RE = re.compile(r"(?:^|[\s.(_\[（【-])((?:19|20)\d{2})(?:$|[\s.)_\]）】-])")


def _extract_folder_year(folder_name: str) -> str:
    matches = _FOLDER_YEAR_RE.findall(str(folder_name or ""))
    return matches[-1] if matches else ""


def _year_conflict(folder_name: str, nfo_year: str) -> str:
    fy = _extract_folder_year(folder_name)
    ny = str(nfo_year or "").strip()[:4]
    if fy.isdigit() and ny.isdigit() and abs(int(fy) - int(ny)) >= 2:
        return f"年份冲突（目录 {fy} vs NFO {ny}）"
    return ""


def _name_overlap(folder_name: str, title: str, orig_title: str) -> bool:
    f_low = folder_name.lower()
    for cand in (title, orig_title):
        c = str(cand or "").strip().lower()
        if not c:
            continue
        if c in f_low or f_low in c:
            return True
        f_toks = set(_TOKEN_RE.findall(f_low))
        c_toks = set(_TOKEN_RE.findall(c))
        if f_toks and c_toks and (f_toks & c_toks):
            return True
        # 2字中文片段任意命中即视为可能匹配（降低误报）
        c_zh = "".join(re.findall(r"[\u4e00-\u9fff]", c))
        f_zh = "".join(re.findall(r"[\u4e00-\u9fff]", f_low))
        if len(c_zh) >= 2 and len(f_zh) >= 2:
            for i in range(len(c_zh) - 1):
                if c_zh[i : i + 2] in f_zh:
                    return True
    # 跨语种对照容错：纯英文/罗马音目录名 + 中/日文原产作品（标题与原名均含 CJK，如罗马音番剧或英文译名华语片）
    # 欧美片原名通常不含 CJK（如 Inception vs Interstellar），仍会正常检出错刮
    if not _CJK_RE.search(folder_name):
        if _CJK_RE.search(title) and (not orig_title or _CJK_RE.search(orig_title)):
            return True
    return False


def health_check_library(
    db_path: str | Path | None,
    library_id: str | None = None,
    *,
    exclude_jav: bool = False,
) -> dict[str, Any]:
    """媒体库体检：检出 NFO 身份疑似错配、同片/同剧重复卡片、缺海报条目。"""
    p = Path(str(db_path or ""))
    if not p.is_file():
        return {"mismatched_nfo": [], "duplicate_groups": [], "missing_poster": [], "total_checked": 0}
    conn = open_sqlite(p, timeout=20.0)
    try:
        lib_cats = {
            str(r["library_id"]): str(r["category"] or "").lower()
            for r in conn.execute("SELECT library_id, category FROM movie_libraries")
        }
        sql = """
            SELECT m.movie_id, m.library_id, m.title, m.original_title, m.year, m.folder_path,
                   m.primary_video_path, m.poster_path, m.nfo_path, m.file_size, m.resolution_tier,
                   m.video_files_json, m.category_override,
                   (SELECT COUNT(*) FROM watch_history w WHERE w.movie_id = m.movie_id) AS watch_count,
                   (SELECT COALESCE(MAX(w.position_sec), 0) FROM watch_history w WHERE w.movie_id = m.movie_id) AS max_pos
            FROM movies m
        """
        params: tuple[Any, ...] = ()
        if library_id:
            sql += " WHERE m.library_id = ?"
            params = (library_id,)
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    mismatched: list[dict[str, Any]] = []
    missing_poster: list[dict[str, Any]] = []
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    checked = 0

    for r in rows:
        cat = str(r["category_override"] or lib_cats.get(str(r["library_id"]), "movie")).lower()
        if exclude_jav and (cat == "jav" or lib_cats.get(str(r["library_id"])) == "jav"):
            continue
        checked += 1
        fp = Path(str(r["folder_path"] or ""))
        fname = fp.name
        title = str(r["title"] or "").strip()
        orig = str(r["original_title"] or "").strip()
        poster = str(r["poster_path"] or "").strip()
        if not poster or not Path(poster).is_file():
            missing_poster.append(
                {"movie_id": r["movie_id"], "library_id": r["library_id"], "title": title or fname, "folder_path": str(fp)}
            )

        # NFO 身份错配检测：有 NFO 且非 JAV，检出年份硬冲突（差>=2年）或同语种目录名与片名无交集
        if cat != "jav" and r["nfo_path"] and title and fname:
            # 跳过纯 Season 命名目录（如 `S01 黑白版`）
            if not re.match(r"^(?:S\d+|Season\s*\d+|Specials)\b", fname, re.I):
                yr_err = _year_conflict(fname, str(r["year"] or ""))
                name_err = "" if _name_overlap(fname, title, orig) else "目录名与片名无交集"
                reason = yr_err or name_err
                if reason:
                    mismatched.append(
                        {
                            "movie_id": r["movie_id"],
                            "library_id": r["library_id"],
                            "folder_name": fname,
                            "folder_path": str(fp),
                            "title": title,
                            "original_title": orig,
                            "year": r["year"] or "",
                            "reason": reason,
                        }
                    )

        # 重复卡片归组：JAV 按标准化番号，非 JAV 按标准化标题+年份（或无年份时按标题）
        vids = []
        try:
            vids = json.loads(r["video_files_json"] or "[]")
        except ValueError:
            vids = []
        pv = str(r["primary_video_path"] or "")
        ext = Path(pv).suffix.lower() if pv else ""
        card_info = {
            "movie_id": r["movie_id"],
            "library_id": r["library_id"],
            "category": cat,
            "title": title or fname,
            "year": r["year"] or "",
            "folder_path": str(fp),
            "episode_count": len(vids),
            "file_size": int(r["file_size"] or 0),
            "ext": ext,
            "resolution_tier": r["resolution_tier"] or "",
            "watch_count": int(r["watch_count"] or 0),
            "max_pos_sec": round(float(r["max_pos"] or 0), 1),
            "has_poster": bool(poster and Path(poster).is_file()),
        }
        if cat == "jav":
            parsed = parse_jav(fname) or parse_jav(orig) or parse_jav(title)
            gkey = f"jav:{parsed[1]}" if parsed else ""
        else:
            norm = normalize_show_key(title)
            gkey = f"{cat}:{norm}" if norm else ""
        if gkey:
            groups[gkey].append(card_info)

    dup_groups = [
        {"key": k, "title": items[0]["title"], "count": len(items), "items": sorted(items, key=lambda x: -x["file_size"])}
        for k, items in sorted(groups.items())
        if len(items) > 1
    ]
    return {
        "total_checked": checked,
        "mismatched_nfo": mismatched,
        "duplicate_groups": dup_groups,
        "missing_poster_count": len(missing_poster),
        "missing_poster": missing_poster[:80],
    }


def quarantine_movie_card(
    db_path: str | Path | None,
    movie_id: int,
    *,
    quarantine_dir: str | Path,
    backup_dir: str | Path | None = None,
    exclude_jav: bool = False,
) -> dict[str, Any]:
    """将重复影片/剧集卡片对应的目录或单视频安全移入隔离区，并记录可还原清单。"""
    p = Path(str(db_path or ""))
    if not p.is_file():
        raise FileNotFoundError("数据库不存在")
    conn = open_sqlite(p, timeout=20.0)
    try:
        row = conn.execute(
            "SELECT movie_id, library_id, title, folder_path, primary_video_path, category_override FROM movies WHERE movie_id=?",
            (movie_id,),
        ).fetchone()
        if row is None:
            raise FileNotFoundError(f"影片卡片不存在：{movie_id}")
        lib_row = conn.execute(
            "SELECT root_path, category FROM movie_libraries WHERE library_id=?",
            (row["library_id"],),
        ).fetchone()
        if exclude_jav and (
            str(row["category_override"] or "").lower() == "jav"
            or (lib_row and str(lib_row["category"] or "").lower() == "jav")
        ):
            raise FileNotFoundError(f"影片卡片不存在：{movie_id}")
    finally:
        conn.close()

    src = Path(str(row["folder_path"] or ""))
    if not src.exists():
        raise FileNotFoundError(f"路径不存在：{src}")
    # 防护：绝不允许把整个媒体库根目录移进隔离区
    if lib_row and src.resolve() == Path(str(lib_row["root_path"])).resolve():
        raise ValueError("该条目指向媒体库根目录，拒绝整库隔离")

    day = utc_now_iso()[:10].replace("-", "")
    q_base = Path(quarantine_dir) / day / "cards"
    q_base.mkdir(parents=True, exist_ok=True)
    dst = q_base / src.name
    idx = 1
    while dst.exists():
        dst = q_base / f"{src.stem}-{idx}{src.suffix}"
        idx += 1
    if src.is_dir():
        shutil.move(str(src), str(dst))
    else:
        move_file(src, dst)

    if backup_dir:
        bdir = Path(backup_dir) / day
        bdir.mkdir(parents=True, exist_ok=True)
        mpath = bdir / f"card-{movie_id}-{utc_now_iso().replace(':', '')[-6:]}.json"
        mpath.write_text(
            json.dumps(
                {
                    "kind": "quarantine_card",
                    "movie_id": movie_id,
                    "title": row["title"],
                    "src": str(src),
                    "dst": str(dst),
                    "created_at": utc_now_iso(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    conn = open_sqlite(p, timeout=20.0)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        with conn:
            if "watch_history" in tables:
                conn.execute("DELETE FROM watch_history WHERE movie_id=?", (movie_id,))
            if "playlist_items" in tables:
                conn.execute("DELETE FROM playlist_items WHERE movie_id=?", (movie_id,))
            conn.execute("DELETE FROM movies WHERE movie_id=?", (movie_id,))
    finally:
        conn.close()
    return {
        "movie_id": movie_id,
        "title": row["title"],
        "from": str(src),
        "to": str(dst),
        "library_id": row["library_id"],
    }

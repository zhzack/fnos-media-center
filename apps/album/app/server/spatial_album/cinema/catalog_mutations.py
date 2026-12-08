"""Catalog metadata updates, category switches, deletions, and scrape resets."""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import stat
from typing import Any
import xml.etree.ElementTree as ET

from media_core.titles import strip_ad_prefix
from spatial_album.cinema.parsing import (
    FANART_NAMES,
    LANDSCAPE_IMAGE_EXTS,
    POSTER_NAMES,
    SUBTITLE_CLEAN_EXTS,
    _find_season_poster,
    _normalize_collection_name,
    _parse_season_dir,
    _utc_now,
)

logger = logging.getLogger("spatial_album.movies")

def update_movie_metadata(store: Any, movie_id: int, meta: dict[str, Any]) -> dict[str, Any]:
    """Persist freshly scraped NFO/poster/fanart fields back into `movies` row without leaving stale artwork."""
    now = _utc_now()
    with store._lock, store._connect() as conn:
        row = conn.execute("SELECT * FROM movies WHERE movie_id = ?", (movie_id,)).fetchone()
        if not row:
            return {}

        # Drop any cached ffmpeg frame thumbnail so updated artwork is never bypassed
        if row["primary_video_path"]:
            vkey = hashlib.sha1(str(row["primary_video_path"]).encode("utf-8")).hexdigest()
            cached_thumb = store.thumbs_dir / f"{vkey}.jpg"
            if cached_thumb.is_file():
                try:
                    cached_thumb.unlink()
                except OSError:
                    pass

        raw_folder = Path(str(row["folder_path"] or ""))
        is_dir = raw_folder.is_dir()
        new_poster = str(meta.get("poster_path") or "")
        new_fanart = str(meta.get("fanart_path") or "")
        new_year = str(meta.get("year") or "")

        seasons_list = []
        try:
            seasons_list = json.loads(row["seasons_json"] or "[]")
        except Exception:
            seasons_list = []
        if seasons_list and is_dir:
            refreshed_seasons = []
            for s in seasons_list:
                sn = int(s.get("season", 1))
                sdir = None
                for entry in raw_folder.iterdir():
                    if entry.is_dir() and _parse_season_dir(entry.name, raw_folder.name) == sn:
                        sdir = entry
                        break
                refreshed_seasons.append({
                    **s,
                    "year": new_year or s.get("year", ""),
                    "poster_path": _find_season_poster(raw_folder, sdir, sn, new_poster),
                })
            seasons_json = json.dumps(refreshed_seasons, ensure_ascii=False)
        else:
            seasons_json = row["seasons_json"] or "[]"

        conn.execute(
            """
            UPDATE movies SET
                title = ?, original_title = ?, year = ?, rating = ?, runtime_min = ?,
                plot = ?, genres_json = ?, country = ?, director = ?, actors_json = ?,
                poster_path = ?, fanart_path = ?, nfo_path = ?, seasons_json = ?,
                collection_name = ?, updated_at = ?
            WHERE movie_id = ?
            """,
            (
                meta["title"], meta.get("original_title", ""), new_year,
                float(meta.get("rating") or 0), int(meta.get("runtime_min") or 0),
                meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                meta.get("country", ""), meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                new_poster, new_fanart,
                meta.get("nfo_path", ""), seasons_json,
                _normalize_collection_name(meta.get("collection_name", "")), now, movie_id,
            ),
        )
    return store.get_movie(movie_id) or {}

def patch_movie_extra_metadata(store: Any,
    movie_id: int,
    *,
    country: str = "",
    collection_name: str = "",
) -> dict[str, Any] | None:
    """Non-destructively backfill `<country>` and `<set><name>` into existing NFO & DB row."""
    clean_country = str(country or "").strip()
    clean_coll = _normalize_collection_name(collection_name)
    if not clean_country and not clean_coll:
        return store.get_movie(movie_id)
    now = _utc_now()
    with store._lock, store._connect() as conn:
        row = conn.execute("SELECT * FROM movies WHERE movie_id = ?", (movie_id,)).fetchone()
        if not row:
            return None
        final_country = clean_country or str(row["country"] or "")
        final_coll = clean_coll or str(row["collection_name"] or "")
        nfo_str = str(row["nfo_path"] or "")
        if nfo_str and Path(nfo_str).is_file():
            try:
                nfo_p = Path(nfo_str)
                tree = ET.parse(nfo_p)
                root = tree.getroot()
                if clean_country and not root.findall("country"):
                    for part in [c.strip() for c in clean_country.split(",") if c.strip()]:
                        ET.SubElement(root, "country").text = part
                if clean_coll and root.find("set") is None:
                    set_el = ET.SubElement(root, "set")
                    ET.SubElement(set_el, "name").text = clean_coll
                tree.write(nfo_p, encoding="utf-8", xml_declaration=True)
            except Exception as exc:
                logger.debug("Backfill NFO XML patch failed for %s: %s", nfo_str, exc)

        conn.execute(
            "UPDATE movies SET country = ?, collection_name = ?, updated_at = ? WHERE movie_id = ?",
            (final_country, final_coll, now, movie_id),
        )
    return store.get_movie(movie_id)

def set_movie_category(store: Any, movie_id: int, category: str) -> dict[str, Any] | None:
    clean = category.strip().lower()
    if clean not in ("", "movie", "series", "anime", "jav"):
        raise ValueError(f"Unsupported category: {category}")
    now = _utc_now()
    with store._lock, store._connect() as conn:
        cur = conn.execute(
            "UPDATE movies SET category_override = ?, updated_at = ? WHERE movie_id = ?",
            (clean, now, movie_id),
        )
        if cur.rowcount == 0:
            return None
    return store.get_movie(movie_id)

def delete_movie(store: Any, movie_id: int, *, delete_files: bool = False) -> dict[str, Any]:
    with store._lock, store._connect() as conn:
        row = conn.execute(
            """
            SELECT m.*, ml.root_path AS lib_root
            FROM movies m
            JOIN movie_libraries ml ON ml.library_id = m.library_id
            WHERE m.movie_id = ?
            """,
            (movie_id,),
        ).fetchone()
        if not row:
            raise FileNotFoundError("影片不存在")

        folder_str = str(row["folder_path"])
        removed_files: list[str] = []
        if delete_files:
            target = Path(folder_str)
            lib_root = Path(row["lib_root"]).resolve()
            try:
                resolved = target.resolve()
            except OSError:
                resolved = target
            if target.is_dir():
                if resolved == lib_root or lib_root not in resolved.parents:
                    raise PermissionError("拒绝删除影视库根目录")

                def _on_rm_error(func: Any, p: str, _exc: Any) -> None:
                    os.chmod(p, stat.S_IWRITE)
                    func(p)

                shutil.rmtree(target, onerror=_on_rm_error)
                removed_files.append(str(target))
            else:
                candidates: set[Path] = set()
                for vf in json.loads(row["video_files_json"] or "[]"):
                    if vf.get("path"):
                        vp = Path(vf["path"])
                        candidates.add(vp)
                        # Companion subtitles and sidecars in root folder
                        if vp.parent.is_dir():
                            stem_low = vp.stem.lower()
                            for sib in vp.parent.iterdir():
                                if sib.is_file() and sib.stem.lower().startswith(stem_low) and (
                                    sib.suffix.lower() in SUBTITLE_CLEAN_EXTS | LANDSCAPE_IMAGE_EXTS | {".nfo"}
                                ):
                                    candidates.add(sib)
                for k in ("poster_path", "fanart_path", "nfo_path", "primary_video_path"):
                    if row[k]:
                        candidates.add(Path(row[k]))
                for fp in candidates:
                    try:
                        rf = fp.resolve()
                        if fp.is_file() and (lib_root in rf.parents or rf == lib_root):
                            os.chmod(fp, stat.S_IWRITE)
                            fp.unlink()
                            removed_files.append(str(fp))
                    except OSError:
                        continue
        else:
            # 仅从影视墙移除时登记忽略路径，避免下次重新扫描又扫回来
            store._add_ignored_path(folder_str)

        conn.execute("DELETE FROM watch_history WHERE movie_id = ?", (movie_id,))
        conn.execute("DELETE FROM playlist_items WHERE media_kind = 'movie' AND media_id = ?", (movie_id,))
        conn.execute("DELETE FROM movies WHERE movie_id = ?", (movie_id,))
    return {"deleted": True, "movie_id": movie_id, "deleted_files": delete_files, "removed_paths": removed_files}

def relocate_organized_jav(store: Any,
    movie_id: int,
    target_dir: str,
    video_paths: list[str],
    meta: dict[str, Any],
) -> dict[str, Any] | None:
    now = _utc_now()
    vlist = []
    total_size = 0
    for vp in video_paths:
        p = Path(vp)
        if p.is_file():
            sz = p.stat().st_size
            total_size += sz
            vlist.append({"name": p.name, "path": str(p), "size": sz})
    primary_vp = vlist[0]["path"] if vlist else ""
    with store._lock, store._connect() as conn:
        conn.execute(
            """
            UPDATE movies SET
                folder_path = ?, title = ?, original_title = ?, year = ?, rating = ?,
                runtime_min = ?, plot = ?, genres_json = ?, director = ?, actors_json = ?,
                poster_path = COALESCE(NULLIF(?, ''), poster_path),
                fanart_path = COALESCE(NULLIF(?, ''), fanart_path),
                nfo_path = ?, video_files_json = ?, primary_video_path = ?, file_size = ?,
                category_override = 'jav', updated_at = ?
            WHERE movie_id = ?
            """,
            (
                target_dir,
                meta.get("title", ""), meta.get("original_title", ""), meta.get("year", ""),
                float(meta.get("rating") or 0), int(meta.get("runtime_min") or 0),
                meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                meta.get("poster_path", ""), meta.get("fanart_path", ""),
                meta.get("nfo_path", ""), json.dumps(vlist, ensure_ascii=False), primary_vp,
                total_size, now, movie_id,
            ),
        )
    return store.get_movie(movie_id)

def remove_movie_episode(store: Any,
    movie_id: int,
    *,
    video_path: str,
    delete_file: bool = False,
) -> dict[str, Any]:
    with store._lock, store._connect() as conn:
        row = conn.execute(
            "SELECT m.*, ml.root_path AS lib_root FROM movies m JOIN movie_libraries ml ON ml.library_id = m.library_id WHERE m.movie_id = ?",
            (movie_id,),
        ).fetchone()
        if not row:
            raise FileNotFoundError("影片不存在")
        videos = json.loads(row["video_files_json"] or "[]")
        kept = [v for v in videos if v.get("path") != video_path]
        if len(kept) == len(videos):
            raise FileNotFoundError("未找到指定分集文件")

        if delete_file:
            vp = Path(video_path)
            lib_root = Path(row["lib_root"]).resolve()
            if vp.is_file() and (lib_root in vp.resolve().parents):
                os.chmod(vp, stat.S_IWRITE)
                vp.unlink()

        conn.execute("DELETE FROM playlist_items WHERE media_kind = 'movie' AND media_id = ? AND video_path = ?", (movie_id, video_path))

        if not kept:
            if not delete_file:
                store._add_ignored_path(str(row["folder_path"]))
            conn.execute("DELETE FROM watch_history WHERE movie_id = ?", (movie_id,))
            conn.execute("DELETE FROM movies WHERE movie_id = ?", (movie_id,))
            return {"movie_deleted": True, "movie": None}

        total_sz = sum(int(v.get("size") or 0) for v in kept)
        primary_vp = kept[0]["path"]
        now = _utc_now()
        conn.execute(
            "UPDATE movies SET video_files_json = ?, primary_video_path = ?, file_size = ?, updated_at = ? WHERE movie_id = ?",
            (json.dumps(kept, ensure_ascii=False), primary_vp, total_sz, now, movie_id),
        )
    return {"movie_deleted": False, "movie": store.get_movie(movie_id)}

def set_user_marks(store: Any,
    movie_id: int,
    *,
    liked: bool | None = None,
    watched: bool | None = None,
    user_rating: float | None = None,
) -> dict[str, Any] | None:
    """Update user preference marks: liked, manual watched flag, and personal rating (0-10)."""
    now = _utc_now()
    with store._lock, store._connect() as conn:
        row = conn.execute("SELECT * FROM movies WHERE movie_id = ?", (movie_id,)).fetchone()
        if not row:
            return None

        sets: list[str] = []
        vals: list[Any] = []
        if liked is not None:
            sets.append("liked = ?")
            vals.append(1 if liked else 0)
        if user_rating is not None:
            clean_score = round(max(0.0, min(10.0, float(user_rating))), 1)
            sets.append("user_rating = ?")
            vals.append(clean_score)
        if sets:
            sets.append("updated_at = ?")
            vals.append(now)
            vals.append(movie_id)
            conn.execute(f"UPDATE movies SET {', '.join(sets)} WHERE movie_id = ?", tuple(vals))

        if watched is not None:
            wh = conn.execute("SELECT * FROM watch_history WHERE movie_id = ?", (movie_id,)).fetchone()
            if wh:
                conn.execute(
                    "UPDATE watch_history SET completed = ?, last_watched_at = ? WHERE movie_id = ?",
                    (1 if watched else 0, now if watched else wh["last_watched_at"], movie_id),
                )
            elif watched:
                vpath = str(row["primary_video_path"] or "")
                conn.execute(
                    """
                    INSERT INTO watch_history (movie_id, video_path, position_sec, duration_sec, completed, last_watched_at)
                    VALUES (?, ?, 0, 0, 1, ?)
                    """,
                    (movie_id, vpath, now),
                )
    return store.get_movie(movie_id)

def clear_scrape_metadata(store: Any, movie_id: int, *, clear_artwork: bool = True) -> dict[str, Any] | None:
    """Remove wrongly scraped NFO/artwork metadata and restore original file-based title/info."""
    with store._lock, store._connect() as conn:
        row = conn.execute(
            "SELECT m.*, ml.root_path AS lib_root FROM movies m JOIN movie_libraries ml ON ml.library_id = m.library_id WHERE m.movie_id = ?",
            (movie_id,),
        ).fetchone()
        if not row:
            return None

        raw_folder = Path(str(row["folder_path"] or ""))
        lib_root = Path(str(row["lib_root"] or "")).resolve()
        primary_vp = Path(str(row["primary_video_path"] or ""))
        is_root_file = raw_folder.is_file() or (primary_vp.name != "" and raw_folder == primary_vp)
        folder = raw_folder.parent if is_root_file else raw_folder
        p_stem = primary_vp.stem if primary_vp.name else raw_folder.stem

        # Remove NFO files safely
        nfo_candidates: list[Path] = []
        if row["nfo_path"]:
            nfo_candidates.append(Path(row["nfo_path"]))
        if folder.is_dir():
            if p_stem:
                nfo_candidates.append(folder / f"{p_stem}.nfo")
            if not is_root_file:
                nfo_candidates.extend([folder / "movie.nfo", folder / "tvshow.nfo"])

        for np in nfo_candidates:
            try:
                rp = np.resolve()
                if np.is_file() and (lib_root in rp.parents or rp.parent == lib_root):
                    np.unlink()
            except OSError:
                pass

        if clear_artwork:
            art_candidates: list[Path] = []
            for col in ("poster_path", "fanart_path"):
                if row[col]:
                    art_candidates.append(Path(row[col]))
            if folder.is_dir():
                if p_stem:
                    for suffix_tag in ("poster", "fanart"):
                        for ext in (".jpg", ".jpeg", ".png", ".webp"):
                            art_candidates.append(folder / f"{p_stem}-{suffix_tag}{ext}")
                    art_candidates.append(folder / f"{p_stem}.jpg")
                if not is_root_file:
                    for cname in (*POSTER_NAMES, *FANART_NAMES):
                        art_candidates.append(folder / cname)
            for ap in art_candidates:
                try:
                    rp = ap.resolve()
                    if ap.is_file() and (lib_root in rp.parents or rp.parent == lib_root):
                        ap.unlink()
                except OSError:
                    pass

            # Also clear cached ffmpeg video-frame poster so it can rebuild cleanly if desired
            if row["primary_video_path"]:
                vkey = hashlib.sha1(str(row["primary_video_path"]).encode("utf-8")).hexdigest()
                cached_poster = store.thumbs_dir / f"{vkey}.jpg"
                if cached_poster.is_file():
                    try:
                        cached_poster.unlink()
                    except OSError:
                        pass

        if is_root_file:
            raw_title = strip_ad_prefix(raw_folder.stem or primary_vp.stem) or str(movie_id)
            raw_year = re.search(r"\((\d{4})\)", raw_folder.stem).group(1) if re.search(r"\((\d{4})\)", raw_folder.stem) else ""
        else:
            raw_title = strip_ad_prefix(re.sub(r"\(\d{4}\)$", "", raw_folder.name).strip()) or strip_ad_prefix(primary_vp.stem) or raw_folder.name
            raw_year = re.search(r"\((\d{4})\)", raw_folder.name).group(1) if re.search(r"\((\d{4})\)", raw_folder.name) else ""

        now = _utc_now()
        conn.execute(
            """
            UPDATE movies SET
                title = ?, original_title = '', year = ?, rating = 0, runtime_min = 0,
                plot = '', genres_json = '[]', country = '', collection_name = '', director = '', actors_json = '[]',
                poster_path = '', fanart_path = '', nfo_path = '', category_override = '',
                updated_at = ?
            WHERE movie_id = ?
            """,
            (raw_title, raw_year, now, movie_id),
        )
    return store.get_movie(movie_id)

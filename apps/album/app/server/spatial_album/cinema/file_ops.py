"""Movie filename cleanup and replacement file operations."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import shutil
from typing import Any
import uuid

from media_core.titles import strip_ad_prefix, suggest_clean_video_filename
from spatial_album.thumbs import VIDEO_EXTS
from spatial_album.cinema.parsing import (
    LANDSCAPE_IMAGE_EXTS,
    SUBTITLE_CLEAN_EXTS,
    _natural_key,
    _parse_episode_info,
    _utc_now,
)

logger = logging.getLogger("spatial_album.movies")

def clean_movie_filenames(store: Any, movie_id: int) -> dict[str, Any] | None:
    """Strip ad/domain prefixes from video filenames (and matching subtitles/sidecars) on disk."""
    with store._lock, store._connect() as conn:
        row = conn.execute(
            "SELECT m.*, ml.root_path AS lib_root FROM movies m JOIN movie_libraries ml ON ml.library_id = m.library_id WHERE m.movie_id = ?",
            (movie_id,),
        ).fetchone()
        if not row:
            return None

        lib_root = Path(str(row["lib_root"] or "")).resolve()
        raw_folder = Path(str(row["folder_path"] or ""))
        videos = json.loads(row["video_files_json"] or "[]")
        if not videos:
            return {"renamed_count": 0, "movie": store.get_movie(movie_id)}

        is_root_file = raw_folder.is_file() or (
            len(videos) == 1 and str(raw_folder) == str(videos[0].get("path") or "")
        )
        renamed_count = 0
        new_videos: list[dict[str, Any]] = []
        new_folder_path = str(row["folder_path"])
        new_poster = str(row["poster_path"] or "")
        new_fanart = str(row["fanart_path"] or "")
        new_nfo = str(row["nfo_path"] or "")
        old_to_new: dict[str, str] = {}

        for v in videos:
            vp = Path(str(v.get("path") or ""))
            if not vp.is_file():
                new_videos.append(v)
                continue
            try:
                rvp = vp.resolve()
                if lib_root not in rvp.parents and rvp.parent != lib_root:
                    new_videos.append(v)
                    continue
            except OSError:
                new_videos.append(v)
                continue

            clean_name = suggest_clean_video_filename(vp.name)
            if clean_name == vp.name or not clean_name:
                new_videos.append(v)
                continue

            dst_vp = vp.parent / clean_name
            if dst_vp.exists():
                new_videos.append(v)
                continue

            old_stem = vp.stem
            new_stem = dst_vp.stem
            vp.rename(dst_vp)
            renamed_count += 1
            old_to_new[str(vp)] = str(dst_vp)
            new_videos.append({**v, "name": dst_vp.name, "path": str(dst_vp), "size": int(v.get("size") or 0)})

            # Rename companion subtitles and root-file sidecars sharing the old stem
            for sibling in list(dst_vp.parent.iterdir()):
                if not sibling.is_file() or sibling == dst_vp:
                    continue
                sib_low = sibling.name.lower()
                if not sib_low.startswith(old_stem.lower()):
                    continue
                ext_low = sibling.suffix.lower()
                if ext_low in SUBTITLE_CLEAN_EXTS or (
                    is_root_file and (ext_low == ".nfo" or ext_low in LANDSCAPE_IMAGE_EXTS)
                ):
                    tail = sibling.stem[len(old_stem) :]
                    dst_sib = dst_vp.parent / f"{new_stem}{tail}{sibling.suffix}"
                    if not dst_sib.exists():
                        try:
                            sibling.rename(dst_sib)
                            if str(sibling) == new_poster:
                                new_poster = str(dst_sib)
                            if str(sibling) == new_fanart:
                                new_fanart = str(dst_sib)
                            if str(sibling) == new_nfo:
                                new_nfo = str(dst_sib)
                        except OSError:
                            pass

            if is_root_file and str(vp) == str(raw_folder):
                new_folder_path = str(dst_vp)

        if renamed_count > 0:
            primary_vp = new_videos[0]["path"]
            now = _utc_now()
            clean_title = str(row["title"] or "")
            if not new_nfo:
                clean_title = strip_ad_prefix(clean_title) or Path(primary_vp).stem

            conn.execute(
                """
                UPDATE movies SET
                    folder_path = ?, title = ?, video_files_json = ?, primary_video_path = ?,
                    poster_path = ?, fanart_path = ?, nfo_path = ?, updated_at = ?
                WHERE movie_id = ?
                """,
                (
                    new_folder_path,
                    clean_title,
                    json.dumps(new_videos, ensure_ascii=False),
                    primary_vp,
                    new_poster,
                    new_fanart,
                    new_nfo,
                    now,
                    movie_id,
                ),
            )
            for old_p, new_p in old_to_new.items():
                conn.execute(
                    "UPDATE watch_history SET video_path = ? WHERE movie_id = ? AND video_path = ?",
                    (new_p, movie_id, old_p),
                )
                conn.execute(
                    "UPDATE playlist_items SET video_path = ? WHERE media_kind = 'movie' AND media_id = ? AND video_path = ?",
                    (new_p, movie_id, old_p),
                )
    return {"renamed_count": renamed_count, "movie": store.get_movie(movie_id)}

def discover_video_files(paths: list[str], fallback_dir: str = "") -> list[Path]:
    found: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path) -> None:
        try:
            if not p.is_file():
                return
            if p.suffix.lower() not in VIDEO_EXTS or p.name.startswith("."):
                return
            if p.stat().st_size <= 0:
                return
            key = str(p.resolve())
            if key not in seen:
                seen.add(key)
                found.append(p)
        except OSError:
            pass

    for raw in paths:
        if not raw:
            continue
        p = Path(raw)
        if p.is_file():
            _add(p)
        elif p.is_dir():
            for r, _, fnames in os.walk(p):
                for fn in fnames:
                    _add(Path(r) / fn)

    if not found and fallback_dir:
        fdir = Path(fallback_dir)
        if fdir.is_dir():
            for r, _, fnames in os.walk(fdir):
                for fn in fnames:
                    _add(Path(r) / fn)

    found.sort(key=lambda x: x.stat().st_size if x.is_file() else 0, reverse=True)
    return found

def replace_movie_videos(store: Any, movie_id: int, new_video_paths: list[str | Path]) -> dict[str, Any]:
    """Safely replace an existing movie's video file(s), backing up old files and preserving metadata & watch history."""
    valid_new = store._discover_video_files([str(p) for p in new_video_paths])
    if not valid_new:
        raise FileNotFoundError("未找到可用于替换的有效新视频文件")

    with store._lock, store._connect() as conn:
        row = conn.execute(
            "SELECT m.*, ml.root_path AS lib_root, ml.category AS lib_category FROM movies m "
            "JOIN movie_libraries ml ON ml.library_id = m.library_id WHERE m.movie_id = ?",
            (movie_id,),
        ).fetchone()
        if not row:
            raise FileNotFoundError("目标本地影片不存在")

        raw_folder = Path(str(row["folder_path"] or ""))
        old_videos = json.loads(row["video_files_json"] or "[]")
        is_root_file = raw_folder.is_file() or (
            len(old_videos) == 1 and str(raw_folder) == str(old_videos[0].get("path") or "")
        )
        target_dir = raw_folder.parent if is_root_file else raw_folder
        target_dir.mkdir(parents=True, exist_ok=True)

        ts_tag = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        backup_dir = store.replaced_backup_dir / f"movie_{movie_id}_{ts_tag}"
        backup_dir.mkdir(parents=True, exist_ok=True)

        # Step 1: Move existing video file(s) safely into replaced_backup/
        backed_up: list[str] = []
        old_primary_stem = Path(str(row["primary_video_path"] or "")).stem
        for ov in old_videos:
            op = Path(str(ov.get("path") or ""))
            if op.is_file():
                dst_bak = backup_dir / op.name
                if dst_bak.exists():
                    dst_bak = backup_dir / f"{op.stem}_{uuid.uuid4().hex[:6]}{op.suffix}"
                shutil.move(str(op), str(dst_bak))
                backed_up.append(str(dst_bak))

        # Step 2: Move new video file(s) into the movie's target folder
        placed_videos: list[dict[str, Any]] = []
        lib_cat = str(row["category_override"] or row["lib_category"] or "movie").lower()
        allow_bare = len(valid_new) > 1 or lib_cat in ("anime", "series", "tv")
        total_size = 0
        for src_vp in valid_new:
            dst_vp = target_dir / src_vp.name
            if dst_vp.exists() and dst_vp.resolve() != src_vp.resolve():
                dst_vp = target_dir / f"{src_vp.stem}_{ts_tag}{src_vp.suffix}"
            if dst_vp.resolve() != src_vp.resolve():
                shutil.move(str(src_vp), str(dst_vp))
            sz = int(dst_vp.stat().st_size)
            total_size += sz
            s_num, ep_num = _parse_episode_info(dst_vp.name, 1, allow_bare=allow_bare)
            placed_videos.append({
                "name": dst_vp.name,
                "path": str(dst_vp),
                "size": sz,
                "season": s_num,
                "episode": ep_num,
            })

        placed_videos.sort(key=lambda v: (int(v.get("season") or 1), int(v.get("episode") or 99999), _natural_key(v["name"])))
        new_primary = placed_videos[0]["path"]
        new_primary_stem = Path(new_primary).stem
        new_folder_path = new_primary if (is_root_file and len(placed_videos) == 1) else str(target_dir)
        new_poster = str(row["poster_path"] or "")
        new_fanart = str(row["fanart_path"] or "")
        new_nfo = str(row["nfo_path"] or "")

        # Keep root-file sidecars (.nfo / -poster.jpg / -fanart.jpg) linked to the new video stem
        if is_root_file and old_primary_stem and new_primary_stem != old_primary_stem:
            for col_name, cur_val in (("nfo_path", new_nfo), ("poster_path", new_poster), ("fanart_path", new_fanart)):
                if not cur_val:
                    continue
                sp = Path(cur_val)
                if sp.is_file() and sp.parent == target_dir and sp.stem.lower().startswith(old_primary_stem.lower()):
                    tail = sp.stem[len(old_primary_stem) :]
                    dst_sidecar = target_dir / f"{new_primary_stem}{tail}{sp.suffix}"
                    if not dst_sidecar.exists():
                        try:
                            sp.rename(dst_sidecar)
                            if col_name == "nfo_path":
                                new_nfo = str(dst_sidecar)
                            elif col_name == "poster_path":
                                new_poster = str(dst_sidecar)
                            else:
                                new_fanart = str(dst_sidecar)
                        except OSError:
                            pass

        res_t, dyn_r, aud_s = store._extract_tech_specs(Path(new_primary), f"{row['title']} {Path(new_primary).name}")
        now = _utc_now()
        conn.execute(
            """
            UPDATE movies SET
                folder_path = ?, video_files_json = ?, primary_video_path = ?, file_size = ?,
                resolution_tier = ?, dynamic_range = ?, audio_spec = ?,
                poster_path = ?, fanart_path = ?, nfo_path = ?, updated_at = ?
            WHERE movie_id = ?
            """,
            (
                new_folder_path,
                json.dumps(placed_videos, ensure_ascii=False),
                new_primary,
                total_size,
                res_t,
                dyn_r,
                aud_s,
                new_poster,
                new_fanart,
                new_nfo,
                now,
                movie_id,
            ),
        )
        conn.execute(
            "UPDATE watch_history SET video_path = ? WHERE movie_id = ?",
            (new_primary, movie_id),
        )

    return {
        "ok": True,
        "movie": store.get_movie(movie_id),
        "backup_dir": str(backup_dir),
        "backed_up_files": backed_up,
        "replaced_count": len(placed_videos),
    }

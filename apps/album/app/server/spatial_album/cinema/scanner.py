"""Movie library directory scanner and metadata ingestion."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import time
from typing import Any

from media_core.titles import is_promo_ad_filename, strip_ad_prefix
from spatial_album.thumbs import VIDEO_EXTS
from spatial_album.cinema.parsing import (
    FANART_NAMES,
    IGNORED_DIRS_LOW as _IGNORED_DIRS_LOW,
    POSTER_NAMES,
    _CONTAINER_DIR_NAMES,
    _EP_CODE_RE,
    _MULTI_DISC_RE,
    _clean_dir_token,
    _extract_sequel_base,
    _find_season_poster,
    _find_sidecar,
    _natural_key,
    _normalize_collection_name,
    _parse_episode_info,
    _parse_nfo,
    _parse_season_dir,
    _to_season_int,
    _utc_now,
)

logger = logging.getLogger("spatial_album.movies")

_INCOMPLETE_MARKERS = (".aria2", ".!qb", ".part", ".crdownload")
_SPARSE_ZERO_CHECK_MIN_BYTES = 10 * 1024 * 1024
_AD_PROMO_MAX_BYTES = 50 * 1024 * 1024


def _is_incomplete_video(vp: Path) -> bool:
    """Detect unfinished download placeholders, AppleDouble junk, or small BT promo-ad stubs."""
    if vp.name.startswith("._"):
        return True
    s = str(vp)
    for suf in _INCOMPLETE_MARKERS:
        if os.path.isfile(s + suf) or os.path.isfile(str(vp.parent) + suf):
            return True
    try:
        sz = vp.stat().st_size
        if sz <= 0:
            return True
        if sz < _AD_PROMO_MAX_BYTES and is_promo_ad_filename(vp.name):
            return True
        if sz >= _SPARSE_ZERO_CHECK_MIN_BYTES:
            with vp.open("rb") as fh:
                head = fh.read(64)
            if not head or head == b"\x00" * len(head):
                return True
    except OSError:
        return True
    return False

def rescan_movies(store: Any, library_id: str | None = None, progress_cb: Any = None) -> dict[str, Any]:
    """Scan movie libraries, aggregate TV seasons/episodes, index technical specs, and sync DB."""
    t0 = time.monotonic()
    with store._lock, store._connect() as conn:
        if library_id:
            libs = conn.execute("SELECT * FROM movie_libraries WHERE library_id = ?", (library_id,)).fetchall()
        else:
            libs = conn.execute("SELECT * FROM movie_libraries").fetchall()
        cached_specs = {
            r["folder_path"]: (
                r["primary_video_path"],
                int(r["file_size"] or 0),
                r["resolution_tier"],
                r["dynamic_range"],
                r["audio_spec"],
            )
            for r in conn.execute(
                "SELECT folder_path, primary_video_path, file_size, resolution_tier, dynamic_range, audio_spec FROM movies"
            ).fetchall()
        }

    logger.info("Movie scan started: %d target libraries (library_id=%s)", len(libs), library_id or "all")
    if progress_cb:
        progress_cb(0, max(1, len(libs)), f"准备扫描 {len(libs)} 个影视库...")

    now = _utc_now()
    seen_folders: set[str] = set()
    ignored_paths = store._load_ignored_paths()
    upserted = 0
    scanned_libs: list[str] = []

    def _get_specs(key_path: str, p_video: str, tot_sz: int, hint: str) -> tuple[str, str, str]:
        prev = cached_specs.get(key_path)
        if prev and prev[0] == p_video and prev[1] == tot_sz and prev[2]:
            return prev[2], prev[3], prev[4]
        return store._extract_tech_specs(Path(p_video), hint)

    records: list[tuple[Any, ...]] = []
    for idx_l, lib in enumerate(libs):
        lid = lib["library_id"]
        lib_cat = str(lib["category"] or "movie").lower()
        # 下载目录是"收件箱"，不是成品库：没整理完/识别不确定的文件不能上墙
        if lib_cat == "downloads":
            continue
        root = Path(lib["root_path"])
        if not root.is_dir():
            continue
        scanned_libs.append(lid)
        if progress_cb:
            progress_cb(idx_l, len(libs), f"正在扫描影视库 [{lib['label']}] ({root})...")
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in _IGNORED_DIRS_LOW and not d.startswith(".")]
            dpath = Path(dirpath)

            parsed_subs: list[tuple[str, int]] = []
            if dpath != root:
                for d in dirnames:
                    sn = _parse_season_dir(d, dpath.name)
                    if sn is not None:
                        parsed_subs.append((d, sn))
                # If parent has named Season 2+ subdirs (e.g. `Yuru Camp/Yuru Camp Season 2`),
                # also fold a same-name child (`Yuru Camp/Yuru Camp`) as Season 1!
                if any(s > 0 for _, s in parsed_subs):
                    p_tok = _clean_dir_token(dpath.name)
                    matched_names = {n for n, _ in parsed_subs}
                    for d in dirnames:
                        if d not in matched_names and p_tok and _clean_dir_token(d) == p_tok:
                            parsed_subs.append((d, 1))

            season_subdirs = sorted(parsed_subs, key=lambda x: (x[1], _natural_key(x[0])))
            is_show_root = dpath != root and (
                (dpath / "tvshow.nfo").is_file() or len(season_subdirs) > 0
            )

            vids = sorted(
                [
                    f
                    for f in filenames
                    if not f.startswith(".")
                    and Path(f).suffix.lower() in VIDEO_EXTS
                    and not _is_incomplete_video(dpath / f)
                ],
                key=_natural_key,
            )

            # Decide whether loose video files in `dpath` should be indexed individually by file path
            # instead of collapsing under `dpath.name` (e.g. library root OR category container folders like
            # `/电影/漫威/` holding both `钢铁侠/` subdirs and loose `.mkv` files).
            is_container_dir = False
            if dpath != root and not is_show_root and vids:
                if dirnames:
                    # Any non-ignored subdirectory containing videos or deeper folders means `dpath` is a container
                    for sub in dirnames:
                        sp = dpath / sub
                        try:
                            for child in sp.iterdir():
                                if child.is_dir() or child.suffix.lower() in VIDEO_EXTS:
                                    is_container_dir = True
                                    break
                        except OSError:
                            pass
                        if is_container_dir:
                            break
                if not is_container_dir and lib_cat == "movie" and dpath.name.strip().lower() in _CONTAINER_DIR_NAMES:
                    is_container_dir = True
                if not is_container_dir and lib_cat == "movie" and len(vids) >= 2:
                    # Multiple distinct non-episode, non-multi-disc movie files dropped in one category folder
                    has_ep_or_part = any(
                        _EP_CODE_RE.search(Path(vf).stem) or _MULTI_DISC_RE.search(Path(vf).stem)
                        for vf in vids
                    )
                    if not has_ep_or_part:
                        is_container_dir = True

            # If video files sit directly in root dir or a container/category dir, key each file individually
            if dpath == root or is_container_dir:
                for vname in vids:
                    vp = dpath / vname
                    try:
                        sz = vp.stat().st_size
                    except OSError:
                        continue
                    if sz <= 0 or store._norm_path_key(str(vp)) in ignored_paths:
                        continue
                    nfo = dpath / f"{vp.stem}.nfo"
                    meta = _parse_nfo(nfo) if nfo.is_file() else {}
                    poster = _find_sidecar(dpath, vp.stem, (), "poster")
                    fanart = _find_sidecar(dpath, vp.stem, (), "fanart")
                    s_num, ep_num = _parse_episode_info(vname, 1, allow_bare=(lib_cat != "movie"))
                    vf = {"name": vname, "path": str(vp), "size": sz, "season": s_num, "episode": ep_num}
                    res_t, dyn_r, aud_s = _get_specs(str(vp), str(vp), sz, f"{meta.get('title', '')} {vname}")
                    seen_folders.add(str(vp))
                    records.append((
                        lid, str(vp), meta.get("title") or strip_ad_prefix(vp.stem), meta.get("original_title", ""),
                        meta.get("year", ""), meta.get("rating", 0.0), meta.get("runtime_min", 0),
                        meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                        meta.get("country", ""), meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                        poster, fanart, str(nfo) if nfo.is_file() else "",
                        json.dumps([vf], ensure_ascii=False), str(vp), sz, now,
                        res_t, dyn_r, aud_s, "[]", _normalize_collection_name(meta.get("collection_name", "")),
                    ))
                continue

            if is_show_root:
                if store._norm_path_key(dirpath) in ignored_paths:
                    dirnames[:] = []
                    continue
                all_vids: list[dict[str, Any]] = []
                season_dirs_map: dict[int, Path] = {}
                total_size = 0

                for vname in vids:
                    vp = dpath / vname
                    try:
                        sz = vp.stat().st_size
                    except OSError:
                        continue
                    if sz > 0:
                        s_num, ep_num = _parse_episode_info(vname, 1)
                        total_size += sz
                        all_vids.append({"name": vname, "path": str(vp), "size": sz, "season": s_num, "episode": ep_num})

                for sub_name, sub_season in season_subdirs:
                    sdir = dpath / sub_name
                    assert sub_season is not None
                    season_dirs_map.setdefault(sub_season, sdir)
                    for s_root, s_dirs, s_files in os.walk(sdir):
                        s_dirs[:] = [sd for sd in s_dirs if sd.lower() not in _IGNORED_DIRS_LOW and not sd.startswith(".")]
                        cur_s = 0 if (Path(s_root) != sdir and _parse_season_dir(Path(s_root).name) == 0) else sub_season
                        for vf_name in sorted(
                            [
                                f
                                for f in s_files
                                if not f.startswith(".")
                                and Path(f).suffix.lower() in VIDEO_EXTS
                                and not _is_incomplete_video(Path(s_root) / f)
                            ],
                            key=_natural_key,
                        ):
                            vp = Path(s_root) / vf_name
                            try:
                                sz = vp.stat().st_size
                            except OSError:
                                continue
                            if sz > 0:
                                _, ep_num = _parse_episode_info(vf_name, cur_s)
                                total_size += sz
                                all_vids.append({
                                    "name": vf_name,
                                    "path": str(vp),
                                    "size": sz,
                                    "season": cur_s,
                                    "episode": ep_num,
                                })

                # Prune consumed season subdirectories so they are never scanned as separate movie cards
                consumed_subs = {n for n, _ in season_subdirs}
                dirnames[:] = [d for d in dirnames if d not in consumed_subs]

                if not all_vids:
                    continue
                all_vids.sort(key=lambda v: (
                    0 if (1 if v.get("season") is None else int(v["season"])) > 0 else 1,
                    1 if v.get("season") is None else int(v["season"]),
                    99999 if v.get("episode") is None else int(v["episode"]),
                    _natural_key(v["name"]),
                ))
                seen_folders.add(dirpath)

                primary = all_vids[0]
                p_stem = Path(primary["name"]).stem
                nfo_path = dpath / "tvshow.nfo"
                if not nfo_path.is_file():
                    for alt_name in ("movie.nfo", f"{p_stem}.nfo"):
                        alt_nfo = dpath / alt_name
                        if alt_nfo.is_file():
                            nfo_path = alt_nfo
                            break
                if not nfo_path.is_file() and season_dirs_map:
                    pref_seasons = sorted(season_dirs_map, key=lambda k: (0 if k > 0 else 1, k))
                    for sk in pref_seasons:
                        for alt_name in ("tvshow.nfo", "movie.nfo"):
                            cand_nfo = season_dirs_map[sk] / alt_name
                            if cand_nfo.is_file():
                                nfo_path = cand_nfo
                                break
                        if nfo_path.is_file():
                            break
                meta = _parse_nfo(nfo_path) if nfo_path.is_file() else {}
                poster = _find_sidecar(dpath, p_stem, POSTER_NAMES, "poster")
                fanart = _find_sidecar(dpath, p_stem, FANART_NAMES, "fanart")
                if season_dirs_map and (not poster or not fanart):
                    pref_seasons = sorted(season_dirs_map, key=lambda k: (0 if k > 0 else 1, k))
                    for sk in pref_seasons:
                        if not poster:
                            poster = _find_sidecar(season_dirs_map[sk], p_stem, POSTER_NAMES, "poster")
                        if not fanart:
                            fanart = _find_sidecar(season_dirs_map[sk], p_stem, FANART_NAMES, "fanart")
                        if poster and fanart:
                            break
                fallback_name = strip_ad_prefix(re.sub(r"\(\d{4}\)$", "", dpath.name).strip()) or strip_ad_prefix(p_stem)
                clean_title = meta.get("title") or fallback_name
                yr = meta.get("year") or (re.search(r"\((\d{4})\)", dpath.name).group(1) if re.search(r"\((\d{4})\)", dpath.name) else "")

                season_buckets: dict[int, list[dict[str, Any]]] = {}
                for v in all_vids:
                    s_val = 1 if v.get("season") is None else int(v["season"])
                    season_buckets.setdefault(s_val, []).append(v)
                seasons_meta = []
                for s_num in sorted(season_buckets, key=lambda s: (0 if s > 0 else 1, s)):
                    sdir = season_dirs_map.get(s_num)
                    s_yr = yr
                    if sdir and (sdir / "season.nfo").is_file():
                        s_nfo_meta = _parse_nfo(sdir / "season.nfo")
                        s_yr = s_nfo_meta.get("year") or s_yr
                    seasons_meta.append({
                        "season": s_num,
                        "title": "特别篇" if s_num == 0 else f"第 {s_num} 季",
                        "episode_count": len(season_buckets[s_num]),
                        "year": s_yr,
                        "poster_path": _find_season_poster(dpath, sdir, s_num, poster),
                    })

                res_t, dyn_r, aud_s = _get_specs(dirpath, primary["path"], total_size, f"{clean_title} {primary['name']}")
                records.append((
                    lid, dirpath, clean_title, meta.get("original_title", ""),
                    yr, meta.get("rating", 0.0), meta.get("runtime_min", 0),
                    meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                    meta.get("country", ""), meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                    poster, fanart, str(nfo_path) if nfo_path.is_file() else "",
                    json.dumps(all_vids, ensure_ascii=False), primary["path"], total_size, now,
                    res_t, dyn_r, aud_s, json.dumps(seasons_meta, ensure_ascii=False),
                    _normalize_collection_name(meta.get("collection_name", "")),
                ))
                continue

            if not vids:
                continue
            if store._norm_path_key(dirpath) in ignored_paths:
                continue
            valid_vids = []
            total_size = 0
            allow_bare_ep = len(vids) > 1 or lib_cat in ("anime", "series", "tv")
            for vname in vids:
                vp = dpath / vname
                try:
                    sz = vp.stat().st_size
                except OSError:
                    continue
                if sz > 0:
                    s_num, ep_num = _parse_episode_info(vname, 1, allow_bare=allow_bare_ep)
                    total_size += sz
                    valid_vids.append({"name": vname, "path": str(vp), "size": sz, "season": s_num, "episode": ep_num})
            if not valid_vids:
                continue

            seen_folders.add(dirpath)
            valid_vids.sort(key=lambda v: (int(v.get("season") or 1), int(v.get("episode") or 99999), _natural_key(v["name"])))
            primary = valid_vids[0]
            p_stem = Path(primary["name"]).stem
            nfo_path = dpath / "movie.nfo"
            if not nfo_path.is_file():
                for alt_name in (f"{p_stem}.nfo", "tvshow.nfo"):
                    alt_nfo = dpath / alt_name
                    if alt_nfo.is_file():
                        nfo_path = alt_nfo
                        break
            meta = _parse_nfo(nfo_path) if nfo_path.is_file() else {}
            poster = _find_sidecar(dpath, p_stem, POSTER_NAMES, "poster")
            fanart = _find_sidecar(dpath, p_stem, FANART_NAMES, "fanart")
            fallback_name = strip_ad_prefix(re.sub(r"\(\d{4}\)$", "", dpath.name).strip()) or strip_ad_prefix(p_stem)
            clean_title = meta.get("title") or fallback_name
            yr = meta.get("year") or (re.search(r"\((\d{4})\)", dpath.name).group(1) if re.search(r"\((\d{4})\)", dpath.name) else "")

            seasons_meta = []
            if len(valid_vids) > 1 or lib_cat in ("series", "anime"):
                s_buckets: dict[int, int] = {}
                for v in valid_vids:
                    sn = 1 if v.get("season") is None else int(v["season"])
                    s_buckets[sn] = s_buckets.get(sn, 0) + 1
                for sn in sorted(s_buckets, key=lambda s: (0 if s > 0 else 1, s)):
                    seasons_meta.append({
                        "season": sn,
                        "title": "特别篇" if sn == 0 else f"第 {sn} 季",
                        "episode_count": s_buckets[sn],
                        "year": yr,
                        "poster_path": _find_season_poster(dpath, None, sn, poster),
                    })

            res_t, dyn_r, aud_s = _get_specs(dirpath, primary["path"], total_size, f"{clean_title} {primary['name']}")
            records.append((
                lid, dirpath, clean_title, meta.get("original_title", ""),
                yr, meta.get("rating", 0.0), meta.get("runtime_min", 0),
                meta.get("plot", ""), json.dumps(meta.get("genres", []), ensure_ascii=False),
                meta.get("country", ""), meta.get("director", ""), json.dumps(meta.get("actors", []), ensure_ascii=False),
                poster, fanart, str(nfo_path) if nfo_path.is_file() else "",
                json.dumps(valid_vids, ensure_ascii=False), primary["path"], total_size, now,
                res_t, dyn_r, aud_s, json.dumps(seasons_meta, ensure_ascii=False),
                _normalize_collection_name(meta.get("collection_name", "")),
            ))

    # Apply manual cross-folder show merges (e.g. parallel S01/S02 folders combined into one multi-season card)
    merges = store._read_json_dict(store.movie_merges_file)
    if records and merges:
        by_norm: dict[str, int] = {store._norm_path_key(str(rec[1])): idx for idx, rec in enumerate(records)}
        consumed_idxs: set[int] = set()
        for prim_path, sec_list in merges.items():
            p_key = store._norm_path_key(prim_path)
            p_idx = by_norm.get(p_key)
            if p_idx is None or not isinstance(sec_list, list):
                continue
            p_rec = list(records[p_idx])
            p_vids: list[dict[str, Any]] = json.loads(p_rec[15] or "[]")
            p_seasons: list[dict[str, Any]] = json.loads(p_rec[22] or "[]")
            p_total_size = int(p_rec[17] or 0)
            existing_seasons = {
                int(v.get("season")) for v in p_vids if v.get("season") is not None
            }
            next_auto_s = max([s for s in existing_seasons if s > 0], default=1) + 1
            merged_any = False
            for sec_path in sec_list:
                s_key = store._norm_path_key(str(sec_path))
                s_idx = by_norm.get(s_key)
                if s_idx is None or s_idx == p_idx or s_idx in consumed_idxs:
                    continue
                s_rec = records[s_idx]
                s_vids: list[dict[str, Any]] = json.loads(s_rec[15] or "[]")
                if not s_vids:
                    continue
                # Detect season number from folder name or video metadata; assign next_auto_s if colliding
                s_folder_name = Path(str(s_rec[1])).name
                inferred_s = _parse_season_dir(s_folder_name)
                if inferred_s is None:
                    sm = re.search(r"(?:\bS0?(\d{1,2})\b|Season\s*(\d{1,2})|第\s*([一二三四五六七八九十\d]+)\s*季)", s_folder_name, re.I)
                    if sm:
                        inferred_s = _to_season_int(sm.group(1) or sm.group(2) or sm.group(3) or "")
                sec_seasons = {int(v.get("season")) for v in s_vids if v.get("season") is not None}
                reassign_s: int | None = None
                if inferred_s is not None:
                    reassign_s = inferred_s
                elif len(sec_seasons) == 1 and next(iter(sec_seasons)) in existing_seasons:
                    reassign_s = next_auto_s
                    next_auto_s += 1
                for sv in s_vids:
                    item = dict(sv)
                    if reassign_s is not None:
                        item["season"] = reassign_s
                    p_vids.append(item)
                    if item.get("season") is not None:
                        existing_seasons.add(int(item["season"]))
                p_total_size += int(s_rec[17] or 0)
                seen_folders.discard(str(s_rec[1]))
                consumed_idxs.add(s_idx)
                merged_any = True
            if merged_any:
                p_vids.sort(key=lambda v: (
                    0 if (1 if v.get("season") is None else int(v["season"])) > 0 else 1,
                    1 if v.get("season") is None else int(v["season"]),
                    99999 if v.get("episode") is None else int(v["episode"]),
                    _natural_key(str(v.get("name") or "")),
                ))
                old_s_map = {int(s.get("season", 1)): s for s in p_seasons}
                sb: dict[int, int] = {}
                for v in p_vids:
                    sn = 1 if v.get("season") is None else int(v["season"])
                    sb[sn] = sb.get(sn, 0) + 1
                new_seasons = []
                for sn in sorted(sb, key=lambda x: (0 if x > 0 else 1, x)):
                    prev_s = old_s_map.get(sn, {})
                    new_seasons.append({
                        "season": sn,
                        "title": prev_s.get("title") or ("特别篇" if sn == 0 else f"第 {sn} 季"),
                        "episode_count": sb[sn],
                        "year": prev_s.get("year") or p_rec[4],
                        "poster_path": prev_s.get("poster_path") or p_rec[12],
                    })
                p_rec[15] = json.dumps(p_vids, ensure_ascii=False)
                p_rec[16] = p_vids[0]["path"]
                p_rec[17] = p_total_size
                p_rec[22] = json.dumps(new_seasons, ensure_ascii=False)
                records[p_idx] = tuple(p_rec)
        if consumed_idxs:
            records = [r for i, r in enumerate(records) if i not in consumed_idxs]

    # Infer sequel series (e.g. `钢铁侠` + `钢铁侠2` + `钢铁侠3` -> `钢铁侠系列`) when NFO lacks `<set>`
    if records:
        lib_cat_map = {l["library_id"]: str(l["category"] or "movie").lower() for l in libs}
        base_counts: dict[str, int] = {}
        rec_bases: list[str] = []
        for rec in records:
            is_jav_lib = lib_cat_map.get(str(rec[0])) == "jav"
            b = "" if is_jav_lib else _extract_sequel_base(str(rec[2]))
            rec_bases.append(b)
            if b and not rec[23]:
                base_counts[b] = base_counts.get(b, 0) + 1
        for idx_r, rec in enumerate(records):
            if not rec[23]:
                b = rec_bases[idx_r]
                if b and base_counts.get(b, 0) >= 2:
                    records[idx_r] = (*rec[:23], f"{b}系列")

    with store._lock, store._connect() as conn:
        if records:
            conn.executemany(
                """
                INSERT INTO movies (
                    library_id, folder_path, title, original_title, year, rating, runtime_min,
                    plot, genres_json, country, director, actors_json, poster_path, fanart_path, nfo_path,
                    video_files_json, primary_video_path, file_size, updated_at,
                    resolution_tier, dynamic_range, audio_spec, seasons_json, collection_name
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(folder_path) DO UPDATE SET
                    library_id = excluded.library_id,
                    title = excluded.title,
                    original_title = excluded.original_title,
                    year = excluded.year,
                    rating = excluded.rating,
                    runtime_min = excluded.runtime_min,
                    plot = excluded.plot,
                    genres_json = excluded.genres_json,
                    country = excluded.country,
                    director = excluded.director,
                    actors_json = excluded.actors_json,
                    poster_path = excluded.poster_path,
                    fanart_path = excluded.fanart_path,
                    nfo_path = excluded.nfo_path,
                    video_files_json = excluded.video_files_json,
                    primary_video_path = excluded.primary_video_path,
                    file_size = excluded.file_size,
                    resolution_tier = excluded.resolution_tier,
                    dynamic_range = excluded.dynamic_range,
                    audio_spec = excluded.audio_spec,
                    seasons_json = excluded.seasons_json,
                    collection_name = excluded.collection_name,
                    updated_at = CASE
                        WHEN movies.nfo_path != excluded.nfo_path
                          OR movies.poster_path != excluded.poster_path
                          OR movies.fanart_path != excluded.fanart_path
                          OR movies.title != excluded.title
                          OR movies.seasons_json != excluded.seasons_json
                        THEN excluded.updated_at
                        ELSE movies.updated_at
                    END
                """,
                records,
            )
            upserted = len(records)

        if scanned_libs:
            placeholders = ",".join("?" for _ in scanned_libs)
            existing = conn.execute(
                f"SELECT movie_id, folder_path FROM movies WHERE library_id IN ({placeholders})",
                tuple(scanned_libs),
            ).fetchall()
            to_del = [(r["movie_id"],) for r in existing if r["folder_path"] not in seen_folders]
            if to_del:
                conn.executemany("DELETE FROM movies WHERE movie_id = ?", to_del)

        total = conn.execute("SELECT COUNT(*) FROM movies").fetchone()[0]
    logger.info(
        "Movie scan finished in %.2fs: libraries=%s upserted=%d total=%d",
        time.monotonic() - t0,
        scanned_libs,
        upserted,
        int(total),
    )
    return {"scanned_libraries": scanned_libs, "upserted": upserted, "total_movies": int(total)}

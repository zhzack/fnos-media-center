"""Library filesystem scanning, trim.photos metadata sync, and RAW/Live pairing."""

from __future__ import annotations

import fnmatch
import logging
import os
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from media_core.dates import format_date_label, format_month_label, normalize_photo_date
from spatial_album.album_mounts import IGNORED_DIR_NAMES
from spatial_album.thumbs import (
    IMAGE_EXTS,
    LIVE_VIDEO_EXTS,
    RAW_EXTS,
    VIDEO_EXTS,
    _sniff_image_kind,
    probe_image_exif_summary,
    probe_video_summary,
)

logger = logging.getLogger("spatial_album.scanner")

ALL_MEDIA_EXTS = IMAGE_EXTS | RAW_EXTS | VIDEO_EXTS


def _unreadable_media(p: Path, ext: str) -> bool:
    """Whether a still image's container header is unrecognizable.

    Only 32 bytes are read (no decode), so this is cheap enough per scan. RAW
    and video formats use their own probes and are not in the magic-byte table,
    so they must never be filtered here.
    """
    if ext in RAW_EXTS or ext in VIDEO_EXTS or ext in LIVE_VIDEO_EXTS:
        return False
    return _sniff_image_kind(p) in {"empty", "unknown"}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load_trim_metadata_lookup(store: Any) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[tuple[int, str]]]:
    """Optionally load read-only EXIF/GPS/location metadata & albums from fnOS trim.photos photo.db."""
    meta_by_path: dict[str, dict[str, Any]] = {}
    trim_albums: list[dict[str, Any]] = []
    album_links: list[tuple[int, str]] = []
    db_file = store.trim_photos_db
    if not db_file or not db_file.is_file():
        return meta_by_path, trim_albums, album_links
    try:
        src = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=10.0)
        src.row_factory = sqlite3.Row
        for r in src.execute(
            """
            SELECT file_path, width, height, date_time, make, model,
                   fumber, exposure_time, ISO_speed_ratings, focal_length,
                   country_code, city, geo, latitude, longitude
            FROM photo WHERE file_path IS NOT NULL
            """
        ):
            meta_by_path[r["file_path"]] = dict(r)
        for r in src.execute("SELECT id, name FROM user_album"):
            trim_albums.append({"external_id": int(r["id"]), "name": str(r["name"] or f"Album {r['id']}")})
        for r in src.execute(
            """
            SELECT DISTINCT aup.album_id, p.file_path
            FROM album_user_photo aup
            JOIN user_photo up ON up.id = aup.user_photo_id
            JOIN photo p ON p.id = up.photo_id
            WHERE p.file_path IS NOT NULL
            """
        ):
            album_links.append((int(r["album_id"]), str(r["file_path"])))
        src.close()
    except Exception as exc:
        logger.warning("Failed reading trim.photos DB %s: %s", db_file, exc)
    return meta_by_path, trim_albums, album_links


def sync_trim_metadata_only(store: Any) -> dict[str, int]:
    """Fast SQL backfill of location/GPS/EXIF from fnOS trim.photos photo.db without rescanning disk."""
    meta_by_path, trim_albums, album_links = store._load_trim_metadata_lookup()
    updated = 0
    with store._lock, store._connect() as conn:
        if meta_by_path:
            db_rows = conn.execute(
                "SELECT photo_id, file_path FROM photos WHERE file_path IS NOT NULL"
            ).fetchall()
            updates: list[tuple[Any, ...]] = []
            for dr in db_rows:
                tm = meta_by_path.get(dr["file_path"])
                if not tm:
                    continue
                lat_s = str(tm.get("latitude") or "").strip()
                lon_s = str(tm.get("longitude") or "").strip()
                if lat_s in ("0", "0.0", ""):
                    lat_s = ""
                if lon_s in ("0", "0.0", ""):
                    lon_s = ""
                updates.append(
                    (
                        str(tm.get("make") or ""),
                        str(tm.get("model") or ""),
                        str(tm.get("fumber") or ""),
                        str(tm.get("exposure_time") or ""),
                        str(tm.get("ISO_speed_ratings") or ""),
                        str(tm.get("focal_length") or ""),
                        str(tm.get("country_code") or ""),
                        str(tm.get("city") or ""),
                        str(tm.get("geo") or ""),
                        lat_s,
                        lon_s,
                        int(dr["photo_id"]),
                    )
                )
            if updates:
                conn.executemany(
                    """
                    UPDATE photos SET
                        camera_make = COALESCE(NULLIF(?, ''), camera_make),
                        camera_model = COALESCE(NULLIF(?, ''), camera_model),
                        f_number = COALESCE(NULLIF(?, ''), f_number),
                        exposure_time = COALESCE(NULLIF(?, ''), exposure_time),
                        iso = COALESCE(NULLIF(?, ''), iso),
                        focal_length = COALESCE(NULLIF(?, ''), focal_length),
                        country_code = COALESCE(NULLIF(?, ''), country_code),
                        city = COALESCE(NULLIF(?, ''), city),
                        geo_text = COALESCE(NULLIF(?, ''), geo_text),
                        latitude = COALESCE(NULLIF(?, ''), latitude),
                        longitude = COALESCE(NULLIF(?, ''), longitude)
                    WHERE photo_id = ?
                    """,
                    updates,
                )
                updated = len(updates)
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('geo_exif_synced', '1')")
    return {"updated": updated, "trim_records": len(meta_by_path)}


def rescan_libraries(
    store: Any,
    *,
    import_trim_metadata: bool = True,
    probe_exif_for_new: bool = True,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict[str, Any]:
    """Walk enabled libraries without holding DB lock, then commit snapshot fast."""
    t0 = time.monotonic()
    cfg = store.get_settings()
    skip_movie_libs = bool(cfg.get("auto_skip_movie_libs", True))
    exclude_globs = [g.strip() for g in str(cfg.get("album_exclude_globs") or "").split(",") if g.strip()]

    libs = [lib for lib in store.list_libraries() if lib["enabled"] and lib["exists"]]
    logger.info("Album scan started: %d enabled libraries (import_trim=%s, probe_exif=%s)", len(libs), import_trim_metadata, probe_exif_for_new)
    if progress_cb:
        progress_cb(0, max(1, len(libs)), f"准备扫描 {len(libs)} 个相册图库...")
    meta_by_path, trim_albums, album_links = (
        store._load_trim_metadata_lookup() if import_trim_metadata else ({}, [], [])
    )

    with store._lock, store._connect() as conn:
        existing_rows = {
            r["file_path"]: dict(r)
            for r in conn.execute(
                "SELECT photo_id, library_id, file_path, mtime_ns, file_size, trashed, trash_reason, date_time, width, height FROM photos"
            )
        }
        pending_ro_paths = {
            r[0] for r in conn.execute("SELECT file_path FROM ro_pending_deletes")
        }

    # Perform slow filesystem walk & optional EXIF probing OUTSIDE store._lock so API queries stay responsive!
    seen_paths: set[str] = set()
    # Paths present on disk but unusable (0-byte / unrecognizable container).
    # They must not be inserted, and stale rows for them must be pruned.
    invalid_paths: set[str] = set()
    to_insert: list[tuple[Any, ...]] = []
    to_update: list[tuple[Any, ...]] = []
    now = _utc_now_iso()

    movie_roots: list[str] = store._movie_roots() if skip_movie_libs else []

    SCRAPED_ART_NAMES = {
        "poster.jpg", "poster.jpeg", "poster.png",
        "fanart.jpg", "fanart.jpeg", "fanart.png",
        "landscape.jpg", "landscape.png", "folder.jpg", "cover.jpg",
    }

    for idx_lib, lib in enumerate(libs):
        lid = lib["library_id"]
        root_dir = Path(lib["root_path"])
        if progress_cb:
            progress_cb(idx_lib, len(libs), f"正在扫描图库 [{lib['label']}] ({root_dir})...")
        for dirpath, dirnames, filenames in os.walk(root_dir):
            dirnames[:] = [
                d for d in dirnames
                if d not in IGNORED_DIR_NAMES and not d.startswith(".")
                and not any(fnmatch.fnmatch(d.lower(), pat.lower()) for pat in exclude_globs)
            ]
            if any(fnmatch.fnmatch(dirpath.lower(), f"*{pat.lower()}*") for pat in exclude_globs):
                dirnames[:] = []
                continue
            # Skip directories registered as movie libraries or containing movie.nfo
            if skip_movie_libs and any(dirpath == mr or dirpath.startswith(mr.rstrip("/") + "/") for mr in movie_roots):
                dirnames[:] = []
                continue
            has_nfo_here = skip_movie_libs and any(fn.lower().endswith(".nfo") for fn in filenames)
            if has_nfo_here:
                continue
            image_stems = {
                Path(fn).stem.lower()
                for fn in filenames
                if not fn.startswith(".") and Path(fn).suffix.lower() in IMAGE_EXTS
            }
            for fname in filenames:
                if fname.startswith("."):
                    continue
                if fname.lower() in SCRAPED_ART_NAMES or fname.lower().endswith(("-poster.jpg", "-fanart.jpg", "-poster.png", "-fanart.png")):
                    continue
                p = Path(dirpath) / fname
                ext = p.suffix.lower()
                stem_low = p.stem.lower()
                is_live_comp = ext in LIVE_VIDEO_EXTS and stem_low in image_stems
                if ext not in ALL_MEDIA_EXTS and not is_live_comp:
                    continue
                fpath_str = str(p)
                seen_paths.add(fpath_str)
                media_kind = (
                    "live_video"
                    if is_live_comp
                    else ("raw" if ext in RAW_EXTS else ("video" if ext in VIDEO_EXTS else "image"))
                )
                try:
                    st = p.stat()
                except OSError:
                    continue
                if st.st_size <= 0 or _unreadable_media(p, ext):
                    invalid_paths.add(fpath_str)
                    continue
                prev = existing_rows.get(fpath_str)
                if fpath_str in pending_ro_paths:
                    continue
                if prev and prev["trashed"] == 1 and (prev.get("trash_reason") or "") == "readonly_logical":
                    continue
                if prev and prev["trashed"] == 0 and prev["mtime_ns"] == st.st_mtime_ns and prev["file_size"] == st.st_size:
                    continue

                tmeta = meta_by_path.get(fpath_str) or {}
                dt_raw = str(tmeta.get("date_time") or "")
                width = tmeta.get("width")
                height = tmeta.get("height")
                duration_sec = float(tmeta.get("duration_sec") or 0.0)
                make = str(tmeta.get("make") or "")
                cam = str(tmeta.get("model") or "")
                lens = ""
                f_num = str(tmeta.get("fumber") or "")
                exp_t = str(tmeta.get("exposure_time") or "")
                iso_s = str(tmeta.get("ISO_speed_ratings") or "")
                focal = str(tmeta.get("focal_length") or "")
                cc = str(tmeta.get("country_code") or "")
                city = str(tmeta.get("city") or "")
                geo_t = str(tmeta.get("geo") or "")
                lat_s = str(tmeta.get("latitude") or "")
                lon_s = str(tmeta.get("longitude") or "")
                if lat_s in ("0", "0.0"):
                    lat_s = ""
                if lon_s in ("0", "0.0"):
                    lon_s = ""

                if (not dt_raw or not cam) and probe_exif_for_new and media_kind == "image":
                    exif_sum = probe_image_exif_summary(p)
                    dt_raw = dt_raw or exif_sum.get("date_time") or ""
                    width = width or exif_sum.get("width")
                    height = height or exif_sum.get("height")
                    make = make or exif_sum.get("camera_make") or ""
                    cam = cam or exif_sum.get("camera_model") or ""
                    lens = lens or exif_sum.get("lens_model") or ""
                    f_num = f_num or exif_sum.get("f_number") or ""
                    exp_t = exp_t or exif_sum.get("exposure_time") or ""
                    iso_s = iso_s or exif_sum.get("iso") or ""
                    focal = focal or exif_sum.get("focal_length") or ""
                    lat_s = lat_s or exif_sum.get("latitude") or ""
                    lon_s = lon_s or exif_sum.get("longitude") or ""
                elif probe_exif_for_new and media_kind == "video":
                    vsum = probe_video_summary(p)
                    dt_raw = dt_raw or vsum.get("date_time") or ""
                    width = width or vsum.get("width")
                    height = height or vsum.get("height")
                    duration_sec = duration_sec or float(vsum.get("duration_sec") or 0.0)

                ym, pday, skey = normalize_photo_date(dt_raw, fpath_str, fname, mtime_epoch=st.st_mtime)
                if prev is None:
                    to_insert.append(
                        (
                            lid, fpath_str, str(Path(dirpath)), fname, p.stem.lower(), ext, media_kind,
                            st.st_size, st.st_mtime_ns, width, height, duration_sec, dt_raw, ym, pday, skey,
                            make, cam, lens, f_num, exp_t, iso_s, focal, cc, city, geo_t, lat_s, lon_s, now,
                        )
                    )
                else:
                    to_update.append(
                        (
                            lid, st.st_size, st.st_mtime_ns, width, height, duration_sec, dt_raw, ym, pday, skey,
                            make, cam, f_num, exp_t, iso_s, focal, cc, city, geo_t, lat_s, lon_s, now, fpath_str,
                        )
                    )

    active_lib_ids = {lib["library_id"] for lib in libs}
    # Files gone from disk OR still present but unreadable (0-byte / broken header).
    # Pruning only deletes the DB row, never the file, so fixing the file later
    # re-inserts it on the next scan (mtime/size change also refreshes metadata).
    to_prune = [
        (r["photo_id"],)
        for fpath_str, r in existing_rows.items()
        if r["trashed"] == 0
        and r["library_id"] in active_lib_ids
        and (fpath_str not in seen_paths or fpath_str in invalid_paths)
    ]

    with store._lock, store._connect() as conn:
        if to_insert:
            conn.executemany(
                """
                INSERT OR IGNORE INTO photos (
                    library_id, file_path, file_dir, file_name, stem, ext, media_kind,
                    file_size, mtime_ns, width, height, duration_sec, date_time, year_month, photo_day, sort_key,
                    camera_make, camera_model, lens_model, f_number, exposure_time, iso, focal_length,
                    country_code, city, geo_text, latitude, longitude, trashed, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                to_insert,
            )
        if to_update:
            conn.executemany(
                """
                UPDATE photos SET
                    library_id = ?, file_size = ?, mtime_ns = ?, width = COALESCE(?, width),
                    height = COALESCE(?, height), duration_sec = COALESCE(NULLIF(?, 0), duration_sec), date_time = ?, year_month = ?, photo_day = ?,
                    sort_key = ?, camera_make = COALESCE(NULLIF(?, ''), camera_make),
                    camera_model = COALESCE(NULLIF(?, ''), camera_model),
                    f_number = COALESCE(NULLIF(?, ''), f_number),
                    exposure_time = COALESCE(NULLIF(?, ''), exposure_time),
                    iso = COALESCE(NULLIF(?, ''), iso),
                    focal_length = COALESCE(NULLIF(?, ''), focal_length),
                    country_code = COALESCE(NULLIF(?, ''), country_code),
                    city = COALESCE(NULLIF(?, ''), city),
                    geo_text = COALESCE(NULLIF(?, ''), geo_text),
                    latitude = COALESCE(NULLIF(?, ''), latitude),
                    longitude = COALESCE(NULLIF(?, ''), longitude),
                    trashed = 0, trash_path = NULL, updated_at = ?
                WHERE file_path = ?
                """,
                to_update,
            )
        if to_prune:
            conn.executemany("DELETE FROM photos WHERE photo_id = ?", to_prune)

        if trim_albums:
            ext_to_local_id: dict[int, int] = {}
            for ta in trim_albums:
                row = conn.execute(
                    "SELECT album_id FROM albums WHERE source = 'fnos_sync' AND external_id = ?",
                    (ta["external_id"],),
                ).fetchone()
                if row is None:
                    cur = conn.execute(
                        "INSERT INTO albums (name, description, source, external_id, created_at) VALUES (?, '', 'fnos_sync', ?, ?)",
                        (ta["name"], ta["external_id"], now),
                    )
                    ext_to_local_id[ta["external_id"]] = int(cur.lastrowid)
                else:
                    conn.execute(
                        "UPDATE albums SET name = ? WHERE album_id = ?",
                        (ta["name"], row["album_id"]),
                    )
                    ext_to_local_id[ta["external_id"]] = int(row["album_id"])

            path_to_pid = {
                r["file_path"]: int(r["photo_id"])
                for r in conn.execute("SELECT photo_id, file_path FROM photos WHERE trashed = 0")
            }
            link_rows = []
            for ext_aid, fp in album_links:
                aid = ext_to_local_id.get(ext_aid)
                pid = path_to_pid.get(fp)
                if aid and pid:
                    link_rows.append((aid, pid, now))
            if link_rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO album_photos (album_id, photo_id, added_at) VALUES (?, ?, ?)",
                    link_rows,
                )

        store._recompute_raw_pairs_locked(conn)
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('last_scan_at', ?)", (now,))
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('live_photo_scanned', '1')")
        total_active = conn.execute("SELECT COUNT(*) FROM photos WHERE trashed = 0").fetchone()[0]
        hidden_raw = conn.execute(
            "SELECT COUNT(*) FROM photos WHERE trashed = 0 AND media_kind = 'raw' AND has_paired_primary = 1"
        ).fetchone()[0]
        live_pairs = conn.execute(
            "SELECT COUNT(*) FROM photos WHERE trashed = 0 AND has_live_photo = 1"
        ).fetchone()[0]

    elapsed = time.monotonic() - t0
    logger.info(
        "Album scan finished in %.2fs: added=%d updated=%d pruned=%d active=%d paired_raw=%d live=%d",
        elapsed,
        len(to_insert),
        len(to_update),
        len(to_prune),
        int(total_active),
        int(hidden_raw),
        int(live_pairs),
    )
    return {
        "scanned_at": now,
        "added": len(to_insert),
        "updated": len(to_update),
        "pruned": len(to_prune),
        "total_active": int(total_active),
        "paired_raw_hidden": int(hidden_raw),
        "live_photo_count": int(live_pairs),
    }


def recompute_raw_pairs_locked(
    conn: sqlite3.Connection,
    keys: set[tuple[str, str]] | None = None,
) -> None:
    if keys is not None:
        for fdir, stem in keys:
            conn.execute(
                "UPDATE photos SET has_paired_primary = 0, paired_raw_count = 0, has_live_photo = 0 "
                "WHERE file_dir = ? AND stem = ? AND trashed = 0",
                (fdir, stem),
            )
            grp = conn.execute(
                "SELECT photo_id, media_kind FROM photos WHERE file_dir = ? AND stem = ? AND trashed = 0",
                (fdir, stem),
            ).fetchall()
            if not any(g["media_kind"] == "image" for g in grp):
                continue
            raw_ids = [(int(g["photo_id"]),) for g in grp if g["media_kind"] == "raw"]
            live_ids = [(int(g["photo_id"]),) for g in grp if g["media_kind"] == "live_video"]
            if raw_ids or live_ids:
                conn.executemany(
                    "UPDATE photos SET has_paired_primary = 1 WHERE photo_id = ?",
                    raw_ids + live_ids,
                )
            conn.execute(
                "UPDATE photos SET paired_raw_count = ?, has_live_photo = ? "
                "WHERE file_dir = ? AND stem = ? AND trashed = 0 AND media_kind = 'image'",
                (len(raw_ids), 1 if live_ids else 0, fdir, stem),
            )
        return

    conn.execute(
        "UPDATE photos SET has_paired_primary = 0, paired_raw_count = 0, has_live_photo = 0 WHERE trashed = 0"
    )
    primary_keys = {
        (r["file_dir"], r["stem"])
        for r in conn.execute(
            "SELECT DISTINCT file_dir, stem FROM photos WHERE trashed = 0 AND media_kind = 'image'"
        )
    }
    raw_rows = conn.execute(
        "SELECT photo_id, file_dir, stem FROM photos WHERE trashed = 0 AND media_kind = 'raw'"
    ).fetchall()
    raw_counts: dict[tuple[str, str], int] = {}
    paired_ids: list[tuple[int]] = []
    for rr in raw_rows:
        key = (rr["file_dir"], rr["stem"])
        if key in primary_keys:
            paired_ids.append((int(rr["photo_id"]),))
            raw_counts[key] = raw_counts.get(key, 0) + 1

    live_rows = conn.execute(
        "SELECT photo_id, file_dir, stem FROM photos WHERE trashed = 0 AND media_kind = 'live_video'"
    ).fetchall()
    live_keys: set[tuple[str, str]] = set()
    for lr in live_rows:
        key = (lr["file_dir"], lr["stem"])
        if key in primary_keys:
            paired_ids.append((int(lr["photo_id"]),))
            live_keys.add(key)

    if paired_ids:
        conn.executemany("UPDATE photos SET has_paired_primary = 1 WHERE photo_id = ?", paired_ids)
    if raw_counts:
        img_updates: list[tuple[int, str, str]] = [
            (cnt, fdir, stem) for (fdir, stem), cnt in raw_counts.items()
        ]
        conn.executemany(
            "UPDATE photos SET paired_raw_count = ? WHERE trashed = 0 AND media_kind = 'image' AND file_dir = ? AND stem = ?",
            img_updates,
        )
    if live_keys:
        conn.executemany(
            "UPDATE photos SET has_live_photo = 1 WHERE trashed = 0 AND media_kind = 'image' AND file_dir = ? AND stem = ?",
            [(fdir, stem) for fdir, stem in live_keys],
        )

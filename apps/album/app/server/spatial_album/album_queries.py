"""Virtual album, location, timeline, photo listing, EXIF enrichment, and Live Photo queries."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from spatial_album.album_scanner import format_date_label, format_month_label
from spatial_album.thumbs import LIVE_VIDEO_EXTS, probe_image_exif_summary


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_album(store: Any, name: str, description: str = "") -> dict[str, Any]:
    clean = name.strip()
    if not clean:
        raise ValueError("相册名称不能为空")
    now = _utc_now_iso()
    with store._lock, store._connect() as conn:
        cur = conn.execute(
            "INSERT INTO albums (name, description, source, created_at) VALUES (?, ?, 'user', ?)",
            (clean, description.strip(), now),
        )
        row = conn.execute("SELECT * FROM albums WHERE album_id = ?", (cur.lastrowid,)).fetchone()
        d = dict(row)
        d["photo_count"] = 0
        return d


def update_album_membership(store: Any, album_id: int, photo_ids: list[int], action: str = "add") -> dict[str, Any]:
    now = _utc_now_iso()
    with store._lock, store._connect() as conn:
        alb = conn.execute("SELECT album_id FROM albums WHERE album_id = ?", (album_id,)).fetchone()
        if alb is None:
            raise KeyError(f"相册不存在: {album_id}")
        if action == "remove":
            conn.executemany(
                "DELETE FROM album_photos WHERE album_id = ? AND photo_id = ?",
                [(album_id, int(pid)) for pid in photo_ids],
            )
        else:
            conn.executemany(
                "INSERT OR IGNORE INTO album_photos (album_id, photo_id, added_at) VALUES (?, ?, ?)",
                [(album_id, int(pid), now) for pid in photo_ids],
            )
        cnt = conn.execute("SELECT COUNT(*) FROM album_photos WHERE album_id = ?", (album_id,)).fetchone()[0]
    return {"album_id": album_id, "action": action, "photo_count": int(cnt)}


def list_albums(store: Any, *, hide_paired_raw: bool = True) -> list[dict[str, Any]]:
    raw_clause = "AND p.media_kind != 'live_video' " + ("AND p.has_paired_primary = 0" if hide_paired_raw else "")
    with store._lock, store._connect() as conn:
        all_cnt = conn.execute(
            f"SELECT COUNT(*) FROM photos p WHERE p.trashed = 0 {raw_clause}"
        ).fetchone()[0]
        starred_cnt = conn.execute(
            f"SELECT COUNT(*) FROM photos p WHERE p.trashed = 0 AND p.starred = 1 {raw_clause}"
        ).fetchone()[0]

        rows = conn.execute(
            f"""
            SELECT a.album_id, a.name, a.description, a.source, a.created_at,
                   SUM(CASE WHEN p.photo_id IS NOT NULL AND p.trashed = 0 {raw_clause} THEN 1 ELSE 0 END) AS photo_count
            FROM albums a
            LEFT JOIN album_photos ap ON ap.album_id = a.album_id
            LEFT JOIN photos p ON p.photo_id = ap.photo_id
            GROUP BY a.album_id
            ORDER BY (a.source = 'user') DESC, photo_count DESC, a.album_id ASC
            """
        ).fetchall()

    result: list[dict[str, Any]] = [
        {
            "album_id": "all",
            "name": "全部照片",
            "description": "所有已挂载目录中的照片（默认折叠同名 RAW）",
            "source": "system",
            "photo_count": int(all_cnt),
        },
        {
            "album_id": "starred",
            "name": "已收藏照片",
            "description": "手动星标的照片",
            "source": "system",
            "photo_count": int(starred_cnt),
        },
    ]
    for r in rows:
        cnt = int(r["photo_count"] or 0)
        if r["source"] == "fnos_sync" and cnt == 0:
            continue
        result.append(
            {
                "album_id": str(r["album_id"]),
                "name": r["name"],
                "description": r["description"],
                "source": r["source"],
                "photo_count": cnt,
            }
        )
    return result


def build_photo_where(
    *,
    album_id: str | int | None = None,
    year_month: str | None = None,
    photo_day: str | None = None,
    location: str | None = None,
    query: str = "",
    hide_paired_raw: bool = True,
    trashed: bool = False,
    only_with_3d: bool = False,
    only_live: bool = False,
    media_type: str = "all",
    library_id: str | None = None,
    camera_model: str | None = None,
    focal_length: str | None = None,
) -> tuple[str, str, list[Any]]:
    clauses = [f"p.trashed = {1 if trashed else 0}"]
    params: list[Any] = []
    join_sql = ""

    if library_id and library_id != "all":
        clauses.append("p.library_id = ?")
        params.append(library_id)

    aid_str = str(album_id or "").strip()
    if aid_str == "starred":
        clauses.append("p.starred = 1")
    elif aid_str and aid_str not in ("all", "none"):
        try:
            aid_int = int(aid_str)
        except ValueError as exc:
            raise ValueError(f"无效的相册 ID: {album_id}") from exc
        join_sql = "JOIN album_photos ap ON ap.photo_id = p.photo_id"
        clauses.append("ap.album_id = ?")
        params.append(aid_int)

    q_clean = query.strip()
    explicit_album_id_lookup = q_clean.startswith("album:") and q_clean[6:].strip().isdigit()

    clauses.append("p.media_kind != 'live_video'")
    if not trashed and hide_paired_raw and not explicit_album_id_lookup:
        clauses.append("p.has_paired_primary = 0")
    if year_month:
        ym = year_month.strip()
        if len(ym) == 4 and ym.isdigit():
            clauses.append("p.year_month LIKE ?")
            params.append(f"{ym}-%")
        else:
            clauses.append("p.year_month = ?")
            params.append(ym)
    if photo_day:
        clauses.append("p.photo_day = ?")
        params.append(photo_day.strip())
    if location:
        loc = location.strip()
        if loc == "__none__":
            clauses.append("(p.city = '' AND p.geo_text = '' AND p.latitude = '')")
        elif loc == "__has__":
            clauses.append("(p.city != '' OR p.geo_text != '' OR p.latitude != '')")
        else:
            clauses.append("(p.city = ? OR p.geo_text LIKE ?)")
            params.extend([loc, f"%{loc}%"])
    if q_clean:
        if q_clean.startswith("album:") and q_clean[6:].strip().isdigit():
            clauses.append("p.photo_id = ?")
            params.append(int(q_clean[6:].strip()))
        else:
            like = f"%{q_clean}%"
            clauses.append(
                "(p.file_path = ? OR p.file_name LIKE ? OR p.file_dir LIKE ? OR p.file_path LIKE ? OR p.camera_model LIKE ? OR p.city LIKE ? OR p.geo_text LIKE ?)"
            )
            params.extend([q_clean, like, like, like, like, like, like])
    if only_with_3d:
        clauses.append("EXISTS (SELECT 1 FROM artifacts art WHERE art.source_photo_id = p.photo_id)")
    if only_live:
        clauses.append("p.has_live_photo = 1")
    mt = (media_type or "all").strip().lower()
    if mt == "video":
        clauses.append("p.media_kind = 'video'")
    elif mt == "photo":
        clauses.append("p.media_kind IN ('image', 'raw')")
    if camera_model and camera_model.strip():
        clauses.append("p.camera_model = ?")
        params.append(camera_model.strip())
    if focal_length and focal_length.strip():
        clauses.append("p.focal_length = ?")
        params.append(focal_length.strip())

    return join_sql, "WHERE " + " AND ".join(clauses), params


def list_locations(
    store: Any,
    *,
    album_id: str | int | None = None,
    hide_paired_raw: bool = True,
    only_with_3d: bool = False,
    only_live: bool = False,
    media_type: str = "all",
    library_id: str | None = None,
) -> dict[str, Any]:
    join_sql, where_sql, params = store._build_photo_where(
        album_id=album_id,
        hide_paired_raw=hide_paired_raw,
        trashed=False,
        only_with_3d=only_with_3d,
        only_live=only_live,
        media_type=media_type,
        library_id=library_id,
    )
    with store._lock, store._connect() as conn:
        rows = conn.execute(
            f"""
            SELECT COALESCE(NULLIF(p.city, ''), CASE WHEN p.latitude != '' THEN '仅含坐标' ELSE '' END) AS loc_city,
                   MAX(p.country_code) AS country_code,
                   MAX(p.geo_text) AS sample_geo,
                   AVG(CASE WHEN p.latitude != '' AND CAST(p.latitude AS REAL) != 0 THEN CAST(p.latitude AS REAL) END) AS avg_lat,
                   AVG(CASE WHEN p.longitude != '' AND CAST(p.longitude AS REAL) != 0 THEN CAST(p.longitude AS REAL) END) AS avg_lon,
                   COUNT(DISTINCT p.photo_id) AS cnt
            FROM photos p {join_sql} {where_sql}
            GROUP BY loc_city
            ORDER BY cnt DESC
            """,
            tuple(params),
        ).fetchall()

    locations: list[dict[str, Any]] = []
    total_with_location = 0
    unknown_count = 0
    for r in rows:
        city_lbl = str(r["loc_city"] or "").strip()
        cnt = int(r["cnt"] or 0)
        if not city_lbl:
            unknown_count += cnt
        else:
            total_with_location += cnt
            lat_val = round(float(r["avg_lat"]), 4) if r["avg_lat"] is not None else None
            lon_val = round(float(r["avg_lon"]), 4) if r["avg_lon"] is not None else None
            locations.append(
                {
                    "city": city_lbl,
                    "country_code": r["country_code"] or "",
                    "sample_geo": r["sample_geo"] or city_lbl,
                    "lat": lat_val,
                    "lon": lon_val,
                    "count": cnt,
                }
            )
    return {
        "total_with_location": total_with_location,
        "unknown_count": unknown_count,
        "locations": locations,
    }


def list_timeline(
    store: Any,
    *,
    album_id: str | int | None = None,
    location: str | None = None,
    query: str = "",
    hide_paired_raw: bool = True,
    only_with_3d: bool = False,
    only_live: bool = False,
    media_type: str = "all",
    library_id: str | None = None,
) -> dict[str, Any]:
    join_sql, where_sql, params = store._build_photo_where(
        album_id=album_id,
        location=location,
        query=query,
        hide_paired_raw=hide_paired_raw,
        trashed=False,
        only_with_3d=only_with_3d,
        only_live=only_live,
        media_type=media_type,
        library_id=library_id,
    )
    with store._lock, store._connect() as conn:
        rows = conn.execute(
            f"""
            SELECT p.year_month, COUNT(DISTINCT p.photo_id) AS cnt
            FROM photos p {join_sql} {where_sql}
            GROUP BY p.year_month
            """,
            tuple(params),
        ).fetchall()

    months: list[dict[str, Any]] = []
    unknown_entry: dict[str, Any] | None = None
    years_map: dict[str, dict[str, Any]] = {}
    total = 0

    for r in rows:
        ym = str(r["year_month"] or "unknown")
        cnt = int(r["cnt"] or 0)
        total += cnt
        item = {"year_month": ym, "label": format_month_label(ym), "count": cnt}
        if ym == "unknown":
            unknown_entry = item
        else:
            months.append(item)
            yr = ym[:4]
            if yr not in years_map:
                years_map[yr] = {"year": yr, "label": f"{yr}年", "count": 0, "months": []}
            years_map[yr]["count"] += cnt
            years_map[yr]["months"].append(item)

    months.sort(key=lambda x: x["year_month"], reverse=True)
    for ym_list in years_map.values():
        ym_list["months"].sort(key=lambda x: x["year_month"], reverse=True)
    years = sorted(years_map.values(), key=lambda x: x["year"], reverse=True)
    if unknown_entry:
        months.append(unknown_entry)
        years.append({"year": "unknown", "label": "未知日期", "count": unknown_entry["count"], "months": [unknown_entry]})

    return {"total_photos": total, "years": years, "months": months}


def list_cameras(
    store: Any,
    *,
    album_id: str | int | None = None,
    hide_paired_raw: bool = True,
    media_type: str = "all",
    library_id: str | None = None,
) -> dict[str, Any]:
    """Return EXIF camera model and focal length facets with photo counts."""
    join_sql, where_sql, params = store._build_photo_where(
        album_id=album_id,
        hide_paired_raw=hide_paired_raw,
        trashed=False,
        media_type=media_type,
        library_id=library_id,
    )
    with store._lock, store._connect() as conn:
        cam_rows = conn.execute(
            f"""
            SELECT p.camera_model AS model, COUNT(DISTINCT p.photo_id) AS cnt
            FROM photos p {join_sql} {where_sql} AND p.camera_model != ''
            GROUP BY p.camera_model
            ORDER BY cnt DESC
            LIMIT 60
            """,
            tuple(params),
        ).fetchall()
        fl_rows = conn.execute(
            f"""
            SELECT p.focal_length AS fl, COUNT(DISTINCT p.photo_id) AS cnt
            FROM photos p {join_sql} {where_sql} AND p.focal_length != ''
            GROUP BY p.focal_length
            ORDER BY cnt DESC
            LIMIT 50
            """,
            tuple(params),
        ).fetchall()
    return {
        "cameras": [{"model": str(r["model"]), "count": int(r["cnt"] or 0)} for r in cam_rows],
        "focal_lengths": [{"focal_length": str(r["fl"]), "count": int(r["cnt"] or 0)} for r in fl_rows],
    }


def list_on_this_day(
    store: Any,
    *,
    month_day: str = "",
    hide_paired_raw: bool = True,
    limit: int = 36,
) -> dict[str, Any]:
    """Return photos captured on the same calendar date (or within ±3 days fallback) in prior years."""
    from datetime import timedelta

    now_local = datetime.now()
    if month_day and len(month_day) == 5 and month_day[2] == "-":
        try:
            ref_dt = datetime(now_local.year, int(month_day[:2]), int(month_day[3:]))
        except ValueError:
            ref_dt = now_local
    else:
        ref_dt = now_local
    cur_yr = str(now_local.year)
    exact_md = ref_dt.strftime("%m-%d")
    raw_clause = "AND p.media_kind != 'live_video' " + ("AND p.has_paired_primary = 0" if hide_paired_raw else "")

    def _query_md_list(md_list: list[str]) -> list[sqlite3.Row]:
        or_sql = " OR ".join("p.photo_day LIKE ?" for _ in md_list)
        q_params = [f"%-{md}" for md in md_list] + [f"{cur_yr}-%", max(1, min(limit, 80))]
        with store._lock, store._connect() as conn:
            return conn.execute(
                f"""
                SELECT p.*,
                       (SELECT COUNT(*) FROM artifacts art WHERE art.source_photo_id = p.photo_id) AS artifact_count
                FROM photos p
                WHERE p.trashed = 0 {raw_clause}
                  AND ({or_sql})
                  AND p.photo_day NOT LIKE ?
                ORDER BY p.sort_key DESC, p.photo_id DESC
                LIMIT ?
                """,
                tuple(q_params),
            ).fetchall()

    rows = _query_md_list([exact_md])
    is_nearby = False
    if not rows:
        nearby = [(ref_dt + timedelta(days=d)).strftime("%m-%d") for d in (-3, -2, -1, 1, 2, 3)]
        rows = _query_md_list(nearby)
        is_nearby = bool(rows)

    photos = [store._format_photo_dict(r) for r in rows]
    years_present = sorted({str(p.get("photo_day") or "")[:4] for p in photos if len(str(p.get("photo_day") or "")) >= 4}, reverse=True)
    return {
        "month_day": exact_md,
        "label": f"{ref_dt.month}月{ref_dt.day}日",
        "is_nearby": is_nearby,
        "years": years_present,
        "total": len(photos),
        "photos": photos,
    }


def list_photos(
    store: Any,
    *,
    album_id: str | int | None = None,
    year_month: str | None = None,
    photo_day: str | None = None,
    location: str | None = None,
    query: str = "",
    hide_paired_raw: bool = True,
    trashed: bool = False,
    only_with_3d: bool = False,
    only_live: bool = False,
    media_type: str = "all",
    library_id: str | None = None,
    camera_model: str | None = None,
    focal_length: str | None = None,
    offset: int = 0,
    limit: int = 48,
) -> dict[str, Any]:
    join_sql, where_sql, params = store._build_photo_where(
        album_id=album_id,
        year_month=year_month,
        photo_day=photo_day,
        location=location,
        query=query,
        hide_paired_raw=hide_paired_raw,
        trashed=trashed,
        only_with_3d=only_with_3d,
        only_live=only_live,
        media_type=media_type,
        library_id=library_id,
        camera_model=camera_model,
        focal_length=focal_length,
    )
    clean_limit = max(1, min(limit, 200))
    clean_offset = max(0, offset)

    with store._lock, store._connect() as conn:
        total = conn.execute(
            f"SELECT COUNT(DISTINCT p.photo_id) FROM photos p {join_sql} {where_sql}",
            tuple(params),
        ).fetchone()[0]
        rows = conn.execute(
            f"""
            SELECT p.*,
                   (SELECT COUNT(*) FROM artifacts art WHERE art.source_photo_id = p.photo_id) AS artifact_count
            FROM photos p
            {join_sql}
            {where_sql}
            ORDER BY p.sort_key DESC, p.photo_id DESC
            LIMIT ? OFFSET ?
            """,
            tuple(params + [clean_limit, clean_offset]),
        ).fetchall()

    photos = []
    for r in rows:
        pid = int(r["photo_id"])
        is_live = bool(r["has_live_photo"]) if "has_live_photo" in r.keys() else False
        photos.append(
            {
                "photo_id": pid,
                "library_id": r["library_id"],
                "file_name": r["file_name"],
                "file_path": r["file_path"],
                "file_dir": r["file_dir"],
                "ext": r["ext"],
                "media_kind": r["media_kind"],
                "has_paired_primary": bool(r["has_paired_primary"]),
                "paired_raw_count": int(r["paired_raw_count"] or 0),
                "has_live_photo": is_live,
                "live_video_url": f"/api/v1/photos/{pid}/live" if is_live else None,
                "duration_sec": float(r["duration_sec"] or 0) if "duration_sec" in r.keys() else 0.0,
                "video_url": f"/api/v1/photos/{pid}/video" if r["media_kind"] == "video" else None,
                "file_size": int(r["file_size"] or 0),
                "width": r["width"],
                "height": r["height"],
                "date_time": r["date_time"],
                "year_month": r["year_month"],
                "photo_day": r["photo_day"],
                "date_label": format_date_label(r["photo_day"]),
                "camera_make": r["camera_make"] if "camera_make" in r.keys() else "",
                "camera_model": r["camera_model"],
                "lens_model": r["lens_model"] if "lens_model" in r.keys() else "",
                "f_number": r["f_number"] if "f_number" in r.keys() else "",
                "exposure_time": r["exposure_time"] if "exposure_time" in r.keys() else "",
                "iso": r["iso"] if "iso" in r.keys() else "",
                "focal_length": r["focal_length"] if "focal_length" in r.keys() else "",
                "country_code": r["country_code"] if "country_code" in r.keys() else "",
                "city": r["city"] if "city" in r.keys() else "",
                "geo_text": r["geo_text"] if "geo_text" in r.keys() else "",
                "latitude": r["latitude"] if "latitude" in r.keys() else "",
                "longitude": r["longitude"] if "longitude" in r.keys() else "",
                "starred": bool(r["starred"]),
                "trashed": bool(r["trashed"]),
                "trash_reason": r["trash_reason"] if "trash_reason" in r.keys() else "",
                "artifact_count": int(r["artifact_count"] or 0),
                "thumb_url": f"/api/v1/photos/{pid}/thumb",
                "view_url": f"/api/v1/photos/{pid}/view",
                "original_url": f"/api/v1/photos/{pid}/original",
            }
        )

    next_offset = clean_offset + len(photos)
    return {
        "album_id": str(album_id or "all"),
        "hide_paired_raw": hide_paired_raw,
        "total_photos": int(total),
        "offset": clean_offset,
        "next_offset": next_offset,
        "has_more": next_offset < int(total),
        "limit": clean_limit,
        "photos": photos,
    }


def get_photo(store: Any, photo_id: int) -> dict[str, Any] | None:
    with store._lock, store._connect() as conn:
        row = conn.execute("SELECT * FROM photos WHERE photo_id = ?", (photo_id,)).fetchone()
        return dict(row) if row else None


def enrich_photo_exif(store: Any, photo_id: int) -> dict[str, Any] | None:
    """Lazily probe and persist native EXIF/GPS details for a single photo when opened."""
    rec = store.get_photo(photo_id)
    if rec is None:
        return None
    if rec.get("f_number") or rec.get("latitude") or rec.get("lens_model"):
        return rec
    src = Path(rec["file_path"])
    if not src.is_file() or rec.get("media_kind") == "live_video":
        return rec
    summary = probe_image_exif_summary(src)
    if not summary:
        return rec
    with store._lock, store._connect() as conn:
        conn.execute(
            """
            UPDATE photos SET
                width = COALESCE(?, width),
                height = COALESCE(?, height),
                date_time = COALESCE(NULLIF(?, ''), date_time),
                camera_make = COALESCE(NULLIF(?, ''), camera_make),
                camera_model = COALESCE(NULLIF(?, ''), camera_model),
                lens_model = COALESCE(NULLIF(?, ''), lens_model),
                f_number = COALESCE(NULLIF(?, ''), f_number),
                exposure_time = COALESCE(NULLIF(?, ''), exposure_time),
                iso = COALESCE(NULLIF(?, ''), iso),
                focal_length = COALESCE(NULLIF(?, ''), focal_length),
                latitude = COALESCE(NULLIF(?, ''), latitude),
                longitude = COALESCE(NULLIF(?, ''), longitude)
            WHERE photo_id = ?
            """,
            (
                summary.get("width"),
                summary.get("height"),
                summary.get("date_time") or "",
                summary.get("camera_make") or "",
                summary.get("camera_model") or "",
                summary.get("lens_model") or "",
                summary.get("f_number") or "",
                summary.get("exposure_time") or "",
                summary.get("iso") or "",
                summary.get("focal_length") or "",
                summary.get("latitude") or "",
                summary.get("longitude") or "",
                photo_id,
            ),
        )
        row = conn.execute("SELECT * FROM photos WHERE photo_id = ?", (photo_id,)).fetchone()
        return dict(row) if row else rec


def get_live_video_path(store: Any, photo_id: int) -> Path | None:
    photo = store.get_photo(photo_id)
    if not photo:
        return None
    with store._lock, store._connect() as conn:
        row = conn.execute(
            """
            SELECT file_path, trash_path, trashed FROM photos
            WHERE file_dir = ? AND stem = ? AND media_kind = 'live_video'
            ORDER BY trashed ASC, photo_id ASC LIMIT 1
            """,
            (photo["file_dir"], photo["stem"]),
        ).fetchone()
    if row:
        cand = Path(row["trash_path"] if (row["trashed"] and row["trash_path"]) else row["file_path"])
        if cand.is_file():
            return cand
    fdir = Path(photo["file_dir"])
    if fdir.is_dir():
        target_stem = str(photo["stem"]).lower()
        for child in fdir.iterdir():
            if child.is_file() and child.stem.lower() == target_stem and child.suffix.lower() in LIVE_VIDEO_EXTS:
                return child
    return None


def set_starred(store: Any, photo_ids: list[int], starred: bool = True) -> int:
    with store._lock, store._connect() as conn:
        conn.executemany(
            "UPDATE photos SET starred = ?, updated_at = ? WHERE photo_id = ?",
            [(1 if starred else 0, _utc_now_iso(), int(pid)) for pid in photo_ids],
        )
        return len(photo_ids)


def format_photo_dict(
    r: sqlite3.Row | dict[str, Any],
    *,
    copy_tag: str = "",
    is_suggested_keep: bool = False,
) -> dict[str, Any]:
    pid = int(r["photo_id"])
    is_live = bool(r["has_live_photo"]) if "has_live_photo" in r.keys() else False
    return {
        "photo_id": pid,
        "library_id": r["library_id"],
        "file_name": r["file_name"],
        "file_path": r["file_path"],
        "file_dir": r["file_dir"],
        "stem": r["stem"],
        "ext": r["ext"],
        "media_kind": r["media_kind"],
        "has_paired_primary": bool(r["has_paired_primary"]),
        "paired_raw_count": int(r["paired_raw_count"] or 0),
        "has_live_photo": is_live,
        "live_video_url": f"/api/v1/photos/{pid}/live" if is_live else None,
        "duration_sec": float(r["duration_sec"] or 0) if "duration_sec" in r.keys() else 0.0,
        "video_url": f"/api/v1/photos/{pid}/video" if r["media_kind"] == "video" else None,
        "file_size": int(r["file_size"] or 0),
        "width": r["width"],
        "height": r["height"],
        "date_time": r["date_time"],
        "year_month": r["year_month"],
        "photo_day": r["photo_day"],
        "date_label": format_date_label(r["photo_day"]),
        "camera_make": r["camera_make"] if "camera_make" in r.keys() else "",
        "camera_model": r["camera_model"],
        "content_hash": r["content_hash"] if "content_hash" in r.keys() else "",
        "copy_tag": copy_tag,
        "is_suggested_keep": is_suggested_keep,
        "starred": bool(r["starred"]),
        "trashed": bool(r["trashed"]),
        "thumb_url": f"/api/v1/photos/{pid}/thumb",
        "view_url": f"/api/v1/photos/{pid}/view",
        "original_url": f"/api/v1/photos/{pid}/original",
    }

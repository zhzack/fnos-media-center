"""Duplicate photo detection: sampled quick-hashing and naming-variant grouping."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import Path
from typing import Any

_COPY_SUFFIX_RE = re.compile(
    r"^(.*?)(?:[_\s-]*(?:\(\d+\)|副本|copy|dup)|[_\s-]+(?:\d{1,2}))+$",
    re.IGNORECASE,
)


def parse_name_copy_stem(stem: str) -> tuple[str, str]:
    """Parse stem into `(clean_base, copy_tag)`."""
    m = _COPY_SUFFIX_RE.match(stem)
    if m:
        clean = m.group(1).rstrip(" _-")
        if clean:
            return clean, stem[len(clean):]
    return stem, ""


def compute_quick_hash(file_path: Path, file_size: int) -> str:
    """Compute fast content hash: full MD5 if <= 96KB, or sampled 32KB head/mid/tail MD5."""
    try:
        p = Path(file_path)
        if not p.is_file():
            return ""
        if file_size <= 98304:
            with open(p, "rb") as f:
                return hashlib.md5(f.read()).hexdigest()
        h = hashlib.md5()
        h.update(f"{file_size}:".encode("ascii"))
        with open(p, "rb") as f:
            h.update(f.read(32768))
            f.seek(max(0, (file_size - 32768) // 2))
            h.update(f.read(32768))
            f.seek(max(0, file_size - 32768))
            h.update(f.read(32768))
        return h.hexdigest()
    except OSError:
        return ""


def _format_size_bytes(bytes_num: int) -> str:
    if bytes_num < 1024:
        return f"{bytes_num} B"
    if bytes_num < 1024 * 1024:
        return f"{bytes_num / 1024:.1f} KB"
    if bytes_num < 1024 * 1024 * 1024:
        return f"{bytes_num / (1024 * 1024):.1f} MB"
    return f"{bytes_num / (1024 * 1024 * 1024):.2f} GB"


def _photo_keep_priority(p: dict[str, Any]) -> tuple[int, int, int, int, int, str]:
    is_clean = 1 if not p.get("copy_tag") else 0
    res = int(p.get("width") or 0) * int(p.get("height") or 0)
    size = int(p.get("file_size") or 0)
    has_pair = 1 if (p.get("has_paired_primary") or p.get("has_live_photo") or int(p.get("paired_raw_count") or 0) > 0) else 0
    path_len_penalty = -len(str(p.get("file_path") or ""))
    date_val = str(p.get("sort_key") or p.get("date_time") or "")
    return (is_clean, res, size, has_pair, path_len_penalty, date_val)


def scan_duplicate_hashes(store: Any, batch_size: int = 2000) -> dict[str, Any]:
    """Scan and cache quick hashes for active photos whose file_size collides."""
    with store._lock, store._connect() as conn:
        rows = conn.execute(
            """
            SELECT photo_id, file_path, file_size
            FROM photos
            WHERE trashed = 0 AND file_size > 0 AND (content_hash IS NULL OR content_hash = '')
              AND file_size IN (
                  SELECT file_size FROM photos WHERE trashed = 0 AND file_size > 0 GROUP BY file_size HAVING COUNT(*) > 1
              )
            LIMIT ?
            """,
            (batch_size,),
        ).fetchall()

        updates: list[tuple[str, int]] = []
        for r in rows:
            h = compute_quick_hash(Path(r["file_path"]), int(r["file_size"]))
            if h:
                updates.append((h, int(r["photo_id"])))

        if updates:
            conn.executemany("UPDATE photos SET content_hash = ? WHERE photo_id = ?", updates)

        remaining = conn.execute(
            """
            SELECT COUNT(*)
            FROM photos
            WHERE trashed = 0 AND file_size > 0 AND (content_hash IS NULL OR content_hash = '')
              AND file_size IN (
                  SELECT file_size FROM photos WHERE trashed = 0 AND file_size > 0 GROUP BY file_size HAVING COUNT(*) > 1
              )
            """
        ).fetchone()[0]

    return {
        "scanned": len(updates),
        "remaining": int(remaining),
        "done": int(remaining) == 0,
    }


def find_name_copy_groups(store: Any, conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Find duplicate groups based on naming variants (e.g. _2, - 副本, (1))."""
    rows = conn.execute(
        """
        SELECT *
        FROM photos
        WHERE trashed = 0 AND media_kind != 'live_video'
        """
    ).fetchall()

    by_base: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        stem = str(r["stem"] or "").lower()
        clean_base, tag = parse_name_copy_stem(stem)
        ext = str(r["ext"] or "").lower()
        item = dict(r)
        item["clean_base"] = clean_base
        item["copy_tag"] = tag
        by_base.setdefault((clean_base, ext), []).append(item)

    groups: list[dict[str, Any]] = []
    for (clean_base, ext), plist in by_base.items():
        if len(plist) < 2:
            continue
        if not any(p["copy_tag"] for p in plist):
            continue

        has_base = any(not p["copy_tag"] for p in plist)
        has_explicit_copy_word = any(
            ("副本" in p["copy_tag"] or "copy" in p["copy_tag"].lower() or "dup" in p["copy_tag"].lower())
            for p in plist
        )
        sizes = [int(p["file_size"] or 0) for p in plist]
        has_size_collision = len(sizes) != len(set(sizes))
        days = [p["photo_day"] for p in plist if p.get("photo_day") and p["photo_day"] != "unknown"]
        has_day_match = len(days) != len(set(days))

        if not (has_base or has_explicit_copy_word or has_size_collision or has_day_match):
            continue

        sorted_photos = sorted(plist, key=_photo_keep_priority, reverse=True)
        formatted_photos = [
            store._format_photo_dict(
                p,
                copy_tag=p["copy_tag"],
                is_suggested_keep=(idx == 0),
            )
            for idx, p in enumerate(sorted_photos)
        ]

        tags = {p["copy_tag"] for p in plist if p["copy_tag"]}
        tag_str = ", ".join(sorted(tags))
        reclaimable = sum(int(p["file_size"]) for p in formatted_photos if not p["is_suggested_keep"])
        groups.append(
            {
                "group_id": f"name_{clean_base}_{ext.lstrip('.')}",
                "kind": "name_copy",
                "match_reason": f"衍生副本命名 ({tag_str})",
                "base_stem": clean_base,
                "total_size": sum(int(p["file_size"]) for p in formatted_photos),
                "reclaimable_size": reclaimable,
                "count": len(formatted_photos),
                "photos": formatted_photos,
            }
        )

    groups.sort(key=lambda g: (g["reclaimable_size"], g["count"]), reverse=True)
    return groups


def get_duplicate_summary(store: Any) -> dict[str, Any]:
    with store._lock, store._connect() as conn:
        exact_stats = conn.execute(
            """
            SELECT COUNT(*) AS group_count,
                   COALESCE(SUM(cnt), 0) AS total_files,
                   COALESCE(SUM(sum_sz - max_sz), 0) AS reclaimable_bytes
            FROM (
                SELECT file_size, content_hash, COUNT(*) AS cnt, SUM(file_size) AS sum_sz, MAX(file_size) AS max_sz
                FROM photos
                WHERE trashed = 0 AND file_size > 0 AND content_hash IS NOT NULL AND content_hash != ''
                GROUP BY file_size, content_hash
                HAVING COUNT(*) > 1
            )
            """
        ).fetchone()

        exact_grp_cnt = int(exact_stats["group_count"] or 0)
        exact_dup_files = int(exact_stats["total_files"] or 0)
        exact_reclaimable = int(exact_stats["reclaimable_bytes"] or 0)

        unhashed_cnt = conn.execute(
            """
            SELECT COUNT(*)
            FROM photos
            WHERE trashed = 0 AND file_size > 0 AND (content_hash IS NULL OR content_hash = '')
              AND file_size IN (
                  SELECT file_size FROM photos WHERE trashed = 0 AND file_size > 0 GROUP BY file_size HAVING COUNT(*) > 1
              )
            """
        ).fetchone()[0]

        name_dup_res = store._find_name_copy_groups(conn)
        name_grp_cnt = len(name_dup_res)
        name_dup_files = sum(len(g["photos"]) for g in name_dup_res)
        name_reclaimable = sum(g["reclaimable_size"] for g in name_dup_res)

        all_reclaimable_ids: set[int] = set()
        total_reclaimable_bytes = 0

        exact_rows = conn.execute(
            """
            SELECT p.*
            FROM photos p
            JOIN (
                SELECT file_size, content_hash
                FROM photos
                WHERE trashed = 0 AND file_size > 0 AND content_hash IS NOT NULL AND content_hash != ''
                GROUP BY file_size, content_hash
                HAVING COUNT(*) > 1
            ) dup ON p.file_size = dup.file_size AND p.content_hash = dup.content_hash
            WHERE p.trashed = 0
            """
        ).fetchall()

        exact_map: dict[tuple[int, str], list[sqlite3.Row]] = {}
        for r in exact_rows:
            key = (int(r["file_size"]), str(r["content_hash"]))
            exact_map.setdefault(key, []).append(r)

        for rlist in exact_map.values():
            sorted_r = sorted(rlist, key=lambda x: _photo_keep_priority(dict(x)), reverse=True)
            for r in sorted_r[1:]:
                pid = int(r["photo_id"])
                if pid not in all_reclaimable_ids:
                    all_reclaimable_ids.add(pid)
                    total_reclaimable_bytes += int(r["file_size"])

        for g in name_dup_res:
            for p in g["photos"]:
                if not p["is_suggested_keep"]:
                    pid = int(p["photo_id"])
                    if pid not in all_reclaimable_ids:
                        all_reclaimable_ids.add(pid)
                        total_reclaimable_bytes += int(p["file_size"])

        return {
            "exact_group_count": exact_grp_cnt,
            "exact_duplicate_files": exact_dup_files,
            "exact_reclaimable_bytes": exact_reclaimable,
            "name_copy_group_count": name_grp_cnt,
            "name_copy_duplicate_files": name_dup_files,
            "name_copy_reclaimable_bytes": name_reclaimable,
            "total_group_count": exact_grp_cnt + name_grp_cnt,
            "total_duplicate_files": len(all_reclaimable_ids) + exact_grp_cnt + name_grp_cnt,
            "total_reclaimable_photos": len(all_reclaimable_ids),
            "total_reclaimable_bytes": total_reclaimable_bytes,
            "unhashed_collision_count": int(unhashed_cnt),
        }


def list_duplicates(
    store: Any,
    kind: str = "all",
    offset: int = 0,
    limit: int = 20,
) -> dict[str, Any]:
    """List grouped duplicate photos with keep suggestions and pagination."""
    store.scan_duplicate_hashes(batch_size=100)

    summary = store.get_duplicate_summary()
    all_groups: list[dict[str, Any]] = []

    with store._lock, store._connect() as conn:
        exact_groups: list[dict[str, Any]] = []
        if kind in ("all", "exact"):
            exact_rows = conn.execute(
                """
                SELECT p.*
                FROM photos p
                JOIN (
                    SELECT file_size, content_hash
                    FROM photos
                    WHERE trashed = 0 AND file_size > 0 AND content_hash IS NOT NULL AND content_hash != ''
                    GROUP BY file_size, content_hash
                    HAVING COUNT(*) > 1
                ) dup ON p.file_size = dup.file_size AND p.content_hash = dup.content_hash
                WHERE p.trashed = 0
                ORDER BY p.file_size DESC
                """
            ).fetchall()

            exact_map: dict[tuple[int, str], list[sqlite3.Row]] = {}
            for r in exact_rows:
                key = (int(r["file_size"]), str(r["content_hash"]))
                exact_map.setdefault(key, []).append(r)

            for (fsize, fhash), rlist in exact_map.items():
                if len(rlist) < 2:
                    continue
                p_dicts = []
                for r in rlist:
                    d = dict(r)
                    _, tag = parse_name_copy_stem(str(d.get("stem") or "").lower())
                    d["copy_tag"] = tag
                    p_dicts.append(d)

                sorted_dicts = sorted(p_dicts, key=_photo_keep_priority, reverse=True)
                formatted_photos = [
                    store._format_photo_dict(
                        d,
                        copy_tag=d["copy_tag"],
                        is_suggested_keep=(idx == 0),
                    )
                    for idx, d in enumerate(sorted_dicts)
                ]
                reclaimable = sum(p["file_size"] for p in formatted_photos if not p["is_suggested_keep"])
                has_copy_tags = any(p["copy_tag"] for p in formatted_photos)
                reason = (
                    f"文件大小与哈希完全一致 ({_format_size_bytes(fsize)})，含副本命名"
                    if has_copy_tags
                    else f"文件大小与哈希完全一致 ({_format_size_bytes(fsize)})"
                )
                exact_groups.append(
                    {
                        "group_id": f"exact_{fsize}_{fhash[:12]}",
                        "kind": "exact",
                        "match_reason": reason,
                        "base_stem": formatted_photos[0]["stem"],
                        "total_size": fsize * len(formatted_photos),
                        "reclaimable_size": reclaimable,
                        "count": len(formatted_photos),
                        "photos": formatted_photos,
                    }
                )

        name_groups: list[dict[str, Any]] = []
        if kind in ("all", "name_copy"):
            name_groups = store._find_name_copy_groups(conn)

        if kind == "exact":
            all_groups = exact_groups
        elif kind == "name_copy":
            all_groups = name_groups
        else:
            exact_photo_id_sets = [
                {p["photo_id"] for p in eg["photos"]}
                for eg in exact_groups
            ]
            filtered_name_groups = [
                ng for ng in name_groups
                if not any({p["photo_id"] for p in ng["photos"]}.issubset(eset) for eset in exact_photo_id_sets)
            ]
            all_groups = exact_groups + filtered_name_groups

    all_groups.sort(key=lambda g: (g["reclaimable_size"], g["count"]), reverse=True)

    clean_limit = max(1, min(limit, 500))
    clean_offset = max(0, offset)
    page_groups = all_groups[clean_offset : clean_offset + clean_limit]
    has_more = (clean_offset + len(page_groups)) < len(all_groups)

    return {
        "summary": summary,
        "total_groups": len(all_groups),
        "kind": kind,
        "offset": clean_offset,
        "limit": clean_limit,
        "has_more": has_more,
        "next_offset": clean_offset + len(page_groups),
        "groups": page_groups,
    }


def collect_redundant_photo_ids(store: Any, kind: str = "all") -> dict[str, Any]:
    """Collect ALL redundant duplicate photo IDs across the entire DB while protecting every group's suggested keep."""
    clean_kind = kind if kind in ("all", "exact", "name_copy") else "all"
    redundant_ids: list[int] = []
    redundant_set: set[int] = set()
    protected_keep_ids: set[int] = set()
    reclaimable_bytes = 0
    group_count = 0

    with store._lock, store._connect() as conn:
        if clean_kind in ("all", "exact"):
            exact_rows = conn.execute(
                """
                SELECT p.*
                FROM photos p
                JOIN (
                    SELECT file_size, content_hash
                    FROM photos
                    WHERE trashed = 0 AND file_size > 0 AND content_hash IS NOT NULL AND content_hash != ''
                    GROUP BY file_size, content_hash
                    HAVING COUNT(*) > 1
                ) dup ON p.file_size = dup.file_size AND p.content_hash = dup.content_hash
                WHERE p.trashed = 0
                ORDER BY p.file_size DESC
                """
            ).fetchall()

            exact_map: dict[tuple[int, str], list[dict[str, Any]]] = {}
            for r in exact_rows:
                d = dict(r)
                _, tag = parse_name_copy_stem(str(d.get("stem") or "").lower())
                d["copy_tag"] = tag
                exact_map.setdefault((int(r["file_size"]), str(r["content_hash"])), []).append(d)

            for rlist in exact_map.values():
                if len(rlist) < 2:
                    continue
                group_count += 1
                sorted_dicts = sorted(rlist, key=_photo_keep_priority, reverse=True)
                protected_keep_ids.add(int(sorted_dicts[0]["photo_id"]))
                for d in sorted_dicts[1:]:
                    pid = int(d["photo_id"])
                    if pid not in redundant_set:
                        redundant_set.add(pid)
                        redundant_ids.append(pid)
                        reclaimable_bytes += int(d.get("file_size") or 0)

        if clean_kind in ("all", "name_copy"):
            name_groups = store._find_name_copy_groups(conn)
            for grp in name_groups:
                photos = grp.get("photos") or []
                if len(photos) < 2:
                    continue
                keep_photo = next((p for p in photos if p.get("is_suggested_keep")), photos[0])
                keep_id = int(keep_photo["photo_id"])
                # Never mark every photo in a group redundant; only resolve name_copy group if its keeper survives
                if keep_id in redundant_set:
                    continue
                protected_keep_ids.add(keep_id)
                added_in_grp = False
                for p in photos:
                    pid = int(p["photo_id"])
                    if pid == keep_id or pid in protected_keep_ids or pid in redundant_set:
                        continue
                    redundant_set.add(pid)
                    redundant_ids.append(pid)
                    reclaimable_bytes += int(p.get("file_size") or 0)
                    added_in_grp = True
                if added_in_grp:
                    group_count += 1

    return {
        "kind": clean_kind,
        "photo_ids": redundant_ids,
        "group_count": group_count,
        "reclaimable_bytes": reclaimable_bytes,
    }

"""Online watch history persistence (cross-device resume) and local library resolution."""

from __future__ import annotations

from typing import Any

from spatial_album.cinema.parsing import _utc_now


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        v = float(val)
        return v if v >= 0 else default
    except (TypeError, ValueError):
        return default


def _safe_int(val: Any, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def list_online_history(store: Any, *, exclude_jav: bool = False, limit: int = 60) -> list[dict[str, Any]]:
    """List recent online watched entries sorted by recency, live-annotated with local library status."""
    with store._lock:
        raw = store._read_json_dict(store.online_history_file)
        items = raw.get("items") if isinstance(raw.get("items"), list) else []
        cleaned = [dict(x) for x in items if isinstance(x, dict) and str(x.get("media_key") or "").strip()]
    cleaned.sort(key=lambda x: str(x.get("last_watched_at") or ""), reverse=True)
    cleaned = cleaned[: max(1, min(100, int(limit or 60)))]

    local_idx = store._local_title_index(exclude_jav=exclude_jav)
    out: list[dict[str, Any]] = []
    for item in cleaned:
        mid = store._match_in_local(str(item.get("title") or ""), str(item.get("original_title") or ""), local_idx)
        out.append({**item, "in_library": mid is not None, "local_movie_id": mid})
    return out


def save_online_history(store: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """Upsert online playback progress and per-episode progress map."""
    media_key = str(payload.get("media_key") or "").strip()
    title = str(payload.get("title") or "").strip()
    if not media_key or not title:
        raise ValueError("media_key 与 title 不能为空")

    pos = _safe_float(payload.get("position_sec"))
    dur = _safe_float(payload.get("duration_sec"))
    completed_raw = payload.get("completed")
    is_done = bool(completed_raw) if completed_raw is not None else (dur > 0 and pos >= dur * 0.92)
    now = _utc_now()

    with store._lock:
        raw = store._read_json_dict(store.online_history_file)
        items = raw.get("items") if isinstance(raw.get("items"), list) else []
        by_key = {str(x.get("media_key") or ""): dict(x) for x in items if isinstance(x, dict) and x.get("media_key")}
        prev = by_key.get(media_key, {})

        eff_dur = dur if dur > 0 else _safe_float(prev.get("duration_sec"))
        pct = round(min(100.0, (pos / eff_dur) * 100.0), 1) if eff_dur > 0 else (100.0 if is_done else 0.0)

        ep_map = dict(prev.get("episode_progress") or {}) if isinstance(prev.get("episode_progress"), dict) else {}
        ep_key = str(payload.get("episode_key") or payload.get("video_path") or f"ep:{_safe_int(payload.get('episode_index'))}").strip()
        if ep_key:
            prev_ep = ep_map.get(ep_key) if isinstance(ep_map.get(ep_key), dict) else {}
            ep_dur = dur if dur > 0 else _safe_float(prev_ep.get("duration_sec"))
            ep_pct = round(min(100.0, (pos / ep_dur) * 100.0), 1) if ep_dur > 0 else (100.0 if is_done else 0.0)
            ep_map[ep_key] = {
                "position_sec": round(pos, 1),
                "duration_sec": round(ep_dur, 1),
                "percent": ep_pct,
                "completed": bool(is_done),
                "updated_at": now,
            }
            if len(ep_map) > 120:
                sorted_keys = sorted(ep_map.keys(), key=lambda k: str((ep_map[k] or {}).get("updated_at") or ""), reverse=True)[:120]
                ep_map = {k: ep_map[k] for k in sorted_keys}

        entry: dict[str, Any] = {
            "media_key": media_key,
            "title": title,
            "original_title": str(payload.get("original_title") or prev.get("original_title") or ""),
            "year": str(payload.get("year") or prev.get("year") or ""),
            "media_type": str(payload.get("media_type") or prev.get("media_type") or "movie"),
            "bangumi_id": str(payload.get("bangumi_id") or prev.get("bangumi_id") or ""),
            "tmdb_id": _safe_int(payload.get("tmdb_id") or prev.get("tmdb_id") or 0),
            "poster_url": str(payload.get("poster_url") or prev.get("poster_url") or ""),
            "fanart_url": str(payload.get("fanart_url") or prev.get("fanart_url") or ""),
            "engine": str(payload.get("engine") or prev.get("engine") or "torrent"),
            "rule_name": str(payload.get("rule_name") or prev.get("rule_name") or ""),
            "source_url": str(payload.get("source_url") or prev.get("source_url") or ""),
            "road_idx": _safe_int(payload.get("road_idx") if payload.get("road_idx") is not None else prev.get("road_idx", 0)),
            "magnet": str(payload.get("magnet") or prev.get("magnet") or ""),
            "torrent_url": str(payload.get("torrent_url") or prev.get("torrent_url") or ""),
            "info_hash": str(payload.get("info_hash") or prev.get("info_hash") or ""),
            "torr_file_id": _safe_int(payload.get("torr_file_id") if payload.get("torr_file_id") is not None else prev.get("torr_file_id", 0)),
            "episode_index": _safe_int(payload.get("episode_index") if payload.get("episode_index") is not None else prev.get("episode_index", 0)),
            "episode_number": _safe_int(payload.get("episode_number") if payload.get("episode_number") is not None else prev.get("episode_number", 0)),
            "episode_name": str(payload.get("episode_name") or prev.get("episode_name") or ""),
            "episode_key": ep_key,
            "position_sec": round(pos, 1),
            "duration_sec": round(eff_dur, 1),
            "percent": pct,
            "completed": bool(is_done),
            "last_watched_at": now,
            "episode_progress": ep_map,
        }
        by_key[media_key] = entry
        merged = sorted(by_key.values(), key=lambda x: str(x.get("last_watched_at") or ""), reverse=True)[:80]
        store._write_json_dict(store.online_history_file, {"items": merged})
    return entry


def delete_online_history(store: Any, media_key: str = "") -> list[dict[str, Any]]:
    """Delete one online watch history entry (or all if `media_key` is empty)."""
    target = str(media_key or "").strip()
    with store._lock:
        raw = store._read_json_dict(store.online_history_file)
        items = raw.get("items") if isinstance(raw.get("items"), list) else []
        kept = [] if not target else [x for x in items if isinstance(x, dict) and str(x.get("media_key") or "") != target]
        store._write_json_dict(store.online_history_file, {"items": kept})
    return kept


def resolve_local_movie(
    store: Any,
    *,
    title: str = "",
    original_title: str = "",
    exclude_jav: bool = False,
) -> dict[str, Any] | None:
    """Resolve an online title to a freshly archived local MovieItem if present in the library."""
    t = str(title or "").strip()
    o = str(original_title or "").strip()
    if not t and not o:
        return None
    local_idx = store._local_title_index(exclude_jav=exclude_jav)
    mid = store._match_in_local(t, o, local_idx)
    if mid is None:
        return None
    return store.get_movie(mid)

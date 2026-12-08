"""Multi-source download race orchestration and winner replacement."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import time
from typing import Any
import uuid

from spatial_album.cinema.parsing import _utc_now, parse_speed_kbps as _parse_speed_kbps

logger = logging.getLogger("spatial_album.movies")

def create_download_race(store: Any,
    payload: dict[str, Any],
    *,
    hub_base_url: str = "",
    push_fn: Any = None,
) -> dict[str, Any]:
    raw_cands = [c for c in (payload.get("candidates") or []) if isinstance(c, dict) and (c.get("magnet") or c.get("torrent_url"))]
    if not raw_cands:
        raise ValueError("请至少提供 1 条包含磁力或种子的候选片源")

    # Deduplicate candidates by hash or magnet
    dedup_cands: list[dict[str, Any]] = []
    seen_keys: set[str] = set()
    for idx, c in enumerate(raw_cands):
        key = str(c.get("hash") or c.get("magnet") or c.get("torrent_url") or idx).strip().lower()
        if key in seen_keys:
            continue
        seen_keys.add(key)
        dedup_cands.append({
            "index": len(dedup_cands),
            "title": str(c.get("title") or payload.get("title") or f"候选源 #{len(dedup_cands) + 1}"),
            "magnet": str(c.get("magnet") or ""),
            "torrent_url": str(c.get("torrent_url") or ""),
            "size": str(c.get("size") or ""),
            "seeders": int(c.get("seeders") or 0),
            "resolution": str(c.get("resolution") or ""),
            "source": str(c.get("source") or ""),
            "hash": str(c.get("hash") or ""),
            "tags": list(c.get("tags") or []),
            "state": "queued",
        })

    race_id = f"race_{uuid.uuid4().hex[:10]}"
    title = str(payload.get("title") or dedup_cands[0]["title"]).strip()
    concurrency = max(1, min(4, int(payload.get("concurrency") or 2)))
    min_speed_kbps = max(10.0, float(payload.get("min_speed_kbps") or 150.0))
    stall_timeout_sec = max(20, int(payload.get("stall_timeout_sec") or 90))
    auto_cancel_others = bool(payload.get("auto_cancel_others", True))
    target_movie_id = int(payload["target_movie_id"]) if payload.get("target_movie_id") is not None else None
    replace_mode = str(payload.get("replace_mode") or ("manual" if target_movie_id is not None else "none")).strip().lower()
    if replace_mode not in ("none", "manual", "auto"):
        replace_mode = "manual" if target_movie_id is not None else "none"

    base_save_dir = str(payload.get("save_dir") or "").strip()
    if not base_save_dir:
        base_save_dir = str(store.media_cache_dir / "race_staging")
    now = _utc_now()

    active_tasks: list[dict[str, Any]] = []
    logs: list[str] = [f"[{now}] 🏁 启动多源竞速「{title}」（并发 {min(concurrency, len(dedup_cands))} 源，共 {len(dedup_cands)} 条候选）"]

    launched = 0
    for cand in dedup_cands:
        if launched >= concurrency:
            break
        slot_dir = str(Path(base_save_dir) / f"{race_id}_s{cand['index']}")
        ok, gid, err = store._hub_push_candidate(
            hub_base_url,
            cand,
            slot_dir,
            media_type=str(payload.get("media_type") or "movie"),
            push_fn=push_fn,
            acquire_port=getattr(store, "_acquire_port", None),
        )
        if ok and gid:
            cand["state"] = "active"
            active_tasks.append({
                "gid": gid,
                "candidate_index": cand["index"],
                "title": cand["title"],
                "magnet": cand["magnet"],
                "size": cand["size"],
                "seeders": cand["seeders"],
                "resolution": cand["resolution"],
                "source": cand["source"],
                "save_dir": slot_dir,
                "status": "downloading",
                "progress": 0.0,
                "speed_kbps": 0.0,
                "speed_str": "准备中",
                "size_done": "0 B",
                "size_total": cand["size"],
                "started_at": now,
                "last_fast_at": now,
                "completed_path": "",
                "fail_reason": "",
            })
            launched += 1
            logs.append(f"[{now}] ▶️ 已启动源 #{cand['index'] + 1} (GID {gid[:8]}): {cand['title'][:60]}")
        else:
            cand["state"] = "failed"
            logs.append(f"[{now}] ⚠️ 源 #{cand['index'] + 1} 推入失败: {err}")

    if not active_tasks:
        raise RuntimeError("所有候选片源均推送下载失败，请检查 Media Hub / Aria2 服务状态")

    with store._lock, store._connect() as conn:
        conn.execute(
            """
            INSERT INTO download_races (
                race_id, title, original_title, poster_url, year, media_type, category,
                target_movie_id, replace_mode, concurrency, min_speed_kbps, stall_timeout_sec,
                auto_cancel_others, status, winner_gid, winner_path, backup_dir,
                candidates_json, active_tasks_json, logs_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'racing', '', '', '', ?, ?, ?, ?, ?)
            """,
            (
                race_id,
                title,
                str(payload.get("original_title") or ""),
                str(payload.get("poster_url") or ""),
                str(payload.get("year") or ""),
                str(payload.get("media_type") or "movie"),
                str(payload.get("category") or "movie"),
                target_movie_id,
                replace_mode,
                concurrency,
                min_speed_kbps,
                stall_timeout_sec,
                1 if auto_cancel_others else 0,
                json.dumps(dedup_cands, ensure_ascii=False),
                json.dumps(active_tasks, ensure_ascii=False),
                json.dumps(logs[-40:], ensure_ascii=False),
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM download_races WHERE race_id = ?", (race_id,)).fetchone()
    return store._serialize_race_row(row)

def get_download_race(store: Any, race_id: str) -> dict[str, Any] | None:
    with store._lock, store._connect() as conn:
        row = conn.execute("SELECT * FROM download_races WHERE race_id = ?", (race_id,)).fetchone()
    return store._serialize_race_row(row) if row else None

def has_active_download_races(store: Any) -> bool:
    with store._lock, store._connect() as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM download_races WHERE status = 'racing'").fetchone()[0]
    return int(cnt or 0) > 0

def list_download_races(store: Any,
    *,
    exclude_jav: bool = False,
    include_finished: bool = True,
    hub_base_url: str = "",
) -> list[dict[str, Any]]:
    if (hub_base_url or getattr(store, "_acquire_port", None) is not None) and store.has_active_download_races():
        store.tick_download_races(hub_base_url=hub_base_url)
    clauses = ["1=1"]
    if exclude_jav:
        clauses.append("LOWER(category) != 'jav'")
    if not include_finished:
        clauses.append("status IN ('racing', 'ready_to_replace')")
    with store._lock, store._connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM download_races WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC LIMIT 30"
        ).fetchall()
    return [store._serialize_race_row(r) for r in rows]

def tick_download_races(store: Any,
    *,
    hub_base_url: str = "",
    live_tasks_override: list[dict[str, Any]] | None = None,
    push_fn: Any = None,
    cancel_fn: Any = None,
    now_ts: float | None = None,
) -> list[dict[str, Any]]:
    with store._lock, store._connect() as conn:
        rows = conn.execute("SELECT * FROM download_races WHERE status = 'racing' ORDER BY created_at ASC").fetchall()
    if not rows:
        return []

    live_tasks = (
        live_tasks_override
        if live_tasks_override is not None
        else store._hub_fetch_aria2_tasks(hub_base_url, acquire_port=getattr(store, "_acquire_port", None))
    )
    by_gid = {str(t.get("gid") or ""): t for t in live_tasks if t.get("gid")}
    cur_ts = float(now_ts if now_ts is not None else time.time())
    now_iso = datetime.fromtimestamp(cur_ts, tz=timezone.utc).isoformat(timespec="seconds")

    updated_races: list[dict[str, Any]] = []
    for row in rows:
        race = store._serialize_race_row(row)
        cands: list[dict[str, Any]] = race["candidates"]
        tasks: list[dict[str, Any]] = race["active_tasks"]
        logs: list[str] = race["logs"]
        changed = False
        winner_task: dict[str, Any] | None = None

        for t in tasks:
            if t.get("status") in ("cancelled_by_winner", "switched_slow", "failed"):
                continue
            live = by_gid.get(str(t.get("gid") or ""))
            # Follow Aria2 magnet metadata -> actual torrent payload GID transition seamlessly
            if live and live.get("followed_by"):
                next_gid = str(live["followed_by"][0])
                if next_gid and next_gid != t["gid"]:
                    t["gid"] = next_gid
                    logs.append(f"[{now_iso}] 🔗 源 #{t['candidate_index'] + 1} 元数据解析完成，切换追踪 GID {next_gid[:8]}")
                    live = by_gid.get(next_gid)
                    changed = True
            if not live:
                continue

            st_raw = str(live.get("status") or "").lower()
            prog = float(live.get("progress") or t.get("progress") or 0.0)
            spd_kbps = store._parse_speed_kbps(live)
            spd_str = str(live.get("speed_str") or t.get("speed_str") or "")
            sz_done = str(live.get("size_done") or t.get("size_done") or "")
            sz_tot = str(live.get("size_total") or t.get("size_total") or "")

            new_st = (
                "completed"
                if st_raw == "complete"
                else ("error" if st_raw == "error" else ("paused" if st_raw == "paused" else "downloading"))
            )
            if (
                t.get("status") != new_st
                or t.get("progress") != prog
                or t.get("speed_kbps") != spd_kbps
                or t.get("speed_str") != spd_str
            ):
                t["status"] = new_st
                t["progress"] = prog
                t["speed_kbps"] = spd_kbps
                t["speed_str"] = spd_str
                t["size_done"] = sz_done
                t["size_total"] = sz_tot
                changed = True

            if spd_kbps >= race["min_speed_kbps"] or prog >= 25.0:
                t["last_fast_at"] = now_iso

            if new_st == "completed":
                vfiles = store._discover_video_files(list(live.get("files") or []), str(t.get("save_dir") or live.get("dir") or ""))
                if vfiles:
                    t["completed_path"] = str(vfiles[0])
                    t["completed_files"] = [str(p) for p in vfiles]
                elif live.get("files"):
                    t["completed_path"] = str(live["files"][0])
                if winner_task is None:
                    winner_task = t

        if winner_task is not None:
            race["winner_gid"] = str(winner_task["gid"])
            race["winner_path"] = str(winner_task.get("completed_path") or "")
            logs.append(f"[{now_iso}] 🏆 源 #{winner_task['candidate_index'] + 1} 率先下载完成！")
            if race["auto_cancel_others"]:
                cancelled_cnt = 0
                for other in tasks:
                    if other["gid"] != winner_task["gid"] and other.get("status") in ("downloading", "paused"):
                        store._hub_cancel_gid(hub_base_url, str(other["gid"]), cancel_fn=cancel_fn, acquire_port=getattr(store, "_acquire_port", None))
                        other["status"] = "cancelled_by_winner"
                        other["fail_reason"] = "已有更快的同片任务完成，自动删除"
                        cancelled_cnt += 1
                if cancelled_cnt:
                    logs.append(f"[{now_iso}] 🧹 已自动取消其余 {cancelled_cnt} 个慢速竞争任务")

            if race["target_movie_id"] is not None:
                win_files = list(winner_task.get("completed_files") or ([race["winner_path"]] if race["winner_path"] else []))
                if race["replace_mode"] == "auto" and win_files:
                    try:
                        rep = store.replace_movie_videos(int(race["target_movie_id"]), win_files)
                        race["status"] = "replaced"
                        race["backup_dir"] = str(rep.get("backup_dir") or "")
                        logs.append(f"[{now_iso}] 🔄 已自动替换原片并备份旧文件至 {race['backup_dir']}")
                    except Exception as exc:
                        race["status"] = "ready_to_replace"
                        logs.append(f"[{now_iso}] ⚠️ 自动替换待确认: {exc}")
                else:
                    race["status"] = "ready_to_replace"
                    logs.append(f"[{now_iso}] ✅ 新片源已就绪，请点击「确认替换原片」完成洗版")
            else:
                race["status"] = "completed"
            changed = True
        else:
            # Slow-speed / stalled auto-failover: replace slow or errored task with next queued backup candidate
            for t in list(tasks):
                if t.get("status") not in ("downloading", "error"):
                    continue
                last_fast_ts = store._parse_iso_ts(str(t.get("last_fast_at") or t.get("started_at") or race["created_at"]))
                stalled_sec = max(0.0, cur_ts - last_fast_ts)
                is_slow = (
                    t.get("status") == "error"
                    or (
                        stalled_sec >= race["stall_timeout_sec"]
                        and float(t.get("speed_kbps") or 0.0) < race["min_speed_kbps"]
                        and float(t.get("progress") or 0.0) < 15.0
                    )
                )
                if not is_slow:
                    continue
                next_cand = next((c for c in cands if c.get("state") == "queued"), None)
                if not next_cand:
                    continue
                store._hub_cancel_gid(hub_base_url, str(t["gid"]), cancel_fn=cancel_fn, acquire_port=getattr(store, "_acquire_port", None))
                old_spd = t.get("speed_str") or f"{t.get('speed_kbps', 0)} KB/s"
                t["status"] = "switched_slow"
                t["fail_reason"] = f"速度过低 ({old_spd})，已自动切换备用源"
                slot_base = str(Path(str(t.get("save_dir") or store.media_cache_dir / "race_staging")).parent)
                new_dir = str(Path(slot_base) / f"{race['race_id']}_s{next_cand['index']}")
                ok, new_gid, err = store._hub_push_candidate(
                    hub_base_url,
                    next_cand,
                    new_dir,
                    media_type=race["media_type"],
                    push_fn=push_fn,
                    acquire_port=getattr(store, "_acquire_port", None),
                )
                if ok and new_gid:
                    next_cand["state"] = "active"
                    tasks.append({
                        "gid": new_gid,
                        "candidate_index": next_cand["index"],
                        "title": next_cand["title"],
                        "magnet": next_cand["magnet"],
                        "size": next_cand["size"],
                        "seeders": next_cand["seeders"],
                        "resolution": next_cand["resolution"],
                        "source": next_cand["source"],
                        "save_dir": new_dir,
                        "status": "downloading",
                        "progress": 0.0,
                        "speed_kbps": 0.0,
                        "speed_str": "切换启动中",
                        "size_done": "0 B",
                        "size_total": next_cand["size"],
                        "started_at": now_iso,
                        "last_fast_at": now_iso,
                        "completed_path": "",
                        "fail_reason": "",
                    })
                    logs.append(
                        f"[{now_iso}] ⚡ 源 #{t['candidate_index'] + 1} 持续低速 ({old_spd})，自动切换至备用源 #{next_cand['index'] + 1} (GID {new_gid[:8]})"
                    )
                else:
                    next_cand["state"] = "failed"
                    logs.append(f"[{now_iso}] ⚠️ 备用源 #{next_cand['index'] + 1} 切换失败: {err}")
                changed = True

        if changed:
            race["updated_at"] = now_iso
            with store._lock, store._connect() as conn:
                conn.execute(
                    """
                    UPDATE download_races SET
                        status = ?, winner_gid = ?, winner_path = ?, backup_dir = ?,
                        candidates_json = ?, active_tasks_json = ?, logs_json = ?, updated_at = ?
                    WHERE race_id = ?
                    """,
                    (
                        race["status"],
                        race["winner_gid"],
                        race["winner_path"],
                        race["backup_dir"],
                        json.dumps(cands, ensure_ascii=False),
                        json.dumps(tasks, ensure_ascii=False),
                        json.dumps(logs[-40:], ensure_ascii=False),
                        now_iso,
                        race["race_id"],
                    ),
                )
        updated_races.append(race)
    return updated_races

def keep_race_winner(store: Any,
    race_id: str,
    gid: str,
    *,
    cancel_others: bool = True,
    hub_base_url: str = "",
    cancel_fn: Any = None,
) -> dict[str, Any]:
    race = store.get_download_race(race_id)
    if not race:
        raise FileNotFoundError("竞速任务不存在")
    target = next((t for t in race["active_tasks"] if str(t.get("gid")) == str(gid)), None)
    if not target:
        raise FileNotFoundError("指定的子任务不存在")
    now_iso = _utc_now()
    if cancel_others:
        for other in race["active_tasks"]:
            if str(other.get("gid")) != str(gid) and other.get("status") in ("downloading", "paused"):
                store._hub_cancel_gid(hub_base_url, str(other["gid"]), cancel_fn=cancel_fn, acquire_port=getattr(store, "_acquire_port", None))
                other["status"] = "cancelled_by_winner"
                other["fail_reason"] = "用户手动保留优胜源，已删除"
    race["winner_gid"] = str(gid)
    if target.get("completed_path"):
        race["winner_path"] = str(target["completed_path"])
    race["logs"].append(f"[{now_iso}] 🎯 用户手动选定保留源 #{target['candidate_index'] + 1} 并清理其余并发任务")
    with store._lock, store._connect() as conn:
        conn.execute(
            "UPDATE download_races SET winner_gid = ?, winner_path = ?, active_tasks_json = ?, logs_json = ?, updated_at = ? WHERE race_id = ?",
            (
                race["winner_gid"],
                race["winner_path"],
                json.dumps(race["active_tasks"], ensure_ascii=False),
                json.dumps(race["logs"][-40:], ensure_ascii=False),
                now_iso,
                race_id,
            ),
        )
    return store.get_download_race(race_id) or race

def switch_race_source(store: Any,
    race_id: str,
    gid: str,
    *,
    hub_base_url: str = "",
    push_fn: Any = None,
    cancel_fn: Any = None,
) -> dict[str, Any]:
    race = store.get_download_race(race_id)
    if not race:
        raise FileNotFoundError("竞速任务不存在")
    target = next((t for t in race["active_tasks"] if str(t.get("gid")) == str(gid)), None)
    if not target:
        raise FileNotFoundError("指定的子任务不存在")
    next_cand = next((c for c in race["candidates"] if c.get("state") == "queued"), None)
    if not next_cand:
        raise ValueError("已无更多备用片源可切换")

    now_iso = _utc_now()
    store._hub_cancel_gid(hub_base_url, str(gid), cancel_fn=cancel_fn, acquire_port=getattr(store, "_acquire_port", None))
    target["status"] = "switched_slow"
    target["fail_reason"] = "用户手动切换至备用片源"
    slot_base = str(Path(str(target.get("save_dir") or store.media_cache_dir / "race_staging")).parent)
    new_dir = str(Path(slot_base) / f"{race_id}_s{next_cand['index']}")
    ok, new_gid, err = store._hub_push_candidate(
        hub_base_url,
        next_cand,
        new_dir,
        media_type=race["media_type"],
        push_fn=push_fn,
        acquire_port=getattr(store, "_acquire_port", None),
    )
    if not ok or not new_gid:
        next_cand["state"] = "failed"
        raise RuntimeError(f"备用片源推送失败: {err}")

    next_cand["state"] = "active"
    race["active_tasks"].append({
        "gid": new_gid,
        "candidate_index": next_cand["index"],
        "title": next_cand["title"],
        "magnet": next_cand["magnet"],
        "size": next_cand["size"],
        "seeders": next_cand["seeders"],
        "resolution": next_cand["resolution"],
        "source": next_cand["source"],
        "save_dir": new_dir,
        "status": "downloading",
        "progress": 0.0,
        "speed_kbps": 0.0,
        "speed_str": "切换启动中",
        "size_done": "0 B",
        "size_total": next_cand["size"],
        "started_at": now_iso,
        "last_fast_at": now_iso,
        "completed_path": "",
        "fail_reason": "",
    })
    race["logs"].append(f"[{now_iso}] ⚡ 手动替换慢源 #{target['candidate_index'] + 1} -> 备用源 #{next_cand['index'] + 1} (GID {new_gid[:8]})")
    with store._lock, store._connect() as conn:
        conn.execute(
            "UPDATE download_races SET candidates_json = ?, active_tasks_json = ?, logs_json = ?, updated_at = ? WHERE race_id = ?",
            (
                json.dumps(race["candidates"], ensure_ascii=False),
                json.dumps(race["active_tasks"], ensure_ascii=False),
                json.dumps(race["logs"][-40:], ensure_ascii=False),
                now_iso,
                race_id,
            ),
        )
    return store.get_download_race(race_id) or race

def apply_race_replacement(store: Any, race_id: str, gid: str = "") -> dict[str, Any]:
    race = store.get_download_race(race_id)
    if not race:
        raise FileNotFoundError("竞速任务不存在")
    if race["target_movie_id"] is None:
        raise ValueError("该下载任务未绑定需要替换的本地影片")
    chosen = None
    if gid:
        chosen = next((t for t in race["active_tasks"] if str(t.get("gid")) == str(gid)), None)
    if not chosen and race["winner_gid"]:
        chosen = next((t for t in race["active_tasks"] if str(t.get("gid")) == str(race["winner_gid"])), None)
    if not chosen:
        chosen = next((t for t in race["active_tasks"] if t.get("status") == "completed"), None)
    if not chosen:
        raise ValueError("尚无已下载完成的片源可用于替换")

    cand_paths: list[str] = list(chosen.get("completed_files") or [])
    if chosen.get("completed_path"):
        cand_paths.append(str(chosen["completed_path"]))
    if race["winner_path"]:
        cand_paths.append(str(race["winner_path"]))
    vfiles = store._discover_video_files(cand_paths, str(chosen.get("save_dir") or ""))
    if not vfiles:
        raise FileNotFoundError("下载目录中未找到已完成的视频文件")

    rep = store.replace_movie_videos(int(race["target_movie_id"]), [str(p) for p in vfiles])
    now_iso = _utc_now()
    race["status"] = "replaced"
    race["backup_dir"] = str(rep.get("backup_dir") or "")
    race["logs"].append(f"[{now_iso}] ✅ 已完成洗版替换，旧片备份在 {race['backup_dir']}")
    with store._lock, store._connect() as conn:
        conn.execute(
            "UPDATE download_races SET status = 'replaced', backup_dir = ?, logs_json = ?, updated_at = ? WHERE race_id = ?",
            (race["backup_dir"], json.dumps(race["logs"][-40:], ensure_ascii=False), now_iso, race_id),
        )
    return {
        "ok": True,
        "race": store.get_download_race(race_id) or race,
        "movie": rep.get("movie"),
        "backup_dir": race["backup_dir"],
    }

def cancel_download_race(store: Any,
    race_id: str,
    *,
    delete_tasks: bool = True,
    hub_base_url: str = "",
    cancel_fn: Any = None,
) -> bool:
    race = store.get_download_race(race_id)
    if not race:
        return False
    if delete_tasks:
        for t in race["active_tasks"]:
            if t.get("status") in ("downloading", "paused"):
                store._hub_cancel_gid(hub_base_url, str(t.get("gid") or ""), cancel_fn=cancel_fn, acquire_port=getattr(store, "_acquire_port", None))
    with store._lock, store._connect() as conn:
        cur = conn.execute("DELETE FROM download_races WHERE race_id = ?", (race_id,))
    return int(cur.rowcount or 0) > 0

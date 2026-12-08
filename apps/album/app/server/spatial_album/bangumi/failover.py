"""Multi-source episode failover, stalled/orphan detection, missing backfill, and cross-rule deduplication."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import os
import re
import sqlite3
from typing import Any, Callable

from spatial_album.bangumi import archive_guard, downloader_bridge
from spatial_album.bangumi.catalog_search import build_source_rss_url, norm_title_key

logger = logging.getLogger("spatial_album.autobangumi")

DEFAULT_FAILOVER_SOURCES = ("acgnx", "nyaa", "mikan", "dmhy")
BACKFILL_SOURCE_ORDER = ("acgnx", "mikan", "nyaa", "dmhy")


def has_cross_rule_episode(
    conn: sqlite3.Connection,
    official_title: str,
    season: int,
    episode: int,
    version: int,
) -> bool:
    """Prevent duplicate downloads when multiple feeds/rules target the same show, season, and episode."""
    target_key = norm_title_key(official_title)
    if not target_key or episode is None:
        return False
    rows = conn.execute(
        """
        SELECT bi.version, br.official_title, br.raw_title
        FROM bangumi_items bi
        LEFT JOIN bangumi_rules br ON br.rule_id = bi.rule_id
        WHERE bi.season = ? AND bi.episode = ?
          AND bi.status IN ('queued', 'downloading', 'completed', 'archived')
        """,
        (int(season or 1), int(episode)),
    ).fetchall()
    for r in rows:
        ok = norm_title_key(r["official_title"] or "") == target_key or norm_title_key(r["raw_title"] or "") == target_key
        if ok and int(r["version"] or 1) >= int(version or 1):
            return True
    return False


def find_stalled_items(
    pending_rows: list[sqlite3.Row],
    live_by_gid: dict[str, dict[str, Any]],
    live_by_hash: dict[str, dict[str, Any]],
    *,
    stall_minutes: int = 30,
    healthy_clients: set[str] | None = None,
    include_orphans: bool = True,
    has_playable_staging_fn: Callable[[str], bool] | None = None,
) -> list[dict[str, Any]]:
    """Return active/queued items stuck at <=0.1% with zero seeders, or orphaned after disappearing from downloader."""
    cutoff_sec = max(5, int(stall_minutes)) * 60
    now_ts = datetime.now(timezone.utc).timestamp()
    stalled: list[dict[str, Any]] = []
    for row in pending_rows:
        item = dict(row)
        if item.get("status") not in ("downloading", "queued") or item.get("episode") is None:
            continue
        updated_raw = str(item.get("updated_at") or item.get("created_at") or "").strip()
        try:
            dt = datetime.fromisoformat(updated_raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if now_ts - dt.timestamp() < cutoff_sec:
                continue
        except ValueError:
            continue
        gid = str(item.get("gid") or "")
        ihash = str(item.get("info_hash") or "").upper()
        live = live_by_gid.get(gid) or (live_by_hash.get(ihash) if ihash else None)
        if not live:
            dl = str(item.get("downloader") or "aria2").strip().lower() or "aria2"
            if include_orphans and (healthy_clients is None or dl in healthy_clients):
                sdir = str(item.get("staging_dir") or "")
                if not (has_playable_staging_fn and sdir and has_playable_staging_fn(sdir)):
                    item["_orphan"] = True
                    stalled.append(item)
            continue
        prog = float(live.get("progress") or 0.0)
        dl_speed = int(live.get("dlspeed") or live.get("download_speed") or 0)
        seeds = int(live.get("seeds") or 0)
        if prog <= 0.1 and dl_speed == 0 and seeds == 0:
            stalled.append(item)
    return stalled


def _has_playable_staging(mgr: Any, staging_dir: str) -> bool:
    if not staging_dir or archive_guard.has_incomplete_download_marker(staging_dir):
        return False
    vfiles = mgr.movie_store._discover_video_files([], staging_dir)
    return bool(vfiles and archive_guard.verify_video_playable(vfiles[0])[0])


def _item_age_seconds(item: dict[str, Any], now_ts: float) -> float:
    raw = str(item.get("updated_at") or item.get("created_at") or "").strip()
    if not raw:
        return 1e9
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return max(0.0, now_ts - dt.timestamp())
    except ValueError:
        return 1e9


def reconcile_orphan_items(
    mgr: Any,
    *,
    rule_id: str = "",
    live_by_gid: dict[str, dict[str, Any]],
    live_by_hash: dict[str, dict[str, Any]],
    healthy_clients: set[str] | None,
    utc_now_fn: Callable[[], str],
    min_age_seconds: int = 0,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Deduplicate stale active rows for archived episodes and mark disappeared downloader tasks as error."""
    now_ts = datetime.now(timezone.utc).timestamp()
    clause = "WHERE status IN ('queued', 'downloading')"
    params: tuple[Any, ...] = ()
    if rule_id:
        clause += " AND rule_id = ?"
        params = (rule_id,)

    deduped = orphaned = missing_disk = 0
    orphan_ids: set[str] = set()
    missing_disk_ids: set[str] = set()
    affected_rules: set[str] = set()
    default_root = str(mgr.get_config().get("default_save_root") or "").strip()
    now = utc_now_fn()

    with mgr._lock, mgr._connect() as conn:
        arch_where = "WHERE bi.status = 'archived' AND COALESCE(bi.target_path, '') != ''" + (" AND bi.rule_id = ?" if rule_id else "")
        arch_rows = conn.execute(
            f"SELECT bi.item_id, bi.rule_id, bi.target_path, br.save_root FROM bangumi_items bi "
            f"LEFT JOIN bangumi_rules br ON br.rule_id = bi.rule_id {arch_where}",
            params,
        ).fetchall()
        for r in arch_rows:
            sr, tp = str(r["save_root"] or default_root).strip(), str(r["target_path"] or "").strip()
            if sr and os.path.isdir(sr) and tp and not os.path.isfile(tp):
                missing_disk += 1
                missing_disk_ids.add(str(r["item_id"]))
                affected_rules.add(str(r["rule_id"]))
                if not dry_run:
                    conn.execute(
                        "UPDATE bangumi_items SET status = 'error', error_msg = '归档视频文件已丢失（可能已被隔离/删除），待补齐', updated_at = ? WHERE item_id = ?",
                        (now, r["item_id"]),
                    )
        if not dry_run:
            for rid in affected_rules:
                mgr._refresh_rule_counters(conn, rid)
        pending = conn.execute(f"SELECT * FROM bangumi_items {clause}", params).fetchall()
        for row in pending:
            it = dict(row)
            iid = str(it["item_id"])
            ep = it.get("episode")
            if ep is not None:
                has_arch = conn.execute(
                    """
                    SELECT 1 FROM bangumi_items
                    WHERE rule_id = ? AND season = ? AND episode = ? AND status = 'archived'
                      AND COALESCE(version, 1) >= ? LIMIT 1
                    """,
                    (it["rule_id"], int(it.get("season") or 1), int(ep), int(it.get("version") or 1)),
                ).fetchone()
                if has_arch:
                    deduped += 1
                    orphan_ids.add(iid)
                    if not dry_run:
                        conn.execute(
                            "UPDATE bangumi_items SET status = 'replaced', error_msg = '同集已归档，自动清理旧孤儿任务', updated_at = ? WHERE item_id = ?",
                            (now, iid),
                        )
                    continue

            gid = str(it.get("gid") or "")
            ihash = str(it.get("info_hash") or "").upper()
            if live_by_gid.get(gid) or (ihash and live_by_hash.get(ihash)):
                continue
            dl = str(it.get("downloader") or "aria2").strip().lower() or "aria2"
            if healthy_clients is not None and dl not in healthy_clients:
                continue
            if min_age_seconds > 0 and _item_age_seconds(it, now_ts) < min_age_seconds:
                continue
            if _has_playable_staging(mgr, str(it.get("staging_dir") or "")):
                continue

            orphaned += 1
            orphan_ids.add(iid)
            if not dry_run:
                conn.execute(
                    "UPDATE bangumi_items SET status = 'error', error_msg = '下载器中任务已消失（孤儿任务），待补齐', updated_at = ? WHERE item_id = ?",
                    (now, iid),
                )
    return {"deduped": deduped, "orphaned": orphaned, "missing_disk": missing_disk, "orphan_ids": orphan_ids, "missing_disk_ids": missing_disk_ids}


def _push_and_record_episode(
    mgr: Any, *, picked: dict[str, Any], rule_id: str, feed_id: str, season: int, episode: int,
    dl_client: str, utc_now_fn: Callable[[], str], replace_item_id: str = "", replace_msg: str = "",
    replace_errors_for_ep: bool = False, refresh_counters: bool = False, push_fn: Any = None,
) -> tuple[bool, str, str]:
    p = picked.get("parsed") or {}
    staging_dir = mgr.staging_root / rule_id / picked["item_id"]
    ok_push, gid, push_err = mgr._push_to_downloader(
        downloader=dl_client, raw_title=picked["raw_title"], magnet=picked["magnet"],
        torrent_url=picked["torrent_url"], info_hash=picked["info_hash"], staging_dir=staging_dir, push_fn=push_fn,
    )
    now = utc_now_fn()
    with mgr._lock, mgr._connect() as conn:
        if replace_item_id:
            conn.execute("UPDATE bangumi_items SET status = 'replaced', error_msg = ?, updated_at = ? WHERE item_id = ?", (replace_msg, now, replace_item_id))
        if replace_errors_for_ep:
            conn.execute(
                "UPDATE bangumi_items SET status = 'replaced', error_msg = '已由自动补缺替换', updated_at = ? "
                "WHERE rule_id = ? AND season = ? AND episode = ? AND status = 'error'",
                (now, rule_id, int(season), int(episode)),
            )
        conn.execute(
            "INSERT INTO bangumi_items ("
            "item_id, rule_id, feed_id, raw_title, torrent_url, magnet, info_hash, "
            "group_name, season, episode, version, resolution, subtitle_lang, "
            "file_size, published_at, downloader, gid, staging_dir, target_path, "
            "status, error_msg, created_at, updated_at"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?) "
            "ON CONFLICT(item_id) DO UPDATE SET rule_id=excluded.rule_id, downloader=excluded.downloader, "
            "gid=excluded.gid, staging_dir=excluded.staging_dir, status=excluded.status, "
            "error_msg=excluded.error_msg, updated_at=excluded.updated_at",
            (
                picked["item_id"], rule_id, feed_id, picked["raw_title"], picked["torrent_url"],
                picked["magnet"], picked["info_hash"], p.get("group_name") or "", int(season), int(episode),
                int(p.get("version") or 1), p.get("resolution") or "", p.get("subtitle_lang") or "",
                picked.get("file_size") or "", picked.get("published_at") or "", dl_client, gid,
                str(staging_dir), "downloading" if ok_push else "error", push_err[:300] if not ok_push else "", now, now,
            ),
        )
        if refresh_counters:
            mgr._refresh_rule_counters(conn, rule_id)
    return ok_push, gid, push_err


def _fetch_rss_cached(
    mgr: Any, src: str, query: str, *,
    cache: dict[tuple[str, str], list[dict[str, Any]]],
    parse_rss_fn: Callable[[str], list[dict[str, Any]]],
    fetch_rss_fn: Callable[[str], str] | None,
    hide_jav: bool,
) -> list[dict[str, Any]]:
    key = (src, query)
    if key in cache:
        return cache[key]
    try:
        _, rss_url = build_source_rss_url(src, query, hide_jav=hide_jav)
        xml_txt = fetch_rss_fn(rss_url) if fetch_rss_fn is not None else mgr._http_get_text(rss_url)
        items = parse_rss_fn(xml_txt)
    except Exception as exc:
        logger.debug("RSS fetch %s (%s) failed: %s", src, query, exc)
        items = []
    cache[key] = items
    return items


def failover_episode_item(
    mgr: Any, item_id: str, *,
    parse_rss_fn: Callable[[str], list[dict[str, Any]]],
    utc_now_fn: Callable[[], str],
    fetch_rss_fn: Callable[[str], str] | None = None,
    push_fn: Any = None,
    hide_jav: bool = False,
) -> dict[str, Any]:
    """Find an alternate fansub/source release for a failed or stalled episode and push cleanly."""
    with mgr._lock, mgr._connect() as conn:
        row = conn.execute("SELECT * FROM bangumi_items WHERE item_id = ?", (item_id,)).fetchone()
        if not row:
            raise FileNotFoundError("追番记录不存在")
        item = dict(row)
        r_row = conn.execute("SELECT * FROM bangumi_rules WHERE rule_id = ?", (item["rule_id"],)).fetchone()
        if not r_row:
            raise FileNotFoundError("关联追番规则不存在")
        rule = mgr._serialize_rule(r_row)
        tried_rows = conn.execute(
            "SELECT item_id, info_hash FROM bangumi_items WHERE rule_id = ? AND season = ? AND episode = ?",
            (rule["rule_id"], int(item["season"] or 1), item["episode"]),
        ).fetchall()
        cur_src = ""
        if item.get("feed_id"):
            f_row = conn.execute("SELECT feed_type FROM bangumi_feeds WHERE feed_id = ?", (item["feed_id"],)).fetchone()
            if f_row:
                cur_src = str(f_row["feed_type"] or "").lower()

    tried_ids = {str(r["item_id"]) for r in tried_rows if r["item_id"]}
    tried_hashes = {str(r["info_hash"] or "").upper() for r in tried_rows if r["info_hash"]}
    target_ep = item.get("episode")
    if target_ep is None:
        raise RuntimeError("当前条目缺少集号，无法自动换源")

    queries = [c for c in dict.fromkeys(str(x or "").strip() for x in (rule.get("official_title"), rule.get("raw_title"))) if c]
    sources_order = [s for s in DEFAULT_FAILOVER_SOURCES if s != cur_src] + ([cur_src] if cur_src in DEFAULT_FAILOVER_SOURCES else [])
    if not hide_jav and "sukebei" not in sources_order and cur_src == "sukebei":
        sources_order.insert(0, "sukebei")

    best_pick: tuple[int, dict[str, Any], str] | None = None
    want_res = str(rule.get("resolution") or "1080p").lower()
    failed_group = str(item.get("group_name") or "").lower()
    rss_cache: dict[tuple[str, str], list[dict[str, Any]]] = {}

    for src in sources_order:
        for q in queries:
            for cand in _fetch_rss_cached(mgr, src, q, cache=rss_cache, parse_rss_fn=parse_rss_fn, fetch_rss_fn=fetch_rss_fn, hide_jav=hide_jav):
                p = cand.get("parsed") or {}
                if p.get("is_collection") or p.get("episode") is None:
                    continue
                cand_hash = str(cand.get("info_hash") or "").upper()
                if cand["item_id"] in tried_ids or (cand_hash and cand_hash in tried_hashes):
                    continue
                adj_ep = max(1, int(p["episode"]) + int(rule.get("ep_offset") or 0))
                if adj_ep != int(target_ep) or int(p.get("season") or 1) != int(rule.get("season") or 1):
                    continue
                cand_res = str(p.get("resolution") or "").lower()
                score = 10 if (want_res not in ("", "all", "any", "*") and cand_res and cand_res != want_res) else 50
                if str(p.get("group_name") or "").lower() != failed_group:
                    score += 20
                if cand.get("torrent_url"):
                    score += 5
                if best_pick is None or score > best_pick[0]:
                    best_pick = (score, cand, src)
            if best_pick and best_pick[0] >= 70:
                break
        if best_pick and best_pick[0] >= 70:
            break

    if best_pick is None:
        raise RuntimeError(f"未在备选源中找到第 {target_ep} 集可用替换资源")

    _, picked, picked_src = best_pick
    dl_client = str(rule.get("downloader") or mgr.get_config()["default_downloader"] or "aria2").lower()
    ok_push, gid, push_err = _push_and_record_episode(
        mgr, picked=picked, rule_id=rule["rule_id"], feed_id=item.get("feed_id") or "",
        season=int(item.get("season") or 1), episode=int(target_ep), dl_client=dl_client,
        utc_now_fn=utc_now_fn, replace_item_id=item_id, replace_msg=f"已自动换源 ({picked_src.upper()})", push_fn=push_fn,
    )
    if not ok_push:
        raise RuntimeError(f"备选源推送失败 ({picked_src}): {push_err}")
    return {"ok": True, "item_id": picked["item_id"], "replaced_item_id": item_id, "source": picked_src, "raw_title": picked["raw_title"], "gid": gid}


def _score_backfill_candidate(
    cand: dict[str, Any],
    *,
    rule: dict[str, Any],
    target_ep: int,
    tried_hashes: set[str],
    bad_same_dl_hashes: set[str],
) -> int | None:
    p = cand.get("parsed") or {}
    if p.get("is_collection"):
        return None
    ep_raw = p.get("episode")
    if ep_raw is None:
        return None
    adj_ep = max(1, int(ep_raw) + int(rule.get("ep_offset") or 0))
    if adj_ep != int(target_ep) or int(p.get("season") or 1) != int(rule.get("season") or 1):
        return None
    cand_hash = str(cand.get("info_hash") or "").upper()
    if cand_hash and cand_hash in bad_same_dl_hashes:
        return None

    score = 0
    r_keys = [k for k in (norm_title_key(rule.get("raw_title") or ""), norm_title_key(rule.get("official_title") or "")) if len(k) >= 2]
    p_titles = [norm_title_key(p.get("title") or ""), norm_title_key(p.get("alt_title") or ""), norm_title_key(cand.get("raw_title") or "")]
    if any(rk in pt or (len(pt) >= 3 and pt in rk) for rk in r_keys for pt in p_titles if pt):
        score += 40
    if not cand_hash or cand_hash not in tried_hashes:
        score += 30
    want_res = str(rule.get("resolution") or "1080p").strip().lower()
    cand_res = str(p.get("resolution") or "").strip().lower()
    if want_res in ("", "all", "any", "*") or cand_res == want_res:
        score += 40
    want_grp = str(rule.get("group_name") or "").strip().lower()
    if want_grp and want_grp in f"{p.get('group_name', '')} {cand.get('raw_title', '')}".lower():
        score += 15
    sub_hay = f"{p.get('subtitle_lang', '')} {cand.get('raw_title', '')}".lower()
    if any(tok in sub_hay for tok in ("chs", "简", "双语", "bilingual", "简日", "简繁")):
        score += 10
    exc_re = str(rule.get("exclude_regex") or "").strip()
    if exc_re:
        try:
            if re.search(exc_re, cand.get("raw_title") or "", re.I):
                score -= 60
        except re.error:
            pass
    if cand.get("torrent_url"):
        score += 8
    return score


def backfill_missing_episodes(
    mgr: Any,
    *,
    rule_id: str = "",
    dry_run: bool = False,
    parse_rss_fn: Callable[[str], list[dict[str, Any]]],
    utc_now_fn: Callable[[], str],
    fetch_rss_fn: Callable[[str], str] | None = None,
    push_fn: Any = None,
    live_snapshot_override: tuple[list[dict[str, Any]], set[str]] | None = None,
    hide_jav: bool = False,
) -> dict[str, Any]:
    """Scan rules for missing episodes/orphaned tasks and backfill from multi-source RSS into downloader."""
    with mgr._lock, mgr._connect() as conn:
        if rule_id.strip():
            r_row = conn.execute("SELECT * FROM bangumi_rules WHERE rule_id = ?", (rule_id.strip(),)).fetchone()
            if not r_row:
                raise FileNotFoundError("追番规则不存在")
            target_rules = [mgr._serialize_rule(r_row)]
        else:
            rows = conn.execute("SELECT * FROM bangumi_rules WHERE enabled = 1 ORDER BY created_at ASC").fetchall()
            target_rules = [mgr._serialize_rule(r) for r in rows]

    live_tasks, healthy_clients = (
        live_snapshot_override
        if live_snapshot_override is not None
        else downloader_bridge.fetch_live_downloader_snapshot(getattr(mgr, "acquire_port", None), mgr._hub_base_url())
    )
    by_gid = {str(t.get("gid") or ""): t for t in live_tasks if t.get("gid")}
    by_hash = {str(t.get("hash") or "").upper(): t for t in live_tasks if t.get("hash")}

    rec = reconcile_orphan_items(
        mgr,
        rule_id=rule_id.strip(),
        live_by_gid=by_gid,
        live_by_hash=by_hash,
        healthy_clients=healthy_clients,
        utc_now_fn=utc_now_fn,
        min_age_seconds=0,
        dry_run=dry_run,
    )
    orphan_ids = set(rec["orphan_ids"])
    missing_disk_ids = set(rec.get("missing_disk_ids") or ())
    rss_cache: dict[tuple[str, str], list[dict[str, Any]]] = {}
    default_dl = str(mgr.get_config().get("default_downloader") or "qb").lower()

    total_missing = 0
    total_pushed = 0
    unresolved: list[dict[str, Any]] = []
    details: list[dict[str, Any]] = []

    for rule in target_rules:
        rid = rule["rule_id"]
        season_num = int(rule.get("season") or 1)
        dl_client = str(rule.get("downloader") or default_dl or "qb").strip().lower() or "qb"
        with mgr._lock, mgr._connect() as conn:
            r_items = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM bangumi_items WHERE rule_id = ? AND season = ?",
                    (rid, season_num),
                ).fetchall()
            ]
        archived_eps = {
            int(it["episode"])
            for it in r_items
            if it["status"] == "archived" and it["episode"] is not None and str(it["item_id"]) not in missing_disk_ids
        }
        active_eps = {
            int(it["episode"])
            for it in r_items
            if it["status"] in ("queued", "downloading", "completed")
            and it["episode"] is not None
            and str(it["item_id"]) not in orphan_ids
        }
        error_eps = {
            int(it["episode"])
            for it in r_items
            if (it["status"] == "error" or str(it["item_id"]) in missing_disk_ids) and it["episode"] is not None
        }
        upper = max([0, *archived_eps, *active_eps, *error_eps, int(rule.get("latest_episode") or 0)])
        missing_eps = sorted(ep for ep in range(1, upper + 1) if ep not in archived_eps and ep not in active_eps)
        total_missing += len(missing_eps)
        rule_detail: dict[str, Any] = {
            "rule_id": rid,
            "title": rule.get("official_title") or rule.get("raw_title"),
            "missing_episodes": missing_eps,
            "pushed": [],
            "unresolved": [],
        }
        if dry_run or not missing_eps:
            details.append(rule_detail)
            continue

        base_queries: list[str] = []
        for q_cand in (rule.get("official_title"), rule.get("raw_title"), rule.get("alt_title")):
            c = str(q_cand or "").strip()
            if c and c not in base_queries:
                base_queries.append(c)
            cleaned = re.sub(r"[：:·・!！?？]+", " ", c).strip()
            if cleaned and cleaned not in base_queries:
                base_queries.append(cleaned)

        for ep in missing_eps:
            tried_hashes = {
                str(it.get("info_hash") or "").upper()
                for it in r_items
                if it.get("episode") == ep and it.get("info_hash")
            }
            bad_same_dl = {
                str(it.get("info_hash") or "").upper()
                for it in r_items
                if it.get("episode") == ep
                and it.get("info_hash")
                and str(it.get("downloader") or "aria2").lower() == dl_client
                and it.get("status") in ("error", "replaced")
            }
            best_pick: tuple[int, dict[str, Any], str] | None = None

            # Pass 1: base title queries across sources; Pass 2: targeted `<title> <ep:02d>` if unfound
            search_batches: list[list[str]] = [base_queries]
            ep_queries = [f"{bq} {ep:02d}" for bq in base_queries[:2]]
            if ep_queries:
                search_batches.append(ep_queries)

            for batch_idx, q_list in enumerate(search_batches):
                if batch_idx > 0 and best_pick is not None:
                    break
                for src in BACKFILL_SOURCE_ORDER:
                    for q in q_list:
                        cands = _fetch_rss_cached(
                            mgr, src, q, cache=rss_cache, parse_rss_fn=parse_rss_fn, fetch_rss_fn=fetch_rss_fn, hide_jav=hide_jav
                        )
                        for cand in cands:
                            sc = _score_backfill_candidate(
                                cand, rule=rule, target_ep=ep, tried_hashes=tried_hashes, bad_same_dl_hashes=bad_same_dl
                            )
                            if sc is not None and (best_pick is None or sc > best_pick[0]):
                                best_pick = (sc, cand, src)
                        if best_pick and best_pick[0] >= 110:
                            break
                    if best_pick and best_pick[0] >= 110:
                        break

            if best_pick is None:
                entry = {"rule_id": rid, "title": rule_detail["title"], "episode": ep, "reason": "多源均未匹配到对应集数"}
                unresolved.append(entry)
                rule_detail["unresolved"].append(entry)
                continue

            _, picked, picked_src = best_pick
            ok_push, gid, push_err = _push_and_record_episode(
                mgr, picked=picked, rule_id=rid, feed_id=rule.get("feed_id") or "",
                season=season_num, episode=int(ep), dl_client=dl_client,
                utc_now_fn=utc_now_fn, replace_errors_for_ep=True, refresh_counters=True, push_fn=push_fn,
            )

            if ok_push:
                total_pushed += 1
                rule_detail["pushed"].append({"episode": ep, "source": picked_src, "item_id": picked["item_id"], "gid": gid})
            else:
                entry = {"rule_id": rid, "title": rule_detail["title"], "episode": ep, "reason": f"推送失败 ({picked_src}): {push_err}"}
                unresolved.append(entry)
                rule_detail["unresolved"].append(entry)

        details.append(rule_detail)

    return {
        "ok": True,
        "dry_run": dry_run,
        "rules_checked": len(target_rules),
        "orphans_cleaned": int(rec["deduped"]) + int(rec["orphaned"]) + int(rec.get("missing_disk", 0)),
        "missing_found": total_missing,
        "pushed_count": total_pushed,
        "unresolved": unresolved,
        "details": details,
    }

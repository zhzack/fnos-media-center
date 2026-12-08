"""Multi-source episode failover, stalled task detection, and cross-rule deduplication."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import sqlite3
from typing import Any, Callable

from spatial_album.bangumi.catalog_search import build_source_rss_url, norm_title_key

logger = logging.getLogger("spatial_album.autobangumi")

DEFAULT_FAILOVER_SOURCES = ("acgnx", "nyaa", "mikan", "dmhy")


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
) -> list[dict[str, Any]]:
    """Return active/queued items stuck at <=0.1% with zero speed and zero seeders beyond `stall_minutes`."""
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
            continue
        prog = float(live.get("progress") or 0.0)
        dl_speed = int(live.get("dlspeed") or live.get("download_speed") or 0)
        seeds = int(live.get("seeds") or 0)
        if prog <= 0.1 and dl_speed == 0 and seeds == 0:
            stalled.append(item)
    return stalled


def failover_episode_item(
    mgr: Any,
    item_id: str,
    *,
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

    tried_ids = {str(r["item_id"]) for r in tried_rows if r["item_id"]}
    tried_hashes = {str(r["info_hash"] or "").upper() for r in tried_rows if r["info_hash"]}
    target_ep = item.get("episode")
    if target_ep is None:
        raise RuntimeError("当前条目缺少集号，无法自动换源")

    queries = []
    for q_cand in (rule.get("official_title"), rule.get("raw_title")):
        c = str(q_cand or "").strip()
        if c and c not in queries:
            queries.append(c)

    cur_src = ""
    if item.get("feed_id"):
        with mgr._lock, mgr._connect() as conn:
            f_row = conn.execute("SELECT feed_type FROM bangumi_feeds WHERE feed_id = ?", (item["feed_id"],)).fetchone()
            if f_row:
                cur_src = str(f_row["feed_type"] or "").lower()

    sources_order = [s for s in DEFAULT_FAILOVER_SOURCES if s != cur_src] + ([cur_src] if cur_src in DEFAULT_FAILOVER_SOURCES else [])
    if not hide_jav and "sukebei" not in sources_order and cur_src == "sukebei":
        sources_order.insert(0, "sukebei")

    best_pick: tuple[int, dict[str, Any], str] | None = None
    want_res = str(rule.get("resolution") or "1080p").lower()
    failed_group = str(item.get("group_name") or "").lower()

    for src in sources_order:
        for q in queries:
            try:
                _, rss_url = build_source_rss_url(src, q, hide_jav=hide_jav)
                xml_txt = fetch_rss_fn(rss_url) if fetch_rss_fn is not None else mgr._http_get_text(rss_url)
                rss_items = parse_rss_fn(xml_txt)
            except Exception as exc:
                logger.debug("Failover fetch %s (%s) failed: %s", src, q, exc)
                continue

            for cand in rss_items:
                p = cand.get("parsed") or {}
                if p.get("is_collection"):
                    continue
                cand_hash = str(cand.get("info_hash") or "").upper()
                if cand["item_id"] in tried_ids or (cand_hash and cand_hash in tried_hashes):
                    continue
                ep_raw = p.get("episode")
                if ep_raw is None:
                    continue
                adj_ep = max(1, int(ep_raw) + int(rule.get("ep_offset") or 0))
                if adj_ep != int(target_ep):
                    continue
                if int(p.get("season") or 1) != int(rule.get("season") or 1):
                    continue

                cand_res = str(p.get("resolution") or "").lower()
                if want_res not in ("", "all", "any", "*") and cand_res and cand_res != want_res:
                    score = 10
                else:
                    score = 50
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
    p = picked.get("parsed") or {}
    dl_client = str(rule.get("downloader") or mgr.get_config()["default_downloader"] or "aria2").lower()
    staging_dir = mgr.staging_root / rule["rule_id"] / picked["item_id"]
    ok_push, gid, push_err = mgr._push_to_downloader(
        downloader=dl_client,
        raw_title=picked["raw_title"],
        magnet=picked["magnet"],
        torrent_url=picked["torrent_url"],
        info_hash=picked["info_hash"],
        staging_dir=staging_dir,
        push_fn=push_fn,
    )
    now = utc_now_fn()
    new_status = "downloading" if ok_push else "error"
    with mgr._lock, mgr._connect() as conn:
        conn.execute(
            "UPDATE bangumi_items SET status = 'replaced', error_msg = ?, updated_at = ? WHERE item_id = ?",
            (f"已自动换源 ({picked_src.upper()})", now, item_id),
        )
        conn.execute(
            """
            INSERT INTO bangumi_items (
                item_id, rule_id, feed_id, raw_title, torrent_url, magnet, info_hash,
                group_name, season, episode, version, resolution, subtitle_lang,
                file_size, published_at, downloader, gid, staging_dir, target_path,
                status, error_msg, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?)
            ON CONFLICT(item_id) DO UPDATE SET
                gid = excluded.gid, staging_dir = excluded.staging_dir,
                status = excluded.status, error_msg = excluded.error_msg, updated_at = excluded.updated_at
            """,
            (
                picked["item_id"],
                rule["rule_id"],
                item.get("feed_id") or "",
                picked["raw_title"],
                picked["torrent_url"],
                picked["magnet"],
                picked["info_hash"],
                p.get("group_name") or "",
                int(item.get("season") or 1),
                int(target_ep),
                int(p.get("version") or 1),
                p.get("resolution") or "",
                p.get("subtitle_lang") or "",
                picked.get("file_size") or "",
                picked.get("published_at") or "",
                dl_client,
                gid,
                str(staging_dir),
                new_status,
                push_err[:300] if not ok_push else "",
                now,
                now,
            ),
        )
    if not ok_push:
        raise RuntimeError(f"备选源推送失败 ({picked_src}): {push_err}")
    return {
        "ok": True,
        "item_id": picked["item_id"],
        "replaced_item_id": item_id,
        "source": picked_src,
        "raw_title": picked["raw_title"],
        "gid": gid,
    }

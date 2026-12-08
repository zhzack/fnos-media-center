"""Native AutoBangumi engine: RSS subscription, fansub parsing, Aria2/qB push, standard renaming & auto-scraping."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import threading
import time
from typing import Any
from urllib.parse import quote
import uuid

import httpx

from media_core.bangumi_parser import build_standard_anime_path
from spatial_album import migrations
from spatial_album.acquire.contract import is_inproc_hub_url
from spatial_album.bangumi import archive_guard, catalog_search, downloader_bridge, failover
from spatial_album.scraper_and_subs import (
    ScraperConfig,
    apply_candidate_to_folder,
    search_network_candidates,
)
from spatial_album.thumbs import VIDEO_EXTS

logger = logging.getLogger("spatial_album.autobangumi")

SUBTITLE_EXTS = {".ass", ".srt", ".ssa", ".vtt", ".sub"}


# 8090 的 /api/download 最坏路径要先抓 .torrent（8s）再回退 aria2 RPC（5s），
# 原先 12s 客户端超时会先断开，批量订阅时留下大量 gid 为空的 timed out 记录。
PUSH_HTTP_TIMEOUT = float(os.environ.get("BANGUMI_PUSH_TIMEOUT", "30"))
PUSH_MAX_ATTEMPTS = max(1, int(os.environ.get("BANGUMI_PUSH_ATTEMPTS", "3")))
_PUSH_BACKOFF_SEC = (0.5, 1.5, 3.0)


def _is_retryable_push_error(err: str, status: int = 200) -> bool:
    """Only retry transient failures; never retry a deterministic business rejection."""
    if status >= 500:
        return True
    low = err.lower()
    return any(
        token in low
        for token in ("timed out", "timeout", "connect", "temporarily", "reset by peer", "502", "503", "504")
    )


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _norm_key(text: str) -> str:
    return catalog_search.norm_title_key(text)


def _detect_feed_type(url: str) -> str:
    return catalog_search.detect_feed_type(url)


parse_rss_xml = catalog_search.parse_rss_xml


class AutoBangumiManager:
    """Manage AutoBangumi RSS feeds, anime rules, auto-downloading, standard renaming, and Bangumi calendar."""

    def __init__(self, store: Any, movie_store: Any, *, acquire_port: Any = None) -> None:
        self.store = store
        self.movie_store = movie_store
        self.acquire_port = acquire_port
        self.db_path: Path = movie_store.db_path
        self.staging_root: Path = movie_store.media_cache_dir / "bangumi_staging"
        self.staging_root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            migrations.apply(conn, "movies")

    # ================= Settings & Overview =================

    def get_config(self) -> dict[str, Any]:
        cfg = self.store.get_settings()
        default_root = str(cfg.get("bangumi_default_save_root") or "").strip()
        if not default_root:
            libs = self.movie_store.list_libraries(exclude_jav=True)
            anime_lib = next((l for l in libs if str(l.get("category") or "").lower() == "anime"), None)
            if anime_lib:
                default_root = str(anime_lib.get("root_path") or "")
            elif libs:
                default_root = str(libs[0].get("root_path") or "")
        return {
            "enabled": bool(cfg.get("bangumi_enabled", True)),
            "poll_interval_min": max(5, min(360, int(cfg.get("bangumi_poll_interval_min") or 30))),
            "default_downloader": str(cfg.get("bangumi_default_downloader") or "aria2").strip().lower() or "aria2",
            "default_save_root": default_root,
            "default_rename_mode": str(cfg.get("bangumi_default_rename_mode") or "move").strip().lower() or "move",
            "default_exclude": str(cfg.get("bangumi_default_exclude") if cfg.get("bangumi_default_exclude") is not None else "720p|合集|BIG5"),
            "auto_scrape": bool(cfg.get("bangumi_auto_scrape", True)),
        }

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        mapped: dict[str, Any] = {}
        if "enabled" in patch:
            mapped["bangumi_enabled"] = bool(patch["enabled"])
        if "poll_interval_min" in patch:
            mapped["bangumi_poll_interval_min"] = max(5, min(360, int(patch["poll_interval_min"] or 30)))
        if "default_downloader" in patch:
            dl = str(patch["default_downloader"] or "aria2").strip().lower()
            mapped["bangumi_default_downloader"] = dl if dl in ("aria2", "qb") else "aria2"
        if "default_save_root" in patch:
            mapped["bangumi_default_save_root"] = str(patch["default_save_root"] or "").strip()
        if "default_rename_mode" in patch:
            rm = str(patch["default_rename_mode"] or "move").strip().lower()
            mapped["bangumi_default_rename_mode"] = rm if rm in ("move", "hardlink", "copy") else "move"
        if "default_exclude" in patch:
            mapped["bangumi_default_exclude"] = str(patch["default_exclude"] or "").strip()
        if "auto_scrape" in patch:
            mapped["bangumi_auto_scrape"] = bool(patch["auto_scrape"])
        if mapped:
            self.store.update_settings(mapped)
        if patch.get("apply_downloader_to_rules") and "bangumi_default_downloader" in mapped:
            self.switch_all_rules_downloader(mapped["bangumi_default_downloader"])
        return self.get_config()

    def switch_all_rules_downloader(self, downloader: str) -> dict[str, Any]:
        dl = str(downloader or "").strip().lower()
        if dl not in ("aria2", "qb"):
            raise ValueError("不支持的下载器类型，仅支持 aria2 / qb")
        self.store.update_settings({"bangumi_default_downloader": dl})
        now = _utc_now()
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE bangumi_rules SET downloader = ?, updated_at = ?", (dl, now))
        return {"ok": True, "downloader": dl, "updated_rules": int(cur.rowcount or 0)}

    def backfill_missing(
        self,
        *,
        rule_id: str = "",
        dry_run: bool = False,
        fetch_rss_fn: Any = None,
        push_fn: Any = None,
        live_snapshot_override: Any = None,
    ) -> dict[str, Any]:
        return failover.backfill_missing_episodes(
            self,
            rule_id=rule_id,
            dry_run=dry_run,
            parse_rss_fn=parse_rss_xml,
            utc_now_fn=_utc_now,
            fetch_rss_fn=fetch_rss_fn,
            push_fn=push_fn,
            live_snapshot_override=live_snapshot_override,
            hide_jav=bool(self.store.get_settings().get("hide_jav", False)),
        )

    def _hub_base_url(self) -> str:
        cfg = self.store.get_settings()
        raw = str(cfg.get("media_hub_url") or os.environ.get("SPATIAL_MEDIA_HUB_URL", "")).strip().rstrip("/")
        if getattr(self, "acquire_port", None) is not None and raw.lower() in ("", "http://127.0.0.1:8090", "http://localhost:8090"):
            return ""
        return raw or ("" if getattr(self, "acquire_port", None) is not None else "http://127.0.0.1:8090")

    def _scraper_config(self) -> ScraperConfig:
        return ScraperConfig.from_settings(
            self.store.get_settings(),
            asset_cache_dir=str(self.movie_store.media_cache_dir),
        )

    def get_overview(self) -> dict[str, Any]:
        cfg = self.get_config()
        with self._lock, self._connect() as conn:
            feed_count = int(conn.execute("SELECT COUNT(*) FROM bangumi_feeds").fetchone()[0] or 0)
            enabled_feeds = int(conn.execute("SELECT COUNT(*) FROM bangumi_feeds WHERE enabled = 1").fetchone()[0] or 0)
            rule_count = int(conn.execute("SELECT COUNT(*) FROM bangumi_rules").fetchone()[0] or 0)
            active_rules = int(conn.execute("SELECT COUNT(*) FROM bangumi_rules WHERE enabled = 1").fetchone()[0] or 0)
            downloading_cnt = int(conn.execute("SELECT COUNT(*) FROM bangumi_items WHERE status IN ('queued', 'downloading')").fetchone()[0] or 0)
            archived_cnt = int(conn.execute("SELECT COUNT(*) FROM bangumi_items WHERE status = 'archived'").fetchone()[0] or 0)
            error_cnt = int(conn.execute("SELECT COUNT(*) FROM bangumi_items WHERE status = 'error'").fetchone()[0] or 0)
        libs = self.movie_store.list_libraries(exclude_jav=True)
        return {
            "config": cfg,
            "feed_count": feed_count,
            "enabled_feed_count": enabled_feeds,
            "rule_count": rule_count,
            "active_rule_count": active_rules,
            "downloading_count": downloading_cnt,
            "archived_count": archived_cnt,
            "error_count": error_cnt,
            "libraries": libs,
        }

    # ================= HTTP Helpers (with Proxy Fallback) =================

    def _http_get_text(self, url: str, *, timeout: float = 12.0, proxy_first: bool = True) -> str:
        scfg = self._scraper_config()
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36",
            "Accept": "application/rss+xml, application/xml, text/xml, application/json, */*",
        }
        p_url = scfg.http_proxy or None
        proxies = (p_url, None) if (proxy_first and p_url) else ((None, p_url) if p_url else (None,))
        last_err: Exception | None = None
        seen: list[str | None] = []
        for pr in proxies:
            if pr not in seen:
                seen.append(pr)
        for px in seen:
            try:
                with httpx.Client(timeout=timeout, proxy=px, follow_redirects=True) as cli:
                    r = cli.get(url, headers=headers)
                    if r.status_code == 200 and r.text.strip():
                        return r.text
                    last_err = RuntimeError(f"HTTP {r.status_code}")
            except Exception as exc:
                last_err = exc
                continue
        raise RuntimeError(f"拉取远程地址失败 ({url}): {last_err}")

    def _http_get_json(self, url: str, *, timeout: float = 8.0, proxy_first: bool = False) -> Any | None:
        try:
            txt = self._http_get_text(url, timeout=timeout, proxy_first=proxy_first)
            return json.loads(txt)
        except Exception:
            return None

    # ================= RSS Feeds CRUD & Live Preview =================

    def list_feeds(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM bangumi_feeds ORDER BY created_at DESC").fetchall()
        return [{**dict(r), "enabled": bool(r["enabled"]), "aggregate": bool(r["aggregate"])} for r in rows]

    def add_feed(
        self,
        *,
        name: str,
        url: str,
        feed_type: str = "auto",
        aggregate: bool = True,
        enabled: bool = True,
    ) -> dict[str, Any]:
        clean_url = str(url or "").strip()
        if not clean_url or not re.match(r"^https?://", clean_url, re.I):
            raise ValueError("请输入有效的 HTTP/HTTPS RSS 订阅链接")
        ftype = _detect_feed_type(clean_url) if (not feed_type or feed_type == "auto") else feed_type.strip().lower()
        clean_name = str(name or "").strip() or f"{ftype.upper()} 订阅源"
        fid = f"feed_{uuid.uuid4().hex[:10]}"
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO bangumi_feeds (feed_id, name, url, feed_type, enabled, aggregate, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(url) DO UPDATE SET
                    name = excluded.name,
                    feed_type = excluded.feed_type,
                    enabled = excluded.enabled,
                    aggregate = excluded.aggregate
                """,
                (fid, clean_name, clean_url, ftype, 1 if enabled else 0, 1 if aggregate else 0, now),
            )
            row = conn.execute("SELECT * FROM bangumi_feeds WHERE url = ?", (clean_url,)).fetchone()
        return {**dict(row), "enabled": bool(row["enabled"]), "aggregate": bool(row["aggregate"])}

    def update_feed(self, feed_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM bangumi_feeds WHERE feed_id = ?", (feed_id,)).fetchone()
            if not row:
                return None
            new_name = str(patch.get("name", row["name"])).strip() or row["name"]
            new_url = str(patch.get("url", row["url"])).strip() or row["url"]
            new_type = str(patch.get("feed_type", row["feed_type"])).strip().lower() or _detect_feed_type(new_url)
            new_en = 1 if bool(patch.get("enabled", bool(row["enabled"]))) else 0
            new_agg = 1 if bool(patch.get("aggregate", bool(row["aggregate"]))) else 0
            conn.execute(
                "UPDATE bangumi_feeds SET name = ?, url = ?, feed_type = ?, enabled = ?, aggregate = ? WHERE feed_id = ?",
                (new_name, new_url, new_type, new_en, new_agg, feed_id),
            )
            updated = conn.execute("SELECT * FROM bangumi_feeds WHERE feed_id = ?", (feed_id,)).fetchone()
        return {**dict(updated), "enabled": bool(updated["enabled"]), "aggregate": bool(updated["aggregate"])}

    def delete_feed(self, feed_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM bangumi_feeds WHERE feed_id = ?", (feed_id,))
        return int(cur.rowcount or 0) > 0

    def preview_rss(self, url: str, *, fetch_rss_fn: Any = None) -> dict[str, Any]:
        clean_url = str(url or "").strip()
        if not clean_url:
            raise ValueError("RSS 链接不能为空")
        xml_text = fetch_rss_fn(clean_url) if fetch_rss_fn is not None else self._http_get_text(clean_url)
        items = parse_rss_xml(xml_text)
        groups_map: dict[tuple[str, int], dict[str, Any]] = {}
        for it in items:
            p = it["parsed"]
            if p["is_collection"]:
                continue
            key = (_norm_key(p["title"]), int(p["season"]))
            if key not in groups_map:
                groups_map[key] = {
                    "title": p["title"],
                    "alt_title": p["alt_title"],
                    "season": p["season"],
                    "groups": [],
                    "resolutions": [],
                    "episodes": [],
                    "sample_count": 0,
                }
            g = groups_map[key]
            g["sample_count"] += 1
            if p["group_name"] and p["group_name"] not in g["groups"]:
                g["groups"].append(p["group_name"])
            if p["resolution"] and p["resolution"] not in g["resolutions"]:
                g["resolutions"].append(p["resolution"])
            if p["episode"] is not None and p["episode"] not in g["episodes"]:
                g["episodes"].append(p["episode"])
        detected = list(groups_map.values())
        for d in detected:
            d["episodes"].sort()
        return {
            "url": clean_url,
            "feed_type": _detect_feed_type(clean_url),
            "item_count": len(items),
            "detected_shows": detected[:30],
            "items": items[:40],
        }

    # ================= Bangumi.tv Calendar & Metadata Enrichment =================

    def _enrich_anime_metadata(self, title: str, alt_title: str = "") -> dict[str, Any]:
        clean_q = str(title or "").strip()
        if not clean_q:
            return {}
        cache_key = f"bgm_meta:{_norm_key(clean_q)}"
        cached = self.movie_store.get_scrape_cache("bangumi_meta", cache_key, max_age_sec=14 * 86400)
        if isinstance(cached, dict) and cached:
            return cached

        result: dict[str, Any] = {}
        # 1. Try Bangumi.tv subject search (type=2 Anime)
        for q_try in [q for q in (clean_q, alt_title) if str(q or "").strip()]:
            data = self._http_get_json(
                f"https://api.bgm.tv/search/subject/{quote(q_try)}?type=2&responseGroup=small&max_results=5",
                timeout=6.0,
                proxy_first=False,
            )
            lst = (data or {}).get("list") if isinstance(data, dict) else None
            if isinstance(lst, list) and lst:
                top = lst[0]
                imgs = top.get("images") or {}
                poster = str(imgs.get("large") or imgs.get("common") or imgs.get("medium") or "")
                wd = 0
                if isinstance(top.get("air_weekday"), int):
                    wd = int(top["air_weekday"])
                result = {
                    "official_title": str(top.get("name_cn") or top.get("name") or clean_q).strip(),
                    "poster_url": poster,
                    "backdrop_url": poster,
                    "bangumi_id": str(top.get("id") or ""),
                    "air_weekday": wd,
                    "total_episodes": int(top.get("eps") or top.get("eps_count") or 0),
                }
                break

        # 2. Enrich or fallback via TMDB TV search if configured
        scfg = self._scraper_config()
        if scfg.tmdb_api_key and (not result.get("poster_url") or not result.get("tmdb_id")):
            try:
                from media_clients.tmdb import TmdbClient

                cli = TmdbClient(scfg.tmdb_api_key, proxy=scfg.http_proxy or None)
                cands = cli.search(result.get("official_title") or clean_q, endpoint="tv", limit=2)
                if not cands and alt_title:
                    cands = cli.search(alt_title, endpoint="tv", limit=2)
                if cands:
                    c0 = cands[0]
                    result.setdefault("official_title", str(c0.get("title") or clean_q))
                    if not result.get("poster_url") and c0.get("poster_url"):
                        result["poster_url"] = str(c0["poster_url"])
                    if c0.get("fanart_url"):
                        result["backdrop_url"] = str(c0["fanart_url"])
                    result["tmdb_id"] = str(c0.get("source_id") or "")
            except Exception:
                pass

        if result:
            self.movie_store.set_scrape_cache("bangumi_meta", cache_key, result, query_norm=clean_q.lower(), source="bangumi")
        return result

    def get_calendar(self, *, refresh: bool = False) -> dict[str, Any]:
        """Fetch live Bangumi.tv weekly broadcast schedule (cached in SQLite) cross-referenced with rules & local anime."""
        days_raw: list[dict[str, Any]] = []
        from_cache = False
        if not refresh:
            cached = self.movie_store.get_scrape_cache("bangumi_calendar", "weekly", max_age_sec=12 * 3600)
            if isinstance(cached, list) and cached:
                days_raw = cached
                from_cache = True
        if not days_raw:
            data = self._http_get_json("https://api.bgm.tv/calendar", timeout=8.0, proxy_first=False)
            if isinstance(data, list) and data:
                days_raw = data
                self.movie_store.set_scrape_cache("bangumi_calendar", "weekly", days_raw, query_norm="calendar", source="bangumi")

        rules = self.list_rules()
        rules_by_bgm = {str(r["bangumi_id"]): r["rule_id"] for r in rules if r.get("bangumi_id")}
        rules_by_title = {_norm_key(r["official_title"]): r["rule_id"] for r in rules if r.get("official_title")}
        local_idx = self.movie_store._local_title_index(exclude_jav=True)

        days_out: list[dict[str, Any]] = []
        for day_obj in days_raw:
            wd_info = day_obj.get("weekday") or {}
            wd_id = int(wd_info.get("id") or 0)
            items_out: list[dict[str, Any]] = []
            for it in day_obj.get("items") or []:
                bid = str(it.get("id") or "")
                cn_name = str(it.get("name_cn") or "").strip()
                orig_name = str(it.get("name") or "").strip()
                display_title = cn_name or orig_name
                if not display_title:
                    continue
                imgs = it.get("images") or {}
                poster = str(imgs.get("large") or imgs.get("common") or imgs.get("medium") or "")
                rating = float(((it.get("rating") or {}).get("score")) or 0.0)
                sub_rule_id = rules_by_bgm.get(bid) or rules_by_title.get(_norm_key(display_title)) or rules_by_title.get(_norm_key(orig_name))
                local_mid = self.movie_store._match_in_local(display_title, orig_name, local_idx)
                items_out.append({
                    "bangumi_id": bid,
                    "title": display_title,
                    "original_title": orig_name,
                    "air_date": str(it.get("air_date") or ""),
                    "air_weekday": wd_id,
                    "rating": round(rating, 1),
                    "poster_url": poster,
                    "subscribed": sub_rule_id is not None,
                    "rule_id": sub_rule_id or "",
                    "in_library": local_mid is not None,
                    "local_movie_id": local_mid,
                })
            days_out.append({
                "weekday": wd_id,
                "label_cn": str(wd_info.get("cn") or f"星期{wd_id}"),
                "label_en": str(wd_info.get("en") or ""),
                "items": items_out,
            })
        return {"from_cache": from_cache, "days": days_out}

    def search_anime_catalog(self, query: str, *, limit: int = 20) -> list[dict[str, Any]]:
        """Search all-era anime via Bangumi.tv and annotate subscribed/local library status."""
        rules = self.list_rules(enabled_only=False)
        sub_ids = {str(r["bangumi_id"]) for r in rules if r.get("bangumi_id")}
        sub_keys = {_norm_key(k) for r in rules for k in (r.get("official_title") or "", r.get("raw_title") or "") if k}
        local_idx = self.movie_store._local_title_index(exclude_jav=True)
        return catalog_search.search_all_era_anime(
            query,
            http_get_json=lambda u: self._http_get_json(u, timeout=8.0, proxy_first=True),
            subscribed_bangumi_ids=sub_ids,
            subscribed_title_keys=sub_keys,
            match_in_local=lambda t, orig: self.movie_store._match_in_local(t, orig, local_idx),
            limit=limit,
        )

    # ================= Rules CRUD =================

    def _serialize_rule(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            tags = json.loads(d.pop("filter_tags_json", "[]") or "[]")
        except Exception:
            tags = []
        d["filter_tags"] = tags
        d["enabled"] = bool(d.get("enabled", 1))
        d["auto_scrape"] = bool(d.get("auto_scrape", 1))
        return d

    def list_rules(self, *, enabled_only: bool = False) -> list[dict[str, Any]]:
        where = "WHERE enabled = 1" if enabled_only else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM bangumi_rules {where} ORDER BY enabled DESC, air_weekday ASC, updated_at DESC"
            ).fetchall()
        return catalog_search.annotate_rules_with_library([self._serialize_rule(r) for r in rows], self.movie_store)

    def get_rule(self, rule_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM bangumi_rules WHERE rule_id = ?", (rule_id,)).fetchone()
        return self._serialize_rule(row) if row else None

    def create_rule(
        self,
        payload: dict[str, Any],
        *,
        auto_enrich: bool = True,
        enrich_fn: Any = None,
    ) -> dict[str, Any]:
        cfg = self.get_config()
        raw_title = str(payload.get("raw_title") or payload.get("official_title") or "").strip()
        if not raw_title:
            raise ValueError("番剧名称不能为空")

        official_title = str(payload.get("official_title") or "").strip()
        poster_url = str(payload.get("poster_url") or "").strip()
        backdrop_url = str(payload.get("backdrop_url") or "").strip()
        bangumi_id = str(payload.get("bangumi_id") or "").strip()
        tmdb_id = str(payload.get("tmdb_id") or "").strip()
        air_weekday = int(payload.get("air_weekday") or 0)
        total_eps = int(payload.get("total_episodes") or 0)

        if auto_enrich and (not official_title or not poster_url or not bangumi_id):
            enriched = (
                enrich_fn(raw_title, str(payload.get("alt_title") or ""))
                if enrich_fn is not None
                else self._enrich_anime_metadata(official_title or raw_title, str(payload.get("alt_title") or ""))
            )
            if isinstance(enriched, dict):
                official_title = official_title or str(enriched.get("official_title") or "")
                poster_url = poster_url or str(enriched.get("poster_url") or "")
                backdrop_url = backdrop_url or str(enriched.get("backdrop_url") or "")
                bangumi_id = bangumi_id or str(enriched.get("bangumi_id") or "")
                tmdb_id = tmdb_id or str(enriched.get("tmdb_id") or "")
                if not air_weekday:
                    air_weekday = int(enriched.get("air_weekday") or 0)
                if not total_eps:
                    total_eps = int(enriched.get("total_episodes") or 0)

        official_title = official_title or raw_title
        rule_id = str(payload.get("rule_id") or f"bg_{uuid.uuid4().hex[:10]}")
        season = max(0, int(payload.get("season") if payload.get("season") is not None else 1))
        downloader = str(payload.get("downloader") or cfg["default_downloader"]).strip().lower()
        if downloader not in ("aria2", "qb"):
            downloader = "aria2"
        rename_mode = str(payload.get("rename_mode") or cfg["default_rename_mode"]).strip().lower()
        if rename_mode not in ("move", "hardlink", "copy"):
            rename_mode = "move"
        save_root = str(payload.get("save_root") or cfg["default_save_root"]).strip()
        exclude_regex = (
            str(payload["exclude_regex"]).strip()
            if "exclude_regex" in payload and payload["exclude_regex"] is not None
            else cfg["default_exclude"]
        )
        now = _utc_now()

        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO bangumi_rules (
                    rule_id, feed_id, official_title, raw_title, season, season_raw,
                    group_name, subtitle_lang, resolution, include_regex, exclude_regex,
                    ep_offset, downloader, save_root, rename_mode,
                    poster_url, backdrop_url, bangumi_id, tmdb_id, air_weekday,
                    total_episodes, downloaded_episodes, latest_episode,
                    enabled, auto_scrape, filter_tags_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, ?)
                """,
                (
                    rule_id,
                    str(payload.get("feed_id") or ""),
                    official_title,
                    raw_title,
                    season,
                    str(payload.get("season_raw") or ""),
                    str(payload.get("group_name") or "").strip(),
                    str(payload.get("subtitle_lang") or "").strip(),
                    str(payload.get("resolution") or "1080p").strip().lower(),
                    str(payload.get("include_regex") or "").strip(),
                    exclude_regex,
                    int(payload.get("ep_offset") or 0),
                    downloader,
                    save_root,
                    rename_mode,
                    poster_url,
                    backdrop_url,
                    bangumi_id,
                    tmdb_id,
                    air_weekday,
                    total_eps,
                    1 if bool(payload.get("enabled", True)) else 0,
                    1 if bool(payload.get("auto_scrape", cfg["auto_scrape"])) else 0,
                    json.dumps(list(payload.get("filter_tags") or []), ensure_ascii=False),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM bangumi_rules WHERE rule_id = ?", (rule_id,)).fetchone()
        return self._serialize_rule(row)

    def update_rule(self, rule_id: str, patch: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM bangumi_rules WHERE rule_id = ?", (rule_id,)).fetchone()
            if not row:
                return None
            allowed_str = (
                "feed_id", "official_title", "raw_title", "season_raw", "group_name",
                "subtitle_lang", "resolution", "include_regex", "exclude_regex",
                "downloader", "save_root", "rename_mode", "poster_url", "backdrop_url",
                "bangumi_id", "tmdb_id",
            )
            allowed_int = ("season", "ep_offset", "air_weekday", "total_episodes")
            sets: list[str] = []
            vals: list[Any] = []
            for k in allowed_str:
                if k in patch and patch[k] is not None:
                    sets.append(f"{k} = ?")
                    vals.append(str(patch[k]).strip())
            for k in allowed_int:
                if k in patch and patch[k] is not None:
                    sets.append(f"{k} = ?")
                    vals.append(int(patch[k]))
            if "enabled" in patch and patch["enabled"] is not None:
                sets.append("enabled = ?")
                vals.append(1 if bool(patch["enabled"]) else 0)
            if "auto_scrape" in patch and patch["auto_scrape"] is not None:
                sets.append("auto_scrape = ?")
                vals.append(1 if bool(patch["auto_scrape"]) else 0)
            if "filter_tags" in patch and isinstance(patch["filter_tags"], list):
                sets.append("filter_tags_json = ?")
                vals.append(json.dumps(patch["filter_tags"], ensure_ascii=False))
            if not sets:
                return self._serialize_rule(row)
            sets.append("updated_at = ?")
            vals.append(_utc_now())
            vals.append(rule_id)
            conn.execute(f"UPDATE bangumi_rules SET {', '.join(sets)} WHERE rule_id = ?", tuple(vals))
            updated = conn.execute("SELECT * FROM bangumi_rules WHERE rule_id = ?", (rule_id,)).fetchone()
        return self._serialize_rule(updated)

    def delete_rule(self, rule_id: str, *, delete_items: bool = False) -> bool:
        with self._lock, self._connect() as conn:
            if delete_items:
                conn.execute("DELETE FROM bangumi_items WHERE rule_id = ?", (rule_id,))
            cur = conn.execute("DELETE FROM bangumi_rules WHERE rule_id = ?", (rule_id,))
        return int(cur.rowcount or 0) > 0

    def quick_subscribe_anime(
        self,
        *,
        title: str,
        official_title: str = "",
        source: str = "mikan",
        season: int = 1,
        group_name: str = "",
        resolution: str = "1080p",
        bangumi_id: str = "",
        poster_url: str = "",
        air_weekday: int = 0,
        total_episodes: int = 0,
        downloader: str = "",
        save_root: str = "",
        poll_now: bool = False,
        fetch_rss_fn: Any = None,
        push_fn: Any = None,
    ) -> dict[str, Any]:
        """One-click subscribe to an anime by generating its Mikan/ACGNX/Nyaa/Sukebei/DMHY RSS feed."""
        q = str(title or official_title).strip()
        hide_jav = bool(self.store.get_settings().get("hide_jav", False))
        src_low, rss_url = catalog_search.build_source_rss_url(source, q, hide_jav=hide_jav)

        feed = self.add_feed(
            name=f"{official_title or q} ({src_low.upper()})",
            url=rss_url,
            feed_type=src_low,
            aggregate=False,
            enabled=True,
        )
        rule = self.create_rule(
            {
                "feed_id": feed["feed_id"],
                "official_title": official_title or q,
                "raw_title": q,
                "season": season,
                "group_name": group_name,
                "resolution": resolution,
                "bangumi_id": bangumi_id,
                "poster_url": poster_url,
                "air_weekday": air_weekday,
                "total_episodes": total_episodes,
                "downloader": downloader or None,
                "save_root": save_root or None,
            },
            auto_enrich=not (poster_url and bangumi_id),
        )
        poll_res = None
        if poll_now:
            poll_res = self.poll_feeds(feed_id=feed["feed_id"], fetch_rss_fn=fetch_rss_fn, push_fn=push_fn)
        return {"ok": True, "feed": feed, "rule": rule, "poll": poll_res}

    # ================= Rule Matching, RSS Polling & Downloader Push =================

    @staticmethod
    def _rule_matches_item(rule: dict[str, Any], raw_title: str, parsed: dict[str, Any]) -> tuple[bool, str]:
        if parsed.get("is_collection"):
            return False, "跳过合集/全集包"

        # 1. Title matching (normalized containment against raw_title or official_title)
        p_titles = [_norm_key(parsed.get("title") or ""), _norm_key(parsed.get("alt_title") or ""), _norm_key(raw_title)]
        r_keys = [k for k in (_norm_key(rule.get("raw_title") or ""), _norm_key(rule.get("official_title") or "")) if len(k) >= 2]
        title_hit = any(rk in pt or (len(pt) >= 3 and pt in rk) for rk in r_keys for pt in p_titles if pt)
        if not title_hit:
            return False, "片名不匹配"

        # 2. Season check (when feed is shared/aggregate, enforce season match)
        if int(parsed.get("season") or 1) != int(rule.get("season") or 1):
            return False, f"季度不匹配 (S{parsed.get('season')} != S{rule.get('season')})"

        # 3. Fansub group filter
        want_grp = str(rule.get("group_name") or "").strip().lower()
        if want_grp:
            got_grp = str(parsed.get("group_name") or "").strip().lower()
            if want_grp not in got_grp and want_grp not in raw_title.lower():
                return False, f"字幕组不匹配 ({parsed.get('group_name') or '无'})"

        # 4. Resolution filter
        want_res = str(rule.get("resolution") or "").strip().lower()
        if want_res and want_res not in ("all", "any", "*"):
            got_res = str(parsed.get("resolution") or "").strip().lower()
            if got_res and got_res != want_res:
                return False, f"分辨率不匹配 ({got_res} != {want_res})"

        # 5. Subtitle language filter
        want_sub = str(rule.get("subtitle_lang") or "").strip().lower()
        if want_sub and want_sub not in ("all", "any"):
            hay_sub = f"{parsed.get('subtitle_lang', '')} {raw_title}".lower()
            if want_sub not in hay_sub:
                return False, f"字幕语言不匹配 ({want_sub})"

        # 6. Include / Exclude regex
        inc_re = str(rule.get("include_regex") or "").strip()
        if inc_re:
            try:
                if not re.search(inc_re, raw_title, re.I):
                    return False, "未命中包含正则"
            except re.error:
                if inc_re.lower() not in raw_title.lower():
                    return False, "未命中包含词"

        exc_re = str(rule.get("exclude_regex") or "").strip()
        if exc_re:
            try:
                if re.search(exc_re, raw_title, re.I):
                    return False, "命中排除规则"
            except re.error:
                if any(tok.strip() and tok.strip().lower() in raw_title.lower() for tok in exc_re.split("|")):
                    return False, "命中排除词"

        return True, "ok"

    def _push_to_downloader(
        self,
        *,
        downloader: str,
        raw_title: str,
        magnet: str,
        torrent_url: str,
        info_hash: str,
        staging_dir: Path,
        push_fn: Any = None,
    ) -> tuple[bool, str, str]:
        staging_dir.mkdir(parents=True, exist_ok=True)
        if push_fn is not None:
            return push_fn(
                {
                    "downloader": downloader,
                    "title": raw_title,
                    "magnet": magnet,
                    "torrent_url": torrent_url,
                    "hash": info_hash,
                    "dir": str(staging_dir),
                }
            )
        base = self._hub_base_url()
        acquire_port = getattr(self, "acquire_port", None)
        if acquire_port is not None and is_inproc_hub_url(base):
            return downloader_bridge.push_inproc_downloader(
                acquire_port,
                downloader=downloader,
                raw_title=raw_title,
                magnet=magnet,
                torrent_url=torrent_url,
                info_hash=info_hash,
                staging_dir=staging_dir,
            )
        if not base:
            return False, "", "未配置 Media Hub 地址"

        def once(cli: httpx.Client) -> tuple[bool, str, str, int]:
            if downloader == "qb":
                target_uri = magnet or torrent_url
                r = cli.post(
                    f"{base}/api/qb_push",
                    json={
                        "magnets": [target_uri],
                        "category": "Bangumi",
                        "savepath": str(staging_dir),
                    },
                )
                status = r.status_code
                data = r.json() if status == 200 else {}
                if data.get("success"):
                    return True, info_hash or f"qb_{uuid.uuid4().hex[:8]}", "", status
                return False, "", str(data.get("error") or f"qB HTTP {status}"), status

            # Default: Aria2 via Media Hub /api/download (supports .torrent direct push!)
            r = cli.post(
                f"{base}/api/download",
                json={
                    "magnet": magnet,
                    "torrent_url": torrent_url,
                    "title": raw_title,
                    "dir": str(staging_dir),
                    "type": "anime",
                    "hash": info_hash,
                    "record_history": True,
                },
            )
            status = r.status_code
            data = r.json() if status == 200 else {}
            if data.get("success") and data.get("gid"):
                return True, str(data["gid"]), "", status
            return False, "", str(data.get("error") or f"Aria2 HTTP {status}"), status

        last_err = "未知错误"
        for attempt in range(PUSH_MAX_ATTEMPTS):
            try:
                with httpx.Client(timeout=PUSH_HTTP_TIMEOUT) as cli:
                    ok, gid, err, status = once(cli)
                if ok:
                    return True, gid, ""
                last_err = err
                if not _is_retryable_push_error(err, status):
                    return False, "", err
            except Exception as exc:
                last_err = str(exc)
            if attempt < PUSH_MAX_ATTEMPTS - 1:
                time.sleep(_PUSH_BACKOFF_SEC[min(attempt, len(_PUSH_BACKOFF_SEC) - 1)])
        return False, "", f"{last_err}（推送重试 {PUSH_MAX_ATTEMPTS} 次均失败）"

    def poll_feeds(
        self,
        *,
        feed_id: str = "",
        rule_id: str = "",
        dry_run: bool = False,
        fetch_rss_fn: Any = None,
        push_fn: Any = None,
        enrich_fn: Any = None,
    ) -> dict[str, Any]:
        """Poll RSS feed(s), auto-create rules for aggregate feeds, deduplicate & push new episodes."""
        all_feeds = self.list_feeds()
        if feed_id:
            target_feeds = [f for f in all_feeds if f["feed_id"] == feed_id]
        elif rule_id:
            r_obj = self.get_rule(rule_id)
            if not r_obj:
                raise FileNotFoundError("追番规则不存在")
            target_feeds = [f for f in all_feeds if f["feed_id"] == r_obj["feed_id"]] if r_obj.get("feed_id") else [f for f in all_feeds if f["enabled"]]
        else:
            target_feeds = [f for f in all_feeds if f["enabled"]]

        rules = self.list_rules(enabled_only=True)
        if rule_id:
            rules = [r for r in rules if r["rule_id"] == rule_id]

        summary: dict[str, Any] = {
            "feeds_polled": 0,
            "items_scanned": 0,
            "rules_created": 0,
            "pushed_count": 0,
            "skipped_count": 0,
            "error_count": 0,
            "pushed_items": [],
            "errors": [],
        }

        for feed in target_feeds:
            fid = feed["feed_id"]
            now = _utc_now()
            try:
                xml_text = fetch_rss_fn(feed["url"]) if fetch_rss_fn is not None else self._http_get_text(feed["url"])
                rss_items = parse_rss_xml(xml_text)
                with self._lock, self._connect() as conn:
                    conn.execute(
                        "UPDATE bangumi_feeds SET last_checked_at = ?, last_status = 'ok', last_error = '', item_count = ? WHERE feed_id = ?",
                        (now, len(rss_items), fid),
                    )
            except Exception as exc:
                err_s = str(exc)
                summary["error_count"] += 1
                summary["errors"].append(f"{feed['name']}: {err_s}")
                with self._lock, self._connect() as conn:
                    conn.execute(
                        "UPDATE bangumi_feeds SET last_checked_at = ?, last_status = 'error', last_error = ? WHERE feed_id = ?",
                        (now, err_s[:300], fid),
                    )
                continue

            summary["feeds_polled"] += 1
            summary["items_scanned"] += len(rss_items)

            # Process oldest-first so Episode 01..N push in natural order
            for it in reversed(rss_items):
                parsed = it["parsed"]
                if parsed.get("is_collection"):
                    summary["skipped_count"] += 1
                    continue

                # Find matching active rule
                matched_rule: dict[str, Any] | None = None
                for r in rules:
                    if r.get("feed_id") and r["feed_id"] != fid:
                        continue
                    ok_m, _ = self._rule_matches_item(r, it["raw_title"], parsed)
                    if ok_m:
                        matched_rule = r
                        break

                # For aggregate feeds (like Mikan MyBangumi), auto-discover & register a new rule per distinct anime!
                if matched_rule is None and feed["aggregate"] and not rule_id:
                    # Check if a disabled or same-show rule already exists so we never duplicate rules
                    p_norm = _norm_key(parsed["title"])
                    existing_any = [
                        r for r in self.list_rules(enabled_only=False)
                        if (_norm_key(r["raw_title"]) == p_norm or _norm_key(r["official_title"]) == p_norm)
                        and int(r["season"]) == int(parsed["season"])
                    ]
                    if existing_any:
                        summary["skipped_count"] += 1
                        continue
                    # Respect global default exclude regex before auto-creating a rule from noisy releases
                    cfg_exc = self.get_config().get("default_exclude") or ""
                    if cfg_exc:
                        try:
                            if re.search(cfg_exc, it["raw_title"], re.I):
                                summary["skipped_count"] += 1
                                continue
                        except re.error:
                            pass
                    if not dry_run:
                        new_rule = self.create_rule(
                            {
                                "feed_id": fid,
                                "raw_title": parsed["title"],
                                "alt_title": parsed.get("alt_title") or "",
                                "season": parsed["season"],
                                "season_raw": parsed.get("season_raw") or "",
                                "group_name": parsed.get("group_name") or "",
                                "resolution": parsed.get("resolution") or "1080p",
                                "subtitle_lang": "",
                            },
                            auto_enrich=True,
                            enrich_fn=enrich_fn,
                        )
                        rules.append(new_rule)
                        matched_rule = new_rule
                        summary["rules_created"] += 1

                if matched_rule is None:
                    summary["skipped_count"] += 1
                    continue

                # Check item-id & episode+version dedup (allow v2/v3 to replace v1!)
                ep_raw = parsed.get("episode")
                adj_ep = (max(1, int(ep_raw) + int(matched_rule.get("ep_offset") or 0))) if ep_raw is not None else None
                ver = int(parsed.get("version") or 1)
                season_num = int(matched_rule.get("season") or 1)

                with self._lock, self._connect() as conn:
                    dup_id = conn.execute(
                        "SELECT status FROM bangumi_items WHERE item_id = ?",
                        (it["item_id"],),
                    ).fetchone()
                    if dup_id and dup_id["status"] in ("queued", "downloading", "completed", "archived"):
                        summary["skipped_count"] += 1
                        continue

                    if adj_ep is not None:
                        dup_ep = conn.execute(
                            """
                            SELECT item_id, version, status FROM bangumi_items
                            WHERE rule_id = ? AND season = ? AND episode = ?
                              AND status IN ('queued', 'downloading', 'completed', 'archived')
                            ORDER BY version DESC LIMIT 1
                            """,
                            (matched_rule["rule_id"], season_num, adj_ep),
                        ).fetchone()
                        if dup_ep and int(dup_ep["version"] or 1) >= ver:
                            summary["skipped_count"] += 1
                            continue
                        if failover.has_cross_rule_episode(conn, matched_rule["official_title"], season_num, adj_ep, ver):
                            summary["skipped_count"] += 1
                            continue

                if dry_run:
                    summary["pushed_count"] += 1
                    summary["pushed_items"].append({
                        "rule": matched_rule["official_title"],
                        "raw_title": it["raw_title"],
                        "season": season_num,
                        "episode": adj_ep,
                        "version": ver,
                    })
                    continue

                dl_client = str(matched_rule.get("downloader") or "aria2").lower()
                staging_dir = self.staging_root / matched_rule["rule_id"] / it["item_id"]
                ok_push, gid, push_err = self._push_to_downloader(
                    downloader=dl_client,
                    raw_title=it["raw_title"],
                    magnet=it["magnet"],
                    torrent_url=it["torrent_url"],
                    info_hash=it["info_hash"],
                    staging_dir=staging_dir,
                    push_fn=push_fn,
                )
                status = "downloading" if ok_push else "error"
                item_now = _utc_now()
                with self._lock, self._connect() as conn:
                    conn.execute(
                        """
                        INSERT INTO bangumi_items (
                            item_id, rule_id, feed_id, raw_title, torrent_url, magnet, info_hash,
                            group_name, season, episode, version, resolution, subtitle_lang,
                            file_size, published_at, downloader, gid, staging_dir, target_path,
                            status, error_msg, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?)
                        ON CONFLICT(item_id) DO UPDATE SET
                            rule_id = excluded.rule_id,
                            gid = excluded.gid,
                            staging_dir = excluded.staging_dir,
                            status = excluded.status,
                            error_msg = excluded.error_msg,
                            updated_at = excluded.updated_at
                        """,
                        (
                            it["item_id"],
                            matched_rule["rule_id"],
                            fid,
                            it["raw_title"],
                            it["torrent_url"],
                            it["magnet"],
                            it["info_hash"],
                            parsed.get("group_name") or "",
                            season_num,
                            adj_ep,
                            ver,
                            parsed.get("resolution") or "",
                            parsed.get("subtitle_lang") or "",
                            it.get("file_size") or "",
                            it.get("published_at") or "",
                            dl_client,
                            gid,
                            str(staging_dir),
                            status,
                            push_err[:300] if not ok_push else "",
                            item_now,
                            item_now,
                        ),
                    )

                if ok_push:
                    summary["pushed_count"] += 1
                    summary["pushed_items"].append({
                        "item_id": it["item_id"],
                        "rule": matched_rule["official_title"],
                        "raw_title": it["raw_title"],
                        "season": season_num,
                        "episode": adj_ep,
                        "version": ver,
                        "gid": gid,
                    })
                else:
                    summary["error_count"] += 1
                    summary["errors"].append(f"{it['raw_title']}: {push_err}")

        return summary

    # ================= Download Sync, Standard Renaming, Archiving & Auto-Scrape =================

    def has_pending_downloads(self) -> bool:
        with self._lock, self._connect() as conn:
            cnt = conn.execute("SELECT COUNT(*) FROM bangumi_items WHERE status IN ('queued', 'downloading', 'completed')").fetchone()[0]
        return int(cnt or 0) > 0

    def list_items(
        self,
        *,
        rule_id: str = "",
        status: str = "",
        limit: int = 80,
    ) -> list[dict[str, Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if rule_id.strip():
            clauses.append("bi.rule_id = ?")
            params.append(rule_id.strip())
        if status.strip():
            clauses.append("bi.status = ?")
            params.append(status.strip())
        params.append(max(1, min(300, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT bi.*, COALESCE(br.official_title, '') AS official_title
                FROM bangumi_items bi
                LEFT JOIN bangumi_rules br ON br.rule_id = bi.rule_id
                WHERE {' AND '.join(clauses)}
                ORDER BY bi.updated_at DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [dict(r) for r in rows]

    def _fetch_live_downloader_tasks(self) -> list[dict[str, Any]]:
        return downloader_bridge.fetch_live_downloader_tasks(getattr(self, "acquire_port", None), self._hub_base_url())

    @staticmethod
    def _place_file(src: Path, dst: Path, mode: str) -> None:
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.resolve() == dst.resolve():
            return
        if mode == "hardlink":
            try:
                os.link(src, dst)
                return
            except OSError:
                shutil.copy2(src, dst)
                return
        if mode == "copy":
            shutil.copy2(src, dst)
            return
        # Default: move (saves NAS disk space)
        shutil.move(str(src), str(dst))

    def _refresh_rule_counters(self, conn: sqlite3.Connection, rule_id: str) -> None:
        row = conn.execute(
            """
            SELECT COUNT(DISTINCT COALESCE(episode, item_id)) AS cnt,
                   COALESCE(MAX(episode), 0) AS max_ep
            FROM bangumi_items
            WHERE rule_id = ? AND status = 'archived'
            """,
            (rule_id,),
        ).fetchone()
        conn.execute(
            "UPDATE bangumi_rules SET downloaded_episodes = ?, latest_episode = ?, updated_at = ? WHERE rule_id = ?",
            (int(row["cnt"] or 0), int(row["max_ep"] or 0), _utc_now(), rule_id),
        )

    def archive_item(
        self,
        item_id: str,
        *,
        hint_files: list[str] | None = None,
        run_rescan: bool = True,
        run_auto_scrape: bool = True,
    ) -> dict[str, Any]:
        """Rename & organize a completed bangumi episode into `<save_root>/<Title>/Season 01/<Title> S01E01.mkv`."""
        with self._lock, self._connect() as conn:
            it_row = conn.execute("SELECT * FROM bangumi_items WHERE item_id = ?", (item_id,)).fetchone()
            if not it_row:
                raise FileNotFoundError("追番记录不存在")
            rule_row = conn.execute("SELECT * FROM bangumi_rules WHERE rule_id = ?", (it_row["rule_id"],)).fetchone()
            if not rule_row:
                raise FileNotFoundError("关联追番规则不存在")
            item = dict(it_row)
            rule = self._serialize_rule(rule_row)

        save_root = str(rule.get("save_root") or self.get_config()["default_save_root"]).strip()
        if not save_root:
            raise ValueError("未配置动漫库保存根目录")

        staging_dir = str(item.get("staging_dir") or "")
        vfiles = self.movie_store._discover_video_files(list(hint_files or []), staging_dir)
        if not vfiles:
            raise FileNotFoundError(f"暂存目录中未找到已完成的视频文件: {staging_dir}")

        src_video = vfiles[0]
        if staging_dir and archive_guard.has_incomplete_download_marker(staging_dir):
            raise RuntimeError(f"暂存目录仍存在未完成下载控制文件: {staging_dir}")
        ok_play, bad_reason = archive_guard.verify_video_playable(src_video)
        if not ok_play:
            raise RuntimeError(f"拒绝归档不完整或损坏视频 ({src_video.name}): {bad_reason}")

        dst_video = build_standard_anime_path(save_root, rule["official_title"], int(item["season"] or 1), item["episode"], src_video.suffix.lower() or ".mkv", ep_offset=0)
        dst_video.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        bak_dir = self.movie_store.replaced_backup_dir / f"bangumi_{rule['rule_id']}_{ts}"
        archive_guard.backup_same_stem_videos(dst_video, src_video, bak_dir, VIDEO_EXTS)

        rename_mode = str(rule.get("rename_mode") or "move").lower()
        self._place_file(src_video, dst_video, rename_mode)

        # Also rename & move companion subtitle files sitting alongside the downloaded video
        sub_moved = 0
        for sib in list(src_video.parent.iterdir()):
            if not sib.is_file() or sib.suffix.lower() not in SUBTITLE_EXTS:
                continue
            if sib.stem.lower().startswith(src_video.stem.lower()) or len(vfiles) == 1:
                lang_tail = sib.stem[len(src_video.stem) :] if sib.stem.lower().startswith(src_video.stem.lower()) else ""
                dst_sub = dst_video.with_name(f"{dst_video.stem}{lang_tail}{sib.suffix.lower()}")
                try:
                    self._place_file(sib, dst_sub, rename_mode)
                    sub_moved += 1
                except OSError:
                    pass

        # Cleanup empty staging dir when moving
        if rename_mode == "move" and str(item.get("downloader") or "").lower() == "qb":
            downloader_bridge.cleanup_completed_qb_task(getattr(self, "acquire_port", None), str(item.get("info_hash") or ""))
        if rename_mode == "move" and staging_dir:
            sdir_p = Path(staging_dir)
            if sdir_p.is_dir():
                try:
                    rem = [p for p in sdir_p.rglob("*") if p.is_file() and p.suffix.lower() in VIDEO_EXTS]
                    if not rem:
                        shutil.rmtree(sdir_p, ignore_errors=True)
                except OSError:
                    pass

        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE bangumi_items SET status = 'archived', target_path = ?, error_msg = '', updated_at = ? WHERE item_id = ?",
                (str(dst_video), now, item_id),
            )
            # Mark any older versions of same episode as replaced
            if item["episode"] is not None:
                conn.execute(
                    """
                    UPDATE bangumi_items SET status = 'replaced', updated_at = ?
                    WHERE rule_id = ? AND season = ? AND episode = ? AND item_id != ? AND status = 'archived'
                    """,
                    (now, rule["rule_id"], int(item["season"] or 1), int(item["episode"]), item_id),
                )
            self._refresh_rule_counters(conn, rule["rule_id"])

        # Rescan anime library & auto-scrape show folder if it has no tvshow.nfo yet
        scraped_title = ""
        if run_rescan:
            libs = self.movie_store.list_libraries(exclude_jav=True)
            norm_root = os.path.normpath(save_root).lower()
            lib_match = next((l for l in libs if os.path.normpath(str(l.get("root_path") or "")).lower() == norm_root), None)
            self.movie_store.rescan(library_id=lib_match["library_id"] if lib_match else None)

            show_dir = dst_video.parent.parent
            if run_auto_scrape and rule.get("auto_scrape") and not (show_dir / "tvshow.nfo").is_file():
                try:
                    scfg = self._scraper_config()
                    cands = search_network_candidates(
                        rule["official_title"],
                        source="auto",
                        media_hint="anime",
                        episode_count=2,
                        config=scfg,
                    )
                    if cands:
                        meta = apply_candidate_to_folder(show_dir, dst_video, cands[0], is_root_file=False, config=scfg)
                        scraped_title = str(meta.get("title") or rule["official_title"])
                        self.movie_store.rescan(library_id=lib_match["library_id"] if lib_match else None)
                except Exception as exc:
                    logger.debug("AutoBangumi auto-scrape skipped for %s: %s", rule["official_title"], exc)

        return {
            "ok": True,
            "item_id": item_id,
            "target_path": str(dst_video),
            "subtitles_moved": sub_moved,
            "scraped_title": scraped_title,
        }

    def sync_and_archive(
        self,
        *,
        live_tasks_override: list[dict[str, Any]] | None = None,
        run_auto_scrape: bool = True,
    ) -> dict[str, Any]:
        """Check downloader status for active bangumi items and auto-rename/archive completed episodes."""
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                UPDATE bangumi_items SET status = 'replaced', error_msg = '同集已归档，自动清理旧孤儿任务', updated_at = ?
                WHERE status IN ('queued', 'downloading') AND episode IS NOT NULL AND EXISTS (
                    SELECT 1 FROM bangumi_items a
                    WHERE a.rule_id = bangumi_items.rule_id AND a.season = bangumi_items.season
                      AND a.episode = bangumi_items.episode AND a.status = 'archived'
                      AND COALESCE(a.version, 1) >= COALESCE(bangumi_items.version, 1)
                )
                """,
                (_utc_now(),),
            )
            pending = conn.execute(
                "SELECT * FROM bangumi_items WHERE status IN ('queued', 'downloading', 'completed') ORDER BY created_at ASC"
            ).fetchall()
        if not pending:
            return {"checked": 0, "archived": 0, "errors": []}

        healthy_clients: set[str] | None = None
        if live_tasks_override is not None:
            live_tasks = live_tasks_override
        else:
            live_tasks, healthy_clients = downloader_bridge.fetch_live_downloader_snapshot(
                getattr(self, "acquire_port", None), self._hub_base_url()
            )
        by_gid = {str(t.get("gid") or ""): t for t in live_tasks if t.get("gid")}
        by_hash = {str(t.get("hash") or "").upper(): t for t in live_tasks if t.get("hash")}

        archived_cnt = 0
        errors: list[str] = []
        for row in pending:
            item = dict(row)
            iid = item["item_id"]
            gid = str(item.get("gid") or "")
            ihash = str(item.get("info_hash") or "").upper()
            live = by_gid.get(gid) or (by_hash.get(ihash) if ihash else None)

            # Follow Aria2 magnet metadata -> payload GID transition
            if live and live.get("followed_by"):
                next_gid = str(live["followed_by"][0])
                if next_gid and next_gid != gid:
                    with self._lock, self._connect() as conn:
                        conn.execute(
                            "UPDATE bangumi_items SET gid = ?, updated_at = ? WHERE item_id = ?",
                            (next_gid, _utc_now(), iid),
                        )
                    gid = next_gid
                    live = by_gid.get(next_gid)

            st_raw = str((live or {}).get("status") or "").lower()
            is_done = item["status"] == "completed" or st_raw in ("complete", "completed", "seeding", "stalledup", "uploading")
            # Also detect completion only when staging_dir has no .aria2/.!qb markers and holds a playable video
            if not is_done and not live and item.get("staging_dir"):
                if not archive_guard.has_incomplete_download_marker(str(item["staging_dir"])):
                    cand = self.movie_store._discover_video_files([], str(item["staging_dir"]))
                    if cand and archive_guard.verify_video_playable(cand[0])[0]:
                        is_done = True

            if is_done:
                try:
                    self.archive_item(
                        iid,
                        hint_files=list((live or {}).get("files") or []),
                        run_rescan=True,
                        run_auto_scrape=run_auto_scrape,
                    )
                    archived_cnt += 1
                except Exception as exc:
                    err_s = str(exc)
                    errors.append(f"{item['raw_title']}: {err_s}")
                    with self._lock, self._connect() as conn:
                        conn.execute(
                            "UPDATE bangumi_items SET status = 'error', error_msg = ?, updated_at = ? WHERE item_id = ?",
                            (err_s[:300], _utc_now(), iid),
                        )
            elif st_raw == "error":
                err_msg = str((live or {}).get("error_msg") or "下载器报错")
                with self._lock, self._connect() as conn:
                    conn.execute(
                        "UPDATE bangumi_items SET status = 'error', error_msg = ?, updated_at = ? WHERE item_id = ?",
                        (err_msg[:300], _utc_now(), iid),
                    )
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            failover_cnt = 0
            stalled_list = failover.find_stalled_items(
                pending,
                by_gid,
                by_hash,
                stall_minutes=30,
                healthy_clients=healthy_clients,
                has_playable_staging_fn=lambda sd: failover._has_playable_staging(self, sd),
            )
            for st_item in stalled_list[:2]:
                try:
                    failover.failover_episode_item(
                        self,
                        st_item["item_id"],
                        parse_rss_fn=parse_rss_xml,
                        utc_now_fn=_utc_now,
                        hide_jav=bool(self.store.get_settings().get("hide_jav", False)),
                    )
                    failover_cnt += 1
                except Exception as exc:
                    if st_item.get("_orphan"):
                        with self._lock, self._connect() as conn:
                            conn.execute(
                                "UPDATE bangumi_items SET status = 'error', error_msg = ?, updated_at = ? WHERE item_id = ?",
                                ("下载器中任务已消失（孤儿任务）", _utc_now(), st_item["item_id"]),
                            )
                    logger.debug("Auto failover skipped for %s: %s", st_item.get("item_id"), exc)
            if failover_cnt:
                logger.info("AutoBangumi stalled failover switched %d episode(s)", failover_cnt)
        return {"checked": len(pending), "archived": archived_cnt, "errors": errors}

    def retry_item(self, item_id: str, *, switch_source: bool = False, fetch_rss_fn: Any = None, push_fn: Any = None) -> dict[str, Any]:
        if switch_source:
            return failover.failover_episode_item(
                self,
                item_id,
                parse_rss_fn=parse_rss_xml,
                utc_now_fn=_utc_now,
                fetch_rss_fn=fetch_rss_fn,
                push_fn=push_fn,
                hide_jav=bool(self.store.get_settings().get("hide_jav", False)),
            )
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM bangumi_items WHERE item_id = ?", (item_id,)).fetchone()
            if not row:
                raise FileNotFoundError("追番记录不存在")
            item = dict(row)
        staging_dir = Path(str(item.get("staging_dir") or (self.staging_root / item["rule_id"] / item_id)))
        ok_push, gid, err = self._push_to_downloader(
            downloader=str(item.get("downloader") or "aria2"),
            raw_title=str(item["raw_title"]),
            magnet=str(item.get("magnet") or ""),
            torrent_url=str(item.get("torrent_url") or ""),
            info_hash=str(item.get("info_hash") or ""),
            staging_dir=staging_dir,
            push_fn=push_fn,
        )
        now = _utc_now()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE bangumi_items SET gid = ?, status = ?, error_msg = ?, updated_at = ? WHERE item_id = ?",
                (gid if ok_push else item.get("gid", ""), "downloading" if ok_push else "error", "" if ok_push else err[:300], now, item_id),
            )
        if not ok_push:
            raise RuntimeError(f"重新推送失败: {err}")
        return {"ok": True, "item_id": item_id, "gid": gid}

    def delete_item(self, item_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM bangumi_items WHERE item_id = ?", (item_id,))
        return int(cur.rowcount or 0) > 0

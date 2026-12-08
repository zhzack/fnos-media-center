"""AutoBangumi HTTP routes and background RSS scheduler."""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel

logger = logging.getLogger("spatial_album.bangumi")


class BangumiConfigUpdateReq(BaseModel):
    enabled: bool | None = None
    poll_interval_min: int | None = None
    default_downloader: str | None = None
    default_save_root: str | None = None
    default_rename_mode: str | None = None
    default_exclude: str | None = None
    auto_scrape: bool | None = None
    apply_downloader_to_rules: bool = False


class BangumiFeedCreateReq(BaseModel):
    name: str = ""
    url: str
    feed_type: str = "auto"
    aggregate: bool = True
    enabled: bool = True
    poll_now: bool = False


class BangumiFeedUpdateReq(BaseModel):
    name: str | None = None
    url: str | None = None
    feed_type: str | None = None
    aggregate: bool | None = None
    enabled: bool | None = None


class BangumiPreviewReq(BaseModel):
    url: str


class BangumiRuleCreateReq(BaseModel):
    feed_id: str = ""
    official_title: str = ""
    raw_title: str
    alt_title: str = ""
    season: int = 1
    season_raw: str = ""
    group_name: str = ""
    subtitle_lang: str = ""
    resolution: str = "1080p"
    include_regex: str = ""
    exclude_regex: str | None = None
    ep_offset: int = 0
    downloader: str = ""
    save_root: str = ""
    rename_mode: str = ""
    poster_url: str = ""
    bangumi_id: str = ""
    tmdb_id: str = ""
    air_weekday: int = 0
    total_episodes: int = 0
    enabled: bool = True
    auto_scrape: bool = True


class BangumiRuleUpdateReq(BaseModel):
    feed_id: str | None = None
    official_title: str | None = None
    raw_title: str | None = None
    season: int | None = None
    season_raw: str | None = None
    group_name: str | None = None
    subtitle_lang: str | None = None
    resolution: str | None = None
    include_regex: str | None = None
    exclude_regex: str | None = None
    ep_offset: int | None = None
    downloader: str | None = None
    save_root: str | None = None
    rename_mode: str | None = None
    poster_url: str | None = None
    air_weekday: int | None = None
    total_episodes: int | None = None
    enabled: bool | None = None
    auto_scrape: bool | None = None


class BangumiQuickSubscribeReq(BaseModel):
    title: str
    official_title: str = ""
    source: str = "mikan"
    season: int = 1
    group_name: str = ""
    resolution: str = "1080p"
    bangumi_id: str = ""
    poster_url: str = ""
    air_weekday: int = 0
    total_episodes: int = 0
    downloader: str = ""
    save_root: str = ""
    poll_now: bool = False


class BangumiPollReq(BaseModel):
    feed_id: str = ""
    rule_id: str = ""
    dry_run: bool = False


class BangumiBackfillReq(BaseModel):
    rule_id: str = ""
    dry_run: bool = False


class BangumiSwitchDownloaderReq(BaseModel):
    downloader: str


def register_bangumi_routes(app: FastAPI, *, bangumi_mgr: Any) -> None:
    """Register `/api/v1/bangumi/*` routes and start the lightweight background RSS scheduler."""

    @app.get("/api/v1/bangumi/overview")
    def get_bangumi_overview() -> dict[str, Any]:
        return bangumi_mgr.get_overview()

    @app.put("/api/v1/bangumi/config")
    def update_bangumi_config(req: BangumiConfigUpdateReq) -> dict[str, Any]:
        return {"ok": True, "config": bangumi_mgr.update_config(req.model_dump(exclude_none=True))}

    @app.get("/api/v1/bangumi/feeds")
    def list_bangumi_feeds() -> dict[str, Any]:
        return {"items": bangumi_mgr.list_feeds()}

    @app.post("/api/v1/bangumi/feeds")
    def add_bangumi_feed(req: BangumiFeedCreateReq) -> dict[str, Any]:
        try:
            feed = bangumi_mgr.add_feed(
                name=req.name,
                url=req.url,
                feed_type=req.feed_type,
                aggregate=req.aggregate,
                enabled=req.enabled,
            )
            poll_res = bangumi_mgr.poll_feeds(feed_id=feed["feed_id"]) if req.poll_now else None
            return {"ok": True, "feed": feed, "poll": poll_res}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/v1/bangumi/feeds/{feed_id}")
    def update_bangumi_feed(feed_id: str, req: BangumiFeedUpdateReq) -> dict[str, Any]:
        updated = bangumi_mgr.update_feed(feed_id, req.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="RSS 订阅源不存在")
        return {"ok": True, "feed": updated}

    @app.delete("/api/v1/bangumi/feeds/{feed_id}")
    def delete_bangumi_feed(feed_id: str) -> dict[str, Any]:
        if not bangumi_mgr.delete_feed(feed_id):
            raise HTTPException(status_code=404, detail="RSS 订阅源不存在")
        return {"ok": True, "feed_id": feed_id}

    @app.post("/api/v1/bangumi/feeds/preview")
    def preview_bangumi_rss(req: BangumiPreviewReq) -> dict[str, Any]:
        try:
            return bangumi_mgr.preview_rss(req.url)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/v1/bangumi/calendar")
    def get_bangumi_calendar(refresh: bool = False) -> dict[str, Any]:
        return bangumi_mgr.get_calendar(refresh=refresh)

    @app.get("/api/v1/bangumi/search")
    def search_bangumi_catalog(q: str = "", limit: int = Query(default=20, ge=1, le=25)) -> dict[str, Any]:
        return {"items": bangumi_mgr.search_anime_catalog(q, limit=limit)}

    @app.get("/api/v1/bangumi/subject/{bangumi_id}")
    def get_bangumi_subject_detail(bangumi_id: str) -> dict[str, Any]:
        from spatial_album.bangumi import catalog_search

        try:
            detail = catalog_search.fetch_subject_detail(
                bangumi_id,
                http_get_json=lambda u: bangumi_mgr._http_get_json(u, timeout=8.0, proxy_first=False),
                cache_get=lambda ns, key, age: bangumi_mgr.movie_store.get_scrape_cache(ns, key, max_age_sec=age),
                cache_set=lambda ns, key, val, qn, src: bangumi_mgr.movie_store.set_scrape_cache(
                    ns, key, val, query_norm=qn, source=src
                ),
                rules=bangumi_mgr.list_rules(enabled_only=False),
                movie_store=bangumi_mgr.movie_store,
            )
            return {"ok": True, "subject": detail}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/v1/bangumi/rules")
    def list_bangumi_rules(enabled_only: bool = False) -> dict[str, Any]:
        return {"items": bangumi_mgr.list_rules(enabled_only=enabled_only)}

    @app.post("/api/v1/bangumi/rules")
    def create_bangumi_rule(req: BangumiRuleCreateReq) -> dict[str, Any]:
        try:
            rule = bangumi_mgr.create_rule(req.model_dump(exclude_none=True))
            return {"ok": True, "rule": rule}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put("/api/v1/bangumi/rules/{rule_id}")
    def update_bangumi_rule(rule_id: str, req: BangumiRuleUpdateReq) -> dict[str, Any]:
        updated = bangumi_mgr.update_rule(rule_id, req.model_dump(exclude_none=True))
        if not updated:
            raise HTTPException(status_code=404, detail="追番规则不存在")
        return {"ok": True, "rule": updated}

    @app.delete("/api/v1/bangumi/rules/{rule_id}")
    def delete_bangumi_rule(rule_id: str, delete_items: bool = False) -> dict[str, Any]:
        if not bangumi_mgr.delete_rule(rule_id, delete_items=delete_items):
            raise HTTPException(status_code=404, detail="追番规则不存在")
        return {"ok": True, "rule_id": rule_id}

    @app.post("/api/v1/bangumi/quick-subscribe")
    def quick_subscribe_bangumi(req: BangumiQuickSubscribeReq) -> dict[str, Any]:
        try:
            return bangumi_mgr.quick_subscribe_anime(**req.model_dump())
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/bangumi/poll")
    def poll_bangumi_feeds(req: BangumiPollReq | None = None) -> dict[str, Any]:
        r = req or BangumiPollReq()
        try:
            return {"ok": True, "result": bangumi_mgr.poll_feeds(feed_id=r.feed_id, rule_id=r.rule_id, dry_run=r.dry_run)}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/bangumi/sync")
    def sync_bangumi_downloads() -> dict[str, Any]:
        return {"ok": True, "result": bangumi_mgr.sync_and_archive()}

    @app.post("/api/v1/bangumi/backfill")
    def backfill_bangumi_missing(req: BangumiBackfillReq | None = None) -> dict[str, Any]:
        r = req or BangumiBackfillReq()
        try:
            return bangumi_mgr.backfill_missing(rule_id=r.rule_id, dry_run=r.dry_run)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/bangumi/rules/switch-downloader")
    def switch_bangumi_rules_downloader(req: BangumiSwitchDownloaderReq) -> dict[str, Any]:
        try:
            return bangumi_mgr.switch_all_rules_downloader(req.downloader)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/bangumi/items")
    def list_bangumi_items(
        rule_id: str = "",
        status: str = "",
        limit: int = Query(default=80, ge=1, le=300),
    ) -> dict[str, Any]:
        return {"items": bangumi_mgr.list_items(rule_id=rule_id, status=status, limit=limit)}

    @app.post("/api/v1/bangumi/items/{item_id}/retry")
    def retry_bangumi_item(item_id: str, switch_source: bool = False) -> dict[str, Any]:
        try:
            return bangumi_mgr.retry_item(item_id, switch_source=switch_source)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/v1/bangumi/items/{item_id}/archive")
    def archive_bangumi_item(item_id: str) -> dict[str, Any]:
        try:
            return bangumi_mgr.archive_item(item_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/v1/bangumi/items/{item_id}")
    def delete_bangumi_item(item_id: str) -> dict[str, Any]:
        if not bangumi_mgr.delete_item(item_id):
            raise HTTPException(status_code=404, detail="追番记录不存在")
        return {"ok": True, "item_id": item_id}

    if not os.environ.get("PYTEST_CURRENT_TEST") and not getattr(app.state, "_bangumi_scheduler_started", False):
        app.state._bangumi_scheduler_started = True

        def _bangumi_scheduler_loop() -> None:
            last_poll_ts = 0.0
            while True:
                time.sleep(60.0)
                try:
                    if bangumi_mgr.has_pending_downloads():
                        bangumi_mgr.sync_and_archive()
                    cfg = bangumi_mgr.get_config()
                    if cfg.get("enabled"):
                        interval_sec = max(300, int(cfg.get("poll_interval_min") or 30) * 60)
                        now_ts = time.time()
                        if now_ts - last_poll_ts >= interval_sec:
                            feeds = [f for f in bangumi_mgr.list_feeds() if f.get("enabled")]
                            last_poll_ts = now_ts
                            if feeds:
                                bangumi_mgr.poll_feeds()
                except Exception as exc:
                    logger.warning("Bangumi scheduler loop error: %s", exc)

        threading.Thread(target=_bangumi_scheduler_loop, daemon=True, name="autobangumi-scheduler").start()

"""Unified Media Center API route assembler (slim facade over platform/cinema/bangumi/recon)."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException

from spatial_album.acquire import AcquireService, register_acquire_routes
from spatial_album.autobangumi import AutoBangumiManager
from spatial_album.bangumi.routes import register_bangumi_routes
from spatial_album.cinema.routes_catalog import register_cinema_catalog_routes
from spatial_album.cinema.routes_downloads import register_cinema_download_routes
from spatial_album.cinema.routes_media import register_cinema_media_routes
from spatial_album.library.routes import register_library_routes
from spatial_album.library.watcher import InboxWatcher
from spatial_album.movies import MovieStore
from spatial_album.nodes import NodeManager, build_worker_bundle_bytes
from spatial_album.platform.http_utils import stream_file_with_range
from spatial_album.platform.routes import register_platform_routes
from spatial_album.recon.routes import register_recon_routes
from spatial_album.scraper_and_subs import ScraperConfig, configure_scraper, search_network_candidates

__all__ = ["register_media_center_routes", "search_network_candidates", "stream_file_with_range"]


def register_media_center_routes(app: FastAPI, store: Any) -> None:
    """Attach Movie Wall, Settings/Tasks, AutoBangumi, and 3D Compute Node routes onto `app`."""
    movie_store = MovieStore(store.db_path, store.thumbs_dir)
    node_mgr = NodeManager(store.db_path)
    # 相册扫描要跳过影视库目录：注入只读根路径方法而非让相册直接查表
    store.bind_movie_roots_provider(movie_store.list_library_roots)

    task_mgr = getattr(app.state, "task_mgr", None)
    if task_mgr is None:
        from spatial_album.tasks_mgr import TaskManager

        task_mgr = TaskManager(store.db_path)
        app.state.task_mgr = task_mgr
    acquire_svc = AcquireService(
        store.data_dir,
        settings_getter=store.get_settings,
        settings_updater=store.update_settings,
        cinema_query=movie_store,
        task_mgr=task_mgr,
        rescan_fn=movie_store.rescan,
    )
    movie_store.bind_acquire_port(acquire_svc)
    bangumi_mgr = AutoBangumiManager(store, movie_store, acquire_port=acquire_svc)
    app.state.movie_store = movie_store
    app.state.acquire_svc = acquire_svc
    app.state.bangumi_mgr = bangumi_mgr
    app.state.node_mgr = node_mgr

    def _hide_jav() -> bool:
        return bool(store.get_settings().get("hide_jav", False))

    def _scraper_config() -> ScraperConfig:
        return ScraperConfig.from_settings(
            store.get_settings(),
            asset_cache_dir=str(movie_store.media_cache_dir),
        )

    configure_scraper(asset_cache_dir=str(movie_store.media_cache_dir))

    def _search_candidates_cached(
        q: str,
        *,
        year: str = "",
        source: str = "auto",
        media_hint: str = "",
        year_hint: str = "",
        episode_count: int = 1,
        refresh: bool = False,
        config: ScraperConfig | None = None,
    ) -> tuple[list[dict[str, Any]], bool]:
        cfg = config or _scraper_config()
        q_clean = q.strip()
        ep_bucket = "multi" if int(episode_count or 1) > 1 else "single"
        cache_key = (
            f"{source.strip().lower()}:{q_clean.lower()}:{year.strip()}:"
            f"{media_hint.strip().lower()}:{ep_bucket}:{int(cfg.hide_jav)}"
        )
        if not refresh:
            cached = movie_store.get_scrape_cache("candidates", cache_key, max_age_sec=7 * 86400)
            if isinstance(cached, list) and cached:
                return cached, True
        items = search_network_candidates(
            q_clean,
            year=year.strip(),
            source=source,
            media_hint=media_hint,
            year_hint=year_hint,
            episode_count=episode_count,
            config=cfg,
        )
        if items:
            movie_store.set_scrape_cache(
                "candidates",
                cache_key,
                items,
                query_norm=q_clean.lower(),
                source=source,
            )
        return items, False

    def _get_visible_movie(movie_id: int) -> dict[str, Any]:
        m = movie_store.get_movie(movie_id)
        if not m or (_hide_jav() and str(m.get("category") or "").lower() == "jav"):
            raise HTTPException(status_code=404, detail="影片不存在")
        return m

    register_platform_routes(
        app,
        store=store,
        task_mgr=task_mgr,
        hide_jav=_hide_jav,
        configure_scraper_fn=configure_scraper,
    )
    register_cinema_catalog_routes(
        app,
        store=store,
        movie_store=movie_store,
        task_mgr=task_mgr,
        hide_jav=_hide_jav,
        scraper_config=_scraper_config,
        get_visible_movie=_get_visible_movie,
    )
    register_cinema_download_routes(
        app,
        store=store,
        movie_store=movie_store,
        hide_jav=_hide_jav,
        get_visible_movie=_get_visible_movie,
        search_network_candidates_fn=lambda *a, **kw: search_network_candidates(*a, **kw),
    )
    register_cinema_media_routes(
        app,
        store=store,
        movie_store=movie_store,
        task_mgr=task_mgr,
        hide_jav=_hide_jav,
        scraper_config=_scraper_config,
        search_candidates_cached=_search_candidates_cached,
        get_visible_movie=_get_visible_movie,
    )
    register_bangumi_routes(app, bangumi_mgr=bangumi_mgr)
    register_acquire_routes(app, acquire_svc=acquire_svc, hide_jav=_hide_jav)
    register_recon_routes(app, node_mgr=node_mgr, store=store, build_worker_bundle_fn=build_worker_bundle_bytes)
    watcher = InboxWatcher(store, movie_store)
    app.state.library_watcher = watcher
    register_library_routes(app, store, movie_store, hide_jav=_hide_jav, watcher=watcher)
    watcher.start()

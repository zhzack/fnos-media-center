"""Cinema catalog, library, discovery, actor, watchlist, merge, and playlist routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response

from media_clients.tmdb import TmdbClient
from spatial_album.cinema.schemas import (
    MovieLibCreateReq,
    MovieLibUpdateReq,
    MovieMergeReq,
    PlaylistAddReq,
    SearchHistoryReq,
    WatchlistAddReq,
)
from spatial_album.scraper_and_subs import ScraperConfig


def register_cinema_catalog_routes(
    app: FastAPI,
    *,
    store: Any,
    movie_store: Any,
    task_mgr: Any,
    hide_jav: Callable[[], bool],
    scraper_config: Callable[[], ScraperConfig],
    get_visible_movie: Callable[[int], dict[str, Any]],
) -> None:
    """Register `/api/v1/movies/*` catalog endpoints and `/api/v1/playlist*` routes."""

    @app.get("/api/v1/movies/libraries")
    def list_movie_libraries() -> dict[str, Any]:
        return {"libraries": movie_store.list_libraries(exclude_jav=hide_jav())}

    @app.post("/api/v1/movies/libraries")
    def add_movie_library(req: MovieLibCreateReq) -> dict[str, Any]:
        if hide_jav() and str(req.category or "").strip().lower() == "jav":
            raise HTTPException(status_code=403, detail="当前已开启隐藏 JAV 内容")
        try:
            lib = movie_store.add_library(req.label, req.root_path, req.category)
            return {"library": lib}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.put("/api/v1/movies/libraries/{library_id}")
    def update_movie_library(library_id: str, req: MovieLibUpdateReq) -> dict[str, Any]:
        if hide_jav() and req.category and str(req.category).strip().lower() == "jav":
            raise HTTPException(status_code=403, detail="当前已开启隐藏 JAV 内容")
        try:
            lib = movie_store.update_library(
                library_id,
                label=req.label,
                root_path=req.root_path,
                category=req.category,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if not lib:
            raise HTTPException(status_code=404, detail="影视库不存在")
        return {"library": lib}

    @app.delete("/api/v1/movies/libraries/{library_id}")
    def delete_movie_library(library_id: str) -> dict[str, Any]:
        if not movie_store.remove_library(library_id):
            raise HTTPException(status_code=404, detail="影视库不存在")
        return {"deleted": True}

    @app.post("/api/v1/movies/rescan")
    def rescan_movies(library_id: str | None = None, background: bool = False) -> dict[str, Any]:
        if background:
            def run_job(ctx):
                return movie_store.rescan(
                    library_id=library_id,
                    progress_cb=lambda cur, tot, msg: ctx.update(processed=cur, total=tot, step=msg, log=msg),
                )

            t = task_mgr.submit("movie_rescan", "扫描影视库与 NFO 解析", run_job, initial_step="正在枚举影视目录...")
            return {"queued": True, "task": t}
        return movie_store.rescan(library_id=library_id)

    @app.get("/api/v1/movies")
    def list_movies(
        library_id: str = "all",
        category: str = "",
        scrape_status: str = "all",
        genre: str = "",
        year: str = "",
        decade: str = "",
        resolution: str = "",
        dynamic_range: str = "",
        audio_spec: str = "",
        country: str = "",
        collection: str = "",
        query: str = "",
        actor: str = "",
        only_watched: bool = False,
        only_liked: bool = False,
        watch_state: str = "all",
        sort_by: str = "recent",
        offset: int = Query(default=0, ge=0),
        limit: int = Query(default=40, ge=1, le=300),
    ) -> dict[str, Any]:
        return movie_store.list_movies(
            library_id=library_id,
            category=category,
            scrape_status=scrape_status,
            genre=genre,
            year=year,
            decade=decade,
            resolution=resolution,
            dynamic_range=dynamic_range,
            audio_spec=audio_spec,
            country=country,
            collection=collection,
            query=query,
            actor=actor,
            only_watched=only_watched,
            only_liked=only_liked,
            watch_state=watch_state,
            sort_by=sort_by,
            exclude_jav=hide_jav(),
            offset=offset,
            limit=limit,
        )

    @app.get("/api/v1/movies/actor")
    def get_actor_profile(name: str, include_remote: bool = True) -> dict[str, Any]:
        clean = name.strip()
        if not clean:
            raise HTTPException(status_code=400, detail="演员名称不能为空")
        cfg = ScraperConfig.from_settings(store.get_settings())
        tmdb_cli = TmdbClient(cfg.tmdb_api_key, proxy=cfg.http_proxy or None) if cfg.tmdb_api_key else None
        return {
            "actor": movie_store.get_actor_profile(
                clean,
                exclude_jav=hide_jav(),
                include_remote=include_remote,
                tmdb_client=tmdb_cli,
                proxy=cfg.http_proxy or None,
            )
        }

    @app.get("/api/v1/movies/actor/avatar")
    def get_actor_avatar(name: str) -> Response:
        p = movie_store.get_actor_avatar_file(name)
        if p and p.is_file():
            return FileResponse(p, headers={"Cache-Control": "public, max-age=3600"})
        raise HTTPException(status_code=404, detail="暂无演员头像")

    @app.get("/api/v1/movies/search-history")
    def get_movie_search_history() -> dict[str, Any]:
        return {"items": movie_store.list_search_history(exclude_jav=hide_jav())}

    @app.post("/api/v1/movies/search-history")
    def save_movie_search_history(req: SearchHistoryReq) -> dict[str, Any]:
        if hide_jav() and str(req.search_type or "").lower() == "jav":
            return {"items": movie_store.list_search_history(exclude_jav=True)}
        items = movie_store.record_search_history(req.model_dump())
        if hide_jav():
            items = [x for x in items if str(x.get("search_type") or "").lower() != "jav"]
        return {"items": items}

    @app.delete("/api/v1/movies/search-history")
    def delete_movie_search_history(entry_id: str = "") -> dict[str, Any]:
        return {"items": movie_store.delete_search_history(entry_id)}

    @app.post("/api/v1/movies/backfill-metadata")
    def backfill_movie_metadata(include_collections: bool = False) -> dict[str, Any]:
        """Non-destructively backfill `<country>` and `<set>` collection for scraped movies."""
        hide = hide_jav()
        res_m = movie_store.list_movies(scrape_status="scraped", exclude_jav=hide, limit=300)
        targets = [
            m for m in res_m.get("movies", [])
            if m.get("category") != "jav"
            and (
                not m.get("country")
                or (include_collections and m.get("category") == "movie" and not m.get("collection_name"))
            )
        ]
        if not targets:
            return {"queued": False, "task": None, "target_count": 0}

        def run_job(ctx):
            scraper_cfg = ScraperConfig.from_settings(store.get_settings())
            if not scraper_cfg.tmdb_api_key:
                ctx.log("⚠️ 未配置 TMDB API Key，无法联网补全国家/地区与系列合集")
                return {"updated": 0, "total": len(targets), "skipped": len(targets)}
            tmdb_cli = TmdbClient(scraper_cfg.tmdb_api_key, proxy=scraper_cfg.http_proxy or None)
            updated_cnt = 0
            tot = len(targets)
            for idx, m in enumerate(targets):
                if ctx.is_cancelled():
                    break
                mid = int(m["movie_id"])
                title = str(m.get("title") or "")
                yr = str(m.get("year") or "")
                ctx.update(processed=idx, total=tot, step=f"({idx + 1}/{tot}) 补全 {title}...")
                try:
                    ep = "tv" if m.get("category") in ("series", "anime") or int(m.get("episode_count") or 1) > 1 else "movie"
                    cands = tmdb_cli.search(title, year=yr, endpoint=ep)
                    if not cands and m.get("original_title"):
                        cands = tmdb_cli.search(str(m["original_title"]), year=yr, endpoint=ep)
                    if not cands:
                        cands = tmdb_cli.search(title, year="", endpoint="multi")
                    if not cands:
                        continue
                    enriched = tmdb_cli.enrich_candidate(cands[0])
                    c_val = str(enriched.get("country") or "")
                    coll_val = str(enriched.get("collection_name") or "")
                    if c_val or coll_val:
                        movie_store.patch_movie_extra_metadata(mid, country=c_val, collection_name=coll_val)
                        updated_cnt += 1
                        ctx.log(f"✅ {title}: 地区={c_val or '-'} 系列={coll_val or '-'}")
                except Exception as exc:
                    ctx.log(f"⚠️ 跳过 {title}: {exc}")
            return {"updated": updated_cnt, "total": tot}

        task = task_mgr.submit("movie_backfill", f"补全国家地区与系列合集 ({len(targets)} 部)", run_job, total=len(targets))
        return {"queued": True, "task": task, "target_count": len(targets)}

    @app.get("/api/v1/movies/discover")
    def discover_movies(
        kind: str = Query(default="trending"),
        page: int = Query(default=1, ge=1, le=10),
        refresh: bool = Query(default=False),
    ) -> dict[str, Any]:
        scraper_cfg = scraper_config()
        tmdb_cli = TmdbClient(scraper_cfg.tmdb_api_key, proxy=scraper_cfg.http_proxy or None) if scraper_cfg.tmdb_api_key else None
        return movie_store.get_discover_feed(kind=kind, page=page, exclude_jav=hide_jav(), tmdb_client=tmdb_cli, refresh=refresh)

    @app.get("/api/v1/movies/remote-detail")
    def get_remote_movie_detail(
        tmdb_id: int = Query(ge=1),
        media_type: str = Query(default="movie"),
    ) -> dict[str, Any]:
        from spatial_album.cinema.actors_and_discover import get_remote_detail

        scraper_cfg = scraper_config()
        tmdb_cli = TmdbClient(scraper_cfg.tmdb_api_key, proxy=scraper_cfg.http_proxy or None) if scraper_cfg.tmdb_api_key else None
        try:
            detail = get_remote_detail(movie_store, tmdb_id, media_type=media_type, exclude_jav=hide_jav(), tmdb_client=tmdb_cli)
            return {"ok": True, "detail": detail}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.get("/api/v1/movies/online-history")
    def get_online_watch_history(limit: int = Query(default=60, ge=1, le=100)) -> dict[str, Any]:
        from spatial_album.cinema.online_history import list_online_history

        return {"items": list_online_history(movie_store, exclude_jav=hide_jav(), limit=limit)}

    @app.post("/api/v1/movies/online-history")
    def save_online_watch_history(payload: dict[str, Any]) -> dict[str, Any]:
        from spatial_album.cinema.online_history import save_online_history

        try:
            entry = save_online_history(movie_store, payload or {})
            return {"ok": True, "item": entry}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/v1/movies/online-history")
    def delete_online_watch_history(media_key: str = "") -> dict[str, Any]:
        from spatial_album.cinema.online_history import delete_online_history

        return {"ok": True, "items": delete_online_history(movie_store, media_key)}

    @app.get("/api/v1/movies/resolve-local")
    def resolve_online_to_local(
        title: str = Query(default=""),
        original_title: str = Query(default=""),
    ) -> dict[str, Any]:
        from spatial_album.cinema.online_history import resolve_local_movie

        movie = resolve_local_movie(movie_store, title=title, original_title=original_title, exclude_jav=hide_jav())
        return {"found": movie is not None, "movie": movie}

    @app.get("/api/v1/movies/watchlist")
    def get_movie_watchlist() -> dict[str, Any]:
        return {"items": movie_store.list_watchlist(exclude_jav=hide_jav())}

    @app.post("/api/v1/movies/watchlist")
    def add_movie_watchlist(req: WatchlistAddReq) -> dict[str, Any]:
        if hide_jav() and str(req.media_type or "").lower() == "jav":
            raise HTTPException(status_code=403, detail="当前已开启隐藏 JAV 内容")
        try:
            item = movie_store.add_watchlist_item(req.model_dump())
            return {"ok": True, "item": item, "items": movie_store.list_watchlist(exclude_jav=hide_jav())}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/v1/movies/watchlist")
    def delete_movie_watchlist(item_id: str) -> dict[str, Any]:
        return {"items": movie_store.remove_watchlist_item(item_id)}

    @app.get("/api/v1/movies/collection-missing")
    def get_collection_missing_parts(
        name: str = Query(min_length=1),
        refresh: bool = Query(default=False),
    ) -> dict[str, Any]:
        scraper_cfg = scraper_config()
        tmdb_cli = TmdbClient(scraper_cfg.tmdb_api_key, proxy=scraper_cfg.http_proxy or None) if scraper_cfg.tmdb_api_key else None
        return movie_store.get_collection_missing(name, exclude_jav=hide_jav(), tmdb_client=tmdb_cli, refresh=refresh)

    @app.get("/api/v1/movies/scrape-history")
    def get_movie_scrape_history(
        movie_id: int | None = Query(default=None),
        query: str = Query(default=""),
        limit: int = Query(default=40, ge=1, le=200),
    ) -> dict[str, Any]:
        return {
            "items": movie_store.list_scrape_history(
                movie_id=movie_id,
                query=query,
                exclude_jav=hide_jav(),
                limit=limit,
            )
        }

    @app.get("/api/v1/movies/scrape-cache/stats")
    def get_scrape_cache_stats() -> dict[str, Any]:
        return movie_store.get_scrape_cache_stats()

    @app.delete("/api/v1/movies/scrape-cache")
    def clear_scrape_cache(
        cache_kind: str = Query(default=""),
        clear_assets: bool = Query(default=False),
    ) -> dict[str, Any]:
        return movie_store.clear_scrape_cache(cache_kind=cache_kind, clear_assets=clear_assets)

    @app.post("/api/v1/movies/merge")
    def merge_movie_folders(req: MovieMergeReq) -> dict[str, Any]:
        get_visible_movie(req.primary_id)
        for sid in req.secondary_ids:
            get_visible_movie(sid)
        try:
            return movie_store.merge_movies(req.primary_id, req.secondary_ids)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/v1/movies/merge/{movie_id}")
    def unmerge_movie_folder(movie_id: int) -> dict[str, Any]:
        get_visible_movie(movie_id)
        try:
            return movie_store.unmerge_movie(movie_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/movies/ignored")
    def list_ignored_movies() -> dict[str, Any]:
        paths = movie_store.list_ignored_paths()
        if hide_jav():
            jav_roots = [
                str(Path(lib["root_path"]))
                for lib in movie_store.list_libraries(exclude_jav=False)
                if str(lib.get("category") or "").lower() == "jav"
            ]
            paths = [
                p for p in paths
                if not any(p.lower().startswith(jr.lower()) for jr in jav_roots) and "jav" not in p.lower()
            ]
        return {"paths": paths}

    @app.delete("/api/v1/movies/ignored")
    def restore_ignored_movie(path: str = "") -> dict[str, Any]:
        if path.strip():
            removed = movie_store.unignore_path(path.strip())
            return {"restored": removed, "paths": movie_store.list_ignored_paths()}
        cleared = movie_store.clear_ignored_paths()
        return {"cleared": cleared, "paths": []}

    @app.get("/api/v1/playlist")
    def get_playlist() -> dict[str, Any]:
        return {"items": movie_store.list_playlist(exclude_jav=hide_jav())}

    @app.post("/api/v1/playlist/items")
    def add_to_playlist(req: PlaylistAddReq) -> dict[str, Any]:
        item = movie_store.add_playlist_item(
            media_kind=req.media_kind,
            media_id=req.media_id,
            episode_index=req.episode_index,
            title=req.title,
            subtitle=req.subtitle,
            video_path=req.video_path,
            thumb_url=req.thumb_url,
        )
        return {"item": item, "items": movie_store.list_playlist(exclude_jav=hide_jav())}

    @app.delete("/api/v1/playlist/items/{item_id}")
    def delete_from_playlist(item_id: str) -> dict[str, Any]:
        movie_store.remove_playlist_item(item_id)
        return {"items": movie_store.list_playlist(exclude_jav=hide_jav())}

    @app.delete("/api/v1/playlist")
    def clear_playlist() -> dict[str, Any]:
        return {"cleared": movie_store.clear_playlist()}

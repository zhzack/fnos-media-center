"""Unified Media Center API routes: Movie Wall, Media Hub bridge, and 3D Compute Nodes."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Annotated, Any

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from pydantic import BaseModel

from media_clients.tmdb import TmdbClient
from spatial_album.autobangumi import AutoBangumiManager
from spatial_album.movies import MovieStore
from spatial_album.nodes import NodeManager, build_worker_bundle_bytes
from spatial_album.scraper_and_subs import (
    ScraperConfig,
    apply_candidate_to_folder,
    configure_scraper,
    extract_embedded_subtitle_vtt,
    list_subtitles_for_dir,
    organize_jav_movie,
    render_subtitle_as_vtt,
    search_network_candidates,
)
from spatial_album.thumbs import get_or_build_video_stream, iter_live_remux_mp4


class MovieLibCreateReq(BaseModel):
    label: str
    root_path: str
    category: str = "movie"


class WatchProgressReq(BaseModel):
    video_path: str = ""
    position_sec: float = 0.0
    duration_sec: float = 0.0
    completed: bool | None = None


class MovieScrapeReq(BaseModel):
    mode: str = "auto"
    query: str = ""
    year: str = ""
    source: str = "auto"
    candidate: dict[str, Any] | None = None


class MovieCategoryReq(BaseModel):
    category: str


class MovieMarksReq(BaseModel):
    liked: bool | None = None
    watched: bool | None = None
    user_rating: float | None = None


class MovieClearScrapeReq(BaseModel):
    clear_artwork: bool = True


class SkipIntroReq(BaseModel):
    seconds: int = 85


class MovieMergeReq(BaseModel):
    primary_id: int
    secondary_ids: list[int]


class WatchlistAddReq(BaseModel):
    id: str = ""
    tmdb_id: int = 0
    media_type: str = "movie"
    title: str
    original_title: str = ""
    year: str = ""
    rating: float = 0.0
    poster_url: str = ""
    overview: str = ""


class MovieLibUpdateReq(BaseModel):
    label: str | None = None
    root_path: str | None = None
    category: str | None = None


class BatchScrapeReq(BaseModel):
    movie_ids: list[int] | None = None
    category: str = ""
    only_unscraped: bool = True


class PlaylistAddReq(BaseModel):
    media_kind: str = "movie"  # "movie" | "photo"
    media_id: int
    episode_index: int = 0
    title: str
    subtitle: str = ""
    video_path: str = ""
    thumb_url: str = ""


class JavOrganizeReq(BaseModel):
    organize_inplace: bool | None = None


class JavBatchReq(BaseModel):
    movie_ids: list[int] | None = None
    only_unscraped: bool = False
    organize_inplace: bool | None = None


class BootstrapTokenReq(BaseModel):
    node_name: str = "GPU-Worker"
    platform: str = "auto"
    work_dir: str = "~/spatial-3d-lab"


class SshProvisionReq(BaseModel):
    name: str
    host: str
    ssh_port: int = 22
    username: str
    password: str
    platform: str = "linux-cuda"
    work_dir: str = "~/spatial-3d-lab"
    auto_install_deps: bool = False


class Run3dFromPhotoReq(BaseModel):
    photo_id: int
    title: str = ""


class SearchHistoryReq(BaseModel):
    query: str
    search_type: str = "movie"
    result_count: int = 0
    meta: dict[str, Any] | None = None
    results: list[dict[str, Any]] | None = None


class MovieDownloadTrackReq(BaseModel):
    id: str = ""
    title: str
    original_title: str = ""
    poster_url: str = ""
    year: str = ""
    media_type: str = "movie"
    category: str = "movie"
    gid: str = ""
    info_hash: str = ""
    save_dir: str = ""
    client: str = "aria2"
    status: str = "downloading"
    progress: float = 0.0
    speed_str: str = "准备中"
    size_done: str = "0 B"
    size_total: str = ""


class DownloadRaceCreateReq(BaseModel):
    title: str
    original_title: str = ""
    poster_url: str = ""
    year: str = ""
    media_type: str = "movie"
    category: str = "movie"
    save_dir: str = ""
    target_movie_id: int | None = None
    replace_mode: str = "none"  # "none" | "manual" | "auto"
    concurrency: int = 2
    min_speed_kbps: float = 150.0
    stall_timeout_sec: int = 90
    auto_cancel_others: bool = True
    candidates: list[dict[str, Any]] = []


class RaceKeepWinnerReq(BaseModel):
    gid: str
    cancel_others: bool = True


class RaceSwitchSourceReq(BaseModel):
    gid: str


class RaceApplyReplacementReq(BaseModel):
    gid: str = ""


class BangumiConfigUpdateReq(BaseModel):
    enabled: bool | None = None
    poll_interval_min: int | None = None
    default_downloader: str | None = None
    default_save_root: str | None = None
    default_rename_mode: str | None = None
    default_exclude: str | None = None
    auto_scrape: bool | None = None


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


def stream_file_with_range(file_path: Path, media_type: str, request: Request) -> Response:
    """Serve a media file with full HTTP 206 Range support for smooth seeking."""
    file_size = file_path.stat().st_size
    range_hdr = request.headers.get("range")
    if not range_hdr or not range_hdr.startswith("bytes="):
        return FileResponse(
            file_path,
            media_type=media_type,
            headers={"Accept-Ranges": "bytes", "Cache-Control": "public, max-age=3600"},
        )

    spec = range_hdr[6:].split(",", 1)[0].strip()
    start_s, _, end_s = spec.partition("-")
    start = int(start_s) if start_s else 0
    end = int(end_s) if end_s else file_size - 1
    start = max(0, min(start, file_size - 1))
    end = max(start, min(end, file_size - 1))
    length = end - start + 1

    def iter_chunks():
        with file_path.open("rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(262144, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    return StreamingResponse(
        iter_chunks(),
        status_code=206,
        media_type=media_type,
        headers={
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Cache-Control": "public, max-age=3600",
        },
    )


def register_media_center_routes(app: FastAPI, store: Any) -> None:
    """Attach Movie Wall, Media Hub bridge, and 3D Compute Node routes onto `app`."""
    movie_store = MovieStore(store.db_path, store.thumbs_dir)
    bangumi_mgr = AutoBangumiManager(store, movie_store)
    node_mgr = NodeManager(store.db_path)
    # 相册扫描要跳过影视库目录：把影视域的读取方法注入过去，而不是让相册去查
    # movie_libraries 表。注入点必须在这里——create_album_app 一定走到本函数，
    # 而启动扫描线程在 lifespan 里，晚于路由注册，所以不会出现"扫描先跑、还没注入"。
    store.bind_movie_roots_provider(movie_store.list_library_roots)
    task_mgr = getattr(app.state, "task_mgr", None)
    if task_mgr is None:
        from spatial_album.tasks_mgr import TaskManager
        task_mgr = TaskManager(store.db_path)
        app.state.task_mgr = task_mgr
    app.state.movie_store = movie_store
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
        cache_key = f"{source.strip().lower()}:{q_clean.lower()}:{year.strip()}:{media_hint.strip().lower()}:{ep_bucket}:{int(cfg.hide_jav)}"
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

    # ================= 0. Unified Settings & Background Task Queue =================

    @app.get("/api/v1/settings")
    def get_app_settings() -> dict[str, Any]:
        return {"settings": store.get_settings()}

    @app.put("/api/v1/settings")
    async def update_app_settings(request: Request) -> dict[str, Any]:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON settings")
        saved = store.update_settings(payload)
        configure_scraper(
            http_proxy=saved.get("http_proxy"),
            tmdb_api_key=saved.get("tmdb_api_key"),
            javinfo_api_key=saved.get("javinfo_api_key"),
            hide_jav=bool(saved.get("hide_jav", False)),
        )
        return {"settings": saved}

    @app.get("/api/v1/tasks")
    def list_background_tasks(limit: int = Query(default=40, ge=1, le=100)) -> dict[str, Any]:
        res = task_mgr.list_tasks(limit=limit)
        if _hide_jav():
            items = [t for t in res.get("items", []) if t.get("kind") != "jav_organize"]
            res = {
                **res,
                "items": items,
                "running_count": sum(1 for t in items if t.get("status") == "running"),
            }
        return res

    @app.get("/api/v1/tasks/{task_id}")
    def get_background_task(task_id: str) -> dict[str, Any]:
        task = task_mgr.get_task(task_id)
        if not task or (_hide_jav() and task.get("kind") == "jav_organize"):
            raise HTTPException(status_code=404, detail="任务不存在")
        return {"task": task}

    @app.post("/api/v1/tasks/{task_id}/cancel")
    def cancel_background_task(task_id: str) -> dict[str, Any]:
        ok = task_mgr.cancel_task(task_id)
        if not ok:
            raise HTTPException(status_code=404, detail="任务不存在或已结束")
        return {"ok": True}

    @app.delete("/api/v1/tasks")
    def clear_finished_tasks() -> dict[str, Any]:
        return {"cleared": task_mgr.clear_finished()}

    # ================= 1. Movie Wall & Watch History =================

    @app.get("/api/v1/movies/libraries")
    def list_movie_libraries() -> dict[str, Any]:
        return {"libraries": movie_store.list_libraries(exclude_jav=_hide_jav())}

    @app.post("/api/v1/movies/libraries")
    def add_movie_library(req: MovieLibCreateReq) -> dict[str, Any]:
        if _hide_jav() and str(req.category or "").strip().lower() == "jav":
            raise HTTPException(status_code=403, detail="当前已开启隐藏 JAV 内容")
        try:
            lib = movie_store.add_library(req.label, req.root_path, req.category)
            return {"library": lib}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.put("/api/v1/movies/libraries/{library_id}")
    def update_movie_library(library_id: str, req: MovieLibUpdateReq) -> dict[str, Any]:
        if _hide_jav() and req.category and str(req.category).strip().lower() == "jav":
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
            exclude_jav=_hide_jav(),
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
                exclude_jav=_hide_jav(),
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
        return {"items": movie_store.list_search_history(exclude_jav=_hide_jav())}

    @app.post("/api/v1/movies/search-history")
    def save_movie_search_history(req: SearchHistoryReq) -> dict[str, Any]:
        if _hide_jav() and str(req.search_type or "").lower() == "jav":
            return {"items": movie_store.list_search_history(exclude_jav=True)}
        items = movie_store.record_search_history(req.model_dump())
        if _hide_jav():
            items = [x for x in items if str(x.get("search_type") or "").lower() != "jav"]
        return {"items": items}

    @app.delete("/api/v1/movies/search-history")
    def delete_movie_search_history(entry_id: str = "") -> dict[str, Any]:
        return {"items": movie_store.delete_search_history(entry_id)}

    @app.get("/api/v1/movies/downloads")
    def get_movie_downloads() -> dict[str, Any]:
        cfg = store.get_settings()
        hub_url = str(cfg.get("media_hub_url") or os.environ.get("SPATIAL_MEDIA_HUB_URL", "") or "http://127.0.0.1:8090").strip()
        return {"items": movie_store.list_movie_downloads(exclude_jav=_hide_jav(), hub_base_url=hub_url)}

    @app.post("/api/v1/movies/downloads")
    def track_movie_download(req: MovieDownloadTrackReq) -> dict[str, Any]:
        if _hide_jav() and str(req.category or "").lower() == "jav":
            raise HTTPException(status_code=403, detail="当前已开启隐藏 JAV 内容")
        item = movie_store.upsert_movie_download(req.model_dump())
        return {"ok": True, "item": item}

    @app.delete("/api/v1/movies/downloads")
    def remove_movie_download(dl_id: str = "") -> dict[str, Any]:
        return {"items": movie_store.remove_movie_download(dl_id)}

    def _hub_base_url() -> str:
        cfg = store.get_settings()
        return str(cfg.get("media_hub_url") or os.environ.get("SPATIAL_MEDIA_HUB_URL", "") or "http://127.0.0.1:8090").strip()

    @app.get("/api/v1/movies/downloads/races")
    def list_download_races(include_finished: bool = True) -> dict[str, Any]:
        return {
            "items": movie_store.list_download_races(
                exclude_jav=_hide_jav(),
                include_finished=include_finished,
                hub_base_url=_hub_base_url(),
            )
        }

    @app.post("/api/v1/movies/downloads/race")
    def start_download_race(req: DownloadRaceCreateReq) -> dict[str, Any]:
        if _hide_jav() and str(req.category or "").lower() == "jav":
            raise HTTPException(status_code=403, detail="当前已开启隐藏 JAV 内容")
        if req.target_movie_id is not None:
            _get_visible_movie(req.target_movie_id)
        try:
            race = movie_store.create_download_race(req.model_dump(), hub_base_url=_hub_base_url())
            return {"ok": True, "race": race}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/v1/movies/downloads/races/{race_id}/keep-winner")
    def keep_download_race_winner(race_id: str, req: RaceKeepWinnerReq) -> dict[str, Any]:
        try:
            race = movie_store.keep_race_winner(
                race_id,
                req.gid,
                cancel_others=req.cancel_others,
                hub_base_url=_hub_base_url(),
            )
            return {"ok": True, "race": race}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/movies/downloads/races/{race_id}/switch-source")
    def switch_download_race_source(race_id: str, req: RaceSwitchSourceReq) -> dict[str, Any]:
        try:
            race = movie_store.switch_race_source(race_id, req.gid, hub_base_url=_hub_base_url())
            return {"ok": True, "race": race}
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @app.post("/api/v1/movies/downloads/races/{race_id}/apply-replacement")
    def apply_download_race_replacement(race_id: str, req: RaceApplyReplacementReq) -> dict[str, Any]:
        try:
            return movie_store.apply_race_replacement(race_id, gid=req.gid)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/v1/movies/downloads/races/{race_id}")
    def cancel_download_race(race_id: str, delete_tasks: bool = True) -> dict[str, Any]:
        ok = movie_store.cancel_download_race(race_id, delete_tasks=delete_tasks, hub_base_url=_hub_base_url())
        if not ok:
            raise HTTPException(status_code=404, detail="竞速任务不存在")
        return {"ok": True, "race_id": race_id}

    # Lightweight background monitor for active download races (zero work when no race is running)
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        import threading as _threading
        import time as _time

        def _race_monitor_loop() -> None:
            while True:
                _time.sleep(12.0)
                try:
                    if movie_store.has_active_download_races():
                        movie_store.tick_download_races(hub_base_url=_hub_base_url())
                except Exception:
                    pass

        _threading.Thread(target=_race_monitor_loop, daemon=True, name="download-race-monitor").start()

    @app.post("/api/v1/movies/downloads/complete-sync")
    def complete_sync_downloads() -> dict[str, Any]:
        """Rescan libraries after download completion, auto-scrape matching new items, and clear done cards."""
        cfg = store.get_settings()
        scraper_cfg = ScraperConfig.from_settings(cfg)
        hub_url = str(cfg.get("media_hub_url") or os.environ.get("SPATIAL_MEDIA_HUB_URL", "") or "http://127.0.0.1:8090").strip()
        dls = movie_store.list_movie_downloads(exclude_jav=_hide_jav(), hub_base_url=hub_url)
        completed = [d for d in dls if d.get("status") == "completed"]
        scan_res = movie_store.rescan()
        auto_scraped: list[str] = []

        if completed:
            unscraped = movie_store.list_movies(scrape_status="unscraped", exclude_jav=_hide_jav(), limit=60).get("movies", [])
            for dl in completed:
                dl_title = str(dl.get("title") or "").strip().lower()
                dl_orig = str(dl.get("original_title") or "").strip().lower()
                for m in unscraped:
                    mt = str(m.get("title") or "").lower()
                    fp = str(m.get("folder_path") or "").lower()
                    if (dl_title and (dl_title[:6] in mt or dl_title[:6] in fp)) or (dl_orig and (dl_orig[:6] in mt or dl_orig[:6] in fp)):
                        try:
                            cands = search_network_candidates(
                                dl.get("title") or m.get("title") or "",
                                year=str(dl.get("year") or ""),
                                source="auto",
                                media_hint=str(m.get("category") or ""),
                                episode_count=int(m.get("episode_count") or 1),
                                config=scraper_cfg,
                            )
                            if cands:
                                folder, vp, is_root = _resolve_movie_folder_and_video(m["movie_id"], 0)
                                meta = apply_candidate_to_folder(folder, vp, cands[0], is_root_file=is_root, config=scraper_cfg)
                                movie_store.update_movie_metadata(m["movie_id"], meta)
                                auto_scraped.append(str(meta.get("title") or m["title"]))
                        except Exception:
                            pass
                        break
                movie_store.remove_movie_download(str(dl.get("id") or ""))
        return {
            "ok": True,
            "rescan": scan_res,
            "completed_cleared": len(completed),
            "auto_scraped": auto_scraped,
        }

    @app.post("/api/v1/movies/backfill-metadata")
    def backfill_movie_metadata(include_collections: bool = False) -> dict[str, Any]:
        """Non-destructively backfill `<country>` and `<set>` collection for scraped movies."""
        hide_jav = _hide_jav()
        res_m = movie_store.list_movies(scrape_status="scraped", exclude_jav=hide_jav, limit=300)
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
        scraper_cfg = _scraper_config()
        tmdb_cli = TmdbClient(scraper_cfg.tmdb_api_key, proxy=scraper_cfg.http_proxy or None) if scraper_cfg.tmdb_api_key else None
        return movie_store.get_discover_feed(kind=kind, page=page, exclude_jav=_hide_jav(), tmdb_client=tmdb_cli, refresh=refresh)

    @app.get("/api/v1/movies/watchlist")
    def get_movie_watchlist() -> dict[str, Any]:
        return {"items": movie_store.list_watchlist(exclude_jav=_hide_jav())}

    @app.post("/api/v1/movies/watchlist")
    def add_movie_watchlist(req: WatchlistAddReq) -> dict[str, Any]:
        if _hide_jav() and str(req.media_type or "").lower() == "jav":
            raise HTTPException(status_code=403, detail="当前已开启隐藏 JAV 内容")
        try:
            item = movie_store.add_watchlist_item(req.model_dump())
            return {"ok": True, "item": item, "items": movie_store.list_watchlist(exclude_jav=_hide_jav())}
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
        scraper_cfg = _scraper_config()
        tmdb_cli = TmdbClient(scraper_cfg.tmdb_api_key, proxy=scraper_cfg.http_proxy or None) if scraper_cfg.tmdb_api_key else None
        return movie_store.get_collection_missing(name, exclude_jav=_hide_jav(), tmdb_client=tmdb_cli, refresh=refresh)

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
                exclude_jav=_hide_jav(),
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
        _get_visible_movie(req.primary_id)
        for sid in req.secondary_ids:
            _get_visible_movie(sid)
        try:
            return movie_store.merge_movies(req.primary_id, req.secondary_ids)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.delete("/api/v1/movies/merge/{movie_id}")
    def unmerge_movie_folder(movie_id: int) -> dict[str, Any]:
        _get_visible_movie(movie_id)
        try:
            return movie_store.unmerge_movie(movie_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/v1/movies/ignored")
    def list_ignored_movies() -> dict[str, Any]:
        paths = movie_store.list_ignored_paths()
        if _hide_jav():
            jav_roots = [
                str(Path(l["root_path"]))
                for l in movie_store.list_libraries(exclude_jav=False)
                if str(l.get("category") or "").lower() == "jav"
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

    @app.get("/api/v1/movies/{movie_id}")
    def get_movie_detail(movie_id: int) -> dict[str, Any]:
        return {"movie": _get_visible_movie(movie_id)}

    @app.get("/api/v1/movies/{movie_id}/poster")
    def get_movie_poster(movie_id: int) -> Response:
        _get_visible_movie(movie_id)
        p = movie_store.get_or_build_poster(movie_id, "poster")
        if p and p.is_file():
            return FileResponse(p, headers={"Cache-Control": "public, max-age=60, must-revalidate"})
        svg = '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="450"><rect width="300" height="450" fill="#101724"/><text x="150" y="220" text-anchor="middle" font-size="48">🎬</text></svg>'
        return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "no-cache"})

    @app.get("/api/v1/movies/{movie_id}/season-poster")
    def get_movie_season_poster(movie_id: int, season: int = Query(default=1, ge=0)) -> Response:
        _get_visible_movie(movie_id)
        p = movie_store.get_season_poster_file(movie_id, season)
        if p and p.is_file():
            return FileResponse(p, headers={"Cache-Control": "public, max-age=60, must-revalidate"})
        return get_movie_poster(movie_id)

    @app.get("/api/v1/movies/{movie_id}/fanarts")
    def list_movie_fanarts(movie_id: int) -> dict[str, Any]:
        _get_visible_movie(movie_id)
        return {"items": movie_store.list_fanarts(movie_id)}

    @app.get("/api/v1/movies/{movie_id}/mediainfo")
    def get_movie_mediainfo(movie_id: int, episode_index: int = Query(default=0, ge=0)) -> dict[str, Any]:
        _get_visible_movie(movie_id)
        info = movie_store.get_movie_mediainfo(movie_id, episode_index=episode_index)
        if not info:
            raise HTTPException(status_code=404, detail="分集不存在")
        return {"mediainfo": info}

    @app.get("/api/v1/movies/{movie_id}/fanart")
    def get_movie_fanart(movie_id: int, index: int | None = Query(default=None, ge=0)) -> Response:
        _get_visible_movie(movie_id)
        p = movie_store.get_fanart_file(movie_id, index=index)
        if p and p.is_file():
            return FileResponse(p, headers={"Cache-Control": "public, max-age=60, must-revalidate"})
        return get_movie_poster(movie_id)

    @app.get("/api/v1/movies/{movie_id}/stream")
    def stream_movie(
        movie_id: int,
        request: Request,
        index: int = Query(default=0, ge=0),
        remux: bool = Query(default=False),
        audio: int = Query(default=0, ge=0),
        start: float = Query(default=0.0, ge=0.0),
        transcode_video: bool = Query(default=False),
    ) -> Response:
        m = _get_visible_movie(movie_id)
        videos = m.get("videos") or []
        if index >= len(videos):
            raise HTTPException(status_code=404, detail="分集不存在")
        src = Path(videos[index]["path"])
        if remux or audio > 0 or transcode_video or start > 0.5:
            try:
                return StreamingResponse(
                    iter_live_remux_mp4(
                        src,
                        audio_index=audio,
                        start_sec=start,
                        transcode_video=transcode_video,
                    ),
                    media_type="video/mp4",
                    headers={"Cache-Control": "no-store"},
                )
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except RuntimeError as exc:
                raise HTTPException(status_code=503, detail=str(exc)) from exc
        try:
            vpath, mtype = get_or_build_video_stream(src, store.live_cache_dir)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return stream_file_with_range(vpath, mtype, request)

    @app.get("/api/v1/movies/{movie_id}/playlist.m3u")
    def download_movie_m3u(movie_id: int, request: Request, index: int = Query(default=0, ge=0)) -> Response:
        """Generate an M3U playlist for PotPlayer / IINA / MPV / Infuse / VLC external playback."""
        m = _get_visible_movie(movie_id)
        videos = m.get("videos") or []
        if not videos:
            raise HTTPException(status_code=404, detail="无可用视频文件")
        base_url = str(request.base_url).rstrip("/")
        ordered = list(range(index, len(videos))) + list(range(0, min(index, len(videos))))
        lines = ["#EXTM3U"]
        title = str(m.get("title") or f"movie_{movie_id}")
        for idx in ordered:
            ep_name = str(videos[idx].get("name") or f"EP {idx + 1}")
            lines.append(f"#EXTINF:-1,{title} - {ep_name}")
            lines.append(f"{base_url}/api/v1/movies/{movie_id}/stream?index={idx}")
        body = "\n".join(lines) + "\n"
        return Response(
            content=body.encode("utf-8"),
            media_type="audio/x-mpegurl; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="movie_{movie_id}.m3u"'},
        )

    @app.put("/api/v1/movies/{movie_id}/skip-intro")
    def update_skip_intro(movie_id: int, req: SkipIntroReq) -> dict[str, Any]:
        _get_visible_movie(movie_id)
        sec = movie_store.set_skip_intro(movie_id, req.seconds)
        return {"ok": True, "movie_id": movie_id, "skip_intro_sec": sec}

    @app.get("/api/v1/movies/{movie_id}/episode-meta")
    def get_movie_episode_meta(
        movie_id: int,
        season: int = Query(default=1, ge=0),
        refresh: bool = Query(default=False),
    ) -> dict[str, Any]:
        _get_visible_movie(movie_id)
        scraper_cfg = _scraper_config()
        tmdb_cli = TmdbClient(scraper_cfg.tmdb_api_key, proxy=scraper_cfg.http_proxy or None) if scraper_cfg.tmdb_api_key else None
        try:
            return movie_store.get_episode_metadata(movie_id, season=season, tmdb_client=tmdb_cli, refresh=refresh)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/movies/{movie_id}/progress")
    def update_watch_progress(movie_id: int, req: WatchProgressReq) -> dict[str, Any]:
        m = _get_visible_movie(movie_id)
        vpath = req.video_path or ((m.get("videos") or [{}])[0].get("path", ""))
        res = movie_store.save_watch_progress(
            movie_id,
            video_path=vpath,
            position_sec=req.position_sec,
            duration_sec=req.duration_sec,
            completed=req.completed,
        )
        return {"ok": True, "watch": res}

    def _resolve_movie_folder_and_video(movie_id: int, episode_index: int = 0) -> tuple[Path, Path, bool]:
        m = movie_store.get_movie(movie_id)
        if not m:
            raise HTTPException(status_code=404, detail="影片不存在")
        raw_folder = Path(m["folder_path"])
        is_root_file = raw_folder.is_file()
        folder = raw_folder.parent if is_root_file else raw_folder
        videos = m.get("videos") or []
        if videos and 0 <= episode_index < len(videos):
            video_path = Path(videos[episode_index]["path"])
        elif is_root_file:
            video_path = raw_folder
        elif videos:
            video_path = Path(videos[0]["path"])
        else:
            video_path = raw_folder
        return folder, video_path, is_root_file

    def _render_scoped_vtt(allowed_dirs: list[Path], sub_path_str: str, offset_sec: float) -> PlainTextResponse:
        sub_path = Path(sub_path_str)
        try:
            resolved_sub = sub_path.resolve(strict=True)
            allowed = False
            for d in allowed_dirs:
                if not d.exists():
                    continue
                resolved_dir = d.resolve(strict=True)
                if resolved_dir in resolved_sub.parents or resolved_sub == resolved_dir:
                    allowed = True
                    break
            if not allowed:
                raise HTTPException(status_code=403, detail="Subtitle path outside media folder")
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Subtitle not found") from exc
        vtt = render_subtitle_as_vtt(resolved_sub, offset_sec=offset_sec)
        return PlainTextResponse(vtt, media_type="text/vtt; charset=utf-8")

    @app.get("/api/v1/movies/{movie_id}/subtitles")
    def list_movie_subtitles(movie_id: int, episode_index: int = 0) -> dict[str, Any]:
        folder, video_path, _ = _resolve_movie_folder_and_video(movie_id, episode_index)
        return {
            "items": list_subtitles_for_dir(
                folder,
                video_path.stem,
                video_path=video_path if video_path.is_file() else None,
                include_embedded=True,
            )
        }

    @app.get("/api/v1/movies/{movie_id}/subtitle")
    def get_movie_subtitle_vtt(
        movie_id: int,
        path: str,
        offset_sec: float = 0.0,
        episode_index: int = 0,
    ) -> PlainTextResponse:
        folder, video_path, _ = _resolve_movie_folder_and_video(movie_id, episode_index)
        if path.startswith("embedded:"):
            try:
                stream_idx = int(path.split(":", 1)[1])
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="Invalid embedded subtitle track") from exc
            try:
                vtt = extract_embedded_subtitle_vtt(video_path, stream_idx, store.live_cache_dir, offset_sec=offset_sec)
                return PlainTextResponse(vtt, media_type="text/vtt; charset=utf-8")
            except FileNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            except RuntimeError as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
        allowed = [folder]
        if video_path.parent != folder:
            allowed.append(video_path.parent)
        return _render_scoped_vtt(allowed, path, offset_sec)

    @app.get("/api/v1/photos/{photo_id}/subtitles")
    def list_photo_subtitles(photo_id: int) -> dict[str, Any]:
        rec = store.get_photo(photo_id)
        if rec is None or rec["trashed"]:
            raise HTTPException(status_code=404, detail="Photo not found")
        vp = Path(rec["file_path"])
        return {"items": list_subtitles_for_dir(vp.parent, vp.stem, video_path=vp if vp.is_file() else None)}

    @app.get("/api/v1/photos/{photo_id}/subtitle")
    def get_photo_subtitle_vtt(photo_id: int, path: str, offset_sec: float = 0.0) -> PlainTextResponse:
        rec = store.get_photo(photo_id)
        if rec is None or rec["trashed"]:
            raise HTTPException(status_code=404, detail="Photo not found")
        vp = Path(rec["file_path"])
        if path.startswith("embedded:"):
            try:
                stream_idx = int(path.split(":", 1)[1])
                vtt = extract_embedded_subtitle_vtt(vp, stream_idx, store.live_cache_dir, offset_sec=offset_sec)
                return PlainTextResponse(vtt, media_type="text/vtt; charset=utf-8")
            except Exception as exc:
                raise HTTPException(status_code=500, detail=str(exc)) from exc
        return _render_scoped_vtt([vp.parent], path, offset_sec)

    @app.get("/api/v1/movies/{movie_id}/candidates")
    def get_movie_scrape_candidates(
        movie_id: int,
        query: str = "",
        year: str = "",
        source: str = "auto",
        refresh: bool = False,
    ) -> dict[str, Any]:
        movie = _get_visible_movie(movie_id)
        folder, video_path, is_root_file = _resolve_movie_folder_and_video(movie_id, 0)
        raw_hint = video_path.stem if is_root_file else folder.name
        scraper_cfg = _scraper_config()
        q = query.strip() or movie.get("title") or raw_hint or ""
        items, from_cache = _search_candidates_cached(
            q,
            year=year.strip(),
            source=source,
            media_hint=movie.get("category") or "",
            year_hint="" if movie.get("has_nfo") else (movie.get("year") or ""),
            episode_count=int(movie.get("episode_count") or 1),
            refresh=refresh,
            config=scraper_cfg,
        )
        movie_store.record_scrape_history(
            movie_id=movie_id,
            folder_path=str(movie.get("folder_path") or ""),
            query=q,
            year=year.strip(),
            source=source,
            action="search_cache" if from_cache else "search",
            matched_title=str(items[0].get("title") or "") if items else "",
            matched_source=str(items[0].get("source") or "") if items else "",
            matched_source_id=str(items[0].get("source_id") or "") if items else "",
            candidates=items,
            is_jav=(str(movie.get("category") or "").lower() == "jav" or source in ("jav", "javinfo")),
        )
        return {"query": q, "source": source, "items": items, "from_cache": from_cache}

    @app.post("/api/v1/movies/{movie_id}/scrape")
    def scrape_single_movie(movie_id: int, req: MovieScrapeReq) -> dict[str, Any]:
        movie = _get_visible_movie(movie_id)
        raw_row = movie_store.get_raw_movie_row(movie_id)
        prev_nfo = str(raw_row["nfo_path"] or "") if raw_row else ""
        folder, video_path, is_root_file = _resolve_movie_folder_and_video(movie_id, 0)
        raw_hint = video_path.stem if is_root_file else folder.name
        scraper_cfg = _scraper_config()

        candidate = req.candidate
        used_query = req.query.strip() or (raw_hint if movie.get("has_nfo") and raw_hint else (movie.get("title") or raw_hint))
        if req.mode != "apply" or not candidate:
            # Prefer clean original folder/filename when item wasn't scraped yet or when re-auto-scraping
            cands, _ = _search_candidates_cached(
                used_query,
                year=req.year.strip(),
                source=req.source,
                media_hint=movie.get("category") or "",
                year_hint="" if movie.get("has_nfo") else (movie.get("year") or ""),
                episode_count=int(movie.get("episode_count") or 1),
                config=scraper_cfg,
            )
            if not cands and movie.get("title") and used_query != movie.get("title"):
                cands, _ = _search_candidates_cached(
                    str(movie.get("title")),
                    year=req.year.strip(),
                    source=req.source,
                    media_hint=movie.get("category") or "",
                    episode_count=int(movie.get("episode_count") or 1),
                    config=scraper_cfg,
                )
            if not cands:
                raise HTTPException(status_code=404, detail=f"未从网络匹配到「{used_query}」的刮削结果，可尝试手动搜索更精确的关键词或番号")
            candidate = cands[0]

        meta = apply_candidate_to_folder(
            folder,
            video_path,
            candidate,
            is_root_file=is_root_file,
            previous_nfo=prev_nfo,
            config=scraper_cfg,
        )
        updated = movie_store.update_movie_metadata(movie_id, meta)
        movie_store.record_scrape_history(
            movie_id=movie_id,
            folder_path=str(movie.get("folder_path") or ""),
            query=used_query or str(candidate.get("title") or ""),
            year=str(candidate.get("year") or req.year or ""),
            source=str(candidate.get("source") or req.source or "auto"),
            action="apply" if req.mode == "apply" else "auto_scrape",
            matched_title=str(meta.get("title") or ""),
            matched_source=str(candidate.get("source") or ""),
            matched_source_id=str(candidate.get("source_id") or ""),
            candidates=[candidate],
            is_jav=(str(movie.get("category") or "").lower() == "jav" or str(candidate.get("media_type") or "").lower() == "jav"),
        )
        return {"ok": True, "movie": updated}

    @app.post("/api/v1/movies/{movie_id}/category")
    def set_movie_category(movie_id: int, req: MovieCategoryReq) -> dict[str, Any]:
        if _hide_jav() and str(req.category or "").strip().lower() == "jav":
            raise HTTPException(status_code=403, detail="当前已开启隐藏 JAV 内容")
        try:
            updated = movie_store.set_movie_category(movie_id, req.category)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if not updated:
            raise HTTPException(status_code=404, detail="影片不存在")
        return {"ok": True, "movie": updated}

    @app.patch("/api/v1/movies/{movie_id}/marks")
    def set_movie_marks(movie_id: int, req: MovieMarksReq) -> dict[str, Any]:
        _get_visible_movie(movie_id)
        updated = movie_store.set_user_marks(
            movie_id,
            liked=req.liked,
            watched=req.watched,
            user_rating=req.user_rating,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="影片不存在")
        return {"ok": True, "movie": updated}

    @app.post("/api/v1/movies/{movie_id}/clear-scrape")
    def clear_movie_scrape(movie_id: int, req: MovieClearScrapeReq | None = None) -> dict[str, Any]:
        _get_visible_movie(movie_id)
        clear_artwork = True if req is None else bool(req.clear_artwork)
        updated = movie_store.clear_scrape_metadata(movie_id, clear_artwork=clear_artwork)
        if not updated:
            raise HTTPException(status_code=404, detail="影片不存在")
        return {"ok": True, "movie": updated}

    @app.post("/api/v1/movies/{movie_id}/clean-filenames")
    def clean_movie_filenames(movie_id: int) -> dict[str, Any]:
        _get_visible_movie(movie_id)
        res = movie_store.clean_movie_filenames(movie_id)
        if not res:
            raise HTTPException(status_code=404, detail="影片不存在")
        return {"ok": True, **res}

    @app.delete("/api/v1/movies/{movie_id}")
    def delete_movie_item(movie_id: int, delete_files: bool = False) -> dict[str, Any]:
        try:
            return movie_store.delete_movie(movie_id, delete_files=delete_files)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.delete("/api/v1/movies/{movie_id}/episodes")
    def remove_movie_episode(movie_id: int, video_path: str, delete_file: bool = False) -> dict[str, Any]:
        try:
            return movie_store.remove_movie_episode(movie_id, video_path=video_path, delete_file=delete_file)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    def _run_jav_organize_for_one(movie_id: int, inplace: bool | None = None) -> dict[str, Any]:
        cfg = store.get_settings()
        scraper_cfg = ScraperConfig.from_settings(cfg)
        use_inplace = bool(cfg.get("jav_organize_inplace", True)) if inplace is None else inplace
        movie = movie_store.get_movie(movie_id)
        if not movie:
            raise FileNotFoundError("影片不存在")
        libs = {l["library_id"]: Path(l["root_path"]) for l in movie_store.list_libraries()}
        lib_root = libs.get(movie["library_id"])
        folder, _, is_root_file = _resolve_movie_folder_and_video(movie_id, 0)
        video_paths = [Path(v["path"]) for v in (movie.get("videos") or []) if v.get("path")]
        if not video_paths:
            video_paths = [folder]
        res = organize_jav_movie(
            folder,
            video_paths,
            lib_root or folder.parent,
            is_root_file=is_root_file,
            organize_inplace=use_inplace,
            config=scraper_cfg,
        )
        updated = movie_store.relocate_organized_jav(
            movie_id,
            res["target_dir"],
            res["video_paths"],
            res["meta"],
        )
        return {"ok": True, "organize": res, "movie": updated}

    @app.post("/api/v1/movies/{movie_id}/organize-jav")
    def organize_single_jav(movie_id: int, req: JavOrganizeReq | None = None) -> dict[str, Any]:
        if _hide_jav():
            raise HTTPException(status_code=403, detail="当前已开启隐藏 JAV 内容")
        try:
            return _run_jav_organize_for_one(movie_id, req.organize_inplace if req else None)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/movies/organize-jav-batch")
    def organize_batch_jav(req: JavBatchReq) -> dict[str, Any]:
        if _hide_jav():
            raise HTTPException(status_code=403, detail="当前已开启隐藏 JAV 内容")
        if req.movie_ids:
            target_ids = list(req.movie_ids)
        else:
            res_m = movie_store.list_movies(
                category="jav",
                scrape_status="unscraped" if req.only_unscraped else "all",
                limit=120,
            )
            target_ids = [m["movie_id"] for m in res_m.get("movies", [])]

        def run_job(ctx):
            done_cnt = 0
            failed: list[str] = []
            tot = len(target_ids)
            for idx, mid in enumerate(target_ids):
                if ctx.is_cancelled():
                    break
                m = movie_store.get_movie(mid)
                title = m["title"] if m else f"#{mid}"
                ctx.update(processed=idx, total=tot, step=f"({idx + 1}/{tot}) 整理 {title}...")
                try:
                    out = _run_jav_organize_for_one(mid, req.organize_inplace)
                    done_cnt += 1
                    ctx.log(f"✅ {out['organize']['code']} -> {out['organize']['target_dir']}")
                except Exception as exc:
                    failed.append(f"{title}: {exc}")
                    ctx.log(f"⚠️ 跳过 {title}: {exc}")
            return {"organized": done_cnt, "total": tot, "failed": failed}

        task = task_mgr.submit("jav_organize", f"JAV 影片整理 ({len(target_ids)} 部)", run_job, total=len(target_ids))
        return {"queued": True, "task": task}

    @app.post("/api/v1/movies/scrape-batch")
    def scrape_batch_movies(req: BatchScrapeReq) -> dict[str, Any]:
        hide_jav = _hide_jav()
        if req.movie_ids:
            target_ids = [
                mid for mid in req.movie_ids
                if not (hide_jav and (movie_store.get_movie(mid) or {}).get("category") == "jav")
            ]
        else:
            res_m = movie_store.list_movies(
                category=req.category,
                scrape_status="unscraped" if req.only_unscraped else "all",
                exclude_jav=hide_jav,
                limit=120,
            )
            target_ids = [m["movie_id"] for m in res_m.get("movies", [])]

        def run_job(ctx):
            scraper_cfg = _scraper_config()
            ok_cnt = 0
            missed: list[str] = []
            tot = len(target_ids)
            for idx, mid in enumerate(target_ids):
                if ctx.is_cancelled():
                    break
                movie = movie_store.get_movie(mid)
                if not movie:
                    continue
                q = movie.get("title") or ""
                ctx.update(processed=idx, total=tot, step=f"({idx + 1}/{tot}) 正在联网刮削 {q}...")
                try:
                    folder, vp, is_root = _resolve_movie_folder_and_video(mid, 0)
                    raw_row = movie_store.get_raw_movie_row(mid)
                    prev_nfo = str(raw_row["nfo_path"] or "") if raw_row else ""
                    cands, from_cache = _search_candidates_cached(
                        q,
                        source="auto",
                        media_hint=movie.get("category") or "",
                        year_hint=movie.get("year") or "",
                        episode_count=int(movie.get("episode_count") or 1),
                        config=scraper_cfg,
                    )
                    if not cands:
                        raw_hint = vp.stem if is_root else folder.name
                        if raw_hint and raw_hint != q:
                            cands, from_cache = _search_candidates_cached(
                                raw_hint,
                                source="auto",
                                media_hint=movie.get("category") or "",
                                episode_count=int(movie.get("episode_count") or 1),
                                config=scraper_cfg,
                            )
                    if not cands:
                        missed.append(q)
                        ctx.log(f"❌ 未匹配: {q}")
                        continue
                    meta = apply_candidate_to_folder(folder, vp, cands[0], is_root_file=is_root, previous_nfo=prev_nfo, config=scraper_cfg)
                    movie_store.update_movie_metadata(mid, meta)
                    movie_store.record_scrape_history(
                        movie_id=mid,
                        folder_path=str(movie.get("folder_path") or ""),
                        query=q,
                        year=str(cands[0].get("year") or ""),
                        source=str(cands[0].get("source") or "auto"),
                        action="batch_scrape",
                        matched_title=str(meta.get("title") or ""),
                        matched_source=str(cands[0].get("source") or ""),
                        matched_source_id=str(cands[0].get("source_id") or ""),
                        candidates=[cands[0]],
                        is_jav=(str(movie.get("category") or "").lower() == "jav"),
                    )
                    ok_cnt += 1
                    ctx.log(f"✅ {q} -> {meta.get('title')} ({cands[0].get('source')}{' · 缓存' if from_cache else ''})")
                except Exception as exc:
                    missed.append(f"{q}: {exc}")
                    ctx.log(f"⚠️ 错误 {q}: {exc}")
            return {"scraped": ok_cnt, "total": tot, "missed": missed}

        task = task_mgr.submit("movie_scrape_batch", f"批量联网刮削 ({len(target_ids)} 部)", run_job, total=len(target_ids))
        return {"queued": True, "task": task}

    # ================= 1B. Persistent Playlist / Watch Queue =================

    @app.get("/api/v1/playlist")
    def get_playlist() -> dict[str, Any]:
        return {"items": movie_store.list_playlist(exclude_jav=_hide_jav())}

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
        return {"item": item, "items": movie_store.list_playlist(exclude_jav=_hide_jav())}

    @app.delete("/api/v1/playlist/items/{item_id}")
    def delete_from_playlist(item_id: str) -> dict[str, Any]:
        movie_store.remove_playlist_item(item_id)
        return {"items": movie_store.list_playlist(exclude_jav=_hide_jav())}

    @app.delete("/api/v1/playlist")
    def clear_playlist() -> dict[str, Any]:
        return {"cleared": movie_store.clear_playlist()}

    # ================= 1C. AutoBangumi 自动追番引擎 =================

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

    @app.get("/api/v1/bangumi/items")
    def list_bangumi_items(
        rule_id: str = "",
        status: str = "",
        limit: int = Query(default=80, ge=1, le=300),
    ) -> dict[str, Any]:
        return {"items": bangumi_mgr.list_items(rule_id=rule_id, status=status, limit=limit)}

    @app.post("/api/v1/bangumi/items/{item_id}/retry")
    def retry_bangumi_item(item_id: str) -> dict[str, Any]:
        try:
            return bangumi_mgr.retry_item(item_id)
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

    # Lightweight background AutoBangumi scheduler (polls RSS & auto-archives completed episodes)
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        import threading as _bg_threading
        import time as _bg_time

        def _bangumi_scheduler_loop() -> None:
            last_poll_ts = 0.0
            while True:
                _bg_time.sleep(60.0)
                try:
                    if bangumi_mgr.has_pending_downloads():
                        bangumi_mgr.sync_and_archive()
                    cfg = bangumi_mgr.get_config()
                    if cfg.get("enabled"):
                        interval_sec = max(300, int(cfg.get("poll_interval_min") or 30) * 60)
                        now_ts = _bg_time.time()
                        if now_ts - last_poll_ts >= interval_sec:
                            feeds = [f for f in bangumi_mgr.list_feeds() if f.get("enabled")]
                            if feeds:
                                last_poll_ts = now_ts
                                bangumi_mgr.poll_feeds()
                            else:
                                last_poll_ts = now_ts
                except Exception:
                    pass

        _bg_threading.Thread(target=_bangumi_scheduler_loop, daemon=True, name="autobangumi-scheduler").start()

    # ================= 2. 3D Compute Nodes & Remote Provisioning =================

    @app.get("/api/v1/nodes")
    def list_nodes() -> dict[str, Any]:
        return {"nodes": node_mgr.list_nodes(), "jobs": node_mgr.list_jobs()}

    @app.post("/api/v1/nodes/bootstrap-token")
    def create_node_token(req: BootstrapTokenReq, request: Request) -> dict[str, Any]:
        tok = node_mgr.create_bootstrap_token(req.node_name, req.platform, req.work_dir)
        host_hdr = request.headers.get("host") or f"{request.url.hostname or '192.168.68.146'}:8810"
        scheme = request.url.scheme or "http"
        base_url = f"{scheme}://{host_hdr}"
        t = tok["token"]
        return {
            **tok,
            "base_url": base_url,
            "bash_cmd": f"curl -sSL '{base_url}/api/v1/nodes/bootstrap.sh?token={t}' | bash",
            "ps1_cmd": f"irm '{base_url}/api/v1/nodes/bootstrap.ps1?token={t}' | iex",
        }

    @app.get("/api/v1/nodes/bootstrap.sh")
    def get_bootstrap_sh(token: str, request: Request) -> PlainTextResponse:
        host_hdr = request.headers.get("host") or "192.168.68.146:8810"
        base_url = f"{request.url.scheme or 'http'}://{host_hdr}"
        return PlainTextResponse(node_mgr.render_bootstrap_sh(token, base_url), media_type="text/x-shellscript")

    @app.get("/api/v1/nodes/bootstrap.ps1")
    def get_bootstrap_ps1(token: str, request: Request) -> PlainTextResponse:
        host_hdr = request.headers.get("host") or "192.168.68.146:8810"
        base_url = f"{request.url.scheme or 'http'}://{host_hdr}"
        return PlainTextResponse(node_mgr.render_bootstrap_ps1(token, base_url), media_type="text/plain")

    @app.get("/api/v1/nodes/worker-bundle.tar.gz")
    def get_worker_bundle() -> Response:
        data = build_worker_bundle_bytes()
        return Response(content=data, media_type="application/gzip")

    @app.post("/api/v1/nodes/register")
    async def register_node_callback(request: Request) -> dict[str, Any]:
        payload = await request.json()
        try:
            node = node_mgr.register_from_callback(payload)
            return {"ok": True, "node": node}
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc

    @app.post("/api/v1/nodes/provision")
    def provision_node_ssh(req: SshProvisionReq) -> dict[str, Any]:
        try:
            return node_mgr.provision_via_ssh(
                name=req.name,
                host=req.host,
                ssh_port=req.ssh_port,
                username=req.username,
                password=req.password,
                platform=req.platform,
                work_dir=req.work_dir,
                auto_install_deps=req.auto_install_deps,
            )
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/nodes/{node_id}/probe")
    def probe_compute_node(node_id: str) -> dict[str, Any]:
        try:
            return {"node": node_mgr.probe_node(node_id)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.delete("/api/v1/nodes/{node_id}")
    def remove_compute_node(node_id: str) -> dict[str, Any]:
        if not node_mgr.delete_node(node_id):
            raise HTTPException(status_code=404, detail="节点不存在")
        return {"deleted": True}

    @app.post("/api/v1/nodes/{node_id}/run-3d-photo")
    def run_3d_from_photo(node_id: str, req: Run3dFromPhotoReq) -> dict[str, Any]:
        rec = store.get_photo(req.photo_id)
        if not rec or rec["trashed"]:
            raise HTTPException(status_code=404, detail="照片不存在")
        src = Path(rec["file_path"])
        if not src.is_file():
            raise HTTPException(status_code=404, detail="源文件不存在")
        job = node_mgr.submit_remote_3d_job(
            node_id=node_id,
            input_path=src,
            title=req.title or Path(rec["file_name"]).stem,
            source_photo_id=req.photo_id,
            store=store,
        )
        return {"job": job}

    @app.post("/api/v1/nodes/{node_id}/run-3d-upload")
    async def run_3d_from_upload(
        node_id: str,
        file: Annotated[UploadFile, File()],
        title: Annotated[str, Form()] = "",
    ) -> dict[str, Any]:
        tmp_dir = Path(tempfile.mkdtemp(prefix="fnos3d_up_"))
        safe_name = Path(file.filename or "input.jpg").name
        dst = tmp_dir / safe_name
        dst.write_bytes(await file.read())
        job = node_mgr.submit_remote_3d_job(
            node_id=node_id,
            input_path=dst,
            title=title or dst.stem,
            source_photo_id=None,
            store=store,
        )
        return {"job": job}

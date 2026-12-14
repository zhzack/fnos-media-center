"""Cinema item detail, artwork, streaming, subtitles, scraping, and JAV organization routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse

from media_asset import get_or_build_video_stream, iter_live_remux_mp4
from spatial_album.cinema.art_sync import save_movie_artwork
from spatial_album.cinema.routes_hls import register_hls_routes
from media_clients.tmdb import TmdbClient
from spatial_album.cinema.schemas import (
    BatchScrapeReq,
    JavBatchReq,
    JavOrganizeReq,
    MovieArtworkReq,
    MovieCategoryReq,
    MovieClearScrapeReq,
    MovieMarksReq,
    MovieScrapeReq,
    SkipIntroReq,
    WatchProgressReq,
    resolve_movie_folder_and_video,
)
from spatial_album.platform.http_utils import stream_file_with_range
from spatial_album.scraper_and_subs import (
    ScraperConfig,
    _http_download,
    apply_candidate_to_folder,
    extract_embedded_subtitle_vtt,
    extract_year_hint,
    list_subtitles_for_dir,
    organize_jav_movie,
    pick_auto_candidate,
    render_subtitle_as_vtt,
)


def register_cinema_media_routes(
    app: FastAPI,
    *,
    store: Any,
    movie_store: Any,
    task_mgr: Any,
    hide_jav: Callable[[], bool],
    scraper_config: Callable[[], ScraperConfig],
    search_candidates_cached: Callable[..., tuple[list[dict[str, Any]], bool]],
    get_visible_movie: Callable[[int], dict[str, Any]],
) -> None:
    """Register `/api/v1/movies/{movie_id}*`, batch scrape/JAV, and photo subtitle routes."""

    @app.get("/api/v1/movies/{movie_id}")
    def get_movie_detail(movie_id: int) -> dict[str, Any]:
        return {"movie": get_visible_movie(movie_id)}

    @app.get("/api/v1/movies/{movie_id}/poster")
    def get_movie_poster(movie_id: int) -> Response:
        get_visible_movie(movie_id)
        p = movie_store.get_or_build_poster(movie_id, "poster")
        if p and p.is_file():
            return FileResponse(p, headers={"Cache-Control": "public, max-age=60, must-revalidate"})
        svg = '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="450"><rect width="300" height="450" fill="#101724"/><text x="150" y="220" text-anchor="middle" font-size="48">🎬</text></svg>'
        return Response(content=svg, media_type="image/svg+xml", headers={"Cache-Control": "no-cache"})

    @app.get("/api/v1/movies/{movie_id}/season-poster")
    def get_movie_season_poster(movie_id: int, season: int = Query(default=1, ge=0)) -> Response:
        get_visible_movie(movie_id)
        p = movie_store.get_season_poster_file(movie_id, season)
        if p and p.is_file():
            return FileResponse(p, headers={"Cache-Control": "public, max-age=60, must-revalidate"})
        return get_movie_poster(movie_id)

    @app.get("/api/v1/movies/{movie_id}/fanarts")
    def list_movie_fanarts(movie_id: int) -> dict[str, Any]:
        get_visible_movie(movie_id)
        return {"items": movie_store.list_fanarts(movie_id)}

    @app.get("/api/v1/movies/{movie_id}/mediainfo")
    def get_movie_mediainfo(movie_id: int, episode_index: int = Query(default=0, ge=0)) -> dict[str, Any]:
        get_visible_movie(movie_id)
        info = movie_store.get_movie_mediainfo(movie_id, episode_index=episode_index)
        if not info:
            raise HTTPException(status_code=404, detail="分集不存在")
        return {"mediainfo": info}

    @app.get("/api/v1/movies/{movie_id}/fanart")
    def get_movie_fanart(movie_id: int, index: int | None = Query(default=None, ge=0)) -> Response:
        get_visible_movie(movie_id)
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
        m = get_visible_movie(movie_id)
        videos = m.get("videos") or []
        if index >= len(videos):
            raise HTTPException(status_code=404, detail="分集不存在")
        src = Path(videos[index]["path"])
        if remux or audio > 0 or transcode_video or start > 0.5:
            src_vcodec = ""
            if not transcode_video:
                try:
                    mi = movie_store.get_movie_mediainfo(movie_id, episode_index=index)
                    src_vcodec = str(((mi or {}).get("video") or {}).get("codec") or "")
                except Exception:
                    src_vcodec = ""
            try:
                return StreamingResponse(
                    iter_live_remux_mp4(
                        src,
                        audio_index=audio,
                        start_sec=start,
                        transcode_video=transcode_video,
                        source_vcodec=src_vcodec,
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

    register_hls_routes(app, store=store, movie_store=movie_store, get_visible_movie=get_visible_movie)

    @app.get("/api/v1/movies/{movie_id}/playlist.m3u")
    def download_movie_m3u(movie_id: int, request: Request, index: int = Query(default=0, ge=0)) -> Response:
        """Generate an M3U playlist for PotPlayer / IINA / MPV / Infuse / VLC external playback."""
        m = get_visible_movie(movie_id)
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
        get_visible_movie(movie_id)
        sec = movie_store.set_skip_intro(movie_id, req.seconds)
        return {"ok": True, "movie_id": movie_id, "skip_intro_sec": sec}

    @app.get("/api/v1/movies/{movie_id}/episode-meta")
    def get_movie_episode_meta(
        movie_id: int,
        season: int = Query(default=1, ge=0),
        refresh: bool = Query(default=False),
    ) -> dict[str, Any]:
        get_visible_movie(movie_id)
        scraper_cfg = scraper_config()
        tmdb_cli = TmdbClient(scraper_cfg.tmdb_api_key, proxy=scraper_cfg.http_proxy or None) if scraper_cfg.tmdb_api_key else None
        try:
            return movie_store.get_episode_metadata(movie_id, season=season, tmdb_client=tmdb_cli, refresh=refresh)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/v1/movies/{movie_id}/progress")
    def update_watch_progress(movie_id: int, req: WatchProgressReq) -> dict[str, Any]:
        m = get_visible_movie(movie_id)
        vpath = req.video_path or ((m.get("videos") or [{}])[0].get("path", ""))
        res = movie_store.save_watch_progress(
            movie_id,
            video_path=vpath,
            position_sec=req.position_sec,
            duration_sec=req.duration_sec,
            completed=req.completed,
        )
        return {"ok": True, "watch": res}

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
        folder, video_path, _ = resolve_movie_folder_and_video(movie_store, movie_id, episode_index)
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
        folder, video_path, _ = resolve_movie_folder_and_video(movie_store, movie_id, episode_index)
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
        movie = get_visible_movie(movie_id)
        folder, video_path, is_root_file = resolve_movie_folder_and_video(movie_store, movie_id, 0)
        raw_hint = video_path.stem if is_root_file else folder.name
        scraper_cfg = scraper_config()
        q = query.strip() or movie.get("title") or raw_hint or ""
        items, from_cache = search_candidates_cached(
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
        movie = get_visible_movie(movie_id)
        raw_row = movie_store.get_raw_movie_row(movie_id)
        prev_nfo = str(raw_row["nfo_path"] or "") if raw_row else ""
        folder, video_path, is_root_file = resolve_movie_folder_and_video(movie_store, movie_id, 0)
        raw_hint = video_path.stem if is_root_file else folder.name
        scraper_cfg = scraper_config()

        candidate = req.candidate
        used_query = req.query.strip() or (raw_hint if raw_hint else (movie.get("title") or ""))
        if req.mode != "apply" or not candidate:
            m_cat = movie.get("category") or ""
            ep_cnt = int(movie.get("episode_count") or 1)
            y_hint = req.year.strip() or extract_year_hint(used_query) or ("" if movie.get("has_nfo") else (movie.get("year") or ""))
            cands, _ = search_candidates_cached(
                used_query, year=req.year.strip(), source=req.source, media_hint=m_cat,
                year_hint=y_hint, episode_count=ep_cnt, config=scraper_cfg,
            )
            picked, reject = pick_auto_candidate(cands, target_year=y_hint, media_hint=m_cat, episode_count=ep_cnt)
            if not picked and movie.get("title") and used_query != movie.get("title"):
                cands2, _ = search_candidates_cached(
                    str(movie.get("title")), year=req.year.strip(), source=req.source,
                    media_hint=m_cat, year_hint=y_hint, episode_count=ep_cnt, config=scraper_cfg,
                )
                picked, reject2 = pick_auto_candidate(cands2, target_year=y_hint, media_hint=m_cat, episode_count=ep_cnt)
                reject = reject2 or reject
            if not picked:
                raise HTTPException(
                    status_code=422 if cands else 404,
                    detail=f"未找到「{used_query}」的高置信度刮削结果（{reject}），请改用手动匹配选择正确条目",
                )
            candidate = picked

        meta = apply_candidate_to_folder(
            folder,
            video_path,
            candidate,
            is_root_file=is_root_file,
            previous_nfo=prev_nfo,
            config=scraper_cfg,
            skip_enrich=bool(req.skip_enrich),
            client_assets=req.client_assets.model_dump() if req.client_assets is not None else None,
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

    @app.post("/api/v1/movies/{movie_id}/artwork")
    def save_single_movie_artwork(movie_id: int, req: MovieArtworkReq) -> dict[str, Any]:
        get_visible_movie(movie_id)
        folder, video_path, is_root_file = resolve_movie_folder_and_video(movie_store, movie_id, 0)
        cfg = scraper_config()
        res = save_movie_artwork(
            movie_store, movie_id, folder, video_path, is_root_file=is_root_file,
            poster_url=req.poster_url, fanart_url=req.fanart_url,
            client_assets=req.client_assets.model_dump() if req.client_assets else None,
            fallback_video_frame=req.fallback_video_frame,
            download_fn=lambda u, d, sub: _http_download(u, d, config=cfg, cache_subdir=sub),
        )
        return {"ok": bool(res["poster_ok"] or res["fanart_ok"]), **res, "movie": movie_store.get_movie(movie_id)}

    @app.post("/api/v1/movies/{movie_id}/category")
    def set_movie_category(movie_id: int, req: MovieCategoryReq) -> dict[str, Any]:
        if hide_jav() and str(req.category or "").strip().lower() == "jav":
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
        get_visible_movie(movie_id)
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
        get_visible_movie(movie_id)
        clear_artwork = True if req is None else bool(req.clear_artwork)
        updated = movie_store.clear_scrape_metadata(movie_id, clear_artwork=clear_artwork)
        if not updated:
            raise HTTPException(status_code=404, detail="影片不存在")
        return {"ok": True, "movie": updated}

    @app.post("/api/v1/movies/{movie_id}/clean-filenames")
    def clean_movie_filenames(movie_id: int) -> dict[str, Any]:
        get_visible_movie(movie_id)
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
        libs = {lib["library_id"]: Path(lib["root_path"]) for lib in movie_store.list_libraries()}
        lib_root = libs.get(movie["library_id"])
        folder, _, is_root_file = resolve_movie_folder_and_video(movie_store, movie_id, 0)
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
        if hide_jav():
            raise HTTPException(status_code=403, detail="当前已开启隐藏 JAV 内容")
        try:
            return _run_jav_organize_for_one(movie_id, req.organize_inplace if req else None)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/movies/organize-jav-batch")
    def organize_batch_jav(req: JavBatchReq) -> dict[str, Any]:
        if hide_jav():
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
        hide = hide_jav()
        if req.movie_ids:
            target_ids = [
                mid for mid in req.movie_ids
                if not (hide and (movie_store.get_movie(mid) or {}).get("category") == "jav")
            ]
        else:
            res_m = movie_store.list_movies(
                category=req.category,
                scrape_status="unscraped" if req.only_unscraped else "all",
                exclude_jav=hide,
                limit=120,
            )
            target_ids = [m["movie_id"] for m in res_m.get("movies", [])]

        def run_job(ctx):
            scraper_cfg = scraper_config()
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
                    folder, vp, is_root = resolve_movie_folder_and_video(movie_store, mid, 0)
                    raw_row = movie_store.get_raw_movie_row(mid)
                    prev_nfo = str(raw_row["nfo_path"] or "") if raw_row else ""
                    # 优先用目录名/文件名搜索，防止历史错刮标题自我强化
                    raw_hint = vp.stem if is_root else folder.name
                    primary_q = raw_hint or q
                    m_cat = movie.get("category") or ""
                    ep_cnt = int(movie.get("episode_count") or 1)
                    y_hint = extract_year_hint(primary_q) or (movie.get("year") or "")
                    cands, from_cache = search_candidates_cached(
                        primary_q, source="auto", media_hint=m_cat, year_hint=y_hint, episode_count=ep_cnt, config=scraper_cfg,
                    )
                    picked, reject = pick_auto_candidate(cands, target_year=y_hint, media_hint=m_cat, episode_count=ep_cnt)
                    if not picked and q and q != primary_q:
                        cands2, from_cache = search_candidates_cached(
                            q, source="auto", media_hint=m_cat, year_hint=y_hint, episode_count=ep_cnt, config=scraper_cfg,
                        )
                        picked, reject2 = pick_auto_candidate(cands2, target_year=y_hint, media_hint=m_cat, episode_count=ep_cnt)
                        reject = reject2 or reject
                    if not picked:
                        missed.append(f"{primary_q}（{reject}）")
                        ctx.log(f"⏭️ 跳过 {primary_q}: {reject}")
                        continue
                    meta = apply_candidate_to_folder(folder, vp, picked, is_root_file=is_root, previous_nfo=prev_nfo, config=scraper_cfg)
                    movie_store.update_movie_metadata(mid, meta)
                    movie_store.record_scrape_history(
                        movie_id=mid, folder_path=str(movie.get("folder_path") or ""),
                        query=primary_q, year=str(picked.get("year") or ""), source=str(picked.get("source") or "auto"),
                        action="batch_scrape", matched_title=str(meta.get("title") or ""),
                        matched_source=str(picked.get("source") or ""), matched_source_id=str(picked.get("source_id") or ""),
                        candidates=[picked], is_jav=(m_cat.lower() == "jav"),
                    )
                    ok_cnt += 1
                    ctx.log(f"✅ {primary_q} -> {meta.get('title')} ({picked.get('source')}{' · 缓存' if from_cache else ''})")
                except Exception as exc:
                    missed.append(f"{q}: {exc}")
                    ctx.log(f"⚠️ 错误 {q}: {exc}")
            return {"scraped": ok_cnt, "total": tot, "missed": missed}

        task = task_mgr.submit("movie_scrape_batch", f"批量联网刮削 ({len(target_ids)} 部)", run_job, total=len(target_ids))
        return {"queued": True, "task": task}

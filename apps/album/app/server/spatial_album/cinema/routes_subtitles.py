"""Cinema subtitle discovery, 4-type diagnostics, online search, download, and auto-match routes."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from spatial_album.cinema.schemas import resolve_movie_folder_and_video
from spatial_album.scraper_and_subs import ScraperConfig
from spatial_album.subtitle_online import download_and_save_subtitle, search_online_subtitles
from spatial_album.subtitle_tools import (
    extract_embedded_subtitle_vtt,
    inspect_subtitle_context,
    list_subtitles_for_dir,
)

logger = logging.getLogger("spatial_album.cinema.subtitles")


class SubtitleSearchReq(BaseModel):
    episode_index: int = 0
    query: str = ""


class SubtitleDownloadReq(BaseModel):
    episode_index: int = 0
    url: str
    ext: str = ".srt"
    lang: str = "zh"
    source: str = "online"


class SubtitleAutoMatchReq(BaseModel):
    episode_index: int = 0


class SubtitleBackfillReq(BaseModel):
    category: str = ""
    limit: int = 120


def register_cinema_subtitle_routes(
    app: FastAPI,
    *,
    store: Any,
    movie_store: Any,
    task_mgr: Any = None,
    hide_jav: Callable[[], bool] | None = None,
    scraper_config: Callable[[], ScraperConfig],
    get_visible_movie: Callable[[int], dict[str, Any]],
    render_scoped_vtt: Callable[[list[Path], str, float], PlainTextResponse],
) -> None:
    """Register movie subtitle listing, VTT streaming, online search, download, and auto-match APIs."""

    def _list_and_inspect(movie_id: int, episode_index: int) -> tuple[dict[str, Any], Path, Path, list[dict[str, Any]], dict[str, Any]]:
        movie = get_visible_movie(movie_id)
        folder, video_path, _ = resolve_movie_folder_and_video(movie_store, movie_id, episode_index)
        vp = video_path if video_path.is_file() else None
        items = list_subtitles_for_dir(folder, video_path.stem, video_path=vp, include_embedded=True)
        meta = inspect_subtitle_context(folder, vp, items, movie)
        return movie, folder, video_path, items, meta

    @app.get("/api/v1/movies/{movie_id}/subtitles")
    def list_movie_subtitles(movie_id: int, episode_index: int = 0) -> dict[str, Any]:
        _, _, _, items, meta = _list_and_inspect(movie_id, episode_index)
        return {"items": items, "meta": meta}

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
        return render_scoped_vtt(allowed, path, offset_sec)

    @app.post("/api/v1/movies/{movie_id}/subtitles/search")
    def search_movie_online_subtitles(movie_id: int, req: SubtitleSearchReq) -> dict[str, Any]:
        movie, _, video_path, _, meta = _list_and_inspect(movie_id, req.episode_index)
        videos = movie.get("videos") or []
        ep = videos[req.episode_index] if 0 <= req.episode_index < len(videos) else {}
        cfg = scraper_config()
        candidates = search_online_subtitles(
            video_path if video_path.is_file() else None,
            title=str(movie.get("title") or ""),
            original_title=str(movie.get("original_title") or ""),
            year=str(movie.get("year") or ""),
            imdb_id=str(movie.get("imdb_id") or ""),
            category=str(movie.get("category") or "movie"),
            season=ep.get("season"),
            episode=ep.get("episode"),
            query=req.query,
            proxy=cfg.http_proxy or "",
        )
        return {
            "items": candidates,
            "default_query": meta["default_query"],
            "meta": meta,
        }

    @app.post("/api/v1/movies/{movie_id}/subtitles/download")
    def download_movie_online_subtitle(movie_id: int, req: SubtitleDownloadReq) -> dict[str, Any]:
        _, folder, video_path, _, _ = _list_and_inspect(movie_id, req.episode_index)
        if not video_path.is_file():
            raise HTTPException(status_code=404, detail="视频文件不存在，无法保存字幕")
        cfg = scraper_config()
        try:
            saved = download_and_save_subtitle(
                req.url,
                video_path=video_path,
                lang=req.lang,
                ext_hint=req.ext,
                source=req.source,
                proxy=cfg.http_proxy or "",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"下载字幕失败: {exc}") from exc

        items = list_subtitles_for_dir(folder, video_path.stem, video_path=video_path, include_embedded=True)
        saved_resolved = str(saved.resolve())
        track = next((it for it in items if str(Path(it["path"]).resolve()) == saved_resolved), None)
        if track is None:
            track = {
                "index": 0,
                "label": saved.name,
                "name": saved.name,
                "ext": saved.suffix.lower(),
                "path": str(saved),
                "embedded": False,
            }
        return {"ok": True, "track": track, "items": items}

    @app.post("/api/v1/movies/{movie_id}/subtitles/auto-match")
    def auto_match_movie_subtitle(movie_id: int, req: SubtitleAutoMatchReq) -> dict[str, Any]:
        movie, folder, video_path, items, meta = _list_and_inspect(movie_id, req.episode_index)
        if items:
            return {"ok": True, "matched": False, "skipped_reason": "already_has_local", "track": items[0], "items": items, "meta": meta}
        if not meta.get("should_auto_fetch"):
            return {"ok": True, "matched": False, "skipped_reason": meta.get("status", "skipped"), "track": None, "items": [], "meta": meta}
        if not video_path.is_file():
            return {"ok": True, "matched": False, "skipped_reason": "video_missing", "track": None, "items": [], "meta": meta}

        videos = movie.get("videos") or []
        ep = videos[req.episode_index] if 0 <= req.episode_index < len(videos) else {}
        cfg = scraper_config()
        candidates = search_online_subtitles(
            video_path,
            title=str(movie.get("title") or ""),
            original_title=str(movie.get("original_title") or ""),
            year=str(movie.get("year") or ""),
            imdb_id=str(movie.get("imdb_id") or ""),
            category=str(movie.get("category") or "movie"),
            season=ep.get("season"),
            episode=ep.get("episode"),
            proxy=cfg.http_proxy or "",
        )
        zh_candidates = [c for c in candidates if c.get("lang") == "zh"]
        pool = zh_candidates or candidates[:2]
        for cand in pool[:4]:
            try:
                saved = download_and_save_subtitle(
                    cand["url"],
                    video_path=video_path,
                    lang=str(cand.get("lang") or "zh"),
                    ext_hint=str(cand.get("ext") or ".srt"),
                    source=str(cand.get("source") or "auto"),
                    proxy=cfg.http_proxy or "",
                )
            except Exception:
                continue
            new_items = list_subtitles_for_dir(folder, video_path.stem, video_path=video_path, include_embedded=True)
            saved_resolved = str(saved.resolve())
            track = next((it for it in new_items if str(Path(it["path"]).resolve()) == saved_resolved), None) or new_items[0]
            new_meta = inspect_subtitle_context(folder, video_path, new_items, movie)
            return {
                "ok": True,
                "matched": True,
                "source_label": cand.get("source_label") or "",
                "track": track,
                "items": new_items,
                "meta": new_meta,
            }
        return {"ok": True, "matched": False, "skipped_reason": "no_online_match", "track": None, "items": [], "meta": meta}

    @app.post("/api/v1/movies/subtitles/backfill")
    def backfill_library_subtitles(req: SubtitleBackfillReq) -> dict[str, Any]:
        """Queue a background job to auto-fetch Chinese subtitles for foreign movies lacking text subs."""
        if task_mgr is None:
            raise HTTPException(status_code=503, detail="后台任务服务未就绪")
        listed = movie_store.list_movies(
            category=req.category or "",
            limit=max(1, min(int(req.limit or 120), 400)),
            offset=0,
            exclude_categories=["jav"] if (hide_jav and hide_jav()) else None,
        )
        candidates_movies: list[dict[str, Any]] = []
        for m in listed.get("movies") or []:
            videos = m.get("videos") or []
            if not videos or m.get("category") == "jav":
                continue
            vp = Path(videos[0].get("path") or "")
            folder = Path(m.get("folder_path") or vp.parent)
            if not vp.is_file():
                continue
            existing = list_subtitles_for_dir(folder, vp.stem, video_path=vp, include_embedded=True)
            if existing:
                continue
            meta = inspect_subtitle_context(folder, vp, existing, m)
            if meta.get("should_auto_fetch"):
                candidates_movies.append(m)

        if not candidates_movies:
            return {"queued": False, "target_count": 0, "message": "暂无需要补齐字幕的外语影片"}

        def _worker(progress_cb: Callable[[int, int, str], None]) -> dict[str, Any]:
            cfg = scraper_config()
            matched = 0
            failed = 0
            total = len(candidates_movies)
            for idx, m in enumerate(candidates_movies, start=1):
                title = str(m.get("title") or f"#{m.get('movie_id')}")
                progress_cb(idx, total, f"正在匹配字幕：{title} ({idx}/{total})")
                videos = m.get("videos") or []
                vp = Path(videos[0].get("path") or "")
                ep = videos[0]
                cands = search_online_subtitles(
                    vp,
                    title=title,
                    original_title=str(m.get("original_title") or ""),
                    year=str(m.get("year") or ""),
                    imdb_id=str(m.get("imdb_id") or ""),
                    category=str(m.get("category") or "movie"),
                    season=ep.get("season"),
                    episode=ep.get("episode"),
                    proxy=cfg.http_proxy or "",
                )
                zh_pool = [c for c in cands if c.get("lang") == "zh"] or cands[:1]
                ok = False
                for cand in zh_pool[:3]:
                    try:
                        download_and_save_subtitle(
                            cand["url"],
                            video_path=vp,
                            lang=str(cand.get("lang") or "zh"),
                            ext_hint=str(cand.get("ext") or ".srt"),
                            source=str(cand.get("source") or "batch"),
                            proxy=cfg.http_proxy or "",
                        )
                        ok = True
                        break
                    except Exception as exc:
                        logger.debug("backfill subtitle candidate failed for %s: %s", title, exc)
                if ok:
                    matched += 1
                else:
                    failed += 1
            logger.info("subtitle backfill finished total=%d matched=%d failed=%d", total, matched, failed)
            return {"total": total, "matched": matched, "failed": failed}

        task = task_mgr.submit(
            "backfill_subtitles",
            f"批量补齐外语片中文字幕（{len(candidates_movies)} 部）",
            _worker,
        )
        return {"queued": True, "target_count": len(candidates_movies), "task": task}

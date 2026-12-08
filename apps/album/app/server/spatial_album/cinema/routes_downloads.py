"""Cinema downloads, multi-source races, and completion sync routes."""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any, Callable

from fastapi import FastAPI, HTTPException

from spatial_album.cinema.schemas import (
    DownloadRaceCreateReq,
    MovieDownloadTrackReq,
    RaceApplyReplacementReq,
    RaceKeepWinnerReq,
    RaceSwitchSourceReq,
    resolve_movie_folder_and_video,
)
from spatial_album.scraper_and_subs import ScraperConfig, apply_candidate_to_folder

logger = logging.getLogger("spatial_album.cinema.downloads")


def register_cinema_download_routes(
    app: FastAPI,
    *,
    store: Any,
    movie_store: Any,
    hide_jav: Callable[[], bool],
    get_visible_movie: Callable[[int], dict[str, Any]],
    search_network_candidates_fn: Callable[..., list[dict[str, Any]]],
) -> None:
    """Register `/api/v1/movies/downloads*` and race monitor endpoints."""

    def _hub_base_url() -> str:
        cfg = store.get_settings()
        raw = str(cfg.get("media_hub_url") or os.environ.get("SPATIAL_MEDIA_HUB_URL", "")).strip()
        if raw.rstrip("/").lower() in ("http://127.0.0.1:8090", "http://localhost:8090"):
            return ""
        return raw

    @app.get("/api/v1/movies/downloads")
    def get_movie_downloads() -> dict[str, Any]:
        return {"items": movie_store.list_movie_downloads(exclude_jav=hide_jav(), hub_base_url=_hub_base_url())}

    @app.post("/api/v1/movies/downloads")
    def track_movie_download(req: MovieDownloadTrackReq) -> dict[str, Any]:
        if hide_jav() and str(req.category or "").lower() == "jav":
            raise HTTPException(status_code=403, detail="当前已开启隐藏 JAV 内容")
        item = movie_store.upsert_movie_download(req.model_dump())
        return {"ok": True, "item": item}

    @app.delete("/api/v1/movies/downloads")
    def remove_movie_download(dl_id: str = "") -> dict[str, Any]:
        return {"items": movie_store.remove_movie_download(dl_id)}

    @app.get("/api/v1/movies/downloads/races")
    def list_download_races(include_finished: bool = True) -> dict[str, Any]:
        return {
            "items": movie_store.list_download_races(
                exclude_jav=hide_jav(),
                include_finished=include_finished,
                hub_base_url=_hub_base_url(),
            )
        }

    @app.post("/api/v1/movies/downloads/race")
    def start_download_race(req: DownloadRaceCreateReq) -> dict[str, Any]:
        if hide_jav() and str(req.category or "").lower() == "jav":
            raise HTTPException(status_code=403, detail="当前已开启隐藏 JAV 内容")
        if req.target_movie_id is not None:
            get_visible_movie(req.target_movie_id)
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

    if not os.environ.get("PYTEST_CURRENT_TEST") and not getattr(app.state, "_race_monitor_started", False):
        app.state._race_monitor_started = True

        def _race_monitor_loop() -> None:
            while True:
                time.sleep(12.0)
                try:
                    if movie_store.has_active_download_races():
                        movie_store.tick_download_races(hub_base_url=_hub_base_url())
                except Exception as exc:
                    logger.debug("Download race monitor tick error: %s", exc)

        threading.Thread(target=_race_monitor_loop, daemon=True, name="download-race-monitor").start()

    @app.post("/api/v1/movies/downloads/complete-sync")
    def complete_sync_downloads() -> dict[str, Any]:
        """Rescan libraries after download completion, auto-scrape matching new items, and clear done cards."""
        cfg = store.get_settings()
        scraper_cfg = ScraperConfig.from_settings(cfg)
        hub_url = _hub_base_url()
        dls = movie_store.list_movie_downloads(exclude_jav=hide_jav(), hub_base_url=hub_url)
        completed = [d for d in dls if d.get("status") == "completed"]
        scan_res = movie_store.rescan()
        auto_scraped: list[str] = []

        if completed:
            unscraped = movie_store.list_movies(scrape_status="unscraped", exclude_jav=hide_jav(), limit=60).get("movies", [])
            for dl in completed:
                dl_title = str(dl.get("title") or "").strip().lower()
                dl_orig = str(dl.get("original_title") or "").strip().lower()
                for m in unscraped:
                    mt = str(m.get("title") or "").lower()
                    fp = str(m.get("folder_path") or "").lower()
                    if (dl_title and (dl_title[:6] in mt or dl_title[:6] in fp)) or (dl_orig and (dl_orig[:6] in mt or dl_orig[:6] in fp)):
                        try:
                            cands = search_network_candidates_fn(
                                dl.get("title") or m.get("title") or "",
                                year=str(dl.get("year") or ""),
                                source="auto",
                                media_hint=str(m.get("category") or ""),
                                episode_count=int(m.get("episode_count") or 1),
                                config=scraper_cfg,
                            )
                            if cands:
                                folder, vp, is_root = resolve_movie_folder_and_video(movie_store, m["movie_id"], 0)
                                meta = apply_candidate_to_folder(folder, vp, cands[0], is_root_file=is_root, config=scraper_cfg)
                                movie_store.update_movie_metadata(m["movie_id"], meta)
                                auto_scraped.append(str(meta.get("title") or m["title"]))
                        except Exception as exc:
                            logger.debug("Auto-scrape after download failed for %s: %s", m.get("title"), exc)
                        break
                movie_store.remove_movie_download(str(dl.get("id") or ""))
        return {
            "ok": True,
            "rescan": scan_res,
            "completed_cleared": len(completed),
            "auto_scraped": auto_scraped,
        }

"""Disk-backed HLS cache routes: status trigger + playlist/fragment serving.

Registered from :func:`register_cinema_media_routes`; kept in its own module so
the media route file stays under the repo's file-size gate. The cache itself
lives in ``packages/media_asset/hls_cache.py`` (framework-agnostic).
"""

from __future__ import annotations

from pathlib import Path
import logging
import re
import threading
import time
from typing import Any, Callable

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response

from media_asset import (
    STATE_READY,
    ensure_hls_cache,
    prune_hls_cache,
)
from media_asset.hls_cache import PLAYLIST_FILENAME, SEGMENT_PREFIX, SEGMENT_SUFFIX
from spatial_album.platform.http_utils import stream_file_with_range

logger = logging.getLogger("spatial_album.cinema.routes_hls")

_SEG_NAME_RE = re.compile(rf"^{re.escape(SEGMENT_PREFIX)}\d+{re.escape(SEGMENT_SUFFIX)}$")
_KEY_RE = re.compile(r"^[0-9a-f]{40}$")
_prune_lock = threading.Lock()
_last_prune = [0.0]


def register_hls_routes(
    app: FastAPI,
    *,
    store: Any,
    movie_store: Any,
    get_visible_movie: Callable[[int], dict[str, Any]],
) -> None:
    """Attach HLS status + artifact endpoints (playlist and .ts fragments)."""

    def _maybe_prune_hls() -> None:
        """Best-effort LRU prune, at most once per 5 minutes, never blocks the request."""
        now = time.time()
        if now - _last_prune[0] < 300:
            return
        with _prune_lock:
            if now - _last_prune[0] < 300:
                return
            _last_prune[0] = now
            try:
                raw_max = movie_store.get_meta("hls_cache_max_bytes")
                max_bytes = int(raw_max) if raw_max else 8 * 1024**3
            except Exception:
                max_bytes = 8 * 1024**3
            try:
                result = prune_hls_cache(store.live_cache_dir, max_bytes=max_bytes)
                if result.get("deleted"):
                    logger.info("HLS cache pruned: %s", result)
            except Exception as exc:
                logger.debug("HLS cache prune skipped: %s", exc)

    def _hls_cache_dir(key: str) -> Path:
        if not _KEY_RE.match(key or ""):
            raise HTTPException(status_code=400, detail="Invalid HLS cache key")
        return store.live_cache_dir / "hls" / key

    @app.get("/api/v1/movies/{movie_id}/hls/status")
    def hls_status(
        movie_id: int,
        index: int = Query(default=0, ge=0),
        audio: int = Query(default=0, ge=0),
        profile: str = Query(default="passthrough", pattern="^(passthrough|transcode)$"),
        force: bool = Query(default=False),
    ) -> dict[str, Any]:
        """Ensure an HLS cache exists for this episode; poll until state==ready.

        The frontend calls this once when it decides a video needs remux/transcode;
        while state==building it can keep the legacy live-remux stream playing,
        then switch to the manifest (no re-connect on seek) once ready.
        """
        m = get_visible_movie(movie_id)
        videos = m.get("videos") or []
        if index >= len(videos):
            raise HTTPException(status_code=404, detail="分集不存在")
        src = Path(videos[index]["path"])
        src_vcodec = ""
        if profile == "passthrough":
            try:
                mi = movie_store.get_movie_mediainfo(movie_id, episode_index=index)
                src_vcodec = str(((mi or {}).get("video") or {}).get("codec") or "")
            except Exception:
                src_vcodec = ""
        _maybe_prune_hls()
        try:
            out_dir, status = ensure_hls_cache(
                src,
                store.live_cache_dir,
                audio_index=audio,
                profile=profile,
                source_vcodec=src_vcodec,
                force=force,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        key = out_dir.name
        base = f"/api/v1/movies/{movie_id}/hls/{key}"
        return {
            "key": key,
            "state": status.get("state"),
            "error": status.get("error"),
            "elapsed_sec": status.get("elapsed_sec"),
            "hwaccel": status.get("hwaccel"),
            "playlist_url": f"{base}/{PLAYLIST_FILENAME}",
            "ready": status.get("state") == STATE_READY,
        }

    @app.get("/api/v1/movies/{movie_id}/hls/{key}/{name}")
    def hls_artifact(movie_id: int, key: str, name: str, request: Request) -> Response:
        """Serve a cached playlist or .ts fragment with Range + long-lived cache headers."""
        get_visible_movie(movie_id)
        out_dir = _hls_cache_dir(key)
        if name == PLAYLIST_FILENAME:
            p = out_dir / PLAYLIST_FILENAME
            if not p.is_file():
                raise HTTPException(status_code=404, detail="HLS 清单尚未生成")
            # Playlist changes while building (fragments append); never cache it.
            return FileResponse(
                p,
                media_type="application/vnd.apple.mpegurl",
                headers={"Cache-Control": "no-cache", "Access-Control-Allow-Origin": "*"},
            )
        if not _SEG_NAME_RE.match(name):
            raise HTTPException(status_code=400, detail="Invalid HLS fragment name")
        p = out_dir / name
        if not p.is_file():
            raise HTTPException(status_code=404, detail="HLS 分片不存在")
        return stream_file_with_range(p, "video/mp2t", request)

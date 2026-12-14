"""Pydantic request schemas and shared route helpers for the cinema domain."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import HTTPException
from pydantic import BaseModel, Field


class MovieLibCreateReq(BaseModel):
    label: str
    root_path: str
    category: str = "movie"


class WatchProgressReq(BaseModel):
    video_path: str = ""
    position_sec: float = 0.0
    duration_sec: float = 0.0
    completed: bool | None = None


class ClientScrapeAssets(BaseModel):
    poster_b64: str = ""
    fanart_b64: str = ""
    season_posters_b64: dict[str, str] = Field(default_factory=dict)
    fallback_server_download: bool = False


class MovieScrapeReq(BaseModel):
    mode: str = "auto"
    query: str = ""
    year: str = ""
    source: str = "auto"
    candidate: dict[str, Any] | None = None
    skip_enrich: bool = False
    client_assets: ClientScrapeAssets | None = None


class MovieArtworkReq(BaseModel):
    poster_url: str = ""
    fanart_url: str = ""
    client_assets: ClientScrapeAssets | None = None
    fallback_video_frame: bool = False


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


def resolve_movie_folder_and_video(movie_store: Any, movie_id: int, episode_index: int = 0) -> tuple[Path, Path, bool]:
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

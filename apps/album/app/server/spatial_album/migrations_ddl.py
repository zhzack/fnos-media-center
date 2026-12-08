"""相册服务 `album_app.db` 各域 DDL 常量定义。

从 `migrations.py` 拆分出来以控制单文件体积，所有表仍必须在
`migrations.DOMAIN_TABLES` 中登记归属。
"""

from __future__ import annotations

CORE_DDL = """
CREATE TABLE IF NOT EXISTS schema_version (
    domain TEXT PRIMARY KEY,
    version INTEGER NOT NULL,
    applied_at TEXT NOT NULL
);
"""

ALBUM_DDL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS libraries (
    library_id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    root_path TEXT UNIQUE NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS albums (
    album_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'user',
    external_id INTEGER,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS photos (
    photo_id INTEGER PRIMARY KEY AUTOINCREMENT,
    library_id TEXT NOT NULL,
    file_path TEXT UNIQUE NOT NULL,
    file_dir TEXT NOT NULL,
    file_name TEXT NOT NULL,
    stem TEXT NOT NULL,
    ext TEXT NOT NULL,
    media_kind TEXT NOT NULL,
    has_paired_primary INTEGER NOT NULL DEFAULT 0,
    paired_raw_count INTEGER NOT NULL DEFAULT 0,
    has_live_photo INTEGER NOT NULL DEFAULT 0,
    file_size INTEGER NOT NULL DEFAULT 0,
    mtime_ns INTEGER NOT NULL DEFAULT 0,
    width INTEGER,
    height INTEGER,
    date_time TEXT NOT NULL DEFAULT '',
    year_month TEXT NOT NULL DEFAULT 'unknown',
    photo_day TEXT NOT NULL DEFAULT 'unknown',
    sort_key TEXT NOT NULL DEFAULT '0000-00-00T00:00:00',
    camera_model TEXT NOT NULL DEFAULT '',
    focal_length TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    starred INTEGER NOT NULL DEFAULT 0,
    trashed INTEGER NOT NULL DEFAULT 0,
    trash_path TEXT,
    trash_reason TEXT NOT NULL DEFAULT '',
    trashed_at TEXT,
    content_hash TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS album_photos (
    album_id INTEGER NOT NULL,
    photo_id INTEGER NOT NULL,
    added_at TEXT NOT NULL,
    PRIMARY KEY (album_id, photo_id),
    FOREIGN KEY (album_id) REFERENCES albums(album_id) ON DELETE CASCADE,
    FOREIGN KEY (photo_id) REFERENCES photos(photo_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS artifacts (
    artifact_id TEXT PRIMARY KEY,
    source_photo_id INTEGER,
    parent_artifact_id TEXT,
    job_id TEXT,
    artifact_kind TEXT NOT NULL,
    method TEXT NOT NULL,
    title TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    metrics_json TEXT NOT NULL DEFAULT '{}',
    script_json TEXT NOT NULL DEFAULT '{}',
    files_json TEXT NOT NULL DEFAULT '[]',
    storage_dir TEXT NOT NULL,
    thumb_rel_path TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (source_photo_id) REFERENCES photos(photo_id) ON DELETE SET NULL
);
CREATE TABLE IF NOT EXISTS ro_pending_deletes (
    file_path TEXT PRIMARY KEY,
    file_name TEXT NOT NULL DEFAULT '',
    media_kind TEXT NOT NULL DEFAULT 'image',
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mounts (
    mount_id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    mount_type TEXT NOT NULL,
    remote_target TEXT NOT NULL,
    mount_point TEXT NOT NULL,
    username TEXT NOT NULL DEFAULT '',
    password TEXT NOT NULL DEFAULT '',
    options TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'unmounted',
    error_msg TEXT NOT NULL DEFAULT '',
    auto_mount INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alb_photos_active ON photos(trashed, has_paired_primary, sort_key DESC, photo_id DESC);
CREATE INDEX IF NOT EXISTS idx_alb_photos_ym ON photos(trashed, has_paired_primary, year_month, sort_key DESC);
CREATE INDEX IF NOT EXISTS idx_alb_photos_pair ON photos(file_dir, stem, trashed);
CREATE INDEX IF NOT EXISTS idx_alb_ap_album ON album_photos(album_id);
CREATE INDEX IF NOT EXISTS idx_alb_art_source ON artifacts(source_photo_id, created_at DESC);
"""

MOVIES_DDL = """
CREATE TABLE IF NOT EXISTS movie_libraries (
    library_id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    root_path TEXT UNIQUE NOT NULL,
    category TEXT NOT NULL DEFAULT 'movie',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS movies (
    movie_id INTEGER PRIMARY KEY AUTOINCREMENT,
    library_id TEXT NOT NULL,
    folder_path TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    original_title TEXT NOT NULL DEFAULT '',
    year TEXT NOT NULL DEFAULT '',
    rating REAL NOT NULL DEFAULT 0,
    runtime_min INTEGER NOT NULL DEFAULT 0,
    plot TEXT NOT NULL DEFAULT '',
    genres_json TEXT NOT NULL DEFAULT '[]',
    director TEXT NOT NULL DEFAULT '',
    actors_json TEXT NOT NULL DEFAULT '[]',
    poster_path TEXT NOT NULL DEFAULT '',
    fanart_path TEXT NOT NULL DEFAULT '',
    nfo_path TEXT NOT NULL DEFAULT '',
    video_files_json TEXT NOT NULL DEFAULT '[]',
    primary_video_path TEXT NOT NULL DEFAULT '',
    file_size INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    category_override TEXT NOT NULL DEFAULT '',
    liked INTEGER NOT NULL DEFAULT 0,
    user_rating REAL NOT NULL DEFAULT 0,
    country TEXT NOT NULL DEFAULT '',
    resolution_tier TEXT NOT NULL DEFAULT '',
    dynamic_range TEXT NOT NULL DEFAULT '',
    audio_spec TEXT NOT NULL DEFAULT '',
    seasons_json TEXT NOT NULL DEFAULT '[]',
    collection_name TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (library_id) REFERENCES movie_libraries(library_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS watch_history (
    movie_id INTEGER PRIMARY KEY,
    video_path TEXT NOT NULL,
    position_sec REAL NOT NULL DEFAULT 0,
    duration_sec REAL NOT NULL DEFAULT 0,
    completed INTEGER NOT NULL DEFAULT 0,
    last_watched_at TEXT NOT NULL,
    FOREIGN KEY (movie_id) REFERENCES movies(movie_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS playlist_items (
    item_id TEXT PRIMARY KEY,
    media_kind TEXT NOT NULL,
    media_id INTEGER NOT NULL,
    episode_index INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    subtitle TEXT NOT NULL DEFAULT '',
    video_path TEXT NOT NULL DEFAULT '',
    thumb_url TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS scrape_cache (
    cache_kind TEXT NOT NULL,
    cache_key TEXT NOT NULL,
    query_norm TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'auto',
    payload_json TEXT NOT NULL,
    hit_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (cache_kind, cache_key)
);
CREATE TABLE IF NOT EXISTS scrape_history (
    history_id INTEGER PRIMARY KEY AUTOINCREMENT,
    movie_id INTEGER,
    folder_path TEXT NOT NULL DEFAULT '',
    query TEXT NOT NULL,
    year TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'auto',
    action TEXT NOT NULL DEFAULT 'search',
    matched_title TEXT NOT NULL DEFAULT '',
    matched_source TEXT NOT NULL DEFAULT '',
    matched_source_id TEXT NOT NULL DEFAULT '',
    candidate_count INTEGER NOT NULL DEFAULT 0,
    candidates_json TEXT NOT NULL DEFAULT '[]',
    is_jav INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS download_races (
    race_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    original_title TEXT NOT NULL DEFAULT '',
    poster_url TEXT NOT NULL DEFAULT '',
    year TEXT NOT NULL DEFAULT '',
    media_type TEXT NOT NULL DEFAULT 'movie',
    category TEXT NOT NULL DEFAULT 'movie',
    target_movie_id INTEGER,
    replace_mode TEXT NOT NULL DEFAULT 'none',
    concurrency INTEGER NOT NULL DEFAULT 2,
    min_speed_kbps REAL NOT NULL DEFAULT 150.0,
    stall_timeout_sec INTEGER NOT NULL DEFAULT 90,
    auto_cancel_others INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL DEFAULT 'racing',
    winner_gid TEXT NOT NULL DEFAULT '',
    winner_path TEXT NOT NULL DEFAULT '',
    backup_dir TEXT NOT NULL DEFAULT '',
    candidates_json TEXT NOT NULL DEFAULT '[]',
    active_tasks_json TEXT NOT NULL DEFAULT '[]',
    logs_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bangumi_feeds (
    feed_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    url TEXT UNIQUE NOT NULL,
    feed_type TEXT NOT NULL DEFAULT 'mikan',
    enabled INTEGER NOT NULL DEFAULT 1,
    aggregate INTEGER NOT NULL DEFAULT 1,
    last_checked_at TEXT NOT NULL DEFAULT '',
    last_status TEXT NOT NULL DEFAULT '',
    last_error TEXT NOT NULL DEFAULT '',
    item_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bangumi_rules (
    rule_id TEXT PRIMARY KEY,
    feed_id TEXT NOT NULL DEFAULT '',
    official_title TEXT NOT NULL,
    raw_title TEXT NOT NULL,
    season INTEGER NOT NULL DEFAULT 1,
    season_raw TEXT NOT NULL DEFAULT '',
    group_name TEXT NOT NULL DEFAULT '',
    subtitle_lang TEXT NOT NULL DEFAULT '',
    resolution TEXT NOT NULL DEFAULT '1080p',
    include_regex TEXT NOT NULL DEFAULT '',
    exclude_regex TEXT NOT NULL DEFAULT '',
    ep_offset INTEGER NOT NULL DEFAULT 0,
    downloader TEXT NOT NULL DEFAULT 'aria2',
    save_root TEXT NOT NULL DEFAULT '',
    rename_mode TEXT NOT NULL DEFAULT 'move',
    poster_url TEXT NOT NULL DEFAULT '',
    backdrop_url TEXT NOT NULL DEFAULT '',
    bangumi_id TEXT NOT NULL DEFAULT '',
    tmdb_id TEXT NOT NULL DEFAULT '',
    air_weekday INTEGER NOT NULL DEFAULT 0,
    total_episodes INTEGER NOT NULL DEFAULT 0,
    downloaded_episodes INTEGER NOT NULL DEFAULT 0,
    latest_episode INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    auto_scrape INTEGER NOT NULL DEFAULT 1,
    filter_tags_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bangumi_items (
    item_id TEXT PRIMARY KEY,
    rule_id TEXT NOT NULL DEFAULT '',
    feed_id TEXT NOT NULL DEFAULT '',
    raw_title TEXT NOT NULL,
    torrent_url TEXT NOT NULL DEFAULT '',
    magnet TEXT NOT NULL DEFAULT '',
    info_hash TEXT NOT NULL DEFAULT '',
    group_name TEXT NOT NULL DEFAULT '',
    season INTEGER NOT NULL DEFAULT 1,
    episode INTEGER,
    version INTEGER NOT NULL DEFAULT 1,
    resolution TEXT NOT NULL DEFAULT '',
    subtitle_lang TEXT NOT NULL DEFAULT '',
    file_size TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    downloader TEXT NOT NULL DEFAULT 'aria2',
    gid TEXT NOT NULL DEFAULT '',
    staging_dir TEXT NOT NULL DEFAULT '',
    target_path TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'discovered',
    error_msg TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cinema_search_history (
    entry_id TEXT PRIMARY KEY,
    search_type TEXT NOT NULL DEFAULT 'movie',
    query TEXT NOT NULL,
    query_key TEXT UNIQUE NOT NULL,
    result_count INTEGER NOT NULL DEFAULT 0,
    meta_json TEXT NOT NULL DEFAULT '{}',
    results_json TEXT NOT NULL DEFAULT '[]',
    searched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cinema_watchlist (
    item_id TEXT PRIMARY KEY,
    tmdb_id INTEGER NOT NULL DEFAULT 0,
    media_type TEXT NOT NULL DEFAULT 'movie',
    title TEXT NOT NULL,
    original_title TEXT NOT NULL DEFAULT '',
    year TEXT NOT NULL DEFAULT '',
    rating REAL NOT NULL DEFAULT 0,
    poster_url TEXT NOT NULL DEFAULT '',
    overview TEXT NOT NULL DEFAULT '',
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS cinema_actor_cache (
    actor_name TEXT PRIMARY KEY,
    payload_json TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_movies_lib ON movies(library_id, title);
CREATE INDEX IF NOT EXISTS idx_movies_year ON movies(year DESC, rating DESC);
CREATE INDEX IF NOT EXISTS idx_watch_recent ON watch_history(last_watched_at DESC);
CREATE INDEX IF NOT EXISTS idx_scrape_cache_updated ON scrape_cache(cache_kind, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_scrape_history_movie ON scrape_history(movie_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_scrape_history_recent ON scrape_history(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_download_races_status ON download_races(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_bg_rules_enabled ON bangumi_rules(enabled, air_weekday, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_bg_items_rule_ep ON bangumi_items(rule_id, season, episode, version DESC);
CREATE INDEX IF NOT EXISTS idx_bg_items_status ON bangumi_items(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_cinema_search_recent ON cinema_search_history(searched_at DESC);
CREATE INDEX IF NOT EXISTS idx_cinema_watchlist_recent ON cinema_watchlist(added_at DESC);
"""

NODES_DDL = """
CREATE TABLE IF NOT EXISTS compute_nodes (
    node_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    host TEXT NOT NULL,
    ssh_port INTEGER NOT NULL DEFAULT 22,
    username TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT 'linux-cuda',
    work_dir TEXT NOT NULL DEFAULT '~/spatial-3d-lab',
    status TEXT NOT NULL DEFAULT 'pending',
    capabilities_json TEXT NOT NULL DEFAULT '{}',
    last_seen_at TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS node_tokens (
    token TEXT PRIMARY KEY,
    node_name TEXT NOT NULL,
    platform TEXT NOT NULL DEFAULT 'auto',
    work_dir TEXT NOT NULL DEFAULT '~/spatial-3d-lab',
    created_at TEXT NOT NULL,
    used_at TEXT NOT NULL DEFAULT ''
);
"""

TASKS_DDL = """
CREATE TABLE IF NOT EXISTS app_tasks (
    task_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'running',
    progress_pct REAL NOT NULL DEFAULT 0,
    current_step TEXT NOT NULL DEFAULT '',
    processed INTEGER NOT NULL DEFAULT 0,
    total INTEGER NOT NULL DEFAULT 0,
    result_json TEXT NOT NULL DEFAULT '{}',
    logs_json TEXT NOT NULL DEFAULT '[]',
    error_msg TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    finished_at TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT '',
    error_code TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 1,
    max_attempts INTEGER NOT NULL DEFAULT 1,
    idempotency_key TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tasks_created ON app_tasks(created_at DESC);
"""

DDL: dict[str, str] = {
    "core": CORE_DDL,
    "album": ALBUM_DDL,
    "movies": MOVIES_DDL,
    "nodes": NODES_DDL,
    "tasks": TASKS_DDL,
}

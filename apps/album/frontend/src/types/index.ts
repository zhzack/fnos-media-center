export interface Photo {
  photo_id: number;
  library_id: string;
  file_name: string;
  file_path: string;
  file_dir: string;
  stem?: string;
  ext?: string;
  media_kind: string;
  has_paired_primary: boolean;
  paired_raw_count: number;
  has_live_photo: boolean;
  live_video_url?: string | null;
  duration_sec?: number;
  video_url?: string | null;
  file_size: number;
  width?: number | null;
  height?: number | null;
  date_time?: string;
  year_month?: string;
  photo_day?: string;
  date_label?: string;
  camera_make?: string;
  camera_model?: string;
  lens_model?: string;
  f_number?: string;
  exposure_time?: string;
  iso?: string;
  focal_length?: string;
  country_code?: string;
  city?: string;
  geo_text?: string;
  latitude?: string;
  longitude?: string;
  starred: boolean;
  trashed: boolean;
  trash_reason?: string;
  artifact_count?: number;
  thumb_url: string;
  view_url: string;
  original_url: string;
  content_hash?: string;
  copy_tag?: string;
  is_suggested_keep?: boolean;
}

export interface Album {
  album_id: string | number;
  name: string;
  description: string;
  source: string;
  photo_count: number;
}

export interface Stats {
  active_photos: number;
  video_count?: number;
  total_raw: number;
  paired_raw_hidden: number;
  live_photo_count: number;
  trashed_photos: number;
  model_3d_count: number;
  video_export_count: number;
}

export interface TimelineMonth {
  year_month: string;
  label: string;
  count: number;
}

export interface TimelineYear {
  year: string;
  label: string;
  count: number;
}

export interface TimelineData {
  total_photos: number;
  years: TimelineYear[];
  months: TimelineMonth[];
}

export interface LocationItem {
  city: string;
  count: number;
  country_code?: string;
  sample_geo?: string;
  lat?: number | null;
  lon?: number | null;
}

export interface CameraFacet {
  model: string;
  count: number;
}

export interface FocalFacet {
  focal_length: string;
  count: number;
}

export interface OnThisDayData {
  month_day: string;
  label: string;
  is_nearby: boolean;
  years: string[];
  total: number;
  photos: Photo[];
}

export interface DuplicateGroup {
  group_id: string;
  kind: 'exact' | 'name_copy' | 'both';
  match_reason: string;
  base_stem: string;
  total_size: number;
  reclaimable_size: number;
  count: number;
  photos: Photo[];
}

export interface DuplicateSummary {
  exact_group_count: number;
  exact_duplicate_files: number;
  exact_reclaimable_bytes: number;
  name_copy_group_count: number;
  name_copy_duplicate_files: number;
  name_copy_reclaimable_bytes: number;
  total_group_count: number;
  total_duplicate_files: number;
  total_reclaimable_photos: number;
  total_reclaimable_bytes: number;
  unhashed_collision_count: number;
}

export interface ArtifactFile {
  filename: string;
  size_bytes: number;
  rel_path: string;
  url: string;
}

export interface Artifact {
  artifact_id: string;
  source_photo_id?: number | null;
  artifact_kind: string;
  method: string;
  title: string;
  notes: string;
  created_at: string;
  storage_dir: string;
  thumb_url?: string | null;
  files: ArtifactFile[];
}

export interface DiskItem {
  device: string;
  mount_point: string;
  fs_type: string;
  label: string;
  total_bytes: number;
  used_bytes: number;
  free_bytes: number;
  percent_used: number;
  writable: boolean;
}

export interface FolderItem {
  name: string;
  path: string;
  is_dir: boolean;
  has_children: boolean;
  writable: boolean;
  is_disk_root: boolean;
}

export interface MountItem {
  mount_id: string;
  label: string;
  mount_type: 'smb' | 'nfs' | 'local_bind';
  remote_target: string;
  mount_point: string;
  username: string;
  password?: string;
  options: string;
  status: 'mounted' | 'unmounted' | 'error';
  error_msg: string;
  auto_mount: boolean;
  is_mounted: boolean;
  disk_usage?: {
    total_bytes: number;
    used_bytes: number;
    free_bytes: number;
    percent_used: number;
  };
  created_at: string;
}

export interface LibraryItem {
  library_id: string;
  label: string;
  root_path: string;
  source_kind?: 'album' | 'phone' | 'camera' | string;
  enabled: boolean;
  exists: boolean;
  writable: boolean;
  mount_note: string;
}

export interface ToastItem {
  id: number;
  message: string;
  kind: 'info' | 'warn' | 'error' | 'ok';
  undoAction?: () => Promise<void>;
  durationMs?: number;
}

export interface MovieLibrary {
  library_id: string;
  label: string;
  root_path: string;
  category: string;
  exists: boolean;
  movie_count: number;
}

export interface MovieVideoFile {
  name: string;
  path: string;
  size: number;
  season?: number;
  episode?: number | null;
  online_url?: string;
  torr_file_id?: number;
  suggested_transcode?: boolean;
}

export interface MovieSeasonInfo {
  season: number;
  title: string;
  episode_count: number;
  year: string;
  poster_url: string;
}

export interface MovieEpisodeProgress {
  position_sec: number;
  duration_sec: number;
  percent: number;
  completed: boolean;
  updated_at?: string;
}

export interface EpisodeMetaItem {
  season: number;
  episode: number;
  name: string;
  overview: string;
  air_date: string;
  runtime: number;
  rating: number;
  still_url: string;
}

export interface WatchlistItem {
  id: string;
  tmdb_id: number;
  media_type: 'movie' | 'tv' | string;
  title: string;
  original_title: string;
  year: string;
  rating: number;
  poster_url: string;
  overview: string;
  added_at?: string;
}

export interface DiscoverItem {
  tmdb_id: number;
  media_type: 'movie' | 'tv';
  title: string;
  original_title: string;
  year: string;
  rating: number;
  vote_count?: number;
  overview: string;
  poster_url: string;
  fanart_url?: string;
  in_library: boolean;
  local_movie_id?: number | null;
  in_watchlist?: boolean;
}

export interface CollectionMissingResult {
  collection_name: string;
  overview?: string;
  backdrop_url?: string;
  total_parts: number;
  owned_count: number;
  owned: DiscoverItem[];
  missing: DiscoverItem[];
}

export interface OnlineMediaMeta {
  mediaType: 'anime' | 'movie' | 'tv';
  mediaKey?: string;
  bangumiId?: string;
  tmdbId?: number;
  subscribed?: boolean;
  airDate?: string;
  airWeekday?: number;
  rank?: number;
  bgmUrl?: string;
  infobox?: Array<{ key: string; value: string }>;
  saveDir?: string;
  inLibrary?: boolean;
  localMovieId?: number | null;
  resumeHint?: {
    engine?: 'kazumi' | 'torrent';
    ruleName?: string;
    sourceUrl?: string;
    roadIdx?: number;
    magnet?: string;
    torrentUrl?: string;
    infoHash?: string;
    torrFileId?: number;
    episodeIndex?: number;
    episodeNumber?: number;
    positionSec?: number;
    durationSec?: number;
  };
}

export interface MovieItem {
  movie_id: number;
  source_mode?: 'local' | 'online';
  online_meta?: OnlineMediaMeta;
  library_id: string;
  category?: string;
  folder_path: string;
  title: string;
  original_title: string;
  year: string;
  rating: number;
  runtime_min: number;
  plot: string;
  genres: string[];
  country?: string;
  collection_name?: string;
  collections?: string[];
  resolution_tier?: string;
  dynamic_range?: string;
  audio_spec?: string;
  seasons?: MovieSeasonInfo[];
  season_count?: number;
  director: string;
  actors: string[];
  imdb_id?: string;
  tmdb_id?: string;
  has_nfo: boolean;
  poster_url: string;
  fanart_url: string;
  videos: MovieVideoFile[];
  episode_count: number;
  episode_progress?: Record<string, MovieEpisodeProgress>;
  skip_intro_sec?: number;
  merged_count?: number;
  file_size: number;
  liked?: boolean;
  user_rating?: number;
  watched?: boolean;
  watch: {
    video_path: string;
    position_sec: number;
    duration_sec: number;
    percent: number;
    completed: boolean;
    last_watched_at: string;
  };
}

export interface SubtitleTrack {
  label: string;
  name?: string;
  path: string;
  ext: string;
  embedded?: boolean;
}

export interface SubtitleMeta {
  status: 'external_text' | 'embedded_text' | 'embedded_bitmap_only' | 'likely_hardsub' | 'missing';
  bitmap_count: number;
  bitmap_zh_count: number;
  audio_langs: string[];
  is_chinese_audio: boolean;
  hardsub_hint: boolean;
  should_auto_fetch: boolean;
  default_query: string;
  reason: string;
}

export interface OnlineSubtitleCandidate {
  source: string;
  source_label: string;
  hash_match: boolean;
  name: string;
  ext: string;
  lang: string;
  lang_label: string;
  url: string;
  score: number;
}

export interface ActorRemoteWork {
  tmdb_id: number;
  media_type: 'movie' | 'tv';
  title: string;
  original_title: string;
  year: string;
  rating: number;
  vote_count?: number;
  popularity?: number;
  poster_url: string;
  roles?: string[];
  character?: string;
  overview: string;
  in_library: boolean;
  local_movie_id?: number | null;
}

export interface MovieDownloadItem {
  id: string;
  title: string;
  original_title?: string;
  poster_url?: string;
  year?: string;
  media_type?: string;
  category?: string;
  library_id?: string;
  gid?: string;
  info_hash?: string;
  save_dir?: string;
  client?: 'aria2' | 'qb' | string;
  status: 'downloading' | 'paused' | 'completed' | 'error' | string;
  progress: number;
  speed_str?: string;
  size_done?: string;
  size_total?: string;
  started_at?: string;
  updated_at?: string;
}

export interface SearchHistoryEntry {
  id: string;
  query: string;
  search_type: string;
  result_count: number;
  meta?: any;
  results: any[];
  searched_at: string;
}

export interface ActorProfile {
  name: string;
  person_id?: number | null;
  original_name: string;
  biography: string;
  birthday: string;
  place_of_birth: string;
  has_avatar: boolean;
  avatar_url: string;
  total_works: number;
  avg_rating: number;
  genres: string[];
  acted_movies: MovieItem[];
  directed_movies: MovieItem[];
  remote_works?: ActorRemoteWork[];
}

export interface MovieMediaInfo {
  movie_id: number;
  episode_index: number;
  exists: boolean;
  path: string;
  file_name: string;
  container: string;
  file_size: number;
  modified_at: string;
  duration_sec: number;
  bitrate_kbps: number;
  width: number;
  height: number;
  resolution: string;
  video: {
    codec: string;
    profile: string;
    pix_fmt: string;
    dynamic_range: string;
    bit_depth: number;
    width: number;
    height: number;
    resolution: string;
    fps: number;
    bitrate_kbps: number;
  } | null;
  audio: {
    codec: string;
    needs_remux?: boolean;
    channels: number;
    channel_layout: string;
    sample_rate: number;
    bitrate_kbps: number;
    language: string;
    title: string;
  } | null;
  audio_tracks: Array<{
    index?: number;
    stream_index?: number;
    codec: string;
    needs_remux?: boolean;
    channels: number;
    channel_layout: string;
    sample_rate: number;
    bitrate_kbps: number;
    language: string;
    title: string;
  }>;
  subtitle_streams: Array<{
    index?: number;
    stream_index?: number;
    codec: string;
    language: string;
    title: string;
  }>;
}

export interface ClientScrapeAssets {
  poster_b64?: string;
  fanart_b64?: string;
  season_posters_b64?: Record<string, string>;
  fallback_server_download?: boolean;
}

export interface MovieCandidate {
  source: string;
  source_id: string | number;
  media_type: string;
  code?: string;
  title: string;
  original_title: string;
  year: string;
  rating: number;
  runtime_min?: number;
  overview: string;
  poster_url: string;
  fanart_url: string;
  directors?: string[];
  actors?: string[];
  genres?: string[];
  country?: string;
  collection_name?: string;
  tmdb_seasons?: Array<{ season: number; title: string; year: string; poster_url: string }>;
  match_score?: number;
  match_confidence?: 'high' | 'medium' | 'low' | string;
}

export interface ScrapeHistoryItem {
  history_id: number;
  movie_id?: number | null;
  folder_path: string;
  query: string;
  year: string;
  source: string;
  action: string;
  matched_title: string;
  matched_source: string;
  matched_source_id: string;
  candidate_count: number;
  candidates: MovieCandidate[];
  created_at: string;
}

export interface ScrapeCacheStats {
  total_cache_entries: number;
  total_cache_hits: number;
  by_kind: Record<string, { entries: number; hits: number }>;
  history_count: number;
  race_count: number;
  media_cache: { path: string; file_count: number; total_bytes: number };
  replaced_backup: { path: string; file_count: number; total_bytes: number };
}

export interface DownloadRaceTask {
  gid: string;
  candidate_index: number;
  title: string;
  magnet?: string;
  size?: string;
  seeders?: number;
  resolution?: string;
  source?: string;
  save_dir?: string;
  status: string;
  progress: number;
  speed_kbps: number;
  speed_str: string;
  size_done: string;
  size_total: string;
  started_at: string;
  last_fast_at: string;
  completed_path?: string;
  fail_reason?: string;
}

export interface DownloadRaceItem {
  race_id: string;
  title: string;
  original_title: string;
  poster_url: string;
  year: string;
  media_type: string;
  category: string;
  target_movie_id?: number | null;
  replace_mode: 'none' | 'manual' | 'auto' | string;
  concurrency: number;
  min_speed_kbps: number;
  stall_timeout_sec: number;
  auto_cancel_others: boolean;
  status: 'racing' | 'ready_to_replace' | 'completed' | 'replaced' | 'cancelled' | 'failed' | string;
  winner_gid: string;
  winner_path: string;
  backup_dir: string;
  candidates: any[];
  active_tasks: DownloadRaceTask[];
  logs: string[];
  created_at: string;
  updated_at: string;
}

export interface ComputeNode {
  node_id: string;
  name: string;
  host: string;
  ssh_port: number;
  username: string;
  platform: string;
  work_dir: string;
  status: string;
  capabilities: Record<string, any>;
  last_seen_at: string;
}

export interface RemoteJob3D {
  job_id: string;
  node_id: string;
  node_name: string;
  title: string;
  status: string;
  message: string;
  created_at: string;
  artifact_id: string | null;
}

export interface AppSettings {
  http_proxy: string;
  tmdb_api_key: string;
  javinfo_api_key: string;
  media_hub_url: string;
  default_hide_raw: boolean;
  hide_jav: boolean;
  auto_skip_movie_libs: boolean;
  album_exclude_globs: string;
  jav_organize_inplace: boolean;
  client_scrape_enabled?: boolean;
  scraper_sources: string[];
  auto_play_live_photo: boolean;
  video_default_fullscreen: boolean;
  video_auto_play_next: boolean;
  video_default_speed: number;
  video_seek_step_sec: number;
  video_subtitle_font_size: 'sm' | 'md' | 'lg';
  enable_video_shortcuts: boolean;
  player_shortcuts: Record<string, string>;
}

export interface AppTask {
  task_id: string;
  kind: string;
  title: string;
  status: 'running' | 'done' | 'error' | 'cancelled';
  progress_pct: number;
  current_step: string;
  processed: number;
  total: number;
  result: Record<string, any>;
  logs: string[];
  error_msg: string;
  created_at: string;
  updated_at: string;
  finished_at: string;
}

export interface PlaylistItem {
  item_id: string;
  media_kind: 'movie' | 'photo';
  media_id: number;
  episode_index: number;
  title: string;
  subtitle: string;
  video_path: string;
  thumb_url: string;
  created_at: string;
}

export interface BangumiConfig {
  enabled: boolean;
  poll_interval_min: number;
  default_downloader: 'aria2' | 'qb' | string;
  default_save_root: string;
  default_rename_mode: 'move' | 'hardlink' | 'copy' | string;
  default_exclude: string;
  auto_scrape: boolean;
}

export interface BangumiOverview {
  config: BangumiConfig;
  feed_count: number;
  enabled_feed_count: number;
  rule_count: number;
  active_rule_count: number;
  downloading_count: number;
  archived_count: number;
  error_count: number;
  libraries: MovieLibrary[];
}

export interface BangumiFeed {
  feed_id: string;
  name: string;
  url: string;
  feed_type: string;
  enabled: boolean;
  aggregate: boolean;
  last_checked_at: string;
  last_status: string;
  last_error: string;
  item_count: number;
  created_at: string;
}

export interface BangumiRule {
  rule_id: string;
  feed_id: string;
  official_title: string;
  raw_title: string;
  season: number;
  season_raw: string;
  group_name: string;
  subtitle_lang: string;
  resolution: string;
  include_regex: string;
  exclude_regex: string;
  ep_offset: number;
  downloader: 'aria2' | 'qb' | string;
  save_root: string;
  rename_mode: 'move' | 'hardlink' | 'copy' | string;
  poster_url: string;
  backdrop_url: string;
  bangumi_id: string;
  tmdb_id: string;
  air_weekday: number;
  total_episodes: number;
  downloaded_episodes: number;
  latest_episode: number;
  enabled: boolean;
  auto_scrape: boolean;
  filter_tags: string[];
  local_movie_id?: number | null;
  in_library?: boolean;
  created_at: string;
  updated_at: string;
}

export interface BangumiItem {
  item_id: string;
  rule_id: string;
  feed_id: string;
  official_title?: string;
  raw_title: string;
  torrent_url: string;
  magnet: string;
  info_hash: string;
  group_name: string;
  season: number;
  episode: number | null;
  version: number;
  resolution: string;
  subtitle_lang: string;
  file_size: string;
  published_at: string;
  downloader: string;
  gid: string;
  staging_dir: string;
  target_path: string;
  status: 'discovered' | 'queued' | 'downloading' | 'completed' | 'archived' | 'skipped' | 'replaced' | 'error' | string;
  error_msg: string;
  created_at: string;
  updated_at: string;
}

export interface BangumiCalendarShow {
  bangumi_id: string;
  title: string;
  original_title: string;
  air_date: string;
  air_weekday: number;
  rating: number;
  poster_url: string;
  subscribed: boolean;
  rule_id: string;
  in_library: boolean;
  local_movie_id?: number | null;
}

export interface BangumiCalendarDay {
  weekday: number;
  label_cn: string;
  label_en: string;
  items: BangumiCalendarShow[];
}

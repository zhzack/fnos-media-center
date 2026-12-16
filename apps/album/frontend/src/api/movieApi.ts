import type {
  ActorProfile,
  CollectionMissingResult,
  DiscoverItem,
  DownloadRaceItem,
  EpisodeMetaItem,
  MovieDownloadItem,
  MovieLibrary,
  MovieMediaInfo,
  OnlineSubtitleCandidate,
  ScrapeCacheStats,
  ScrapeHistoryItem,
  SearchHistoryEntry,
  SubtitleMeta,
  SubtitleTrack,
  WatchlistItem,
} from '../types';
import { apiRequest, postJson } from './http';

/** Movie wall, scraping, watch history, subtitles, and persistent watch queue. */
export const movieApi = {
  getMovieLibraries: () => apiRequest<{ libraries: any[] }>('/api/v1/movies/libraries'),

  addMovieLibrary: (label: string, root_path: string, category: string = 'movie') =>
    postJson('/api/v1/movies/libraries', { label, root_path, category }),

  deleteMovieLibrary: (libraryId: string) =>
    apiRequest(`/api/v1/movies/libraries/${encodeURIComponent(libraryId)}`, { method: 'DELETE' }),

  updateMovieLibrary: (libraryId: string, payload: { label?: string; root_path?: string; category?: string }) =>
    apiRequest<{ library: MovieLibrary }>(`/api/v1/movies/libraries/${encodeURIComponent(libraryId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  rescanMovies: (libraryId?: string, background: boolean = false) =>
    apiRequest<any>(
      `/api/v1/movies/rescan?${new URLSearchParams({
        ...(libraryId ? { library_id: libraryId } : {}),
        background: String(background),
      })}`,
      { method: 'POST' }
    ),

  getMovies: (params: Record<string, string>) =>
    apiRequest<any>(`/api/v1/movies?${new URLSearchParams(params)}`),

  getMovieFanarts: (movieId: number) =>
    apiRequest<{ items: { index: number; name: string; url: string }[] }>(`/api/v1/movies/${movieId}/fanarts`),

  getMovieMediaInfo: (movieId: number, episodeIndex: number = 0) =>
    apiRequest<{ mediainfo: MovieMediaInfo }>(
      `/api/v1/movies/${movieId}/mediainfo?episode_index=${episodeIndex}`
    ),

  getHlsStatus: (
    movieId: number,
    opts: { index?: number; audio?: number; profile?: 'passthrough' | 'transcode'; force?: boolean } = {}
  ) =>
    apiRequest<{
      key: string;
      state: 'building' | 'ready' | 'failed';
      error?: string | null;
      elapsed_sec?: number | null;
      hwaccel?: 'hardware' | 'software' | 'software-fallback' | null;
      playlist_url: string;
      ready: boolean;
    }>(
      `/api/v1/movies/${movieId}/hls/status?${new URLSearchParams({
        index: String(opts.index ?? 0),
        audio: String(opts.audio ?? 0),
        profile: opts.profile ?? 'passthrough',
        force: String(Boolean(opts.force)),
      })}`
    ),

  getIgnoredMovies: () => apiRequest<{ paths: string[] }>('/api/v1/movies/ignored'),

  restoreIgnoredMovie: (path: string = '') =>
    apiRequest<{ restored?: boolean; cleared?: number; paths: string[] }>(
      `/api/v1/movies/ignored${path ? `?path=${encodeURIComponent(path)}` : ''}`,
      { method: 'DELETE' }
    ),

  saveWatchProgress: (
    movieId: number,
    payload: { video_path: string; position_sec: number; duration_sec: number; completed?: boolean }
  ) => postJson(`/api/v1/movies/${movieId}/progress`, payload),

  getSubtitles: (kind: 'movie' | 'photo', id: number, episodeIndex: number = 0) =>
    apiRequest<{ items: SubtitleTrack[]; meta?: SubtitleMeta }>(
      kind === 'movie'
        ? `/api/v1/movies/${id}/subtitles?episode_index=${episodeIndex}`
        : `/api/v1/photos/${id}/subtitles`
    ),

  searchOnlineSubtitles: (movieId: number, episodeIndex: number = 0, query: string = '') =>
    postJson<{ items: OnlineSubtitleCandidate[]; default_query: string; meta: SubtitleMeta }>(
      `/api/v1/movies/${movieId}/subtitles/search`,
      { episode_index: episodeIndex, query }
    ),

  downloadOnlineSubtitle: (
    movieId: number,
    payload: { episode_index: number; url: string; ext?: string; lang?: string; source?: string }
  ) =>
    postJson<{ ok: boolean; track: SubtitleTrack; items: SubtitleTrack[] }>(
      `/api/v1/movies/${movieId}/subtitles/download`,
      payload
    ),

  autoMatchSubtitle: (movieId: number, episodeIndex: number = 0) =>
    postJson<{
      ok: boolean;
      matched: boolean;
      skipped_reason?: string;
      source_label?: string;
      track?: SubtitleTrack | null;
      items: SubtitleTrack[];
      meta?: SubtitleMeta;
    }>(`/api/v1/movies/${movieId}/subtitles/auto-match`, { episode_index: episodeIndex }),

  backfillSubtitles: (category: string = '', limit: number = 120) =>
    postJson<{ queued: boolean; target_count: number; message?: string; task?: any }>(
      '/api/v1/movies/subtitles/backfill',
      { category, limit }
    ),

  getMovieCandidates: (
    movieId: number,
    query: string = '',
    year: string = '',
    source: string = 'auto',
    refresh: boolean = false
  ) =>
    apiRequest<{ query: string; source: string; items: any[]; from_cache?: boolean }>(
      `/api/v1/movies/${movieId}/candidates?query=${encodeURIComponent(query)}&year=${encodeURIComponent(year)}&source=${encodeURIComponent(source)}&refresh=${refresh}`
    ),

  getScrapeHistory: (params?: { movie_id?: number; query?: string; limit?: number }) => {
    const qs = new URLSearchParams();
    if (params?.movie_id !== undefined) qs.set('movie_id', String(params.movie_id));
    if (params?.query) qs.set('query', params.query);
    if (params?.limit) qs.set('limit', String(params.limit));
    return apiRequest<{ items: ScrapeHistoryItem[] }>(`/api/v1/movies/scrape-history${qs.toString() ? `?${qs}` : ''}`);
  },

  getScrapeCacheStats: () =>
    apiRequest<ScrapeCacheStats>('/api/v1/movies/scrape-cache/stats'),

  clearScrapeCache: (cacheKind: string = '', clearAssets: boolean = false) =>
    apiRequest<{ deleted_rows: number; removed_files: number }>(
      `/api/v1/movies/scrape-cache?cache_kind=${encodeURIComponent(cacheKind)}&clear_assets=${clearAssets}`,
      { method: 'DELETE' }
    ),

  getDownloadRaces: (includeFinished: boolean = true) =>
    apiRequest<{ items: DownloadRaceItem[] }>(`/api/v1/movies/downloads/races?include_finished=${includeFinished}`),

  startDownloadRace: (payload: {
    title: string;
    original_title?: string;
    poster_url?: string;
    year?: string;
    media_type?: string;
    category?: string;
    save_dir?: string;
    target_movie_id?: number | null;
    replace_mode?: 'none' | 'manual' | 'auto';
    concurrency?: number;
    min_speed_kbps?: number;
    stall_timeout_sec?: number;
    auto_cancel_others?: boolean;
    candidates: any[];
  }) => postJson<{ ok: boolean; race: DownloadRaceItem }>('/api/v1/movies/downloads/race', payload),

  keepRaceWinner: (raceId: string, gid: string, cancelOthers: boolean = true) =>
    postJson<{ ok: boolean; race: DownloadRaceItem }>(
      `/api/v1/movies/downloads/races/${encodeURIComponent(raceId)}/keep-winner`,
      { gid, cancel_others: cancelOthers }
    ),

  switchRaceSource: (raceId: string, gid: string) =>
    postJson<{ ok: boolean; race: DownloadRaceItem }>(
      `/api/v1/movies/downloads/races/${encodeURIComponent(raceId)}/switch-source`,
      { gid }
    ),

  applyRaceReplacement: (raceId: string, gid: string = '') =>
    postJson<{ ok: boolean; race: DownloadRaceItem; movie?: any; backup_dir?: string }>(
      `/api/v1/movies/downloads/races/${encodeURIComponent(raceId)}/apply-replacement`,
      { gid }
    ),

  cancelDownloadRace: (raceId: string, deleteTasks: boolean = true) =>
    apiRequest<{ ok: boolean; race_id: string }>(
      `/api/v1/movies/downloads/races/${encodeURIComponent(raceId)}?delete_tasks=${deleteTasks}`,
      { method: 'DELETE' }
    ),

  scrapeMovie: (
    movieId: number,
    payload: {
      mode: 'auto' | 'apply';
      query?: string;
      year?: string;
      source?: string;
      candidate?: any;
      skip_enrich?: boolean;
      client_assets?: {
        poster_b64?: string;
        fanart_b64?: string;
        season_posters_b64?: Record<string, string>;
        fallback_server_download?: boolean;
      };
    }
  ) => postJson<{ ok: boolean; movie: any }>(`/api/v1/movies/${movieId}/scrape`, payload),

  saveMovieArtwork: (
    movieId: number,
    payload: {
      poster_url?: string;
      fanart_url?: string;
      client_assets?: {
        poster_b64?: string;
        fanart_b64?: string;
        fallback_server_download?: boolean;
      };
      fallback_video_frame?: boolean;
    }
  ) =>
    postJson<{ ok: boolean; poster_ok: boolean; fanart_ok: boolean; movie: any }>(
      `/api/v1/movies/${movieId}/artwork`,
      payload
    ),

  setMovieCategory: (movieId: number, category: string) =>
    postJson<{ ok: boolean; movie: any }>(`/api/v1/movies/${movieId}/category`, { category }),

  setMovieMarks: (
    movieId: number,
    payload: { liked?: boolean; watched?: boolean; user_rating?: number }
  ) =>
    apiRequest<{ ok: boolean; movie: any }>(`/api/v1/movies/${movieId}/marks`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  clearScrapeMetadata: (movieId: number, clearArtwork: boolean = true) =>
    postJson<{ ok: boolean; movie: any }>(`/api/v1/movies/${movieId}/clear-scrape`, {
      clear_artwork: clearArtwork,
    }),

  cleanMovieFilenames: (movieId: number) =>
    postJson<{ ok: boolean; renamed_count: number; movie: any }>(`/api/v1/movies/${movieId}/clean-filenames`, {}),

  getMovie: (movieId: number) =>
    apiRequest<{ movie: any }>(`/api/v1/movies/${movieId}`),

  getActorProfile: (name: string) =>
    apiRequest<{ actor: ActorProfile }>(`/api/v1/movies/actor?name=${encodeURIComponent(name)}`),

  getRemoteDetail: (tmdbId: number, mediaType: string = 'movie') =>
    apiRequest<{ ok: boolean; detail: any }>(
      `/api/v1/movies/remote-detail?tmdb_id=${encodeURIComponent(String(tmdbId))}&media_type=${encodeURIComponent(mediaType)}`
    ),

  getOnlineHistory: (limit: number = 60) =>
    apiRequest<{ items: any[] }>(`/api/v1/movies/online-history?limit=${limit}`),

  saveOnlineHistory: (payload: Record<string, any>) =>
    postJson<{ ok: boolean; item: any }>('/api/v1/movies/online-history', payload),

  deleteOnlineHistory: (mediaKey: string = '') =>
    apiRequest<{ ok: boolean; items: any[] }>(
      `/api/v1/movies/online-history${mediaKey ? `?media_key=${encodeURIComponent(mediaKey)}` : ''}`,
      { method: 'DELETE' }
    ),

  resolveLocalMovie: (title: string, originalTitle: string = '') =>
    apiRequest<{ found: boolean; movie: any | null }>(
      `/api/v1/movies/resolve-local?title=${encodeURIComponent(title)}&original_title=${encodeURIComponent(originalTitle)}`
    ),

  getSearchHistory: () =>
    apiRequest<{ items: SearchHistoryEntry[] }>('/api/v1/movies/search-history'),

  saveSearchHistory: (payload: {
    query: string;
    search_type?: string;
    result_count?: number;
    meta?: any;
    results?: any[];
  }) => postJson<{ items: SearchHistoryEntry[] }>('/api/v1/movies/search-history', payload),

  deleteSearchHistory: (entryId: string = '') =>
    apiRequest<{ items: SearchHistoryEntry[] }>(
      `/api/v1/movies/search-history${entryId ? `?entry_id=${encodeURIComponent(entryId)}` : ''}`,
      { method: 'DELETE' }
    ),

  getDownloads: () =>
    apiRequest<{ items: MovieDownloadItem[] }>('/api/v1/movies/downloads'),

  trackDownload: (payload: Partial<MovieDownloadItem> & { title: string }) =>
    postJson<{ ok: boolean; item: MovieDownloadItem }>('/api/v1/movies/downloads', payload),

  removeDownload: (dlId: string = '') =>
    apiRequest<{ items: MovieDownloadItem[] }>(
      `/api/v1/movies/downloads${dlId ? `?dl_id=${encodeURIComponent(dlId)}` : ''}`,
      { method: 'DELETE' }
    ),

  completeSyncDownloads: () =>
    postJson<{ ok: boolean; rescan: any; completed_cleared: number; auto_scraped: string[] }>(
      '/api/v1/movies/downloads/complete-sync',
      {}
    ),

  backfillMetadata: (includeCollections: boolean = false) =>
    postJson<{ queued: boolean; task: any; target_count: number }>(
      `/api/v1/movies/backfill-metadata${includeCollections ? '?include_collections=true' : ''}`,
      {}
    ),

  setSkipIntro: (movieId: number, seconds: number) =>
    apiRequest<{ ok: boolean; movie_id: number; skip_intro_sec: number }>(
      `/api/v1/movies/${movieId}/skip-intro`,
      {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ seconds }),
      }
    ),

  getEpisodeMeta: (movieId: number, season: number = 1) =>
    apiRequest<{ movie_id: number; season: number; tmdb_id: number; episodes: EpisodeMetaItem[] }>(
      `/api/v1/movies/${movieId}/episode-meta?season=${season}`
    ),

  mergeMovies: (primaryId: number, secondaryIds: number[]) =>
    postJson<{ ok: boolean; movie: any; rescan: any }>('/api/v1/movies/merge', {
      primary_id: primaryId,
      secondary_ids: secondaryIds,
    }),

  unmergeMovie: (movieId: number) =>
    apiRequest<{ ok: boolean; unmerged: boolean; rescan: any }>(`/api/v1/movies/merge/${movieId}`, {
      method: 'DELETE',
    }),

  getDiscover: (kind: string = 'trending', page: number = 1) =>
    apiRequest<{ kind: string; page: number; items: DiscoverItem[] }>(
      `/api/v1/movies/discover?kind=${encodeURIComponent(kind)}&page=${page}`
    ),

  getWatchlist: () =>
    apiRequest<{ items: WatchlistItem[] }>('/api/v1/movies/watchlist'),

  addWatchlist: (payload: Partial<WatchlistItem> & { title: string }) =>
    postJson<{ ok: boolean; item: WatchlistItem; items: WatchlistItem[] }>('/api/v1/movies/watchlist', payload),

  removeWatchlist: (itemId: string) =>
    apiRequest<{ items: WatchlistItem[] }>(`/api/v1/movies/watchlist?item_id=${encodeURIComponent(itemId)}`, {
      method: 'DELETE',
    }),

  getCollectionMissing: (name: string) =>
    apiRequest<CollectionMissingResult>(`/api/v1/movies/collection-missing?name=${encodeURIComponent(name)}`),

  deleteMovie: (movieId: number, deleteFiles: boolean = false) =>
    apiRequest<{ deleted: boolean; movie_id: number; deleted_files: boolean }>(
      `/api/v1/movies/${movieId}?delete_files=${deleteFiles}`,
      { method: 'DELETE' }
    ),

  removeMovieEpisode: (movieId: number, videoPath: string, deleteFile: boolean = false) =>
    apiRequest<{ movie_deleted: boolean; movie: any }>(
      `/api/v1/movies/${movieId}/episodes?video_path=${encodeURIComponent(videoPath)}&delete_file=${deleteFile}`,
      { method: 'DELETE' }
    ),

  scrapeBatch: (payload: { movie_ids?: number[]; category?: string; only_unscraped?: boolean }) =>
    postJson<{ queued: boolean; task: any }>('/api/v1/movies/scrape-batch', payload),

  organizeJav: (movieId: number, organizeInplace?: boolean) =>
    postJson<{ ok: boolean; organize: any; movie: any }>(
      `/api/v1/movies/${movieId}/organize-jav`,
      organizeInplace === undefined ? {} : { organize_inplace: organizeInplace }
    ),

  organizeJavBatch: (payload: { movie_ids?: number[]; only_unscraped?: boolean; organize_inplace?: boolean }) =>
    postJson<{ queued: boolean; task: any }>('/api/v1/movies/organize-jav-batch', payload),

  getPlaylist: () => apiRequest<{ items: any[] }>('/api/v1/playlist'),

  addToPlaylist: (payload: {
    media_kind: 'movie' | 'photo';
    media_id: number;
    episode_index?: number;
    title: string;
    subtitle?: string;
    video_path?: string;
    thumb_url?: string;
  }) => postJson<{ item: any; items: any[] }>('/api/v1/playlist/items', payload),

  removeFromPlaylist: (itemId: string) =>
    apiRequest<{ items: any[] }>(`/api/v1/playlist/items/${encodeURIComponent(itemId)}`, { method: 'DELETE' }),

  clearPlaylist: () => apiRequest('/api/v1/playlist', { method: 'DELETE' }),
};

import type { ActorProfile, MovieDownloadItem, MovieLibrary, MovieMediaInfo, SearchHistoryEntry } from '../types';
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
    apiRequest<{ items: { label: string; path: string; ext: string }[] }>(
      kind === 'movie'
        ? `/api/v1/movies/${id}/subtitles?episode_index=${episodeIndex}`
        : `/api/v1/photos/${id}/subtitles`
    ),

  getMovieCandidates: (movieId: number, query: string = '', year: string = '', source: string = 'auto') =>
    apiRequest<{ query: string; source: string; items: any[] }>(
      `/api/v1/movies/${movieId}/candidates?query=${encodeURIComponent(query)}&year=${encodeURIComponent(year)}&source=${encodeURIComponent(source)}`
    ),

  scrapeMovie: (
    movieId: number,
    payload: { mode: 'auto' | 'apply'; query?: string; year?: string; source?: string; candidate?: any }
  ) => postJson<{ ok: boolean; movie: any }>(`/api/v1/movies/${movieId}/scrape`, payload),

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

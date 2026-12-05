import type {
  Photo,
  Album,
  Stats,
  TimelineData,
  LocationItem,
  DuplicateGroup,
  DuplicateSummary,
  Artifact,
  DiskItem,
  FolderItem,
  MountItem,
  LibraryItem,
  MovieLibrary,
} from '../types';

export async function apiRequest<T = any>(url: string, options: RequestInit = {}): Promise<T> {
  const resp = await fetch(url, options);
  if (!resp.ok) {
    let msg = `HTTP ${resp.status} ${resp.statusText}`;
    try {
      const err = await resp.json();
      if (err.detail) msg = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail);
    } catch {}
    throw new Error(msg);
  }
  return resp.json();
}

export const api = {
  // Albums & Stats
  getAlbums: (hidePairedRaw: boolean = true) =>
    apiRequest<{ albums: Album[]; stats: Stats }>(`/api/v1/albums?hide_paired_raw=${hidePairedRaw}`),

  createAlbum: (name: string, description: string = '') =>
    apiRequest<{ album: Album }>('/api/v1/albums', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, description }),
    }),

  updateAlbumItems: (albumId: number, photoIds: number[], action: 'add' | 'remove' = 'add') =>
    apiRequest(`/api/v1/albums/${albumId}/items`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ photo_ids: photoIds, action }),
    }),

  // Timeline & Locations
  getTimeline: (params: Record<string, string>) => {
    const p = new URLSearchParams(params);
    return apiRequest<TimelineData>(`/api/v1/timeline?${p}`);
  },

  getLocations: (albumId: string = 'all', hidePairedRaw: boolean = true, mediaType: string = 'all', libraryId: string = '') =>
    apiRequest<{ total_with_location: number; unknown_count: number; locations: LocationItem[] }>(
      `/api/v1/locations?album_id=${encodeURIComponent(albumId)}&hide_paired_raw=${hidePairedRaw}&media_type=${encodeURIComponent(mediaType)}${libraryId ? `&library_id=${encodeURIComponent(libraryId)}` : ''}`
    ),

  // Photos
  getPhotos: (albumId: string, params: Record<string, string>) => {
    const p = new URLSearchParams(params);
    return apiRequest<{
      total_photos: number;
      offset: number;
      next_offset: number;
      has_more: boolean;
      photos: Photo[];
    }>(`/api/v1/albums/${encodeURIComponent(albumId)}/photos?${p}`);
  },

  starPhotos: (photoIds: number[], starred: boolean = true) =>
    apiRequest<{ updated: number; starred: boolean }>('/api/v1/photos/star', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ photo_ids: photoIds, starred }),
    }),

  batchDeletePhotos: (photoIds: number[], deletePairedRaw: boolean = true, permanent: boolean = false) =>
    apiRequest<{ result: any; stats: Stats }>('/api/v1/photos/batch-delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ photo_ids: photoIds, delete_paired_raw: deletePairedRaw, permanent }),
    }),

  // Duplicates
  getDuplicateSummary: () => apiRequest<DuplicateSummary>('/api/v1/duplicates/summary'),

  getDuplicates: (kind: string = 'all', offset: number = 0, limit: number = 20) =>
    apiRequest<{
      summary: DuplicateSummary;
      total_groups: number;
      kind: string;
      offset: number;
      limit: number;
      has_more: boolean;
      next_offset: number;
      groups: DuplicateGroup[];
    }>(`/api/v1/duplicates?kind=${kind}&offset=${offset}&limit=${limit}`),

  scanDuplicates: (batchSize: number = 2000) =>
    apiRequest<{ scanned: number; remaining: number; done: boolean }>(
      `/api/v1/duplicates/scan?batch_size=${batchSize}`,
      { method: 'POST' }
    ),

  batchResolveDuplicates: (photoIds: number[], permanent: boolean = false, deletePairedRaw: boolean = true) =>
    apiRequest<{ result: any; summary: DuplicateSummary; stats: Stats }>('/api/v1/duplicates/batch-resolve', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ photo_ids: photoIds, permanent, delete_paired_raw: deletePairedRaw }),
    }),

  // Artifacts (3D Models & Videos)
  getArtifacts: (kind: string = '', query: string = '', sourcePhotoId?: number) => {
    let url = `/api/v1/artifacts?artifact_kind=${encodeURIComponent(kind)}&query=${encodeURIComponent(query)}`;
    if (sourcePhotoId !== undefined) {
      url += `&source_photo_id=${sourcePhotoId}`;
    }
    return apiRequest<{ total: number; items: Artifact[]; artifacts?: Artifact[] }>(url);
  },

  deleteArtifact: (artifactId: string) =>
    apiRequest<{ deleted: boolean; artifact_id: string }>(`/api/v1/artifacts/${encodeURIComponent(artifactId)}`, {
      method: 'DELETE',
    }),

  // Trash
  getTrash: (offset: number = 0, limit: number = 200) =>
    apiRequest<{ total_photos: number; has_more?: boolean; next_offset?: number; photos: Photo[] }>(`/api/v1/trash?offset=${offset}&limit=${limit}`),

  restoreTrash: (photoIds: number[]) =>
    apiRequest<{ result: any; stats: Stats }>('/api/v1/trash/restore', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ photo_ids: photoIds }),
    }),

  purgeTrash: (photoIds: number[] = []) =>
    apiRequest<{ result: any; stats: Stats }>('/api/v1/trash/purge', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ photo_ids: photoIds }),
    }),

  getPendingRo: () => apiRequest<{ total: number; items: any[] }>('/api/v1/trash/pending-ro'),

  executePendingRo: () =>
    apiRequest<{ result: any; stats: Stats }>('/api/v1/trash/pending-ro/execute', { method: 'POST' }),

  clearPendingRo: () => apiRequest<{ cleared: number }>('/api/v1/trash/pending-ro', { method: 'DELETE' }),

  // Libraries
  getLibraries: () => apiRequest<{ libraries: LibraryItem[] }>('/api/v1/libraries'),

  addLibrary: (label: string, rootPath: string, sourceKind: string = 'album') =>
    apiRequest<{ library: LibraryItem }>('/api/v1/libraries', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label, root_path: rootPath, source_kind: sourceKind }),
    }),

  deleteLibrary: (libraryId: string) =>
    apiRequest<{ deleted: boolean; library_id: string }>(`/api/v1/libraries/${encodeURIComponent(libraryId)}`, {
      method: 'DELETE',
    }),

  updateLibrary: (
    libraryId: string,
    payload: { label?: string; root_path?: string; source_kind?: string; enabled?: boolean }
  ) =>
    apiRequest<{ library: LibraryItem }>(`/api/v1/libraries/${encodeURIComponent(libraryId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  transferPhotos: (payload: {
    photo_ids: number[];
    target_dir: string;
    mode?: 'move' | 'copy';
    register_target_library?: boolean;
    target_library_label?: string;
    target_source_kind?: string;
    background?: boolean;
  }) =>
    apiRequest<any>('/api/v1/photos/transfer', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  rescanIndex: (importTrimMetadata: boolean = true, probeExifForNew: boolean = false, background: boolean = false) =>
    apiRequest<{ result?: any; stats?: Stats; queued?: boolean; task?: any }>(
      `/api/v1/index/rescan?import_trim_metadata=${importTrimMetadata}&probe_exif_for_new=${probeExifForNew}&background=${background}`,
      { method: 'POST' }
    ),

  // Storage Disks & Directory Browser
  getSystemDisks: () => apiRequest<{ disks: DiskItem[] }>('/api/v1/storage/disks'),

  browseDirectory: (path: string = '') =>
    apiRequest<{
      current_path: string;
      parent_path: string;
      folders: FolderItem[];
      writable?: boolean;
    }>(`/api/v1/storage/browse?path=${encodeURIComponent(path)}`),

  // Remote & Local Mounts (SMB / NFS / Bind)
  getMounts: () => apiRequest<{ mounts: MountItem[] }>('/api/v1/mounts'),

  createMount: (data: {
    label: string;
    mount_type: string;
    remote_target: string;
    username?: string;
    password?: string;
    options?: string;
    auto_mount?: boolean;
    perform_mount_now?: boolean;
  }) =>
    apiRequest<{ mount: MountItem }>('/api/v1/mounts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    }),

  mountTarget: (mountId: string) =>
    apiRequest<{ mount: MountItem }>(`/api/v1/mounts/${encodeURIComponent(mountId)}/mount`, { method: 'POST' }),

  updateMount: (
    mountId: string,
    payload: {
      label?: string;
      mount_type?: string;
      remote_target?: string;
      username?: string;
      password?: string;
      options?: string;
      auto_mount?: boolean;
      remount?: boolean;
    }
  ) =>
    apiRequest<{ mount: MountItem }>(`/api/v1/mounts/${encodeURIComponent(mountId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  unmountTarget: (mountId: string) =>
    apiRequest<{ mount: MountItem }>(`/api/v1/mounts/${encodeURIComponent(mountId)}/unmount`, { method: 'POST' }),

  deleteMount: (mountId: string) =>
    apiRequest<{ deleted: boolean; mount_id: string }>(`/api/v1/mounts/${encodeURIComponent(mountId)}`, {
      method: 'DELETE',
    }),

  addMountAsLibrary: (mountId: string, label?: string) =>
    apiRequest<{ library: LibraryItem }>(`/api/v1/mounts/${encodeURIComponent(mountId)}/add-library`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label }),
    }),

  // Movies Wall & Watch History
  getMovieLibraries: () => apiRequest<{ libraries: any[] }>('/api/v1/movies/libraries'),
  addMovieLibrary: (label: string, root_path: string, category: string = 'movie') =>
    apiRequest('/api/v1/movies/libraries', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ label, root_path, category }),
    }),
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
  saveWatchProgress: (movieId: number, payload: { video_path: string; position_sec: number; duration_sec: number; completed?: boolean }) =>
    apiRequest(`/api/v1/movies/${movieId}/progress`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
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
  ) =>
    apiRequest<{ ok: boolean; movie: any }>(`/api/v1/movies/${movieId}/scrape`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  setMovieCategory: (movieId: number, category: string) =>
    apiRequest<{ ok: boolean; movie: any }>(`/api/v1/movies/${movieId}/category`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ category }),
    }),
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
    apiRequest<{ queued: boolean; task: any }>('/api/v1/movies/scrape-batch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  organizeJav: (movieId: number, organizeInplace?: boolean) =>
    apiRequest<{ ok: boolean; organize: any; movie: any }>(`/api/v1/movies/${movieId}/organize-jav`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(organizeInplace === undefined ? {} : { organize_inplace: organizeInplace }),
    }),
  organizeJavBatch: (payload: { movie_ids?: number[]; only_unscraped?: boolean; organize_inplace?: boolean }) =>
    apiRequest<{ queued: boolean; task: any }>('/api/v1/movies/organize-jav-batch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  // Persistent Playlist / Watch Queue
  getPlaylist: () => apiRequest<{ items: any[] }>('/api/v1/playlist'),
  addToPlaylist: (payload: {
    media_kind: 'movie' | 'photo';
    media_id: number;
    episode_index?: number;
    title: string;
    subtitle?: string;
    video_path?: string;
    thumb_url?: string;
  }) =>
    apiRequest<{ item: any; items: any[] }>('/api/v1/playlist/items', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  removeFromPlaylist: (itemId: string) =>
    apiRequest<{ items: any[] }>(`/api/v1/playlist/items/${encodeURIComponent(itemId)}`, { method: 'DELETE' }),
  clearPlaylist: () => apiRequest('/api/v1/playlist', { method: 'DELETE' }),

  // Unified Settings & Background Tasks
  getSettings: () => apiRequest<{ settings: any }>('/api/v1/settings'),
  updateSettings: (patch: Record<string, any>) =>
    apiRequest<{ settings: any }>('/api/v1/settings', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }),
  getTasks: () => apiRequest<{ running_count: number; items: any[] }>('/api/v1/tasks'),
  cancelTask: (taskId: string) =>
    apiRequest(`/api/v1/tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' }),
  clearFinishedTasks: () => apiRequest('/api/v1/tasks', { method: 'DELETE' }),

  // 3D Compute Nodes
  getComputeNodes: () => apiRequest<{ nodes: any[]; jobs: any[] }>('/api/v1/nodes'),
  createBootstrapToken: (payload: { node_name: string; platform: string; work_dir: string }) =>
    apiRequest<{ token: string; bash_cmd: string; ps1_cmd: string }>('/api/v1/nodes/bootstrap-token', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  provisionNodeSsh: (payload: {
    name: string;
    host: string;
    ssh_port: number;
    username: string;
    password: string;
    platform: string;
    work_dir: string;
    auto_install_deps: boolean;
  }) =>
    apiRequest<{ node: any; logs: string }>('/api/v1/nodes/provision', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  probeComputeNode: (nodeId: string) =>
    apiRequest<{ node: any }>(`/api/v1/nodes/${encodeURIComponent(nodeId)}/probe`, { method: 'POST' }),
  deleteComputeNode: (nodeId: string) =>
    apiRequest(`/api/v1/nodes/${encodeURIComponent(nodeId)}`, { method: 'DELETE' }),
  run3dFromPhoto: (nodeId: string, photo_id: number, title: string = '') =>
    apiRequest<{ job: any }>(`/api/v1/nodes/${encodeURIComponent(nodeId)}/run-3d-photo`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ photo_id, title }),
    }),
  run3dFromUpload: (nodeId: string, file: File, title: string = '') => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('title', title);
    return apiRequest<{ job: any }>(`/api/v1/nodes/${encodeURIComponent(nodeId)}/run-3d-upload`, {
      method: 'POST',
      body: fd,
    });
  },

  // Media Hub Bridge
  hubPaths: () => apiRequest<any>('/api/v1/hub/paths'),
  hubTasks: () => apiRequest<any>('/api/v1/hub/tasks'),
  hubSearch: (payload: { query: string; type?: string; chinese?: boolean }) =>
    apiRequest<any>('/api/v1/hub/search', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  hubDownload: (payload: { magnet: string; title: string; dir: string }) =>
    apiRequest<any>('/api/v1/hub/download', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  hubTaskAction: (action: string, gid: string) =>
    apiRequest<any>('/api/v1/hub/task_action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action, gid }),
    }),
  hubOrganizeScrape: (dir: string, category: string = 'movie', action: string = 'all') =>
    apiRequest<any>('/api/v1/hub/organize_and_scrape', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dir, category, action }),
    }),
  hubOrganizeTasks: () => apiRequest<any>('/api/v1/hub/organize_tasks'),
};

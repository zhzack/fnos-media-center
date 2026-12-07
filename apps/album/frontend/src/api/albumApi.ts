import type {
  Album,
  Artifact,
  CameraFacet,
  DuplicateGroup,
  DuplicateSummary,
  FocalFacet,
  LibraryItem,
  LocationItem,
  OnThisDayData,
  Photo,
  Stats,
  TimelineData,
} from '../types';
import { apiRequest, postJson } from './http';

/** Photo libraries, albums, timeline, duplicates, trash, transfer, and 3D artifacts. */
export const albumApi = {
  getAlbums: (hidePairedRaw: boolean = true) =>
    apiRequest<{ albums: Album[]; stats: Stats }>(`/api/v1/albums?hide_paired_raw=${hidePairedRaw}`),

  createAlbum: (name: string, description: string = '') =>
    postJson<{ album: Album }>('/api/v1/albums', { name, description }),

  updateAlbumItems: (albumId: number, photoIds: number[], action: 'add' | 'remove' = 'add') =>
    postJson(`/api/v1/albums/${albumId}/items`, { photo_ids: photoIds, action }),

  getTimeline: (params: Record<string, string>) =>
    apiRequest<TimelineData>(`/api/v1/timeline?${new URLSearchParams(params)}`),

  getLocations: (albumId: string = 'all', hidePairedRaw: boolean = true, mediaType: string = 'all', libraryId: string = '') =>
    apiRequest<{ total_with_location: number; unknown_count: number; locations: LocationItem[] }>(
      `/api/v1/locations?album_id=${encodeURIComponent(albumId)}&hide_paired_raw=${hidePairedRaw}&media_type=${encodeURIComponent(mediaType)}${libraryId ? `&library_id=${encodeURIComponent(libraryId)}` : ''}`
    ),

  getCameras: (albumId: string = 'all', hidePairedRaw: boolean = true, mediaType: string = 'all', libraryId: string = '') =>
    apiRequest<{ cameras: CameraFacet[]; focal_lengths: FocalFacet[] }>(
      `/api/v1/photos/cameras?album_id=${encodeURIComponent(albumId)}&hide_paired_raw=${hidePairedRaw}&media_type=${encodeURIComponent(mediaType)}${libraryId ? `&library_id=${encodeURIComponent(libraryId)}` : ''}`
    ),

  getOnThisDay: (hidePairedRaw: boolean = true, monthDay: string = '') =>
    apiRequest<OnThisDayData>(
      `/api/v1/photos/on-this-day?hide_paired_raw=${hidePairedRaw}${monthDay ? `&month_day=${encodeURIComponent(monthDay)}` : ''}`
    ),

  getPhotos: (albumId: string, params: Record<string, string>) =>
    apiRequest<{
      total_photos: number;
      offset: number;
      next_offset: number;
      has_more: boolean;
      photos: Photo[];
    }>(`/api/v1/albums/${encodeURIComponent(albumId)}/photos?${new URLSearchParams(params)}`),

  starPhotos: (photoIds: number[], starred: boolean = true) =>
    postJson<{ updated: number; starred: boolean }>('/api/v1/photos/star', {
      photo_ids: photoIds,
      starred,
    }),

  batchDeletePhotos: (photoIds: number[], deletePairedRaw: boolean = true, permanent: boolean = false) =>
    postJson<{ result: any; stats: Stats }>('/api/v1/photos/batch-delete', {
      photo_ids: photoIds,
      delete_paired_raw: deletePairedRaw,
      permanent,
    }),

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
    postJson<{ result: any; summary: DuplicateSummary; stats: Stats }>('/api/v1/duplicates/batch-resolve', {
      photo_ids: photoIds,
      permanent,
      delete_paired_raw: deletePairedRaw,
    }),

  resolveAllDuplicates: (
    kind: 'all' | 'exact' | 'name_copy' = 'all',
    permanent: boolean = false,
    deletePairedRaw: boolean = true,
    background: boolean = false
  ) =>
    postJson<{
      queued: boolean;
      task?: any;
      target_count: number;
      group_count: number;
      reclaimable_bytes: number;
      result?: any;
      summary?: DuplicateSummary;
      stats?: Stats;
    }>('/api/v1/duplicates/resolve-all', {
      kind,
      permanent,
      delete_paired_raw: deletePairedRaw,
      background,
    }),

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

  getTrash: (offset: number = 0, limit: number = 200) =>
    apiRequest<{ total_photos: number; has_more?: boolean; next_offset?: number; photos: Photo[] }>(
      `/api/v1/trash?offset=${offset}&limit=${limit}`
    ),

  restoreTrash: (photoIds: number[]) =>
    postJson<{ result: any; stats: Stats }>('/api/v1/trash/restore', { photo_ids: photoIds }),

  purgeTrash: (photoIds: number[] = []) =>
    postJson<{ result: any; stats: Stats }>('/api/v1/trash/purge', { photo_ids: photoIds }),

  getPendingRo: () => apiRequest<{ total: number; items: any[] }>('/api/v1/trash/pending-ro'),

  executePendingRo: () =>
    apiRequest<{ result: any; stats: Stats }>('/api/v1/trash/pending-ro/execute', { method: 'POST' }),

  clearPendingRo: () => apiRequest<{ cleared: number }>('/api/v1/trash/pending-ro', { method: 'DELETE' }),

  getLibraries: () => apiRequest<{ libraries: LibraryItem[] }>('/api/v1/libraries'),

  addLibrary: (label: string, rootPath: string, sourceKind: string = 'album') =>
    postJson<{ library: LibraryItem }>('/api/v1/libraries', {
      label,
      root_path: rootPath,
      source_kind: sourceKind,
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
  }) => postJson<any>('/api/v1/photos/transfer', payload),

  rescanIndex: (importTrimMetadata: boolean = true, probeExifForNew: boolean = false, background: boolean = false) =>
    apiRequest<{ result?: any; stats?: Stats; queued?: boolean; task?: any }>(
      `/api/v1/index/rescan?import_trim_metadata=${importTrimMetadata}&probe_exif_for_new=${probeExifForNew}&background=${background}`,
      { method: 'POST' }
    ),
};

import type { MovieItem, PlaylistItem } from '../../types';

export type PlayEntry = {
  key: string;
  mediaKind: 'movie' | 'photo';
  mediaId: number;
  episodeIndex: number;
  title: string;
  movieTitle: string;
  subtitle: string;
  thumbUrl: string;
  videoPath: string;
  group: 'episode' | 'queue';
  item?: PlaylistItem;
  movie?: MovieItem;
};

export const categoryTabs = [
  { key: '', label: '🎬 全部' },
  { key: 'movie', label: '🎥 电影' },
  { key: 'series', label: '📺 剧集' },
  { key: 'anime', label: '🌸 动漫' },
  { key: 'jav', label: '🔞 JAV' },
] as const;

export function categoryLabel(cat?: string): string {
  if (cat === 'series') return '📺 剧集';
  if (cat === 'anime') return '🌸 动漫';
  if (cat === 'jav') return '🔞 JAV';
  return '🎥 电影';
}

export function withPosterBust(url: string, movieId: number, posterBump: Record<number, number>): string {
  const b = posterBump[movieId];
  if (!b || !url) return url;
  return `${url}${url.includes('?') ? '&' : '?'}v=${b}`;
}

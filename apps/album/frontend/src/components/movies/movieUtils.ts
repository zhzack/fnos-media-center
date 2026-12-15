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

export type CoverOrientation = 'poster' | 'landscape';

export type MovieSection = {
  key: string;
  title: string;
  actorName?: string;
  movies: MovieItem[];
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

/** Pick portrait poster or landscape fanart/jacket URL according to wall orientation setting. */
export function cardCoverUrl(
  m: Pick<MovieItem, 'movie_id' | 'poster_url' | 'fanart_url'>,
  orientation: CoverOrientation | undefined,
  posterBump: Record<number, number>,
): string {
  const raw = orientation === 'landscape' ? (m.fanart_url || m.poster_url) : (m.poster_url || m.fanart_url);
  return withPosterBust(raw, m.movie_id, posterBump);
}

const JAV_IGNORE_PREFIXES = new Set([
  'H264', 'H265', 'X264', 'X265', 'HEVC', 'AVC', 'AAC', 'DTS', 'AC3', 'MP4', 'MKV',
  'HDR', 'SDR', 'UHD', 'FHD', 'HD', 'BD', 'DVD', 'WEB', 'RAW', 'ISO', 'SUB', 'CHS', 'CHT',
  'VOL', 'PART', 'DISC', 'CD', 'EP', 'SP', 'OVA', 'OAD', 'SEASON',
  'MOVIE', 'MOVIES', 'SERIES', 'ANIME', 'VIDEO', 'VIDEOS', 'JAV', 'INBOX', 'TEMP',
]);
const FC2_RE = /\bFC2(?:[-_\s]*PPV)?[-_\s]*(\d{5,8})\b/i;
const JAV_CODE_PREFIX_RE = /\b([A-Za-z]{2,6})[-_](\d{2,5})\b/;

/** Extract normalized JAV studio/series prefix (e.g. ABF, SONE, MIDA, FC2) from a movie card. */
export function extractJavPrefix(
  m: Pick<MovieItem, 'original_title' | 'title' | 'folder_path' | 'videos'> & { category?: string },
): string {
  const folderSegs = String(m.folder_path || '').replace(/\\/g, '/').split('/').filter(Boolean);
  const leafDir = folderSegs.length ? folderSegs[folderSegs.length - 1] : '';
  const parentDir = folderSegs.length >= 2 ? folderSegs[folderSegs.length - 2] : '';
  const firstVideo = m.videos && m.videos.length ? String(m.videos[0]?.name || '') : '';

  const candidates = [m.original_title || '', leafDir, m.title || '', firstVideo];
  for (const raw of candidates) {
    const s = String(raw || '').trim();
    if (!s) continue;
    if (FC2_RE.test(s)) return 'FC2';
    const match = s.match(JAV_CODE_PREFIX_RE);
    if (match) {
      const prefix = match[1].toUpperCase();
      if (!JAV_IGNORE_PREFIXES.has(prefix)) return prefix;
    }
  }
  if (m.category === 'jav' && /^[A-Z]{2,6}$/.test(parentDir) && !JAV_IGNORE_PREFIXES.has(parentDir)) {
    return parentDir;
  }
  return '';
}

const CATEGORY_ORDER: Record<string, number> = {
  movie: 1,
  series: 2,
  anime: 3,
  jav: 4,
};

export function buildMovieSections(
  movies: MovieItem[],
  groupBy: string | undefined,
  libraryLabelMap: Record<string, string>,
): MovieSection[] {
  const mode = groupBy || 'none';
  if (mode === 'none' || !movies.length) {
    return [{ key: 'all', title: '', movies }];
  }

  const buckets = new Map<string, MovieSection>();
  const pushTo = (key: string, title: string, m: MovieItem, actorName?: string) => {
    let sec = buckets.get(key);
    if (!sec) {
      sec = { key, title, actorName, movies: [] };
      buckets.set(key, sec);
    }
    sec.movies.push(m);
  };

  for (const m of movies) {
    const cat = m.category || 'movie';
    if (mode === 'collection') {
      const colls = m.collections && m.collections.length ? m.collections : (m.collection_name ? [m.collection_name] : []);
      if (!colls.length) {
        pushTo('c:__single__', '🎞️ 独立单部作品', m);
      } else {
        for (const col of colls) pushTo(`c:${col}`, `📚 ${col}`, m);
      }
    } else if (mode === 'jav_prefix') {
      const prefix = extractJavPrefix(m);
      if (!prefix) {
        pushTo('jp:__other__', '🏷️ 其他 / 未识别番号', m);
      } else {
        pushTo(`jp:${prefix}`, `🏷️ ${prefix}`, m);
      }
    } else if (mode === 'actor') {
      const actors = m.actors && m.actors.length ? m.actors : [];
      if (!actors.length) {
        pushTo('a:unknown', '👤 暂无演员信息', m);
      } else {
        for (const a of actors.slice(0, 5)) pushTo(`a:${a}`, `👤 ${a}`, m, a);
      }
    } else if (mode === 'category') {
      pushTo(cat, categoryLabel(cat), m);
    } else if (mode === 'genre') {
      const gs = m.genres && m.genres.length ? m.genres : ['未分类'];
      for (const g of gs) pushTo(`g:${g}`, `🎭 ${g}`, m);
    } else if (mode === 'category_genre') {
      const gs = m.genres && m.genres.length ? [m.genres[0]] : ['未分类'];
      for (const g of gs) pushTo(`${cat}:${g}`, `${categoryLabel(cat)} · ${g}`, m);
    } else if (mode === 'year') {
      const yr = m.year || '未知年份';
      pushTo(`y:${yr}`, yr === '未知年份' ? '📅 未知年份' : `📅 ${yr}`, m);
    } else if (mode === 'library') {
      const lid = m.library_id || 'unknown';
      pushTo(`l:${lid}`, libraryLabelMap[lid] || lid, m);
    }
  }

  const list = Array.from(buckets.values());
  if (mode === 'collection') {
    for (const sec of list) {
      if (sec.key !== 'c:__single__') {
        sec.movies.sort((a, b) => (a.year || '9999').localeCompare(b.year || '9999') || a.title.localeCompare(b.title));
      }
    }
    list.sort((a, b) => {
      if (a.key === 'c:__single__') return 1;
      if (b.key === 'c:__single__') return -1;
      return b.movies.length - a.movies.length || a.title.localeCompare(b.title);
    });
  } else if (mode === 'jav_prefix') {
    for (const sec of list) {
      sec.movies.sort((a, b) =>
        (a.original_title || a.title).localeCompare(b.original_title || b.title, undefined, { numeric: true }),
      );
    }
    list.sort((a, b) => {
      if (a.key === 'jp:__other__') return 1;
      if (b.key === 'jp:__other__') return -1;
      return b.movies.length - a.movies.length || a.title.localeCompare(b.title);
    });
  } else if (mode === 'category') {
    list.sort((a, b) => (CATEGORY_ORDER[a.key] || 99) - (CATEGORY_ORDER[b.key] || 99));
  } else if (mode === 'year') {
    list.sort((a, b) => b.key.localeCompare(a.key));
  } else {
    list.sort((a, b) => b.movies.length - a.movies.length || a.title.localeCompare(b.title));
  }
  return list;
}

/** Hash route URL to open a movie's detail page (supports right-click / middle-click new tab). */
export function movieDetailHref(movieId: number): string {
  return `#/movies?movieId=${movieId}`;
}

/** Hash route URL to open and immediately start playing a movie (supports right-click / middle-click new tab). */
export function moviePlayHref(movieId: number, epIdx?: number): string {
  const base = `#/movies?movieId=${movieId}&play=1`;
  return epIdx && epIdx > 0 ? `${base}&ep=${epIdx}` : base;
}

/** True only for an unmodified primary (left) click that SPA handlers should intercept. */
export function isPlainLeftClick(ev: Pick<MouseEvent, 'button' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey'>): boolean {
  return ev.button === 0 && !ev.ctrlKey && !ev.metaKey && !ev.shiftKey && !ev.altKey;
}

/**
 * Build a deduplicated ordered movie queue from a context list (filtered wall, group, or actor works)
 * centered around `targetMovie` when capped by `maxCount`.
 */
export function buildContextQueueMovies<T extends Pick<MovieItem, 'movie_id'>>(
  targetMovie: T,
  contextList: T[],
  maxCount = 60,
): T[] {
  const unique: T[] = [];
  const seen = new Set<number>();
  for (const item of contextList) {
    if (!item || item.movie_id <= 0 || seen.has(item.movie_id)) continue;
    seen.add(item.movie_id);
    unique.push(item);
  }
  if (targetMovie && targetMovie.movie_id > 0 && !seen.has(targetMovie.movie_id)) {
    unique.unshift(targetMovie);
  }
  if (maxCount <= 0 || unique.length <= maxCount) return unique;
  const idx = unique.findIndex((m) => m.movie_id === targetMovie.movie_id);
  if (idx < 0) return unique.slice(0, maxCount);
  const lead = Math.min(10, Math.floor(maxCount / 6));
  const start = Math.max(0, Math.min(idx - lead, unique.length - maxCount));
  return unique.slice(start, start + maxCount);
}

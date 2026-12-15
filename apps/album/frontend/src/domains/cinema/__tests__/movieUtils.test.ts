import { describe, expect, it } from 'vitest';
import type { MovieItem } from '@/types';
import { buildMovieSections, cardCoverUrl, extractJavPrefix } from '@/components/movies/movieUtils';

function makeMovie(overrides: Partial<MovieItem> = {}): MovieItem {
  return {
    movie_id: 1,
    library_id: 'mov_collection',
    category: 'jav',
    folder_path: '/vol00/jav/ABF/ABF-188',
    title: 'ABF-188 Sample',
    original_title: 'ABF-188',
    year: '2025',
    rating: 0,
    runtime_min: 120,
    plot: '',
    genres: [],
    director: '',
    actors: [],
    has_nfo: true,
    poster_url: '',
    fanart_url: '',
    videos: [],
    episode_count: 1,
    file_size: 1000,
    watch: { video_path: '', position_sec: 0, duration_sec: 0, percent: 0, completed: false, last_watched_at: '' },
    ...overrides,
  };
}

describe('movieUtils JAV prefix extraction & grouping', () => {
  it('extracts JAV studio prefixes from code, title, folder path, and FC2', () => {
    expect(extractJavPrefix(makeMovie({ original_title: 'ABF-188' }))).toBe('ABF');
    expect(extractJavPrefix(makeMovie({ original_title: '', title: 'SONE-760 Title Here', folder_path: '/x' }))).toBe('SONE');
    expect(extractJavPrefix(makeMovie({ original_title: '', title: 'FC2-PPV-4123456', folder_path: '/x' }))).toBe('FC2');
    expect(
      extractJavPrefix(makeMovie({ original_title: '', title: 'Untitled', folder_path: '/vol00/jav/MIDA/MIDA-100' })),
    ).toBe('MIDA');
    expect(
      extractJavPrefix(makeMovie({ original_title: '', title: 'Inception 2010 H265-1080p', folder_path: '/movies/Inception' })),
    ).toBe('');
  });

  it('groups movies by JAV prefix sorted by count desc and natural code order inside each bucket', () => {
    const items = [
      makeMovie({ movie_id: 1, original_title: 'ABF-208', title: 'ABF-208', folder_path: '/j/ABF/ABF-208' }),
      makeMovie({ movie_id: 2, original_title: 'ABF-18', title: 'ABF-18', folder_path: '/j/ABF/ABF-18' }),
      makeMovie({ movie_id: 3, original_title: 'SONE-061', title: 'SONE-061', folder_path: '/j/SONE/SONE-061' }),
      makeMovie({ movie_id: 4, original_title: 'ABF-199', title: 'ABF-199', folder_path: '/j/ABF/ABF-199' }),
      makeMovie({ movie_id: 5, category: 'movie', original_title: 'Inception', title: '盗梦空间', folder_path: '/m/Inception' }),
    ];

    const secs = buildMovieSections(items, 'jav_prefix', {});
    expect(secs.map((s) => s.key)).toEqual(['jp:ABF', 'jp:SONE', 'jp:__other__']);
    expect(secs[0].movies.map((m) => m.original_title)).toEqual(['ABF-18', 'ABF-199', 'ABF-208']);
  });

  it('picks portrait poster or landscape fanart URL with fallback and cache bust', () => {
    const m = makeMovie({ movie_id: 7, poster_url: '/api/v1/movies/7/poster?v=1', fanart_url: '/api/v1/movies/7/fanart?v=1' });
    expect(cardCoverUrl(m, 'poster', {})).toBe('/api/v1/movies/7/poster?v=1');
    expect(cardCoverUrl(m, 'landscape', {})).toBe('/api/v1/movies/7/fanart?v=1');
    expect(cardCoverUrl(m, 'landscape', { 7: 99 })).toBe('/api/v1/movies/7/fanart?v=1&v=99');
    const noFanart = makeMovie({ movie_id: 8, poster_url: '/p.jpg', fanart_url: '' });
    expect(cardCoverUrl(noFanart, 'landscape', {})).toBe('/p.jpg');
  });
});

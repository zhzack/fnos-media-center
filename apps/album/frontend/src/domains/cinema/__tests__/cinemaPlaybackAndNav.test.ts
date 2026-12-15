import { describe, expect, it } from 'vitest';
import { createPinia, setActivePinia } from 'pinia';
import type { MovieItem, PlaylistItem } from '@/types';
import {
  buildContextQueueMovies,
  isPlainLeftClick,
  movieDetailHref,
  moviePlayHref,
} from '@/components/movies/movieUtils';
import { buildMergedPlayEntries } from '@/domains/cinema/composables/useCinemaPlayback';
import { useShellStore } from '@/app/shellStore';

function makeMovie(id: number, epCount = 1): MovieItem {
  const videos = Array.from({ length: epCount }, (_, i) => ({
    name: `E${String(i + 1).padStart(2, '0')}.mp4`,
    path: `/movies/${id}/ep${i + 1}.mp4`,
    size: 1000,
  }));
  return {
    movie_id: id,
    library_id: 'lib_1',
    category: epCount > 1 ? 'series' : 'movie',
    folder_path: `/movies/${id}`,
    title: `Film ${id}`,
    original_title: `Film ${id}`,
    year: '2025',
    rating: 8.5,
    runtime_min: 110,
    plot: '',
    genres: [],
    director: '',
    actors: [],
    has_nfo: true,
    poster_url: `/api/v1/movies/${id}/poster`,
    fanart_url: `/api/v1/movies/${id}/fanart`,
    videos,
    episode_count: epCount,
    file_size: 1000 * epCount,
    watch: { video_path: '', position_sec: 0, duration_sec: 0, percent: 0, completed: false, last_watched_at: '' },
  };
}

function makePlaylistItem(movieId: number, epIdx = 0): PlaylistItem {
  return {
    item_id: `pl-${movieId}-${epIdx}`,
    media_kind: 'movie',
    media_id: movieId,
    episode_index: epIdx,
    title: `Film ${movieId}`,
    subtitle: '🎥 电影',
    video_path: `/movies/${movieId}/ep${epIdx + 1}.mp4`,
    thumb_url: `/api/v1/movies/${movieId}/poster`,
    created_at: '2026-12-15T00:00:00Z',
  };
}

describe('movie card links & click routing', () => {
  it('builds consistent hash links for detail and direct playback', () => {
    expect(movieDetailHref(42)).toBe('#/movies?movieId=42');
    expect(moviePlayHref(42)).toBe('#/movies?movieId=42&play=1');
    expect(moviePlayHref(42, 0)).toBe('#/movies?movieId=42&play=1');
    expect(moviePlayHref(42, 3)).toBe('#/movies?movieId=42&play=1&ep=3');
  });

  it('intercepts only unmodified left-clicks so middle/Ctrl/right clicks keep native new-tab behavior', () => {
    expect(isPlainLeftClick({ button: 0, ctrlKey: false, metaKey: false, shiftKey: false, altKey: false })).toBe(true);
    expect(isPlainLeftClick({ button: 1, ctrlKey: false, metaKey: false, shiftKey: false, altKey: false })).toBe(false);
    expect(isPlainLeftClick({ button: 2, ctrlKey: false, metaKey: false, shiftKey: false, altKey: false })).toBe(false);
    expect(isPlainLeftClick({ button: 0, ctrlKey: true, metaKey: false, shiftKey: false, altKey: false })).toBe(false);
    expect(isPlainLeftClick({ button: 0, ctrlKey: false, metaKey: true, shiftKey: false, altKey: false })).toBe(false);
    expect(isPlainLeftClick({ button: 0, ctrlKey: false, metaKey: false, shiftKey: true, altKey: false })).toBe(false);
  });
});

describe('context list auto-queue & merged playlist ordering', () => {
  it('deduplicates, drops invalid ids, and caps large lists around the clicked target', () => {
    const all = Array.from({ length: 100 }, (_, i) => makeMovie(i + 1));
    const target = all[69]; // movie_id = 70
    const queued = buildContextQueueMovies(target, [...all, target, makeMovie(-1)], 60);

    expect(queued).toHaveLength(60);
    expect(queued.some((m) => m.movie_id === 70)).toBe(true);
    expect(queued.some((m) => m.movie_id <= 0)).toBe(false);
    // Target stays within the window with both previous and following items preserved
    const pos = queued.findIndex((m) => m.movie_id === 70);
    expect(pos).toBeGreaterThan(0);
    expect(pos).toBeLessThan(queued.length - 1);
  });

  it('preserves natural playlist position when playing a movie inside an actor or filtered queue', () => {
    const m3 = makeMovie(3);
    const playlist = [makePlaylistItem(1), makePlaylistItem(2), makePlaylistItem(3), makePlaylistItem(4)];

    const entries = buildMergedPlayEntries(m3, playlist);
    expect(entries.map((e) => e.key)).toEqual(['movie:1:0', 'movie:2:0', 'movie:3:0', 'movie:4:0']);
  });

  it('expands a multi-episode active series in-place inside the playlist', () => {
    const series = makeMovie(20, 3);
    const playlist = [makePlaylistItem(10), makePlaylistItem(20, 0), makePlaylistItem(30)];

    const entries = buildMergedPlayEntries(series, playlist);
    expect(entries.map((e) => e.key)).toEqual([
      'movie:10:0',
      'movie:20:0',
      'movie:20:1',
      'movie:20:2',
      'movie:30:0',
    ]);
  });

  it('prepends active movie episodes when active movie is not in the playlist', () => {
    const solo = makeMovie(99, 2);
    const playlist = [makePlaylistItem(1), makePlaylistItem(2)];

    const entries = buildMergedPlayEntries(solo, playlist);
    expect(entries.map((e) => e.key)).toEqual(['movie:99:0', 'movie:99:1', 'movie:1:0', 'movie:2:0']);
  });
});

describe('shell tab reset signal', () => {
  it('increments tabResetSeq and records lastResetTab when clicking an already active tab', () => {
    setActivePinia(createPinia());
    const shell = useShellStore();
    expect(shell.tabResetSeq).toBe(0);

    shell.requestTabReset('movies');
    expect(shell.tabResetSeq).toBe(1);
    expect(shell.lastResetTab).toBe('movies');

    shell.requestTabReset('movies');
    expect(shell.tabResetSeq).toBe(2);
    expect(shell.lastResetTab).toBe('movies');
  });
});

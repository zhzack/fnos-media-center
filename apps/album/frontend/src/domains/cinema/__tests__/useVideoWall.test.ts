import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { MovieItem } from '@/types';

function makeMovie(id: number, title = `Movie ${id}`): MovieItem {
  return {
    movie_id: id,
    library_id: 'lib_1',
    category: 'movie',
    folder_path: `/movies/${id}`,
    title,
    original_title: title,
    year: '2025',
    rating: 8.0,
    runtime_min: 100,
    plot: '',
    genres: [],
    director: '',
    actors: [],
    has_nfo: true,
    poster_url: `/api/v1/movies/${id}/poster`,
    fanart_url: `/api/v1/movies/${id}/fanart`,
    videos: [{ name: `${title}.mp4`, path: `/movies/${id}/video.mp4`, size: 1024 }],
    episode_count: 1,
    file_size: 1024,
    watch: { video_path: '', position_sec: 0, duration_sec: 0, percent: 0, completed: false, last_watched_at: '' },
  };
}

function createMemoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() {
      return data.size;
    },
    clear() {
      data.clear();
    },
    getItem(key: string) {
      return data.has(key) ? data.get(key)! : null;
    },
    key(index: number) {
      return Array.from(data.keys())[index] ?? null;
    },
    removeItem(key: string) {
      data.delete(key);
    },
    setItem(key: string, value: string) {
      data.set(key, String(value));
    },
  };
}

describe('useVideoWall session lifecycle & dblclick policy', () => {
  beforeEach(() => {
    vi.resetModules();
    Object.defineProperty(globalThis, 'localStorage', {
      value: createMemoryStorage(),
      configurable: true,
      writable: true,
    });
  });

  it('never persists split slots to localStorage and cleans legacy ghost slots on load', async () => {
    globalThis.localStorage.setItem(
      'spatial_album_player_split_v2',
      JSON.stringify({
        slots: [{ id: 'ghost1', movieId: 99, epIdx: 0, title: 'Ghost' }],
        tree: { kind: 'split', dir: 'h', ratio: 0.5, a: { kind: 'leaf', slotId: 'main' }, b: { kind: 'leaf', slotId: 'ghost1' } },
        preset: 'grid',
        manual: true,
      }),
    );

    const mod = await import('@/domains/cinema/composables/useVideoWall');
    const wall = mod.useVideoWall();

    // Legacy preset is preserved, but ghost slots MUST NOT resurrect
    expect(wall.preset.value).toBe('grid');
    expect(wall.slots.value).toEqual([]);
    expect(wall.isSplit.value).toBe(false);
    expect(globalThis.localStorage.getItem('spatial_album_player_split_v2')).toBeNull();

    // Adding a slot stays in memory only and does not serialize slot items to storage
    const added = wall.addSlot(makeMovie(10), 0);
    expect(added).not.toBeNull();
    expect(wall.isSplit.value).toBe(true);
    expect(globalThis.localStorage.getItem('spatial_album_player_split_v2')).toBeNull();
    expect(globalThis.localStorage.getItem('spatial_album_player_split_preset_v1')).toBe('grid');
  });

  it('clears all extra panes and resets solo/active/manual state via resetSessionSplit', async () => {
    const mod = await import('@/domains/cinema/composables/useVideoWall');
    const wall = mod.useVideoWall();

    const s1 = wall.addSlot(makeMovie(11), 0)!;
    wall.toggleSolo(s1.id);
    wall.setSplitRatio('root', 0.4);
    expect(wall.isSplit.value).toBe(true);
    expect(wall.soloId.value).toBe(s1.id);
    expect(wall.activeId.value).toBe(s1.id);
    expect(wall.manual.value).toBe(true);

    mod.resetSessionSplit();

    expect(wall.slots.value).toEqual([]);
    expect(wall.isSplit.value).toBe(false);
    expect(wall.soloId.value).toBe('');
    expect(wall.activeId.value).toBe(mod.MAIN_SLOT_ID);
    expect(wall.manual.value).toBe(false);
  });

  it('routes double-click to fullscreen in single screen and solo zoom in split screen', async () => {
    const mod = await import('@/domains/cinema/composables/useVideoWall');
    expect(mod.resolveDblclickMode(false)).toBe('fullscreen');
    expect(mod.resolveDblclickMode(true)).toBe('solo');

    const wall = mod.useVideoWall();
    // Single-screen toggleSolo must be a no-op
    wall.toggleSolo(mod.MAIN_SLOT_ID);
    expect(wall.soloId.value).toBe('');

    // Split-screen toggleSolo toggles cleanly
    wall.addSlot(makeMovie(22), 0);
    wall.toggleSolo(mod.MAIN_SLOT_ID);
    expect(wall.soloId.value).toBe(mod.MAIN_SLOT_ID);
    wall.toggleSolo(mod.MAIN_SLOT_ID);
    expect(wall.soloId.value).toBe('');
  });
});

import { beforeEach, describe, expect, it } from 'vitest';
import type { SubtitleMeta } from '@/types';
import {
  readHardsubMovieIds,
  shouldTriggerAutoSubtitle,
  writeHardsubMovieIds,
} from '@/domains/cinema/composables/useOnlineSubtitles';

function makeMeta(overrides: Partial<SubtitleMeta> = {}): SubtitleMeta {
  return {
    status: 'embedded_bitmap_only',
    bitmap_count: 14,
    bitmap_zh_count: 2,
    audio_langs: ['eng'],
    is_chinese_audio: false,
    hardsub_hint: false,
    should_auto_fetch: true,
    default_query: 'Oppenheimer 2023',
    reason: 'bitmap only',
    ...overrides,
  };
}

function createMemoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() { return data.size; },
    clear() { data.clear(); },
    getItem(k: string) { return data.has(k) ? data.get(k)! : null; },
    key(i: number) { return Array.from(data.keys())[i] ?? null; },
    removeItem(k: string) { data.delete(k); },
    setItem(k: string, v: string) { data.set(k, String(v)); },
  };
}

describe('useOnlineSubtitles auto-match guard & hardsub persistence', () => {
  beforeEach(() => {
    Object.defineProperty(globalThis, 'localStorage', {
      value: createMemoryStorage(),
      configurable: true,
      writable: true,
    });
  });

  it('triggers auto-match when local text subs are absent or foreign-only embedded, not hardsub, and server allows', () => {
    expect(shouldTriggerAutoSubtitle(0, makeMeta(), false)).toBe(true);
    expect(shouldTriggerAutoSubtitle(1, makeMeta(), false)).toBe(false);
    expect(shouldTriggerAutoSubtitle(2, makeMeta({ status: 'embedded_text', should_auto_fetch: true }), false)).toBe(true);
    expect(shouldTriggerAutoSubtitle(2, makeMeta({ status: 'embedded_text', should_auto_fetch: false }), false)).toBe(false);
    expect(shouldTriggerAutoSubtitle(0, makeMeta(), true)).toBe(false);
    expect(shouldTriggerAutoSubtitle(0, makeMeta({ status: 'likely_hardsub', should_auto_fetch: false }), false)).toBe(false);
    expect(shouldTriggerAutoSubtitle(0, null, false)).toBe(false);
  });

  it('persists and deduplicates user-marked hardsub movie ids in localStorage', () => {
    expect(readHardsubMovieIds()).toEqual([]);
    writeHardsubMovieIds([43, 12, 43, -1]);
    expect(readHardsubMovieIds()).toEqual([43, 12]);
  });
});

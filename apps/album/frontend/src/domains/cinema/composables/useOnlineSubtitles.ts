import { ref, type Ref } from 'vue';
import { movieApi } from '../../../api/movieApi';
import type { OnlineSubtitleCandidate, SubtitleMeta, SubtitleTrack } from '../../../types';

const HARDSUB_STORAGE_KEY = 'spatial_album_hardsub_movies_v1';

function getStorage(): Storage | null {
  try {
    return typeof globalThis !== 'undefined' && 'localStorage' in globalThis ? globalThis.localStorage : null;
  } catch {
    return null;
  }
}

export function readHardsubMovieIds(): number[] {
  const store = getStorage();
  if (!store) return [];
  try {
    const raw = JSON.parse(store.getItem(HARDSUB_STORAGE_KEY) || '[]');
    return Array.isArray(raw) ? raw.map(Number).filter((n) => Number.isInteger(n) && n > 0) : [];
  } catch {
    return [];
  }
}

export function writeHardsubMovieIds(ids: number[]): void {
  const store = getStorage();
  if (!store) return;
  try {
    store.setItem(HARDSUB_STORAGE_KEY, JSON.stringify(Array.from(new Set(ids)).slice(-500)));
  } catch {
    /* ignore storage errors */
  }
}

export function shouldTriggerAutoSubtitle(
  localCount: number,
  meta: SubtitleMeta | null | undefined,
  markedHardsub: boolean,
): boolean {
  if (markedHardsub || !meta?.should_auto_fetch) return false;
  if (localCount > 0 && meta.status !== 'embedded_text') return false;
  return true;
}

export function useOnlineSubtitles(opts: {
  mediaKind: () => 'movie' | 'photo' | undefined;
  mediaId: () => number | undefined;
  episodeIndex: () => number;
  subtitles: Ref<SubtitleTrack[]>;
  selectedSubPath: Ref<string>;
  lastSubPath: Ref<string>;
  onFeedback: (msg: string, kind?: 'ok' | 'warn' | 'error' | 'info') => void;
}) {
  const meta = ref<SubtitleMeta | null>(null);
  const autoMatching = ref(false);
  const searching = ref(false);
  const downloadingUrl = ref('');
  const results = ref<OnlineSubtitleCandidate[]>([]);
  const searchError = ref('');
  const searchQuery = ref('');
  const hardsubIds = ref<number[]>(readHardsubMovieIds());
  let reqSeq = 0;

  function isMarkedHardsub(movieId?: number): boolean {
    const id = movieId ?? opts.mediaId();
    return Boolean(id && hardsubIds.value.includes(id));
  }

  function toggleHardsubMark(): void {
    const id = opts.mediaId();
    if (!id || id <= 0) return;
    if (hardsubIds.value.includes(id)) {
      hardsubIds.value = hardsubIds.value.filter((x) => x !== id);
      writeHardsubMovieIds(hardsubIds.value);
      opts.onFeedback('已取消硬字幕标记，下次无字幕时可自动搜挂', 'info');
    } else {
      hardsubIds.value = [...hardsubIds.value, id];
      writeHardsubMovieIds(hardsubIds.value);
      opts.selectedSubPath.value = '';
      opts.onFeedback('已标记本片为硬字幕（不再自动外挂）', 'ok');
    }
  }

  function resetForNewMedia(): void {
    reqSeq += 1;
    meta.value = null;
    autoMatching.value = false;
    searching.value = false;
    downloadingUrl.value = '';
    results.value = [];
    searchError.value = '';
    searchQuery.value = '';
  }

  async function maybeAutoMatch(nextMeta?: SubtitleMeta | null): Promise<void> {
    meta.value = nextMeta || null;
    if (nextMeta?.default_query) searchQuery.value = nextMeta.default_query;
    const id = opts.mediaId();
    if (opts.mediaKind() !== 'movie' || !id || id <= 0) return;
    if (!shouldTriggerAutoSubtitle(opts.subtitles.value.length, nextMeta, isMarkedHardsub(id))) return;

    const seq = ++reqSeq;
    autoMatching.value = true;
    try {
      const res = await movieApi.autoMatchSubtitle(id, opts.episodeIndex());
      if (seq !== reqSeq) return;
      if (res.meta) meta.value = res.meta;
      if (res.matched && res.track) {
        opts.subtitles.value = res.items || [res.track];
        opts.selectedSubPath.value = res.track.path;
        opts.lastSubPath.value = res.track.path;
        opts.onFeedback(`💬 已自动挂载在线中文字幕（${res.source_label || '在线匹配'}）`, 'ok');
      }
    } catch {
      /* fail silently on background auto-match; manual search remains available */
    } finally {
      if (seq === reqSeq) autoMatching.value = false;
    }
  }

  async function runOnlineSearch(customQuery?: string): Promise<void> {
    const id = opts.mediaId();
    if (opts.mediaKind() !== 'movie' || !id || id <= 0) return;
    const q = customQuery !== undefined ? customQuery.trim() : searchQuery.value.trim();
    // If query equals default_query, pass empty so backend runs exact file-hash matching too!
    const apiQuery = q && q !== (meta.value?.default_query || '').trim() ? q : '';
    const seq = ++reqSeq;
    searching.value = true;
    searchError.value = '';
    try {
      const res = await movieApi.searchOnlineSubtitles(id, opts.episodeIndex(), apiQuery);
      if (seq !== reqSeq) return;
      results.value = res.items || [];
      if (res.meta) meta.value = res.meta;
      if (!searchQuery.value && res.default_query) searchQuery.value = res.default_query;
      if (!results.value.length) searchError.value = '未找到匹配的在线字幕，可尝试修改关键词（如仅保留英文原名）重搜';
    } catch (err: any) {
      if (seq === reqSeq) searchError.value = `在线搜字幕失败: ${err?.message || '网络异常'}`;
    } finally {
      if (seq === reqSeq) searching.value = false;
    }
  }

  async function mountOnlineCandidate(cand: OnlineSubtitleCandidate): Promise<void> {
    const id = opts.mediaId();
    if (opts.mediaKind() !== 'movie' || !id || id <= 0) return;
    downloadingUrl.value = cand.url;
    searchError.value = '';
    try {
      const res = await movieApi.downloadOnlineSubtitle(id, {
        episode_index: opts.episodeIndex(),
        url: cand.url,
        ext: cand.ext,
        lang: cand.lang,
        source: cand.source,
      });
      opts.subtitles.value = res.items || opts.subtitles.value;
      opts.selectedSubPath.value = res.track.path;
      opts.lastSubPath.value = res.track.path;
      opts.onFeedback(`💬 已下载并挂载字幕：${res.track.label}`, 'ok');
    } catch (err: any) {
      searchError.value = err?.message || '下载挂载失败，请换一条候选';
      opts.onFeedback(searchError.value, 'warn');
    } finally {
      downloadingUrl.value = '';
    }
  }

  return {
    meta,
    autoMatching,
    searching,
    downloadingUrl,
    results,
    searchError,
    searchQuery,
    isMarkedHardsub,
    toggleHardsubMark,
    resetForNewMedia,
    maybeAutoMatch,
    runOnlineSearch,
    mountOnlineCandidate,
  };
}

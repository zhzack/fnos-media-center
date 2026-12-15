import { computed, nextTick, ref, watch, type Ref } from 'vue';
import { movieApi } from '@/api/movieApi';
import type MoviePlayerPage from '@/components/movies/MoviePlayerPage.vue';
import type PhotoQueuePlayerModal from '@/domains/cinema/components/PhotoQueuePlayerModal.vue';
import { buildContextQueueMovies, categoryLabel, type PlayEntry } from '@/components/movies/movieUtils';
import { formatDuration } from '@/composables/useFormat';
import { useOnlineCinema } from './useOnlineCinema';
import { matchLocalEpisodeIndex } from './useOnlineDownloadBridge';
import { prewarmHlsForMovie } from './useHlsPrewarm';
import { resetSessionSplit } from './useVideoWall';
import type { MovieItem, PlaylistItem } from '@/types';

export function buildPlayEntryKey(mediaKind: 'movie' | 'photo', mediaId: number, episodeIndex: number): string {
  return mediaKind === 'photo' ? `photo:${mediaId}` : `movie:${mediaId}:${episodeIndex}`;
}

/**
 * Merge the active movie's episodes with the current playlist while preserving
 * the active movie's position inside the playlist (so Next/Prev traverse
 * actor/filtered lists in natural order instead of jumping back to index 0).
 */
export function buildMergedPlayEntries(
  activeMovie: MovieItem | null,
  playlist: PlaylistItem[],
  lookupMovie?: (movieId: number) => MovieItem | undefined,
): PlayEntry[] {
  const list: PlayEntry[] = [];
  const seen = new Set<string>();
  const m = activeMovie;

  const pushActiveEpisodes = () => {
    if (!m || !(m.videos || []).length) return;
    m.videos.forEach((v, idx) => {
      const key = buildPlayEntryKey('movie', m.movie_id, idx);
      if (seen.has(key)) return;
      seen.add(key);
      list.push({
        key,
        mediaKind: 'movie',
        mediaId: m.movie_id,
        episodeIndex: idx,
        title: m.episode_count > 1 ? `${m.title} · ${v.name}` : m.title,
        movieTitle: m.title,
        subtitle: `${categoryLabel(m.category)} · 当前作品`,
        thumbUrl: m.poster_url,
        videoPath: v.path,
        group: 'episode',
        movie: m,
      });
    });
  };

  const activeInPlaylist = Boolean(
    m && m.movie_id > 0 && playlist.some((item) => item.media_kind === 'movie' && item.media_id === m.movie_id),
  );
  if (!activeInPlaylist) pushActiveEpisodes();

  let activeInserted = !activeInPlaylist;
  for (const item of playlist) {
    if (!activeInserted && m && item.media_kind === 'movie' && item.media_id === m.movie_id) {
      pushActiveEpisodes();
      activeInserted = true;
    }
    const key = buildPlayEntryKey(item.media_kind, item.media_id, item.episode_index || 0);
    if (seen.has(key)) continue;
    seen.add(key);
    list.push({
      key,
      mediaKind: item.media_kind,
      mediaId: item.media_id,
      episodeIndex: item.episode_index || 0,
      title: item.title,
      movieTitle: item.title.split(' · ')[0],
      subtitle: item.subtitle,
      thumbUrl: item.thumb_url,
      videoPath: item.video_path,
      group: 'queue',
      item,
      movie: lookupMovie ? lookupMovie(item.media_id) : undefined,
    });
  }
  return list;
}

const HIDDEN_HISTORY_KEY = 'spatial_album_hidden_history';
const HISTORY_CATEGORY_KEY = 'spatial_album_history_category';
const HISTORY_EXPANDED_KEY = 'spatial_album_history_expanded';
const AUTO_PLAY_NEXT_KEY = 'spatial_album_auto_play_next';
const REPEAT_MODE_KEY = 'spatial_album_repeat_mode';
const SHUFFLE_KEY = 'spatial_album_shuffle';

export interface PlaybackDeps {
  activeMovie: Ref<MovieItem | null>;
  isPlaying: Ref<boolean>;
  activeEpIdx: Ref<number>;
  movies: Ref<MovieItem[]>;
  continueList: Ref<MovieItem[]>;
  activeActor: Ref<string>;
  actorMovies: Ref<MovieItem[]>;
  actorMoviesLoading: Ref<boolean>;
  activeActorPage: Ref<string>;
  actorReturnMovie: Ref<MovieItem | null>;
  activeSubPage: Ref<'' | 'discover' | 'watchlist'>;
  browseScrollY: Ref<number>;
  hideJav: Ref<boolean>;
  defaultAutoPlayNext: Ref<boolean>;
  loadMovies: (reset?: boolean) => Promise<void>;
  loadHistory: () => Promise<void>;
  loadWatchlist: () => Promise<void>;
  saveMoviesBrowseState: () => void;
  clearStageIdle: () => void;
  showToast: (msg: string, kind?: 'ok' | 'error' | 'info' | 'warn', durationMs?: number) => void;
}

export function useCinemaPlayback(deps: PlaybackDeps) {
  const onlineCinema = useOnlineCinema();
  const initialSeekTime = ref(0);
  const curPlayerTime = ref(0);
  const curPlayerDur = ref(0);
  const playlist = ref<PlaylistItem[]>([]);
  const showPlaylistModal = ref(false);
  const activeQueuePhoto = ref<PlaylistItem | null>(null);

  const hiddenHistoryIds = ref<number[]>((() => {
    try {
      const raw = JSON.parse(localStorage.getItem(HIDDEN_HISTORY_KEY) || '[]');
      return Array.isArray(raw) ? raw.map(Number).filter(Number.isFinite) : [];
    } catch { return []; }
  })());
  const historyCategory = ref((() => {
    try { return localStorage.getItem(HISTORY_CATEGORY_KEY) || 'all'; } catch { return 'all'; }
  })());
  const showHiddenHistory = ref(false);
  const historyExpanded = ref((() => {
    try { return localStorage.getItem(HISTORY_EXPANDED_KEY) === '1'; } catch { return false; }
  })());
  const autoPlayNext = ref<boolean>((() => {
    try {
      const raw = localStorage.getItem(AUTO_PLAY_NEXT_KEY);
      return raw === null ? Boolean(deps.defaultAutoPlayNext.value) : raw === '1';
    } catch { return Boolean(deps.defaultAutoPlayNext.value); }
  })());
  const showPlayerPlaylist = ref(false);
  const playlistPinned = ref(false);
  const stageFullscreen = ref(false);
  const repeatMode = ref<'off' | 'all' | 'one'>((() => {
    try {
      const raw = localStorage.getItem(REPEAT_MODE_KEY);
      return raw === 'all' || raw === 'one' ? raw : 'off';
    } catch { return 'off'; }
  })());
  const shuffleEnabled = ref<boolean>((() => {
    try { return localStorage.getItem(SHUFFLE_KEY) === '1'; } catch { return false; }
  })());
  const playHistory = ref<PlayEntry[]>([]);
  const playerPageRef = ref<InstanceType<typeof MoviePlayerPage> | null>(null);
  const photoPlayerRef = ref<InstanceType<typeof PhotoQueuePlayerModal> | null>(null);

  watch(autoPlayNext, (val) => { try { localStorage.setItem(AUTO_PLAY_NEXT_KEY, val ? '1' : '0'); } catch {} });
  watch(repeatMode, (val) => { try { localStorage.setItem(REPEAT_MODE_KEY, val); } catch {} });
  watch(shuffleEnabled, (val) => { try { localStorage.setItem(SHUFFLE_KEY, val ? '1' : '0'); } catch {} });
  watch(hiddenHistoryIds, (val) => { try { localStorage.setItem(HIDDEN_HISTORY_KEY, JSON.stringify(val)); } catch {} });
  watch(historyCategory, (val) => { try { localStorage.setItem(HISTORY_CATEGORY_KEY, val); } catch {} });
  watch(historyExpanded, (val) => { try { localStorage.setItem(HISTORY_EXPANDED_KEY, val ? '1' : '0'); } catch {} });

  const visibleHistory = computed(() =>
    deps.continueList.value.filter(
      (m) =>
        (!deps.hideJav.value || (m.category || 'movie') !== 'jav') &&
        !hiddenHistoryIds.value.includes(m.movie_id) &&
        (historyCategory.value === 'all' || (m.category || 'movie') === historyCategory.value),
    ),
  );
  const hiddenHistoryMovies = computed(() =>
    deps.continueList.value.filter(
      (m) => (!deps.hideJav.value || (m.category || 'movie') !== 'jav') && hiddenHistoryIds.value.includes(m.movie_id),
    ),
  );
  const historyCategories = computed(() => {
    const cats = new Set<string>();
    deps.continueList.value.forEach((m) => {
      const cat = m.category || 'movie';
      if (!deps.hideJav.value || cat !== 'jav') cats.add(cat);
    });
    return Array.from(cats).sort();
  });

  function entryKey(mediaKind: 'movie' | 'photo', mediaId: number, episodeIndex: number): string {
    return buildPlayEntryKey(mediaKind, mediaId, episodeIndex);
  }
  function playlistEntryKey(item: PlaylistItem): string {
    return buildPlayEntryKey(item.media_kind, item.media_id, item.episode_index || 0);
  }
  function entryFromPlaylistItem(item: PlaylistItem): PlayEntry {
    return {
      key: playlistEntryKey(item),
      mediaKind: item.media_kind,
      mediaId: item.media_id,
      episodeIndex: item.episode_index || 0,
      title: item.title,
      movieTitle: item.title.split(' · ')[0],
      subtitle: item.subtitle,
      thumbUrl: item.thumb_url,
      videoPath: item.video_path,
      group: 'queue',
      item,
      movie: deps.movies.value.find((m) => m.movie_id === item.media_id) || undefined,
    };
  }

  const currentKey = computed(() => {
    if (activeQueuePhoto.value) return entryKey('photo', activeQueuePhoto.value.media_id, 0);
    if (deps.activeMovie.value) return entryKey('movie', deps.activeMovie.value.movie_id, deps.activeEpIdx.value);
    return '';
  });

  const currentEntries = computed<PlayEntry[]>(() =>
    buildMergedPlayEntries(
      deps.activeMovie.value,
      playlist.value,
      (id) => deps.movies.value.find((m) => m.movie_id === id),
    ),
  );

  const currentIndex = computed(() => currentEntries.value.findIndex((e) => e.key === currentKey.value));
  const queuePositionLabel = computed(() =>
    currentIndex.value < 0 ? '—' : `${currentIndex.value + 1} / ${currentEntries.value.length}`,
  );
  const repeatLabel = computed(() =>
    repeatMode.value === 'all' ? '🔁 列表循环' : repeatMode.value === 'one' ? '🔂 单项循环' : '↪ 不循环',
  );

  let progressTimer: number | null = null;
  let hashSyncReady = false;
  let isHandlingHashChange = false;
  let lastSyncedViewKey = 'wall';

  function stopProgressTicker() {
    if (progressTimer !== null) {
      clearInterval(progressTimer);
      progressTimer = null;
    }
  }

  async function persistProgress() {
    if (!deps.activeMovie.value || !deps.isPlaying.value) return;
    const m = deps.activeMovie.value;
    const cur = curPlayerTime.value || 0;
    const dur = curPlayerDur.value || 0;
    if (m.source_mode === 'online' || m.movie_id <= 0) {
      await onlineCinema.saveOnlineProgress(deps.activeEpIdx.value, cur, dur);
      return;
    }
    if (cur < 2 && dur <= 0) return;
    const vpath = m.videos?.[deps.activeEpIdx.value]?.path || '';
    try {
      const res: any = await movieApi.saveWatchProgress(m.movie_id, {
        video_path: vpath,
        position_sec: cur,
        duration_sec: dur,
      });
      if (res.watch) {
        m.watch = {
          ...m.watch,
          video_path: vpath,
          position_sec: cur,
          duration_sec: dur,
          percent: dur > 0 ? Math.round((cur / dur) * 1000) / 10 : 0,
          completed: res.watch.completed,
          last_watched_at: res.watch.last_watched_at,
        };
      }
    } catch {}
  }

  function startProgressTicker() {
    stopProgressTicker();
    progressTimer = window.setInterval(persistProgress, 5000);
  }

  function currentMoviesViewKey(): string {
    if (deps.activeMovie.value) return `${deps.isPlaying.value ? 'player' : 'detail'}:${deps.activeMovie.value.movie_id}`;
    if (deps.activeSubPage.value) return `sub:${deps.activeSubPage.value}`;
    if (deps.activeActorPage.value) return `actor:${deps.activeActorPage.value}`;
    return 'wall';
  }

  function syncMoviesHash() {
    if (!hashSyncReady || isHandlingHashChange) return;
    const curHash = window.location.hash || '';
    if (curHash && !curHash.startsWith('#/movies')) return;
    const params = new URLSearchParams();
    if (deps.activeMovie.value) {
      if (deps.activeMovie.value.source_mode === 'online' || deps.activeMovie.value.movie_id <= 0) {
        params.set('online', '1');
      } else {
        params.set('movieId', String(deps.activeMovie.value.movie_id));
      }
      if (deps.isPlaying.value) {
        params.set('play', '1');
        if (deps.activeEpIdx.value > 0) params.set('ep', String(deps.activeEpIdx.value));
      }
    } else if (deps.activeSubPage.value) {
      params.set('sub', deps.activeSubPage.value);
    } else if (deps.activeActorPage.value) {
      params.set('actor', deps.activeActorPage.value);
    }
    const qs = params.toString();
    const nextHash = qs ? `#/movies?${qs}` : '#/movies';
    const nextViewKey = currentMoviesViewKey();
    const shouldPush = nextViewKey !== lastSyncedViewKey;
    lastSyncedViewKey = nextViewKey;
    if (window.location.hash !== nextHash) {
      const url = `${window.location.pathname}${window.location.search}${nextHash}`;
      if (shouldPush) window.history.pushState(null, '', url);
      else window.history.replaceState(null, '', url);
    }
  }

  watch([deps.activeMovie, deps.isPlaying, deps.activeEpIdx, deps.activeActorPage, deps.activeSubPage], () => {
    syncMoviesHash();
  });

  function openMovie(m: MovieItem, autoplay = false, explicitEpIdx?: number, explicitSeekSec?: number) {
    if (m.source_mode === 'online') {
      // If an online history item has since been archived into local library, open local & migrate progress!
      const localMid = m.online_meta?.localMovieId;
      if (localMid && localMid > 0 && m !== onlineCinema.onlineMovie.value) {
        const savedSec = m.watch?.position_sec || m.online_meta?.resumeHint?.positionSec || 0;
        const savedEp = m.online_meta?.resumeHint?.episodeNumber || 0;
        void movieApi.getMovie(localMid).then((detail) => {
          if (detail?.movie) {
            const loc = detail.movie as MovieItem;
            const epI = matchLocalEpisodeIndex(loc, savedEp, m.online_meta?.resumeHint?.episodeIndex || 0);
            openMovie(loc, autoplay, epI, savedSec);
            deps.showToast(`✅「${loc.title}」已在本地片库，已自动以本地原画续播`, 'ok', 3500);
          }
        }).catch(() => {});
        return;
      }
      // If clicked from ContinueWatchingStrip (not yet the active onlineCinema session), boot online session with resumeHint!
      if (m !== onlineCinema.onlineMovie.value) {
        onlineCinema.openOnlineMedia(
          {
            title: m.title,
            originalTitle: m.original_title || '',
            year: m.year || '',
            posterUrl: m.poster_url || '',
            fanartUrl: m.fanart_url || m.poster_url || '',
            mediaType: m.online_meta?.mediaType || 'movie',
            bangumiId: m.online_meta?.bangumiId || '',
            tmdbId: m.online_meta?.tmdbId,
            resumeHint: m.online_meta?.resumeHint,
          },
          { autoPlay: autoplay }
        );
        return;
      }
    }
    if (!deps.activeMovie.value) {
      deps.browseScrollY.value = window.scrollY;
      deps.saveMoviesBrowseState();
    }
    deps.activeMovie.value = m;
    deps.activeActor.value = '';
    deps.actorMovies.value = [];
    const videos = m.videos || [];
    const wPath = m.watch?.video_path || '';
    const foundIdx = wPath ? videos.findIndex((v) => v.path === wPath) : -1;
    let epIdx = 0;
    let resumePos = 0;

    if (explicitEpIdx !== undefined && explicitEpIdx >= 0 && (explicitEpIdx < videos.length || m.source_mode === 'online')) {
      epIdx = explicitEpIdx;
      if (explicitSeekSec !== undefined && explicitSeekSec > 3) resumePos = explicitSeekSec;
      else if (foundIdx === epIdx && (m.watch?.position_sec || 0) > 5 && !m.watch?.completed) resumePos = m.watch.position_sec;
      else if (m.source_mode === 'online' && (m.watch?.position_sec || 0) > 5 && !m.watch?.completed) resumePos = m.watch.position_sec;
    } else if (foundIdx >= 0) {
      if (!m.watch?.completed && (m.watch?.position_sec || 0) > 5) {
        epIdx = foundIdx;
        resumePos = m.watch.position_sec;
      } else if (m.watch?.completed && foundIdx + 1 < videos.length) {
        epIdx = foundIdx + 1;
      } else {
        epIdx = !m.watch?.completed ? foundIdx : 0;
      }
    } else if (explicitSeekSec !== undefined && explicitSeekSec > 3) {
      resumePos = explicitSeekSec;
    }

    deps.activeEpIdx.value = epIdx;
    // Start the HLS build while the user is still on the detail page, so the
    // first play reuses the warm cache instead of spawning a live ffmpeg job.
    void prewarmHlsForMovie(m, epIdx);
    initialSeekTime.value = resumePos;
    curPlayerTime.value = resumePos;
    curPlayerDur.value = m.watch?.duration_sec || 0;
    deps.isPlaying.value = autoplay;
    showPlayerPlaylist.value = true;
    if (autoplay) startProgressTicker();
    syncMoviesHash();
    void nextTick(() => window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior }));
  }

  function playEpisode(idx: number) {
    deps.activeEpIdx.value = idx;
    if (deps.activeMovie.value) void prewarmHlsForMovie(deps.activeMovie.value, idx);
    const m = deps.activeMovie.value;
    const vid = m?.videos?.[idx];
    const vpath = vid?.online_url || vid?.path || `ep:${idx}`;
    const epProg = m?.episode_progress?.[vpath];
    let resumePos = 0;
    if (epProg && epProg.position_sec > 5 && !epProg.completed) {
      resumePos = epProg.position_sec;
    } else if (m && vpath && m.watch?.video_path === vpath && m.watch.position_sec > 5 && !m.watch.completed) {
      resumePos = m.watch.position_sec;
    } else if (m?.source_mode === 'online' && m.online_meta?.resumeHint?.episodeIndex === idx && (m.watch?.position_sec || 0) > 5 && !m.watch?.completed) {
      resumePos = m.watch.position_sec;
    }
    initialSeekTime.value = resumePos;
    curPlayerTime.value = resumePos;
    deps.isPlaying.value = true;
    showPlayerPlaylist.value = true;
    startProgressTicker();
    void nextTick(() => window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior }));
  }

  async function switchOnlineToLocal(localMovie: MovieItem) {
    const curOnline = deps.activeMovie.value;
    const wasPlaying = deps.isPlaying.value;
    const curSec = Math.max(
      0,
      Number((playerPageRef.value as any)?.getCurrentTime?.() || curPlayerTime.value || curOnline?.watch?.position_sec || 0)
    );
    const curDur = Math.max(0, Number(curPlayerDur.value || curOnline?.watch?.duration_sec || 0));
    const curEpNum = curOnline?.videos?.[deps.activeEpIdx.value]?.episode ?? curOnline?.online_meta?.resumeHint?.episodeNumber ?? null;
    const matchedEpIdx = matchLocalEpisodeIndex(localMovie, curEpNum, deps.activeEpIdx.value);
    const localEp = localMovie.videos?.[matchedEpIdx];

    if (localEp?.path && curSec > 2) {
      try {
        await movieApi.saveWatchProgress(localMovie.movie_id, {
          video_path: localEp.path,
          position_sec: curSec,
          duration_sec: curDur,
        });
      } catch {}
    }
    stopProgressTicker();
    onlineCinema.cleanupSession();
    openMovie(localMovie, wasPlaying, matchedEpIdx, curSec);
    void deps.loadMovies(true);
    void deps.loadHistory();
    deps.showToast(
      `🎉 本地已下载入库！已无缝切换本地原画${wasPlaying && curSec > 3 ? `并从 ${formatDuration(curSec)} 续播` : ''}`,
      'ok',
      4800
    );
  }

  async function openMovieById(movieId: number) {
    const existing = [...deps.movies.value, ...deps.continueList.value].find((x) => x.movie_id === movieId);
    if (existing) return openMovie(existing, false);
    try {
      const detail = await movieApi.getMovie(movieId);
      if (detail?.movie) openMovie(detail.movie, false);
      else deps.showToast('未在当前媒体库找到该本地影片', 'warn');
    } catch {
      deps.showToast('打开本地影片失败', 'error');
    }
  }

  /**
   * Closing the first pane hands the stage to another pane's film: the page has
   * to switch films, not just drop a tile, because the main area *is* the page.
   * Straight to playing — the viewer was already watching this film next door.
   */
  async function promotePane(movieId: number, epIdx: number) {
    const known = [...deps.movies.value, ...deps.continueList.value].find((x) => x.movie_id === movieId);
    if (known) return openMovie(known, true, epIdx);
    try {
      const detail = await movieApi.getMovie(movieId);
      if (detail?.movie) openMovie(detail.movie, true, epIdx);
      else deps.showToast('未在当前媒体库找到该本地影片', 'warn');
    } catch {
      deps.showToast('切换到该分屏失败', 'error');
    }
  }

  async function showActorMovies(name: string) {
    const actor = name.trim();
    if (!actor) return;
    deps.activeActor.value = actor;
    deps.actorMovies.value = [];
    deps.actorMoviesLoading.value = true;
    try {
      const matched: MovieItem[] = [];
      let curOff = 0;
      for (let page = 0; page < 10; page++) {
        const res = await movieApi.getMovies({
          library_id: 'all', category: '', scrape_status: 'all', query: actor, offset: String(curOff), limit: '120',
        });
        const list = (res.movies || []) as MovieItem[];
        matched.push(...list.filter((m) => (m.actors || []).includes(actor)));
        if (!res.has_more || !list.length) break;
        curOff += list.length;
      }
      deps.actorMovies.value = matched;
    } catch (err: any) {
      deps.showToast(`加载「${actor}」的作品失败: ${err.message}`, 'error');
    } finally {
      deps.actorMoviesLoading.value = false;
    }
  }

  function openActorPage(actorName: string, fromMovie: MovieItem | null = null) {
    const clean = actorName.trim();
    if (!clean) return;
    deps.actorReturnMovie.value = fromMovie;
    if (deps.activeMovie.value) {
      stopProgressTicker();
      resetSessionSplit();
      deps.activeMovie.value = null;
      deps.isPlaying.value = false;
    }
    deps.activeActorPage.value = clean;
    void nextTick(() => window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior }));
  }

  function backFromActorPage() {
    deps.activeActorPage.value = '';
    const ret = deps.actorReturnMovie.value;
    deps.actorReturnMovie.value = null;
    if (ret) return openMovie(ret, false);
    void nextTick(() => window.scrollTo({ top: deps.browseScrollY.value, behavior: 'instant' as ScrollBehavior }));
  }

  async function closeMovie() {
    stopProgressTicker();
    await persistProgress();
    resetSessionSplit();
    deps.activeMovie.value = null;
    deps.isPlaying.value = false;
    await deps.loadMovies(true);
    await deps.loadHistory();
    await nextTick();
    window.scrollTo({ top: deps.browseScrollY.value, behavior: 'instant' as ScrollBehavior });
  }

  async function showMovieDetails() {
    stopProgressTicker();
    await persistProgress();
    resetSessionSplit();
    deps.isPlaying.value = false;
    void deps.loadHistory();
    void nextTick(() => window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior }));
  }

  async function resetToWallHome() {
    stopProgressTicker();
    if (deps.activeMovie.value && deps.isPlaying.value) {
      await persistProgress();
    }
    resetSessionSplit();
    activeQueuePhoto.value = null;
    deps.activeMovie.value = null;
    deps.isPlaying.value = false;
    deps.activeActor.value = '';
    deps.actorMovies.value = [];
    deps.activeActorPage.value = '';
    deps.actorReturnMovie.value = null;
    deps.activeSubPage.value = '';
    syncMoviesHash();
    await nextTick();
    window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior });
  }

  function openSubPage(page: 'discover' | 'watchlist') {
    deps.activeActorPage.value = '';
    deps.actorReturnMovie.value = null;
    if (deps.activeMovie.value) {
      stopProgressTicker();
      resetSessionSplit();
      deps.activeMovie.value = null;
      deps.isPlaying.value = false;
    }
    deps.activeSubPage.value = page;
    if (page === 'watchlist') void deps.loadWatchlist();
    void nextTick(() => window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior }));
  }

  async function loadPlaylist() {
    try { playlist.value = (await movieApi.getPlaylist()).items || []; } catch {}
  }

  function pushHistory(entry: PlayEntry) {
    const last = playHistory.value[playHistory.value.length - 1];
    if (last?.key !== entry.key) {
      playHistory.value = [...playHistory.value.filter((e) => e.key !== entry.key), entry].slice(-100);
    }
  }

  async function findMovieForEntry(entry: PlayEntry): Promise<MovieItem | null> {
    if (entry.movie && entry.movie.movie_id === entry.mediaId) return entry.movie;
    const cached = [deps.activeMovie.value, ...deps.movies.value, ...deps.actorMovies.value, ...deps.continueList.value].find(
      (m) => m && m.movie_id === entry.mediaId,
    );
    if (cached) return cached;
    try {
      const res = await movieApi.getMovies({ library_id: 'all', category: '', scrape_status: 'all', query: entry.movieTitle || entry.title, limit: '120' });
      return ((res.movies || []) as MovieItem[]).find((m) => m.movie_id === entry.mediaId) || null;
    } catch { return null; }
  }

  async function playEntry(entry: PlayEntry, recordHistory = true) {
    if (!entry) return;
    if (recordHistory) pushHistory(entry);
    if (entry.mediaKind === 'photo') {
      stopProgressTicker();
      const item = entry.item || playlist.value.find((x) => x.media_kind === 'photo' && x.media_id === entry.mediaId);
      if (!item) return deps.showToast('未找到该视频，可能已被移出待播清单', 'warn');
      deps.activeMovie.value = null;
      activeQueuePhoto.value = item;
      deps.isPlaying.value = true;
      return;
    }
    const m = await findMovieForEntry(entry);
    if (!m) return deps.showToast('未找到该影片，可能已被删除', 'warn');
    activeQueuePhoto.value = null;
    deps.activeMovie.value = m;
    deps.activeActor.value = '';
    deps.actorMovies.value = [];
    playEpisode(entry.episodeIndex || 0);
  }

  function nextEntry(manual = false): PlayEntry | null {
    const list = currentEntries.value;
    if (!list.length) return null;
    if (shuffleEnabled.value) {
      const candidates = list.filter((e) => e.key !== currentKey.value);
      const pool = candidates.length ? candidates : repeatMode.value === 'all' || manual ? list : [];
      return pool.length ? pool[Math.floor(Math.random() * pool.length)] : null;
    }
    const idx = currentIndex.value;
    if (idx < 0) return list[0];
    if (idx + 1 < list.length) return list[idx + 1];
    return repeatMode.value === 'all' ? list[0] : null;
  }

  function prevEntry(): PlayEntry | null {
    const hist = playHistory.value;
    const curIdx = hist.findIndex((e) => e.key === currentKey.value);
    if (curIdx > 0) return hist[curIdx - 1];
    const list = currentEntries.value;
    if (!list.length) return null;
    const idx = currentIndex.value;
    if (idx > 0) return list[idx - 1];
    return repeatMode.value === 'all' ? list[list.length - 1] : null;
  }

  async function playNext(manual = true) {
    const entry = nextEntry(manual);
    if (entry) await playEntry(entry);
  }

  async function playPrev() {
    const entry = prevEntry();
    if (entry) await playEntry(entry);
  }

  function onPlayerTimeUpdate(cur: number, dur: number) {
    curPlayerTime.value = cur;
    curPlayerDur.value = dur;
  }

  function onPlayerPause(cur: number, dur: number) {
    curPlayerTime.value = cur;
    curPlayerDur.value = dur;
    void persistProgress();
    deps.clearStageIdle();
  }

  async function onPlayerEnded(dur: number) {
    curPlayerTime.value = dur;
    curPlayerDur.value = dur;
    await persistProgress();
    if (repeatMode.value === 'one') {
      const player = deps.activeMovie.value ? playerPageRef.value : photoPlayerRef.value;
      player?.seekTo(0);
      player?.play();
      return;
    }
    if (!autoPlayNext.value) return;
    const next = nextEntry(false);
    if (next) await playEntry(next);
  }

  async function addMovieToQueue(m: MovieItem, epIdx: number = 0) {
    const v = m.videos?.[epIdx];
    try {
      const res = await movieApi.addToPlaylist({
        media_kind: 'movie', media_id: m.movie_id, episode_index: epIdx,
        title: m.episode_count > 1 && v ? `${m.title} · ${v.name}` : m.title,
        subtitle: categoryLabel(m.category), video_path: v?.path || '', thumb_url: m.poster_url,
      });
      playlist.value = res.items || [];
      deps.showToast('已加入待播清单', 'ok');
    } catch (err: any) {
      deps.showToast('加入待播清单失败: ' + err.message, 'error');
    }
  }

  async function enqueueMovies(list: MovieItem[], allEpisodes = false, clear = false) {
    if (!list.length) return;
    try {
      if (clear) {
        await movieApi.clearPlaylist();
        playlist.value = [];
      }
      let items: any[] = playlist.value;
      for (const m of list) {
        const eps = allEpisodes && m.videos?.length ? m.videos.map((_, i) => i) : [0];
        for (const ep of eps) {
          const v = m.videos?.[ep];
          const res = await movieApi.addToPlaylist({
            media_kind: 'movie', media_id: m.movie_id, episode_index: ep,
            title: m.episode_count > 1 && v ? `${m.title} · ${v.name}` : m.title,
            subtitle: categoryLabel(m.category), video_path: v?.path || '', thumb_url: m.poster_url,
          });
          items = res.items || items;
        }
      }
      playlist.value = items as PlaylistItem[];
    } catch (err: any) {
      deps.showToast('写入待播清单失败: ' + err.message, 'error');
    }
  }

  let contextQueueSyncSeq = 0;

  /**
   * Immediately start playing `targetMovie` (inline player + full detail below)
   * while populating the playlist with the current filtered/actor/group list.
   */
  function playFromList(targetMovie: MovieItem, contextList: MovieItem[], explicitEpIdx?: number) {
    const queued = buildContextQueueMovies(targetMovie, contextList || [], 60);
    if (queued.length > 1) {
      const optimistic: PlaylistItem[] = queued.map((m, idx) => {
        const ep = m.movie_id === targetMovie.movie_id && explicitEpIdx !== undefined ? explicitEpIdx : 0;
        const v = m.videos?.[ep];
        return {
          item_id: `ctx-${m.movie_id}-${ep}-${idx}`,
          media_kind: 'movie',
          media_id: m.movie_id,
          episode_index: ep,
          title: m.episode_count > 1 && v ? `${m.title} · ${v.name}` : m.title,
          subtitle: categoryLabel(m.category),
          video_path: v?.path || '',
          thumb_url: m.poster_url || '',
          created_at: new Date().toISOString(),
        };
      });
      playlist.value = optimistic;
      const seq = ++contextQueueSyncSeq;
      void (async () => {
        try {
          await movieApi.clearPlaylist();
          let items: PlaylistItem[] = [];
          for (const entry of optimistic) {
            if (seq !== contextQueueSyncSeq) return;
            const res = await movieApi.addToPlaylist({
              media_kind: entry.media_kind,
              media_id: entry.media_id,
              episode_index: entry.episode_index,
              title: entry.title,
              subtitle: entry.subtitle,
              video_path: entry.video_path,
              thumb_url: entry.thumb_url,
            });
            items = (res.items || items) as PlaylistItem[];
          }
          if (seq === contextQueueSyncSeq && items.length) {
            playlist.value = items;
          }
        } catch {
          /* keep optimistic in-memory queue usable even if server sync fails */
        }
      })();
      deps.showToast(`已载入当前列表 ${queued.length} 部影片到播放列表`, 'ok', 2200);
    }
    deps.activeActorPage.value = '';
    openMovie(targetMovie, true, explicitEpIdx);
  }

  async function playGroupMovies(list: MovieItem[]) {
    if (!list.length) return;
    playFromList(list[0], list, 0);
  }

  async function movePlaylistItem(index: number, delta: number) {
    const target = index + delta;
    if (index < 0 || target < 0 || target >= playlist.value.length) return;
    const original = playlist.value.slice();
    const reordered = original.slice();
    [reordered[index], reordered[target]] = [reordered[target], reordered[index]];
    playlist.value = reordered;
    try {
      await movieApi.clearPlaylist();
      let items: any[] = [];
      for (const item of reordered) {
        const res = await movieApi.addToPlaylist({
          media_kind: item.media_kind, media_id: item.media_id, episode_index: item.episode_index || 0,
          title: item.title, subtitle: item.subtitle, video_path: item.video_path, thumb_url: item.thumb_url,
        });
        items = res.items || items;
      }
      playlist.value = items as PlaylistItem[];
    } catch (err: any) {
      playlist.value = original;
      deps.showToast('调整顺序失败: ' + err.message, 'error');
    }
  }

  async function removePlaylistItem(itemId: string) {
    try {
      playlist.value = (await movieApi.removeFromPlaylist(itemId)).items || [];
      deps.showToast('已从待播清单移除', 'info');
    } catch (err: any) {
      deps.showToast('移除失败: ' + err.message, 'error');
    }
  }

  async function handleClearPlaylist() {
    if (!playlist.value.length) return;
    await movieApi.clearPlaylist();
    playlist.value = [];
    deps.showToast('已清空待播清单', 'info');
  }

  async function playPlaylistItem(item: PlaylistItem) {
    showPlaylistModal.value = false;
    await playEntry(entryFromPlaylistItem(item));
  }

  async function handleRemoveEpisode(m: MovieItem, epPath: string, _epIdx: number, deleteFile: boolean, applyUpdated: (u: MovieItem) => void) {
    const msg = deleteFile ? `⚠️ 危险操作：确认彻底删除该分集硬盘文件？\n${epPath}` : '确认仅从剧集列表移除该文件条目？（保留硬盘原文件）';
    if (!confirm(msg)) return;
    try {
      const res = await movieApi.removeMovieEpisode(m.movie_id, epPath, deleteFile);
      if (res.movie_deleted) {
        deps.movies.value = deps.movies.value.filter((x) => x.movie_id !== m.movie_id);
        deps.activeMovie.value = null;
        deps.isPlaying.value = false;
        deps.showToast('已删除最后一条分集并移除作品', 'ok');
      } else if (res.movie) {
        applyUpdated(res.movie);
        if (deps.activeEpIdx.value >= res.movie.videos.length) deps.activeEpIdx.value = Math.max(0, res.movie.videos.length - 1);
        deps.showToast(deleteFile ? '已彻底删除该集硬盘文件' : '已从列表移除该分集', 'ok');
      }
      await loadPlaylist();
    } catch (err: any) {
      deps.showToast('操作失败: ' + err.message, 'error');
    }
  }

  async function onMoviesRouteChange() {
    if (!hashSyncReady) return;
    const hash = window.location.hash || '';
    if (hash && !hash.startsWith('#/movies')) return;
    isHandlingHashChange = true;
    try {
      const qIdx = hash.indexOf('?');
      const params = qIdx >= 0 ? new URLSearchParams(hash.slice(qIdx + 1)) : new URLSearchParams();
      const movieIdNum = Number(params.get('movieId') || '');
      const playFlag = params.get('play') === '1';
      const epRaw = params.get('ep');
      const epNum = epRaw !== null && epRaw !== '' && Number.isFinite(Number(epRaw)) ? Number(epRaw) : undefined;
      const actorParam = (params.get('actor') || '').trim();
      const subParam = (params.get('sub') || '').trim();

      if (Number.isFinite(movieIdNum) && movieIdNum > 0) {
        deps.activeActorPage.value = '';
        deps.activeSubPage.value = '';
        if (deps.activeMovie.value?.movie_id === movieIdNum) {
          if (playFlag && !deps.isPlaying.value) playEpisode(epNum ?? deps.activeEpIdx.value);
          else if (!playFlag && deps.isPlaying.value) {
            stopProgressTicker();
            void persistProgress();
            resetSessionSplit();
            deps.isPlaying.value = false;
          } else if (playFlag && deps.isPlaying.value && epNum !== undefined && epNum !== deps.activeEpIdx.value) {
            playEpisode(epNum);
          }
        } else {
          let found =
            deps.movies.value.find((m) => m.movie_id === movieIdNum) ||
            deps.continueList.value.find((m) => m.movie_id === movieIdNum) ||
            deps.actorMovies.value.find((m) => m.movie_id === movieIdNum) ||
            null;
          if (!found) {
            try { found = (await movieApi.getMovie(movieIdNum))?.movie || null; } catch {}
          }
          if (found) openMovie(found, playFlag, epNum);
        }
      } else if (params.get('online') === '1' && deps.activeMovie.value?.source_mode === 'online') {
        if (playFlag && !deps.isPlaying.value) playEpisode(epNum ?? deps.activeEpIdx.value);
        else if (!playFlag && deps.isPlaying.value) deps.isPlaying.value = false;
      } else if (subParam === 'discover' || subParam === 'watchlist') {
        if (deps.activeMovie.value) {
          stopProgressTicker();
          void persistProgress();
          resetSessionSplit();
          deps.activeMovie.value = null;
          deps.isPlaying.value = false;
        }
        deps.activeActorPage.value = '';
        deps.activeSubPage.value = subParam;
      } else if (actorParam) {
        if (deps.activeMovie.value) {
          stopProgressTicker();
          void persistProgress();
          resetSessionSplit();
          deps.activeMovie.value = null;
          deps.isPlaying.value = false;
        }
        deps.activeSubPage.value = '';
        deps.activeActorPage.value = actorParam;
      } else {
        if (deps.activeMovie.value) {
          stopProgressTicker();
          void persistProgress();
          resetSessionSplit();
          deps.activeMovie.value = null;
          deps.isPlaying.value = false;
          void nextTick(() => window.scrollTo({ top: deps.browseScrollY.value, behavior: 'instant' as ScrollBehavior }));
        }
        if (deps.activeSubPage.value) deps.activeSubPage.value = '';
        if (deps.activeActorPage.value) {
          deps.activeActorPage.value = '';
          deps.actorReturnMovie.value = null;
        }
      }
      lastSyncedViewKey = currentMoviesViewKey();
      await nextTick();
    } finally {
      isHandlingHashChange = false;
    }
  }

  async function restoreRouteFromHash(): Promise<boolean> {
    const hash = window.location.hash || '';
    const qIdx = hash.indexOf('?');
    if (qIdx < 0) return false;
    const params = new URLSearchParams(hash.slice(qIdx + 1));
    const movieIdNum = Number(params.get('movieId') || '');
    const playFlag = params.get('play') === '1';
    const epRaw = params.get('ep');
    const epNum = epRaw !== null && epRaw !== '' && Number.isFinite(Number(epRaw)) ? Number(epRaw) : undefined;
    const actorParam = (params.get('actor') || '').trim();
    const subParam = (params.get('sub') || '').trim();
    if (Number.isFinite(movieIdNum) && movieIdNum > 0) {
      try {
        const detail = await movieApi.getMovie(movieIdNum);
        if (detail?.movie) {
          openMovie(detail.movie, playFlag, epNum);
          return true;
        }
      } catch {}
    } else if (subParam === 'discover' || subParam === 'watchlist') {
      deps.activeSubPage.value = subParam;
      return true;
    } else if (actorParam) {
      deps.activeActorPage.value = actorParam;
      return true;
    }
    return false;
  }

  function markRouteSyncReady() {
    lastSyncedViewKey = currentMoviesViewKey();
    hashSyncReady = true;
  }

  return {
    initialSeekTime, curPlayerTime, curPlayerDur, playlist, showPlaylistModal,
    activeQueuePhoto, hiddenHistoryIds, historyCategory, showHiddenHistory,
    historyExpanded, autoPlayNext, showPlayerPlaylist, playlistPinned,
    stageFullscreen, repeatMode, shuffleEnabled, playHistory, playerPageRef,
    photoPlayerRef, visibleHistory, hiddenHistoryMovies, historyCategories,
    currentKey, currentEntries, queuePositionLabel, repeatLabel,
    stopProgressTicker, loadPlaylist, openMovie, playEpisode, openMovieById, promotePane, switchOnlineToLocal,
    showActorMovies, openActorPage, backFromActorPage, closeMovie, resetToWallHome,
    showMovieDetails, openSubPage, onPlayerTimeUpdate, onPlayerPause,
    onPlayerEnded, playNext, playPrev, addMovieToQueue, enqueueMovies,
    playFromList, playGroupMovies, movePlaylistItem, removePlaylistItem, handleClearPlaylist,
    playPlaylistItem, handleRemoveEpisode, onMoviesRouteChange,
    restoreRouteFromHash, markRouteSyncReady,
    togglePlayerPlaylist: () => {
      showPlayerPlaylist.value = !showPlayerPlaylist.value;
      playlistPinned.value = showPlayerPlaylist.value;
    },
    cycleRepeatMode: () => {
      const modes: ('off' | 'all' | 'one')[] = ['off', 'all', 'one'];
      repeatMode.value = modes[(modes.indexOf(repeatMode.value) + 1) % modes.length];
      deps.showToast(repeatLabel.value, 'info');
    },
    toggleShuffle: () => {
      shuffleEnabled.value = !shuffleEnabled.value;
      deps.showToast(shuffleEnabled.value ? '🔀 随机播放已开启' : '🔀 随机播放已关闭', 'info');
    },
    hideHistory: (m: MovieItem) => {
      if (m.source_mode === 'online' && m.online_meta?.mediaKey) {
        void movieApi.deleteOnlineHistory(m.online_meta.mediaKey).then(() => deps.loadHistory()).catch(() => {});
        deps.showToast('已删除该在线观看记录', 'ok');
        return;
      }
      if (!hiddenHistoryIds.value.includes(m.movie_id)) hiddenHistoryIds.value.push(m.movie_id);
      deps.showToast('已从历史记录移除，播放进度已保留', 'ok');
    },
    restoreHistory: (m: MovieItem) => {
      hiddenHistoryIds.value = hiddenHistoryIds.value.filter((id) => id !== m.movie_id);
    },
    playHistoryMovie: async (m: MovieItem) => {
      if (deps.isPlaying.value) {
        stopProgressTicker();
        await persistProgress();
      }
      openMovie(m, true);
    },
    playMovieDirectly: (m: MovieItem) => openMovie(m, true),
    enqueueAllVisible: async () => {
      if (!deps.movies.value.length) return deps.showToast('当前列表为空', 'info');
      await enqueueMovies(deps.movies.value, false, false);
      deps.showToast(`已把当前列表加入待播（共 ${playlist.value.length} 项）`, 'ok');
    },
    playAllVisible: () => playGroupMovies(deps.movies.value),
    playWholeMovie: async (m: MovieItem) => {
      await enqueueMovies([m], true, false);
      deps.activeMovie.value = m;
      deps.activeActor.value = '';
      deps.actorMovies.value = [];
      playEpisode(0);
      showPlayerPlaylist.value = true;
      deps.showToast('已把本片所有分集加入播放列表', 'ok');
    },
  };
}

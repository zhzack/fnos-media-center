<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue';
import { api } from '../api/client';
import { movieApi } from '../api/movieApi';
import { useInfiniteScroll } from '../composables/useInfiniteScroll';
import { useSettings } from '../composables/useSettings';
import { useToast } from '../composables/useToast';
import type {
  CollectionMissingResult,
  DiscoverItem,
  DownloadRaceItem,
  MovieCandidate,
  MovieDownloadItem,
  MovieItem,
  MovieLibrary,
  PlaylistItem,
  WatchlistItem,
} from '../types';
import ProVideoPlayer from './ProVideoPlayer.vue';
import ContinueWatchingStrip from './movies/ContinueWatchingStrip.vue';
import MovieActorPage from './movies/MovieActorPage.vue';
import MovieCardGrid from './movies/MovieCardGrid.vue';
import MovieDetailPage from './movies/MovieDetailPage.vue';
import MovieDiscoverView from './movies/MovieDiscoverView.vue';
import MovieLibraryModal from './movies/MovieLibraryModal.vue';
import MovieMatchModal from './movies/MovieMatchModal.vue';
import MovieMergeModal from './movies/MovieMergeModal.vue';
import MoviePlayerPage from './movies/MoviePlayerPage.vue';
import MovieReplaceModal from './movies/MovieReplaceModal.vue';
import MoviesSidebar from './movies/MoviesSidebar.vue';
import MoviesToolbar from './movies/MoviesToolbar.vue';
import PlaylistQueueModal from './movies/PlaylistQueueModal.vue';
import { categoryLabel, type PlayEntry } from './movies/movieUtils';
import { pickBestTorrent } from './movies/torrentSmartPick';

const emit = defineEmits<{
  (e: 'open-tasks'): void;
}>();

const { showToast } = useToast();
const { appSettings } = useSettings();

const libraries = ref<MovieLibrary[]>([]);
const movies = ref<MovieItem[]>([]);
const continueList = ref<MovieItem[]>([]);
const genres = ref<string[]>([]);
const years = ref<string[]>([]);
const countries = ref<string[]>([]);
const collections = ref<string[]>([]);
const downloadingItems = ref<MovieDownloadItem[]>([]);
const downloadRaces = ref<DownloadRaceItem[]>([]);
const showReplaceModal = ref(false);
const replaceTarget = ref<MovieItem | null>(null);
const categoryCounts = ref<Record<string, number>>({});
const totalAll = ref(0);
const totalFiltered = ref(0);
const likedCount = ref(0);
const browseScrollY = ref(0);
const activeActorPage = ref('');
const actorReturnMovie = ref<MovieItem | null>(null);
const activeSubPage = ref<'' | 'discover' | 'watchlist'>('');
const watchlist = ref<WatchlistItem[]>([]);
const collectionMissing = ref<CollectionMissingResult | null>(null);
const collectionMissingLoading = ref(false);
const missingDlBusy = ref('');
const showMergeModal = ref(false);
const mergePrimary = ref<MovieItem | null>(null);
const mergeBusy = ref(false);
const mergeCandidatesPool = ref<MovieItem[]>([]);

const HIDDEN_HISTORY_KEY = 'spatial_album_hidden_history';
const HISTORY_CATEGORY_KEY = 'spatial_album_history_category';
const HISTORY_EXPANDED_KEY = 'spatial_album_history_expanded';
const AUTO_PLAY_NEXT_KEY = 'spatial_album_auto_play_next';
const REPEAT_MODE_KEY = 'spatial_album_repeat_mode';
const SHUFFLE_KEY = 'spatial_album_shuffle';

const hiddenHistoryIds = ref<number[]>((() => {
  try {
    const raw = JSON.parse(localStorage.getItem(HIDDEN_HISTORY_KEY) || '[]');
    return Array.isArray(raw) ? raw.map(Number).filter(Number.isFinite) : [];
  } catch {
    return [];
  }
})());
const historyCategory = ref((() => {
  try {
    return localStorage.getItem(HISTORY_CATEGORY_KEY) || 'all';
  } catch {
    return 'all';
  }
})());
const showHiddenHistory = ref(false);
const historyExpanded = ref((() => {
  try {
    return localStorage.getItem(HISTORY_EXPANDED_KEY) === '1';
  } catch {
    return false;
  }
})());

const libraryId = ref('all');
const category = ref('');
const groupBy = ref<string>((() => {
  try {
    return localStorage.getItem('spatial_album_movie_group_by') || 'none';
  } catch {
    return 'none';
  }
})());
const cardDensity = ref<'compact' | 'normal' | 'large' | 'list'>((() => {
  try {
    const v = localStorage.getItem('spatial_album_movie_density') || 'normal';
    return v === 'compact' || v === 'large' || v === 'list' ? v : 'normal';
  } catch {
    return 'normal';
  }
})());
watch(cardDensity, (val) => {
  try {
    localStorage.setItem('spatial_album_movie_density', val);
  } catch {}
});
const scrapeStatus = ref('all');
const watchState = ref('all');
const sortBy = ref('recent');
const genre = ref('');
const year = ref('');
const decade = ref('');
const resolution = ref('');
const dynamicRange = ref('');
const audioSpec = ref('');
const country = ref('');
const collection = ref('');
const query = ref('');
const onlyWatched = ref(false);
const onlyLiked = ref(false);

const offset = ref(0);
const hasMore = ref(false);
const loading = ref(false);
const scanning = ref(false);
const sentinelRef = ref<HTMLElement | null>(null);
const posterBump = ref<Record<number, number>>({});

// 详情弹窗与播放状态
const activeMovie = ref<MovieItem | null>(null);
const activeEpIdx = ref(0);
const isPlaying = ref(false);
const initialSeekTime = ref(0);
const curPlayerTime = ref(0);
const curPlayerDur = ref(0);

// 演员关联作品
const activeActor = ref('');
const actorMovies = ref<MovieItem[]>([]);
const actorMoviesLoading = ref(false);

// 单部刮削与手动匹配弹窗
const scrapingId = ref<number | null>(null);
const showMatchModal = ref(false);
const matchTarget = ref<MovieItem | null>(null);
const matchQuery = ref('');
const matchYear = ref('');
const matchSource = ref('auto');
const matchLoading = ref(false);
const matchApplying = ref(false);
const matchHasSearched = ref(false);
const matchFromCache = ref(false);
const matchCandidates = ref<MovieCandidate[]>([]);
const matchHistory = ref<any[]>([]);

// 目录管理与待播清单状态
const showLibModal = ref(false);
const playlist = ref<PlaylistItem[]>([]);
const showPlaylistModal = ref(false);
const activeQueuePhoto = ref<PlaylistItem | null>(null);

function restoreAutoPlayNext(): boolean {
  try {
    const raw = localStorage.getItem(AUTO_PLAY_NEXT_KEY);
    return raw === null ? Boolean(appSettings.value.video_auto_play_next) : raw === '1';
  } catch {
    return Boolean(appSettings.value.video_auto_play_next);
  }
}

const autoPlayNext = ref(restoreAutoPlayNext());
const showPlayerPlaylist = ref(false);
const playlistPinned = ref(false);
const stageFullscreen = ref(false);
const repeatMode = ref<'off' | 'all' | 'one'>((() => {
  try {
    const raw = localStorage.getItem(REPEAT_MODE_KEY);
    return raw === 'all' || raw === 'one' ? raw : 'off';
  } catch {
    return 'off';
  }
})());
const shuffleEnabled = ref<boolean>((() => {
  try {
    return localStorage.getItem(SHUFFLE_KEY) === '1';
  } catch {
    return false;
  }
})());
const playHistory = ref<PlayEntry[]>([]);
const playerPageRef = ref<InstanceType<typeof MoviePlayerPage> | null>(null);
const photoPlayerRef = ref<InstanceType<typeof ProVideoPlayer> | null>(null);
const organizingId = ref<number | null>(null);

watch(autoPlayNext, (val) => {
  try { localStorage.setItem(AUTO_PLAY_NEXT_KEY, val ? '1' : '0'); } catch {}
});
watch(repeatMode, (val) => {
  try { localStorage.setItem(REPEAT_MODE_KEY, val); } catch {}
});
watch(shuffleEnabled, (val) => {
  try { localStorage.setItem(SHUFFLE_KEY, val ? '1' : '0'); } catch {}
});
watch(hiddenHistoryIds, (val) => {
  try { localStorage.setItem(HIDDEN_HISTORY_KEY, JSON.stringify(val)); } catch {}
});
watch(historyCategory, (val) => {
  try { localStorage.setItem(HISTORY_CATEGORY_KEY, val); } catch {}
});
watch(historyExpanded, (val) => {
  try { localStorage.setItem(HISTORY_EXPANDED_KEY, val ? '1' : '0'); } catch {}
});

const visibleHistory = computed(() =>
  continueList.value.filter(
    (m) =>
      (!appSettings.value.hide_jav || (m.category || 'movie') !== 'jav') &&
      !hiddenHistoryIds.value.includes(m.movie_id) &&
      (historyCategory.value === 'all' || (m.category || 'movie') === historyCategory.value)
  )
);
const hiddenHistoryMovies = computed(() =>
  continueList.value.filter(
    (m) =>
      (!appSettings.value.hide_jav || (m.category || 'movie') !== 'jav') &&
      hiddenHistoryIds.value.includes(m.movie_id)
  )
);
const historyCategories = computed(() => {
  const cats = new Set<string>();
  continueList.value.forEach((m) => {
    const cat = m.category || 'movie';
    if (!appSettings.value.hide_jav || cat !== 'jav') cats.add(cat);
  });
  return Array.from(cats).sort();
});

watch(
  () => appSettings.value.hide_jav,
  (hidden) => {
    if (hidden) {
      if (category.value === 'jav') category.value = '';
      if (historyCategory.value === 'jav') historyCategory.value = 'all';
      if (matchSource.value === 'jav') matchSource.value = 'auto';
      const selectedLib = libraries.value.find((l) => l.library_id === libraryId.value);
      if (selectedLib && selectedLib.category === 'jav') libraryId.value = 'all';
    }
    void loadLibraries();
    void loadMovies(true);
    void loadPlaylist();
  }
);

function entryKey(mediaKind: 'movie' | 'photo', mediaId: number, episodeIndex: number): string {
  return mediaKind === 'photo' ? `photo:${mediaId}` : `movie:${mediaId}:${episodeIndex}`;
}
function movieEntryKey(movieId: number, idx: number): string {
  return entryKey('movie', movieId, idx);
}
function playlistEntryKey(item: PlaylistItem): string {
  return entryKey(item.media_kind, item.media_id, item.episode_index || 0);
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
    movie: movies.value.find((m) => m.movie_id === item.media_id) || undefined,
  };
}

const currentKey = computed(() => {
  if (activeQueuePhoto.value) return entryKey('photo', activeQueuePhoto.value.media_id, 0);
  if (activeMovie.value) return movieEntryKey(activeMovie.value.movie_id, activeEpIdx.value);
  return '';
});

const currentEntries = computed<PlayEntry[]>(() => {
  const list: PlayEntry[] = [];
  const seen = new Set<string>();
  const m = activeMovie.value;
  if (m && (m.videos || []).length) {
    m.videos.forEach((v, idx) => {
      const key = movieEntryKey(m.movie_id, idx);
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
  }
  for (const item of playlist.value) {
    const key = playlistEntryKey(item);
    if (seen.has(key)) continue;
    seen.add(key);
    list.push(entryFromPlaylistItem(item));
  }
  return list;
});

const currentIndex = computed(() => currentEntries.value.findIndex((e) => e.key === currentKey.value));
const queuePositionLabel = computed(() =>
  currentIndex.value < 0 ? '—' : `${currentIndex.value + 1} / ${currentEntries.value.length}`
);
const repeatLabel = computed(() => {
  if (repeatMode.value === 'all') return '🔁 列表循环';
  if (repeatMode.value === 'one') return '🔂 单项循环';
  return '↪ 不循环';
});

let progressTimer: number | null = null;

async function loadLibraries() {
  try {
    const res = await movieApi.getMovieLibraries();
    libraries.value = res.libraries || [];
  } catch {}
}

watch(groupBy, (val) => {
  try {
    localStorage.setItem('spatial_album_movie_group_by', val);
  } catch {}
  if (val !== 'none' && movies.value.length < 120 && hasMore.value) {
    void loadMovies(true);
  }
});

async function loadMovies(reset = false, initialLimit?: number) {
  if (reset) {
    offset.value = 0;
    hasMore.value = false;
  } else if (loading.value || !hasMore.value) {
    return;
  }
  loading.value = true;
  try {
    const baseLim = groupBy.value !== 'none' && offset.value === 0 ? 120 : 40;
    const reqLim = reset && initialLimit ? Math.min(300, Math.max(baseLim, initialLimit)) : baseLim;
    const res = await movieApi.getMovies({
      library_id: libraryId.value,
      category: category.value,
      scrape_status: scrapeStatus.value,
      watch_state: watchState.value,
      sort_by: sortBy.value,
      genre: genre.value,
      year: year.value,
      decade: decade.value,
      resolution: resolution.value,
      dynamic_range: dynamicRange.value,
      audio_spec: audioSpec.value,
      country: country.value,
      collection: collection.value,
      query: query.value,
      only_watched: String(onlyWatched.value),
      only_liked: String(onlyLiked.value),
      offset: String(offset.value),
      limit: String(reqLim),
    });
    const list = res.movies || [];
    if (reset) {
      movies.value = list;
      continueList.value = res.continue_watching || [];
      genres.value = res.genres || [];
      years.value = res.years || [];
      countries.value = res.countries || [];
      collections.value = res.collections || [];
      categoryCounts.value = res.category_counts || {};
      totalAll.value = res.total_all ?? res.total ?? 0;
      totalFiltered.value = res.total ?? list.length;
      likedCount.value = res.liked_count ?? 0;
    } else {
      movies.value.push(...list);
    }
    hasMore.value = Boolean(res.has_more);
    offset.value = res.next_offset ?? movies.value.length;
    saveMoviesBrowseState();
  } catch (err: any) {
    showToast('加载影视墙失败: ' + err.message, 'error');
  } finally {
    loading.value = false;
  }
}

async function loadHistory() {
  try {
    const res = await movieApi.getMovies({
      library_id: 'all',
      category: '',
      scrape_status: 'all',
      only_watched: 'true',
      offset: '0',
      limit: '120',
    });
    continueList.value = (res.movies || []) as MovieItem[];
  } catch {}
}

function hideHistory(m: MovieItem) {
  if (!hiddenHistoryIds.value.includes(m.movie_id)) hiddenHistoryIds.value.push(m.movie_id);
  showToast('已从历史记录移除，播放进度已保留', 'ok');
}

function restoreHistory(m: MovieItem) {
  hiddenHistoryIds.value = hiddenHistoryIds.value.filter((id) => id !== m.movie_id);
}

async function playHistoryMovie(m: MovieItem) {
  if (isPlaying.value) {
    stopProgressTicker();
    await persistProgress();
  }
  openMovie(m, true);
}

useInfiniteScroll(sentinelRef, () => !loading.value && hasMore.value, () => loadMovies(false));

async function loadPlaylist() {
  try {
    const res = await movieApi.getPlaylist();
    playlist.value = res.items || [];
  } catch {}
}

async function handleRescan(background: boolean = true) {
  scanning.value = true;
  try {
    const res: any = await movieApi.rescanMovies(undefined, background);
    if (res.queued) {
      showToast('已加入「影视库扫描」后台任务', 'ok');
      emit('open-tasks');
      return;
    }
    showToast(`影视库扫描完成：共 ${res.total_movies || 0} 部作品`, 'ok');
    await loadLibraries();
    await loadMovies(true);
  } catch (err: any) {
    showToast('扫描失败: ' + err.message, 'error');
  } finally {
    scanning.value = false;
  }
}

async function handleBatchScrapeUnscraped() {
  try {
    await movieApi.scrapeBatch({ category: category.value, only_unscraped: true });
    showToast('已发起「批量联网刮削未匹配影片」后台任务', 'ok');
    emit('open-tasks');
  } catch (err: any) {
    showToast('发起批量刮削失败: ' + err.message, 'error');
  }
}

async function handleBackfillMetadata() {
  try {
    const res = await movieApi.backfillMetadata(false);
    if (!res.queued || !res.target_count) {
      showToast('全部已刮削作品均已有地区信息，无需重复补全', 'info', 2800);
      return;
    }
    showToast(`已发起「补全国家地区与系列合集」后台任务（${res.target_count} 部）`, 'ok');
    emit('open-tasks');
  } catch (err: any) {
    showToast('发起补全任务失败: ' + err.message, 'error');
  }
}

async function handleBatchOrganizeJav() {
  try {
    await movieApi.organizeJavBatch({ only_unscraped: false });
    showToast('已发起「JAV 影片批量归档整理」后台任务', 'ok');
    emit('open-tasks');
  } catch (err: any) {
    showToast('发起 JAV 批量整理失败: ' + err.message, 'error');
  }
}

async function handleOrganizeJav(m: MovieItem) {
  organizingId.value = m.movie_id;
  showToast(`正在按番号整理「${m.title}」并生成双规格封面/NFO...`, 'info');
  try {
    const res = await movieApi.organizeJav(m.movie_id);
    if (res.movie) applyUpdatedMovieToLists(res.movie);
    showToast(`整理完成：${res.organize?.code} → ${res.organize?.target_dir}`, 'ok', 4000);
  } catch (err: any) {
    showToast('JAV 单部整理失败: ' + err.message, 'error');
  } finally {
    organizingId.value = null;
  }
}

async function saveEditMovieLib(lid: string, payload: { label: string; root_path: string; category: string }) {
  try {
    await movieApi.updateMovieLibrary(lid, payload);
    showToast('影视库配置已更新', 'ok');
    await loadLibraries();
    await loadMovies(true);
  } catch (err: any) {
    showToast('更新影视库失败: ' + err.message, 'error');
  }
}

async function handleAddMovieLib(payload: { label: string; rootPath: string; category: string }) {
  try {
    await movieApi.addMovieLibrary(payload.label, payload.rootPath, payload.category);
    showToast(`已添加影视库「${payload.label}」，正在扫描...`, 'ok');
    await handleRescan();
  } catch (err: any) {
    showToast('添加失败: ' + err.message, 'error');
  }
}

async function handleDeleteMovieLib(lid: string) {
  if (!confirm('确认从影视墙移除此目录？（不删除硬盘文件）')) return;
  await movieApi.deleteMovieLibrary(lid);
  await loadLibraries();
  await loadMovies(true);
}

function openMovie(m: MovieItem, autoplay = false, explicitEpIdx?: number) {
  if (!activeMovie.value) {
    browseScrollY.value = window.scrollY;
    saveMoviesBrowseState();
  }
  activeMovie.value = m;
  activeActor.value = '';
  actorMovies.value = [];
  const videos = m.videos || [];
  const wPath = m.watch?.video_path || '';
  const foundIdx = wPath ? videos.findIndex((v) => v.path === wPath) : -1;
  let epIdx = 0;
  let resumePos = 0;

  if (explicitEpIdx !== undefined && explicitEpIdx >= 0 && explicitEpIdx < videos.length) {
    epIdx = explicitEpIdx;
    if (foundIdx === epIdx && (m.watch?.position_sec || 0) > 5 && !m.watch?.completed) {
      resumePos = m.watch.position_sec;
    }
  } else if (foundIdx >= 0) {
    if (!m.watch?.completed && (m.watch?.position_sec || 0) > 5) {
      epIdx = foundIdx;
      resumePos = m.watch.position_sec;
    } else if (m.watch?.completed && foundIdx + 1 < videos.length) {
      epIdx = foundIdx + 1;
      resumePos = 0;
    } else {
      epIdx = !m.watch?.completed ? foundIdx : 0;
      resumePos = 0;
    }
  }

  activeEpIdx.value = epIdx;
  initialSeekTime.value = resumePos;
  curPlayerTime.value = resumePos;
  curPlayerDur.value = m.watch?.duration_sec || 0;
  isPlaying.value = autoplay;
  showPlayerPlaylist.value = true;
  if (autoplay) startProgressTicker();
  syncMoviesHash();
  void nextTick(() => window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior }));
}

function playMovieDirectly(m: MovieItem) {
  openMovie(m, true);
}

async function openMovieById(movieId: number) {
  const existing = [...movies.value, ...continueList.value].find((x) => x.movie_id === movieId);
  if (existing) {
    openMovie(existing, false);
    return;
  }
  try {
    const detail = await movieApi.getMovie(movieId);
    if (detail?.movie) {
      openMovie(detail.movie, false);
    } else {
      showToast('未在当前媒体库找到该本地影片', 'warn');
    }
  } catch {
    showToast('打开本地影片失败', 'error');
  }
}

async function showActorMovies(name: string) {
  const actor = name.trim();
  if (!actor) return;
  activeActor.value = actor;
  actorMovies.value = [];
  actorMoviesLoading.value = true;
  try {
    const matched: MovieItem[] = [];
    let curOff = 0;
    for (let page = 0; page < 10; page++) {
      const res = await movieApi.getMovies({
        library_id: 'all',
        category: '',
        scrape_status: 'all',
        query: actor,
        offset: String(curOff),
        limit: '120',
      });
      const list = (res.movies || []) as MovieItem[];
      matched.push(...list.filter((m) => (m.actors || []).includes(actor)));
      if (!res.has_more || !list.length) break;
      curOff += list.length;
    }
    actorMovies.value = matched;
  } catch (err: any) {
    showToast(`加载「${actor}」的作品失败: ${err.message}`, 'error');
  } finally {
    actorMoviesLoading.value = false;
  }
}

function onPlayerTimeUpdate(cur: number, dur: number) {
  curPlayerTime.value = cur;
  curPlayerDur.value = dur;
}

function onPlayerPause(cur: number, dur: number) {
  curPlayerTime.value = cur;
  curPlayerDur.value = dur;
  void persistProgress();
  clearStageIdle();
}

async function onPlayerEnded(dur: number) {
  curPlayerTime.value = dur;
  curPlayerDur.value = dur;
  await persistProgress();
  if (repeatMode.value === 'one') {
    const player = activeMovie.value ? playerPageRef.value : photoPlayerRef.value;
    player?.seekTo(0);
    player?.play();
    return;
  }
  if (!autoPlayNext.value) return;
  const next = nextEntry(false);
  if (next) await playEntry(next);
}

function pushHistory(entry: PlayEntry) {
  const last = playHistory.value[playHistory.value.length - 1];
  if (last?.key === entry.key) return;
  playHistory.value = [...playHistory.value.filter((e) => e.key !== entry.key), entry].slice(-100);
}

async function findMovieForEntry(entry: PlayEntry): Promise<MovieItem | null> {
  if (entry.movie && entry.movie.movie_id === entry.mediaId) return entry.movie;
  const cached = [activeMovie.value, ...movies.value, ...actorMovies.value, ...continueList.value].find(
    (m) => m && m.movie_id === entry.mediaId
  );
  if (cached) return cached;
  try {
    const res = await movieApi.getMovies({
      library_id: 'all',
      category: '',
      scrape_status: 'all',
      query: entry.movieTitle || entry.title,
      limit: '120',
    });
    return ((res.movies || []) as MovieItem[]).find((m) => m.movie_id === entry.mediaId) || null;
  } catch {
    return null;
  }
}

async function playEntry(entry: PlayEntry, recordHistory = true) {
  if (!entry) return;
  if (recordHistory) pushHistory(entry);
  if (entry.mediaKind === 'photo') {
    stopProgressTicker();
    const item =
      entry.item ||
      playlist.value.find((x) => x.media_kind === 'photo' && x.media_id === entry.mediaId);
    if (!item) {
      showToast('未找到该视频，可能已被移出待播清单', 'warn');
      return;
    }
    activeMovie.value = null;
    activeQueuePhoto.value = item;
    isPlaying.value = true;
    return;
  }
  const m = await findMovieForEntry(entry);
  if (!m) {
    showToast('未找到该影片，可能已被删除', 'warn');
    return;
  }
  activeQueuePhoto.value = null;
  activeMovie.value = m;
  activeActor.value = '';
  actorMovies.value = [];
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

function togglePlayerPlaylist() {
  showPlayerPlaylist.value = !showPlayerPlaylist.value;
  playlistPinned.value = showPlayerPlaylist.value;
}

// ---- 全屏鼠标活动与控制栏唤出 ----
let stageIdleTimer: number | null = null;
let stageResizeObserver: ResizeObserver | null = null;
const CONTROLS_ZONE_PX = 150;
let pointerX = 0;
let pointerY = 0;
let pointerDown = false;
let lastFsProbe = 0;

function getStageEl(): HTMLElement | null {
  return document.getElementById('movie-player-stage');
}

function clearStageIdle() {
  if (stageIdleTimer !== null) {
    clearTimeout(stageIdleTimer);
    stageIdleTimer = null;
  }
  getStageEl()?.classList.remove('stage-idle');
}

function stageRect(): DOMRect {
  if (stageFullscreen.value || isImmersiveFullscreen()) {
    return new DOMRect(0, 0, window.innerWidth, window.innerHeight);
  }
  const stage = getStageEl();
  const rect = stage?.getBoundingClientRect();
  if (rect && rect.width > 0 && rect.height > 0) return rect;
  const media = stage?.querySelector('video, .pvp-root') as HTMLElement | null;
  const mrect = media?.getBoundingClientRect();
  return mrect && mrect.width > 0 && mrect.height > 0 ? mrect : new DOMRect(0, 0, 0, 0);
}

function pointerInRect(rect: DOMRect, padX = 0, padY = 0): boolean {
  return (
    pointerX >= rect.left - padX &&
    pointerX <= rect.right + padX &&
    pointerY >= rect.top - padY &&
    pointerY <= rect.bottom + padY
  );
}

function pointerInControlsZone(): boolean {
  const rect = stageRect();
  if (rect.width < 8 || rect.height < 8) return false;
  return pointerY >= rect.bottom - CONTROLS_ZONE_PX && pointerInRect(rect);
}

function pointerInPlaylist(): boolean {
  const pane = getStageEl()?.querySelector('.playlist-pane') as HTMLElement | null;
  return pane ? pointerInRect(pane.getBoundingClientRect(), 2, 8) : false;
}

function isInteracting(): boolean {
  const stage = getStageEl();
  if (stage?.querySelector('.pvp-settings-panel, .pvp-context-menu')) return true;
  return pointerDown || pointerInControlsZone() || pointerInPlaylist();
}

function isImmersiveFullscreen(): boolean {
  const stage = getStageEl();
  if (!stage) return false;
  const fullEl = document.fullscreenElement || (document as any).webkitFullscreenElement;
  if (fullEl && (fullEl === stage || stage.contains(fullEl))) return true;
  if (stage.classList.contains('pvp-web-fullscreen')) return true;
  const box = stage.querySelector('.pvp-root') as HTMLElement | null;
  const rect = box?.getBoundingClientRect();
  return Boolean(rect && rect.width >= window.innerWidth * 0.85 && rect.height >= window.innerHeight * 0.85);
}

function refreshStageFullscreen() {
  const val = isImmersiveFullscreen();
  if (val !== stageFullscreen.value) stageFullscreen.value = val;
}

function markStageActivity() {
  const stage = getStageEl();
  clearStageIdle();
  if (!stage || !(stageFullscreen.value || isImmersiveFullscreen())) return;
  if (isInteracting()) return;
  stageIdleTimer = window.setTimeout(() => {
    stageIdleTimer = null;
    if (!(stageFullscreen.value || isImmersiveFullscreen()) || isInteracting()) return;
    const video = stage.querySelector('video');
    if (video && !video.paused) stage.classList.add('stage-idle');
  }, 4000);
}

function onStagePointerDown(ev: PointerEvent) {
  const stage = getStageEl();
  if (!stage) return;
  lastFsProbe = Date.now();
  refreshStageFullscreen();
  if (!stageFullscreen.value) return;
  const rect = stageRect();
  if (ev.clientX < rect.left || ev.clientX > rect.right || ev.clientY < rect.top || ev.clientY > rect.bottom) return;
  pointerX = ev.clientX;
  pointerY = ev.clientY;
  pointerDown = true;
  clearStageIdle();
  playerPageRef.value?.pokeControls(true);
}

function onStagePointerUp() {
  if (!pointerDown) return;
  pointerDown = false;
  markStageActivity();
  playerPageRef.value?.pokeControls(isInteracting());
}

function onPlayerStageMouseMove(ev: MouseEvent) {
  pointerX = ev.clientX;
  pointerY = ev.clientY;
  const stage = getStageEl();
  if (!stage) return;
  const now = Date.now();
  if (now - lastFsProbe > 200) {
    lastFsProbe = now;
    refreshStageFullscreen();
  }
  markStageActivity();
  playerPageRef.value?.pokeControls(isInteracting());

  const rect = stageRect();
  if (rect.width < 8 || rect.height < 8 || !pointerInRect(rect)) return;
  if (!isImmersiveFullscreen() || playlistPinned.value) return;

  const settingsEl = stage.querySelector('.pvp-settings-panel') as HTMLElement | null;
  if (settingsEl && pointerInRect(settingsEl.getBoundingClientRect(), 8, 8)) return;

  const pane = stage.querySelector('.playlist-pane') as HTMLElement | null;
  if (pane && pointerInRect(pane.getBoundingClientRect(), 2, 8)) {
    showPlayerPlaylist.value = true;
    return;
  }
  if (ev.clientY > rect.bottom - 120) {
    showPlayerPlaylist.value = false;
    return;
  }
  const distance = rect.right - ev.clientX;
  if (distance <= 120) showPlayerPlaylist.value = true;
  else if (distance >= 210) showPlayerPlaylist.value = false;
}

function onFullscreenChange() {
  const fullEl = document.fullscreenElement || (document as any).webkitFullscreenElement;
  refreshStageFullscreen();
  if (fullEl || getStageEl()?.classList.contains('pvp-web-fullscreen')) {
    if (!playlistPinned.value) showPlayerPlaylist.value = false;
  } else {
    clearStageIdle();
    playlistPinned.value = false;
    showPlayerPlaylist.value = true;
  }
}

function setupStageObserver() {
  const stage = getStageEl();
  stageResizeObserver?.disconnect();
  stageResizeObserver = null;
  if (!stage) return;
  stageResizeObserver = new ResizeObserver((entries) => {
    const width = entries[0]?.contentRect.width || 0;
    if (width) stage.classList.toggle('stage-narrow', width < 820);
  });
  stageResizeObserver.observe(stage);
}

watch(
  () => isPlaying.value && Boolean(activeMovie.value),
  async (playing) => {
    if (playing) {
      await nextTick();
      setupStageObserver();
    } else {
      stageResizeObserver?.disconnect();
      stageResizeObserver = null;
      clearStageIdle();
    }
  }
);

watch(stageFullscreen, (val) => {
  const el = getStageEl();
  if (el) el.classList.toggle('stage-fullscreen-active', val);
  if (!val) clearStageIdle();
});

function cycleRepeatMode() {
  const modes: ('off' | 'all' | 'one')[] = ['off', 'all', 'one'];
  repeatMode.value = modes[(modes.indexOf(repeatMode.value) + 1) % modes.length];
  showToast(repeatLabel.value, 'info');
}

function toggleShuffle() {
  shuffleEnabled.value = !shuffleEnabled.value;
  showToast(shuffleEnabled.value ? '🔀 随机播放已开启' : '🔀 随机播放已关闭', 'info');
}

function onPlaylistKeyDown(ev: KeyboardEvent) {
  const target = ev.target as HTMLElement | null;
  if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return;

  if (ev.key === 'Escape' && !showMatchModal.value && !showLibModal.value && !showPlaylistModal.value) {
    const fullEl = document.fullscreenElement || (document as any).webkitFullscreenElement;
    if (fullEl || stageFullscreen.value) return;
    if (activeMovie.value && isPlaying.value) {
      ev.preventDefault();
      void showMovieDetails();
      return;
    }
    if (activeMovie.value && !isPlaying.value) {
      ev.preventDefault();
      void closeMovie();
      return;
    }
    if (activeActorPage.value) {
      ev.preventDefault();
      backFromActorPage();
      return;
    }
  }

  if (!isPlaying.value || (!activeMovie.value && !activeQueuePhoto.value)) return;
  if (ev.key === 'PageDown' || ev.key === 'n' || ev.key === 'N') {
    ev.preventDefault();
    void playNext();
  } else if (ev.key === 'PageUp' || ev.key === 'b' || ev.key === 'B') {
    ev.preventDefault();
    void playPrev();
  } else if (ev.key === 'p' || ev.key === 'P') {
    ev.preventDefault();
    togglePlayerPlaylist();
  }
}

async function addMovieToQueue(m: MovieItem, epIdx: number = 0) {
  const v = m.videos?.[epIdx];
  try {
    const res = await movieApi.addToPlaylist({
      media_kind: 'movie',
      media_id: m.movie_id,
      episode_index: epIdx,
      title: m.episode_count > 1 && v ? `${m.title} · ${v.name}` : m.title,
      subtitle: categoryLabel(m.category),
      video_path: v?.path || '',
      thumb_url: m.poster_url,
    });
    playlist.value = res.items || [];
    showToast('已加入待播清单', 'ok');
  } catch (err: any) {
    showToast('加入待播清单失败: ' + err.message, 'error');
  }
}

function playlistPayload(item: PlaylistItem) {
  return {
    media_kind: item.media_kind,
    media_id: item.media_id,
    episode_index: item.episode_index || 0,
    title: item.title,
    subtitle: item.subtitle,
    video_path: item.video_path,
    thumb_url: item.thumb_url,
  };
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
          media_kind: 'movie',
          media_id: m.movie_id,
          episode_index: ep,
          title: m.episode_count > 1 && v ? `${m.title} · ${v.name}` : m.title,
          subtitle: categoryLabel(m.category),
          video_path: v?.path || '',
          thumb_url: m.poster_url,
        });
        items = res.items || items;
      }
    }
    playlist.value = items as PlaylistItem[];
  } catch (err: any) {
    showToast('写入待播清单失败: ' + err.message, 'error');
  }
}

async function enqueueAllVisible() {
  if (!movies.value.length) return showToast('当前列表为空', 'info');
  await enqueueMovies(movies.value, false, false);
  showToast(`已把当前列表加入待播（共 ${playlist.value.length} 项）`, 'ok');
}

async function playGroupMovies(list: MovieItem[]) {
  if (!list.length) return;
  await enqueueMovies(list, false, true);
  showToast(`已载入本组 ${playlist.value.length} 部影片到待播`, 'ok');
  if (playlist.value.length) await playPlaylistItem(playlist.value[0]);
}

async function playAllVisible() {
  await playGroupMovies(movies.value);
}

async function playWholeMovie(m: MovieItem) {
  await enqueueMovies([m], true, false);
  activeMovie.value = m;
  activeActor.value = '';
  actorMovies.value = [];
  playEpisode(0);
  showPlayerPlaylist.value = true;
  showToast('已把本片所有分集加入播放列表', 'ok');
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
      const res = await movieApi.addToPlaylist(playlistPayload(item));
      items = res.items || items;
    }
    playlist.value = items as PlaylistItem[];
    if (activeQueuePhoto.value) {
      const photoId = activeQueuePhoto.value.media_id;
      activeQueuePhoto.value =
        playlist.value.find((x) => x.media_kind === 'photo' && x.media_id === photoId) || activeQueuePhoto.value;
    }
  } catch (err: any) {
    playlist.value = original;
    showToast('调整顺序失败: ' + err.message, 'error');
  }
}

async function removePlaylistItem(itemId: string) {
  try {
    const res = await movieApi.removeFromPlaylist(itemId);
    playlist.value = res.items || [];
    showToast('已从待播清单移除', 'info');
  } catch (err: any) {
    showToast('移除失败: ' + err.message, 'error');
  }
}

async function handleClearPlaylist() {
  if (!playlist.value.length) return;
  await movieApi.clearPlaylist();
  playlist.value = [];
  showToast('已清空待播清单', 'info');
}

async function playPlaylistItem(item: PlaylistItem) {
  showPlaylistModal.value = false;
  await playEntry(entryFromPlaylistItem(item));
}

async function handleRemoveEpisode(m: MovieItem, epPath: string, _epIdx: number, deleteFile: boolean) {
  const msg = deleteFile
    ? `⚠️ 危险操作：确认彻底删除该分集硬盘文件？\n${epPath}`
    : '确认仅从剧集列表移除该文件条目？（保留硬盘原文件）';
  if (!confirm(msg)) return;
  try {
    const res = await movieApi.removeMovieEpisode(m.movie_id, epPath, deleteFile);
    if (res.movie_deleted) {
      movies.value = movies.value.filter((x) => x.movie_id !== m.movie_id);
      activeMovie.value = null;
      isPlaying.value = false;
      showToast('已删除最后一条分集并移除作品', 'ok');
    } else if (res.movie) {
      applyUpdatedMovieToLists(res.movie);
      if (activeEpIdx.value >= res.movie.videos.length) {
        activeEpIdx.value = Math.max(0, res.movie.videos.length - 1);
      }
      showToast(deleteFile ? '已彻底删除该集硬盘文件' : '已从列表移除该分集', 'ok');
    }
    await loadPlaylist();
  } catch (err: any) {
    showToast('操作失败: ' + err.message, 'error');
  }
}

async function persistProgress() {
  if (!activeMovie.value || !isPlaying.value) return;
  const m = activeMovie.value;
  const cur = curPlayerTime.value || 0;
  const dur = curPlayerDur.value || 0;
  if (cur < 2 && dur <= 0) return;
  const vpath = m.videos?.[activeEpIdx.value]?.path || '';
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

function stopProgressTicker() {
  if (progressTimer !== null) {
    clearInterval(progressTimer);
    progressTimer = null;
  }
}

function selectAllSidebar() {
  activeSubPage.value = '';
  activeActorPage.value = '';
  actorReturnMovie.value = null;
  libraryId.value = 'all';
  category.value = '';
  collection.value = '';
  onlyWatched.value = false;
  onlyLiked.value = false;
  watchState.value = 'all';
  void loadMovies(true);
}

async function loadWatchlist() {
  try {
    const res = await movieApi.getWatchlist();
    watchlist.value = res.items || [];
  } catch {}
}

function openSubPage(page: 'discover' | 'watchlist') {
  activeActorPage.value = '';
  actorReturnMovie.value = null;
  if (activeMovie.value) {
    stopProgressTicker();
    activeMovie.value = null;
    isPlaying.value = false;
  }
  activeSubPage.value = page;
  if (page === 'watchlist') void loadWatchlist();
  void nextTick(() => window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior }));
}

watch(collection, async (val) => {
  collectionMissing.value = null;
  const clean = (val || '').trim();
  if (!clean) return;
  collectionMissingLoading.value = true;
  try {
    const res = await movieApi.getCollectionMissing(clean);
    if (collection.value.trim() === clean && res.total_parts > 0) {
      collectionMissing.value = res;
    }
  } catch {
  } finally {
    collectionMissingLoading.value = false;
  }
});

async function smartDownloadMissingPart(part: DiscoverItem) {
  missingDlBusy.value = `${part.tmdb_id}`;
  try {
    const q = `${part.original_title || part.title} ${part.year || ''}`.trim();
    const res = await api.hubSearch({ query: q, type: 'movie', chinese: true, min_seeds: 1, sort: 'smart' });
    const picked = pickBestTorrent(res.results || [], { preferChinese: true });
    if (!picked) {
      showToast(`暂未自动搜到「${part.title}」的健康片源，建议到聚合中心手动检索`, 'warn', 3200);
      return;
    }
    const pathsRes = await api.hubPaths();
    const firstDir = (pathsRes.paths || []).find((p: any) => !appSettings.value.hide_jav || !/jav|番号/i.test(String(p.label || p.path || '')))?.path || '';
    const dlRes = await api.hubDownload({
      magnet: picked.item.magnet,
      title: picked.item.title || part.title,
      dir: firstDir,
      torrent_url: picked.item.torrent_url || '',
      type: 'movie',
      size: picked.item.size || '',
      seeders: picked.item.seeders || 0,
      resolution: picked.item.resolution || '',
      source: picked.item.source || '',
      hash: picked.item.hash || '',
      tags: picked.item.tags || [],
      record_history: true,
    });
    if (!dlRes.success) throw new Error(dlRes.error || '添加下载失败');
    await movieApi.trackDownload({
      title: part.title,
      original_title: part.original_title || '',
      poster_url: part.poster_url || '',
      year: part.year || '',
      category: 'movie',
      gid: String(dlRes.gid || ''),
      info_hash: String(picked.item.hash || ''),
      save_dir: firstDir,
      client: 'aria2',
      status: 'downloading',
      progress: 0,
      size_total: picked.item.size || '',
      speed_str: '已推入 Aria2',
    });
    await loadDownloads();
    showToast(`🎯 已智能选优补齐下载「${part.title}」（${picked.reasons.join(' · ') || '最佳种源'}）`, 'ok', 3800);
  } catch (err: any) {
    showToast('补全下载失败: ' + err.message, 'error');
  } finally {
    missingDlBusy.value = '';
  }
}

async function addMissingPartToWatchlist(part: DiscoverItem) {
  try {
    const res = await movieApi.addWatchlist({
      tmdb_id: part.tmdb_id,
      media_type: part.media_type || 'movie',
      title: part.title,
      original_title: part.original_title || '',
      year: part.year || '',
      rating: part.rating || 0,
      poster_url: part.poster_url || '',
      overview: part.overview || '',
    });
    watchlist.value = res.items || [];
    part.in_watchlist = true;
    showToast(`📌 已将缺片「${part.title}」加入想看清单`, 'ok', 2200);
  } catch (err: any) {
    showToast('加入想看失败: ' + err.message, 'error');
  }
}

async function openMergeModal(m: MovieItem) {
  mergePrimary.value = m;
  showMergeModal.value = true;
  try {
    const res = await movieApi.getMovies({ library_id: m.library_id, limit: '300' });
    mergeCandidatesPool.value = res.movies || [];
  } catch {
    mergeCandidatesPool.value = movies.value;
  }
}

async function confirmMergeMovies(secondaryIds: number[]) {
  if (!mergePrimary.value || !secondaryIds.length) return;
  mergeBusy.value = true;
  try {
    const res = await movieApi.mergeMovies(mergePrimary.value.movie_id, secondaryIds);
    showMergeModal.value = false;
    if (res.movie) {
      activeMovie.value = res.movie;
      applyUpdatedMovieToLists(res.movie);
    }
    await loadLibraries();
    await loadMovies(true);
    showToast(`✅ 已成功合并 ${secondaryIds.length} 个目录为同一多季剧集`, 'ok', 3200);
  } catch (err: any) {
    showToast('合并目录失败: ' + err.message, 'error');
  } finally {
    mergeBusy.value = false;
  }
}

async function handleUnmergeMovie(m: MovieItem) {
  if (!confirm(`确认解除「${m.title}」的跨目录合并并恢复为独立作品卡片？`)) return;
  try {
    await movieApi.unmergeMovie(m.movie_id);
    await loadLibraries();
    await loadMovies(true);
    const refreshed = await movieApi.getMovie(m.movie_id);
    if (refreshed?.movie) activeMovie.value = refreshed.movie;
    showToast('已解除跨目录合并并刷新剧集', 'ok', 2600);
  } catch (err: any) {
    showToast('解除合并失败: ' + err.message, 'error');
  }
}

function resetFilters() {
  category.value = '';
  scrapeStatus.value = 'all';
  watchState.value = 'all';
  genre.value = '';
  year.value = '';
  decade.value = '';
  resolution.value = '';
  dynamicRange.value = '';
  audioSpec.value = '';
  country.value = '';
  collection.value = '';
  query.value = '';
  onlyWatched.value = false;
  onlyLiked.value = false;
  void loadMovies(true);
}

function toggleOnlyLiked() {
  activeSubPage.value = '';
  activeActorPage.value = '';
  actorReturnMovie.value = null;
  onlyLiked.value = !onlyLiked.value;
  if (onlyLiked.value) onlyWatched.value = false;
  void loadMovies(true);
}

function toggleOnlyWatched() {
  activeSubPage.value = '';
  activeActorPage.value = '';
  actorReturnMovie.value = null;
  onlyWatched.value = !onlyWatched.value;
  if (onlyWatched.value) onlyLiked.value = false;
  void loadMovies(true);
}

function openActorPage(actorName: string, fromMovie: MovieItem | null = null) {
  const clean = actorName.trim();
  if (!clean) return;
  actorReturnMovie.value = fromMovie;
  if (activeMovie.value) {
    stopProgressTicker();
    activeMovie.value = null;
    isPlaying.value = false;
  }
  activeActorPage.value = clean;
  void nextTick(() => window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior }));
}

function backFromActorPage() {
  activeActorPage.value = '';
  const ret = actorReturnMovie.value;
  actorReturnMovie.value = null;
  if (ret) {
    openMovie(ret, false);
    return;
  }
  void nextTick(() => window.scrollTo({ top: browseScrollY.value, behavior: 'instant' as ScrollBehavior }));
}

async function closeMovie() {
  stopProgressTicker();
  await persistProgress();
  activeMovie.value = null;
  isPlaying.value = false;
  await loadMovies(true);
  await loadHistory();
  await nextTick();
  window.scrollTo({ top: browseScrollY.value, behavior: 'instant' as ScrollBehavior });
}

async function showMovieDetails() {
  stopProgressTicker();
  await persistProgress();
  isPlaying.value = false;
  void loadHistory();
  void nextTick(() => window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior }));
}

function playEpisode(idx: number) {
  activeEpIdx.value = idx;
  const m = activeMovie.value;
  const vpath = m?.videos?.[idx]?.path;
  const resumePos =
    m && vpath && m.watch?.video_path === vpath && m.watch.position_sec > 5 && !m.watch.completed
      ? m.watch.position_sec
      : 0;
  initialSeekTime.value = resumePos;
  curPlayerTime.value = resumePos;
  isPlaying.value = true;
  showPlayerPlaylist.value = true;
  startProgressTicker();
  void nextTick(() => window.scrollTo({ top: 0, behavior: 'instant' as ScrollBehavior }));
}

function applyUpdatedMovieToLists(updated: MovieItem) {
  posterBump.value = { ...posterBump.value, [updated.movie_id]: Date.now() };
  const idx = movies.value.findIndex((x) => x.movie_id === updated.movie_id);
  if (idx >= 0) movies.value[idx] = updated;
  const cIdx = continueList.value.findIndex((x) => x.movie_id === updated.movie_id);
  if (cIdx >= 0) continueList.value[cIdx] = updated;
  const aIdx = actorMovies.value.findIndex((x) => x.movie_id === updated.movie_id);
  if (aIdx >= 0) actorMovies.value[aIdx] = updated;
  if (activeMovie.value?.movie_id === updated.movie_id) activeMovie.value = updated;
}

async function handleAutoScrape(m: MovieItem) {
  scrapingId.value = m.movie_id;
  showToast(`正在为「${m.title}」联网单部刮削...`, 'info');
  try {
    const res = await movieApi.scrapeMovie(m.movie_id, { mode: 'auto' });
    if (res.movie) applyUpdatedMovieToLists(res.movie);
    showToast(`「${res.movie?.title || m.title}」单部刮削完成并写入 NFO/海报`, 'ok');
  } catch (err: any) {
    showToast(`自动刮削未匹配: ${err.message} — 正在打开手动搜索...`, 'warn', 3500);
    openManualMatch(m);
  } finally {
    scrapingId.value = null;
  }
}

async function loadMatchHistory(movieId: number) {
  try {
    const [forMovie, recent] = await Promise.all([
      movieApi.getScrapeHistory({ movie_id: movieId, limit: 10 }),
      movieApi.getScrapeHistory({ limit: 12 }),
    ]);
    const seen = new Set<number>();
    const merged: any[] = [];
    for (const h of [...(forMovie.items || []), ...(recent.items || [])]) {
      if (!seen.has(h.history_id)) {
        seen.add(h.history_id);
        merged.push(h);
      }
    }
    matchHistory.value = merged.slice(0, 14);
  } catch {
    matchHistory.value = [];
  }
}

function openManualMatch(m: MovieItem) {
  matchTarget.value = m;
  matchQuery.value = m.title || '';
  matchYear.value = m.year || '';
  matchSource.value = !appSettings.value.hide_jav && m.category === 'jav' ? 'jav' : 'auto';
  matchCandidates.value = [];
  matchHasSearched.value = false;
  matchFromCache.value = false;
  showMatchModal.value = true;
  // 打开手动匹配默认不自动触发联网搜索，仅拉取本地数据库中的历史搜刮缓存供用户参考
  void loadMatchHistory(m.movie_id);
}

function loadHistoryMatchItem(item: any) {
  matchQuery.value = item.query || item.matched_title || matchQuery.value;
  matchYear.value = item.year || '';
  if (item.source && (!appSettings.value.hide_jav || item.source !== 'jav')) {
    matchSource.value = item.source === 'tmdb' || item.source === 'bangumi' || item.source === 'douban' || item.source === 'tvmaze' || item.source === 'itunes' || item.source === 'jikan' ? item.source : 'auto';
  }
  if (Array.isArray(item.candidates) && item.candidates.length) {
    matchCandidates.value = item.candidates;
    matchHasSearched.value = true;
    matchFromCache.value = true;
    showToast(`💾 已从数据库历史载入「${item.matched_title || item.query}」的 ${item.candidates.length} 条候选`, 'info', 2200);
  }
}

async function searchMatchCandidates(refresh: boolean = false) {
  if (!matchTarget.value || !matchQuery.value.trim()) return;
  matchLoading.value = true;
  matchHasSearched.value = true;
  try {
    const res = await movieApi.getMovieCandidates(
      matchTarget.value.movie_id,
      matchQuery.value.trim(),
      matchYear.value.trim(),
      matchSource.value,
      refresh
    );
    matchCandidates.value = res.items || [];
    matchFromCache.value = Boolean(res.from_cache);
    void loadMatchHistory(matchTarget.value.movie_id);
  } catch (err: any) {
    showToast('搜索网络候选失败: ' + err.message, 'error');
  } finally {
    matchLoading.value = false;
  }
}

async function applyMatchCandidate(cand: MovieCandidate) {
  if (!matchTarget.value) return;
  matchApplying.value = true;
  try {
    const res = await movieApi.scrapeMovie(matchTarget.value.movie_id, { mode: 'apply', candidate: cand });
    if (res.movie) applyUpdatedMovieToLists(res.movie);
    showToast(`已成功匹配「${res.movie?.title || cand.title}」并更新 NFO 与海报`, 'ok');
    showMatchModal.value = false;
  } catch (err: any) {
    showToast('应用匹配结果失败: ' + err.message, 'error');
  } finally {
    matchApplying.value = false;
  }
}

async function handleSetMovieCategory(m: MovieItem, newCat: string) {
  try {
    const res = await movieApi.setMovieCategory(m.movie_id, newCat);
    if (res.movie) applyUpdatedMovieToLists(res.movie);
    showToast(`已标记为「${categoryLabel(newCat)}」`, 'ok');
  } catch (err: any) {
    showToast('标记分类失败: ' + err.message, 'error');
  }
}

async function handleSetMarks(
  m: MovieItem,
  payload: { liked?: boolean; watched?: boolean; user_rating?: number }
) {
  try {
    const prevLiked = Boolean(m.liked);
    const res = await movieApi.setMovieMarks(m.movie_id, payload);
    if (res.movie) {
      applyUpdatedMovieToLists(res.movie);
      if (payload.liked !== undefined && payload.liked !== prevLiked) {
        likedCount.value = Math.max(0, likedCount.value + (payload.liked ? 1 : -1));
        if (onlyLiked.value && !payload.liked) {
          movies.value = movies.value.filter((x) => x.movie_id !== m.movie_id);
        }
      }
    }
    if (payload.liked !== undefined) {
      showToast(payload.liked ? '❤️ 已加入喜欢 / 收藏' : '已取消喜欢', 'ok', 1800);
    } else if (payload.watched !== undefined) {
      showToast(payload.watched ? '✅ 已标记为已观看' : '已取消已观看标记', 'ok', 1800);
    } else if (payload.user_rating !== undefined) {
      showToast(
        payload.user_rating > 0 ? `⭐ 已评分：${payload.user_rating} 分` : '已清除个人评分',
        'ok',
        1800
      );
    }
  } catch (err: any) {
    showToast('更新标记失败: ' + err.message, 'error');
  }
}

async function handleClearScrape(m: MovieItem) {
  const ok = confirm(
    `确认清理「${m.title}」已刮削的错误信息？\n将会删除 NFO 与错误海报并恢复为视频原始文件名信息（保留原视频、喜欢/评分与观看记录）。`
  );
  if (!ok) return;
  try {
    const res = await movieApi.clearScrapeMetadata(m.movie_id, true);
    if (res.movie) applyUpdatedMovieToLists(res.movie);
    showToast(`已清理误刮削信息，恢复原始片名「${res.movie?.title || ''}」`, 'ok', 3200);
  } catch (err: any) {
    showToast('清理刮削信息失败: ' + err.message, 'error');
  }
}

async function handleCleanFilenames(m: MovieItem) {
  try {
    const res = await movieApi.cleanMovieFilenames(m.movie_id);
    if (res.movie) applyUpdatedMovieToLists(res.movie);
    if (res.renamed_count > 0) {
      showToast(`已去除广告前缀并规范重命名 ${res.renamed_count} 个视频文件`, 'ok', 3000);
    } else {
      showToast('当前视频文件名已规范，无需修改', 'info', 2200);
    }
  } catch (err: any) {
    showToast('清理文件名失败: ' + err.message, 'error');
  }
}

async function handleDeleteMovie(m: MovieItem, deleteFiles: boolean) {
  const warnText = deleteFiles
    ? `⚠️ 危险操作：确认彻底删除「${m.title}」的硬盘目录与所有视频文件？\n路径：${m.folder_path}`
    : `确认仅从影视墙列表移除「${m.title}」？（保留硬盘文件）`;
  if (!confirm(warnText)) return;
  try {
    await movieApi.deleteMovie(m.movie_id, deleteFiles);
    movies.value = movies.value.filter((x) => x.movie_id !== m.movie_id);
    continueList.value = continueList.value.filter((x) => x.movie_id !== m.movie_id);
    if (activeMovie.value?.movie_id === m.movie_id) {
      stopProgressTicker();
      activeMovie.value = null;
      isPlaying.value = false;
    }
    await loadLibraries();
    showToast(deleteFiles ? `已彻底删除「${m.title}」硬盘文件` : `已从列表移除「${m.title}」`, 'ok');
  } catch (err: any) {
    showToast('删除失败: ' + err.message, 'error');
  }
}

const MOVIES_BROWSE_STATE_KEY = 'spatial_album_movies_browse_state';
let dlPollTimer: number | null = null;
let movieScrollTimer: number | null = null;
let hashSyncReady = false;
let isHandlingHashChange = false;
let lastSyncedViewKey = 'wall';

function currentMoviesViewKey(): string {
  if (activeMovie.value) {
    return `${isPlaying.value ? 'player' : 'detail'}:${activeMovie.value.movie_id}`;
  }
  if (activeSubPage.value) {
    return `sub:${activeSubPage.value}`;
  }
  if (activeActorPage.value) {
    return `actor:${activeActorPage.value}`;
  }
  return 'wall';
}

function saveMoviesBrowseState() {
  if (activeMovie.value || activeActorPage.value || activeSubPage.value) return;
  try {
    sessionStorage.setItem(
      MOVIES_BROWSE_STATE_KEY,
      JSON.stringify({
        libraryId: libraryId.value,
        category: category.value,
        collection: collection.value,
        scrapeStatus: scrapeStatus.value,
        watchState: watchState.value,
        sortBy: sortBy.value,
        genre: genre.value,
        year: year.value,
        decade: decade.value,
        resolution: resolution.value,
        dynamicRange: dynamicRange.value,
        audioSpec: audioSpec.value,
        country: country.value,
        query: query.value,
        onlyWatched: onlyWatched.value,
        onlyLiked: onlyLiked.value,
        loadedCount: Math.max(40, movies.value.length),
        scrollY: Math.round(window.scrollY || 0),
      })
    );
  } catch {}
}

function onMoviesWindowScroll() {
  if (activeMovie.value || activeActorPage.value) return;
  if (movieScrollTimer !== null) return;
  movieScrollTimer = window.setTimeout(() => {
    movieScrollTimer = null;
    saveMoviesBrowseState();
  }, 180);
}

function syncMoviesHash() {
  if (!hashSyncReady || isHandlingHashChange) return;
  const curHash = window.location.hash || '';
  if (curHash && !curHash.startsWith('#/movies')) return;
  const params = new URLSearchParams();
  if (activeMovie.value) {
    params.set('movieId', String(activeMovie.value.movie_id));
    if (isPlaying.value) {
      params.set('play', '1');
      if (activeEpIdx.value > 0) params.set('ep', String(activeEpIdx.value));
    }
  } else if (activeSubPage.value) {
    params.set('sub', activeSubPage.value);
  } else if (activeActorPage.value) {
    params.set('actor', activeActorPage.value);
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

watch([activeMovie, isPlaying, activeEpIdx, activeActorPage, activeSubPage], () => {
  syncMoviesHash();
});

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
      activeActorPage.value = '';
      activeSubPage.value = '';
      if (activeMovie.value?.movie_id === movieIdNum) {
        if (playFlag && !isPlaying.value) {
          playEpisode(epNum ?? activeEpIdx.value);
        } else if (!playFlag && isPlaying.value) {
          stopProgressTicker();
          void persistProgress();
          isPlaying.value = false;
        } else if (playFlag && isPlaying.value && epNum !== undefined && epNum !== activeEpIdx.value) {
          playEpisode(epNum);
        }
      } else {
        let found: MovieItem | null =
          movies.value.find((m) => m.movie_id === movieIdNum) ||
          continueList.value.find((m) => m.movie_id === movieIdNum) ||
          actorMovies.value.find((m) => m.movie_id === movieIdNum) ||
          null;
        if (!found) {
          try {
            const detail = await movieApi.getMovie(movieIdNum);
            found = detail?.movie || null;
          } catch {}
        }
        if (found) openMovie(found, playFlag, epNum);
      }
    } else if (subParam === 'discover' || subParam === 'watchlist') {
      if (activeMovie.value) {
        stopProgressTicker();
        void persistProgress();
        activeMovie.value = null;
        isPlaying.value = false;
      }
      activeActorPage.value = '';
      activeSubPage.value = subParam;
    } else if (actorParam) {
      if (activeMovie.value) {
        stopProgressTicker();
        void persistProgress();
        activeMovie.value = null;
        isPlaying.value = false;
      }
      activeSubPage.value = '';
      activeActorPage.value = actorParam;
    } else {
      if (activeMovie.value) {
        stopProgressTicker();
        void persistProgress();
        activeMovie.value = null;
        isPlaying.value = false;
        void nextTick(() => window.scrollTo({ top: browseScrollY.value, behavior: 'instant' as ScrollBehavior }));
      }
      if (activeSubPage.value) activeSubPage.value = '';
      if (activeActorPage.value) {
        activeActorPage.value = '';
        actorReturnMovie.value = null;
      }
    }
    lastSyncedViewKey = currentMoviesViewKey();
    await nextTick();
  } finally {
    isHandlingHashChange = false;
  }
}

function stopDownloadPolling() {
  if (dlPollTimer !== null) {
    clearInterval(dlPollTimer);
    dlPollTimer = null;
  }
}

async function loadDownloads() {
  try {
    const prevDownloading = new Set(
      downloadingItems.value.filter((d) => d.status === 'downloading').map((d) => d.id)
    );
    const prevRacing = new Set(
      downloadRaces.value.filter((r) => r.status === 'racing').map((r) => r.race_id)
    );
    const [dlRes, raceRes] = await Promise.all([
      movieApi.getDownloads(),
      movieApi.getDownloadRaces(true).catch(() => ({ items: [] as DownloadRaceItem[] })),
    ]);
    const list = dlRes.items || [];
    const races = raceRes.items || [];
    downloadingItems.value = list;
    downloadRaces.value = races;

    const newlyCompleted = list.filter((d) => d.status === 'completed' && prevDownloading.has(d.id));
    if (newlyCompleted.length) {
      showToast(`✅「${newlyCompleted[0].title}」已下载完成，正在扫描入库...`, 'ok', 4000);
      void handleRescanDownloads();
    }

    const newlyReplaced = races.filter((r) => r.status === 'replaced' && prevRacing.has(r.race_id));
    if (newlyReplaced.length) {
      showToast(`🔄「${newlyReplaced[0].title}」已完成洗版替换（旧文件已备份）`, 'ok', 4500);
      void loadMovies(true);
    }

    const newlyReadyReplace = races.filter((r) => r.status === 'ready_to_replace' && prevRacing.has(r.race_id));
    if (newlyReadyReplace.length) {
      showToast(`🏆「${newlyReadyReplace[0].title}」新片源已就绪，请在影视墙顶部点击确认替换原片`, 'ok', 5000);
    }

    const hasActive =
      list.some((d) => d.status === 'downloading') || races.some((r) => r.status === 'racing');
    if (hasActive && dlPollTimer === null) {
      dlPollTimer = window.setInterval(() => {
        void loadDownloads();
      }, 4000);
    } else if (!hasActive) {
      stopDownloadPolling();
    }
  } catch {}
}

function openReplaceModal(m: MovieItem) {
  replaceTarget.value = m;
  showReplaceModal.value = true;
}

function onRaceStarted(race: DownloadRaceItem) {
  downloadRaces.value = [race, ...downloadRaces.value.filter((r) => r.race_id !== race.race_id)];
  void loadDownloads();
}

async function handleKeepRaceWinner(raceId: string, gid: string) {
  try {
    const res = await movieApi.keepRaceWinner(raceId, gid, true);
    if (res.race) {
      downloadRaces.value = downloadRaces.value.map((r) => (r.race_id === raceId ? res.race : r));
    }
    showToast('🏆 已保留所选高速任务并删除其余并发竞争任务', 'ok', 2800);
  } catch (err: any) {
    showToast('操作失败: ' + err.message, 'error');
  }
}

async function handleSwitchRaceSource(raceId: string, gid: string) {
  try {
    const res = await movieApi.switchRaceSource(raceId, gid);
    if (res.race) {
      downloadRaces.value = downloadRaces.value.map((r) => (r.race_id === raceId ? res.race : r));
    }
    showToast('⚡ 已放弃慢速链接并切换至下一条备用片源', 'ok', 2800);
  } catch (err: any) {
    showToast('切换备用源失败: ' + err.message, 'warn');
  }
}

async function handleApplyRaceReplacement(raceId: string, gid: string = '') {
  if (!confirm('确认将已下载完成的新片源替换本地影片？旧视频文件将自动安全移动到 replaced_backup/ 目录，海报、NFO 和观影进度均会保留。')) {
    return;
  }
  try {
    const res = await movieApi.applyRaceReplacement(raceId, gid);
    if (res.race) {
      downloadRaces.value = downloadRaces.value.map((r) => (r.race_id === raceId ? res.race : r));
    }
    if (res.movie) applyUpdatedMovieToLists(res.movie);
    showToast(`🎉 洗版替换完成！旧片已安全备份至 ${res.backup_dir || 'replaced_backup'}`, 'ok', 4500);
  } catch (err: any) {
    showToast('替换本地影片失败: ' + err.message, 'error');
  }
}

async function handleCancelRace(raceId: string) {
  try {
    await movieApi.cancelDownloadRace(raceId, true);
    downloadRaces.value = downloadRaces.value.filter((r) => r.race_id !== raceId);
    showToast('已关闭并清理该竞速任务', 'info', 2200);
  } catch (err: any) {
    showToast('取消竞速失败: ' + err.message, 'error');
  }
}

async function handleRemoveDownload(dlId: string) {
  try {
    const res = await movieApi.removeDownload(dlId);
    downloadingItems.value = res.items || [];
  } catch {}
}

async function handleRescanDownloads() {
  try {
    const syncRes = await movieApi.completeSyncDownloads();
    await loadLibraries();
    await loadMovies(true);
    await loadDownloads();
    if (syncRes?.auto_scraped?.length) {
      showToast(`✨ 已入库并自动刮削：${syncRes.auto_scraped.slice(0, 3).join('、')}`, 'ok', 4200);
    }
  } catch {}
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
    activeSubPage.value = subParam;
    return true;
  } else if (actorParam) {
    activeActorPage.value = actorParam;
    return true;
  }
  return false;
}

onMounted(async () => {
  window.addEventListener('keydown', onPlaylistKeyDown);
  window.addEventListener('scroll', onMoviesWindowScroll, { passive: true });
  window.addEventListener('beforeunload', saveMoviesBrowseState);
  window.addEventListener('hashchange', onMoviesRouteChange);
  window.addEventListener('popstate', onMoviesRouteChange);
  document.addEventListener('fullscreenchange', onFullscreenChange);
  document.addEventListener('webkitfullscreenchange', onFullscreenChange);
  window.addEventListener('mousemove', onPlayerStageMouseMove, { capture: true, passive: true });
  window.addEventListener('pointerdown', onStagePointerDown, { capture: true, passive: true });
  window.addEventListener('pointerup', onStagePointerUp, { capture: true, passive: true });
  window.addEventListener('pointercancel', onStagePointerUp, { capture: true, passive: true });

  await Promise.all([loadLibraries(), loadPlaylist(), loadDownloads(), loadWatchlist()]);

  const restoredDirect = await restoreRouteFromHash();
  let savedScrollY = 0;
  let savedCount = 40;
  if (!restoredDirect) {
    try {
      const raw = sessionStorage.getItem(MOVIES_BROWSE_STATE_KEY);
      if (raw) {
        const st = JSON.parse(raw);
        if (st && typeof st === 'object') {
          if (typeof st.libraryId === 'string') libraryId.value = st.libraryId;
          if (typeof st.category === 'string') category.value = st.category;
          if (typeof st.collection === 'string') collection.value = st.collection;
          if (typeof st.scrapeStatus === 'string') scrapeStatus.value = st.scrapeStatus;
          if (typeof st.watchState === 'string') watchState.value = st.watchState;
          if (typeof st.sortBy === 'string') sortBy.value = st.sortBy;
          if (typeof st.genre === 'string') genre.value = st.genre;
          if (typeof st.year === 'string') year.value = st.year;
          if (typeof st.decade === 'string') decade.value = st.decade;
          if (typeof st.resolution === 'string') resolution.value = st.resolution;
          if (typeof st.dynamicRange === 'string') dynamicRange.value = st.dynamicRange;
          if (typeof st.audioSpec === 'string') audioSpec.value = st.audioSpec;
          if (typeof st.country === 'string') country.value = st.country;
          if (typeof st.query === 'string') query.value = st.query;
          if (typeof st.onlyWatched === 'boolean') onlyWatched.value = st.onlyWatched;
          if (typeof st.onlyLiked === 'boolean') onlyLiked.value = st.onlyLiked;
          if (typeof st.loadedCount === 'number' && st.loadedCount > 40) savedCount = st.loadedCount;
          if (typeof st.scrollY === 'number' && st.scrollY > 0) savedScrollY = st.scrollY;
        }
      }
    } catch {}
  }

  lastSyncedViewKey = currentMoviesViewKey();
  hashSyncReady = true;
  await loadMovies(true, savedCount);
  while (!restoredDirect && movies.value.length < savedCount && hasMore.value) {
    const beforeLen = movies.value.length;
    await loadMovies(false);
    if (movies.value.length <= beforeLen) break;
  }
  await loadHistory();

  if (!restoredDirect && savedScrollY > 0) {
    await nextTick();
    window.scrollTo({ top: savedScrollY, behavior: 'instant' as ScrollBehavior });
    window.setTimeout(() => {
      window.scrollTo({ top: savedScrollY, behavior: 'instant' as ScrollBehavior });
    }, 100);
  }
});

onUnmounted(() => {
  saveMoviesBrowseState();
  stopDownloadPolling();
  if (movieScrollTimer !== null) {
    clearTimeout(movieScrollTimer);
    movieScrollTimer = null;
  }
  window.removeEventListener('keydown', onPlaylistKeyDown);
  window.removeEventListener('scroll', onMoviesWindowScroll);
  window.removeEventListener('beforeunload', saveMoviesBrowseState);
  window.removeEventListener('hashchange', onMoviesRouteChange);
  window.removeEventListener('popstate', onMoviesRouteChange);
  document.removeEventListener('fullscreenchange', onFullscreenChange);
  document.removeEventListener('webkitfullscreenchange', onFullscreenChange);
  window.removeEventListener('mousemove', onPlayerStageMouseMove, { capture: true } as any);
  window.removeEventListener('pointerdown', onStagePointerDown, { capture: true } as any);
  window.removeEventListener('pointerup', onStagePointerUp, { capture: true } as any);
  window.removeEventListener('pointercancel', onStagePointerUp, { capture: true } as any);
  pointerDown = false;
  stageResizeObserver?.disconnect();
  stageResizeObserver = null;
  clearStageIdle();
  stopProgressTicker();
});
</script>

<template>
  <div class="pane">
    <!-- 视图 1：左侧导航侧边栏 + 主筛选栏/海报墙 或 演员专题页 -->
    <div v-if="!activeMovie" class="mw-browse-layout">
      <MoviesSidebar
        v-model:library-id="libraryId"
        v-model:category="category"
        :only-watched="onlyWatched"
        :only-liked="onlyLiked"
        :libraries="libraries"
        :category-counts="categoryCounts"
        :total-all="totalAll"
        :liked-count="likedCount"
        :playlist-count="playlist.length"
        :watchlist-count="watchlist.length"
        :active-sub-page="activeSubPage"
        :hide-jav="appSettings.hide_jav"
        @select-all="selectAllSidebar"
        @open-discover="openSubPage('discover')"
        @open-watchlist="openSubPage('watchlist')"
        @toggle-liked="toggleOnlyLiked"
        @toggle-watched="toggleOnlyWatched"
        @filter-change="activeSubPage = ''; activeActorPage = ''; actorReturnMovie = null; loadMovies(true)"
        @open-playlist="showPlaylistModal = true"
        @open-libraries="showLibModal = true"
      />

      <div class="mw-browse-main">
        <MovieDiscoverView
          v-if="activeSubPage"
          :mode="activeSubPage"
          :watchlist="watchlist"
          :hide-jav="appSettings.hide_jav"
          @back="activeSubPage = ''"
          @open-movie-id="openMovieById"
          @download-started="loadDownloads"
          @watchlist-updated="watchlist = $event"
        />

        <MovieActorPage
          v-else-if="activeActorPage"
          :actor-name="activeActorPage"
          :poster-bump="posterBump"
          :hide-jav="appSettings.hide_jav"
          @back="backFromActorPage"
          @open-movie="openMovie($event, false)"
          @open-movie-id="openMovieById"
          @play-group="playGroupMovies"
          @download-started="loadDownloads"
        />

        <template v-else>
          <MoviesToolbar
            v-model:category="category"
            v-model:group-by="groupBy"
            v-model:card-density="cardDensity"
            v-model:scrape-status="scrapeStatus"
            v-model:watch-state="watchState"
            v-model:sort-by="sortBy"
            v-model:library-id="libraryId"
            v-model:genre="genre"
            v-model:year="year"
            v-model:decade="decade"
            v-model:resolution="resolution"
            v-model:dynamic-range="dynamicRange"
            v-model:audio-spec="audioSpec"
            v-model:country="country"
            v-model:collection="collection"
            v-model:query="query"
            :only-watched="onlyWatched"
            :only-liked="onlyLiked"
            :scanning="scanning"
            :libraries="libraries"
            :genres="genres"
            :years="years"
            :countries="countries"
            :collections="collections"
            :playlist-count="playlist.length"
            :hide-jav="appSettings.hide_jav"
            :sidebar-active="true"
            :total-count="totalFiltered"
            @toggle-watched="toggleOnlyWatched"
            @toggle-liked="toggleOnlyLiked"
            @reset-filters="resetFilters"
            @search="loadMovies(true)"
            @filter-change="loadMovies(true)"
            @open-playlist="showPlaylistModal = true"
            @enqueue-visible="enqueueAllVisible"
            @play-visible="playAllVisible"
            @batch-scrape="handleBatchScrapeUnscraped"
            @backfill-metadata="handleBackfillMetadata"
            @batch-organize-jav="handleBatchOrganizeJav"
            @rescan="handleRescan(true)"
            @open-libraries="showLibModal = true"
          />

          <ContinueWatchingStrip
            v-if="continueList.length && !onlyWatched && !onlyLiked && !query"
            :continue-list="continueList"
            :visible-history="visibleHistory"
            :hidden-history-movies="hiddenHistoryMovies"
            :history-categories="historyCategories"
            v-model:history-expanded="historyExpanded"
            v-model:history-category="historyCategory"
            v-model:show-hidden-history="showHiddenHistory"
            @open-movie="openMovie($event, true)"
            @hide-history="hideHistory"
            @restore-history="restoreHistory"
          />

          <!-- 合集/系列缺片检测条（选中系列合集时自动对照 TMDB 提示缺失续集） -->
          <div
            v-if="collection && (collectionMissingLoading || (collectionMissing && collectionMissing.total_parts > 0))"
            class="mw-missing-box"
          >
            <div class="mw-missing-head">
              <div>
                <strong>📦 {{ collection }} · 合集完整度检测</strong>
                <span v-if="collectionMissingLoading" class="mw-missing-sub">⏳ 正在对照 TMDB 核对系列作品...</span>
                <span v-else-if="collectionMissing" class="mw-missing-sub">
                  已收藏 {{ collectionMissing.owned_count }} / {{ collectionMissing.total_parts }} 部
                  <template v-if="collectionMissing.missing.length"> · 还缺 {{ collectionMissing.missing.length }} 部</template>
                  <template v-else> · 🎉 已全套收齐！</template>
                </span>
              </div>
              <button class="btn-sm" @click="collection = ''; loadMovies(true)">✕ 退出系列</button>
            </div>
            <div v-if="collectionMissing?.missing?.length" class="mw-missing-strip">
              <div v-for="mp in collectionMissing.missing" :key="mp.tmdb_id" class="mw-missing-card">
                <div class="mw-missing-poster">
                  <img v-if="mp.poster_url" :src="mp.poster_url" loading="lazy" :alt="mp.title" />
                  <div v-else class="mw-missing-ph">🎞️</div>
                  <span class="mw-missing-tag">缺片</span>
                </div>
                <div class="mw-missing-title" :title="mp.title">{{ mp.title }}</div>
                <div class="mw-missing-yr">{{ mp.year || '待定' }} · ★{{ mp.rating || '-' }}</div>
                <div class="mw-missing-btns">
                  <button
                    class="btn-sm primary"
                    :disabled="missingDlBusy === String(mp.tmdb_id)"
                    @click="smartDownloadMissingPart(mp)"
                  >
                    {{ missingDlBusy === String(mp.tmdb_id) ? '⏳' : '🎯 补齐' }}
                  </button>
                  <button
                    class="btn-sm"
                    :disabled="mp.in_watchlist"
                    title="加入想看清单"
                    @click="addMissingPartToWatchlist(mp)"
                  >
                    {{ mp.in_watchlist ? '📌' : '☆' }}
                  </button>
                </div>
              </div>
            </div>
          </div>

          <MovieCardGrid
            :movies="movies"
            :downloads="downloadingItems"
            :races="downloadRaces"
            :libraries="libraries"
            :group-by="groupBy"
            :card-density="cardDensity"
            :loading="loading"
            :scraping-id="scrapingId"
            :organizing-id="organizingId"
            :poster-bump="posterBump"
            :hide-jav="appSettings.hide_jav"
            @open-movie="openMovie($event, false)"
            @play-movie="playMovieDirectly"
            @open-actor="openActorPage($event, null)"
            @remove-download="handleRemoveDownload"
            @rescan-downloads="handleRescanDownloads"
            @keep-race-winner="handleKeepRaceWinner"
            @switch-race-source="handleSwitchRaceSource"
            @apply-race-replacement="handleApplyRaceReplacement"
            @cancel-race="handleCancelRace"
            @toggle-like="handleSetMarks($event, { liked: !$event.liked })"
            @toggle-watched="handleSetMarks($event, { watched: !($event.watched || $event.watch?.completed) })"
            @auto-scrape="handleAutoScrape"
            @enqueue="addMovieToQueue($event, 0)"
            @organize-jav="handleOrganizeJav"
            @manual-match="openManualMatch"
            @delete-movie="handleDeleteMovie($event, false)"
            @play-group="playGroupMovies"
          />

          <div ref="sentinelRef" class="sentinel" style="text-align: center; padding: 20px; color: var(--muted); font-size: 13px;">
            <span v-if="loading">⏳ 正在自动加载更多影片...</span>
            <span v-else-if="hasMore">向下滚动自动加载更多</span>
            <span v-else-if="movies.length > 0">已展示全部 {{ movies.length }} 部影视</span>
          </div>
        </template>
      </div>
    </div>

    <!-- 视图 2：飞牛风格全页详情页（无弹窗遮罩） -->
    <MovieDetailPage
      v-else-if="activeMovie && !isPlaying"
      :movie="activeMovie"
      :active-ep-idx="activeEpIdx"
      v-model:auto-play-next="autoPlayNext"
      :poster-bump="posterBump"
      :scraping-id="scrapingId"
      :organizing-id="organizingId"
      :active-actor="activeActor"
      :actor-movies="actorMovies"
      :actor-movies-loading="actorMoviesLoading"
      :hide-jav="appSettings.hide_jav"
      @back="closeMovie"
      @play-episode="playEpisode"
      @play-whole-movie="playWholeMovie"
      @add-to-queue="addMovieToQueue"
      @auto-scrape="handleAutoScrape"
      @manual-match="openManualMatch"
      @replace-movie="openReplaceModal"
      @organize-jav="handleOrganizeJav"
      @set-category="handleSetMovieCategory"
      @set-marks="handleSetMarks"
      @clear-scrape="handleClearScrape"
      @clean-filenames="handleCleanFilenames"
      @delete-movie="handleDeleteMovie"
      @show-actor="openActorPage($event, activeMovie)"
      @clear-actor="activeActor = ''; actorMovies = []"
      @open-actor-movie="openMovie($event, false)"
      @remove-episode="handleRemoveEpisode"
      @open-merge="openMergeModal"
      @unmerge-movie="handleUnmergeMovie"
    />

    <!-- 视图 3：飞牛风格独立全页播放器（带右上角媒体信息浮窗 + 影院宽屏 + 播放队列） -->
    <MoviePlayerPage
      v-else-if="activeMovie && isPlaying"
      ref="playerPageRef"
      :movie="activeMovie"
      :active-ep-idx="activeEpIdx"
      :initial-seek-time="initialSeekTime"
      :stage-fullscreen="stageFullscreen"
      :show-player-playlist="showPlayerPlaylist"
      :queue-position-label="queuePositionLabel"
      :repeat-label="repeatLabel"
      :shuffle-enabled="shuffleEnabled"
      v-model:auto-play-next="autoPlayNext"
      :playlist="playlist"
      :current-key="currentKey"
      :current-entries-count="currentEntries.length"
      :visible-history="visibleHistory"
      v-model:history-expanded="historyExpanded"
      v-model:history-category="historyCategory"
      :history-categories="historyCategories"
      :poster-bump="posterBump"
      @back-detail="showMovieDetails"
      @close-library="closeMovie"
      @timeupdate="onPlayerTimeUpdate"
      @pause="onPlayerPause"
      @ended="onPlayerEnded"
      @prev="playPrev"
      @next="playNext()"
      @toggle-playlist="togglePlayerPlaylist"
      @cycle-repeat="cycleRepeatMode"
      @toggle-shuffle="toggleShuffle"
      @play-episode="playEpisode"
      @play-playlist-item="playPlaylistItem"
      @move-playlist-item="movePlaylistItem"
      @remove-playlist-item="removePlaylistItem"
      @play-history-movie="playHistoryMovie"
    />

    <MovieLibraryModal
      :visible="showLibModal"
      :libraries="libraries"
      :hide-jav="appSettings.hide_jav"
      @close="showLibModal = false"
      @add-library="handleAddMovieLib"
      @update-library="saveEditMovieLib"
      @delete-library="handleDeleteMovieLib"
      @restored-ignored="handleRescan(true)"
    />

    <!-- 来自空间相册视频的独立待播播放弹窗 -->
    <div v-if="activeQueuePhoto && isPlaying" class="modal-backdrop" @click.self="activeQueuePhoto = null; isPlaying = false">
      <div class="modal-box" style="max-width: 980px; width: 95vw; padding: 0; background: #000;">
        <div style="position: relative;">
          <ProVideoPlayer
            ref="photoPlayerRef"
            :src="`/api/v1/photos/${activeQueuePhoto.media_id}/video`"
            media-kind="photo"
            :media-id="activeQueuePhoto.media_id"
            :title="activeQueuePhoto.title"
            :autoplay="true"
            @ended="onPlayerEnded"
            @prev="playPrev"
            @next="playNext()"
          />
          <button
            class="modal-close"
            style="position: absolute; top: 10px; right: 12px; z-index: 6; background: rgba(0,0,0,0.7); border-radius: 999px; width: 34px; height: 34px;"
            @click="activeQueuePhoto = null; isPlaying = false"
          >✕</button>
        </div>
        <div class="player-nav">
          <button class="btn-sm" title="上一个 (PageUp / B)" @click="playPrev">⏮ 上一个</button>
          <button class="btn-sm" title="下一个 (PageDown / N)" @click="playNext()">⏭ 下一个</button>
          <span class="pl-counter">{{ queuePositionLabel }}</span>
          <button class="btn-sm" :title="repeatLabel" @click="cycleRepeatMode">{{ repeatLabel }}</button>
          <button class="btn-sm" :class="{ primary: shuffleEnabled }" title="随机播放" @click="toggleShuffle">
            🔀 {{ shuffleEnabled ? '随机' : '顺序' }}
          </button>
          <label class="chk-lbl"><input v-model="autoPlayNext" type="checkbox" /> 连播</label>
        </div>
      </div>
    </div>

    <PlaylistQueueModal
      :visible="showPlaylistModal"
      :playlist="playlist"
      v-model:auto-play-next="autoPlayNext"
      :repeat-label="repeatLabel"
      :shuffle-enabled="shuffleEnabled"
      @close="showPlaylistModal = false"
      @cycle-repeat="cycleRepeatMode"
      @toggle-shuffle="toggleShuffle"
      @clear="handleClearPlaylist"
      @move="movePlaylistItem"
      @play="playPlaylistItem"
      @remove="removePlaylistItem"
    />

    <MovieMatchModal
      :visible="showMatchModal"
      :target="matchTarget"
      v-model:query="matchQuery"
      v-model:year="matchYear"
      v-model:source="matchSource"
      :loading="matchLoading"
      :applying="matchApplying"
      :has-searched="matchHasSearched"
      :from-cache="matchFromCache"
      :candidates="matchCandidates"
      :history="matchHistory"
      :hide-jav="appSettings.hide_jav"
      @close="showMatchModal = false"
      @search="(refresh) => searchMatchCandidates(Boolean(refresh))"
      @apply="applyMatchCandidate"
      @load-history="loadHistoryMatchItem"
    />

    <MovieMergeModal
      :visible="showMergeModal"
      :primary="mergePrimary"
      :all-movies="mergeCandidatesPool"
      :busy="mergeBusy"
      @close="showMergeModal = false"
      @confirm="confirmMergeMovies"
    />

    <MovieReplaceModal
      :visible="showReplaceModal"
      :movie="replaceTarget"
      :hide-jav="appSettings.hide_jav"
      @close="showReplaceModal = false"
      @started="onRaceStarted"
    />
  </div>
</template>

<style scoped>
.mw-browse-layout {
  display: flex;
  gap: 16px;
  align-items: flex-start;
}

.mw-browse-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.mw-missing-box {
  padding: 12px 14px;
  border-radius: 12px;
  background: rgba(15, 23, 42, 0.78);
  border: 1px solid rgba(96, 165, 250, 0.25);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.mw-missing-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.mw-missing-sub {
  margin-left: 10px;
  font-size: 12.5px;
  color: var(--muted);
}

.mw-missing-strip {
  display: flex;
  gap: 10px;
  overflow-x: auto;
  padding-bottom: 4px;
}

.mw-missing-card {
  width: 124px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 6px;
  border-radius: 10px;
  background: rgba(15, 23, 42, 0.85);
  border: 1px dashed rgba(148, 163, 184, 0.28);
}

.mw-missing-poster {
  position: relative;
  aspect-ratio: 2 / 3;
  border-radius: 7px;
  overflow: hidden;
  background: #0f172a;
}

.mw-missing-poster img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  filter: grayscale(65%) opacity(0.78);
}

.mw-missing-ph {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 24px;
}

.mw-missing-tag {
  position: absolute;
  top: 5px;
  left: 5px;
  padding: 1px 6px;
  border-radius: 5px;
  background: rgba(245, 158, 11, 0.9);
  color: #111827;
  font-size: 10px;
  font-weight: 700;
}

.mw-missing-title {
  font-size: 12px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mw-missing-yr {
  font-size: 11px;
  color: var(--muted);
}

.mw-missing-btns {
  display: flex;
  gap: 4px;
  margin-top: 2px;
}

.mw-missing-btns > .primary {
  flex: 1;
}

@media (max-width: 980px) {
  .mw-browse-layout {
    flex-direction: column;
  }
}

.player-nav {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  padding: 6px 8px;
  background: var(--surface2);
  border: 1px solid var(--border);
  border-radius: 8px;
}
.pl-counter {
  font-size: 11px;
  color: var(--ui-accent-soft);
  padding: 0 4px;
  white-space: nowrap;
}
</style>

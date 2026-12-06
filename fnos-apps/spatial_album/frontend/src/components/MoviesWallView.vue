<script setup lang="ts">
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue';
import { api } from '../api/client';
import { formatBytes, formatDuration } from '../composables/useFormat';
import { useToast } from '../composables/useToast';
import { useSettings } from '../composables/useSettings';
import { useInfiniteScroll } from '../composables/useInfiniteScroll';
import FolderPickerModal from './FolderPickerModal.vue';
import ProVideoPlayer from './ProVideoPlayer.vue';
import type { MovieCandidate, MovieItem, MovieLibrary, PlaylistItem } from '../types';

const emit = defineEmits<{
  (e: 'open-tasks'): void;
}>();

const { showToast } = useToast();
const { appSettings } = useSettings();

const libraries = ref<MovieLibrary[]>([]);
const movies = ref<MovieItem[]>([]);
const continueList = ref<MovieItem[]>([]);
const HIDDEN_HISTORY_KEY = 'spatial_album_hidden_history';
const HISTORY_CATEGORY_KEY = 'spatial_album_history_category';
const HISTORY_EXPANDED_KEY = 'spatial_album_history_expanded';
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
// 历史播放列表默认折叠；展开状态在主页与播放器列表面板之间共用
const historyExpanded = ref((() => {
  try {
    return localStorage.getItem(HISTORY_EXPANDED_KEY) === '1';
  } catch {
    return false;
  }
})());
const genres = ref<string[]>([]);
const years = ref<string[]>([]);

const libraryId = ref('all');
const category = ref('');
const scrapeStatus = ref('all');
const genre = ref('');
const year = ref('');
const query = ref('');
const onlyWatched = ref(false);

const offset = ref(0);
const hasMore = ref(false);
const loading = ref(false);
const scanning = ref(false);
const sentinelRef = ref<HTMLElement | null>(null);
const posterBump = ref<Record<number, number>>({});

// Movie detail & player modal
const activeMovie = ref<MovieItem | null>(null);
const activeEpIdx = ref(0);
const isPlaying = ref(false);
const initialSeekTime = ref(0);
const curPlayerTime = ref(0);
const curPlayerDur = ref(0);

// 当前主演的其他作品（精确匹配演员字段）
const activeActor = ref('');
const actorMovies = ref<MovieItem[]>([]);
const actorMoviesLoading = ref(false);

// Single movie scraping & manual match modal
const scrapingId = ref<number | null>(null);
const showMatchModal = ref(false);
const matchTarget = ref<MovieItem | null>(null);
const matchQuery = ref('');
const matchYear = ref('');
const matchSource = ref('auto');
const matchLoading = ref(false);
const matchApplying = ref(false);
const matchCandidates = ref<MovieCandidate[]>([]);

// Movie library manager modal
const showLibModal = ref(false);
const showFolderPicker = ref(false);
const newLibLabel = ref('');
const newLibPath = ref('');
const newLibCat = ref('movie');
const editingMovieLibId = ref<string | null>(null);
const editMovieLibForm = ref({ label: '', root_path: '', category: 'movie' });

// Persistent Playlist / Watch Queue
const playlist = ref<PlaylistItem[]>([]);
const showPlaylistModal = ref(false);
const activeQueuePhoto = ref<PlaylistItem | null>(null);
const AUTO_PLAY_NEXT_KEY = 'spatial_album_auto_play_next';
const REPEAT_MODE_KEY = 'spatial_album_repeat_mode';
const SHUFFLE_KEY = 'spatial_album_shuffle';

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
// 由我们自己维护的全屏状态，不依赖 xgplayer 的 fullscreen-parent 类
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
const moviePlayerRef = ref<InstanceType<typeof ProVideoPlayer> | null>(null);
const photoPlayerRef = ref<InstanceType<typeof ProVideoPlayer> | null>(null);
const organizingId = ref<number | null>(null);

type PlayEntry = {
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

const visibleHistory = computed(() => continueList.value.filter((m) =>
  !hiddenHistoryIds.value.includes(m.movie_id) &&
  (historyCategory.value === 'all' || (m.category || 'movie') === historyCategory.value)
));
const hiddenHistoryMovies = computed(() => continueList.value.filter((m) => hiddenHistoryIds.value.includes(m.movie_id)));
const historyCategories = computed(() => {
  const cats = new Set<string>();
  continueList.value.forEach((m) => cats.add(m.category || 'movie'));
  return Array.from(cats).sort();
});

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
const queuePositionLabel = computed(() => {
  if (currentIndex.value < 0) return '—';
  return `${currentIndex.value + 1} / ${currentEntries.value.length}`;
});
const repeatLabel = computed(() => {
  if (repeatMode.value === 'all') return '🔁 列表循环';
  if (repeatMode.value === 'one') return '🔂 单项循环';
  return '↪ 不循环';
});

const categoryTabs = [
  { key: '', label: '🎬 全部' },
  { key: 'movie', label: '🎥 电影' },
  { key: 'series', label: '📺 剧集' },
  { key: 'anime', label: '🌸 动漫' },
  { key: 'jav', label: '🔞 JAV' },
];

function categoryLabel(cat?: string): string {
  if (cat === 'series') return '📺 剧集';
  if (cat === 'anime') return '🌸 动漫';
  if (cat === 'jav') return '🔞 JAV';
  return '🎥 电影';
}

function withPosterBust(url: string, movieId: number): string {
  const b = posterBump.value[movieId];
  if (!b || !url) return url;
  return `${url}${url.includes('?') ? '&' : '?'}v=${b}`;
}

let progressTimer: number | null = null;

async function loadLibraries() {
  try {
    const res = await api.getMovieLibraries();
    libraries.value = res.libraries || [];
  } catch {}
}

async function loadMovies(reset = false) {
  if (reset) {
    offset.value = 0;
    hasMore.value = false;
  } else if (loading.value || !hasMore.value) {
    return;
  }
  loading.value = true;
  try {
    const res = await api.getMovies({
      library_id: libraryId.value,
      category: category.value,
      scrape_status: scrapeStatus.value,
      genre: genre.value,
      year: year.value,
      query: query.value,
      only_watched: String(onlyWatched.value),
      offset: String(offset.value),
      limit: '40',
    });
    const list = res.movies || [];
    if (reset) {
      movies.value = list;
      continueList.value = res.continue_watching || [];
      genres.value = res.genres || [];
      years.value = res.years || [];
    } else {
      movies.value.push(...list);
    }
    hasMore.value = Boolean(res.has_more);
    offset.value = res.next_offset ?? movies.value.length;
  } catch (err: any) {
    showToast('加载影视墙失败: ' + err.message, 'error');
  } finally {
    loading.value = false;
  }
}

async function loadHistory() {
  try {
    const res = await api.getMovies({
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

onMounted(async () => {
  window.addEventListener('keydown', onPlaylistKeyDown);
  document.addEventListener('fullscreenchange', onFullscreenChange);
  document.addEventListener('webkitfullscreenchange', onFullscreenChange);
  window.addEventListener('mousemove', onPlayerStageMouseMove, { capture: true, passive: true });
  window.addEventListener('pointerdown', onStagePointerDown, { capture: true, passive: true });
  window.addEventListener('pointerup', onStagePointerUp, { capture: true, passive: true });
  window.addEventListener('pointercancel', onStagePointerUp, { capture: true, passive: true });
  await Promise.all([loadLibraries(), loadPlaylist()]);
  await loadMovies(true);
  await loadHistory();
});

async function loadPlaylist() {
  try {
    const res = await api.getPlaylist();
    playlist.value = res.items || [];
  } catch {}
}

async function handleRescan(background: boolean = true) {
  scanning.value = true;
  try {
    const res: any = await api.rescanMovies(undefined, background);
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
    await api.scrapeBatch({ category: category.value, only_unscraped: true });
    showToast('已发起「批量联网刮削未匹配影片」后台任务', 'ok');
    emit('open-tasks');
  } catch (err: any) {
    showToast('发起批量刮削失败: ' + err.message, 'error');
  }
}

async function handleBatchOrganizeJav() {
  try {
    await api.organizeJavBatch({ only_unscraped: false });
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
    const res = await api.organizeJav(m.movie_id);
    if (res.movie) applyUpdatedMovieToLists(res.movie);
    showToast(`整理完成：${res.organize?.code} → ${res.organize?.target_dir}`, 'ok', 4000);
  } catch (err: any) {
    showToast('JAV 单部整理失败: ' + err.message, 'error');
  } finally {
    organizingId.value = null;
  }
}

function startEditMovieLib(l: MovieLibrary) {
  editingMovieLibId.value = l.library_id;
  editMovieLibForm.value = { label: l.label, root_path: l.root_path, category: l.category || 'movie' };
}

async function saveEditMovieLib(lid: string) {
  try {
    await api.updateMovieLibrary(lid, editMovieLibForm.value);
    editingMovieLibId.value = null;
    showToast('影视库配置已更新', 'ok');
    await loadLibraries();
    await loadMovies(true);
  } catch (err: any) {
    showToast('更新影视库失败: ' + err.message, 'error');
  }
}

async function handleAddMovieLib(pathOverride?: string) {
  const path = (pathOverride ?? newLibPath.value).trim();
  if (!path) return;
  const parts = path.split('/').filter(Boolean);
  const lbl = newLibLabel.value.trim() || (parts.length ? parts[parts.length - 1] : '影视目录');
  try {
    await api.addMovieLibrary(lbl, path, newLibCat.value);
    newLibLabel.value = '';
    newLibPath.value = '';
    showToast(`已添加影视库「${lbl}」，正在扫描...`, 'ok');
    await handleRescan();
  } catch (err: any) {
    showToast('添加失败: ' + err.message, 'error');
  }
}

async function handleDeleteMovieLib(lid: string) {
  if (!confirm('确认从影视墙移除此目录？（不删除硬盘文件）')) return;
  await api.deleteMovieLibrary(lid);
  await loadLibraries();
  await loadMovies(true);
}

function openMovie(m: MovieItem, autoplay = false) {
  activeMovie.value = m;
  activeActor.value = '';
  actorMovies.value = [];
  const wPath = m.watch?.video_path || '';
  const epIdx = Math.max(0, (m.videos || []).findIndex(v => v.path === wPath));
  activeEpIdx.value = epIdx;
  const resumePos = (m.watch?.position_sec > 5 && !m.watch?.completed) ? m.watch.position_sec : 0;
  initialSeekTime.value = resumePos;
  curPlayerTime.value = resumePos;
  curPlayerDur.value = m.watch?.duration_sec || 0;
  isPlaying.value = autoplay;
  showPlayerPlaylist.value = true;
  if (autoplay) startProgressTicker();
}

async function showActorMovies(name: string) {
  const actor = name.trim();
  if (!actor) return;
  activeActor.value = actor;
  actorMovies.value = [];
  actorMoviesLoading.value = true;
  try {
    // 现有搜索接口按演员字段做模糊预筛，前端再按 actors 数组精确匹配
    const matched: MovieItem[] = [];
    let offset = 0;
    for (let page = 0; page < 10; page++) {
      const res = await api.getMovies({
        library_id: 'all',
        category: '',
        scrape_status: 'all',
        query: actor,
        offset: String(offset),
        limit: '120',
      });
      const list = (res.movies || []) as MovieItem[];
      matched.push(...list.filter((m) => (m.actors || []).includes(actor)));
      if (!res.has_more || !list.length) break;
      offset += list.length;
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
  persistProgress();
  // 暂停时控制栏要常显：把空闲态（隐藏控制栏 + 光标）撤掉
  clearStageIdle();
}

async function onPlayerEnded(dur: number) {
  curPlayerTime.value = dur;
  curPlayerDur.value = dur;
  await persistProgress();

  if (repeatMode.value === 'one') {
    const player = activeMovie.value ? moviePlayerRef.value : photoPlayerRef.value;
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
  const cached = [activeMovie.value, ...movies.value, ...actorMovies.value, ...continueList.value]
    .find((m) => m && m.movie_id === entry.mediaId);
  if (cached) return cached;
  try {
    const res = await api.getMovies({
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
    const item = entry.item || playlist.value.find((x) =>
      x.media_kind === 'photo' && x.media_id === entry.mediaId
    );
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
    const pool = candidates.length ? candidates : (repeatMode.value === 'all' || manual ? list : []);
    if (!pool.length) return null;
    return pool[Math.floor(Math.random() * pool.length)];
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

// ---- 全屏鼠标活动：控制栏唤出 + 光标自动隐藏 + 右侧列表 / 底部分区 ----
let stageIdleTimer: number | null = null;
let stageResizeObserver: ResizeObserver | null = null;

function getStageEl(): HTMLElement | null {
  return document.getElementById('movie-player-stage');
}

function isStageFullscreen(): boolean {
  return isImmersiveFullscreen();
}

function clearStageIdle() {
  if (stageIdleTimer !== null) {
    clearTimeout(stageIdleTimer);
    stageIdleTimer = null;
  }
  getStageEl()?.classList.remove('stage-idle');
}

// 指针位置与按下状态：底部控制区、播放列表内、或正按着鼠标时都不允许进空闲态。
// 之前只按时间收起控制栏，指针停在进度条上不动 3.2s 就会把整条控制栏
// （含进度条）切成 visibility:hidden + pointer-events:none——此时再按下去
// 命中的是下面的 video，拖动自然无效，还会误触播放/暂停。
const CONTROLS_ZONE_PX = 150;
let pointerX = 0;
let pointerY = 0;
let pointerDown = false;

/**
 * 判断「鼠标在屏幕哪一块」时用的矩形。
 * 全屏一律用视口：全屏元素可能被 xgplayer 换成播放器根节点（舞台的子节点），
 * 此时 #movie-player-stage 仍然停在原来卡片的位置（比如 300,200 起、1000×560），
 * 拿它的 rect 做判断会把屏幕下方/右侧的大片区域算成「舞台外」——
 * 鼠标在底部怎么划都没有反应，只有正好划过播放器自己接住的控件（倍速按钮）才唤得出来。
 */
function stageRect(): DOMRect {
  if (stageFullscreen.value || isImmersiveFullscreen()) {
    return new DOMRect(0, 0, window.innerWidth, window.innerHeight);
  }
  const stage = getStageEl();
  const rect = stage?.getBoundingClientRect();
  if (rect && rect.width > 0 && rect.height > 0) return rect;
  // 舞台矩形塌了（降级网页全屏 / 布局未完成）时退回画面本身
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

/** 指针是否落在舞台底部的控制栏感应区 */
function pointerInControlsZone(): boolean {
  const rect = stageRect();
  if (rect.width < 8 || rect.height < 8) return false;
  return pointerY >= rect.bottom - CONTROLS_ZONE_PX && pointerInRect(rect);
}

/** 指针是否落在右侧播放列表里（列表内也不该把控制栏收走） */
function pointerInPlaylist(): boolean {
  const pane = getStageEl()?.querySelector('.playlist-pane') as HTMLElement | null;
  if (!pane) return false;
  return pointerInRect(pane.getBoundingClientRect(), 2, 8);
}

function isInteracting(): boolean {
  const stage = getStageEl();
  if (stage?.querySelector('.pvp-settings-panel, .pvp-context-menu')) return true;
  return pointerDown || pointerInControlsZone() || pointerInPlaylist();
}

/** 鼠标一动就恢复光标并重新计时；全屏播放时空闲后连控制栏带光标一起收起（暂停时不动） */
function markStageActivity() {
  const stage = getStageEl();
  clearStageIdle();
  if (!stage || !(stageFullscreen.value || isImmersiveFullscreen())) return;
  if (isInteracting()) return;
  stageIdleTimer = window.setTimeout(() => {
    stageIdleTimer = null;
    if (!(stageFullscreen.value || isImmersiveFullscreen())) return;
    if (isInteracting()) return;
    // 用 video.paused 判断，不再依赖 xgplayer 的 xgplayer-inactive：
    // 全屏目标换成舞台后，它内部的 active 状态会被 mouseenter 反复重置，靠不住。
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
  (moviePlayerRef.value as any)?.pokeControls?.(true);
}

function onStagePointerUp() {
  if (!pointerDown) return;
  pointerDown = false;
  // 松手后重新起空闲计时；指针还停在控制栏/列表上时 markStageActivity 会直接跳过
  markStageActivity();
  (moviePlayerRef.value as any)?.pokeControls?.(isInteracting());
}


/**
 * 鼠标活动统一在 window 的「捕获阶段」处理。
 * 之前挂在 #movie-player-stage 的 @mousemove 上，只要播放器内部（xgplayer / 视频元素）
 * 对 mousemove 做了处理，舞台这层就可能收不到，表现为「只有鼠标晃到右侧、列表重新布局时
 * 才顺带把底部控制栏带出来」。捕获阶段先于所有子节点执行，谁也拦不住。
 */
function onPlayerStageMouseMove(ev: MouseEvent) {
  // 先记录指针位置：空闲判定要用它判断「指针是不是正停在控制栏/列表上」
  pointerX = ev.clientX;
  pointerY = ev.clientY;

  const stage = getStageEl();
  if (!stage) return;
  // CSS 全屏不会触发 fullscreenchange，靠鼠标活动顺带复核一次（200ms 节流，避免频繁测量）
  const now = Date.now();
  if (now - lastFsProbe > 200) {
    lastFsProbe = now;
    refreshStageFullscreen();
  }
  // 唤醒控制栏这一步不再做任何几何筛选：只要有鼠标活动就亮。
  // 以前这里先判断「指针是否在舞台矩形内」，矩形一旦失准（全屏降级成 CSS 全屏、
  // 播放器被移出舞台、舞台塌成 0 高），整条唤出链路就静默失效，
  // 代价是「怎么划都出不来」；而多亮几次没有任何代价。
  markStageActivity();
  (moviePlayerRef.value as any)?.pokeControls?.(isInteracting());

  // 下面只决定右侧播放列表的显隐，才需要精确矩形
  const rect = stageRect();
  if (rect.width < 8 || rect.height < 8) return;
  if (
    ev.clientX < rect.left ||
    ev.clientX > rect.right ||
    ev.clientY < rect.top ||
    ev.clientY > rect.bottom
  ) {
    return;
  }

  if (!isStageFullscreen()) return;
  if (playlistPinned.value) return;

  // 指针在播放器设置卡片或播放列表内时，保持当前列表状态不抢焦点
  const settingsEl = stage.querySelector('.pvp-settings-panel') as HTMLElement | null;
  if (settingsEl && pointerInRect(settingsEl.getBoundingClientRect(), 8, 8)) {
    return;
  }

  // 指针在播放列表内：绝不自动收起，方便滚动/点选
  const pane = stage.querySelector('.playlist-pane') as HTMLElement | null;
  if (pane) {
    const pr = pane.getBoundingClientRect();
    const insidePane =
      ev.clientX >= pr.left - 2 &&
      ev.clientX <= pr.right + 2 &&
      ev.clientY >= pr.top - 8 &&
      ev.clientY <= pr.bottom + 8;
    if (insidePane) {
      showPlayerPlaylist.value = true;
      return;
    }
  }

  // 下方是控制栏（进度条 / 音量 / 全屏），此时只出控制栏、不弹列表
  if (ev.clientY > rect.bottom - 120) {
    showPlayerPlaylist.value = false;
    return;
  }
  // 右侧是播放列表
  const distance = rect.right - ev.clientX;
  if (distance <= 120) {
    showPlayerPlaylist.value = true;
  } else if (distance >= 210) {
    showPlayerPlaylist.value = false;
  }
}

let lastFsProbe = 0;

/**
 * 是否处于「沉浸式全屏」。除了原生 Fullscreen API，还要认两种实际会遇到的情形：
 *  1. xgplayer 在 iframe / 全屏被拒时退回 CSS 全屏，给节点挂 xgplayer-fullscreen-parent；
 *  2. 它把 fixed 挂到舞台内部的节点上，舞台自身的矩形根本没变，
 *     只能按「播放器容器是否已经铺满视口」来判断。
 * 只认 document.fullscreenElement 的话，这两种情况 stageFullscreen 恒为 false，
 * 整套唤出与空闲逻辑会被整段跳过：底部怎么划都没反应，光标也不收，
 * 只剩播放器自己接住的控件（倍速按钮）能把控制栏带出来。
 */
function isImmersiveFullscreen(): boolean {
  const stage = getStageEl();
  if (!stage) return false;
  const fullEl = document.fullscreenElement || (document as any).webkitFullscreenElement;
  if (fullEl && (fullEl === stage || stage.contains(fullEl))) return true;
  if (stage.classList.contains('pvp-web-fullscreen')) return true;
  const box = stage.querySelector('.pvp-root') as HTMLElement | null;
  const rect = box?.getBoundingClientRect();
  return Boolean(
    rect && rect.width >= window.innerWidth * 0.85 && rect.height >= window.innerHeight * 0.85
  );
}

function refreshStageFullscreen() {
  const val = isImmersiveFullscreen();
  if (val !== stageFullscreen.value) stageFullscreen.value = val;
}

function onFullscreenChange() {
  const fullEl = document.fullscreenElement || (document as any).webkitFullscreenElement;
  refreshStageFullscreen();
  if (fullEl || getStageEl()?.classList.contains('pvp-web-fullscreen')) {
    if (!playlistPinned.value) showPlayerPlaylist.value = false;
  } else {
    clearStageIdle();
    // 退出全屏后列表恢复成普通右侧栏（之前会被置为隐藏，导致小屏播放看不到播放列表）
    playlistPinned.value = false;
    showPlayerPlaylist.value = true;
  }
}

// 弹窗宽度是按窗口 95vw / 980px 限制的，窗口宽不代表舞台宽：
// 用 ResizeObserver 根据舞台实际宽度切换单列/双列，窄窗口也不再把列表挤到看不见。
function setupStageObserver() {
  const stage = getStageEl();
  stageResizeObserver?.disconnect();
  stageResizeObserver = null;
  if (!stage) return;
  stageResizeObserver = new ResizeObserver((entries) => {
    const width = entries[0]?.contentRect.width || 0;
    if (!width) return;
    // 舞台不足 820px 时视频已放不下一块像样的画面，列表改到下方整行显示
    stage.classList.toggle('stage-narrow', width < 820);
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

// 舞台同时是 xgplayer 的全屏目标，它会往这个节点上挂 xgplayer-fullscreen-parent。
// 用 :class 绑定会让 Vue 重写 class 时把这层抹掉（曾导致退出全屏残留黑底），
// 所以状态类只能用 classList 手动维护。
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
  if (!isPlaying.value || (!activeMovie.value && !activeQueuePhoto.value)) return;
  const target = ev.target as HTMLElement | null;
  if (target) {
    const tag = target.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
  }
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
    const res = await api.addToPlaylist({
      media_kind: 'movie',
      media_id: m.movie_id,
      episode_index: epIdx,
      title: m.episode_count > 1 && v ? `${m.title} · ${v.name}` : m.title,
      subtitle: categoryLabel(m.category),
      video_path: v?.path || '',
      thumb_url: m.poster_url,
    });
    playlist.value = res.items || [];
    showToast(`已加入待播清单`, 'ok');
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
      await api.clearPlaylist();
      playlist.value = [];
    }
    let items: any[] = playlist.value;
    for (const m of list) {
      const eps = allEpisodes && m.videos?.length ? m.videos.map((_, i) => i) : [0];
      for (const ep of eps) {
        const v = m.videos?.[ep];
        const res = await api.addToPlaylist({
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
  if (!movies.value.length) {
    showToast('当前列表为空', 'info');
    return;
  }
  await enqueueMovies(movies.value, false, false);
  showToast(`已把当前列表加入待播（共 ${playlist.value.length} 项）`, 'ok');
}

async function playAllVisible() {
  if (!movies.value.length) {
    showToast('当前列表为空', 'info');
    return;
  }
  await enqueueMovies(movies.value, false, true);
  showToast(`已载入播放列表（共 ${playlist.value.length} 项）`, 'ok');
  if (playlist.value.length) await playPlaylistItem(playlist.value[0]);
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
    await api.clearPlaylist();
    let items: any[] = [];
    for (const item of reordered) {
      const res = await api.addToPlaylist(playlistPayload(item));
      items = res.items || items;
    }
    playlist.value = items as PlaylistItem[];
    if (activeQueuePhoto.value) {
      const photoId = activeQueuePhoto.value.media_id;
      activeQueuePhoto.value = playlist.value.find((x) => x.media_kind === 'photo' && x.media_id === photoId) || activeQueuePhoto.value;
    }
  } catch (err: any) {
    playlist.value = original;
    showToast('调整顺序失败: ' + err.message, 'error');
  }
}

async function removePlaylistItem(itemId: string) {
  try {
    const res = await api.removeFromPlaylist(itemId);
    playlist.value = res.items || [];
    showToast('已从待播清单移除', 'info');
  } catch (err: any) {
    showToast('移除失败: ' + err.message, 'error');
  }
}

async function handleClearPlaylist() {
  if (!playlist.value.length) return;
  await api.clearPlaylist();
  playlist.value = [];
  showToast('已清空待播清单', 'info');
}

async function playPlaylistItem(item: PlaylistItem) {
  showPlaylistModal.value = false;
  await playEntry(entryFromPlaylistItem(item));
}

async function handleRemoveEpisode(m: MovieItem, epPath: string, epIdx: number, deleteFile: boolean) {
  const msg = deleteFile
    ? `⚠️ 危险操作：确认彻底删除该分集硬盘文件？\n${epPath}`
    : `确认仅从剧集列表移除该文件条目？（保留硬盘原文件）`;
  if (!confirm(msg)) return;
  try {
    const res = await api.removeMovieEpisode(m.movie_id, epPath, deleteFile);
    if (res.movie_deleted) {
      movies.value = movies.value.filter(x => x.movie_id !== m.movie_id);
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
  const vpath = (m.videos?.[activeEpIdx.value]?.path) || '';
  try {
    const res: any = await api.saveWatchProgress(m.movie_id, {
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

async function closeMovie() {
  stopProgressTicker();
  await persistProgress();
  activeMovie.value = null;
  isPlaying.value = false;
  await loadMovies(true);
  await loadHistory();
}

async function showMovieDetails() {
  stopProgressTicker();
  await persistProgress();
  isPlaying.value = false;
  void loadHistory();
}

function playEpisode(idx: number) {
  activeEpIdx.value = idx;
  const m = activeMovie.value;
  const vpath = m?.videos?.[idx]?.path;
  const resumePos = (m && vpath && m.watch?.video_path === vpath && m.watch.position_sec > 5 && !m.watch.completed)
    ? m.watch.position_sec
    : 0;
  initialSeekTime.value = resumePos;
  curPlayerTime.value = resumePos;
  isPlaying.value = true;
  showPlayerPlaylist.value = true;
  startProgressTicker();
}

function applyUpdatedMovieToLists(updated: MovieItem) {
  posterBump.value = { ...posterBump.value, [updated.movie_id]: Date.now() };
  const idx = movies.value.findIndex(x => x.movie_id === updated.movie_id);
  if (idx >= 0) movies.value[idx] = updated;
  if (activeMovie.value?.movie_id === updated.movie_id) {
    activeMovie.value = updated;
  }
}

async function handleAutoScrape(m: MovieItem) {
  scrapingId.value = m.movie_id;
  showToast(`正在为「${m.title}」联网单部刮削...`, 'info');
  try {
    const res = await api.scrapeMovie(m.movie_id, { mode: 'auto' });
    if (res.movie) applyUpdatedMovieToLists(res.movie);
    showToast(`「${res.movie?.title || m.title}」单部刮削完成并写入 NFO/海报`, 'ok');
  } catch (err: any) {
    showToast(`自动刮削未匹配: ${err.message} — 正在打开手动搜索...`, 'warn', 3500);
    openManualMatch(m);
  } finally {
    scrapingId.value = null;
  }
}

function openManualMatch(m: MovieItem) {
  matchTarget.value = m;
  matchQuery.value = m.title || '';
  matchYear.value = m.year || '';
  matchSource.value = m.category === 'jav' ? 'jav' : 'auto';
  matchCandidates.value = [];
  showMatchModal.value = true;
  searchMatchCandidates();
}

async function searchMatchCandidates() {
  if (!matchTarget.value) return;
  matchLoading.value = true;
  try {
    const res = await api.getMovieCandidates(
      matchTarget.value.movie_id,
      matchQuery.value.trim(),
      matchYear.value.trim(),
      matchSource.value
    );
    matchCandidates.value = res.items || [];
  } catch (err: any) {
    showToast('搜索网络候选失败: ' + err.message, 'error');
  } finally {
    matchLoading.value = false;
  }
}

async function handleSetMovieCategory(m: MovieItem, newCat: string) {
  try {
    const res = await api.setMovieCategory(m.movie_id, newCat);
    if (res.movie) applyUpdatedMovieToLists(res.movie);
    showToast(`已标记为「${categoryLabel(newCat)}」`, 'ok');
  } catch (err: any) {
    showToast('标记分类失败: ' + err.message, 'error');
  }
}

async function handleDeleteMovie(m: MovieItem, deleteFiles: boolean) {
  const warnText = deleteFiles
    ? `⚠️ 危险操作：确认彻底删除「${m.title}」的硬盘目录与所有视频文件？\n路径：${m.folder_path}`
    : `确认仅从影视墙列表移除「${m.title}」？（保留硬盘文件）`;
  if (!confirm(warnText)) return;
  try {
    await api.deleteMovie(m.movie_id, deleteFiles);
    movies.value = movies.value.filter(x => x.movie_id !== m.movie_id);
    continueList.value = continueList.value.filter(x => x.movie_id !== m.movie_id);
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

async function applyMatchCandidate(cand: MovieCandidate) {
  if (!matchTarget.value) return;
  matchApplying.value = true;
  try {
    const res = await api.scrapeMovie(matchTarget.value.movie_id, {
      mode: 'apply',
      candidate: cand,
    });
    if (res.movie) applyUpdatedMovieToLists(res.movie);
    showToast(`已成功匹配「${res.movie?.title || cand.title}」并更新 NFO 与海报`, 'ok');
    showMatchModal.value = false;
  } catch (err: any) {
    showToast('应用匹配结果失败: ' + err.message, 'error');
  } finally {
    matchApplying.value = false;
  }
}

onUnmounted(() => {
  window.removeEventListener('keydown', onPlaylistKeyDown);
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
    <!-- Category Switcher -->
    <div style="display: flex; gap: 6px; flex-wrap: wrap; align-items: center;">
      <button
        v-for="tab in categoryTabs"
        :key="tab.key"
        class="btn-sm"
        :class="{ active: category === tab.key }"
        @click="category = tab.key; loadMovies(true)"
      >
        {{ tab.label }}
      </button>

      <div style="flex: 1;"></div>

      <select v-model="scrapeStatus" @change="loadMovies(true)" title="按 NFO 刮削状态筛选">
        <option value="all">📋 全部刮削状态</option>
        <option value="unscraped">⏳ 仅看未刮削</option>
        <option value="scraped">✅ 仅看已刮削</option>
      </select>
    </div>

    <!-- Toolbar -->
    <div class="toolbar">
      <select v-model="libraryId" @change="loadMovies(true)">
        <option value="all">🗂️ 全部影视库</option>
        <option v-for="l in libraries" :key="l.library_id" :value="l.library_id">
          [{{ categoryLabel(l.category) }}] {{ l.label }} ({{ l.movie_count }})
        </option>
      </select>

      <select v-model="genre" @change="loadMovies(true)">
        <option value="">🎭 全部类型</option>
        <option v-for="g in genres" :key="g" :value="g">{{ g }}</option>
      </select>

      <select v-model="year" @change="loadMovies(true)">
        <option value="">📅 全部年份</option>
        <option v-for="y in years" :key="y" :value="y">{{ y }}</option>
      </select>

      <input
        v-model="query"
        type="text"
        placeholder="搜索片名 / 导演 / 演员 / 番号..."
        @keyup.enter="loadMovies(true)"
      />
      <button @click="loadMovies(true)">搜索</button>

      <button :class="{ active: onlyWatched }" @click="onlyWatched = !onlyWatched; loadMovies(true)">
        🕒 观看记录
      </button>

      <button @click="showPlaylistModal = true" title="查看完整待播清单">
        📺 待播清单 ({{ playlist.length }})
      </button>
      <button @click="enqueueAllVisible" title="把当前筛选结果的影片加入待播清单">
        ➕ 全部加入待播
      </button>
      <button @click="playAllVisible" title="清空待播清单并从当前筛选结果的第一部开始连续播放">
        ▶ 播放当前列表
      </button>

      <button @click="handleBatchScrapeUnscraped" title="将未刮削作品加入后台队列逐一刮削并显示进度">
        ✨ 批量刮削未匹配
      </button>

      <button v-if="category === 'jav' || category === ''" @click="handleBatchOrganizeJav" title="按番号整理 JAV 目录结构并生成双封面/NFO">
        📦 整理 JAV
      </button>

      <button class="primary" :disabled="scanning" @click="handleRescan(true)">
        🔄 {{ scanning ? '正在提交扫描...' : '后台扫描影视库' }}
      </button>
      <button @click="showLibModal = true">⚙️ 影视目录 ({{ libraries.length }})</button>
    </div>

    <!-- 历史播放 / 继续观看 -->
    <div v-if="continueList.length && !onlyWatched && !query" class="cw-section">
      <div class="cw-head">
        <button
          class="cw-toggle"
          :aria-expanded="historyExpanded"
          @click="historyExpanded = !historyExpanded"
        >
          <span class="cw-caret">{{ historyExpanded ? '▾' : '▸' }}</span>
          <strong>▶ 历史播放</strong>
          <span class="cw-count">{{ visibleHistory.length }} 条</span>
          <span class="cw-hint">{{ historyExpanded ? '点击收起' : '点击展开' }}</span>
        </button>
        <div v-if="historyExpanded" class="cw-filters">
          <button :class="{ active: historyCategory === 'all' }" @click="historyCategory = 'all'">
            全部 {{ continueList.length }}
          </button>
          <button
            v-for="cat in historyCategories"
            :key="cat"
            :class="{ active: historyCategory === cat }"
            @click="historyCategory = cat"
          >
            {{ categoryLabel(cat) }} {{ continueList.filter(m => (m.category || 'movie') === cat).length }}
          </button>
          <button v-if="hiddenHistoryIds.length" @click="showHiddenHistory = !showHiddenHistory">
            已隐藏 {{ hiddenHistoryIds.length }}
          </button>
        </div>
      </div>

      <template v-if="historyExpanded">
      <ScrollArea v-if="visibleHistory.length" direction="x" thin class="cw-strip">
        <div
          v-for="m in visibleHistory"
          :key="'cw-' + m.movie_id"
          class="cw-card"
          @click="openMovie(m, true)"
        >
          <img :src="m.fanart_url" loading="lazy" />
          <div class="cw-overlay">
            <div class="cw-title">{{ m.title }}</div>
            <div class="cw-meta">
              {{ m.watch.completed ? '已看完' : `已看 ${formatDuration(m.watch.position_sec)} / ${formatDuration(m.watch.duration_sec)}` }}
            </div>
            <div class="cw-bar"><span :style="{ width: `${m.watch.percent}%` }"></span></div>
          </div>
          <button class="cw-hide" title="从历史记录移除（保留播放进度）" @click.stop="hideHistory(m)">✕</button>
        </div>
      </ScrollArea>
      <div v-else class="cw-empty">该分类暂无历史记录</div>

      <div v-if="showHiddenHistory && hiddenHistoryMovies.length" class="cw-hidden">
        <span>已隐藏记录：</span>
        <button v-for="m in hiddenHistoryMovies" :key="'hid-' + m.movie_id" @click="restoreHistory(m)">
          ↩ {{ m.title }}
        </button>
      </div>
      </template>
    </div>

    <!-- Poster Wall Grid -->
    <div v-if="!movies.length && !loading" class="sentinel">
      暂无影视作品，请点击右上角「⚙️ 影视目录」添加电影目录后点击「扫描影视库」
    </div>

    <div v-else class="poster-grid">
      <div
        v-for="m in movies"
        :key="m.movie_id"
        class="poster-card"
        @click="openMovie(m, false)"
      >
        <div class="poster-wrap">
          <img :src="withPosterBust(m.poster_url, m.movie_id)" loading="lazy" />
          <div class="badges-tl">
            <span class="tag">{{ categoryLabel(m.category) }}</span>
            <span v-if="m.rating > 0" class="tag" style="background: rgba(245,158,11,0.9); color: var(--ui-bg);">★ {{ m.rating }}</span>
            <span v-if="m.episode_count > 1" class="tag">{{ m.episode_count }}集</span>
          </div>
          <div class="badges-tr">
            <span v-if="!m.has_nfo" class="tag" style="background: rgba(245,158,11,0.92); color: var(--ui-bg);">待刮削</span>
            <span v-if="m.year" class="tag">{{ m.year }}</span>
          </div>
          <div v-if="m.watch?.percent > 0" class="poster-progress">
            <span :style="{ width: `${m.watch.percent}%` }"></span>
          </div>
        </div>
        <div class="poster-title" :title="m.title">{{ m.title }}</div>
        <div class="poster-sub" style="display: flex; align-items: center; justify-content: space-between; gap: 4px;">
          <span style="overflow: hidden; text-overflow: ellipsis;">
            {{ m.genres.slice(0, 2).join(' · ') || (m.has_nfo ? '已刮削' : '待刮削') }}
          </span>
          <span style="display: inline-flex; gap: 4px; flex-shrink: 0;">
            <button
              class="card-mini-btn"
              :disabled="scrapingId === m.movie_id"
              :title="m.has_nfo ? '单部重新自动刮削' : '单部立即自动刮削'"
              @click.stop="handleAutoScrape(m)"
            >
              {{ scrapingId === m.movie_id ? '...' : '✨' }}
            </button>
            <button
              class="card-mini-btn"
              title="加入待播清单"
              @click.stop="addMovieToQueue(m, 0)"
            >
              ➕
            </button>
            <button
              v-if="m.category === 'jav'"
              class="card-mini-btn"
              :disabled="organizingId === m.movie_id"
              title="整理归档该 JAV 影片并生成双封面/NFO"
              @click.stop="handleOrganizeJav(m)"
            >
              📦
            </button>
            <button
              class="card-mini-btn"
              title="从网络手动搜索并匹配该作品"
              @click.stop="openManualMatch(m)"
            >
              🔍
            </button>
            <button
              class="card-mini-btn"
              style="color: var(--ui-err-soft);"
              title="删除该影视作品"
              @click.stop="handleDeleteMovie(m, false)"
            >
              🗑️
            </button>
          </span>
        </div>
      </div>
    </div>

    <div ref="sentinelRef" class="sentinel" style="text-align: center; padding: 20px; color: var(--muted); font-size: 13px;">
      <span v-if="loading">⏳ 正在自动加载更多影片...</span>
      <span v-else-if="hasMore">向下滚动自动加载更多</span>
      <span v-else-if="movies.length > 0">已展示全部 {{ movies.length }} 部影视</span>
    </div>

    <!-- Movie Detail & Player Modal -->
    <div v-if="activeMovie" class="modal-backdrop" @click.self="closeMovie">
      <div class="modal-box" style="max-width: 980px; width: 95vw; max-height: 92vh; overflow-y: auto; padding: 0;">
        <!-- 鼠标活动统一由 window 捕获阶段处理，这里不再监听 @mousemove -->
        <div
          v-if="isPlaying"
          id="movie-player-stage"
          class="player-stage"
        >
          <div class="player-main">
            <div style="background: #000; position: relative;">
              <ProVideoPlayer
                ref="moviePlayerRef"
                :src="`/api/v1/movies/${activeMovie.movie_id}/stream?index=${activeEpIdx}`"
                media-kind="movie"
                :media-id="activeMovie.movie_id"
                :episode-index="activeEpIdx"
                :initial-time="initialSeekTime"
                :poster="withPosterBust(activeMovie.fanart_url || activeMovie.poster_url, activeMovie.movie_id)"
                :title="activeMovie.title"
                :autoplay="true"
                fullscreen-target-id="movie-player-stage"
                :playlist-open="stageFullscreen && showPlayerPlaylist"
                @timeupdate="onPlayerTimeUpdate"
                @pause="onPlayerPause"
                @ended="onPlayerEnded"
                @prev="playPrev"
                @next="playNext()"
                @toggle-playlist="togglePlayerPlaylist"
              />
              <button
                class="modal-close stage-top-close"
                style="position: absolute; top: 10px; right: 12px; z-index: 35; background: rgba(0,0,0,0.68); border-radius: 999px; width: 34px; height: 34px;"
                @click="closeMovie"
              >✕</button>
            </div>
            <div class="player-nav">
              <button class="btn-sm" title="上一个 (PageUp / B)" @click="playPrev">⏮ 上一个</button>
              <button class="btn-sm" title="下一个 (PageDown / N)" @click="playNext()">⏭ 下一个</button>
              <span class="pl-counter">{{ queuePositionLabel }}</span>
              <button
                class="btn-sm"
                :class="{ primary: showPlayerPlaylist }"
                title="显示/隐藏播放列表 (P)"
                @click="togglePlayerPlaylist"
              >📋 列表</button>
              <button class="btn-sm" :title="repeatLabel" @click="cycleRepeatMode">{{ repeatLabel }}</button>
              <button
                class="btn-sm"
                :class="{ primary: shuffleEnabled }"
                title="随机播放"
                @click="toggleShuffle"
              >🔀 {{ shuffleEnabled ? '随机' : '顺序' }}</button>
              <button class="btn-sm" title="返回详情：刮削、手动匹配、整理、移出/删除等" @click="showMovieDetails">📝 详情</button>
              <label class="chk-lbl"><input v-model="autoPlayNext" type="checkbox" /> 连播</label>
            </div>
          </div>
          <aside v-if="showPlayerPlaylist" class="playlist-pane">
            <div class="pl-head">
              <strong>播放列表</strong>
              <span class="pl-head-sub">{{ currentEntries.length }} 项</span>
            </div>
            <div class="pl-scroll sa-scroll--y sa-scroll--thin">
              <template v-if="activeMovie && activeMovie.videos.length > 1">
                <div class="pl-section-title">本片剧集 · {{ activeMovie.videos.length }}</div>
                <div
                  v-for="(v, idx) in activeMovie.videos"
                  :key="'ep-' + v.path"
                  class="pl-row"
                  :class="{ active: activeEpIdx === idx }"
                  @click="playEpisode(idx)"
                >
                  <span class="pl-index">{{ idx + 1 }}</span>
                  <div class="pl-text">
                    <div class="pl-title">{{ v.name }}</div>
                    <div class="pl-sub">{{ formatBytes(v.size) }}</div>
                  </div>
                  <span v-if="activeEpIdx === idx" class="pl-playing">▶</span>
                </div>
              </template>
              <div class="pl-section-title">待播清单 · {{ playlist.length }}</div>
              <div v-if="!playlist.length" class="pl-empty">在影片卡片或选集里点「➕ 待播」加入</div>
              <div
                v-for="(item, idx) in playlist"
                :key="item.item_id"
                class="pl-row"
                :class="{ active: currentKey === playlistEntryKey(item) }"
                @click="playPlaylistItem(item)"
              >
                <span class="pl-index">{{ idx + 1 }}</span>
                <img v-if="item.thumb_url" :src="item.thumb_url" class="pl-thumb" />
                <div class="pl-text">
                  <div class="pl-title">{{ item.title }}</div>
                  <div class="pl-sub">{{ item.subtitle }}</div>
                </div>
                <span class="pl-ops" @click.stop>
                  <button class="pl-op" title="上移" @click="movePlaylistItem(idx, -1)">↑</button>
                  <button class="pl-op" title="下移" @click="movePlaylistItem(idx, 1)">↓</button>
                  <button class="pl-op" title="从清单移除" @click="removePlaylistItem(item.item_id)">✕</button>
                </span>
              </div>

              <div
                class="pl-section-title pl-fold"
                :title="historyExpanded ? '点击收起历史播放' : '点击展开历史播放'"
                @click="historyExpanded = !historyExpanded"
              >
                <span>{{ historyExpanded ? '▾' : '▸' }} 历史播放 · {{ visibleHistory.length }}</span>
                <select
                  v-if="historyExpanded"
                  v-model="historyCategory"
                  class="pl-history-select"
                  title="按分类筛选历史"
                  @click.stop
                >
                  <option value="all">全部分类</option>
                  <option v-for="cat in historyCategories" :key="cat" :value="cat">{{ categoryLabel(cat) }}</option>
                </select>
              </div>
              <template v-if="historyExpanded">
              <div v-if="!visibleHistory.length" class="pl-empty">暂无历史播放记录</div>
              <div
                v-for="m in visibleHistory.slice(0, 30)"
                :key="'hist-' + m.movie_id"
                class="pl-row"
                :class="{ active: currentKey.startsWith(`movie:${m.movie_id}:`) }"
                @click="playHistoryMovie(m)"
              >
                <img v-if="m.poster_url" :src="withPosterBust(m.poster_url, m.movie_id)" class="pl-thumb" />
                <span v-else class="pl-index">▶</span>
                <div class="pl-text">
                  <div class="pl-title">{{ m.title }}</div>
                  <div class="pl-sub">
                    {{ categoryLabel(m.category) }} · {{ m.watch?.completed ? '已看完' : `${Math.round(m.watch?.percent || 0)}%` }}
                  </div>
                </div>
                <span class="pl-playing">▶</span>
              </div>
              </template>
            </div>
          </aside>
        </div>

        <div v-else class="movie-hero" :style="{ backgroundImage: `url('${withPosterBust(activeMovie.fanart_url, activeMovie.movie_id)}')` }">
          <div class="movie-hero-grad">
            <button class="modal-close" style="position: absolute; top: 14px; right: 16px;" @click="closeMovie">✕</button>
            <img :src="withPosterBust(activeMovie.poster_url, activeMovie.movie_id)" class="movie-hero-poster" />
            <div style="flex: 1; display: flex; flex-direction: column; gap: 8px;">
              <h2 style="margin: 0; font-size: 22px; color: #fff;">{{ activeMovie.title }}</h2>
              <div v-if="activeMovie.original_title && activeMovie.original_title !== activeMovie.title" style="color: var(--muted); font-size: 13px;">
                {{ activeMovie.original_title }}
              </div>
              <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center;">
                <span class="tag">{{ categoryLabel(activeMovie.category) }}</span>
                <span v-if="!activeMovie.has_nfo" class="tag" style="background: rgba(245,158,11,0.92); color: var(--ui-bg);">⏳ 待刮削</span>
                <span v-if="activeMovie.year" class="tag">{{ activeMovie.year }}</span>
                <span v-if="activeMovie.rating > 0" class="tag" style="color: var(--ui-warn);">★ {{ activeMovie.rating }}</span>
                <span v-if="activeMovie.runtime_min" class="tag">{{ activeMovie.runtime_min }} 分钟</span>
                <span v-for="g in activeMovie.genres" :key="g" class="tag art">{{ g }}</span>
              </div>
              <div style="display: flex; gap: 10px; margin-top: 6px; flex-wrap: wrap; align-items: center;">
                <button class="primary" @click="playEpisode(activeEpIdx)">
                  {{ activeMovie.watch?.position_sec > 5 && !activeMovie.watch?.completed ? `▶ 继续播放 (${formatDuration(activeMovie.watch.position_sec)})` : '▶ 立即播放' }}
                </button>
                <button
                  :disabled="scrapingId === activeMovie.movie_id"
                  @click="handleAutoScrape(activeMovie)"
                >
                  {{ scrapingId === activeMovie.movie_id ? '⏳ 刮削中...' : (activeMovie.has_nfo ? '✨ 重新单部刮削' : '✨ 立即单部刮削') }}
                </button>
                <button @click="openManualMatch(activeMovie)">🔍 手动网络匹配</button>
                <button @click="playWholeMovie(activeMovie)" title="把所有分集加入播放列表并从第一集连播">⏯ 连续播放本片</button>
                <button @click="addMovieToQueue(activeMovie, activeEpIdx)">➕ 加入待播清单</button>
                <button
                  v-if="activeMovie.category === 'jav'"
                  :disabled="organizingId === activeMovie.movie_id"
                  @click="handleOrganizeJav(activeMovie)"
                >
                  {{ organizingId === activeMovie.movie_id ? '⏳ 整理中...' : '📦 JAV 整理归档' }}
                </button>
                <select
                  :value="activeMovie.category || 'movie'"
                  title="手动标记该作品类型 (电影/剧集/动漫/JAV)"
                  @change="handleSetMovieCategory(activeMovie, ($event.target as HTMLSelectElement).value)"
                >
                  <option value="movie">🎥 标记为电影</option>
                  <option value="series">📺 标记为剧集</option>
                  <option value="anime">🌸 标记为动漫</option>
                  <option value="jav">🔞 标记为 JAV</option>
                </select>
                <button class="btn-sm" @click="handleDeleteMovie(activeMovie, false)">
                  🧹 移出列表
                </button>
                <button class="danger btn-sm" @click="handleDeleteMovie(activeMovie, true)">
                  🗑️ 删除硬盘文件
                </button>
              </div>
            </div>
          </div>
        </div>

        <div style="padding: 18px 22px; display: flex; flex-direction: column; gap: 12px;">
          <div v-if="activeMovie.director || activeMovie.actors.length" style="font-size: 13px; color: var(--ui-text-soft); display: flex; flex-direction: column; gap: 4px;">
            <div v-if="activeMovie.director"><strong>导演：</strong>{{ activeMovie.director }}</div>
            <div v-if="activeMovie.actors.length" style="display: flex; align-items: center; flex-wrap: wrap; gap: 5px;">
              <strong>主演：</strong>
              <button
                v-for="a in activeMovie.actors"
                :key="a"
                class="actor-chip"
                :class="{ active: activeActor === a }"
                :title="`查看 ${a} 的所有作品`"
                @click="showActorMovies(a)"
              >{{ a }}</button>
            </div>
          </div>

          <div v-if="activeActor" class="actor-collection">
            <div class="actor-collection-head">
              <strong>🎬 {{ activeActor }} 的相关作品（{{ actorMovies.length }}）</strong>
              <button class="btn-sm" @click="activeActor = ''; actorMovies = []">收起</button>
            </div>
            <div v-if="actorMoviesLoading" class="actor-empty">加载中...</div>
            <div v-else-if="!actorMovies.length" class="actor-empty">暂无作品</div>
            <div v-else class="actor-grid">
              <div
                v-for="m in actorMovies"
                :key="m.movie_id"
                class="actor-card"
                :title="m.title"
                @click="openMovie(m, false)"
              >
                <img :src="m.poster_url" loading="lazy" />
                <div class="actor-card-title">{{ m.title }}</div>
                <div class="actor-card-sub">{{ m.year || '未知年份' }} · {{ categoryLabel(m.category) }}</div>
              </div>
            </div>
          </div>

          <p v-if="activeMovie.plot" style="margin: 0; font-size: 13px; line-height: 1.65; color: var(--ui-text-soft);">
            {{ activeMovie.plot }}
          </p>

          <div v-if="activeMovie.videos.length > 0" style="display: flex; flex-direction: column; gap: 8px;">
            <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;">
              <strong style="font-size: 13px; color: var(--ui-text-strong);">选集 / 视频文件 ({{ activeMovie.videos.length }})</strong>
              <label class="chk-lbl">
                <input v-model="autoPlayNext" type="checkbox" />
                <span>播完自动下一集 / 下一待播</span>
              </label>
            </div>
            <div style="display: flex; flex-direction: column; gap: 6px;">
              <div
                v-for="(v, idx) in activeMovie.videos"
                :key="v.path"
                class="row-card"
                style="padding: 8px 12px; background: var(--surface2);"
                :style="{ borderColor: isPlaying && activeEpIdx === idx ? 'var(--accent)' : '' }"
              >
                <div style="display: flex; align-items: center; gap: 8px; overflow: hidden; flex: 1;">
                  <button
                    :class="['btn-sm', isPlaying && activeEpIdx === idx ? 'primary' : '']"
                    @click="playEpisode(idx)"
                  >
                    ▶ {{ v.name }}
                  </button>
                  <span style="font-size: 11px; color: var(--muted);">{{ formatBytes(v.size) }}</span>
                </div>
                <div style="display: flex; gap: 5px; flex-shrink: 0;">
                  <button class="btn-sm" title="加入待播清单" @click="addMovieToQueue(activeMovie, idx)">➕ 待播</button>
                  <button class="btn-sm" title="仅从作品选集列表移除（不删硬盘文件）" @click="handleRemoveEpisode(activeMovie, v.path, idx, false)">🧹 移出列表</button>
                  <button class="danger btn-sm" title="彻底删除该分集硬盘文件" @click="handleRemoveEpisode(activeMovie, v.path, idx, true)">🗑️ 删文件</button>
                </div>
              </div>
            </div>
          </div>

          <div style="font-size: 11px; color: var(--muted);">路径：{{ activeMovie.folder_path }}</div>
        </div>
      </div>
    </div>

    <!-- Movie Library Manager Modal -->
    <div v-if="showLibModal" class="modal-backdrop" @click.self="showLibModal = false">
      <div class="modal-box" style="max-width: 680px;">
        <div class="modal-header">
          <span>⚙️ 影视库目录管理</span>
          <button class="modal-close" @click="showLibModal = false">✕</button>
        </div>

        <div class="toolbar">
          <select v-model="newLibCat" title="影视分类">
            <option value="movie">🎥 电影</option>
            <option value="series">📺 剧集</option>
            <option value="anime">🌸 动漫</option>
            <option value="jav">🔞 JAV</option>
          </select>
          <input v-model="newLibLabel" type="text" placeholder="库名称 (如: 日漫 / 电影)" style="max-width: 140px;" />
          <input v-model="newLibPath" type="text" placeholder="NAS 影视目录路径" style="flex: 1;" />
          <button class="btn-sm" @click="showFolderPicker = true">📂 浏览</button>
          <button class="primary btn-sm" @click="handleAddMovieLib()">+ 添加</button>
        </div>

        <div style="display: flex; flex-direction: column; gap: 8px; max-height: 360px; overflow-y: auto;">
          <div v-for="l in libraries" :key="l.library_id" class="row-card" style="flex-direction: column; align-items: stretch; gap: 8px;">
            <div style="display: flex; align-items: center; justify-content: space-between; width: 100%; gap: 10px;">
              <div>
                <span class="tag" style="margin-right: 8px;">{{ categoryLabel(l.category) }}</span>
                <strong style="color: var(--ui-text-strong);">{{ l.label }}</strong>
                <span class="pill" style="margin-left: 8px;">{{ l.movie_count }} 部</span>
                <div style="font-size: 12px; color: var(--muted);">{{ l.root_path }}</div>
              </div>
              <div style="display: flex; gap: 6px;">
                <button class="btn-sm" @click="startEditMovieLib(l)">✏️ 修改</button>
                <button class="danger btn-sm" @click="handleDeleteMovieLib(l.library_id)">移除</button>
              </div>
            </div>
            <div v-if="editingMovieLibId === l.library_id" style="display: flex; flex-wrap: wrap; gap: 8px; padding-top: 8px; border-top: 1px solid var(--border); align-items: center;">
              <select v-model="editMovieLibForm.category">
                <option value="movie">🎥 电影</option>
                <option value="series">📺 剧集</option>
                <option value="anime">🌸 动漫</option>
                <option value="jav">🔞 JAV</option>
              </select>
              <input v-model="editMovieLibForm.label" type="text" placeholder="名称" style="max-width: 140px;" />
              <input v-model="editMovieLibForm.root_path" type="text" placeholder="目录路径" style="flex: 1;" />
              <button class="primary btn-sm" @click="saveEditMovieLib(l.library_id)">保存</button>
              <button class="btn-sm" @click="editingMovieLibId = null">取消</button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Photo Video Playback Modal (from Watch Queue) -->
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
          <button
            class="btn-sm"
            :class="{ primary: shuffleEnabled }"
            title="随机播放"
            @click="toggleShuffle"
          >🔀 {{ shuffleEnabled ? '随机' : '顺序' }}</button>
          <label class="chk-lbl"><input v-model="autoPlayNext" type="checkbox" /> 连播</label>
        </div>
      </div>
    </div>

    <!-- Standalone Playlist Drawer Modal -->
    <div v-if="showPlaylistModal" class="modal-backdrop" @click.self="showPlaylistModal = false">
      <div class="modal-box" style="max-width: 680px;">
        <div class="modal-header">
          <span>📺 视频待播清单 ({{ playlist.length }})</span>
          <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap;">
            <label class="chk-lbl">
              <input v-model="autoPlayNext" type="checkbox" />
              <span>播完自动连播</span>
            </label>
            <button class="btn-sm" :title="repeatLabel" @click="cycleRepeatMode">{{ repeatLabel }}</button>
            <button
              class="btn-sm"
              :class="{ primary: shuffleEnabled }"
              title="随机播放"
              @click="toggleShuffle"
            >🔀 {{ shuffleEnabled ? '随机' : '顺序' }}</button>
            <button v-if="playlist.length" class="btn-sm" @click="handleClearPlaylist">清空</button>
            <button class="modal-close" @click="showPlaylistModal = false">✕</button>
          </div>
        </div>

        <div style="display: flex; flex-direction: column; gap: 8px; max-height: 55vh; overflow-y: auto;">
          <div v-if="!playlist.length" style="text-align: center; padding: 30px; color: var(--muted);">
            待播清单为空。在影视卡片、剧集列表或空间相册视频上点击「➕」即可加入待播清单。
          </div>
          <div v-for="(item, idx) in playlist" :key="item.item_id" class="row-card">
            <div style="display: flex; align-items: center; gap: 10px; overflow: hidden;">
              <img v-if="item.thumb_url" :src="item.thumb_url" style="width: 44px; height: 44px; object-fit: cover; border-radius: 6px;" />
              <div style="overflow: hidden;">
                <strong style="color: var(--ui-text-bright);">{{ item.title }}</strong>
                <div style="font-size: 11px; color: var(--muted);">{{ item.subtitle }}</div>
              </div>
            </div>
            <div style="display: flex; gap: 6px; flex-shrink: 0;">
              <button class="btn-sm" title="上移" :disabled="idx === 0" @click="movePlaylistItem(idx, -1)">↑</button>
              <button class="btn-sm" title="下移" :disabled="idx === playlist.length - 1" @click="movePlaylistItem(idx, 1)">↓</button>
              <button class="primary btn-sm" @click="playPlaylistItem(item)">▶ 播放</button>
              <button class="btn-sm" title="仅从待播清单移除，不删文件" @click="removePlaylistItem(item.item_id)">✕ 移除</button>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- Manual Network Match Modal -->
    <div v-if="showMatchModal && matchTarget" class="modal-backdrop" @click.self="showMatchModal = false">
      <div class="modal-box" style="max-width: 820px; width: 94vw; max-height: 88vh; display: flex; flex-direction: column; gap: 12px;">
        <div class="modal-header">
          <span>🔍 手动网络匹配 · {{ matchTarget.title }}</span>
          <button class="modal-close" @click="showMatchModal = false">✕</button>
        </div>

        <div class="toolbar">
          <select v-model="matchSource" @change="searchMatchCandidates">
            <option value="auto">🌐 智能全源 (TMDB + Bangumi + TVMaze + 豆瓣 + iTunes + JAV)</option>
            <option value="tmdb">🎬 TMDB (电影 / 剧集)</option>
            <option value="bangumi">🌸 Bangumi 番剧计划 (动漫/特摄)</option>
            <option value="jikan">⛩️ MyAnimeList (Jikan 日英漫)</option>
            <option value="tvmaze">📺 TVMaze (欧美/国际剧集)</option>
            <option value="itunes">🍎 Apple TV / iTunes</option>
            <option value="douban">🫘 豆瓣电影</option>
            <option value="jav">🔞 JAV (R18.dev + DMM)</option>
          </select>
          <input
            v-model="matchQuery"
            type="text"
            placeholder="输入影片名、原名或番号..."
            style="flex: 1; min-width: 220px;"
            @keyup.enter="searchMatchCandidates"
          />
          <input
            v-model="matchYear"
            type="text"
            placeholder="年份 (可选)"
            style="max-width: 96px;"
            @keyup.enter="searchMatchCandidates"
          />
          <button class="primary btn-sm" :disabled="matchLoading" @click="searchMatchCandidates">
            {{ matchLoading ? '搜索中...' : '🔎 搜索候选' }}
          </button>
        </div>

        <div style="font-size: 12px; color: var(--muted);">
          当前路径：{{ matchTarget.folder_path }}
        </div>

        <div style="display: flex; flex-direction: column; gap: 10px; overflow-y: auto; max-height: 58vh; padding-right: 4px;">
          <div v-if="matchLoading" style="text-align: center; padding: 30px; color: var(--muted);">
            ⏳ 正在向网络媒体库查询匹配结果...
          </div>
          <div v-else-if="!matchCandidates.length" style="text-align: center; padding: 30px; color: var(--muted);">
            未找到匹配候选，请尝试删减文件名中的分辨率/字幕组标签，仅保留片名或番号重新搜索。
          </div>
          <div
            v-for="cand in matchCandidates"
            :key="`${cand.source}-${cand.source_id}-${cand.media_type}`"
            class="row-card"
            style="align-items: flex-start; gap: 14px;"
          >
            <img
              v-if="cand.poster_url"
              :src="cand.poster_url"
              style="width: 72px; aspect-ratio: 2/3; object-fit: cover; border-radius: 6px; flex-shrink: 0; background: var(--ui-bg-deep);"
            />
            <div style="flex: 1; display: flex; flex-direction: column; gap: 4px;">
              <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
                <strong style="color: var(--ui-text-bright); font-size: 15px;">{{ cand.title }}</strong>
                <span v-if="cand.year" class="tag">{{ cand.year }}</span>
                <span class="tag art">{{ cand.source.toUpperCase() }} · {{ cand.media_type }}</span>
                <span v-if="cand.rating > 0" class="tag" style="color: var(--ui-warn);">★ {{ cand.rating }}</span>
              </div>
              <div v-if="cand.original_title && cand.original_title !== cand.title" style="font-size: 12px; color: var(--muted);">
                {{ cand.original_title }}
              </div>
              <div v-if="cand.actors && cand.actors.length" style="font-size: 12px; color: var(--ui-text-soft);">
                演员：{{ cand.actors.slice(0, 5).join(' / ') }}
              </div>
              <p v-if="cand.overview" style="margin: 2px 0 0; font-size: 12px; color: var(--ui-muted); line-height: 1.5; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden;">
                {{ cand.overview }}
              </p>
            </div>
            <button
              class="primary btn-sm"
              style="flex-shrink: 0;"
              :disabled="matchApplying"
              @click="applyMatchCandidate(cand)"
            >
              {{ matchApplying ? '写入中...' : '✅ 应用匹配' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <FolderPickerModal
      :visible="showFolderPicker"
      @close="showFolderPicker = false"
      @select="newLibPath = $event"
      @select-and-add="handleAddMovieLib($event)"
    />
  </div>
</template>

<style scoped>
.cw-section {
  display: flex; flex-direction: column; gap: 8px;
}
.cw-head {
  display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
}
.cw-head > strong { font-size: 14px; color: var(--ui-text-strong); }
.cw-toggle {
  display: inline-flex; align-items: center; gap: 8px;
  background: transparent; border: none; padding: 0;
  font-size: 14px; font-weight: 700; color: var(--ui-text-strong); cursor: pointer;
}
.cw-toggle:hover { color: var(--ui-accent-soft); }
.cw-caret { font-size: 12px; color: var(--muted); }
.cw-count, .cw-hint { font-size: 11px; font-weight: 400; color: var(--muted); }
.cw-hint { color: var(--ui-faint); }
.cw-filters { display: flex; gap: 6px; flex-wrap: wrap; }
.cw-filters button {
  background: var(--surface2); border: 1px solid var(--border); color: var(--muted);
  border-radius: 999px; padding: 3px 10px; font-size: 11px; cursor: pointer;
}
.cw-filters button:hover, .cw-filters button.active {
  border-color: var(--accent); color: var(--ui-accent-soft);
}
/* 滚动条外观统一由 assets/scrollbar.css + ScrollArea 组件提供，此处只负责布局 */
.cw-strip { display: flex; gap: 12px; padding-bottom: 6px; }
.cw-empty { font-size: 12px; color: var(--muted); padding: 14px 4px; }
.cw-hidden {
  display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
  font-size: 11px; color: var(--muted);
}
.cw-hidden button {
  background: var(--surface2); border: 1px solid var(--border); color: var(--ui-text-soft);
  border-radius: 999px; padding: 3px 9px; cursor: pointer; font-size: 11px;
}
.cw-hidden button:hover { border-color: var(--ui-accent); color: var(--ui-accent-soft); }
.cw-hide {
  position: absolute; top: 6px; right: 6px; z-index: 2;
  width: 22px; height: 22px; border-radius: 50%;
  background: rgba(9, 13, 20, 0.78); border: 1px solid rgba(148, 163, 184, 0.45);
  color: var(--ui-text-soft); cursor: pointer; font-size: 11px; line-height: 1;
}
.cw-hide:hover { border-color: var(--ui-err); color: var(--ui-err-soft); }
.cw-card {
  position: relative; width: 240px; height: 136px; border-radius: 10px; overflow: hidden;
  flex-shrink: 0; cursor: pointer; border: 1px solid var(--border);
}
.cw-card img { width: 100%; height: 100%; object-fit: cover; }
.cw-overlay {
  position: absolute; inset: 0; padding: 10px;
  background: linear-gradient(to top, rgba(9,13,20,0.95) 0%, rgba(9,13,20,0.2) 70%);
  display: flex; flex-direction: column; justify-content: flex-end; gap: 4px;
}
.cw-title { font-size: 13px; font-weight: 650; color: #fff; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cw-meta { font-size: 11px; color: var(--muted); }
.cw-bar { height: 4px; border-radius: 99px; background: rgba(255,255,255,0.18); overflow: hidden; }
.cw-bar > span { display: block; height: 100%; background: var(--accent); }

.poster-grid {
  display: grid; grid-template-columns: repeat(auto-fill, minmax(168px, 1fr)); gap: 14px;
}
.poster-card {
  background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
  overflow: hidden; cursor: pointer; transition: border-color 0.15s, transform 0.15s;
}
.poster-card:hover { border-color: var(--accent); transform: translateY(-2px); }
.poster-wrap { position: relative; aspect-ratio: 2 / 3; background: var(--ui-surface-sunken); overflow: hidden; }
.poster-wrap img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-progress { position: absolute; left: 0; right: 0; bottom: 0; height: 4px; background: rgba(0,0,0,0.6); }
.poster-progress > span { display: block; height: 100%; background: var(--accent); }
.poster-title { padding: 8px 10px 2px; font-size: 13px; font-weight: 600; color: var(--ui-text-strong); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.poster-sub { padding: 0 10px 8px; font-size: 11px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.card-mini-btn {
  background: var(--ui-surface-alt); color: var(--ui-text); border: 1px solid var(--ui-border-alt); border-radius: 5px;
  padding: 1px 5px; font-size: 11px; cursor: pointer; line-height: 1.3;
}
.card-mini-btn:hover { border-color: var(--ui-accent); color: #fff; }

.movie-hero {
  position: relative; background-size: cover; background-position: center; min-height: 260px;
}
.movie-hero-grad {
  position: relative; padding: 24px; display: flex; gap: 20px; align-items: flex-end; flex-wrap: wrap;
  background: linear-gradient(to top, var(--ui-surface) 10%, rgba(16,23,36,0.72) 100%);
  min-height: 260px;
}
.movie-hero-poster {
  width: 140px; aspect-ratio: 2/3; object-fit: cover; border-radius: 8px;
  border: 1px solid rgba(255,255,255,0.2); box-shadow: 0 10px 30px rgba(0,0,0,0.6);
}

.actor-chip {
  background: var(--ui-surface-alt); color: var(--ui-text-soft); border: 1px solid var(--ui-border-alt); border-radius: 999px;
  padding: 2px 9px; font-size: 12px; cursor: pointer; line-height: 1.5;
}
.actor-chip:hover, .actor-chip.active { border-color: var(--ui-accent); color: var(--ui-accent-soft); }
.actor-collection {
  border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px;
  background: rgba(15, 23, 42, 0.55); display: flex; flex-direction: column; gap: 8px;
}
.actor-collection-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; font-size: 13px; color: var(--ui-text-strong); }
.actor-empty { font-size: 12px; color: var(--muted); padding: 8px 0; }
.actor-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(96px, 1fr)); gap: 8px; }
.actor-card {
  background: var(--surface2); border: 1px solid var(--border); border-radius: 6px;
  overflow: hidden; cursor: pointer; transition: border-color 0.15s;
}
.actor-card:hover { border-color: var(--accent); }
.actor-card img { width: 100%; aspect-ratio: 2/3; object-fit: cover; display: block; background: var(--ui-surface-sunken); }
.actor-card-title { padding: 4px 5px 0; font-size: 11px; color: var(--ui-text-strong); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.actor-card-sub { padding: 0 5px 5px; font-size: 10px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.player-stage {
  display: grid; grid-template-columns: minmax(0, 1fr) 300px; gap: 10px;
  align-items: start; background: var(--ui-bg-deep);
}
/* 播放列表未展开时不要保留第二列，否则视频右侧会留一块空白 */
.player-stage:not(:has(.playlist-pane)) {
  grid-template-columns: minmax(0, 1fr);
}
/* 舞台实际宽度不足（窗口窄 / 弹窗窄）时改单列，列表落到下方，避免被挤出可视区 */
.player-stage.stage-narrow {
  grid-template-columns: minmax(0, 1fr);
}
.player-stage.stage-narrow .playlist-pane {
  max-height: 280px;
}
.player-main { min-width: 0; display: flex; flex-direction: column; gap: 8px; }
.player-nav {
  display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
  padding: 6px 8px; background: var(--surface2); border: 1px solid var(--border); border-radius: 8px;
}
.pl-counter { font-size: 11px; color: var(--ui-accent-soft); padding: 0 4px; white-space: nowrap; }
.playlist-pane {
  background: var(--surface2); border: 1px solid var(--border); border-radius: 8px;
  overflow: hidden; max-height: min(70vh, 56.25vw); display: flex; flex-direction: column;
}
.pl-head {
  display: flex; justify-content: space-between; align-items: center;
  padding: 8px 10px; border-bottom: 1px solid var(--border); font-size: 13px; color: var(--ui-text-strong);
}
.pl-head-sub { font-size: 11px; color: var(--muted); }
.pl-scroll { overflow-y: auto; padding: 6px; display: flex; flex-direction: column; gap: 3px; }
.pl-section-title { font-size: 11px; color: var(--muted); padding: 6px 4px 2px; display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.pl-fold { cursor: pointer; user-select: none; border-radius: 4px; }
.pl-fold:hover { color: var(--ui-accent-soft); background: rgba(56, 189, 248, 0.08); }
.pl-history-select {
  background: var(--ui-surface-deep); border: 1px solid var(--ui-border-strong); border-radius: 4px;
  color: var(--ui-text-soft); font-size: 10px; padding: 2px 4px; cursor: pointer;
}
.pl-row {
  display: flex; align-items: center; gap: 6px; padding: 5px 6px; border-radius: 6px;
  cursor: pointer; border: 1px solid transparent; background: rgba(15, 23, 42, 0.45);
}
.pl-row:hover { border-color: var(--ui-border-strong); }
.pl-row.active { border-color: var(--accent); background: rgba(56, 189, 248, 0.12); }
.pl-index { font-size: 10px; color: var(--muted); width: 18px; text-align: right; flex-shrink: 0; }
.pl-thumb { width: 32px; height: 44px; object-fit: cover; border-radius: 3px; flex-shrink: 0; }
.pl-text { flex: 1; min-width: 0; }
.pl-title { font-size: 12px; color: var(--ui-text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pl-sub { font-size: 10px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pl-playing { color: var(--ui-accent); font-size: 11px; }
.pl-ops { display: flex; gap: 2px; flex-shrink: 0; }
.pl-op { background: transparent; border: none; color: var(--ui-muted); cursor: pointer; font-size: 11px; padding: 2px 3px; }
.pl-op:hover { color: var(--ui-accent-soft); }
.pl-empty { font-size: 11px; color: var(--muted); padding: 10px 6px; text-align: center; }

/* 全屏布局：统一支持原生 :fullscreen 与降级 .pvp-web-fullscreen */
.player-stage.pvp-web-fullscreen {
  position: fixed;
  inset: 0;
  z-index: 9999;
  width: 100vw;
  height: 100vh;
}
.player-stage:fullscreen,
.player-stage:-webkit-full-screen,
.player-stage.pvp-web-fullscreen,
.player-stage.stage-fullscreen-active {
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: 1fr;
  align-items: stretch;
  background: #000;
  overflow: hidden;
}
.player-stage:fullscreen .player-main,
.player-stage.pvp-web-fullscreen .player-main,
.player-stage.stage-fullscreen-active .player-main {
  height: 100%;
  min-height: 0;
  gap: 0;
}
.player-stage:fullscreen .player-main > div:first-child,
.player-stage.pvp-web-fullscreen .player-main > div:first-child,
.player-stage.stage-fullscreen-active .player-main > div:first-child {
  flex: 1;
  min-height: 0;
  height: 100%;
}
.player-stage:fullscreen .player-nav,
.player-stage.pvp-web-fullscreen .player-nav,
.player-stage.stage-fullscreen-active .player-nav,
.player-stage:fullscreen .stage-top-close,
.player-stage.pvp-web-fullscreen .stage-top-close,
.player-stage.stage-fullscreen-active .stage-top-close {
  display: none;
}
.player-stage:fullscreen :deep(.pvp-root),
.player-stage.pvp-web-fullscreen :deep(.pvp-root),
.player-stage.stage-fullscreen-active :deep(.pvp-root) {
  height: 100%;
  border: none;
  border-radius: 0;
}
.player-stage:fullscreen .playlist-pane,
.player-stage.pvp-web-fullscreen .playlist-pane,
.player-stage.stage-fullscreen-active .playlist-pane {
  position: absolute;
  right: 8px;
  top: 8px;
  bottom: 78px; /* 落在底部两行控制栏之上，不互相遮挡 */
  width: min(320px, 34vw);
  z-index: 25;
  max-height: none;
  border-radius: 10px;
  border: 1px solid var(--ui-border-strong);
  background: rgba(10, 14, 22, 0.96);
}

/* 全屏空闲：只隐藏光标，底栏显隐交给播放器自身设置（默认常显 / 可切换自动收起） */
.player-stage:fullscreen.stage-idle,
.player-stage.pvp-web-fullscreen.stage-idle,
.player-stage.stage-fullscreen-active.stage-idle {
  cursor: none !important;
}
.player-stage:fullscreen.stage-idle :deep(*),
.player-stage.pvp-web-fullscreen.stage-idle :deep(*),
.player-stage.stage-fullscreen-active.stage-idle :deep(*) {
  cursor: none !important;
}

@media (max-width: 1080px) {
  .playlist-pane { max-height: 280px; }
}
</style>

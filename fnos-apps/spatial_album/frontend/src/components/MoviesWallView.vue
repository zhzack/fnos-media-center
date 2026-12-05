<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue';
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
const autoPlayNext = ref(appSettings.value.video_auto_play_next);
const organizingId = ref<number | null>(null);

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

useInfiniteScroll(sentinelRef, () => !loading.value && hasMore.value, () => loadMovies(false));

onMounted(async () => {
  await Promise.all([loadLibraries(), loadPlaylist()]);
  await loadMovies(true);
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
  const wPath = m.watch?.video_path || '';
  const epIdx = Math.max(0, (m.videos || []).findIndex(v => v.path === wPath));
  activeEpIdx.value = epIdx;
  const resumePos = (m.watch?.position_sec > 5 && !m.watch?.completed) ? m.watch.position_sec : 0;
  initialSeekTime.value = resumePos;
  curPlayerTime.value = resumePos;
  curPlayerDur.value = m.watch?.duration_sec || 0;
  isPlaying.value = autoplay;
  if (autoplay) startProgressTicker();
}

function onPlayerTimeUpdate(cur: number, dur: number) {
  curPlayerTime.value = cur;
  curPlayerDur.value = dur;
}

function onPlayerPause(cur: number, dur: number) {
  curPlayerTime.value = cur;
  curPlayerDur.value = dur;
  persistProgress();
}

function onPlayerEnded(dur: number) {
  curPlayerTime.value = dur;
  curPlayerDur.value = dur;
  persistProgress();
  if (!autoPlayNext.value) return;
  if (activeMovie.value && activeEpIdx.value + 1 < activeMovie.value.videos.length) {
    playEpisode(activeEpIdx.value + 1);
    return;
  }
  if (playlist.value.length > 0) {
    const curIdx = playlist.value.findIndex(item =>
      activeQueuePhoto.value
        ? item.item_id === activeQueuePhoto.value.item_id
        : (activeMovie.value && item.media_kind === 'movie' && item.media_id === activeMovie.value.movie_id && item.episode_index === activeEpIdx.value)
    );
    const nextItem = curIdx >= 0 ? playlist.value[curIdx + 1] : playlist.value[0];
    if (nextItem) playPlaylistItem(nextItem);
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
  if (item.media_kind === 'photo') {
    activeMovie.value = null;
    activeQueuePhoto.value = item;
    isPlaying.value = true;
    return;
  }
  activeQueuePhoto.value = null;
  let m = movies.value.find(x => x.movie_id === item.media_id);
  if (!m) {
    try {
      const res = await api.getMovies({ limit: '120' });
      m = (res.movies || []).find((x: MovieItem) => x.movie_id === item.media_id);
    } catch {}
  }
  if (!m) {
    showToast('未找到该影片，可能已被删除', 'warn');
    return;
  }
  activeMovie.value = m;
  playEpisode(item.episode_index || 0);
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

onUnmounted(() => stopProgressTicker());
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

      <button @click="showPlaylistModal = true">
        📺 待播清单 ({{ playlist.length }})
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

    <!-- Continue Watching Strip -->
    <div v-if="continueList.length && !onlyWatched && !query" style="display: flex; flex-direction: column; gap: 8px;">
      <div style="font-size: 14px; font-weight: 700; color: #f1f5f9;">▶ 继续观看</div>
      <div style="display: flex; gap: 12px; overflow-x: auto; padding-bottom: 6px;">
        <div
          v-for="m in continueList"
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
        </div>
      </div>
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
            <span v-if="m.rating > 0" class="tag" style="background: rgba(245,158,11,0.9); color: #090d14;">★ {{ m.rating }}</span>
            <span v-if="m.episode_count > 1" class="tag">{{ m.episode_count }}集</span>
          </div>
          <div class="badges-tr">
            <span v-if="!m.has_nfo" class="tag" style="background: rgba(245,158,11,0.92); color: #090d14;">待刮削</span>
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
              style="color: #fca5a5;"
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
        <!-- Hero Banner / Video Player -->
        <div v-if="isPlaying" style="background: #000; position: relative;">
          <ProVideoPlayer
            :src="`/api/v1/movies/${activeMovie.movie_id}/stream?index=${activeEpIdx}`"
            media-kind="movie"
            :media-id="activeMovie.movie_id"
            :episode-index="activeEpIdx"
            :initial-time="initialSeekTime"
            :poster="withPosterBust(activeMovie.fanart_url || activeMovie.poster_url, activeMovie.movie_id)"
            :title="activeMovie.title"
            :autoplay="true"
            @timeupdate="onPlayerTimeUpdate"
            @pause="onPlayerPause"
            @ended="onPlayerEnded"
          />
          <button
            class="modal-close"
            style="position: absolute; top: 10px; right: 12px; z-index: 5; background: rgba(0,0,0,0.68); border-radius: 999px; width: 34px; height: 34px;"
            @click="closeMovie"
          >✕</button>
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
                <span v-if="!activeMovie.has_nfo" class="tag" style="background: rgba(245,158,11,0.92); color: #090d14;">⏳ 待刮削</span>
                <span v-if="activeMovie.year" class="tag">{{ activeMovie.year }}</span>
                <span v-if="activeMovie.rating > 0" class="tag" style="color: #fbbf24;">★ {{ activeMovie.rating }}</span>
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
          <div v-if="activeMovie.director || activeMovie.actors.length" style="font-size: 13px; color: #cbd5e1; display: flex; flex-direction: column; gap: 4px;">
            <div v-if="activeMovie.director"><strong>导演：</strong>{{ activeMovie.director }}</div>
            <div v-if="activeMovie.actors.length"><strong>主演：</strong>{{ activeMovie.actors.join(' / ') }}</div>
          </div>

          <p v-if="activeMovie.plot" style="margin: 0; font-size: 13px; line-height: 1.65; color: #cbd5e1;">
            {{ activeMovie.plot }}
          </p>

          <div v-if="activeMovie.videos.length > 0" style="display: flex; flex-direction: column; gap: 8px;">
            <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;">
              <strong style="font-size: 13px; color: #f1f5f9;">选集 / 视频文件 ({{ activeMovie.videos.length }})</strong>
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

          <!-- Inline Watch Queue Strip inside Player/Detail Modal -->
          <div v-if="playlist.length > 0" style="display: flex; flex-direction: column; gap: 6px; padding-top: 8px; border-top: 1px solid var(--border);">
            <div style="display: flex; align-items: center; justify-content: space-between;">
              <strong style="font-size: 13px; color: #f1f5f9;">📺 待播清单 ({{ playlist.length }})</strong>
              <button class="btn-sm" @click="handleClearPlaylist">清空清单</button>
            </div>
            <div style="display: flex; gap: 8px; flex-wrap: wrap;">
              <div
                v-for="item in playlist"
                :key="item.item_id"
                style="display: inline-flex; align-items: center; gap: 4px; background: var(--surface2); border: 1px solid var(--border); border-radius: 8px; padding: 3px 6px;"
              >
                <button class="btn-sm" style="border: none; background: transparent;" @click="playPlaylistItem(item)">
                  ▶ {{ item.title }}
                </button>
                <button class="btn-sm" style="border: none; background: transparent; color: #94a3b8;" title="仅从待播清单移除" @click="removePlaylistItem(item.item_id)">
                  ✕
                </button>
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
                <strong style="color: #f1f5f9;">{{ l.label }}</strong>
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
            :src="`/api/v1/photos/${activeQueuePhoto.media_id}/video`"
            media-kind="photo"
            :media-id="activeQueuePhoto.media_id"
            :title="activeQueuePhoto.title"
            :autoplay="true"
            @ended="onPlayerEnded"
          />
          <button
            class="modal-close"
            style="position: absolute; top: 10px; right: 12px; z-index: 6; background: rgba(0,0,0,0.7); border-radius: 999px; width: 34px; height: 34px;"
            @click="activeQueuePhoto = null; isPlaying = false"
          >✕</button>
        </div>
      </div>
    </div>

    <!-- Standalone Playlist Drawer Modal -->
    <div v-if="showPlaylistModal" class="modal-backdrop" @click.self="showPlaylistModal = false">
      <div class="modal-box" style="max-width: 680px;">
        <div class="modal-header">
          <span>📺 视频待播清单 ({{ playlist.length }})</span>
          <div style="display: flex; gap: 8px; align-items: center;">
            <label class="chk-lbl">
              <input v-model="autoPlayNext" type="checkbox" />
              <span>播完自动连播</span>
            </label>
            <button v-if="playlist.length" class="btn-sm" @click="handleClearPlaylist">清空</button>
            <button class="modal-close" @click="showPlaylistModal = false">✕</button>
          </div>
        </div>

        <div style="display: flex; flex-direction: column; gap: 8px; max-height: 55vh; overflow-y: auto;">
          <div v-if="!playlist.length" style="text-align: center; padding: 30px; color: var(--muted);">
            待播清单为空。在影视卡片、剧集列表或空间相册视频上点击「➕」即可加入待播清单。
          </div>
          <div v-for="item in playlist" :key="item.item_id" class="row-card">
            <div style="display: flex; align-items: center; gap: 10px; overflow: hidden;">
              <img v-if="item.thumb_url" :src="item.thumb_url" style="width: 44px; height: 44px; object-fit: cover; border-radius: 6px;" />
              <div style="overflow: hidden;">
                <strong style="color: #f8fafc;">{{ item.title }}</strong>
                <div style="font-size: 11px; color: var(--muted);">{{ item.subtitle }}</div>
              </div>
            </div>
            <div style="display: flex; gap: 6px; flex-shrink: 0;">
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
              style="width: 72px; aspect-ratio: 2/3; object-fit: cover; border-radius: 6px; flex-shrink: 0; background: #0b1220;"
            />
            <div style="flex: 1; display: flex; flex-direction: column; gap: 4px;">
              <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
                <strong style="color: #f8fafc; font-size: 15px;">{{ cand.title }}</strong>
                <span v-if="cand.year" class="tag">{{ cand.year }}</span>
                <span class="tag art">{{ cand.source.toUpperCase() }} · {{ cand.media_type }}</span>
                <span v-if="cand.rating > 0" class="tag" style="color: #fbbf24;">★ {{ cand.rating }}</span>
              </div>
              <div v-if="cand.original_title && cand.original_title !== cand.title" style="font-size: 12px; color: var(--muted);">
                {{ cand.original_title }}
              </div>
              <div v-if="cand.actors && cand.actors.length" style="font-size: 12px; color: #cbd5e1;">
                演员：{{ cand.actors.slice(0, 5).join(' / ') }}
              </div>
              <p v-if="cand.overview" style="margin: 2px 0 0; font-size: 12px; color: #94a3b8; line-height: 1.5; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden;">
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
.poster-wrap { position: relative; aspect-ratio: 2 / 3; background: #0c121e; overflow: hidden; }
.poster-wrap img { width: 100%; height: 100%; object-fit: cover; display: block; }
.poster-progress { position: absolute; left: 0; right: 0; bottom: 0; height: 4px; background: rgba(0,0,0,0.6); }
.poster-progress > span { display: block; height: 100%; background: var(--accent); }
.poster-title { padding: 8px 10px 2px; font-size: 13px; font-weight: 600; color: #f1f5f9; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.poster-sub { padding: 0 10px 8px; font-size: 11px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.card-mini-btn {
  background: #161f33; color: #e2e8f0; border: 1px solid #2a3750; border-radius: 5px;
  padding: 1px 5px; font-size: 11px; cursor: pointer; line-height: 1.3;
}
.card-mini-btn:hover { border-color: #38bdf8; color: #fff; }

.movie-hero {
  position: relative; background-size: cover; background-position: center; min-height: 260px;
}
.movie-hero-grad {
  position: relative; padding: 24px; display: flex; gap: 20px; align-items: flex-end; flex-wrap: wrap;
  background: linear-gradient(to top, #101724 10%, rgba(16,23,36,0.72) 100%);
  min-height: 260px;
}
.movie-hero-poster {
  width: 140px; aspect-ratio: 2/3; object-fit: cover; border-radius: 8px;
  border: 1px solid rgba(255,255,255,0.2); box-shadow: 0 10px 30px rgba(0,0,0,0.6);
}
</style>

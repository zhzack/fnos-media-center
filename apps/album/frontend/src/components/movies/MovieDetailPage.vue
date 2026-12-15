<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { movieApi } from '../../api/movieApi';
import { useToast } from '../../composables/useToast';
import { formatBytes, formatDuration } from '../../composables/useFormat';
import type { EpisodeMetaItem, MovieItem, MovieMediaInfo } from '../../types';
import { categoryLabel, isPlainLeftClick, movieDetailHref, moviePlayHref, withPosterBust } from './movieUtils';
import OnlineSourceStrip from './OnlineSourceStrip.vue';
import { prewarmHls } from '../../domains/cinema/composables/useHlsPrewarm';

const props = defineProps<{
  movie: MovieItem;
  activeEpIdx: number;
  autoPlayNext: boolean;
  posterBump: Record<number, number>;
  scrapingId: number | null;
  organizingId: number | null;
  activeActor: string;
  actorMovies: MovieItem[];
  actorMoviesLoading: boolean;
  hideJav?: boolean;
  inlinePlaying?: boolean;
}>();

const emit = defineEmits<{
  (e: 'back'): void;
  (e: 'play-episode', idx: number): void;
  (e: 'play-whole-movie', movie: MovieItem): void;
  (e: 'add-to-queue', movie: MovieItem, epIdx: number): void;
  (e: 'auto-scrape', movie: MovieItem): void;
  (e: 'manual-match', movie: MovieItem): void;
  (e: 'replace-movie', movie: MovieItem): void;
  (e: 'organize-jav', movie: MovieItem): void;
  (e: 'set-category', movie: MovieItem, category: string): void;
  (e: 'set-marks', movie: MovieItem, payload: { liked?: boolean; watched?: boolean; user_rating?: number }): void;
  (e: 'clear-scrape', movie: MovieItem): void;
  (e: 'clean-filenames', movie: MovieItem): void;
  (e: 'delete-movie', movie: MovieItem, deleteFiles: boolean): void;
  (e: 'show-actor', actor: string): void;
  (e: 'clear-actor'): void;
  (e: 'open-actor-movie', movie: MovieItem): void;
  (e: 'play-actor-movie', movie: MovieItem, list: MovieItem[]): void;
  (e: 'remove-episode', movie: MovieItem, epPath: string, epIdx: number, deleteFile: boolean): void;
  (e: 'open-merge', movie: MovieItem): void;
  (e: 'unmerge-movie', movie: MovieItem): void;
  (e: 'update:autoPlayNext', val: boolean): void;
  (e: 'switch-local', localMovie: MovieItem): void;
}>();

const { showToast } = useToast();
const isOnline = computed(() => props.movie.source_mode === 'online' || props.movie.movie_id <= 0);

const fanartList = ref<{ index: number; name: string; url: string }[]>([]);
const fanartIdx = ref(0);
const fanartHovered = ref(false);
const fanartAutoPlay = ref(true);
const mediaInfo = ref<MovieMediaInfo | null>(null);
const moreMenuOpen = ref(false);
const ratingOpen = ref(false);
const extMenuOpen = ref(false);
const selectedSeason = ref<number | null>(null);
const showEpFileRows = ref(false);
const episodeMetaMap = ref<Record<number, EpisodeMetaItem>>({});
const episodeMetaLoading = ref(false);
let fanartTimer: number | null = null;

function epProgressFor(vpath: string) {
  return props.movie.episode_progress?.[vpath] || null;
}

function epMetaFor(v: MovieItem['videos'][number], origIdx: number): EpisodeMetaItem | null {
  const epNum = typeof v.episode === 'number' && v.episode > 0 ? v.episode : origIdx + 1;
  return episodeMetaMap.value[epNum] || null;
}

const hasEpisodeMeta = computed(() => Object.keys(episodeMetaMap.value).length > 0);

async function loadEpisodeMeta(movieId: number, seasonNum: number | null) {
  episodeMetaMap.value = {};
  if (movieId <= 0 || seasonNum === null || (props.movie.videos?.length || 0) <= 1) return;
  episodeMetaLoading.value = true;
  try {
    const res = await movieApi.getEpisodeMeta(movieId, seasonNum);
    if (props.movie.movie_id !== movieId) return;
    const map: Record<number, EpisodeMetaItem> = {};
    for (const ep of res.episodes || []) {
      if (ep.episode > 0) map[ep.episode] = ep;
    }
    episodeMetaMap.value = map;
  } catch {
  } finally {
    episodeMetaLoading.value = false;
  }
}

function openExternalFromDetail(kind: 'potplayer' | 'iina' | 'mpv' | 'infuse' | 'm3u') {
  extMenuOpen.value = false;
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  const url = `${origin}/api/v1/movies/${props.movie.movie_id}/stream?index=${props.activeEpIdx}`;
  if (kind === 'm3u') {
    window.open(`/api/v1/movies/${props.movie.movie_id}/playlist.m3u?index=${props.activeEpIdx}`, '_blank');
    return;
  }
  const map: Record<string, string> = {
    potplayer: `potplayer://${url}`,
    iina: `iina://weblink?url=${encodeURIComponent(url)}`,
    mpv: `mpv://${url}`,
    infuse: `infuse://x-callback-url/play?url=${encodeURIComponent(url)}`,
  };
  window.location.href = map[kind];
  showToast(`正在唤起 ${kind.toUpperCase()}...`, 'info', 2500);
}

const isWatched = computed(() => Boolean(props.movie.watched || props.movie.watch?.completed));
const ratingScores = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10];
const seasonsList = computed(() => props.movie.seasons || []);

const activeSeasonNum = computed(() => {
  if (!seasonsList.value.length) return null;
  if (selectedSeason.value !== null && seasonsList.value.some((s) => s.season === selectedSeason.value)) {
    return selectedSeason.value;
  }
  const activeV = props.movie.videos?.[props.activeEpIdx];
  if (activeV && typeof activeV.season === 'number' && seasonsList.value.some((s) => s.season === activeV.season)) {
    return activeV.season;
  }
  return seasonsList.value[0].season;
});

const visibleEpisodes = computed(() => {
  const all = (props.movie.videos || []).map((v, idx) => ({ v, origIdx: idx }));
  if (!seasonsList.value.length || activeSeasonNum.value === null) {
    return all;
  }
  const filtered = all.filter((item) => (item.v.season ?? 1) === activeSeasonNum.value);
  return filtered.length ? filtered : all;
});

const activeEpLabel = computed(() => {
  const v = props.movie.videos?.[props.activeEpIdx];
  if (v && typeof v.episode === 'number' && v.episode > 0) {
    return `第 ${v.episode} 集`;
  }
  if ((props.movie.videos?.length || 0) > 1) {
    return `第 ${props.activeEpIdx + 1} 集`;
  }
  return '';
});

const playCtaLabel = computed(() => {
  const pos = props.movie.watch?.position_sec || 0;
  const done = Boolean(props.movie.watch?.completed);
  if (pos > 5 && !done) {
    return activeEpLabel.value
      ? `继续 ${activeEpLabel.value} · ${formatDuration(pos)}`
      : `继续播放 · ${formatDuration(pos)}`;
  }
  return activeEpLabel.value || '立即播放';
});

function formatEpChip(v: MovieItem['videos'][number], origIdx: number): string {
  if (typeof v.episode === 'number' && v.episode > 0) {
    return `第 ${v.episode} 集`;
  }
  return `P${origIdx + 1}`;
}

function selectSeason(seasonNumber: number) {
  selectedSeason.value = seasonNumber;
}

const hasDirtyFilename = computed(() =>
  (props.movie.videos || []).some((v) =>
    /(?:@|\.(?:com|net|org|cc|tv|me|io|vip)@|^\[[^\]]*\.[^\]]+\])/i.test(v.name || '')
  )
);

function stopFanartTimer() {
  if (fanartTimer !== null) {
    clearInterval(fanartTimer);
    fanartTimer = null;
  }
}

function syncFanartTimer() {
  stopFanartTimer();
  if (fanartList.value.length > 1 && fanartAutoPlay.value && !fanartHovered.value) {
    fanartTimer = window.setInterval(() => {
      if (fanartList.value.length > 1) {
        fanartIdx.value = (fanartIdx.value + 1) % fanartList.value.length;
      }
    }, 4000);
  }
}

async function loadMovieDetails(m: MovieItem, epIdx: number) {
  stopFanartTimer();
  fanartList.value = [];
  fanartIdx.value = 0;
  mediaInfo.value = null;
  moreMenuOpen.value = false;
  if (m.source_mode === 'online' || m.movie_id <= 0) return;

  const [fanartRes, infoRes] = await Promise.allSettled([
    movieApi.getMovieFanarts(m.movie_id),
    (m.videos || []).length > 0 ? movieApi.getMovieMediaInfo(m.movie_id, epIdx) : Promise.resolve(null),
  ]);

  if (props.movie.movie_id !== m.movie_id) return;

  if (fanartRes.status === 'fulfilled' && fanartRes.value) {
    fanartList.value = fanartRes.value.items || [];
    syncFanartTimer();
  }
  if (infoRes.status === 'fulfilled' && infoRes.value) {
    mediaInfo.value = infoRes.value.mediainfo || null;
    // Warm the exact cache the player will request; never force a rebuild.
    void prewarmHls(m.movie_id, epIdx, mediaInfo.value);
  }
}

const currentFanartUrl = computed(() => {
  if (isOnline.value) return props.movie.fanart_url || props.movie.poster_url || '';
  const item = fanartList.value[fanartIdx.value];
  if (item?.url) {
    return withPosterBust(item.url, props.movie.movie_id, props.posterBump);
  }
  return withPosterBust(props.movie.fanart_url || props.movie.poster_url, props.movie.movie_id, props.posterBump);
});

function stepFanart(delta: number) {
  const n = fanartList.value.length;
  if (n <= 1) return;
  fanartIdx.value = (fanartIdx.value + delta + n) % n;
  syncFanartTimer();
}

const formattedRuntime = computed(() => {
  const mins = props.movie.runtime_min || (mediaInfo.value?.duration_sec ? Math.round(mediaInfo.value.duration_sec / 60) : 0);
  if (!mins) return '';
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return h > 0 ? `${h} 小时 ${m} 分钟` : `${m} 分钟`;
});

const resolutionBadge = computed(() => {
  const h = mediaInfo.value?.height || 0;
  if (h >= 2000) return '4K';
  if (h >= 1000) return '1080P';
  if (h >= 700) return '720P';
  return '';
});

const castMembers = computed(() => {
  const list: { name: string; role: string; isDirector?: boolean; initials: string; hue: number }[] = [];
  const makeInitials = (name: string) => {
    const clean = name.trim();
    if (!clean) return '?';
    if (/[\u4e00-\u9fff]/.test(clean)) return clean.slice(0, 2);
    const parts = clean.split(/\s+/);
    return parts.length >= 2 ? (parts[0][0] + parts[1][0]).toUpperCase() : clean.slice(0, 2).toUpperCase();
  };
  const makeHue = (name: string) => {
    let hash = 0;
    for (let i = 0; i < name.length; i += 1) hash = (hash * 31 + name.charCodeAt(i)) % 360;
    return hash;
  };

  if (props.movie.director) {
    for (const d of props.movie.director.split(/[,/]/).map((s) => s.trim()).filter(Boolean)) {
      list.push({ name: d, role: '导演', isDirector: true, initials: makeInitials(d), hue: makeHue(d) });
    }
  }
  for (const a of props.movie.actors || []) {
    if (!a.trim()) continue;
    list.push({ name: a, role: '演员', isDirector: false, initials: makeInitials(a), hue: makeHue(a) });
  }
  return list;
});

const activeVideoPath = computed(
  () => props.movie.videos?.[props.activeEpIdx]?.path || props.movie.folder_path
);

async function copyPath() {
  try {
    await navigator.clipboard.writeText(activeVideoPath.value);
    showToast('已复制文件路径', 'ok', 1800);
  } catch {
    showToast('复制失败，请手动选中复制', 'warn');
  }
}

watch(
  () => [props.movie.movie_id, props.activeEpIdx, props.posterBump[props.movie.movie_id]],
  () => {
    const activeV = props.movie.videos?.[props.activeEpIdx];
    if (activeV && typeof activeV.season === 'number') {
      selectedSeason.value = activeV.season;
    } else if ((props.movie.seasons || []).length) {
      selectedSeason.value = props.movie.seasons![0].season;
    } else {
      selectedSeason.value = null;
    }
    showEpFileRows.value = (props.movie.videos?.length || 0) <= 1;
    void loadMovieDetails(props.movie, props.activeEpIdx);
  },
  { immediate: true }
);

watch(
  () => [props.movie.movie_id, activeSeasonNum.value] as const,
  ([mid, sNum]) => {
    void loadEpisodeMeta(mid, sNum);
  },
  { immediate: true }
);

watch(
  () => [fanartAutoPlay.value, fanartHovered.value, fanartList.value.length],
  syncFanartTimer
);

onBeforeUnmount(stopFanartTimer);

function onPosterPlayClick(ev: MouseEvent) {
  if (!isPlainLeftClick(ev)) return;
  ev.preventDefault();
  emit('play-episode', props.activeEpIdx);
}
function onActorCardPlay(ev: MouseEvent, am: MovieItem) {
  if (!isPlainLeftClick(ev)) return;
  ev.preventDefault();
  emit('play-actor-movie', am, props.actorMovies);
}
function onActorCardDetail(ev: MouseEvent, am: MovieItem) {
  if (!isPlainLeftClick(ev)) return;
  ev.preventDefault();
  emit('open-actor-movie', am);
}
</script>

<template>
  <div class="mdp-shell" :class="{ 'inline-playing': inlinePlaying }" @click="moreMenuOpen = false; ratingOpen = false; extMenuOpen = false">
    <!-- 全宽横版背景海报舞台（类似飞牛影视全屏页头 + 多张轮播） -->
    <section
      v-if="!inlinePlaying"
      class="mdp-hero"
      @mouseenter="fanartHovered = true"
      @mouseleave="fanartHovered = false"
    >
      <img
        :key="currentFanartUrl"
        :src="currentFanartUrl"
        class="mdp-hero-bg"
        :alt="movie.title"
      />
      <div class="mdp-hero-vignette"></div>

      <!-- 顶部返回与快速菜单栏 -->
      <div class="mdp-hero-topbar">
        <button class="mdp-back-pill" title="返回影视墙 (Esc)" @click="emit('back')">
          <span class="mdp-back-arrow">←</span>
          <span>返回影视库</span>
        </button>

        <div v-if="fanartList.length > 1" class="mdp-fanart-controls" @click.stop>
          <button class="mdp-fanart-btn" title="上一张横版海报" @click="stepFanart(-1)">‹</button>
          <div class="mdp-fanart-dots">
            <button
              v-for="(item, idx) in fanartList"
              :key="item.url"
              class="mdp-fanart-dot"
              :class="{ active: idx === fanartIdx }"
              :title="item.name"
              @click="fanartIdx = idx; syncFanartTimer()"
            ></button>
          </div>
          <span class="mdp-fanart-counter">{{ fanartIdx + 1 }} / {{ fanartList.length }}</span>
          <button class="mdp-fanart-btn" title="下一张横版海报" @click="stepFanart(1)">›</button>
          <button
            class="mdp-fanart-btn"
            :title="fanartAutoPlay ? '暂停横版海报轮播' : '开启横版海报轮播'"
            @click="fanartAutoPlay = !fanartAutoPlay"
          >
            {{ fanartAutoPlay ? '⏸' : '▶' }}
          </button>
        </div>
      </div>

      <!-- 下方叠加标题与片源主信息 -->
      <div class="mdp-hero-bottom">
        <div class="mdp-container mdp-hero-title-wrap">
          <a
            v-if="!isOnline"
            :href="moviePlayHref(movie.movie_id, activeEpIdx)"
            class="mdp-poster-side"
            title="点击直接播放（中键/右键可新标签页播放）"
            @click="onPosterPlayClick"
          >
            <img :src="withPosterBust(movie.poster_url, movie.movie_id, posterBump)" :alt="movie.title" />
          </a>
          <div v-else class="mdp-poster-side">
            <img v-if="movie.poster_url" :src="movie.poster_url" :alt="movie.title" />
          </div>
          <div class="mdp-title-block">
            <div class="mdp-title-eyebrow">
              <span class="mdp-cat-pill">{{ categoryLabel(movie.category) }}</span>
              <span v-if="isOnline" class="mdp-soft-pill" style="border-color: var(--brand); color: var(--brand);">🌐 在线片源</span>
              <span v-else-if="!movie.has_nfo" class="mdp-warn-pill">⏳ 待刮削</span>
              <span v-if="(movie.season_count || seasonsList.length) > 1" class="mdp-soft-pill">
                共 {{ movie.season_count || seasonsList.length }} 季
              </span>
              <span v-if="movie.episode_count > 1" class="mdp-soft-pill">共 {{ movie.episode_count }} 集</span>
            </div>
            <h1 class="mdp-title">{{ movie.title }}</h1>
            <div
              v-if="movie.original_title && movie.original_title !== movie.title"
              class="mdp-original-title"
            >
              {{ movie.original_title }}
            </div>
          </div>
        </div>
      </div>
    </section>

    <!-- 主内容区：操作条 + 元数据 + 简介 + 演职人员 + 选集 + 文件信息 -->
    <div class="mdp-container mdp-content">
      <div v-if="inlinePlaying" class="mdp-inline-head">
        <h2>{{ movie.title }}</h2>
        <span v-if="movie.original_title && movie.original_title !== movie.title" class="mdp-inline-orig">{{ movie.original_title }}</span>
      </div>
      <!-- Feiniu 风格操作栏与右侧技术规格徽章 -->
      <div class="mdp-action-bar">
        <div class="mdp-action-left">
          <button v-if="!inlinePlaying" class="mdp-play-cta" :disabled="isOnline && !movie.videos.length" @click="emit('play-episode', activeEpIdx)">
            <span class="cta-icon">▶</span>
            <span>{{ isOnline ? (movie.videos.length ? `在线播放 · ${playCtaLabel}` : '⏳ 正在寻源...') : playCtaLabel }}</span>
          </button>

          <template v-if="!isOnline">
          <button class="mdp-circle-btn" :class="{ liked: movie.liked }" :title="movie.liked ? '取消喜欢' : '标记喜欢 / 收藏'" @click="emit('set-marks', movie, { liked: !movie.liked })">{{ movie.liked ? '❤️' : '🤍' }}</button>
          <button class="mdp-circle-btn" :class="{ watched: isWatched }" :title="isWatched ? '已观看（点击取消）' : '标记为已观看'" @click="emit('set-marks', movie, { watched: !isWatched })">{{ isWatched ? '✅' : '👁️' }}</button>

          <!-- 个人打分弹出选择器 -->
          <div class="mdp-more-wrap" @click.stop>
            <button
              class="mdp-pill-btn"
              :class="{ scored: (movie.user_rating || 0) > 0 }"
              title="点击为本片个人打分（1-10分）"
              @click="ratingOpen = !ratingOpen; moreMenuOpen = false"
            >
              {{ (movie.user_rating || 0) > 0 ? `⭐ 我的 ${movie.user_rating} 分` : '☆ 个人评分' }}
            </button>
            <div v-if="ratingOpen" class="mdp-rating-popover">
              <div class="mdp-menu-title">给「{{ movie.title }}」打分（1 - 10）</div>
              <div class="mdp-score-grid">
                <button
                  v-for="s in ratingScores"
                  :key="s"
                  class="mdp-score-btn"
                  :class="{ active: movie.user_rating === s }"
                  @click="emit('set-marks', movie, { user_rating: s }); ratingOpen = false"
                >
                  {{ s }}
                </button>
              </div>
              <button
                v-if="(movie.user_rating || 0) > 0"
                class="mdp-menu-item"
                @click="emit('set-marks', movie, { user_rating: 0 }); ratingOpen = false"
              >
                清除个人评分
              </button>
            </div>
          </div>

          <button
            class="mdp-circle-btn"
            title="把所有分集加入待播清单并连播"
            @click="emit('play-whole-movie', movie)"
          >
            ⏯
          </button>
          <button
            class="mdp-circle-btn"
            title="加入待播清单"
            @click="emit('add-to-queue', movie, activeEpIdx)"
          >
            ➕
          </button>
          <button
            class="mdp-pill-btn"
            :disabled="scrapingId === movie.movie_id"
            :title="movie.has_nfo ? '重新自动刮削' : '联网自动刮削'"
            @click="emit('auto-scrape', movie)"
          >
            {{ scrapingId === movie.movie_id ? '⏳ 刮削中' : (movie.has_nfo ? '✨ 重刮削' : '✨ 自动刮削') }}
          </button>
          <button class="mdp-pill-btn" title="手动搜索候选匹配" @click="emit('manual-match', movie)">
            🔍 手动匹配
          </button>
          <button
            class="mdp-pill-btn"
            title="搜索更高质量的网络片源并安全替换当前本地视频文件（旧文件自动备份）"
            @click="emit('replace-movie', movie)"
          >
            🔄 换源洗版
          </button>

          <!-- 外部硬解播放器菜单 -->
          <div class="mdp-more-wrap" @click.stop>
            <button
              class="mdp-pill-btn"
              title="用本地 PotPlayer / IINA / MPV / Infuse 或 .m3u 播放"
              @click="extMenuOpen = !extMenuOpen; moreMenuOpen = false; ratingOpen = false"
            >
              📺 外部播放
            </button>
            <div v-if="extMenuOpen" class="mdp-more-menu">
              <div class="mdp-menu-title">外部硬解播放器</div>
              <button class="mdp-menu-item" @click="openExternalFromDetail('potplayer')">🎬 PotPlayer (Win)</button>
              <button class="mdp-menu-item" @click="openExternalFromDetail('iina')">🍏 IINA (macOS)</button>
              <button class="mdp-menu-item" @click="openExternalFromDetail('mpv')">⚡ MPV</button>
              <button class="mdp-menu-item" @click="openExternalFromDetail('infuse')">📱 Infuse</button>
              <div class="mdp-menu-divider"></div>
              <button class="mdp-menu-item" @click="openExternalFromDetail('m3u')">📥 下载 .m3u 全季列表</button>
            </div>
          </div>
          <button
            v-if="!hideJav && movie.category === 'jav'"
            class="mdp-pill-btn"
            :disabled="organizingId === movie.movie_id"
            @click="emit('organize-jav', movie)"
          >
            {{ organizingId === movie.movie_id ? '⏳ 整理中' : '📦 JAV 整理' }}
          </button>

          <!-- 更多操作菜单（分类切换、清理错误刮削与移出/删除） -->
          <div class="mdp-more-wrap" @click.stop>
            <button
              class="mdp-circle-btn"
              :class="{ active: moreMenuOpen }"
              title="更多操作：分类、清理刮削信息与移除"
              @click="moreMenuOpen = !moreMenuOpen; ratingOpen = false"
            >
              •••
            </button>
            <div v-if="moreMenuOpen" class="mdp-more-menu">
              <div class="mdp-menu-title">所属分类</div>
              <select
                :value="movie.category || 'movie'"
                @change="emit('set-category', movie, ($event.target as HTMLSelectElement).value); moreMenuOpen = false"
              >
                <option value="movie">🎥 电影</option>
                <option value="series">📺 剧集</option>
                <option value="anime">🌸 动漫</option>
                <option v-if="!hideJav" value="jav">🔞 JAV</option>
              </select>
              <div class="mdp-menu-divider"></div>
              <button
                class="mdp-menu-item"
                title="把同部剧的其他并列文件夹（如 S02 / 第2季）合并为同一部多季剧集"
                @click="moreMenuOpen = false; emit('open-merge', movie)"
              >
                🔗 合并同剧其他目录
              </button>
              <button
                v-if="(movie.merged_count || 0) > 0"
                class="mdp-menu-item"
                title="撤销跨目录合并并恢复独立卡片"
                @click="moreMenuOpen = false; emit('unmerge-movie', movie)"
              >
                ↩️ 解除跨目录合并 ({{ movie.merged_count }})
              </button>
              <button
                class="mdp-menu-item"
                title="移除视频文件名中的网站广告前缀（如 4k688.com@）"
                @click="moreMenuOpen = false; emit('clean-filenames', movie)"
              >
                ✂️ 规范清理视频文件名
              </button>
              <button
                class="mdp-menu-item"
                title="删除错配的 NFO/海报并恢复视频原始文件名"
                @click="moreMenuOpen = false; emit('clear-scrape', movie)"
              >
                🩹 清理刮削信息，还原原始名
              </button>
              <button class="mdp-menu-item" @click="moreMenuOpen = false; emit('delete-movie', movie, false)">
                🧹 仅移出影视墙（保留文件）
              </button>
              <button class="mdp-menu-item danger" @click="moreMenuOpen = false; emit('delete-movie', movie, true)">
                🗑️ 彻底删除硬盘文件
              </button>
            </div>
          </div>
          </template>
        </div>

        <div class="mdp-meta-right">
          <span v-if="movie.rating > 0" class="mdp-rating-badge">{{ movie.rating }} 分</span>
          <span v-if="movie.year" class="mdp-meta-text">{{ movie.year }}</span>
          <span v-if="formattedRuntime" class="mdp-meta-text">{{ formattedRuntime }}</span>
          <span v-if="movie.country" class="mdp-meta-text">{{ movie.country }}</span>
          <span v-for="g in movie.genres.slice(0, 4)" :key="g" class="mdp-genre-text">{{ g }}</span>
          <span v-if="resolutionBadge || movie.resolution_tier" class="mdp-tech-badge">
            {{ resolutionBadge || movie.resolution_tier }}
          </span>
          <span v-if="mediaInfo?.video?.codec" class="mdp-tech-badge">{{ mediaInfo.video.codec }}</span>
          <span v-if="mediaInfo?.video?.dynamic_range || movie.dynamic_range" class="mdp-tech-badge">
            {{ mediaInfo?.video?.dynamic_range || movie.dynamic_range }}
          </span>
          <span v-if="movie.audio_spec" class="mdp-tech-badge">{{ movie.audio_spec }}</span>
          <span v-if="mediaInfo?.container" class="mdp-tech-badge">{{ mediaInfo.container }}</span>
        </div>
      </div>

      <!-- 剧情简介 -->
      <p v-if="movie.plot" class="mdp-plot">{{ movie.plot }}</p>

      <!-- 演职人员横向头像列表（参考飞牛影视圆头像条 + 点击查关联作品） -->
      <section v-if="castMembers.length" class="mdp-section">
        <div class="mdp-section-head">
          <h2>演职人员</h2>
          <span v-if="activeActor" class="mdp-hint">正在查看「{{ activeActor }}」的相关作品</span>
        </div>
        <div class="mdp-cast-strip">
          <button
            v-for="person in castMembers"
            :key="`${person.role}:${person.name}`"
            class="mdp-cast-card"
            :class="{ active: activeActor === person.name }"
            :title="`打开 ${person.name} 的演员主页与作品分组`"
            @click="emit('show-actor', person.name)"
          >
            <div
              class="mdp-cast-avatar"
              :style="{
                background: `linear-gradient(135deg, hsl(${person.hue} 55% 32%), hsl(${(person.hue + 40) % 360} 62% 18%))`,
              }"
            >
              <span>{{ person.initials }}</span>
            </div>
            <div class="mdp-cast-name">{{ person.name }}</div>
            <div class="mdp-cast-role" :class="{ director: person.isDirector }">{{ person.role }}</div>
          </button>
        </div>

        <!-- 点击演员后的站内作品集展示 -->
        <div v-if="activeActor" class="mdp-actor-works">
          <div class="mdp-actor-works-head">
            <strong>🎬 {{ activeActor }} 的相关作品（{{ actorMovies.length }}）</strong>
            <button class="btn-sm" @click="emit('clear-actor')">收起</button>
          </div>
          <div v-if="actorMoviesLoading" class="mdp-actor-empty">加载中...</div>
          <div v-else-if="!actorMovies.length" class="mdp-actor-empty">暂无相关作品</div>
          <div v-else class="mdp-actor-grid">
            <div v-for="am in actorMovies" :key="am.movie_id" class="mdp-actor-card" :title="am.title">
              <a :href="moviePlayHref(am.movie_id)" title="点击直接播放（右键可新标签页播放）" @click="onActorCardPlay($event, am)">
                <img :src="withPosterBust(am.poster_url, am.movie_id, posterBump)" loading="lazy" />
              </a>
              <a :href="movieDetailHref(am.movie_id)" class="mdp-actor-card-title" @click="onActorCardDetail($event, am)">{{ am.title }}</a>
              <div class="mdp-actor-card-sub">{{ am.year || '未知年份' }} · {{ categoryLabel(am.category) }}</div>
            </div>
          </div>
        </div>
      </section>

      <!-- 季海报卡片（剧集 / 多季聚合展示，点击切换下方分集） -->
      <section v-if="seasonsList.length > 0" class="mdp-section">
        <div class="mdp-section-head">
          <h2>季海报与选季 ({{ seasonsList.length }})</h2>
          <span class="mdp-hint">点击季海报切换下方分集列表</span>
        </div>
        <div class="mdp-seasons-strip">
          <button
            v-for="s in seasonsList"
            :key="s.season"
            class="mdp-season-card"
            :class="{ active: s.season === activeSeasonNum }"
            @click="selectSeason(s.season)"
          >
            <div class="mdp-season-poster">
              <img
                :src="withPosterBust(s.poster_url || movie.poster_url, movie.movie_id, posterBump)"
                loading="lazy"
                :alt="s.title"
              />
              <span v-if="movie.rating > 0" class="mdp-season-rating">{{ movie.rating.toFixed(1) }}</span>
            </div>
            <div class="mdp-season-title">{{ s.title }}</div>
            <div class="mdp-season-sub">
              共 {{ s.episode_count }} 集<template v-if="movie.year"> · {{ movie.year }}</template>
            </div>
          </button>
        </div>
      </section>

      <!-- 🌐 在线片源与线路控制条（仅在线详情显示，复用下方选集与播放器） -->
      <OnlineSourceStrip v-if="isOnline" :movie="movie" @switch-local="emit('switch-local', $event)" />

      <!-- 选集 / 视频文件清单 -->
      <section v-if="movie.videos.length > 0" class="mdp-section">
        <div class="mdp-section-head">
          <h2>
            选集
            <template v-if="seasonsList.length && activeSeasonNum !== null">
              · 第 {{ activeSeasonNum }} 季 ({{ visibleEpisodes.length }})
            </template>
            <template v-else>
              / 视频文件 ({{ movie.videos.length }})
            </template>
          </h2>
          <div style="display: flex; align-items: center; gap: 10px; flex-wrap: wrap;">
            <button v-if="!isOnline && movie.videos.length > 1" class="btn-sm" @click="showEpFileRows = !showEpFileRows">{{ showEpFileRows ? '🎞 紧凑选集' : '📁 文件管理' }}</button>
            <button v-if="!isOnline && hasDirtyFilename" class="btn-sm" title="自动去除 4k688.com@ 等广告前缀并同步重命名配套字幕" @click="emit('clean-filenames', movie)">✂️ 去广告重命名</button>
            <label class="chk-lbl">
              <input
                :checked="autoPlayNext"
                type="checkbox"
                @change="emit('update:autoPlayNext', ($event.target as HTMLInputElement).checked)"
              />
              <span>播完自动下一集 / 下一待播</span>
            </label>
          </div>
        </div>

        <!-- 剧集图文分集卡片（TMDB 剧照/标题/简介 + 单集已看进度） -->
        <div v-if="!showEpFileRows && visibleEpisodes.length > 1 && hasEpisodeMeta" class="mdp-ep-rich-grid">
          <button
            v-for="{ v, origIdx } in visibleEpisodes"
            :key="v.path"
            class="mdp-ep-rich-card"
            :class="{ active: origIdx === activeEpIdx, watched: epProgressFor(v.path)?.completed }"
            :title="v.name"
            @click="emit('play-episode', origIdx)"
          >
            <div class="mdp-ep-still-wrap">
              <img
                v-if="epMetaFor(v, origIdx)?.still_url"
                :src="epMetaFor(v, origIdx)!.still_url"
                loading="lazy"
                :alt="epMetaFor(v, origIdx)?.name || v.name"
              />
              <div v-else class="mdp-ep-still-fallback">▶ {{ formatEpChip(v, origIdx) }}</div>
              <span v-if="epProgressFor(v.path)?.completed" class="mdp-ep-done-badge">✓ 已看</span>
              <span v-else-if="epMetaFor(v, origIdx)?.runtime" class="mdp-ep-dur-badge">
                {{ epMetaFor(v, origIdx)!.runtime }}m
              </span>
              <div
                v-if="(epProgressFor(v.path)?.percent || 0) > 1"
                class="mdp-ep-prog-bar"
              >
                <div class="mdp-ep-prog-fill" :style="{ width: `${epProgressFor(v.path)!.percent}%` }"></div>
              </div>
            </div>
            <div class="mdp-ep-rich-body">
              <div class="mdp-ep-rich-title">
                <span class="mdp-ep-rich-num">{{ formatEpChip(v, origIdx) }}</span>
                <span class="mdp-ep-rich-name">{{ epMetaFor(v, origIdx)?.name || v.name }}</span>
              </div>
              <p v-if="epMetaFor(v, origIdx)?.overview" class="mdp-ep-rich-ov">
                {{ epMetaFor(v, origIdx)!.overview }}
              </p>
              <div class="mdp-ep-rich-meta">
                <span v-if="epMetaFor(v, origIdx)?.air_date">{{ epMetaFor(v, origIdx)!.air_date }}</span>
                <span>{{ formatBytes(v.size) }}</span>
              </div>
            </div>
          </button>
        </div>

        <!-- 紧凑剧集网格按钮（含单集观看进度条与已看勾标） -->
        <div v-else-if="!showEpFileRows && visibleEpisodes.length > 1" class="mdp-ep-pills">
          <button
            v-for="{ v, origIdx } in visibleEpisodes"
            :key="v.path"
            class="mdp-ep-pill"
            :class="{ active: origIdx === activeEpIdx, watched: epProgressFor(v.path)?.completed }"
            :title="v.name"
            @click="emit('play-episode', origIdx)"
          >
            <span>{{ formatEpChip(v, origIdx) }}</span>
            <span v-if="epProgressFor(v.path)?.completed" class="mdp-pill-done">✓</span>
            <span
              v-else-if="(epProgressFor(v.path)?.percent || 0) > 2"
              class="mdp-pill-prog"
            >
              <span :style="{ width: `${epProgressFor(v.path)!.percent}%` }"></span>
            </span>
          </button>
        </div>

        <!-- 完整视频文件与操作行 -->
        <div v-if="showEpFileRows || visibleEpisodes.length <= 1" class="mdp-episodes-grid">
          <div
            v-for="{ v, origIdx } in visibleEpisodes"
            :key="v.path"
            class="mdp-ep-row"
            :class="{ active: origIdx === activeEpIdx }"
          >
            <button class="mdp-ep-play" @click="emit('play-episode', origIdx)">
              <span class="mdp-ep-idx">{{ formatEpChip(v, origIdx) }}</span>
              <span class="mdp-ep-name">{{ v.name }}</span>
              <span class="mdp-ep-size">{{ formatBytes(v.size) }}</span>
            </button>
            <div v-if="!isOnline" class="mdp-ep-actions">
              <button class="btn-sm" title="加入待播清单" @click="emit('add-to-queue', movie, origIdx)">➕ 待播</button>
              <button class="btn-sm" title="仅从选集移除" @click="emit('remove-episode', movie, v.path, origIdx, false)">🧹 移出</button>
              <button class="danger btn-sm" title="删除硬盘文件" @click="emit('remove-episode', movie, v.path, origIdx, true)">🗑️ 删文件</button>
            </div>
          </div>
        </div>
      </section>

      <!-- 底部「文件信息」卡片（参考飞牛影视底部栏） -->
      <section v-if="!isOnline" class="mdp-section">
        <div class="mdp-section-head">
          <h2>文件信息</h2>
        </div>
        <div class="mdp-file-card">
          <div class="mdp-file-info-rows">
            <div class="mdp-file-line">
              <span class="mdp-file-label">文件位置：</span>
              <code class="mdp-file-path">{{ activeVideoPath }}</code>
              <button class="mdp-copy-btn" title="复制路径" @click="copyPath">📋 复制</button>
            </div>
            <div class="mdp-file-meta-grid">
              <span><strong>文件大小：</strong>{{ formatBytes(movie.file_size) }}</span>
              <span v-if="mediaInfo?.resolution"><strong>分辨率：</strong>{{ mediaInfo.resolution }}</span>
              <span v-if="mediaInfo?.video?.codec"><strong>视频编码：</strong>{{ mediaInfo.video.codec }}</span>
              <span v-if="mediaInfo?.audio?.codec"><strong>音频编码：</strong>{{ mediaInfo.audio.codec }}</span>
              <span v-if="mediaInfo?.modified_at"><strong>修改日期：</strong>{{ mediaInfo.modified_at.slice(0, 10) }}</span>
            </div>
            <div class="mdp-ext-links">
              <span class="mdp-file-label">链接：</span>
              <a
                :href="movie.imdb_id ? `https://www.imdb.com/title/${encodeURIComponent(movie.imdb_id)}/` : `https://www.imdb.com/find/?q=${encodeURIComponent(movie.original_title || movie.title)}`"
                target="_blank"
                rel="noopener noreferrer"
                class="mdp-ext-link"
              >
                IMDb{{ movie.imdb_id ? ` (${movie.imdb_id})` : ' 检索' }} ↗
              </a>
              <a
                :href="movie.tmdb_id ? `https://www.themoviedb.org/${movie.category === 'series' || movie.category === 'anime' ? 'tv' : 'movie'}/${encodeURIComponent(movie.tmdb_id)}` : `https://www.themoviedb.org/search?query=${encodeURIComponent(movie.title)}`"
                target="_blank"
                rel="noopener noreferrer"
                class="mdp-ext-link"
              >
                TMDB{{ movie.tmdb_id ? ` #${movie.tmdb_id}` : ' 检索' }} ↗
              </a>
              <a
                :href="`https://search.douban.com/movie/subject_search?search_text=${encodeURIComponent(movie.title)}`"
                target="_blank"
                rel="noopener noreferrer"
                class="mdp-ext-link"
              >
                豆瓣详情 ↗
              </a>
            </div>
          </div>
          <div class="mdp-file-danger">
            <button
              class="btn-sm"
              title="删除误匹配的 NFO 与海报，恢复为视频原始文件名信息"
              @click="emit('clear-scrape', movie)"
            >
              🩹 清理误刮削
            </button>
            <button class="btn-sm" title="保留硬盘文件，重扫不再自动扫回" @click="emit('delete-movie', movie, false)">
              🧹 移出影视墙
            </button>
            <button class="danger btn-sm" @click="emit('delete-movie', movie, true)">
              🗑️ 删除硬盘文件
            </button>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.mdp-shell { margin: -14px -18px 0; min-height: calc(100vh - 60px); background: var(--bg-app); color: var(--fg-default); padding-bottom: 64px; }
.mdp-shell.inline-playing { margin: 0 -18px 0; min-height: auto; border-top: 1px solid var(--border-subtle); }
.mdp-inline-head { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.mdp-inline-head h2 { margin: 0; font-size: 20px; color: var(--fg-default); }
.mdp-inline-orig { font-size: 13px; color: var(--fg-muted); }

.mdp-container {
  max-width: 1420px;
  margin: 0 auto;
  padding: 0 28px;
}

.mdp-hero {
  position: relative;
  width: 100%;
  height: clamp(360px, 52vh, 540px);
  overflow: hidden;
  background: #0c0e10;
}

.mdp-hero-bg {
  width: 100%;
  height: 100%;
  object-fit: cover;
  object-position: center 22%;
  display: block;
  transition: opacity 0.35s ease;
}

.mdp-hero-vignette {
  position: absolute;
  inset: 0;
  background:
    linear-gradient(180deg, rgba(16, 18, 20, 0.48) 0%, rgba(16, 18, 20, 0.08) 38%, rgba(16, 18, 20, 0.72) 82%, var(--bg-app) 100%),
    linear-gradient(90deg, rgba(16, 18, 20, 0.68) 0%, rgba(16, 18, 20, 0.14) 52%, transparent 100%);
  pointer-events: none;
}

.mdp-hero-topbar {
  position: absolute;
  top: 18px;
  left: 24px;
  right: 24px;
  z-index: 5;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.mdp-back-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 7px 14px;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.68);
  border: 1px solid rgba(255, 255, 255, 0.2);
  color: #fff;
  font-size: 13px;
  font-weight: 600;
  backdrop-filter: blur(10px);
}

.mdp-back-pill:hover {
  background: rgba(30, 41, 59, 0.9);
  border-color: rgba(56, 189, 248, 0.6);
}

.mdp-fanart-controls {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 12px;
  border-radius: 999px;
  background: rgba(9, 13, 20, 0.68);
  border: 1px solid rgba(255, 255, 255, 0.16);
  backdrop-filter: blur(8px);
}

.mdp-fanart-btn {
  width: 24px;
  height: 24px;
  padding: 0;
  border-radius: 999px;
  border: none;
  background: transparent;
  color: #fff;
  font-size: 15px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.mdp-fanart-btn:hover {
  background: rgba(56, 189, 248, 0.25);
}

.mdp-fanart-dots {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.mdp-fanart-dot {
  width: 7px;
  height: 7px;
  padding: 0;
  border-radius: 999px;
  border: none;
  background: rgba(255, 255, 255, 0.35);
}

.mdp-fanart-dot.active {
  width: 18px;
  background: #38bdf8;
}

.mdp-fanart-counter {
  font-size: 11px;
  color: rgba(226, 232, 240, 0.85);
}

.mdp-hero-bottom {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 22px;
  z-index: 4;
}

.mdp-hero-title-wrap {
  display: flex;
  align-items: flex-end;
  gap: 20px;
}

.mdp-poster-side {
  width: 108px;
  aspect-ratio: 2 / 3;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid rgba(255, 255, 255, 0.18);
  box-shadow: 0 14px 36px rgba(0, 0, 0, 0.65);
  flex-shrink: 0;
  background: #101724;
}

.mdp-poster-side img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.mdp-title-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.mdp-title-eyebrow {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.mdp-cat-pill,
.mdp-warn-pill,
.mdp-soft-pill {
  font-size: 11px;
  padding: 2px 9px;
  border-radius: 999px;
  background: rgba(15, 23, 42, 0.76);
  border: 1px solid rgba(148, 163, 184, 0.25);
  color: #cbd5e1;
}

.mdp-warn-pill {
  background: rgba(245, 158, 11, 0.9);
  border-color: rgba(245, 158, 11, 0.95);
  color: #0b101b;
  font-weight: 600;
}

.mdp-title {
  margin: 0;
  font-size: clamp(24px, 3vw, 38px);
  line-height: 1.15;
  color: #fff;
  text-shadow: 0 2px 16px rgba(0, 0, 0, 0.75);
}

.mdp-original-title {
  font-size: 14px;
  color: rgba(203, 213, 225, 0.8);
}

.mdp-content {
  padding-top: 18px;
  display: flex;
  flex-direction: column;
  gap: 24px;
}

.mdp-action-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}

.mdp-action-left {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.mdp-play-cta {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 10px 26px;
  border-radius: 999px;
  border: none;
  background: linear-gradient(135deg, #2563eb, #3b82f6);
  color: #fff;
  font-size: 15px;
  font-weight: 600;
  box-shadow: 0 10px 26px rgba(37, 99, 235, 0.35);
}

.mdp-play-cta:hover {
  background: linear-gradient(135deg, #1d4ed8, #2563eb);
  transform: translateY(-1px);
}

.mdp-circle-btn {
  width: 38px;
  height: 38px;
  padding: 0;
  border-radius: 999px;
  background: var(--bg-surface);
  border: 1px solid var(--border-default);
  color: var(--fg-default);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
}

.mdp-circle-btn:hover,
.mdp-circle-btn.active {
  background: var(--brand-surface);
  border-color: var(--brand);
  color: var(--brand);
}

.mdp-circle-btn.liked {
  background: var(--danger-surface);
  border-color: var(--danger);
}

.mdp-circle-btn.watched {
  background: var(--success-surface);
  border-color: var(--success);
}

.mdp-pill-btn {
  padding: 7px 14px;
  border-radius: 999px;
  background: var(--bg-surface);
  border: 1px solid var(--border-default);
  color: var(--fg-default);
  font-size: 12.5px;
}

.mdp-pill-btn.scored {
  background: var(--brand-surface);
  border-color: var(--brand);
  color: var(--brand);
}

.mdp-pill-btn:hover {
  border-color: var(--brand);
  color: var(--brand);
}

.mdp-more-wrap {
  position: relative;
}

.mdp-rating-popover {
  position: absolute;
  top: 44px;
  left: 0;
  z-index: 32;
  width: 240px;
  padding: 12px;
  border-radius: var(--radius-md);
  background: var(--bg-raised);
  border: 1px solid var(--border-default);
  box-shadow: var(--shadow-2);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mdp-score-grid {
  display: grid;
  grid-template-columns: repeat(5, 1fr);
  gap: 6px;
}

.mdp-score-btn {
  padding: 6px 0;
  border-radius: 8px;
  font-size: 12.5px;
  font-weight: 600;
  background: var(--bg-sunken);
  border: 1px solid var(--border-default);
  color: var(--fg-default);
}

.mdp-score-btn:hover,
.mdp-score-btn.active {
  background: var(--brand-surface);
  border-color: var(--brand);
  color: var(--brand);
}

.mdp-more-menu {
  position: absolute;
  top: 44px;
  left: 0;
  z-index: 30;
  min-width: 220px;
  padding: 10px;
  border-radius: var(--radius-md);
  background: var(--bg-raised);
  border: 1px solid var(--border-default);
  box-shadow: var(--shadow-2);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mdp-menu-title {
  font-size: 11px;
  color: var(--fg-muted);
}

.mdp-menu-divider {
  height: 1px;
  background: var(--border-subtle);
}

.mdp-menu-item {
  text-align: left;
  padding: 7px 10px;
  border-radius: 8px;
  border-color: transparent;
  background: transparent;
  font-size: 12.5px;
  color: var(--fg-default);
}

.mdp-menu-item:hover {
  background: var(--bg-hover);
}

.mdp-menu-item.danger {
  color: var(--danger);
}

.mdp-meta-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  font-size: 13px;
}

.mdp-rating-badge {
  color: var(--warning);
  font-weight: 700;
}

.mdp-meta-text {
  color: var(--fg-default);
}

.mdp-genre-text {
  color: var(--fg-muted);
}

.mdp-tech-badge {
  padding: 2px 7px;
  border-radius: 5px;
  font-size: 11px;
  font-weight: 600;
  background: var(--bg-sunken);
  border: 1px solid var(--border-default);
  color: var(--fg-default);
}

.mdp-plot {
  font-size: 14px;
  line-height: 1.75;
  color: var(--fg-default);
  max-width: 1100px;
}

.mdp-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.mdp-section-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}

.mdp-section-head h2 {
  font-size: 16px;
  font-weight: 600;
  color: var(--fg-default);
  margin: 0;
}

.mdp-hint {
  font-size: 12px;
  color: var(--ui-accent-soft);
}

.mdp-cast-strip {
  display: flex;
  gap: 14px;
  overflow-x: auto;
  padding-bottom: 6px;
}

.mdp-cast-card {
  width: 90px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
  padding: 6px 4px;
  border: 1px solid transparent;
  border-radius: 12px;
  background: transparent;
  text-align: center;
}

.mdp-cast-card:hover {
  background: rgba(148, 163, 184, 0.08);
  border-color: rgba(148, 163, 184, 0.2);
}

.mdp-cast-card.active {
  background: rgba(56, 189, 248, 0.14);
  border-color: rgba(56, 189, 248, 0.55);
}

.mdp-cast-avatar {
  width: 64px;
  height: 64px;
  border-radius: 999px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #fff;
  font-size: 18px;
  font-weight: 700;
  border: 2px solid rgba(255, 255, 255, 0.16);
}

.mdp-cast-name {
  width: 100%;
  font-size: 12px;
  color: var(--fg-default);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mdp-cast-role {
  font-size: 11px;
  color: var(--fg-muted);
}

.mdp-cast-role.director {
  color: var(--brand);
}

.mdp-actor-works {
  padding: 14px;
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  border: 1px solid var(--brand);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.mdp-actor-works-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.mdp-actor-empty {
  font-size: 13px;
  color: var(--fg-muted);
  padding: 8px 0;
}

.mdp-actor-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(128px, 1fr));
  gap: 12px;
}

.mdp-actor-card {
  cursor: pointer;
  background: var(--bg-sunken);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-md);
  overflow: hidden;
  transition: transform 0.14s ease, border-color 0.14s ease;
}

.mdp-actor-card:hover {
  transform: translateY(-2px);
  border-color: var(--brand);
}

.mdp-actor-card img {
  width: 100%;
  aspect-ratio: 2 / 3;
  object-fit: cover;
  display: block;
}

.mdp-actor-card-title {
  padding: 6px 8px 2px;
  font-size: 12px;
  font-weight: 600;
  color: var(--fg-default);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mdp-actor-card-sub {
  padding: 0 8px 7px;
  font-size: 11px;
  color: var(--fg-muted);
}

.mdp-seasons-strip {
  display: flex;
  gap: 14px;
  overflow-x: auto;
  padding-bottom: 6px;
}

.mdp-season-card {
  flex: 0 0 132px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 6px;
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  border: 1.5px solid var(--border-subtle);
  cursor: pointer;
  transition: transform 0.14s ease, border-color 0.14s ease;
}

.mdp-season-card:hover {
  transform: translateY(-2px);
  border-color: var(--brand);
}

.mdp-season-card.active {
  border-color: var(--brand);
  background: var(--brand-surface);
}

.mdp-season-poster {
  position: relative;
  width: 100%;
  aspect-ratio: 2 / 3;
  border-radius: 7px;
  overflow: hidden;
  background: var(--bg-sunken);
}

.mdp-season-poster img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.mdp-season-rating {
  position: absolute;
  top: 6px;
  left: 6px;
  padding: 2px 6px;
  border-radius: 5px;
  font-size: 11px;
  font-weight: 700;
  background: rgba(245, 158, 11, 0.94);
  color: #111827;
}

.mdp-season-title {
  margin-top: 2px;
  font-size: 13px;
  font-weight: 600;
  color: var(--fg-default);
}

.mdp-season-sub {
  font-size: 11px;
  color: var(--fg-muted);
}

.mdp-ep-pills {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.mdp-ep-pill {
  padding: 7px 14px;
  border-radius: 8px;
  font-size: 13px;
  font-weight: 500;
  color: var(--fg-default);
  background: var(--bg-surface);
  border: 1px solid var(--border-default);
  cursor: pointer;
  transition: background 0.12s ease, border-color 0.12s ease;
}

.mdp-ep-pill:hover {
  border-color: var(--brand);
  background: var(--bg-hover);
}

.mdp-ep-pill.active {
  background: var(--brand);
  border-color: var(--brand);
  color: var(--fg-inverse);
  font-weight: 600;
}

.mdp-episodes-grid {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.mdp-ep-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
}

.mdp-ep-row.active {
  border-color: var(--brand);
}

.mdp-ep-play {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  gap: 10px;
  border: none;
  background: transparent;
  padding: 4px 0;
  text-align: left;
  color: var(--fg-default);
}

.mdp-ep-idx {
  font-size: 11px;
  padding: 2px 7px;
  border-radius: 6px;
  background: var(--brand-surface);
  color: var(--brand);
  font-weight: 600;
}

.mdp-ep-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
}

.mdp-ep-size {
  font-size: 11px;
  color: var(--fg-muted);
  margin-left: auto;
  flex-shrink: 0;
}

.mdp-ep-actions {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}

.mdp-file-card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  padding: 14px 18px;
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  font-size: 12.5px;
  color: var(--fg-muted);
}

.mdp-file-info-rows {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  flex: 1;
}

.mdp-file-line {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mdp-file-path {
  color: var(--fg-default);
  word-break: break-all;
  font-size: 12px;
}

.mdp-copy-btn {
  padding: 2px 8px;
  font-size: 11px;
  border-radius: 6px;
}

.mdp-file-meta-grid {
  display: flex;
  gap: 18px;
  flex-wrap: wrap;
}

.mdp-ext-links {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 4px;
}

.mdp-ext-link {
  padding: 3px 9px;
  border-radius: 999px;
  border: 1px solid var(--border-default);
  background: var(--bg-sunken);
  color: var(--brand);
  font-size: 12px;
  text-decoration: none;
  transition: border-color 0.15s ease, color 0.15s ease, background 0.15s ease;
}

.mdp-ext-link:hover {
  border-color: var(--brand);
  background: var(--brand-surface);
  color: var(--brand);
}

.mdp-file-danger {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

@media (max-width: 760px) {
  .mdp-container {
    padding: 0 14px;
  }

  .mdp-hero {
    height: auto;
    min-height: 290px;
  }

  .mdp-poster-side {
    width: 74px;
  }

  .mdp-ep-row {
    flex-direction: column;
    align-items: stretch;
  }
}

.mdp-ep-rich-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
  gap: 12px;
}

.mdp-ep-rich-card {
  display: flex;
  flex-direction: column;
  text-align: left;
  padding: 0;
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  color: var(--fg-default);
  transition: transform 0.16s ease, border-color 0.16s ease;
}

.mdp-ep-rich-card:hover {
  transform: translateY(-2px);
  border-color: var(--brand);
}

.mdp-ep-rich-card.active {
  border-color: var(--brand);
  box-shadow: 0 0 0 1px var(--brand);
}

.mdp-ep-still-wrap {
  position: relative;
  aspect-ratio: 16 / 9;
  background: var(--bg-sunken);
  overflow: hidden;
}

.mdp-ep-still-wrap img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.mdp-ep-still-fallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 13px;
  color: var(--muted);
}

.mdp-ep-done-badge,
.mdp-ep-dur-badge {
  position: absolute;
  top: 6px;
  right: 6px;
  padding: 2px 7px;
  border-radius: 6px;
  font-size: 11px;
  font-weight: 600;
  background: rgba(15, 23, 42, 0.82);
  color: #e2e8f0;
}

.mdp-ep-done-badge {
  background: rgba(16, 185, 129, 0.88);
  color: #fff;
}

.mdp-ep-prog-bar {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 3px;
  background: rgba(255, 255, 255, 0.22);
}

.mdp-ep-prog-fill { height: 100%; background: #38bdf8; }
.mdp-ep-rich-body { padding: 10px 12px; display: flex; flex-direction: column; gap: 5px; }
.mdp-ep-rich-title { display: flex; align-items: baseline; gap: 6px; font-size: 13px; font-weight: 600; }
.mdp-ep-rich-num { color: var(--brand); flex-shrink: 0; }
.mdp-ep-rich-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mdp-ep-rich-ov { margin: 0; font-size: 12px; line-height: 1.45; color: var(--fg-muted); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.mdp-ep-rich-meta { display: flex; justify-content: space-between; font-size: 11px; color: var(--fg-muted); }
.mdp-ep-pill { position: relative; overflow: hidden; }
.mdp-ep-pill.watched { border-color: var(--success); color: var(--success); }
.mdp-pill-done { margin-left: 4px; font-size: 11px; color: var(--success); }
.mdp-pill-prog { position: absolute; left: 0; right: 0; bottom: 0; height: 2.5px; background: var(--bg-sunken); }
.mdp-pill-prog > span { display: block; height: 100%; background: var(--brand); }
.mdp-actor-card a { color: inherit; text-decoration: none; display: block; }
</style>

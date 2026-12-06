<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { movieApi } from '../../api/movieApi';
import { formatBytes, formatDuration } from '../../composables/useFormat';
import type { MovieItem, PlaylistItem } from '../../types';
import ProVideoPlayer from '../ProVideoPlayer.vue';
import PlaylistSidePane from './PlaylistSidePane.vue';
import { categoryLabel, withPosterBust } from './movieUtils';

const props = defineProps<{
  activeMovie: MovieItem | null;
  activeEpIdx: number;
  isPlaying: boolean;
  initialSeekTime: number;
  stageFullscreen: boolean;
  showPlayerPlaylist: boolean;
  queuePositionLabel: string;
  repeatLabel: string;
  shuffleEnabled: boolean;
  autoPlayNext: boolean;
  playlist: PlaylistItem[];
  currentKey: string;
  currentEntriesCount: number;
  visibleHistory: MovieItem[];
  historyExpanded: boolean;
  historyCategory: string;
  historyCategories: string[];
  posterBump: Record<number, number>;
  scrapingId: number | null;
  organizingId: number | null;
  activeActor: string;
  actorMovies: MovieItem[];
  actorMoviesLoading: boolean;
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'timeupdate', cur: number, dur: number): void;
  (e: 'pause', cur: number, dur: number): void;
  (e: 'ended', dur: number): void;
  (e: 'prev'): void;
  (e: 'next'): void;
  (e: 'toggle-playlist'): void;
  (e: 'cycle-repeat'): void;
  (e: 'toggle-shuffle'): void;
  (e: 'show-details'): void;
  (e: 'update:autoPlayNext', val: boolean): void;
  (e: 'play-episode', idx: number): void;
  (e: 'play-playlist-item', item: PlaylistItem): void;
  (e: 'move-playlist-item', idx: number, delta: number): void;
  (e: 'remove-playlist-item', itemId: string): void;
  (e: 'update:historyExpanded', val: boolean): void;
  (e: 'update:historyCategory', val: string): void;
  (e: 'play-history-movie', movie: MovieItem): void;
  (e: 'auto-scrape', movie: MovieItem): void;
  (e: 'manual-match', movie: MovieItem): void;
  (e: 'play-whole-movie', movie: MovieItem): void;
  (e: 'add-to-queue', movie: MovieItem, epIdx: number): void;
  (e: 'organize-jav', movie: MovieItem): void;
  (e: 'set-category', movie: MovieItem, category: string): void;
  (e: 'delete-movie', movie: MovieItem, deleteFiles: boolean): void;
  (e: 'show-actor', actor: string): void;
  (e: 'clear-actor'): void;
  (e: 'open-actor-movie', movie: MovieItem): void;
  (e: 'remove-episode', movie: MovieItem, epPath: string, epIdx: number, deleteFile: boolean): void;
}>();

const playerRef = ref<InstanceType<typeof ProVideoPlayer> | null>(null);
const theaterMode = ref(false);

const fanartList = ref<{ index: number; name: string; url: string }[]>([]);
const fanartIdx = ref(0);
const fanartHovered = ref(false);
const fanartAutoPlay = ref(true);
let fanartTimer: number | null = null;

function stopFanartTimer() {
  if (fanartTimer !== null) {
    clearInterval(fanartTimer);
    fanartTimer = null;
  }
}

function syncFanartTimer() {
  stopFanartTimer();
  if (props.activeMovie && !props.isPlaying && fanartList.value.length > 1 && fanartAutoPlay.value && !fanartHovered.value) {
    fanartTimer = window.setInterval(() => {
      if (fanartList.value.length > 1) {
        fanartIdx.value = (fanartIdx.value + 1) % fanartList.value.length;
      }
    }, 3800);
  }
}

async function loadMovieFanarts(movie: MovieItem | null) {
  stopFanartTimer();
  fanartList.value = [];
  fanartIdx.value = 0;
  if (!movie) return;
  try {
    const res = await movieApi.getMovieFanarts(movie.movie_id);
    if (props.activeMovie?.movie_id !== movie.movie_id) return;
    fanartList.value = res.items || [];
    fanartIdx.value = 0;
    syncFanartTimer();
  } catch {}
}

const currentFanartUrl = computed(() => {
  const m = props.activeMovie;
  if (!m) return '';
  const item = fanartList.value[fanartIdx.value];
  if (item?.url) {
    return withPosterBust(item.url, m.movie_id, props.posterBump);
  }
  return withPosterBust(m.fanart_url || m.poster_url, m.movie_id, props.posterBump);
});

function stepFanart(delta: number) {
  const n = fanartList.value.length;
  if (n <= 1) return;
  fanartIdx.value = (fanartIdx.value + delta + n) % n;
  syncFanartTimer();
}

watch(
  () => [props.activeMovie?.movie_id, props.posterBump[props.activeMovie?.movie_id || 0]],
  () => {
    void loadMovieFanarts(props.activeMovie);
  },
  { immediate: true }
);

watch(
  () => [props.isPlaying, fanartAutoPlay.value, fanartHovered.value, fanartList.value.length],
  () => {
    syncFanartTimer();
  }
);

onBeforeUnmount(stopFanartTimer);

defineExpose({
  seekTo: (sec: number) => playerRef.value?.seekTo(sec),
  play: () => playerRef.value?.play(),
  pokeControls: (hold?: boolean) => (playerRef.value as any)?.pokeControls?.(hold),
});
</script>

<template>
  <div
    v-if="activeMovie"
    class="modal-backdrop"
    :class="{ 'md-backdrop-theater': isPlaying && theaterMode }"
    @click.self="emit('close')"
  >
    <div class="modal-box md-modal-box" :class="{ 'md-box-theater': isPlaying && theaterMode }">
      <div
        v-if="isPlaying"
        id="movie-player-stage"
        class="player-stage"
        :class="{ 'theater-active': theaterMode }"
      >
        <div class="player-main">
          <div class="theater-video-shell">
            <ProVideoPlayer
              ref="playerRef"
              :src="`/api/v1/movies/${activeMovie.movie_id}/stream?index=${activeEpIdx}`"
              media-kind="movie"
              :media-id="activeMovie.movie_id"
              :episode-index="activeEpIdx"
              :initial-time="initialSeekTime"
              :poster="withPosterBust(activeMovie.fanart_url || activeMovie.poster_url, activeMovie.movie_id, posterBump)"
              :title="activeMovie.title"
              :autoplay="true"
              fullscreen-target-id="movie-player-stage"
              :playlist-open="stageFullscreen && showPlayerPlaylist"
              :show-theater-button="true"
              :theater-mode="theaterMode"
              @timeupdate="(c, d) => emit('timeupdate', c, d)"
              @pause="(c, d) => emit('pause', c, d)"
              @ended="(d) => emit('ended', d)"
              @prev="emit('prev')"
              @next="emit('next')"
              @toggle-playlist="emit('toggle-playlist')"
              @toggle-theater="theaterMode = !theaterMode"
            />
            <button class="modal-close stage-top-close" @click="emit('close')">✕</button>
          </div>
          <div class="player-nav">
            <button class="btn-sm" title="上一个 (PageUp / B)" @click="emit('prev')">⏮ 上一个</button>
            <button class="btn-sm" title="下一个 (PageDown / N)" @click="emit('next')">⏭ 下一个</button>
            <span class="pl-counter">{{ queuePositionLabel }}</span>
            <button
              class="btn-sm"
              :class="{ primary: theaterMode }"
              title="切换 YouTube 风格影院宽屏模式 (T)"
              @click="theaterMode = !theaterMode"
            >
              {{ theaterMode ? '▣ 退出影院' : '▬ 影院模式' }}
            </button>
            <button
              class="btn-sm"
              :class="{ primary: showPlayerPlaylist }"
              title="显示/隐藏播放列表 (P)"
              @click="emit('toggle-playlist')"
            >
              📋 列表
            </button>
            <button class="btn-sm" :title="repeatLabel" @click="emit('cycle-repeat')">{{ repeatLabel }}</button>
            <button
              class="btn-sm"
              :class="{ primary: shuffleEnabled }"
              title="随机播放"
              @click="emit('toggle-shuffle')"
            >
              🔀 {{ shuffleEnabled ? '随机' : '顺序' }}
            </button>
            <button class="btn-sm" title="返回详情：刮削、手动匹配、整理、移出/删除等" @click="theaterMode = false; emit('show-details')">
              📝 详情
            </button>
            <label class="chk-lbl">
              <input
                :checked="autoPlayNext"
                type="checkbox"
                @change="emit('update:autoPlayNext', ($event.target as HTMLInputElement).checked)"
              />
              连播
            </label>
          </div>
        </div>

        <PlaylistSidePane
          v-if="showPlayerPlaylist"
          :active-movie="activeMovie"
          :active-ep-idx="activeEpIdx"
          :playlist="playlist"
          :current-key="currentKey"
          :current-entries-count="currentEntriesCount"
          :visible-history="visibleHistory"
          :history-expanded="historyExpanded"
          :history-category="historyCategory"
          :history-categories="historyCategories"
          :poster-bump="posterBump"
          @play-episode="emit('play-episode', $event)"
          @play-playlist-item="emit('play-playlist-item', $event)"
          @move-playlist-item="(i, d) => emit('move-playlist-item', i, d)"
          @remove-playlist-item="emit('remove-playlist-item', $event)"
          @update:history-expanded="emit('update:historyExpanded', $event)"
          @update:history-category="emit('update:historyCategory', $event)"
          @play-history-movie="emit('play-history-movie', $event)"
        />
      </div>

      <div v-else class="movie-detail-top">
        <!-- Landscape / Fanart Poster Carousel Showcase -->
        <div
          class="md-fanart-stage"
          @mouseenter="fanartHovered = true"
          @mouseleave="fanartHovered = false"
        >
          <img
            :key="currentFanartUrl"
            :src="currentFanartUrl"
            class="md-fanart-img"
            :alt="activeMovie.title"
          />
          <div class="md-fanart-vignette"></div>

          <button class="modal-close md-close-floating" @click="emit('close')">✕</button>

          <template v-if="fanartList.length > 1">
            <button class="fanart-arrow fanart-prev" title="上一张横版海报" @click.stop="stepFanart(-1)">‹</button>
            <button class="fanart-arrow fanart-next" title="下一张横版海报" @click.stop="stepFanart(1)">›</button>
            <div class="fanart-controls-bar" @click.stop>
              <div class="fanart-dots">
                <button
                  v-for="(item, idx) in fanartList"
                  :key="item.url"
                  class="fanart-dot"
                  :class="{ active: idx === fanartIdx }"
                  :title="item.name"
                  @click="fanartIdx = idx; syncFanartTimer()"
                ></button>
              </div>
              <span class="fanart-counter">{{ fanartIdx + 1 }} / {{ fanartList.length }}</span>
              <button
                class="fanart-play-toggle"
                :title="fanartAutoPlay ? '暂停横版海报轮播' : '开启横版海报轮播'"
                @click="fanartAutoPlay = !fanartAutoPlay"
              >
                {{ fanartAutoPlay ? '⏸' : '▶' }}
              </button>
            </div>
          </template>
        </div>

        <!-- Hero Info & Primary Actions Bar -->
        <div class="movie-hero-meta-bar">
          <img
            :src="withPosterBust(activeMovie.poster_url, activeMovie.movie_id, posterBump)"
            class="movie-hero-poster-mini"
          />
          <div class="hero-meta-col">
            <h2 style="margin: 0; font-size: 21px; color: #fff;">{{ activeMovie.title }}</h2>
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

            <!-- 动作分级 1: 主播放区 -->
            <div class="hero-actions-row">
              <button class="primary" @click="emit('play-episode', activeEpIdx)">
                {{ activeMovie.watch?.position_sec > 5 && !activeMovie.watch?.completed ? `▶ 继续播放 (${formatDuration(activeMovie.watch.position_sec)})` : '▶ 立即播放' }}
              </button>
              <button @click="emit('play-whole-movie', activeMovie)" title="把所有分集加入播放列表并从第一集连播">⏯ 连播本片</button>
              <button @click="emit('add-to-queue', activeMovie, activeEpIdx)">➕ 加入待播</button>

              <span class="hero-sep" aria-hidden="true"></span>

              <!-- 动作分级 2: 元数据与整理 -->
              <button
                :disabled="scrapingId === activeMovie.movie_id"
                @click="emit('auto-scrape', activeMovie)"
              >
                {{ scrapingId === activeMovie.movie_id ? '⏳ 刮削中...' : (activeMovie.has_nfo ? '✨ 重新刮削' : '✨ 自动刮削') }}
              </button>
              <button @click="emit('manual-match', activeMovie)">🔍 手动匹配</button>
              <button
                v-if="!hideJav && activeMovie.category === 'jav'"
                :disabled="organizingId === activeMovie.movie_id"
                @click="emit('organize-jav', activeMovie)"
              >
                {{ organizingId === activeMovie.movie_id ? '⏳ 整理中...' : '📦 JAV 整理' }}
              </button>
              <select
                :value="activeMovie.category || 'movie'"
                title="手动标记该作品类型"
                @change="emit('set-category', activeMovie, ($event.target as HTMLSelectElement).value)"
              >
                <option value="movie">🎥 电影</option>
                <option value="series">📺 剧集</option>
                <option value="anime">🌸 动漫</option>
                <option v-if="!hideJav" value="jav">🔞 JAV</option>
              </select>
            </div>
          </div>
        </div>
      </div>

      <div class="md-body">
        <div v-if="activeMovie.director || activeMovie.actors.length" class="md-cast-col">
          <div v-if="activeMovie.director"><strong>导演：</strong>{{ activeMovie.director }}</div>
          <div v-if="activeMovie.actors.length" style="display: flex; align-items: center; flex-wrap: wrap; gap: 5px;">
            <strong>主演：</strong>
            <button
              v-for="a in activeMovie.actors"
              :key="a"
              class="actor-chip"
              :class="{ active: activeActor === a }"
              :title="`查看 ${a} 的所有作品`"
              @click="emit('show-actor', a)"
            >
              {{ a }}
            </button>
          </div>
        </div>

        <div v-if="activeActor" class="actor-collection">
          <div class="actor-collection-head">
            <strong>🎬 {{ activeActor }} 的相关作品（{{ actorMovies.length }}）</strong>
            <button class="btn-sm" @click="emit('clear-actor')">收起</button>
          </div>
          <div v-if="actorMoviesLoading" class="actor-empty">加载中...</div>
          <div v-else-if="!actorMovies.length" class="actor-empty">暂无作品</div>
          <div v-else class="actor-grid">
            <div
              v-for="m in actorMovies"
              :key="m.movie_id"
              class="actor-card"
              :title="m.title"
              @click="emit('open-actor-movie', m)"
            >
              <img :src="m.poster_url" loading="lazy" />
              <div class="actor-card-title">{{ m.title }}</div>
              <div class="actor-card-sub">{{ m.year || '未知年份' }} · {{ categoryLabel(m.category) }}</div>
            </div>
          </div>
        </div>

        <p v-if="activeMovie.plot" class="md-plot">{{ activeMovie.plot }}</p>

        <div v-if="activeMovie.videos.length > 0" class="md-ep-list">
          <div class="md-ep-head">
            <strong style="font-size: 13px; color: var(--ui-text-strong);">选集 / 视频文件 ({{ activeMovie.videos.length }})</strong>
            <label class="chk-lbl">
              <input
                :checked="autoPlayNext"
                type="checkbox"
                @change="emit('update:autoPlayNext', ($event.target as HTMLInputElement).checked)"
              />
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
                  @click="emit('play-episode', idx)"
                >
                  ▶ {{ v.name }}
                </button>
                <span style="font-size: 11px; color: var(--muted);">{{ formatBytes(v.size) }}</span>
              </div>
              <div style="display: flex; gap: 5px; flex-shrink: 0;">
                <button class="btn-sm" title="加入待播清单" @click="emit('add-to-queue', activeMovie, idx)">➕ 待播</button>
                <button class="btn-sm" title="仅从作品选集列表移除（不删硬盘文件）" @click="emit('remove-episode', activeMovie, v.path, idx, false)">🧹 移出</button>
                <button class="danger btn-sm" title="彻底删除该分集硬盘文件" @click="emit('remove-episode', activeMovie, v.path, idx, true)">🗑️ 删文件</button>
              </div>
            </div>
          </div>
        </div>

        <!-- 动作分级 3: 文件路径与危险操作区与主按钮分离 -->
        <div class="md-danger-footer">
          <span class="md-path-text">路径：{{ activeMovie.folder_path }}</span>
          <div class="md-danger-actions">
            <button class="btn-sm" title="保留硬盘文件，重扫不再自动扫回" @click="emit('delete-movie', activeMovie, false)">🧹 移出影视墙</button>
            <button class="danger btn-sm" @click="emit('delete-movie', activeMovie, true)">🗑️ 删除硬盘文件</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.md-modal-box {
  max-width: 980px;
  width: 95vw;
  max-height: 92vh;
  overflow-y: auto;
  padding: 0;
}

.stage-top-close {
  position: absolute;
  top: 10px;
  right: 12px;
  z-index: 35;
  background: rgba(0, 0, 0, 0.68);
  border-radius: 999px;
  width: 34px;
  height: 34px;
}

.movie-detail-top {
  display: flex;
  flex-direction: column;
}
.md-fanart-stage {
  position: relative;
  width: 100%;
  aspect-ratio: 16 / 9;
  max-height: 440px;
  background: #070b14;
  overflow: hidden;
}
.md-fanart-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
  animation: mdFanartFade 0.45s ease;
}
@keyframes mdFanartFade {
  from { opacity: 0.35; }
  to { opacity: 1; }
}
.md-fanart-vignette {
  position: absolute;
  inset: 0;
  background: linear-gradient(to top, rgba(16, 23, 36, 0.92) 0%, rgba(16, 23, 36, 0.15) 38%, transparent 100%);
  pointer-events: none;
}
.md-close-floating {
  position: absolute;
  top: 12px;
  right: 14px;
  z-index: 6;
  background: rgba(0, 0, 0, 0.65);
  border-radius: 999px;
  width: 34px;
  height: 34px;
}
.fanart-arrow {
  position: absolute;
  top: 50%;
  transform: translateY(-50%);
  z-index: 5;
  width: 36px;
  height: 52px;
  border-radius: 8px;
  border: 1px solid rgba(255, 255, 255, 0.18);
  background: rgba(8, 12, 20, 0.58);
  color: #fff;
  font-size: 24px;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  transition: background 0.15s;
}
.fanart-arrow:hover {
  background: rgba(15, 23, 42, 0.88);
}
.fanart-prev { left: 12px; }
.fanart-next { right: 12px; }
.fanart-controls-bar {
  position: absolute;
  left: 50%;
  bottom: 12px;
  transform: translateX(-50%);
  z-index: 5;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 12px;
  border-radius: 999px;
  background: rgba(8, 12, 20, 0.72);
  border: 1px solid rgba(255, 255, 255, 0.14);
  backdrop-filter: blur(8px);
}
.fanart-dots {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.fanart-dot {
  width: 7px;
  height: 7px;
  padding: 0;
  border-radius: 999px;
  border: none;
  background: rgba(255, 255, 255, 0.38);
  cursor: pointer;
  transition: all 0.2s;
}
.fanart-dot.active {
  width: 18px;
  background: #fff;
}
.fanart-counter {
  font-size: 11px;
  color: rgba(226, 232, 240, 0.9);
  font-variant-numeric: tabular-nums;
}
.fanart-play-toggle {
  border: none;
  background: transparent;
  color: #fff;
  cursor: pointer;
  font-size: 11px;
  padding: 0 2px;
}
.movie-hero-meta-bar {
  padding: 16px 22px 14px;
  display: flex;
  gap: 18px;
  align-items: flex-end;
  flex-wrap: wrap;
  background: linear-gradient(180deg, rgba(16, 23, 36, 0.96) 0%, var(--ui-surface) 100%);
  border-bottom: 1px solid var(--border);
}
.movie-hero-poster-mini {
  width: 92px;
  margin-top: -54px;
  z-index: 4;
  aspect-ratio: 2/3;
  object-fit: cover;
  border-radius: 8px;
  border: 2px solid rgba(255, 255, 255, 0.22);
  box-shadow: 0 10px 26px rgba(0, 0, 0, 0.65);
  background: var(--ui-bg-deep);
  flex-shrink: 0;
}
.hero-meta-col {
  flex: 1;
  min-width: 260px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.hero-actions-row {
  display: flex;
  gap: 8px;
  margin-top: 6px;
  flex-wrap: wrap;
  align-items: center;
}
.hero-sep {
  width: 1px;
  height: 22px;
  background: rgba(148, 163, 184, 0.25);
  margin: 0 2px;
}

.md-backdrop-theater {
  padding: 0 !important;
  background: rgba(2, 4, 8, 0.96) !important;
}
.md-box-theater {
  max-width: 100vw !important;
  width: 100vw !important;
  max-height: 100vh !important;
  height: 100vh !important;
  border-radius: 0 !important;
  border: none !important;
  background: #05070c !important;
}
.theater-video-shell {
  background: #000;
  position: relative;
}
.player-stage.theater-active {
  grid-template-columns: minmax(0, 1fr);
  gap: 0;
  background: #05070c;
}
.player-stage.theater-active .theater-video-shell {
  width: 100%;
  background: #000;
  display: flex;
  justify-content: center;
}
.player-stage.theater-active :deep(.pvp-root) {
  width: 100%;
  max-width: 100vw;
  height: clamp(420px, 76vh, 88vh);
  border: none;
  border-radius: 0;
}
.player-stage.theater-active .player-nav {
  width: min(1240px, 96vw);
  margin: 10px auto;
}
.player-stage.theater-active :deep(.playlist-pane) {
  width: min(1240px, 96vw);
  margin: 0 auto 18px;
  max-height: 320px;
}

.md-body {
  padding: 18px 22px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.md-cast-col {
  font-size: 13px;
  color: var(--ui-text-soft);
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.md-plot {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--ui-text-soft);
}
.md-ep-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.md-ep-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}
.md-danger-footer {
  margin-top: 4px;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.md-path-text {
  font-size: 11px;
  color: var(--muted);
  word-break: break-all;
}
.md-danger-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}

.actor-chip {
  background: var(--ui-surface-alt);
  color: var(--ui-text-soft);
  border: 1px solid var(--ui-border-alt);
  border-radius: 999px;
  padding: 2px 9px;
  font-size: 12px;
  cursor: pointer;
  line-height: 1.5;
}
.actor-chip:hover, .actor-chip.active { border-color: var(--ui-accent); color: var(--ui-accent-soft); }
.actor-collection {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 10px 12px;
  background: rgba(15, 23, 42, 0.55);
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.actor-collection-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  font-size: 13px;
  color: var(--ui-text-strong);
}
.actor-empty { font-size: 12px; color: var(--muted); padding: 8px 0; }
.actor-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(96px, 1fr)); gap: 8px; }
.actor-card {
  background: var(--surface2);
  border: 1px solid var(--border);
  border-radius: 6px;
  overflow: hidden;
  cursor: pointer;
  transition: border-color 0.15s;
}
.actor-card:hover { border-color: var(--accent); }
.actor-card img { width: 100%; aspect-ratio: 2/3; object-fit: cover; display: block; background: var(--ui-surface-sunken); }
.actor-card-title { padding: 4px 5px 0; font-size: 11px; color: var(--ui-text-strong); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.actor-card-sub { padding: 0 5px 5px; font-size: 10px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.player-stage {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 300px;
  gap: 10px;
  align-items: start;
  background: var(--ui-bg-deep);
}
.player-stage:not(:has(.playlist-pane)) {
  grid-template-columns: minmax(0, 1fr);
}
.player-stage.stage-narrow {
  grid-template-columns: minmax(0, 1fr);
}
.player-stage.stage-narrow :deep(.playlist-pane) {
  max-height: 280px;
}
.player-main { min-width: 0; display: flex; flex-direction: column; gap: 8px; }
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
.pl-counter { font-size: 11px; color: var(--ui-accent-soft); padding: 0 4px; white-space: nowrap; }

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
.player-stage:fullscreen :deep(.playlist-pane),
.player-stage.pvp-web-fullscreen :deep(.playlist-pane),
.player-stage.stage-fullscreen-active :deep(.playlist-pane) {
  position: absolute;
  right: 8px;
  top: 8px;
  bottom: 78px;
  width: min(320px, 34vw);
  z-index: 25;
  max-height: none;
  border-radius: 10px;
  border: 1px solid var(--ui-border-strong);
  background: rgba(10, 14, 22, 0.96);
}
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
</style>

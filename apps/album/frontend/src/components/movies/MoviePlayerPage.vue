<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { movieApi } from '../../api/movieApi';
import { formatBytes, formatDuration } from '../../composables/useFormat';
import type { MovieItem, MovieMediaInfo, PlaylistItem } from '../../types';
import ProVideoPlayer from '../ProVideoPlayer.vue';
import PlaylistSidePane from './PlaylistSidePane.vue';
import { withPosterBust } from './movieUtils';

const props = defineProps<{
  movie: MovieItem;
  activeEpIdx: number;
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
}>();

const emit = defineEmits<{
  (e: 'back-detail'): void;
  (e: 'close-library'): void;
  (e: 'timeupdate', cur: number, dur: number): void;
  (e: 'pause', cur: number, dur: number): void;
  (e: 'ended', dur: number): void;
  (e: 'prev'): void;
  (e: 'next'): void;
  (e: 'toggle-playlist'): void;
  (e: 'cycle-repeat'): void;
  (e: 'toggle-shuffle'): void;
  (e: 'update:autoPlayNext', val: boolean): void;
  (e: 'play-episode', idx: number): void;
  (e: 'play-playlist-item', item: PlaylistItem): void;
  (e: 'move-playlist-item', idx: number, delta: number): void;
  (e: 'remove-playlist-item', itemId: string): void;
  (e: 'update:historyExpanded', val: boolean): void;
  (e: 'update:historyCategory', val: string): void;
  (e: 'play-history-movie', movie: MovieItem): void;
}>();

const playerRef = ref<InstanceType<typeof ProVideoPlayer> | null>(null);
const theaterMode = ref(false);
const showMediaInfo = ref(false);
const mediaInfo = ref<MovieMediaInfo | null>(null);
const mediaInfoLoading = ref(false);

const currentEp = computed(() => props.movie.videos?.[props.activeEpIdx]);
const displayTitle = computed(() => {
  if ((props.movie.episode_count || 0) > 1 && currentEp.value?.name) {
    return `${props.movie.title} · ${currentEp.value.name}`;
  }
  return props.movie.title;
});

function formatBitrate(kbps?: number): string {
  if (!kbps || kbps <= 0) return '-';
  if (kbps >= 1000) return `${(kbps / 1000).toFixed(2)} Mbps`;
  return `${Math.round(kbps)} Kbps`;
}

async function fetchMediaInfo(movieId: number, epIdx: number) {
  mediaInfoLoading.value = true;
  try {
    const res = await movieApi.getMovieMediaInfo(movieId, epIdx);
    if (props.movie.movie_id === movieId && props.activeEpIdx === epIdx) {
      mediaInfo.value = res.mediainfo || null;
    }
  } catch {
    mediaInfo.value = null;
  } finally {
    mediaInfoLoading.value = false;
  }
}

watch(
  () => [props.movie.movie_id, props.activeEpIdx] as const,
  ([mid, ep]) => {
    void fetchMediaInfo(mid, ep);
  },
  { immediate: true }
);

defineExpose({
  seekTo: (sec: number) => playerRef.value?.seekTo(sec),
  play: () => playerRef.value?.play(),
  pokeControls: (hold?: boolean) => (playerRef.value as any)?.pokeControls?.(hold),
  toggleTheater: () => {
    theaterMode.value = !theaterMode.value;
  },
});
</script>

<template>
  <div class="mpp-shell">
    <!-- 顶部飞牛风格极简导航栏：左 ← 片名 + 右 ⓘ 播放与媒体信息卡片开关 -->
    <div class="mpp-topbar">
      <div class="mpp-top-left">
        <button class="mpp-back-btn" title="返回详情页" @click="theaterMode = false; emit('back-detail')">
          <span>←</span>
          <span class="mpp-top-title">{{ displayTitle }}</span>
        </button>
        <button class="btn-sm mpp-lib-btn" title="直接返回影视墙 (Esc)" @click="emit('close-library')">
          影视库
        </button>
      </div>

      <div class="mpp-top-right">
        <span v-if="queuePositionLabel" class="mpp-queue-badge">{{ queuePositionLabel }}</span>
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
        <button
          class="mpp-info-icon"
          :class="{ active: showMediaInfo }"
          title="查看播放与媒体源技术信息"
          @click="showMediaInfo = !showMediaInfo"
        >
          ⓘ
        </button>
      </div>
    </div>

    <!-- 右上角半透明「播放信息 / 媒体源信息」悬浮卡片 -->
    <div v-if="showMediaInfo" class="mpp-info-popover">
      <div class="mpp-info-head">
        <span>播放类型：直接播放</span>
        <button class="mpp-info-close" @click="showMediaInfo = false">✕</button>
      </div>

      <div v-if="mediaInfoLoading" class="mpp-info-loading">正在解析媒体流信息...</div>

      <template v-else>
        <div class="mpp-info-block">
          <div class="mpp-info-subtitle">播放信息</div>
          <div class="mpp-info-row"><span>分辨率：</span><strong>{{ mediaInfo?.resolution || '-' }}</strong></div>
          <div class="mpp-info-row"><span>码率：</span><strong>{{ formatBitrate(mediaInfo?.bitrate_kbps) }}</strong></div>
          <div class="mpp-info-row">
            <span>时长：</span>
            <strong>{{ mediaInfo?.duration_sec ? formatDuration(mediaInfo.duration_sec) : '-' }}</strong>
          </div>
        </div>

        <div class="mpp-info-divider"></div>

        <div class="mpp-info-block">
          <div class="mpp-info-subtitle">媒体源信息</div>
          <div class="mpp-info-row"><span>封装容器：</span><strong>{{ mediaInfo?.container || '-' }}</strong></div>
          <div class="mpp-info-row">
            <span>文件大小：</span>
            <strong>{{ formatBytes(mediaInfo?.file_size || currentEp?.size || 0) }}</strong>
          </div>
        </div>

        <div class="mpp-info-streams">
          <div class="mpp-stream-col">
            <div class="mpp-stream-title">🎞️ 视频</div>
            <div class="mpp-info-row"><span>编码：</span><strong>{{ mediaInfo?.video?.codec || '-' }}</strong></div>
            <div class="mpp-info-row"><span>动态范围：</span><strong>{{ mediaInfo?.video?.dynamic_range || 'SDR' }}</strong></div>
            <div class="mpp-info-row"><span>分辨率：</span><strong>{{ mediaInfo?.video?.resolution || '-' }}</strong></div>
            <div class="mpp-info-row"><span>码率：</span><strong>{{ formatBitrate(mediaInfo?.video?.bitrate_kbps) }}</strong></div>
            <div class="mpp-info-row"><span>帧率：</span><strong>{{ mediaInfo?.video?.fps ? `${mediaInfo.video.fps} fps` : '-' }}</strong></div>
          </div>

          <div class="mpp-stream-col">
            <div class="mpp-stream-title">🔊 音频</div>
            <div class="mpp-info-row"><span>编码：</span><strong>{{ mediaInfo?.audio?.codec || '-' }}</strong></div>
            <div class="mpp-info-row"><span>声道：</span><strong>{{ mediaInfo?.audio?.channels || '-' }}</strong></div>
            <div class="mpp-info-row"><span>码率：</span><strong>{{ formatBitrate(mediaInfo?.audio?.bitrate_kbps) }}</strong></div>
            <div class="mpp-info-row">
              <span>采样率：</span>
              <strong>{{ mediaInfo?.audio?.sample_rate ? `${mediaInfo.audio.sample_rate} Hz` : '-' }}</strong>
            </div>
          </div>
        </div>
      </template>
    </div>

    <!-- 主播放区：标准模式(左视频右列表) / YouTube 影院模式(上宽屏大视频下列表) / 真实全屏(100vh铺满) -->
    <div
      id="movie-player-stage"
      class="mpp-stage"
      :class="{
        'theater-active': theaterMode,
        'with-playlist': showPlayerPlaylist && !theaterMode,
        'theater-with-playlist': showPlayerPlaylist && theaterMode,
      }"
    >
      <div class="mpp-video-box">
        <ProVideoPlayer
          ref="playerRef"
          :src="`/api/v1/movies/${movie.movie_id}/stream?index=${activeEpIdx}`"
          media-kind="movie"
          :media-id="movie.movie_id"
          :episode-index="activeEpIdx"
          :initial-time="initialSeekTime"
          :poster="withPosterBust(movie.fanart_url || movie.poster_url, movie.movie_id, posterBump)"
          :title="movie.title"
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
      </div>

      <div class="mpp-below-col">
        <div class="mpp-nav-bar">
          <button class="btn-sm" title="上一个 (PageUp / B)" @click="emit('prev')">⏮ 上一个</button>
          <button class="btn-sm" title="下一个 (PageDown / N)" @click="emit('next')">⏭ 下一个</button>
          <span class="mpp-pl-counter">{{ queuePositionLabel }}</span>
          <button class="btn-sm" :title="repeatLabel" @click="emit('cycle-repeat')">{{ repeatLabel }}</button>
          <button
            class="btn-sm"
            :class="{ primary: shuffleEnabled }"
            title="随机播放"
            @click="emit('toggle-shuffle')"
          >
            🔀 {{ shuffleEnabled ? '随机' : '顺序' }}
          </button>
          <button class="btn-sm" title="返回影片详情" @click="theaterMode = false; emit('back-detail')">
            📝 详情页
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

        <div class="mpp-summary-card">
          <div class="mpp-summary-head">
            <h2>{{ displayTitle }}</h2>
            <div class="mpp-summary-tags">
              <span v-if="movie.year">{{ movie.year }}</span>
              <span v-if="movie.rating > 0" class="gold">★ {{ movie.rating }}</span>
              <span v-if="movie.user_rating && movie.user_rating > 0" class="sky">我 {{ movie.user_rating }} 分</span>
              <span v-for="g in movie.genres.slice(0, 4)" :key="g" class="tag">{{ g }}</span>
            </div>
          </div>
          <p v-if="movie.plot" class="mpp-summary-plot">{{ movie.plot }}</p>
        </div>
      </div>

      <div v-if="showPlayerPlaylist" class="mpp-side-col">
        <PlaylistSidePane
          :active-movie="movie"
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
    </div>
  </div>
</template>

<style scoped>
.mpp-shell {
  margin: -14px -18px 0;
  min-height: calc(100vh - 60px);
  background: #05070c;
  color: #e2e8f0;
  position: relative;
  display: flex;
  flex-direction: column;
}

.mpp-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 20px;
  background: rgba(8, 12, 20, 0.92);
  border-bottom: 1px solid rgba(148, 163, 184, 0.12);
}

.mpp-top-left,
.mpp-top-right {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.mpp-back-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 5px 12px;
  border-radius: 999px;
  border: 1px solid rgba(148, 163, 184, 0.2);
  background: rgba(15, 23, 42, 0.72);
  color: #fff;
  font-size: 14px;
  font-weight: 600;
  max-width: 55vw;
}

.mpp-back-btn:hover {
  border-color: var(--accent);
}

.mpp-top-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mpp-lib-btn {
  background: transparent;
  color: var(--muted);
}

.mpp-queue-badge {
  font-size: 12px;
  color: var(--ui-accent-soft);
}

.mpp-info-icon {
  width: 32px;
  height: 32px;
  padding: 0;
  border-radius: 999px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 15px;
  background: rgba(30, 41, 59, 0.75);
  border: 1px solid rgba(148, 163, 184, 0.25);
}

.mpp-info-icon.active {
  background: rgba(56, 189, 248, 0.24);
  border-color: rgba(56, 189, 248, 0.6);
  color: #fff;
}

.mpp-info-popover {
  position: absolute;
  top: 56px;
  right: 20px;
  z-index: 40;
  width: 340px;
  max-width: calc(100vw - 32px);
  padding: 14px 16px;
  border-radius: 12px;
  background: rgba(13, 19, 31, 0.88);
  border: 1px solid rgba(148, 163, 184, 0.24);
  backdrop-filter: blur(16px);
  box-shadow: 0 20px 44px rgba(0, 0, 0, 0.7);
  font-size: 12px;
  color: #cbd5e1;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.mpp-info-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-weight: 600;
  color: #fff;
}

.mpp-info-close {
  border: none;
  background: transparent;
  padding: 2px 6px;
  color: var(--muted);
}

.mpp-info-loading {
  color: var(--muted);
  padding: 8px 0;
}

.mpp-info-subtitle,
.mpp-stream-title {
  font-weight: 600;
  color: #fff;
  margin-bottom: 4px;
}

.mpp-info-row {
  display: flex;
  justify-content: space-between;
  gap: 8px;
  line-height: 1.6;
}

.mpp-info-row span {
  color: #94a3b8;
}

.mpp-info-row strong {
  color: #f1f5f9;
  font-weight: 500;
}

.mpp-info-divider {
  height: 1px;
  background: rgba(148, 163, 184, 0.16);
}

.mpp-info-streams {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  padding-top: 4px;
  border-top: 1px solid rgba(148, 163, 184, 0.16);
}

.mpp-stage {
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  grid-template-areas:
    'video'
    'below';
  gap: 14px;
  padding: 12px 20px 28px;
  flex: 1;
  align-content: start;
}

/* 标准模式：左侧视频+控制信息，右侧播放列表 */
.mpp-stage.with-playlist {
  grid-template-columns: minmax(0, 1fr) 330px;
  grid-template-areas:
    'video side'
    'below side';
}

/* 影院模式：上方全宽大视频，下方控制/简介 + 下方播放列表 */
.mpp-stage.theater-active {
  grid-template-columns: minmax(0, 1fr);
  grid-template-areas:
    'video'
    'below'
    'side';
  padding: 0 0 28px;
  gap: 14px;
}

.mpp-stage.theater-with-playlist {
  grid-template-columns: minmax(0, 1fr) 360px;
  grid-template-areas:
    'video video'
    'below side';
}

.mpp-video-box {
  grid-area: video;
  background: #000;
  border-radius: 10px;
  overflow: hidden;
  min-width: 0;
}

.mpp-below-col {
  grid-area: below;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.mpp-side-col {
  grid-area: side;
  min-width: 0;
}

.mpp-stage.theater-active .mpp-video-box {
  border-radius: 0;
  width: 100%;
}

.mpp-stage.theater-active :deep(.pvp-root) {
  border-radius: 0;
  border-left: none;
  border-right: none;
}

.mpp-stage.theater-active :deep(.pvp-stage) {
  height: clamp(440px, 76vh, 860px);
}

.mpp-stage.theater-active .mpp-below-col {
  padding-left: 20px;
}

.mpp-stage.theater-active .mpp-side-col {
  padding-right: 20px;
}

.mpp-stage.theater-active:not(.theater-with-playlist) .mpp-below-col {
  padding-right: 20px;
}

.mpp-nav-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 12px;
  border-radius: 10px;
  background: rgba(15, 23, 42, 0.86);
  border: 1px solid rgba(148, 163, 184, 0.16);
}

.mpp-summary-card {
  padding: 12px 14px;
  border-radius: 10px;
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid rgba(148, 163, 184, 0.14);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.mpp-summary-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.mpp-summary-head h2 {
  margin: 0;
  font-size: 16px;
  color: #fff;
}

.mpp-summary-tags {
  display: flex;
  gap: 8px;
  align-items: center;
  flex-wrap: wrap;
  font-size: 12px;
  color: #94a3b8;
}

.mpp-summary-tags .gold { color: #fbbf24; font-weight: 600; }
.mpp-summary-tags .sky { color: #38bdf8; font-weight: 600; }

.mpp-summary-plot {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: rgba(203, 213, 225, 0.82);
}

.mpp-pl-counter {
  font-size: 12px;
  color: var(--ui-accent-soft);
  padding: 0 4px;
}

/* 原生全屏模式：铺满 100vw × 100vh，隐藏下方栏 */
.mpp-stage:fullscreen,
.mpp-stage:-webkit-full-screen {
  width: 100vw;
  height: 100vh;
  background: #000;
  padding: 0;
  gap: 0;
  display: flex !important;
  flex-direction: column;
}

.mpp-stage:fullscreen .mpp-below-col,
.mpp-stage:-webkit-full-screen .mpp-below-col {
  display: none;
}

.mpp-stage:fullscreen .mpp-video-box,
.mpp-stage:-webkit-full-screen .mpp-video-box {
  flex: 1;
  width: 100%;
  height: 100vh;
  border-radius: 0;
}

.mpp-stage:fullscreen :deep(.pvp-root),
.mpp-stage:-webkit-full-screen :deep(.pvp-root),
.mpp-stage:fullscreen :deep(.pvp-stage),
.mpp-stage:-webkit-full-screen :deep(.pvp-stage) {
  height: 100% !important;
}

.mpp-stage:fullscreen .mpp-side-col,
.mpp-stage:-webkit-full-screen .mpp-side-col {
  position: fixed;
  top: 12px;
  right: 12px;
  bottom: 84px;
  width: 310px;
  z-index: 40;
  padding: 0;
}

@media (max-width: 1020px) {
  .mpp-stage.with-playlist,
  .mpp-stage.theater-with-playlist {
    grid-template-columns: 1fr;
    grid-template-areas:
      'video'
      'below'
      'side';
  }

  .mpp-stage.theater-active .mpp-below-col,
  .mpp-stage.theater-active .mpp-side-col {
    padding: 0 12px;
  }

  .mpp-topbar {
    padding: 8px 12px;
    flex-wrap: wrap;
  }

  .mpp-stage {
    padding: 8px 12px 20px;
  }
}
</style>

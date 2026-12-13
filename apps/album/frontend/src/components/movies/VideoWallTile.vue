<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { movieApi } from '../../api/movieApi';
import type { MovieMediaInfo } from '../../types';
import { useHlsAttachment } from '../player/useHlsAttachment';
import WallTileBar from './WallTileBar.vue';
import { useHlsCache } from '../../domains/cinema/composables/useHlsCache';
import { chooseHlsProfile } from '../../domains/cinema/composables/useHlsPrewarm';
import { useTileGesture } from '../../domains/cinema/composables/useTileGesture';
import type { WallSlot } from '../../domains/cinema/composables/useVideoWall';
import { acquireLiveTranscode, releaseLiveTranscode } from '../../domains/cinema/composables/useVideoWall';

const props = defineProps<{ slot: WallSlot; active: boolean }>();
const emit = defineEmits<{ (e: 'remove'): void; (e: 'activate'): void }>();

const rootRef = ref<HTMLElement | null>(null);
const videoRef = ref<HTMLVideoElement | null>(null);

const mediaInfo = ref<MovieMediaInfo | null>(null);
const metaLoaded = ref(false);
const quality = ref<'auto' | 'smooth'>('auto');
const volume = ref(0.5);
const muted = ref(false);
const curSec = ref(0);
const durSec = ref(props.slot.durationSec || 0);
const playing = ref(false);
const note = ref('');
const pendingSeek = ref(0);
// A tile that needs a real transcode waits for the disk cache before playing:
// otherwise four tiles would each spawn a live-remux ffmpeg and overload the
// NAS. Set when the build fails, so the tile still has a playback path.
const liveFallback = ref(false);
const autoplayDone = ref(false);
// One of a limited number of live-transcode permits. When we hold one this tile
// plays immediately through the realtime stream; otherwise it waits for cache.
const liveToken = ref(false);

const profile = computed<'passthrough' | 'transcode' | null>(() => {
  if (quality.value === 'smooth') return 'transcode';
  return chooseHlsProfile(mediaInfo.value);
});
const needsTransform = computed(() => profile.value !== null);

const { hlsPlaylistUrl, hlsProgressNote, isHls, startHlsCache, resetHls, hlsState } = useHlsCache({
  movieId: () => props.slot.movieId,
  episodeIndex: () => props.slot.epIdx,
  audio: () => 0,
  needsTransform,
  currentSec: () => curSec.value,
  onReady: () => {
    note.value = '';
    // Resume where the live-remux stream had reached before the switch.
    pendingSeek.value = Math.max(0, curSec.value - 1);
  },
  onFailed: (msg) => {
    note.value = msg;
    liveFallback.value = true;
  },
});

const waitingForCache = computed(
  () =>
    metaLoaded.value &&
    profile.value === 'transcode' &&
    !isHls.value &&
    !liveFallback.value &&
    !liveToken.value
);

const src = computed(() => {
  if (!metaLoaded.value) return '';
  if (isHls.value) return hlsPlaylistUrl.value;
  // Hold playback until the transcode cache exists (see liveFallback above).
  if (waitingForCache.value) return '';
  const params = new URLSearchParams({ index: String(props.slot.epIdx) });
  if (needsTransform.value) {
    params.set('remux', '1');
    if (profile.value === 'transcode') params.set('transcode_video', '1');
  }
  return `/api/v1/movies/${props.slot.movieId}/stream?${params.toString()}`;
});

const streamType = computed<'mp4' | 'hls'>(() => (isHls.value ? 'hls' : 'mp4'));
const { nativeSrc, destroyHls } = useHlsAttachment({
  videoRef,
  src,
  streamType,
  autoplay: computed(() => props.slot.epIdx >= 0),
  onFatalError: () => {
    note.value = '播放失败，可尝试切换到「流畅」画质';
  },
});

let saveTimer: ReturnType<typeof setInterval> | null = null;
let tokenTimer: ReturnType<typeof setInterval> | null = null;

async function loadMeta() {
  try {
    const res = await movieApi.getMovieMediaInfo(props.slot.movieId, props.slot.epIdx);
    mediaInfo.value = res.mediainfo || null;
  } catch {
    mediaInfo.value = null;
  } finally {
    metaLoaded.value = true;
  }
}

function applyVolume() {
  const v = videoRef.value;
  if (!v) return;
  v.volume = Math.max(0, Math.min(1, volume.value));
  v.muted = muted.value;
}

async function autoplayWithSound() {
  const v = videoRef.value;
  if (!v || autoplayDone.value) return;
  autoplayDone.value = true;
  applyVolume();
  try {
    await v.play();
  } catch {
    // Chromium blocks unmuted autoplay without a gesture: fall back to muted
    // and tell the user how to get sound back, instead of showing a dead tile.
    v.muted = true;
    muted.value = true;
    try {
      await v.play();
    } catch {
      /* still blocked; the tile stays paused until the user clicks */
    }
    note.value = '浏览器拦截了自动播放声音，点音量图标开启';
  }
}

function togglePlay() {
  const v = videoRef.value;
  if (!v) return;
  if (v.paused) void v.play().catch(() => {});
  else v.pause();
}

// Click = play/pause, double click = fullscreen without stopping playback.
const { toggleFullscreen, onVideoClick, onVideoDblClick } = useTileGesture({
  rootRef,
  videoRef,
  togglePlay,
});

function seekTo(ratio: number) {
  const v = videoRef.value;
  const d = v?.duration || durSec.value || 0;
  if (!v || !d) return;
  v.currentTime = Math.max(0, Math.min(d - 1, d * ratio));
}

function setVolume(val: number) {
  volume.value = Math.max(0, Math.min(1, val));
  if (volume.value > 0) muted.value = false;
  applyVolume();
}

function toggleMute() {
  muted.value = !muted.value;
  if (!muted.value && volume.value === 0) volume.value = 0.4;
  applyVolume();
}

function onActivate() {
  emit('activate');
  rootRef.value?.focus();
}

function onKey(ev: KeyboardEvent) {
  const v = videoRef.value;
  if (!v) return;
  if (ev.key === ' ' || ev.key === 'Enter') {
    ev.preventDefault();
    togglePlay();
  } else if (ev.key === 'ArrowLeft') {
    ev.preventDefault();
    v.currentTime = Math.max(0, v.currentTime - 5);
  } else if (ev.key === 'ArrowRight') {
    ev.preventDefault();
    v.currentTime = Math.min((v.duration || 0) - 1, v.currentTime + 5);
  } else if (ev.key === 'ArrowUp') {
    ev.preventDefault();
    setVolume(volume.value + 0.1);
  } else if (ev.key === 'ArrowDown') {
    ev.preventDefault();
    setVolume(volume.value - 0.1);
  } else if (ev.key.toLowerCase() === 'f') {
    ev.preventDefault();
    toggleFullscreen();
  }
}

function onTimeUpdate() {
  const v = videoRef.value;
  if (!v) return;
  curSec.value = v.currentTime || 0;
  if (v.duration && Number.isFinite(v.duration)) durSec.value = v.duration;
  if (v.currentTime - lastSaved > 15) void saveProgress();
}

function onLoadedMetadata() {
  const v = videoRef.value;
  if (!v) return;
  applyVolume();
  if (v.duration && Number.isFinite(v.duration)) durSec.value = v.duration;
  if (pendingSeek.value > 2) {
    v.currentTime = Math.min(pendingSeek.value, (v.duration || pendingSeek.value + 1) - 1);
    pendingSeek.value = 0;
  }
}

let lastSaved = 0;
async function saveProgress() {
  const v = videoRef.value;
  const path = props.slot.videoPath || mediaInfo.value?.path || '';
  if (!v || !path) return;
  lastSaved = v.currentTime || 0;
  try {
    await movieApi.saveWatchProgress(props.slot.movieId, {
      video_path: path,
      position_sec: Math.floor(v.currentTime || 0),
      duration_sec: Math.floor(v.duration || durSec.value || 0),
      completed: Boolean(v.duration && v.duration - v.currentTime < 10),
    });
  } catch {
    /* progress is best-effort */
  }
}

watch(
  profile,
  (p) => {
    if (p) startHlsCache(p);
    else resetHls();
    if (p === 'transcode' && !liveToken.value) {
      liveToken.value = acquireLiveTranscode();
    } else if (p !== 'transcode' && liveToken.value) {
      releaseLiveTranscode();
      liveToken.value = false;
    }
  },
  { immediate: true }
);

// Once the cache is ready the tile switches to HLS, so its transcode permit
// must go back to the pool for another tile.
watch(isHls, (ready) => {
  if (ready && liveToken.value) {
    releaseLiveTranscode();
    liveToken.value = false;
  }
});

watch(videoRef, (el) => {
  if (el) applyVolume();
});

watch(
  () => props.slot.epIdx,
  () => {
    curSec.value = 0;
    pendingSeek.value = 0;
    note.value = '';
    void loadMeta();
  }
);

onMounted(() => {
  void loadMeta();
  saveTimer = setInterval(() => void saveProgress(), 30_000);
  // A waiting tile must retry the permit pool: another tile may release one
  // when its cache becomes ready.
  tokenTimer = setInterval(() => {
    if (
      profile.value === 'transcode' &&
      !isHls.value &&
      !liveToken.value &&
      !liveFallback.value
    ) {
      liveToken.value = acquireLiveTranscode();
    }
  }, 5000);
});

onBeforeUnmount(() => {
  if (saveTimer) clearInterval(saveTimer);
  if (tokenTimer) clearInterval(tokenTimer);
  if (liveToken.value) {
    releaseLiveTranscode();
    liveToken.value = false;
  }
  void saveProgress();
  destroyHls();
});
</script>

<template>
  <div
    ref="rootRef"
    class="wall-tile"
    :class="{ active, playing }"
    tabindex="0"
    role="group"
    :aria-label="`视频墙格：${slot.title}`"
    @click="onActivate"
    @dblclick="onVideoDblClick"
    @keydown="onKey"
  >
    <video
      ref="videoRef"
      class="tile-video"
      :src="nativeSrc || undefined"
      :poster="slot.poster || undefined"
      playsinline
      preload="metadata"
      @timeupdate="onTimeUpdate"
      @loadedmetadata="onLoadedMetadata"
      @canplay="autoplayWithSound"
      @play="playing = true"
      @pause="playing = false"
      @ended="playing = false"
      @click.stop="onVideoClick"
      @dblclick.stop="onVideoDblClick"
    ></video>

    <div v-if="!src" class="tile-cover">
      <img v-if="slot.poster" :src="slot.poster" :alt="slot.title" />
      <span class="tile-cover-tip">准备中…</span>
    </div>

    <div class="tile-top">
      <span class="tile-title" :title="slot.title">{{ slot.title }}</span>
      <span v-if="slot.epName" class="tile-ep">{{ slot.epName }}</span>
      <button type="button" class="tile-btn tile-close" title="移出视频墙" @click.stop="emit('remove')">✕</button>
    </div>

    <p v-if="note || waitingForCache || (needsTransform && hlsState === 'building')" class="tile-note">
      {{
        note ||
        (waitingForCache
          ? '同时转码已达上限，缓存就绪后自动开播'
          : hlsProgressNote || '后台生成流畅缓存中…')
      }}
    </p>

    <WallTileBar
      :playing="playing"
      :cur-sec="curSec"
      :dur-sec="durSec"
      :volume="volume"
      :muted="muted"
      :quality="quality"
      @toggle-play="togglePlay"
      @seek="seekTo"
      @toggle-mute="toggleMute"
      @volume="setVolume"
      @toggle-quality="quality = quality === 'smooth' ? 'auto' : 'smooth'"
      @fullscreen="toggleFullscreen"
    />
  </div>
</template>

<style scoped>
.wall-tile {
  position: relative;
  display: flex;
  min-height: 0;
  overflow: hidden;
  background: #05080d;
  border: 1px solid var(--v2-border, #1e2633);
  border-radius: 10px;
  outline: none;
}
.wall-tile.active {
  border-color: var(--domain-cinema, #7c5cff);
  box-shadow: 0 0 0 1px var(--domain-cinema, #7c5cff) inset;
}
.wall-tile:focus-visible {
  border-color: #6aa9ff;
}
.tile-video {
  position: absolute;
  inset: 0;
  width: 100%;
  height: 100%;
  object-fit: contain;
  background: #000;
}
.tile-cover {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #05080d;
}
.tile-cover img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  opacity: 0.35;
}
.tile-cover-tip {
  position: absolute;
  padding: 4px 10px;
  font-size: 12px;
  color: #cbd5e1;
  background: rgba(0, 0, 0, 0.55);
  border-radius: 999px;
}
.tile-top {
  position: absolute;
  top: 0;
  left: 0;
  right: 0;
  display: flex;
  gap: 8px;
  align-items: center;
  padding: 6px 8px;
  font-size: 12px;
  color: #e5eaf2;
  background: linear-gradient(180deg, rgba(0, 0, 0, 0.72), transparent);
}
.tile-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tile-ep {
  flex: none;
  color: #94a3b8;
}
.tile-close {
  margin-left: auto;
}
.tile-btn {
  flex: none;
  padding: 2px 6px;
  font-size: 11px;
  color: #dbe3ee;
  cursor: pointer;
  background: rgba(255, 255, 255, 0.08);
  border: 0;
  border-radius: 6px;
}
.tile-btn:hover {
  background: rgba(255, 255, 255, 0.18);
}
.tile-quality {
  min-width: 34px;
}
.tile-note {
  position: absolute;
  right: 8px;
  bottom: 44px;
  max-width: 70%;
  padding: 3px 8px;
  font-size: 11px;
  color: #fde68a;
  background: rgba(0, 0, 0, 0.6);
  border-radius: 6px;
}
.tile-bar {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  display: flex;
  gap: 6px;
  align-items: center;
  padding: 4px 8px 6px;
  background: linear-gradient(0deg, rgba(0, 0, 0, 0.78), transparent);
}
.tile-time {
  flex: none;
  font-size: 11px;
  color: #b6c2d2;
  font-variant-numeric: tabular-nums;
}
.tile-seek {
  flex: 1;
  min-width: 40px;
  height: 3px;
  accent-color: #7c5cff;
}
.tile-vol {
  flex: none;
  width: 54px;
  height: 3px;
  accent-color: #7c5cff;
}
</style>

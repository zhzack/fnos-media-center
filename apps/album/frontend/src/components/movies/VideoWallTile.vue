<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { movieApi } from '../../api/movieApi';
import type { MovieMediaInfo } from '../../types';
import { useHlsAttachment } from '../player/useHlsAttachment';
import WallTileBar from './WallTileBar.vue';
import { useHlsCache } from '../../domains/cinema/composables/useHlsCache';
import { chooseHlsProfile } from '../../domains/cinema/composables/useHlsPrewarm';
import { useTileGesture } from '../../domains/cinema/composables/useTileGesture';
import { useAutoHideChrome } from '../../domains/cinema/composables/useAutoHideChrome';
import { useTileKeys } from '../../domains/cinema/composables/useTileKeys';
import { useTileProgress } from '../../domains/cinema/composables/useTileProgress';
import type { WallSlot } from '../../domains/cinema/composables/useVideoWall';
import { acquireLiveTranscode, releaseLiveTranscode, setAspect } from '../../domains/cinema/composables/useVideoWall';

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

let tokenTimer: ReturnType<typeof setInterval> | null = null;

async function loadMeta() {
  try {
    const res = await movieApi.getMovieMediaInfo(props.slot.movieId, props.slot.epIdx);
    mediaInfo.value = res.mediainfo || null;
    // Feed the real aspect ratio to the layout scorer: it is what decides
    // whether panes should sit side by side or stack.
    const w = mediaInfo.value?.video?.width || mediaInfo.value?.width || 0;
    const h = mediaInfo.value?.video?.height || mediaInfo.value?.height || 0;
    if (w > 0 && h > 0) setAspect(props.slot.id, w / h);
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

// Controls fade out while playing; any pointer or key activity brings them back.
const { chromeVisible, bump } = useAutoHideChrome({
  playing,
  ready: computed(() => Boolean(src.value)),
});

// Shortcuts follow this tile only while it is the wall's active tile, so four
// players never fight over the same key.
useTileKeys({
  active: computed(() => props.active),
  videoRef,
  togglePlay,
  toggleFullscreen,
  toggleMute,
  setVolume,
  volume,
  bump,
});

const { maybeSave } = useTileProgress({
  videoRef,
  movieId: () => props.slot.movieId,
  videoPath: () => props.slot.videoPath || mediaInfo.value?.path || '',
});

function onTimeUpdate() {
  const v = videoRef.value;
  if (!v) return;
  curSec.value = v.currentTime || 0;
  if (v.duration && Number.isFinite(v.duration)) durSec.value = v.duration;
  maybeSave(v.currentTime);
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
  if (tokenTimer) clearInterval(tokenTimer);
  if (liveToken.value) {
    releaseLiveTranscode();
    liveToken.value = false;
  }
  destroyHls();
});
</script>

<template>
  <div
    ref="rootRef"
    class="wall-tile"
    :class="{ active, playing, 'chrome-hidden': !chromeVisible }"
    tabindex="0"
    role="group"
    :aria-label="`视频墙格：${slot.title}`"
    @click="onActivate"
    @mousemove="bump"
    @mouseenter="bump"
    @dblclick="onVideoDblClick"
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
  border-radius: 6px;
  outline: none;
}
.wall-tile.active {
  border-color: var(--domain-cinema, #7c5cff);
  box-shadow: 0 0 0 1px var(--domain-cinema, #7c5cff) inset;
}
/* Idle while playing: hide the chrome instead of dimming four control bars. */
.wall-tile.chrome-hidden {
  cursor: none;
}
.wall-tile.chrome-hidden .tile-top,
.wall-tile.chrome-hidden .tile-bar {
  opacity: 0;
  pointer-events: none;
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
  transition: opacity 0.22s ease;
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
  transition: opacity 0.22s ease;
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

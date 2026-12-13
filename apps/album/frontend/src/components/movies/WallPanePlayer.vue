<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { movieApi } from '../../api/movieApi';
import type { MovieMediaInfo } from '../../types';
import ProVideoPlayer from '../ProVideoPlayer.vue';
import { useHlsCache } from '../../domains/cinema/composables/useHlsCache';
import { chooseHlsProfile } from '../../domains/cinema/composables/useHlsPrewarm';
import { usePaneProgress } from '../../domains/cinema/composables/usePaneProgress';
import type { WallSlot } from '../../domains/cinema/composables/useVideoWall';
import {
  acquireLiveTranscode,
  releaseLiveTranscode,
  setAspect,
  toggleSolo,
} from '../../domains/cinema/composables/useVideoWall';

/** One wall pane. It owns *where the stream comes from* (cache-first, with a
 *  limited pool of live transcodes), and hands playback to the very same
 *  `ProVideoPlayer` the first pane uses. That is the whole point: a pane gets
 *  subtitles, audio tracks, speed, capture and picture-in-picture for free, and
 *  there is only one player to maintain. */
const props = defineProps<{ slot: WallSlot; active: boolean; silent?: boolean }>();
const emit = defineEmits<{ (e: 'remove'): void; (e: 'activate'): void }>();

const mediaInfo = ref<MovieMediaInfo | null>(null);
const metaLoaded = ref(false);
const quality = ref<'auto' | 'smooth'>('auto');
const curSec = ref(0);
const durSec = ref(props.slot.durationSec || 0);
const note = ref('');
const resumeSec = ref(0);
const remuxStartSec = ref(0);
const liveFallback = ref(false);
// One of a limited number of live-transcode permits; without one the pane waits
// for the disk cache instead of spawning another ffmpeg.
const liveToken = ref(false);

const profile = computed<'passthrough' | 'transcode' | null>(() =>
  quality.value === 'smooth' ? 'transcode' : chooseHlsProfile(mediaInfo.value)
);
const needsTransform = computed(() => profile.value !== null);

const { hlsPlaylistUrl, hlsProgressNote, isHls, startHlsCache, resetHls, hlsState } = useHlsCache({
  movieId: () => props.slot.movieId,
  episodeIndex: () => props.slot.epIdx,
  audio: () => 0,
  needsTransform,
  currentSec: () => curSec.value,
  onReady: () => {
    note.value = '';
    // Resume where the live-remux stream had reached before the switch. Only
    // when it actually played something: this callback also fires on a pane
    // that was never started, and writing 0 there would wipe the position we
    // just loaded from history.
    if (curSec.value > 1) resumeSec.value = Math.max(0, curSec.value - 1);
    remuxStartSec.value = 0;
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

const isLiveRemux = computed(() => needsTransform.value && !isHls.value && !waitingForCache.value);

const src = computed(() => {
  if (!metaLoaded.value) return '';
  if (isHls.value) return hlsPlaylistUrl.value;
  if (waitingForCache.value) return '';
  const params = new URLSearchParams({ index: String(props.slot.epIdx) });
  if (needsTransform.value) {
    params.set('remux', '1');
    if (profile.value === 'transcode') params.set('transcode_video', '1');
    if (remuxStartSec.value > 2) params.set('start', String(Math.floor(remuxStartSec.value)));
  }
  return `/api/v1/movies/${props.slot.movieId}/stream?${params.toString()}`;
});

const streamType = computed<'mp4' | 'hls'>(() => (isHls.value ? 'hls' : 'mp4'));

const progress = usePaneProgress({
  movieId: () => props.slot.movieId,
  videoPath: () => props.slot.videoPath || mediaInfo.value?.path || '',
  position: () => curSec.value,
  duration: () => durSec.value,
});

/**
 * Where this film left off. A pane is a first-class player, so it must resume
 * like one: `episode_progress` is keyed by episode path, while a single-file
 * film keeps its position on the movie row. Without this the pane always starts
 * at 0 no matter how much of it the viewer has already watched.
 */
async function loadResumeSec(): Promise<number> {
  try {
    const { movie } = await movieApi.getMovie(props.slot.movieId);
    const path = props.slot.videoPath || '';
    const ep = path && movie?.episode_progress ? movie.episode_progress[path] : null;
    const pos = Number(ep?.position_sec || 0);
    if (pos > 5 && !ep?.completed) return pos;
    const w = movie?.watch;
    if (w && w.video_path === path && Number(w.position_sec || 0) > 5 && !w.completed) {
      return Number(w.position_sec);
    }
  } catch {
    /* No history is a valid answer: start from the beginning. */
  }
  return 0;
}

async function loadMeta() {
  try {
    const [res, resume] = await Promise.all([
      movieApi.getMovieMediaInfo(props.slot.movieId, props.slot.epIdx),
      loadResumeSec(),
    ]);
    // Resolved before `metaLoaded` turns true, i.e. before the player mounts —
    // `initial-time` is only read once, on mount.
    resumeSec.value = resume;
    mediaInfo.value = res.mediainfo || null;
    const miDur = Number(mediaInfo.value?.duration_sec || 0);
    if (miDur > 0) durSec.value = miDur;
    if (needsTransform.value && !isHls.value && resume > 2) {
      remuxStartSec.value = Math.floor(resume);
    }
    // Feed the real aspect ratio to the layout scorer: it decides whether panes
    // sit side by side or stack.
    const w = mediaInfo.value?.video?.width || mediaInfo.value?.width || 0;
    const h = mediaInfo.value?.video?.height || mediaInfo.value?.height || 0;
    if (w > 0 && h > 0) setAspect(props.slot.id, w / h);
  } catch {
    mediaInfo.value = null;
  } finally {
    metaLoaded.value = true;
  }
}

function onTime(current: number, duration: number) {
  curSec.value = current;
  if (duration) durSec.value = duration;
  progress.maybeSave(current);
}

function onPause(current: number, duration: number) {
  resumeSec.value = current;
  if (duration) durSec.value = duration;
  progress.save();
}

function toggleQuality() {
  resumeSec.value = curSec.value;
  remuxStartSec.value = curSec.value > 2 ? Math.floor(curSec.value) : 0;
  quality.value = quality.value === 'smooth' ? 'auto' : 'smooth';
}

function onRemuxSeek(targetSec: number) {
  remuxStartSec.value = Math.max(0, Math.floor(targetSec));
  curSec.value = remuxStartSec.value;
}

let tokenTimer: ReturnType<typeof setInterval> | null = null;

watch(
  profile,
  (p) => {
    if (p) startHlsCache(p);
    else resetHls();
    if (p === 'transcode' && !liveToken.value) liveToken.value = acquireLiveTranscode();
    else if (p !== 'transcode' && liveToken.value) {
      releaseLiveTranscode();
      liveToken.value = false;
    }
  },
  { immediate: true }
);

// Once the cache is ready the pane switches to HLS, so its permit returns to the
// pool for a pane that is still waiting.
watch(isHls, (ready) => {
  if (ready && liveToken.value) {
    releaseLiveTranscode();
    liveToken.value = false;
  }
});

onMounted(() => {
  void loadMeta();
  // A waiting pane must retry the permit pool: another pane may release one when
  // its cache becomes ready.
  tokenTimer = setInterval(() => {
    if (profile.value === 'transcode' && !isHls.value && !liveToken.value && !liveFallback.value) {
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
});
</script>

<template>
  <div class="wpp-root" @pointerdown.capture="emit('activate')">
    <ProVideoPlayer
      v-if="src"
      :key="`${slot.rev || 0}-${isHls ? 'h' : 'm'}`"
      :src="src"
      :stream-type="streamType"
      media-kind="movie"
      :media-id="slot.movieId"
      :episode-index="slot.epIdx"
      :initial-time="isLiveRemux ? 0 : resumeSec"
      :remux-mode="isLiveRemux"
      :remux-offset-sec="isLiveRemux ? remuxStartSec : 0"
      :known-duration-sec="durSec"
      :poster="slot.poster || undefined"
      :autoplay="true"
      :keyboard-muted="!active"
      :silent="Boolean(silent)"
      :pane-id="slot.id"
      :page-actions="false"
      dblclick-mode="solo"
      fullscreen-target-id="player-split-stage"
      @timeupdate="onTime"
      @pause="onPause"
      @remux-seek="onRemuxSeek"
      @request-solo="toggleSolo(slot.id)"
    />

    <div v-if="!src" class="wpp-cover">
      <img v-if="slot.poster" :src="slot.poster" :alt="slot.title" />
      <span class="wpp-tip">
        {{ note || (waitingForCache ? '转码排队中，缓存就绪后自动开播' : hlsProgressNote || '准备中…') }}
      </span>
    </div>

    <div class="wpp-top">
      <span class="wpp-title" :title="slot.title">{{ slot.title }}</span>
      <span v-if="slot.epName" class="wpp-ep">{{ slot.epName }}</span>
      <button
        type="button"
        class="wpp-btn"
        :title="quality === 'smooth' ? '当前为流畅转码，点击回到原画直通' : '当前为原画直通，点击切换为流畅转码'"
        @click.stop="toggleQuality"
      >
        {{ quality === 'smooth' ? '流畅' : '原画' }}
      </button>
      <button type="button" class="wpp-btn" title="移出分屏" @click.stop="emit('remove')">✕</button>
    </div>

    <p v-if="note && src" class="wpp-note">{{ note }}</p>
    <p v-else-if="needsTransform && hlsState === 'building' && src" class="wpp-note">
      {{ hlsProgressNote || '后台生成流畅缓存中…' }}
    </p>
  </div>
</template>

<style scoped>
.wpp-root {
  position: relative;
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  min-height: 0;
  overflow: hidden;
  background: #05080d;
}
.wpp-root > :deep(.pvp-root) {
  flex: 1 1 0;
  height: auto;
  min-height: 0;
  border: none;
  border-radius: 0;
}
.wpp-cover {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  background: #05080d;
}
.wpp-cover img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  opacity: 0.32;
}
.wpp-tip {
  position: absolute;
  padding: 4px 10px;
  font-size: 12px;
  color: #cbd5e1;
  text-align: center;
  background: rgba(0, 0, 0, 0.6);
  border-radius: 999px;
}
/* The pane chrome sits on top of the player's own bar: title and the two
   pane-level actions (quality, close). */
.wpp-top {
  position: absolute;
  top: 0;
  right: 0;
  left: 0;
  z-index: 16;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 8px;
  font-size: 11px;
  color: #e5eaf2;
  pointer-events: none;
  background: linear-gradient(180deg, rgba(0, 0, 0, 0.7), transparent);
}
.wpp-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.wpp-ep {
  flex: none;
  color: #94a3b8;
}
.wpp-btn {
  flex: none;
  margin-left: auto;
  padding: 2px 6px;
  font-size: 10px;
  color: #dbe3ee;
  cursor: pointer;
  pointer-events: auto;
  background: rgba(0, 0, 0, 0.5);
  border: 0;
  border-radius: 5px;
}
.wpp-btn + .wpp-btn {
  margin-left: 0;
}
.wpp-btn:hover {
  background: rgba(255, 255, 255, 0.2);
}
.wpp-note {
  position: absolute;
  right: 8px;
  bottom: 46px;
  z-index: 15;
  max-width: 72%;
  padding: 3px 8px;
  margin: 0;
  font-size: 11px;
  color: #fde68a;
  pointer-events: none;
  background: rgba(0, 0, 0, 0.62);
  border-radius: 6px;
}
</style>

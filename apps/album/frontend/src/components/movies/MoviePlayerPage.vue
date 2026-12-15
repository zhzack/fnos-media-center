<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { movieApi } from '../../api/movieApi';
import { useToast } from '../../composables/useToast';
import { formatBytes, formatDuration } from '../../composables/useFormat';
import type { MovieItem, MovieMediaInfo, PlaylistItem } from '../../types';
import ProVideoPlayer from '../ProVideoPlayer.vue';
import PlaylistSidePane from './PlaylistSidePane.vue';
import PlayerSplitHost from './PlayerSplitHost.vue';
import PlayerStageOverlay from './PlayerStageOverlay.vue';
import { withPosterBust } from './movieUtils';
import { fmtOnlineBytes, useOnlineCinema } from '../../domains/cinema/composables/useOnlineCinema';
import { useHlsCache } from '../../domains/cinema/composables/useHlsCache';
import { MAIN_SLOT_ID, toggleSolo, useVideoWall } from '../../domains/cinema/composables/useVideoWall';

const { showToast } = useToast();
const { slots: wallSlots, soloId: wallSoloId, activeId: wallActiveId, activate: focusPane, removeSlot: removePane } = useVideoWall();
const online = useOnlineCinema();
const isOnline = computed(() => props.movie.source_mode === 'online' || props.movie.movie_id <= 0);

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
  (e: 'switch-local', localMovie: MovieItem): void;
  (e: 'promote-pane', movieId: number, epIdx: number): void;
}>();

const playerRef = ref<InstanceType<typeof ProVideoPlayer> | null>(null);
/** The split view routes shortcuts to whichever pane has focus; the main player
 *  must stop listening when a side pane owns them. */
const mainKeyboard = ref(true);

/** The first tile is this page's own film, so closing it hands the stage to the
 *  next pane — and that means navigating the page to that film, not just
 *  dropping a tile and leaving an empty main area behind. A pane showing the
 *  same film cannot take over: switching the page to it would look like nothing
 *  happened, so those are passed over. */
function onCloseMain(slotId: string) {
  const curId = props.movie.movie_id;
  const curEp = props.activeEpIdx;
  const others = wallSlots.value.filter((s) => !(s.movieId === curId && s.epIdx === curEp));
  const pick = others.find((s) => s.id === slotId) || others[0];
  removePane(pick ? pick.id : slotId);
  if (pick) emit('promote-pane', pick.movieId, pick.epIdx);
}
const theaterMode = ref(false);
const showMediaInfo = ref(false);
const showAudioMenu = ref(false);
const showExternalMenu = ref(false);
const mediaInfo = ref<MovieMediaInfo | null>(null);
const mediaInfoLoading = ref(false);

const remuxMode = ref(false);
const selectedAudioIdx = ref(0);
const transcodeVideo = ref(false);
const remuxStartSec = ref(0);
const audioRemuxTried = ref(false);
const videoTranscodeTried = ref(false);
const corruptFileError = ref('');

const skipIntroSec = ref<number>(props.movie.skip_intro_sec ?? 85);
const liveCurSec = ref(0);
const liveDurSec = ref(0);
const outroDismissed = ref(false);

const currentEp = computed(() => props.movie.videos?.[props.activeEpIdx]);
const displayTitle = computed(() => {
  if ((props.movie.episode_count || 0) > 1 && currentEp.value?.name) {
    return `${props.movie.title} · ${currentEp.value.name}`;
  }
  return props.movie.title;
});

const audioTracksList = computed(() => mediaInfo.value?.audio_tracks || []);
const needsAudioRemuxHint = computed(() => {
  const first = audioTracksList.value[selectedAudioIdx.value] || audioTracksList.value[0];
  return Boolean(first?.needs_remux && !remuxMode.value);
});

const onlineStream = computed(() =>
  isOnline.value ? online.getStreamUrl(props.activeEpIdx, { remux: remuxMode.value, transcodeVideo: transcodeVideo.value }) : { url: '', streamType: 'mp4' as const }
);

const needsStreamTransform = computed(
  () => !isOnline.value && (remuxMode.value || selectedAudioIdx.value > 0 || transcodeVideo.value)
);
const { hlsState, hlsPlaylistUrl, hlsProgressNote, hlsResumeSec, decodePref, isHls, setDecodePref, startHlsCache, resetHls } = useHlsCache({
  movieId: () => props.movie.movie_id,
  episodeIndex: () => props.activeEpIdx,
  audio: () => selectedAudioIdx.value,
  needsTransform: needsStreamTransform,
  currentSec: () => liveCurSec.value || playerRef.value?.getCurrentTime?.() || 0,
  onReady: () => showToast('流畅缓存已就绪，拖动进度条现在会更快', 'ok', 2200),
  onFailed: (msg) => showToast(msg, 'warn', 2600),
});
// HLS owns src only when ready; seeks are then native (no remux-seek rebuild).
const playerRemuxMode = computed(() => needsStreamTransform.value && !isHls.value);

const streamSrc = computed(() => {
  if (isOnline.value) return onlineStream.value.url;
  if (isHls.value) return hlsPlaylistUrl.value;
  const params = new URLSearchParams({ index: String(props.activeEpIdx) });
  if (needsStreamTransform.value) {
    params.set('remux', '1');
    if (selectedAudioIdx.value > 0) params.set('audio', String(selectedAudioIdx.value));
    if (transcodeVideo.value) params.set('transcode_video', '1');
    if (remuxStartSec.value > 2) params.set('start', String(Math.floor(remuxStartSec.value)));
  }
  return `/api/v1/movies/${props.movie.movie_id}/stream?${params.toString()}`;
});

/** The online/corrupt panels replace the whole stage, so the split host only
 *  mounts when there is a real stream to play. */
const showStageOverlay = computed(() =>
  (!isOnline.value && Boolean(corruptFileError.value)) || (isOnline.value && (!streamSrc.value || online.isBusy.value)));

/** Aspect of the film in the main pane, so the layout scorer knows how wide it
 *  wants to be instead of assuming 16:9. */
const mainAspect = computed(() => {
  const w = mediaInfo.value?.video?.width || mediaInfo.value?.width || 0;
  const h = mediaInfo.value?.video?.height || mediaInfo.value?.height || 0;
  return w > 0 && h > 0 ? w / h : 0;
});

const absoluteDirectStreamUrl = computed(() => {
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  if (isOnline.value) {
    const u = onlineStream.value.url;
    return u.startsWith('http') ? u : (u ? `${origin}${u}` : '');
  }
  return `${origin}/api/v1/movies/${props.movie.movie_id}/stream?index=${props.activeEpIdx}`;
});

const m3uDownloadUrl = computed(
  () => `/api/v1/movies/${props.movie.movie_id}/playlist.m3u?index=${props.activeEpIdx}`
);

const outroRemainingSec = computed(() => {
  if (
    outroDismissed.value ||
    !props.autoPlayNext ||
    (props.movie.episode_count || 0) <= 1 ||
    props.activeEpIdx >= (props.movie.videos?.length || 1) - 1
  ) {
    return 0;
  }
  const dur = liveDurSec.value;
  const cur = liveCurSec.value;
  if (dur < 120 || cur < 30) return 0;
  const rem = dur - cur;
  return rem > 0.5 && rem <= 15 ? Math.ceil(rem) : 0;
});

const showSkipIntroBtn = computed(
  () => skipIntroSec.value > 0 && liveCurSec.value < Math.max(skipIntroSec.value + 45, 180)
);

function formatTrackLabel(t: MovieMediaInfo['audio_tracks'][number], idx: number): string {
  const parts = [t.title || t.language || `音轨 ${idx + 1}`, t.codec];
  if (t.channels) parts.push(`${t.channels}ch`);
  return parts.filter(Boolean).join(' · ');
}

function canPlayHevc10Native(): boolean {
  if (typeof document === 'undefined') return true;
  const v = document.createElement('video');
  return Boolean(
    v.canPlayType('video/mp4; codecs="hev1.2.4.L120.B0"') ||
    v.canPlayType('video/mp4; codecs="hvc1.2.4.L120.B0"')
  );
}

function switchStreamMode(nextRemux: boolean, nextAudio = selectedAudioIdx.value, nextTranscode = transcodeVideo.value) {
  const cur = playerRef.value?.getCurrentTime?.() || liveCurSec.value || (remuxMode.value ? remuxStartSec.value : props.initialSeekTime) || 0;
  remuxStartSec.value = nextRemux || nextAudio > 0 || nextTranscode ? Math.floor(cur) : 0;
  remuxMode.value = nextRemux || nextAudio > 0 || nextTranscode;
  selectedAudioIdx.value = nextAudio;
  transcodeVideo.value = nextTranscode;
  showAudioMenu.value = false;
  if (needsStreamTransform.value) {
    startHlsCache(nextTranscode ? 'transcode' : 'passthrough');
    showToast(
      `已切换兼容模式（音轨 #${nextAudio + 1}${nextTranscode ? ' + H.264 视频' : ' · 视频无损直通'}），后台生成流畅缓存中…`,
      'info',
      2800
    );
  } else {
    resetHls();
    showToast('已切回直接播放模式', 'info', 2600);
  }
}

function onPlayerMediaError(code: number) {
  if (corruptFileError.value) return;
  if (!transcodeVideo.value && !videoTranscodeTried.value && (code === 3 || code === 4)) {
    videoTranscodeTried.value = true;
    switchStreamMode(true, selectedAudioIdx.value, true);
    showToast('浏览器无法直接解码当前画面/编码，已自动切换全兼容 H.264 转码播放', 'warn', 3200);
  }
}

function openOnlineFallback() {
  online.openOnlineMedia(
    {
      title: props.movie.title,
      originalTitle: props.movie.original_title || '',
      year: props.movie.year || '',
      rating: props.movie.rating || 0,
      plot: props.movie.plot || '',
      posterUrl: props.movie.poster_url || '',
      mediaType: props.movie.category === 'anime' ? 'anime' : props.movie.category === 'series' ? 'tv' : 'movie',
    },
    { autoPlay: true }
  );
}

function handleSkipIntro() {
  const cur = playerRef.value?.getCurrentTime?.() || liveCurSec.value || 0;
  const target = cur < 15 ? skipIntroSec.value : cur + skipIntroSec.value;
  playerRef.value?.seekTo(target);
  showToast(`⏩ 已跳过片头 (+${skipIntroSec.value}s)`, 'ok', 1600);
}

async function editSkipIntroSec() {
  const raw = prompt('设置本片/本剧「跳过片头」秒数（例如番剧通常为 85 或 90 秒）：', String(skipIntroSec.value));
  if (raw === null) return;
  const num = Math.max(0, Math.min(600, Math.round(Number(raw))));
  if (!Number.isFinite(num)) return;
  skipIntroSec.value = num;
  try {
    await movieApi.setSkipIntro(props.movie.movie_id, num);
    showToast(`已保存跳过片头时长：${num} 秒`, 'ok', 1800);
  } catch {}
}

function openExternalPlayer(kind: 'potplayer' | 'iina' | 'mpv' | 'infuse' | 'copy' | 'm3u') {
  showExternalMenu.value = false;
  const url = absoluteDirectStreamUrl.value;
  if (kind === 'copy') {
    navigator.clipboard?.writeText(url).then(
      () => showToast('已复制视频直链，可粘贴至任意播放器', 'ok', 2200),
      () => showToast('复制失败，请手动复制', 'warn')
    );
    return;
  }
  if (kind === 'm3u') {
    window.open(m3uDownloadUrl.value, '_blank');
    return;
  }
  const schemeMap: Record<string, string> = {
    potplayer: `potplayer://${url}`,
    iina: `iina://weblink?url=${encodeURIComponent(url)}`,
    mpv: `mpv://${url}`,
    infuse: `infuse://x-callback-url/play?url=${encodeURIComponent(url)}`,
  };
  window.location.href = schemeMap[kind];
  showToast(`正在唤起 ${kind.toUpperCase()}...（若未响应可下载 .m3u 文件打开）`, 'info', 3000);
}

function onRemuxSeek(targetSec: number) {
  // HLS mode seeks are handled natively by hls.js; only the live-remux
  // fallback (no cached manifest yet) rebuilds the src via remuxStartSec.
  if (isHls.value) return;
  remuxStartSec.value = Math.max(0, Math.floor(targetSec));
  liveCurSec.value = remuxStartSec.value;
}

function onPlayerTimeUpdate(c: number, d: number) {
  liveCurSec.value = c;
  liveDurSec.value = d;
  emit('timeupdate', c, d);
}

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
      const mi = mediaInfo.value;
      if (mi && mi.exists && !mi.video && (!mi.duration_sec || mi.duration_sec <= 0)) {
        corruptFileError.value = `文件「${mi.file_name || currentEp.value?.name || ''}」已损坏或尚未下载完成（无法解析任何音视频流，可能为未下完的 BT/Aria2 占位文件）`;
        return;
      }
      const v = mi?.video;
      const vCodec = String(v?.codec || '');
      const isMkv = String(mi?.container || '').toUpperCase() === 'MKV' || /\.mkv$/i.test(currentEp.value?.path || '');
      const isHevc = /hevc|h265/i.test(vCodec);
      const isHevc10 = Boolean(isHevc && ((v?.bit_depth || 8) >= 10 || /main\s*10/i.test(v?.profile || '') || /10/i.test(v?.pix_fmt || '')));
      const isDv = /dv|dolby/i.test(String(v?.dynamic_range || ''));
      const isUnsafeVideo = isDv || (isHevc10 && (isMkv || !canPlayHevc10Native())) || /vc1|mpeg2|mpeg4|wmv/i.test(vCodec);
      const a = (mi?.audio_tracks || [])[selectedAudioIdx.value] || mi?.audio;

      // Respect the persistent decode preference when it overrides auto.
      const pref = decodePref.value;
      const forceCompatible = pref === 'compatible';
      const preferPassthrough = pref === 'passthrough';

      if (!forceCompatible && !preferPassthrough && !transcodeVideo.value && !videoTranscodeTried.value && isUnsafeVideo) {
        videoTranscodeTried.value = true;
        switchStreamMode(true, selectedAudioIdx.value, true);
        showToast('检测到 10-bit HEVC / 特殊视频编码，已自动切换全兼容 H.264 转码', 'info', 2800);
      } else if (forceCompatible && !transcodeVideo.value && !videoTranscodeTried.value && (isUnsafeVideo || isHevc)) {
        videoTranscodeTried.value = true;
        switchStreamMode(true, selectedAudioIdx.value, true);
        showToast('按你的「兼容优先」偏好，已使用 H.264 转码', 'info', 2400);
      } else if (!remuxMode.value && !audioRemuxTried.value && (a?.needs_remux || (isMkv && isHevc))) {
        audioRemuxTried.value = true;
        switchStreamMode(true, selectedAudioIdx.value, false);
        showToast(
          a?.needs_remux
            ? `检测到 ${a.codec || '多声道'} 音轨，已自动切换 AAC 兼容封装`
            : '检测到 MKV+HEVC 封装，已自动切换 MP4 兼容流',
          'info',
          2600
        );
      }
    }
  } catch {
    mediaInfo.value = null;
  } finally {
    mediaInfoLoading.value = false;
  }
}

watch(
  () => [props.movie.movie_id, props.activeEpIdx, online.engine.value, online.activeRoadIdx.value] as const,
  ([mid, ep]) => {
    resetHls();
    remuxMode.value = false;
    selectedAudioIdx.value = 0;
    transcodeVideo.value = false;
    remuxStartSec.value = 0;
    audioRemuxTried.value = false;
    videoTranscodeTried.value = false;
    corruptFileError.value = '';
    outroDismissed.value = false;
    liveCurSec.value = 0;
    liveDurSec.value = 0;
    skipIntroSec.value = props.movie.skip_intro_sec ?? 85;
    if (isOnline.value) {
      mediaInfo.value = null;
      if (online.engine.value === 'kazumi') {
        void online.resolveKazumiEpisode(ep);
      } else {
        const vid = props.movie.videos?.[ep];
        if (vid?.suggested_transcode) {
          remuxMode.value = true;
          transcodeVideo.value = true;
        }
      }
      return;
    }
    void fetchMediaInfo(mid, ep);
  },
  { immediate: true }
);

defineExpose({
  seekTo: (sec: number) => playerRef.value?.seekTo(sec),
  play: () => playerRef.value?.play(),
  getCurrentTime: () => playerRef.value?.getCurrentTime?.() || liveCurSec.value || 0,
  pokeControls: (hold?: boolean) => (playerRef.value as any)?.pokeControls?.(hold),
  hideControlsNow: () => (playerRef.value as any)?.hideControlsNow?.(),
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
        <span v-if="isOnline" class="mpp-queue-badge" style="border-color: var(--brand); color: var(--brand);">
          {{ online.engine.value === 'kazumi' ? '📺 在线直链' : `⚡ 磁力秒播 · ${fmtOnlineBytes(online.torrSpeed.value)}/s` }}
        </span>
        <button
          v-if="isOnline && online.dlBridge.readyLocalMovie.value"
          class="btn-sm primary"
          title="本地已下载入库，点击无缝切换到本地原画并从当前秒数续播"
          @click="emit('switch-local', online.dlBridge.readyLocalMovie.value!)"
        >
          ✅ 切本地原画
        </button>
        <span
          v-else-if="isOnline && online.dlBridge.dlActive.value"
          class="mpp-queue-badge"
          style="border-color: #34d399; color: #34d399;"
          :title="online.dlBridge.autoSwitchToLocal.value ? '下载入库后将自动无缝切换本地原画' : '已关闭自动切换，完成后可手动点切'"
        >
          {{ online.dlBridge.dlStatus.value === 'archiving' ? '📦 归档入库中...' : `⬇️ ${online.dlBridge.dlProgress.value}%${online.dlBridge.dlSpeedStr.value ? ' · ' + online.dlBridge.dlSpeedStr.value : ''}` }}
        </span>
        <button
          v-else-if="isOnline && online.torrResults.value.length"
          class="btn-sm primary"
          :disabled="online.pushingQb.value"
          title="把当前磁力源推送到 qBittorrent 永久下载到本地片库（下完自动切本地）"
          @click="online.saveCurrentToQb()"
        >
          {{ online.pushingQb.value ? '⏳ 转存中...' : '📥 转存 qB' }}
        </button>
        <span v-if="queuePositionLabel" class="mpp-queue-badge">{{ queuePositionLabel }}</span>

        <!-- 音轨与兼容转码菜单 -->
        <div class="mpp-pop-wrap">
          <button
            class="btn-sm"
            :class="{ primary: remuxMode, 'mpp-warn-btn': needsAudioRemuxHint }"
            title="选择多音轨或开启 DTS/TrueHD/HEVC 实时兼容转码"
            @click="showAudioMenu = !showAudioMenu; showExternalMenu = false; showMediaInfo = false"
          >
            {{ remuxMode ? `🔊 转码音轨 #${selectedAudioIdx + 1}` : (needsAudioRemuxHint ? '⚠️ 开启音频兼容' : '🔊 音轨/解码') }}
          </button>
          <div v-if="showAudioMenu" class="mpp-dropdown">
            <div class="mpp-dd-title">解码偏好（记住选择，自动应用到新视频）</div>
            <div class="mpp-pref-row">
              <button class="mpp-pref-btn" :class="{ active: decodePref === 'auto' }" @click="setDecodePref('auto')">自动</button>
              <button class="mpp-pref-btn" :class="{ active: decodePref === 'passthrough' }" @click="setDecodePref('passthrough')">直通优先</button>
              <button class="mpp-pref-btn" :class="{ active: decodePref === 'compatible' }" @click="setDecodePref('compatible')">兼容优先</button>
            </div>
            <div class="mpp-dd-divider"></div>
            <div class="mpp-dd-title">当前视频播放模式</div>
            <button
              class="mpp-dd-item"
              :class="{ active: !remuxMode }"
              @click="switchStreamMode(false, 0, false)"
            >
              ⚡ 直接播放（原画无转码）
            </button>
            <button
              class="mpp-dd-item"
              :class="{ active: remuxMode && !transcodeVideo }"
              @click="switchStreamMode(true, selectedAudioIdx, false)"
            >
              🔊 音频转 AAC（视频无损直通，解 DTS/TrueHD 无声）
            </button>
            <button
              class="mpp-dd-item"
              :class="{ active: remuxMode && transcodeVideo }"
              @click="switchStreamMode(true, selectedAudioIdx, true)"
            >
              🎞️ 全兼容转码（H.264 + AAC，解 10bit HEVC 黑屏）
            </button>
            <template v-if="audioTracksList.length > 1">
              <div class="mpp-dd-divider"></div>
              <div class="mpp-dd-title">切换音轨 ({{ audioTracksList.length }})</div>
              <button
                v-for="(trk, idx) in audioTracksList"
                :key="idx"
                class="mpp-dd-item"
                :class="{ active: selectedAudioIdx === idx && (remuxMode || idx === 0) }"
                @click="switchStreamMode(true, idx, transcodeVideo)"
              >
                🎵 {{ formatTrackLabel(trk, idx) }}
              </button>
            </template>
          </div>
        </div>

        <!-- 外部播放器直链与 M3U -->
        <div class="mpp-pop-wrap">
          <button
            class="btn-sm"
            title="使用本地 PotPlayer / IINA / MPV / Infuse 硬件解码播放"
            @click="showExternalMenu = !showExternalMenu; showAudioMenu = false; showMediaInfo = false"
          >
            📺 外部播放器
          </button>
          <div v-if="showExternalMenu" class="mpp-dropdown">
            <div class="mpp-dd-title">本地硬解播放器（4K 杜比/原盘推荐）</div>
            <button class="mpp-dd-item" @click="openExternalPlayer('potplayer')">🎬 PotPlayer (Windows)</button>
            <button class="mpp-dd-item" @click="openExternalPlayer('iina')">🍏 IINA (macOS)</button>
            <button class="mpp-dd-item" @click="openExternalPlayer('mpv')">⚡ MPV</button>
            <button class="mpp-dd-item" @click="openExternalPlayer('infuse')">📱 Infuse (iOS/macOS)</button>
            <div class="mpp-dd-divider"></div>
            <button class="mpp-dd-item" @click="openExternalPlayer('m3u')">📥 下载 .m3u 剧集播放列表</button>
            <button class="mpp-dd-item" @click="openExternalPlayer('copy')">🔗 复制当前集直链 URL</button>
          </div>
        </div>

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
          @click="showMediaInfo = !showMediaInfo; showAudioMenu = false; showExternalMenu = false"
        >
          ⓘ
        </button>
      </div>
    </div>

    <!-- 右上角半透明「播放信息 / 媒体源信息」悬浮卡片 -->
    <div v-if="showMediaInfo" class="mpp-info-popover">
      <div class="mpp-info-head">
        <span>播放类型：{{ isHls ? (transcodeVideo ? 'HLS 缓存 (H.264 720p)' : 'HLS 缓存 (视频直通)') : (transcodeVideo ? '实时全兼容转码 (H.264)' : remuxMode ? '实时音频转码 (视频直通)' : '直接播放') }}</span>
        <div v-if="hlsProgressNote && hlsState !== 'ready'" class="mpp-hls-note">{{ hlsProgressNote }}</div>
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
        <PlayerStageOverlay
          v-if="showStageOverlay"
          :is-online="isOnline"
          :stream-src="streamSrc"
          :corrupt-error="corruptFileError"
          :online="online"
          @back-detail="emit('back-detail')"
          @online-fallback="openOnlineFallback"
        />
        <PlayerSplitHost
          v-else
          :main-aspect="mainAspect"
          @update:main-keyboard="mainKeyboard = $event"
          @close-main="onCloseMain"
        >
          <template #primary>
          <ProVideoPlayer
            ref="playerRef"
            :src="streamSrc"
            :stream-type="isHls ? 'hls' : onlineStream.streamType"
            media-kind="movie"
            :media-id="movie.movie_id"
            :episode-index="activeEpIdx"
            :initial-time="isHls ? hlsResumeSec : (remuxMode ? 0 : initialSeekTime)"
            :poster="isOnline ? (movie.fanart_url || movie.poster_url) : withPosterBust(movie.fanart_url || movie.poster_url, movie.movie_id, posterBump)"
            :title="movie.title"
            :autoplay="true"
            fullscreen-target-id="player-split-stage"
            dblclick-mode="solo"
            @request-solo="toggleSolo(MAIN_SLOT_ID)"
            :keyboard-muted="!mainKeyboard"
            :silent="Boolean(wallSoloId) && wallSoloId !== MAIN_SLOT_ID"
            :playlist-open="stageFullscreen && showPlayerPlaylist"
            :show-theater-button="true"
            :theater-mode="theaterMode"
            :remux-mode="playerRemuxMode"
            :remux-offset-sec="playerRemuxMode ? remuxStartSec : 0"
            :known-duration-sec="mediaInfo?.duration_sec || 0"
            @remux-seek="onRemuxSeek"
            @media-error="onPlayerMediaError"
            @timeupdate="onPlayerTimeUpdate"
            @pause="(c, d) => emit('pause', c, d)"
            @ended="(d) => emit('ended', d)"
            @prev="emit('prev')"
            @next="emit('next')"
            @toggle-playlist="emit('toggle-playlist')"
            @toggle-theater="theaterMode = !theaterMode"
          />
          </template>
        </PlayerSplitHost>

        <!-- 片尾倒计时自动切下一集浮条 -->
        <div v-if="outroRemainingSec > 0" class="mpp-outro-overlay">
          <span>⏭ {{ outroRemainingSec }} 秒后自动播放下一集</span>
          <button class="btn-sm primary" @click="emit('next')">立即播放</button>
          <button class="btn-sm" @click="outroDismissed = true">取消</button>
        </div>
      </div>

      <div class="mpp-below-col">
        <div class="mpp-nav-bar">
          <button class="btn-sm" title="上一个 (PageUp / B)" @click="emit('prev')">⏮ 上一个</button>
          <button class="btn-sm" title="下一个 (PageDown / N)" @click="emit('next')">⏭ 下一个</button>
          <button
            v-if="showSkipIntroBtn"
            class="btn-sm mpp-skip-btn"
            :title="`快进 ${skipIntroSec} 秒跳过片头`"
            @click="handleSkipIntro"
          >
            ⏩ 跳过片头 (+{{ skipIntroSec }}s)
          </button>
          <button class="btn-sm" title="自定义本剧跳过片头秒数" @click="editSkipIntroSec">⏱️ 设片头</button>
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
          :wall-slots="wallSlots"
          :wall-active-id="wallActiveId"
          :wall-solo-id="wallSoloId"
          @focus-wall-slot="focusPane"
          @solo-wall-slot="toggleSolo"
          @remove-wall-slot="removePane"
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
.mpp-shell { margin: -14px -18px 0; min-height: calc(100vh - 60px); background: var(--bg-app); color: var(--fg-default); position: relative; display: flex; flex-direction: column; }
.mpp-topbar { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 20px; background: var(--bg-surface); border-bottom: 1px solid var(--border-subtle); }
.mpp-top-left, .mpp-top-right { display: flex; align-items: center; gap: 10px; min-width: 0; }
.mpp-back-btn { display: inline-flex; align-items: center; gap: 8px; padding: 5px 12px; border-radius: 999px; border: 1px solid var(--border-default); background: var(--bg-sunken); color: var(--fg-default); font-size: 14px; font-weight: 600; max-width: 55vw; }
.mpp-back-btn:hover { border-color: var(--brand); }
.mpp-top-title { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mpp-lib-btn { background: transparent; color: var(--fg-muted); }
.mpp-queue-badge { font-size: 12px; color: var(--brand); }
.mpp-info-icon { width: 32px; height: 32px; padding: 0; border-radius: 999px; display: inline-flex; align-items: center; justify-content: center; font-size: 15px; background: var(--bg-sunken); border: 1px solid var(--border-default); color: var(--fg-default); }
.mpp-info-icon.active { background: var(--brand-surface); border-color: var(--brand); color: var(--brand); }
.mpp-info-popover {
  position: absolute; top: 56px; right: 20px; z-index: 40; width: 340px; max-width: calc(100vw - 32px);
  padding: 14px 16px; border-radius: var(--radius-md); background: var(--bg-raised);
  border: 1px solid var(--border-default); box-shadow: var(--shadow-2); font-size: 12px;
  color: var(--fg-default); display: flex; flex-direction: column; gap: 10px;
}
.mpp-info-head { display: flex; align-items: center; justify-content: space-between; font-weight: 600; color: var(--fg-default); }
.mpp-info-close { border: none; background: transparent; padding: 2px 6px; color: var(--fg-muted); }
.mpp-info-loading { color: var(--fg-muted); padding: 8px 0; }
.mpp-info-subtitle, .mpp-stream-title { font-weight: 600; color: var(--fg-default); margin-bottom: 4px; }
.mpp-info-row { display: flex; justify-content: space-between; gap: 8px; line-height: 1.6; }
.mpp-info-row span { color: var(--fg-muted); }
.mpp-info-row strong { color: var(--fg-default); font-weight: 500; }
.mpp-info-divider { height: 1px; background: var(--border-subtle); }
.mpp-info-streams { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; padding-top: 4px; border-top: 1px solid var(--border-subtle); }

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

.mpp-video-box { grid-area: video; background: #000; border-radius: 10px; overflow: hidden; min-width: 0; }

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

.mpp-nav-bar { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 8px 12px; border-radius: var(--radius-md); background: var(--bg-surface); border: 1px solid var(--border-subtle); }
.mpp-summary-card {
  padding: 12px 14px; border-radius: var(--radius-md); background: var(--bg-surface);
  border: 1px solid var(--border-subtle); display: flex; flex-direction: column; gap: 6px;
}
.mpp-summary-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.mpp-summary-head h2 { margin: 0; font-size: 16px; color: var(--fg-default); }
.mpp-summary-tags { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; font-size: 12px; color: var(--fg-muted); }
.mpp-summary-tags .gold { color: var(--warning); font-weight: 600; }
.mpp-summary-tags .sky { color: var(--brand); font-weight: 600; }
.mpp-summary-plot { margin: 0; font-size: 13px; line-height: 1.6; color: var(--fg-muted); }
.mpp-pl-counter { font-size: 12px; color: var(--brand); padding: 0 4px; }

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

.mpp-stage:fullscreen :deep(.psh-root), .mpp-stage:-webkit-full-screen :deep(.psh-root),
.mpp-stage:fullscreen :deep(.psh-cell.single), .mpp-stage:-webkit-full-screen :deep(.psh-cell.single) { height: 100% !important; }

.mpp-stage:fullscreen :deep(.pvp-root), .mpp-stage:-webkit-full-screen :deep(.pvp-root) { height: 100% !important; }
.mpp-stage:fullscreen :deep(.pvp-stage), .mpp-stage:-webkit-full-screen :deep(.pvp-stage) { flex: 1 1 0 !important; min-height: 0 !important; height: auto !important; }
.mpp-stage.stage-idle,
.mpp-stage.stage-idle :deep(.pvp-stage),
.mpp-stage.stage-idle :deep(.pvp-video) {
  cursor: none !important;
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

.mpp-pop-wrap {
  position: relative;
}

.mpp-warn-btn { border-color: var(--warning) !important; background: var(--warning-surface) !important; color: var(--warning) !important; }
.mpp-hls-note { font-size: 11px; color: var(--fg-muted); margin-top: 6px; line-height: 1.5; }
.mpp-pref-row { display: flex; gap: 4px; padding: 2px 8px 6px; }
.mpp-pref-btn { flex: 1; font-size: 11px; padding: 5px 4px; cursor: pointer; border: 1px solid var(--border-default); border-radius: var(--radius-sm); background: var(--bg-raised); color: var(--fg-muted); }
.mpp-pref-btn.active { border-color: var(--accent); color: var(--accent); background: var(--accent-surface); }
.mpp-dropdown {
  position: absolute; top: calc(100% + 8px); right: 0; min-width: 260px; padding: 8px;
  border-radius: var(--radius-md); background: var(--bg-raised); border: 1px solid var(--border-default);
  box-shadow: var(--shadow-2); display: flex; flex-direction: column; gap: 4px; z-index: 60;
}
.mpp-dd-title { font-size: 11px; color: var(--fg-muted); padding: 4px 8px; }
.mpp-dd-divider { height: 1px; background: var(--border-subtle); margin: 4px 0; }
.mpp-dd-item {
  width: 100%; text-align: left; padding: 7px 10px; border-radius: 8px;
  border: 1px solid transparent; background: transparent; color: var(--fg-default); font-size: 12.5px;
}
.mpp-dd-item:hover { background: var(--bg-hover); }
.mpp-dd-item.active { background: var(--brand-surface); border-color: var(--brand); color: var(--brand); }
.mpp-video-box { position: relative; }
.mpp-outro-overlay { position: absolute; right: 18px; bottom: 72px; z-index: 30; display: flex; align-items: center; gap: 8px; padding: 10px 14px; border-radius: var(--radius-md); background: var(--bg-raised); border: 1px solid var(--brand); box-shadow: var(--shadow-2); font-size: 13px; color: var(--fg-default); }
.mpp-skip-btn { border-color: var(--brand) !important; background: var(--brand-surface) !important; color: var(--brand) !important; }
</style>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { api } from '../api/client';
import type { SubtitleTrack } from '../types';
import { useToast } from '../composables/useToast';
import { useSettings } from '../composables/useSettings';

const { showToast } = useToast();
const { appSettings } = useSettings();

const props = withDefaults(
  defineProps<{
    src: string;
    mediaKind?: 'movie' | 'photo';
    mediaId?: number;
    episodeIndex?: number;
    initialTime?: number;
    autoplay?: boolean;
    poster?: string;
    title?: string;
  }>(),
  {
    episodeIndex: 0,
    initialTime: 0,
    autoplay: true,
    poster: '',
    title: '',
  }
);

const emit = defineEmits<{
  (e: 'timeupdate', currentTime: number, duration: number): void;
  (e: 'pause', currentTime: number, duration: number): void;
  (e: 'ended', duration: number): void;
}>();

const wrapRef = ref<HTMLElement | null>(null);
const videoRef = ref<HTMLVideoElement | null>(null);

const isPlaying = ref(false);
const currentTime = ref(0);
const duration = ref(0);
const volume = ref(1);
const muted = ref(false);
const loopEnabled = ref(false);
const playbackRate = ref(appSettings.value.video_default_speed || 1.0);
const fitMode = ref<'contain' | 'cover' | 'fill'>('contain');
const rotationDeg = ref(0);
const mirrorH = ref(false);
const isFullscreen = ref(false);
const isWebFullscreen = ref(Boolean(appSettings.value.video_default_fullscreen));
const showShortcuts = ref(false);

const subtitles = ref<SubtitleTrack[]>([]);
const selectedSubPath = ref<string>('');
const lastSubPath = ref<string>('');
const subOffsetSec = ref(0);
const subSize = ref<'sm' | 'md' | 'lg'>(appSettings.value.video_subtitle_font_size || 'md');

const osdMsg = ref('');
let osdTimer: number | null = null;

const speedOptions = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0];

function flashOsd(msg: string) {
  osdMsg.value = msg;
  if (osdTimer !== null) clearTimeout(osdTimer);
  osdTimer = window.setTimeout(() => {
    osdMsg.value = '';
  }, 1300);
}

const cueFontSize = computed(() => {
  if (subSize.value === 'sm') return '16px';
  if (subSize.value === 'lg') return '30px';
  return '22px';
});

const activeSubUrl = computed(() => {
  if (!selectedSubPath.value || !props.mediaKind || !props.mediaId) return '';
  const base =
    props.mediaKind === 'movie'
      ? `/api/v1/movies/${props.mediaId}/subtitle`
      : `/api/v1/photos/${props.mediaId}/subtitle`;
  const params = new URLSearchParams({
    path: selectedSubPath.value,
    offset_sec: subOffsetSec.value.toFixed(2),
  });
  return `${base}?${params.toString()}`;
});

const videoStyle = computed(() => {
  const transforms: string[] = [];
  if (rotationDeg.value !== 0) transforms.push(`rotate(${rotationDeg.value}deg)`);
  if (mirrorH.value) transforms.push('scaleX(-1)');
  return {
    objectFit: fitMode.value,
    transform: transforms.length ? transforms.join(' ') : undefined,
  };
});

async function loadSubtitles() {
  subtitles.value = [];
  selectedSubPath.value = '';
  lastSubPath.value = '';
  subOffsetSec.value = 0;
  if (!props.mediaKind || !props.mediaId) return;
  try {
    const res = await api.getSubtitles(props.mediaKind, props.mediaId, props.episodeIndex ?? 0);
    subtitles.value = res.items || [];
    if (subtitles.value.length > 0) {
      selectedSubPath.value = subtitles.value[0].path;
      lastSubPath.value = subtitles.value[0].path;
    }
  } catch {
    subtitles.value = [];
  }
}

function syncTrackMode() {
  const v = videoRef.value;
  if (!v) return;
  for (let i = 0; i < v.textTracks.length; i++) {
    v.textTracks[i].mode = selectedSubPath.value ? 'showing' : 'disabled';
  }
}

watch(
  () => [props.src, props.mediaKind, props.mediaId, props.episodeIndex],
  () => {
    currentTime.value = 0;
    duration.value = 0;
    loadSubtitles();
  },
  { immediate: true }
);

watch(playbackRate, (rate) => {
  if (videoRef.value) videoRef.value.playbackRate = rate;
});

watch(selectedSubPath, (val) => {
  if (val) lastSubPath.value = val;
});

watch(activeSubUrl, async () => {
  await nextTick();
  setTimeout(syncTrackMode, 120);
});

function onLoadedMetadata() {
  const v = videoRef.value;
  if (!v) return;
  duration.value = Number.isFinite(v.duration) ? v.duration : 0;
  v.playbackRate = playbackRate.value;
  v.volume = volume.value;
  v.muted = muted.value;
  v.loop = loopEnabled.value;
  if (props.initialTime && props.initialTime > 3 && duration.value > props.initialTime + 4) {
    v.currentTime = props.initialTime;
  }
  syncTrackMode();
}

function onTimeUpdate() {
  const v = videoRef.value;
  if (!v) return;
  currentTime.value = v.currentTime || 0;
  if (Number.isFinite(v.duration) && v.duration > 0) {
    duration.value = v.duration;
  }
  emit('timeupdate', currentTime.value, duration.value);
}

function onPause() {
  isPlaying.value = false;
  const v = videoRef.value;
  if (v) emit('pause', v.currentTime || 0, Number.isFinite(v.duration) ? v.duration : 0);
}

function onEnded() {
  isPlaying.value = false;
  const v = videoRef.value;
  emit('ended', v && Number.isFinite(v.duration) ? v.duration : duration.value);
}

function togglePlay() {
  const v = videoRef.value;
  if (!v) return;
  if (v.paused) {
    v.play().catch(() => {});
    flashOsd('▶ 播放');
  } else {
    v.pause();
    flashOsd('⏸ 暂停');
  }
}

function seekRelative(delta: number) {
  const v = videoRef.value;
  if (!v) return;
  const maxD = Number.isFinite(v.duration) ? v.duration : 0;
  const next = Math.max(0, Math.min(maxD || v.currentTime + delta, v.currentTime + delta));
  v.currentTime = next;
  currentTime.value = next;
  flashOsd(`${delta >= 0 ? '⏩ +' : '⏪ '}${delta}s (${formatSec(next)})`);
}

function onSeekInput(ev: Event) {
  const v = videoRef.value;
  const input = ev.target as HTMLInputElement;
  if (!v) return;
  const val = Number(input.value);
  v.currentTime = val;
  currentTime.value = val;
}

function setVolumeVal(val: number) {
  const clamped = Math.max(0, Math.min(1, Math.round(val * 100) / 100));
  volume.value = clamped;
  muted.value = clamped === 0;
  if (videoRef.value) {
    videoRef.value.volume = clamped;
    videoRef.value.muted = muted.value;
  }
  flashOsd(muted.value ? '🔇 静音' : `🔊 音量 ${Math.round(clamped * 100)}%`);
}

function toggleMute() {
  const v = videoRef.value;
  muted.value = !muted.value;
  if (!muted.value && volume.value === 0) {
    volume.value = 0.5;
  }
  if (v) {
    v.volume = volume.value;
    v.muted = muted.value;
  }
  flashOsd(muted.value ? '🔇 静音' : `🔊 音量 ${Math.round(volume.value * 100)}%`);
}

function onVolumeChange(ev: Event) {
  const input = ev.target as HTMLInputElement;
  setVolumeVal(Number(input.value));
}

function cycleFit() {
  const order: ('contain' | 'cover' | 'fill')[] = ['contain', 'cover', 'fill'];
  const idx = order.indexOf(fitMode.value);
  fitMode.value = order[(idx + 1) % order.length];
  flashOsd(`📐 ${fitMode.value === 'contain' ? '适应画面' : fitMode.value === 'cover' ? '铺满裁剪' : '拉伸填充'}`);
}

function rotateStep() {
  rotationDeg.value = (rotationDeg.value + 90) % 360;
  flashOsd(`↻ 旋转 ${rotationDeg.value}°`);
}

function adjustSubOffset(delta: number) {
  subOffsetSec.value = Math.round((subOffsetSec.value + delta) * 10) / 10;
  flashOsd(`💬 字幕偏移 ${subOffsetSec.value >= 0 ? '+' : ''}${subOffsetSec.value}s`);
}

function toggleSubtitles() {
  if (!subtitles.value.length) {
    flashOsd('💬 当前无外挂字幕');
    return;
  }
  if (selectedSubPath.value) {
    lastSubPath.value = selectedSubPath.value;
    selectedSubPath.value = '';
    flashOsd('💬 字幕已关闭');
  } else {
    selectedSubPath.value = lastSubPath.value || subtitles.value[0].path;
    flashOsd('💬 字幕已开启');
  }
}

function cycleSubSize() {
  const order: ('sm' | 'md' | 'lg')[] = ['sm', 'md', 'lg'];
  subSize.value = order[(order.indexOf(subSize.value) + 1) % order.length];
  flashOsd(`💬 字号: ${subSize.value === 'sm' ? '小' : subSize.value === 'lg' ? '大' : '中'}`);
}

async function togglePip() {
  const v = videoRef.value as any;
  if (!v || !document.pictureInPictureEnabled) {
    showToast('当前浏览器不支持画中画', 'warn');
    return;
  }
  try {
    if (document.pictureInPictureElement) {
      await document.exitPictureInPicture();
    } else {
      await v.requestPictureInPicture();
    }
  } catch (err: any) {
    showToast('画中画切换失败: ' + err.message, 'error');
  }
}

async function toggleFullscreen() {
  const el = wrapRef.value as any;
  const v = videoRef.value as any;
  if (!el) return;

  if (document.fullscreenElement || (document as any).webkitFullscreenElement) {
    try {
      if (document.exitFullscreen) await document.exitFullscreen();
      else if ((document as any).webkitExitFullscreen) (document as any).webkitExitFullscreen();
    } catch {}
    isWebFullscreen.value = false;
    return;
  }

  if (isWebFullscreen.value) {
    isWebFullscreen.value = false;
    return;
  }

  try {
    if (el.requestFullscreen) {
      await el.requestFullscreen();
      return;
    }
    if (el.webkitRequestFullscreen) {
      el.webkitRequestFullscreen();
      return;
    }
  } catch {}

  try {
    if (v?.requestFullscreen) {
      await v.requestFullscreen();
      return;
    }
    if (v?.webkitEnterFullscreen) {
      v.webkitEnterFullscreen();
      return;
    }
  } catch {}

  // Fallback: page-level immersive web fullscreen when OS/WebView denies native Fullscreen API
  isWebFullscreen.value = true;
  flashOsd('⛶ 网页全屏 (Esc 退出)');
}

function captureFrame() {
  const v = videoRef.value;
  if (!v || !v.videoWidth || !v.videoHeight) {
    showToast('视频画面尚未就绪', 'warn');
    return;
  }
  try {
    const canvas = document.createElement('canvas');
    canvas.width = v.videoWidth;
    canvas.height = v.videoHeight;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    ctx.drawImage(v, 0, 0, canvas.width, canvas.height);
    const a = document.createElement('a');
    a.href = canvas.toDataURL('image/png');
    a.download = `${(props.title || 'frame').replace(/[\\/:*?"<>|]/g, '_')}_${Math.floor(v.currentTime)}s.png`;
    a.click();
    flashOsd('📸 已截取当前帧 PNG');
    showToast('已截取当前帧 PNG', 'ok');
  } catch {
    showToast('当前视频跨域或格式限制无法截图', 'warn');
  }
}

function formatSec(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return '00:00';
  const s = Math.floor(sec);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  return `${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
}

function stepSpeed(dir: -1 | 1) {
  const idx = speedOptions.indexOf(playbackRate.value);
  const next = Math.max(0, Math.min(speedOptions.length - 1, idx + dir));
  playbackRate.value = speedOptions[next];
  flashOsd(`倍速 ${playbackRate.value}x`);
}

function handleFullscreenChange() {
  isFullscreen.value = Boolean(document.fullscreenElement || (document as any).webkitFullscreenElement);
}

function matchesShortcut(evKey: string, binding: string | undefined): boolean {
  if (!binding) return false;
  const normEv = evKey === ' ' ? 'space' : evKey.toLowerCase();
  const normBind = binding === ' ' ? 'space' : binding.toLowerCase();
  return normEv === normBind;
}

function onGlobalKeyDown(ev: KeyboardEvent) {
  const target = ev.target as HTMLElement | null;
  if (target) {
    const tag = target.tagName;
    if (tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (tag === 'INPUT' && (target as HTMLInputElement).type !== 'range') return;
  }

  if (ev.key === 'Escape' && isWebFullscreen.value) {
    ev.preventDefault();
    ev.stopImmediatePropagation();
    isWebFullscreen.value = false;
    return;
  }

  if (!appSettings.value.enable_video_shortcuts) return;

  const sc = appSettings.value.player_shortcuts || {};
  const step = Number(appSettings.value.video_seek_step_sec) || 5;
  const key = ev.key;
  let handled = true;

  if (matchesShortcut(key, sc.play_pause) || key === 'k' || key === 'K') {
    togglePlay();
  } else if (matchesShortcut(key, sc.seek_back) && !ev.altKey) {
    seekRelative(ev.shiftKey ? -Math.max(30, step * 3) : -step);
  } else if (matchesShortcut(key, sc.seek_fwd) && !ev.altKey) {
    seekRelative(ev.shiftKey ? Math.max(30, step * 3) : step);
  } else if (key === 'j' || key === 'J') {
    seekRelative(-10);
  } else if (key === 'l' || key === 'L') {
    seekRelative(10);
  } else if (matchesShortcut(key, sc.vol_up)) {
    setVolumeVal(volume.value + 0.1);
  } else if (matchesShortcut(key, sc.vol_down)) {
    setVolumeVal(volume.value - 0.1);
  } else if (matchesShortcut(key, sc.mute)) {
    toggleMute();
  } else if (matchesShortcut(key, sc.fullscreen)) {
    toggleFullscreen();
  } else if (matchesShortcut(key, sc.speed_down)) {
    stepSpeed(-1);
  } else if (matchesShortcut(key, sc.speed_up)) {
    stepSpeed(1);
  } else if (matchesShortcut(key, sc.toggle_sub)) {
    toggleSubtitles();
  } else if (matchesShortcut(key, sc.sub_earlier)) {
    if (selectedSubPath.value) adjustSubOffset(-0.5);
  } else if (matchesShortcut(key, sc.sub_later)) {
    if (selectedSubPath.value) adjustSubOffset(0.5);
  } else if (matchesShortcut(key, sc.rotate)) {
    rotateStep();
  } else if (matchesShortcut(key, sc.screenshot)) {
    captureFrame();
  } else {
    handled = false;
  }

  if (handled) {
    ev.preventDefault();
    ev.stopImmediatePropagation();
  }
}

onMounted(async () => {
  window.addEventListener('keydown', onGlobalKeyDown, { capture: true });
  document.addEventListener('fullscreenchange', handleFullscreenChange);
  document.addEventListener('webkitfullscreenchange', handleFullscreenChange);
  if (appSettings.value.video_default_fullscreen) {
    await nextTick();
    const el = wrapRef.value as any;
    try {
      if (el?.requestFullscreen) {
        await el.requestFullscreen();
        isWebFullscreen.value = false;
      }
    } catch {
      isWebFullscreen.value = true;
    }
  }
});

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKeyDown, { capture: true });
  document.removeEventListener('fullscreenchange', handleFullscreenChange);
  document.removeEventListener('webkitfullscreenchange', handleFullscreenChange);
  if (osdTimer !== null) clearTimeout(osdTimer);
  const v = videoRef.value;
  if (v && !v.paused) v.pause();
});
</script>

<template>
  <div
    ref="wrapRef"
    class="pvp-wrap"
    :class="{ 'web-fullscreen': isWebFullscreen }"
    tabindex="0"
    :style="{ '--cue-size': cueFontSize }"
  >
    <div class="pvp-stage" @click="togglePlay" @dblclick.stop="toggleFullscreen">
      <video
        ref="videoRef"
        :key="src"
        :src="src"
        :poster="poster || undefined"
        :autoplay="autoplay"
        :loop="loopEnabled"
        playsinline
        preload="metadata"
        class="pvp-video"
        :style="videoStyle"
        @loadedmetadata="onLoadedMetadata"
        @play="isPlaying = true"
        @pause="onPause"
        @ended="onEnded"
        @timeupdate="onTimeUpdate"
      >
        <track
          v-if="activeSubUrl"
          :key="activeSubUrl"
          kind="subtitles"
          :src="activeSubUrl"
          label="外挂字幕"
          srclang="zh"
          default
          @load="syncTrackMode"
        />
      </video>

      <div v-if="osdMsg" class="pvp-osd">{{ osdMsg }}</div>
    </div>

    <div class="pvp-controls" @click.stop @mousedown.stop>
      <!-- Shortcut Help Strip -->
      <div v-if="showShortcuts" class="pvp-shortcuts">
        <span v-if="!appSettings.enable_video_shortcuts" style="color: #fbbf24;">⚠️ 当前已在系统设置中关闭播放器快捷键</span>
        <template v-else>
          <span><b>{{ appSettings.player_shortcuts.play_pause }} / K</b> 播放暂停</span>
          <span><b>{{ appSettings.player_shortcuts.seek_back }} / {{ appSettings.player_shortcuts.seek_fwd }}</b> ±{{ appSettings.video_seek_step_sec }}秒</span>
          <span><b>J / L</b> ±10秒</span>
          <span><b>{{ appSettings.player_shortcuts.vol_up }} / {{ appSettings.player_shortcuts.vol_down }}</b> 音量±10%</span>
          <span><b>{{ appSettings.player_shortcuts.mute }}</b> 静音</span>
          <span><b>{{ appSettings.player_shortcuts.fullscreen }}</b> 全屏</span>
          <span><b>{{ appSettings.player_shortcuts.speed_down }} / {{ appSettings.player_shortcuts.speed_up }}</b> 倍速</span>
          <span><b>{{ appSettings.player_shortcuts.toggle_sub }}</b> 开关字幕</span>
          <span><b>{{ appSettings.player_shortcuts.sub_earlier }} / {{ appSettings.player_shortcuts.sub_later }}</b> 字幕±0.5s</span>
          <span><b>{{ appSettings.player_shortcuts.rotate }}</b> 旋转</span>
          <span><b>{{ appSettings.player_shortcuts.screenshot }}</b> 截图</span>
        </template>
      </div>

      <!-- Progress bar -->
      <div class="pvp-progress-row">
        <span class="pvp-time">{{ formatSec(currentTime) }}</span>
        <input
          type="range"
          min="0"
          :max="duration || 100"
          step="0.2"
          :value="currentTime"
          class="pvp-seek"
          @input="onSeekInput"
        />
        <span class="pvp-time">{{ formatSec(duration) }}</span>
      </div>

      <!-- Toolbar buttons -->
      <div class="pvp-bar">
        <div class="pvp-group">
          <button class="pvp-btn" :title="isPlaying ? '暂停 (Space / K)' : '播放 (Space / K)'" @click="togglePlay">
            {{ isPlaying ? '⏸' : '▶' }}
          </button>
          <button class="pvp-btn" title="快退 10 秒 (J)" @click="seekRelative(-10)">-10s</button>
          <button class="pvp-btn" title="快进 10 秒 (L)" @click="seekRelative(10)">+10s</button>

          <div class="pvp-vol-box">
            <button class="pvp-btn" :title="muted ? '取消静音 (M)' : '静音 (M)'" @click="toggleMute">
              {{ muted || volume === 0 ? '🔇' : '🔊' }}
            </button>
            <input
              type="range"
              min="0"
              max="1"
              step="0.01"
              :value="muted ? 0 : volume"
              class="pvp-vol"
              title="调节音量 (↑ / ↓)"
              @input="onVolumeChange"
            />
            <span class="pvp-vol-pct">{{ muted ? 0 : Math.round(volume * 100) }}%</span>
          </div>
        </div>

        <div class="pvp-group">
          <label class="pvp-inline" title="播放倍速 ([ / ])">
            <span>倍速</span>
            <select v-model.number="playbackRate" class="pvp-select">
              <option v-for="spd in speedOptions" :key="spd" :value="spd">{{ spd }}x</option>
            </select>
          </label>

          <template v-if="mediaKind && mediaId">
            <label class="pvp-inline" title="外挂字幕 (.srt/.vtt/.ass，快捷键 C 开关)">
              <span>💬</span>
              <select v-model="selectedSubPath" class="pvp-select" style="max-width: 145px;">
                <option value="">{{ subtitles.length ? '关闭字幕' : '无外挂字幕' }}</option>
                <option v-for="s in subtitles" :key="s.path" :value="s.path">{{ s.label || s.name }}</option>
              </select>
            </label>

            <template v-if="selectedSubPath">
              <button class="pvp-btn" title="字幕提前 0.5 秒 (,)" @click="adjustSubOffset(-0.5)">-0.5s</button>
              <button class="pvp-btn" title="点击重置字幕时间偏移" @click="subOffsetSec = 0">
                {{ subOffsetSec >= 0 ? `+${subOffsetSec}` : subOffsetSec }}s
              </button>
              <button class="pvp-btn" title="字幕延后 0.5 秒 (.)" @click="adjustSubOffset(0.5)">+0.5s</button>
              <button class="pvp-btn" title="切换字幕字号 (小/中/大)" @click="cycleSubSize">
                字:{{ subSize === 'sm' ? '小' : subSize === 'lg' ? '大' : '中' }}
              </button>
            </template>
          </template>

          <button class="pvp-btn" title="画面填充比例 (适应/铺满/拉伸)" @click="cycleFit">
            {{ fitMode === 'contain' ? '适应' : fitMode === 'cover' ? '铺满' : '拉伸' }}
          </button>
          <button class="pvp-btn" :title="`顺时针旋转 90° (快捷键 R，当前 ${rotationDeg}°)`" @click="rotateStep">
            ↻ {{ rotationDeg }}°
          </button>
          <button
            class="pvp-btn"
            :class="{ active: mirrorH }"
            title="水平镜像翻转"
            @click="mirrorH = !mirrorH"
          >
            🪞
          </button>
          <button
            class="pvp-btn"
            :class="{ active: loopEnabled }"
            title="循环播放"
            @click="loopEnabled = !loopEnabled"
          >
            🔁
          </button>
          <button class="pvp-btn" title="截取当前画面 PNG (S)" @click="captureFrame">📸</button>
          <button class="pvp-btn" title="画中画" @click="togglePip">🗔</button>
          <button
            class="pvp-btn"
            :class="{ active: showShortcuts }"
            title="查看播放快捷键"
            @click="showShortcuts = !showShortcuts"
          >
            ⌨️
          </button>
          <button
            class="pvp-btn"
            :class="{ active: isWebFullscreen && !isFullscreen }"
            title="网页铺满全屏 (不依赖系统全屏权限)"
            @click="isWebFullscreen = !isWebFullscreen"
          >
            🖵
          </button>
          <button class="pvp-btn" title="切换全屏 (F / 双击画面)" @click="toggleFullscreen">
            {{ isFullscreen || isWebFullscreen ? '🗗 退出全屏' : '⛶ 全屏' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.pvp-wrap {
  width: 100%;
  display: flex;
  flex-direction: column;
  background: #05080f;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid #1e293b;
  outline: none;
}

.pvp-wrap:fullscreen,
.pvp-wrap.web-fullscreen {
  position: fixed;
  inset: 0;
  z-index: 9999;
  width: 100vw;
  height: 100vh;
  max-height: none;
  border-radius: 0;
  border: none;
}

.pvp-stage {
  position: relative;
  width: 100%;
  min-height: 240px;
  max-height: 70vh;
  background: #000;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
  cursor: pointer;
}

.pvp-wrap:fullscreen .pvp-stage,
.pvp-wrap.web-fullscreen .pvp-stage {
  flex: 1;
  min-height: 0;
  max-height: none;
  height: 100%;
}

.pvp-video {
  width: 100%;
  max-height: 70vh;
  display: block;
  transition: transform 0.2s ease;
}

.pvp-wrap:fullscreen .pvp-video,
.pvp-wrap.web-fullscreen .pvp-video {
  width: 100%;
  height: 100%;
  max-height: 100%;
}

.pvp-osd {
  position: absolute;
  top: 18px;
  left: 50%;
  transform: translateX(-50%);
  background: rgba(9, 13, 20, 0.85);
  color: #f8fafc;
  border: 1px solid rgba(56, 189, 248, 0.45);
  border-radius: 999px;
  padding: 5px 14px;
  font-size: 13px;
  font-weight: 600;
  pointer-events: none;
  z-index: 8;
}

.pvp-wrap :deep(video::cue) {
  font-size: var(--cue-size, 22px);
  background: rgba(0, 0, 0, 0.72);
  color: #f8fafc;
  text-shadow: 0 1px 4px rgba(0, 0, 0, 0.95);
  line-height: 1.45;
}

.pvp-controls {
  background: linear-gradient(180deg, #0d1320 0%, #090d16 100%);
  padding: 8px 12px 10px;
  border-top: 1px solid #1e293b;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.pvp-shortcuts {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  padding: 6px 10px;
  border-radius: 6px;
  background: rgba(15, 23, 42, 0.85);
  border: 1px solid #26354d;
  font-size: 11px;
  color: #cbd5e1;
}

.pvp-shortcuts b {
  color: #7dd3fc;
  font-family: monospace;
}

.pvp-progress-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.pvp-time {
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: #94a3b8;
  min-width: 44px;
  text-align: center;
}

.pvp-seek {
  flex: 1;
  padding: 0;
  border: none;
  background: transparent;
  accent-color: #38bdf8;
  cursor: pointer;
  height: 16px;
}

.pvp-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.pvp-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}

.pvp-vol-box {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding-right: 4px;
}

.pvp-vol {
  width: 78px;
  padding: 0;
  border: none;
  background: transparent;
  accent-color: #38bdf8;
  cursor: pointer;
  height: 16px;
}

.pvp-vol-pct {
  font-size: 11px;
  color: #94a3b8;
  min-width: 32px;
  font-variant-numeric: tabular-nums;
}

.pvp-btn {
  background: #161f33;
  color: #e2e8f0;
  border: 1px solid #2a3750;
  border-radius: 6px;
  padding: 4px 8px;
  font-size: 11px;
  cursor: pointer;
  line-height: 1.2;
}

.pvp-btn:hover {
  border-color: #38bdf8;
  color: #fff;
}

.pvp-btn.active {
  background: rgba(56, 189, 248, 0.22);
  border-color: #38bdf8;
  color: #7dd3fc;
}

.pvp-inline {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11px;
  color: #94a3b8;
  background: #161f33;
  border: 1px solid #2a3750;
  border-radius: 6px;
  padding: 2px 6px;
}

.pvp-select {
  background: transparent;
  color: #f1f5f9;
  border: none;
  padding: 2px 4px;
  font-size: 11px;
  outline: none;
  cursor: pointer;
}

.pvp-select option {
  background: #0f172a;
  color: #f1f5f9;
}
</style>

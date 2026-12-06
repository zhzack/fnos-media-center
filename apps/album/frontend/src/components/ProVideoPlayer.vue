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
    fullscreenTargetId?: string;
    playlistOpen?: boolean;
  }>(),
  {
    episodeIndex: 0,
    initialTime: 0,
    autoplay: true,
    poster: '',
    title: '',
    fullscreenTargetId: '',
    playlistOpen: false,
  }
);

const emit = defineEmits<{
  (e: 'timeupdate', currentTime: number, duration: number): void;
  (e: 'pause', currentTime: number, duration: number): void;
  (e: 'ended', duration: number): void;
  (e: 'prev'): void;
  (e: 'next'): void;
  (e: 'toggle-playlist'): void;
}>();

const rootRef = ref<HTMLDivElement | null>(null);
const videoRef = ref<HTMLVideoElement | null>(null);
const trackRef = ref<HTMLTrackElement | null>(null);
const progressWrapRef = ref<HTMLDivElement | null>(null);
const contextMenuRef = ref<HTMLElement | null>(null);
const subtitleFileInput = ref<HTMLInputElement | null>(null);

const VOLUME_STORAGE_KEY = 'spatial_album_player_volume';
const MUTED_STORAGE_KEY = 'spatial_album_player_muted';
const SUB_SIZE_STORAGE_KEY = 'spatial_album_player_subtitle_size';
const SUB_OFFSET_STORAGE_KEY = 'spatial_album_player_subtitle_offset';
const AUTOHIDE_FS_STORAGE_KEY = 'spatial_album_player_always_show_fs';

function restoreVolume(): number {
  try {
    const raw = localStorage.getItem(VOLUME_STORAGE_KEY);
    if (raw === null) return 1;
    const val = Number(raw);
    return Number.isFinite(val) ? Math.max(0, Math.min(1, val)) : 1;
  } catch {
    return 1;
  }
}

function restoreMuted(): boolean {
  try {
    return localStorage.getItem(MUTED_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

function restoreSubSize(): 'sm' | 'md' | 'lg' {
  try {
    const raw = localStorage.getItem(SUB_SIZE_STORAGE_KEY);
    if (raw === 'sm' || raw === 'md' || raw === 'lg') return raw;
  } catch {}
  const configured = appSettings.value.video_subtitle_font_size;
  return configured === 'sm' || configured === 'md' || configured === 'lg' ? configured : 'md';
}

function restoreSubOffset(): number {
  try {
    const raw = localStorage.getItem(SUB_OFFSET_STORAGE_KEY);
    if (raw === null) return 0;
    const val = Number(raw);
    return Number.isFinite(val) ? Math.max(-30, Math.min(30, val)) : 0;
  } catch {
    return 0;
  }
}

function restoreAutoHideFs(): boolean {
  try {
    return localStorage.getItem(AUTOHIDE_FS_STORAGE_KEY) !== '1';
  } catch {
    return true;
  }
}

const isPlaying = ref(false);
const isBuffering = ref(false);
const currentTime = ref(0);
const duration = ref(0);
const bufferedEnd = ref(0);
const volume = ref(restoreVolume());
const muted = ref(restoreMuted());
const loopEnabled = ref(false);
const autoHideFullscreenControls = ref(restoreAutoHideFs());
const playbackRate = ref(appSettings.value.video_default_speed || 1.0);
const rotationDeg = ref(0);
const mirrorH = ref(false);
const aspectMode = ref<'default' | '16:9' | '4:3' | 'stretch'>('default');
const notice = ref('');

const isNativeFullscreen = ref(false);
const isWebFullscreen = ref(false);
const isAnyFullscreen = computed(() => isNativeFullscreen.value || isWebFullscreen.value);

const controlsAwake = ref(true);
const controlsHovered = ref(false);
const isSeeking = ref(false);
const scrubRatio = ref(0);
const hoverRatio = ref<number | null>(null);

const subtitles = ref<SubtitleTrack[]>([]);
const uploadedSubtitles = ref<(SubtitleTrack & { rawVtt: string })[]>([]);
const selectedSubPath = ref('');
const lastSubPath = ref('');
const subSize = ref<'sm' | 'md' | 'lg'>(restoreSubSize());
const subtitleOffset = ref(restoreSubOffset());
const activeCues = ref<string[]>([]);

const settingsOpen = ref(false);
const settingsTab = ref<'stream' | 'audio' | 'subtitle' | 'channel' | 'hdr' | 'image' | 'more'>('subtitle');
const subtitleAdjustOpen = ref(false);
const subtitleSearchOpen = ref(false);
const subtitleAddOpen = ref(false);
const subtitleQuery = ref('');
const speedPopoverOpen = ref(false);
const contextMenu = ref({ visible: false, x: 0, y: 0 });
const audioTracks = ref<{ index: number; label: string; enabled: boolean }[]>([]);
const videoInfo = ref({ width: 0, height: 0 });

const speedOptions = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0];
const subSizeOptions = ['sm', 'md', 'lg'] as const;
const aspectOptions = ['default', '16:9', '4:3', 'stretch'] as const;
const settingsTabs = [
  { id: 'stream', label: '码流' },
  { id: 'audio', label: '音轨' },
  { id: 'subtitle', label: '字幕' },
  { id: 'channel', label: '声道' },
  { id: 'hdr', label: 'HDR/杜比' },
  { id: 'image', label: '图像' },
  { id: 'more', label: '更多' },
] as const;

let noticeTimer: number | null = null;
let controlsTimer: number | null = null;
let clickTimer: number | null = null;
let didInitialSeek = false;

const CONTROLS_HOLD_MS = 3000;

const subSizeLabel = computed(() => {
  if (subSize.value === 'sm') return '小';
  if (subSize.value === 'lg') return '大';
  return '中';
});

const subFontPx = computed(() => {
  if (subSize.value === 'sm') return '15px';
  if (subSize.value === 'lg') return '29px';
  return '21px';
});

const allSubtitles = computed<SubtitleTrack[]>(() => [...subtitles.value, ...uploadedSubtitles.value]);
const filteredSubtitles = computed(() => {
  const q = subtitleQuery.value.trim().toLowerCase();
  if (!q) return allSubtitles.value;
  return allSubtitles.value.filter(
    (s) => subtitleLabel(s).toLowerCase().includes(q) || s.path.toLowerCase().includes(q)
  );
});
const currentTabLabel = computed(() => settingsTabs.find((t) => t.id === settingsTab.value)?.label || '设置');
const bufferHealthy = computed(() => (videoRef.value?.readyState || 0) >= 3);
const hdrTags = computed(() => {
  const title = props.title || '';
  const tags: string[] = [];
  if (/dolby\s*vision|\bdv\b/i.test(title)) tags.push('Dolby Vision');
  if (/hdr\s*10|hdr10|\bhdr\b/i.test(title)) tags.push('HDR');
  if (/atmos/i.test(title)) tags.push('Dolby Atmos');
  if (/truehd/i.test(title)) tags.push('TrueHD');
  if (/10[\s-]?bit/i.test(title)) tags.push('10-bit');
  return tags;
});

const controlsVisible = computed(() => {
  if (!isAnyFullscreen.value) return true;
  if (!autoHideFullscreenControls.value) return true;
  if (!isPlaying.value || isSeeking.value || controlsHovered.value || settingsOpen.value || contextMenu.value.visible) {
    return true;
  }
  return controlsAwake.value;
});

const useFloatingControlsInFullscreen = computed(
  () => isAnyFullscreen.value && autoHideFullscreenControls.value
);

const progressPct = computed(() => {
  if (isSeeking.value) return Math.max(0, Math.min(100, scrubRatio.value * 100));
  if (!duration.value || duration.value <= 0) return 0;
  return Math.max(0, Math.min(100, (currentTime.value / duration.value) * 100));
});

const bufferedPct = computed(() => {
  if (!duration.value || duration.value <= 0) return 0;
  return Math.max(0, Math.min(100, (bufferedEnd.value / duration.value) * 100));
});

const previewTimeText = computed(() => {
  const r = isSeeking.value ? scrubRatio.value : hoverRatio.value;
  if (r === null || !duration.value) return '';
  return formatSec(r * duration.value);
});

const previewLeftPct = computed(() => {
  const r = isSeeking.value ? scrubRatio.value : hoverRatio.value;
  if (r === null) return 0;
  return Math.max(3, Math.min(97, r * 100));
});

const videoStyle = computed(() => {
  const transforms: string[] = [];
  if (rotationDeg.value) transforms.push(`rotate(${rotationDeg.value}deg)`);
  if (mirrorH.value) transforms.push('scaleX(-1)');
  return {
    objectFit: (aspectMode.value === 'stretch' ? 'fill' : 'contain') as 'fill' | 'contain',
    aspectRatio: aspectMode.value === '16:9' ? '16 / 9' : aspectMode.value === '4:3' ? '4 / 3' : undefined,
    transform: transforms.length ? transforms.join(' ') : undefined,
  };
});

function subtitleLabel(s: SubtitleTrack): string {
  const raw = s.label || s.name || s.path.split('/').pop() || s.path;
  if (/chs|simplified|简体/i.test(raw) && /cht|traditional|繁体|eng|english/i.test(raw)) return '中文-CHS&ENG';
  if (/chs|simplified|简体/i.test(raw)) return '中文-CHS';
  if (/cht|traditional|繁体/i.test(raw)) return '中文-CHT';
  if (/eng|english/i.test(raw)) return '英语-ENG';
  return raw;
}

function flashOsd(msg: string) {
  notice.value = msg;
  if (noticeTimer !== null) clearTimeout(noticeTimer);
  noticeTimer = window.setTimeout(() => {
    notice.value = '';
    noticeTimer = null;
  }, 1800);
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

function holdControls(ms = CONTROLS_HOLD_MS) {
  controlsAwake.value = true;
  if (controlsTimer !== null) {
    clearTimeout(controlsTimer);
    controlsTimer = null;
  }
  if (!isAnyFullscreen.value || !autoHideFullscreenControls.value) return;
  controlsTimer = window.setTimeout(() => {
    controlsTimer = null;
    if (!isPlaying.value || isSeeking.value || controlsHovered.value || settingsOpen.value || contextMenu.value.visible) {
      return;
    }
    controlsAwake.value = false;
  }, ms);
}

function clearControlsTimer() {
  if (controlsTimer !== null) {
    clearTimeout(controlsTimer);
    controlsTimer = null;
  }
}

function parseVttTime(ts: string): number {
  const parts = ts.trim().split(':');
  if (parts.length === 3) {
    return Number(parts[0]) * 3600 + Number(parts[1]) * 60 + parseFloat(parts[2]);
  }
  if (parts.length === 2) {
    return Number(parts[0]) * 60 + parseFloat(parts[1]);
  }
  return 0;
}

function formatVttTime(sec: number): string {
  const clamped = Math.max(0, sec);
  const h = Math.floor(clamped / 3600);
  const m = Math.floor((clamped % 3600) / 60);
  const s = clamped % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}:${s.toFixed(3).padStart(6, '0')}`;
}

function shiftVttTimestamps(vtt: string, offsetSec: number): string {
  if (!offsetSec) return vtt;
  return vtt.replace(
    /(\d{1,2}:\d{2}(?::\d{2})?\.\d{3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?\.\d{3})/g,
    (_, start, end) => `${formatVttTime(parseVttTime(start) + offsetSec)} --> ${formatVttTime(parseVttTime(end) + offsetSec)}`
  );
}

const activeSubUrl = computed(() => {
  const path = selectedSubPath.value;
  if (!path) return '';
  const uploaded = uploadedSubtitles.value.find((u) => u.path === path);
  if (uploaded) {
    if (!subtitleOffset.value) return uploaded.path;
    const shifted = shiftVttTimestamps(uploaded.rawVtt, subtitleOffset.value);
    return URL.createObjectURL(new Blob([shifted], { type: 'text/vtt' }));
  }
  if (!props.mediaKind || !props.mediaId) return '';
  const base =
    props.mediaKind === 'movie'
      ? `/api/v1/movies/${props.mediaId}/subtitle`
      : `/api/v1/photos/${props.mediaId}/subtitle`;
  const params = new URLSearchParams({ path, offset_sec: String(subtitleOffset.value) });
  return `${base}?${params.toString()}`;
});

let lastDynamicBlobUrl = '';
watch(activeSubUrl, (nextUrl, prevUrl) => {
  if (prevUrl && prevUrl === lastDynamicBlobUrl && prevUrl !== nextUrl) {
    URL.revokeObjectURL(prevUrl);
    lastDynamicBlobUrl = '';
  }
  if (nextUrl && /^blob:/i.test(nextUrl) && !uploadedSubtitles.value.some((u) => u.path === nextUrl)) {
    lastDynamicBlobUrl = nextUrl;
  }
  activeCues.value = [];
  void nextTick().then(() => syncTextTrack());
});

function readActiveCues() {
  const v = videoRef.value;
  if (!v || !selectedSubPath.value) {
    activeCues.value = [];
    return;
  }
  const texts: string[] = [];
  for (let i = 0; i < v.textTracks.length; i++) {
    const track = v.textTracks[i];
    if (track.mode !== 'hidden') track.mode = 'hidden';
    const cues = track.activeCues;
    if (!cues) continue;
    for (let j = 0; j < cues.length; j++) {
      const cue = cues[j] as VTTCue;
      if (cue?.text) {
        texts.push(cue.text.replace(/<[^>]+>/g, '').trim());
      }
    }
  }
  activeCues.value = texts.filter(Boolean);
}

function syncTextTrack() {
  const v = videoRef.value;
  if (!v) return;
  for (let i = 0; i < v.textTracks.length; i++) {
    const t = v.textTracks[i];
    t.oncuechange = () => readActiveCues();
    t.mode = selectedSubPath.value ? 'hidden' : 'disabled';
  }
  readActiveCues();
}

function srtToVtt(text: string): string {
  const normalized = text.replace(/\r\n?/g, '\n').replace(/(\d{2}:\d{2}:\d{2}),(\d{3})/g, '$1.$2');
  return normalized.startsWith('WEBVTT') ? normalized : `WEBVTT\n\n${normalized}`;
}

function clearUploadedSubtitles() {
  uploadedSubtitles.value.forEach((s) => {
    if (/^blob:/i.test(s.path)) URL.revokeObjectURL(s.path);
  });
  uploadedSubtitles.value = [];
  if (lastDynamicBlobUrl) {
    URL.revokeObjectURL(lastDynamicBlobUrl);
    lastDynamicBlobUrl = '';
  }
}

async function addSubtitleFile(ev: Event) {
  const input = ev.target as HTMLInputElement;
  const file = input.files?.[0];
  if (!file) return;
  const ext = file.name.split('.').pop()?.toLowerCase() || '';
  if (ext !== 'vtt' && ext !== 'srt') {
    showToast('仅支持 .vtt / .srt 字幕文件', 'warn');
    input.value = '';
    return;
  }
  try {
    const text = await file.text();
    const rawVtt = ext === 'srt' ? srtToVtt(text) : text;
    const url = URL.createObjectURL(new Blob([rawVtt], { type: 'text/vtt' }));
    uploadedSubtitles.value.push({
      label: file.name.replace(/\.(vtt|srt)$/i, ''),
      name: file.name,
      path: url,
      ext: 'vtt',
      rawVtt,
    });
    selectedSubPath.value = url;
    lastSubPath.value = url;
    flashOsd(`＋ 已添加 ${file.name}`);
  } catch {
    showToast('读取字幕文件失败', 'error');
  }
  input.value = '';
}

async function loadSubtitles() {
  clearUploadedSubtitles();
  subtitles.value = [];
  selectedSubPath.value = '';
  lastSubPath.value = '';
  activeCues.value = [];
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

function refreshAudioTracks() {
  const video = videoRef.value as any;
  const list = video?.audioTracks || video?.webkitAudioTracks;
  if (!list || typeof list.length !== 'number') {
    audioTracks.value = [];
    return;
  }
  audioTracks.value = Array.from(list).map((track: any, index: number) => ({
    index,
    label: track.label || track.language || `音轨 ${index + 1}`,
    enabled: Boolean(track.enabled),
  }));
}

function selectAudioTrack(index: number) {
  const video = videoRef.value as any;
  const list = video?.audioTracks || video?.webkitAudioTracks;
  if (!list) return;
  Array.from(list).forEach((track: any, i: number) => {
    track.enabled = i === index;
  });
  audioTracks.value = audioTracks.value.map((t) => ({ ...t, enabled: t.index === index }));
  flashOsd(`🔊 已切换音轨 ${index + 1}`);
}

function refreshVideoInfo() {
  const v = videoRef.value;
  videoInfo.value = {
    width: v?.videoWidth || 0,
    height: v?.videoHeight || 0,
  };
}

function updateBuffered() {
  const v = videoRef.value;
  if (!v || !v.buffered || !v.buffered.length) {
    bufferedEnd.value = 0;
    return;
  }
  const cur = v.currentTime || 0;
  for (let i = 0; i < v.buffered.length; i++) {
    if (cur >= v.buffered.start(i) && cur <= v.buffered.end(i)) {
      bufferedEnd.value = v.buffered.end(i);
      return;
    }
  }
  bufferedEnd.value = v.buffered.end(v.buffered.length - 1);
}

function onLoadedMetadata() {
  const v = videoRef.value;
  if (!v) return;
  duration.value = Number.isFinite(v.duration) ? v.duration : 0;
  v.volume = volume.value;
  v.muted = muted.value;
  v.playbackRate = playbackRate.value;
  v.loop = loopEnabled.value;
  if (!didInitialSeek && props.initialTime > 3 && duration.value > props.initialTime + 4) {
    didInitialSeek = true;
    v.currentTime = props.initialTime;
    currentTime.value = props.initialTime;
  }
  refreshVideoInfo();
  refreshAudioTracks();
  updateBuffered();
  syncTextTrack();
}

function onTimeUpdate() {
  const v = videoRef.value;
  if (!v) return;
  if (!isSeeking.value) {
    currentTime.value = v.currentTime || 0;
  }
  if (Number.isFinite(v.duration) && v.duration > 0) {
    duration.value = v.duration;
  }
  updateBuffered();
  emit('timeupdate', currentTime.value, duration.value);
}

function onPlay() {
  isPlaying.value = true;
  isBuffering.value = false;
  holdControls();
}

function onPause() {
  isPlaying.value = false;
  isBuffering.value = false;
  controlsAwake.value = true;
  clearControlsTimer();
  const v = videoRef.value;
  emit('pause', v?.currentTime || 0, v && Number.isFinite(v.duration) ? v.duration : duration.value);
}

function onEnded() {
  isPlaying.value = false;
  isBuffering.value = false;
  controlsAwake.value = true;
  clearControlsTimer();
  const v = videoRef.value;
  emit('ended', v && Number.isFinite(v.duration) ? v.duration : duration.value);
}

function onVolumeChangeEvent() {
  const v = videoRef.value;
  if (!v) return;
  volume.value = v.volume;
  muted.value = v.muted;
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

function onStageClick() {
  closeContextMenu();
  speedPopoverOpen.value = false;
  if (clickTimer !== null) clearTimeout(clickTimer);
  clickTimer = window.setTimeout(() => {
    clickTimer = null;
    togglePlay();
  }, 180);
}

function onStageDblClick() {
  if (clickTimer !== null) {
    clearTimeout(clickTimer);
    clickTimer = null;
  }
  void toggleFullscreen();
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

function ratioFromClientX(clientX: number): number {
  const el = progressWrapRef.value;
  if (!el) return 0;
  const rect = el.getBoundingClientRect();
  if (rect.width <= 0) return 0;
  return Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
}

function onProgressPointerDown(ev: PointerEvent) {
  if (ev.button !== 0) return;
  ev.preventDefault();
  ev.stopPropagation();
  const el = progressWrapRef.value;
  if (!el) return;
  try {
    el.setPointerCapture(ev.pointerId);
  } catch {}
  isSeeking.value = true;
  scrubRatio.value = ratioFromClientX(ev.clientX);
  holdControls(10 * 60 * 1000);
}

function onProgressPointerMove(ev: PointerEvent) {
  const r = ratioFromClientX(ev.clientX);
  hoverRatio.value = r;
  if (isSeeking.value) {
    scrubRatio.value = r;
  }
}

function finishSeek(commit: boolean) {
  if (!isSeeking.value) return;
  const r = scrubRatio.value;
  isSeeking.value = false;
  const v = videoRef.value;
  if (commit && v && duration.value > 0) {
    const target = r * duration.value;
    v.currentTime = target;
    currentTime.value = target;
  }
  holdControls();
}

function onProgressPointerUp(ev: PointerEvent) {
  if (!isSeeking.value) return;
  scrubRatio.value = ratioFromClientX(ev.clientX);
  try {
    progressWrapRef.value?.releasePointerCapture(ev.pointerId);
  } catch {}
  finishSeek(true);
}

function onProgressPointerLeave() {
  if (!isSeeking.value) hoverRatio.value = null;
}

function setVolumeVal(val: number) {
  const clamped = Math.max(0, Math.min(1, Math.round(val * 100) / 100));
  volume.value = clamped;
  muted.value = clamped === 0;
  const v = videoRef.value;
  if (v) {
    v.volume = clamped;
    v.muted = muted.value;
  }
  flashOsd(muted.value ? '🔇 静音' : `🔊 音量 ${Math.round(clamped * 100)}%`);
}

function onVolumeInput(ev: Event) {
  setVolumeVal(Number((ev.target as HTMLInputElement).value) / 100);
}

function toggleMute() {
  const v = videoRef.value;
  const next = !muted.value;
  if (!next && volume.value === 0) volume.value = 0.5;
  muted.value = next;
  if (v) {
    v.volume = volume.value;
    v.muted = next;
  }
  flashOsd(next ? '🔇 静音' : `🔊 音量 ${Math.round(volume.value * 100)}%`);
}

function rotateStep() {
  rotationDeg.value = (rotationDeg.value + 90) % 360;
  flashOsd(`↻ 旋转 ${rotationDeg.value}°`);
}

function toggleMirror() {
  mirrorH.value = !mirrorH.value;
  flashOsd(mirrorH.value ? '🪞 镜像已开启' : '🪞 镜像已关闭');
}

function toggleLoop() {
  loopEnabled.value = !loopEnabled.value;
  if (videoRef.value) videoRef.value.loop = loopEnabled.value;
  flashOsd(loopEnabled.value ? '🔁 单文件循环已开启' : '🔁 单文件循环已关闭');
}

function cycleSubSize() {
  const order: ('sm' | 'md' | 'lg')[] = ['sm', 'md', 'lg'];
  subSize.value = order[(order.indexOf(subSize.value) + 1) % order.length];
  flashOsd(`💬 字幕字号：${subSizeLabel.value}`);
}

function adjustSubOffset(delta: number) {
  const next = Math.max(-30, Math.min(30, Math.round((subtitleOffset.value + delta) * 10) / 10));
  subtitleOffset.value = next;
  flashOsd(`💬 字幕偏移 ${next >= 0 ? '+' : ''}${next}s`);
}

function toggleSubtitles() {
  if (!allSubtitles.value.length) {
    flashOsd('💬 当前无外挂字幕');
    return;
  }
  selectedSubPath.value = selectedSubPath.value ? '' : lastSubPath.value || allSubtitles.value[0].path;
  flashOsd(selectedSubPath.value ? '💬 字幕已开启' : '💬 字幕已关闭');
}

function stepSpeed(dir: -1 | 1) {
  const idx = speedOptions.indexOf(playbackRate.value);
  const baseIdx = idx === -1 ? speedOptions.indexOf(1.0) : idx;
  const next = Math.max(0, Math.min(speedOptions.length - 1, baseIdx + dir));
  playbackRate.value = speedOptions[next];
  flashOsd(`倍速 ${playbackRate.value}x`);
}

function getFullscreenTarget(): HTMLElement | null {
  if (props.fullscreenTargetId) {
    const target = document.getElementById(props.fullscreenTargetId);
    if (target) return target;
  }
  return rootRef.value;
}

function syncWebFullscreenClass(active: boolean) {
  const target = getFullscreenTarget();
  if (target) target.classList.toggle('pvp-web-fullscreen', active);
}

async function toggleFullscreen() {
  const target = getFullscreenTarget() as any;
  const v = videoRef.value as any;
  if (!target) return;

  if (document.fullscreenElement || (document as any).webkitFullscreenElement) {
    try {
      if (document.exitFullscreen) await document.exitFullscreen();
      else if ((document as any).webkitExitFullscreen) (document as any).webkitExitFullscreen();
    } catch {}
    isWebFullscreen.value = false;
    syncWebFullscreenClass(false);
    return;
  }

  if (isWebFullscreen.value) {
    isWebFullscreen.value = false;
    syncWebFullscreenClass(false);
    return;
  }

  try {
    if (target.requestFullscreen) {
      await target.requestFullscreen();
      return;
    }
    if (target.webkitRequestFullscreen) {
      target.webkitRequestFullscreen();
      return;
    }
  } catch {}

  try {
    if (v?.webkitEnterFullscreen) {
      v.webkitEnterFullscreen();
      return;
    }
  } catch {}

  isWebFullscreen.value = true;
  syncWebFullscreenClass(true);
  holdControls();
  flashOsd('⛶ 网页全屏 (Esc 退出)');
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
    const link = document.createElement('a');
    link.href = canvas.toDataURL('image/png');
    link.download = `${(props.title || 'frame').replace(/[\\/:*?"<>|]/g, '_')}_${Math.floor(v.currentTime)}s.png`;
    link.click();
    flashOsd('📸 已截取当前帧 PNG');
  } catch {
    showToast('当前视频无法截图', 'warn');
  }
}

function toggleAutoHideFullscreenControls() {
  autoHideFullscreenControls.value = !autoHideFullscreenControls.value;
  try {
    localStorage.setItem(AUTOHIDE_FS_STORAGE_KEY, autoHideFullscreenControls.value ? '0' : '1');
  } catch {}
  holdControls();
  flashOsd(autoHideFullscreenControls.value ? '全屏底栏：静止自动隐藏' : '全屏底栏：常显');
}

function updateFullscreenState() {
  const fullEl = document.fullscreenElement || (document as any).webkitFullscreenElement;
  const target = getFullscreenTarget();
  const root = rootRef.value;
  isNativeFullscreen.value = Boolean(
    fullEl && ((target && (fullEl === target || fullEl.contains(target))) || (root && (fullEl === root || fullEl.contains(root))))
  );
  if (isNativeFullscreen.value && isWebFullscreen.value) {
    isWebFullscreen.value = false;
    syncWebFullscreenClass(false);
  }
  if (isAnyFullscreen.value) holdControls();
}

function onPointerActivity() {
  holdControls();
}

function openContextMenu(ev: MouseEvent) {
  const rect = rootRef.value?.getBoundingClientRect();
  const x = Math.max(4, Math.min(ev.clientX - (rect?.left || 0), (rect?.width || 300) - 208));
  const y = Math.max(4, Math.min(ev.clientY - (rect?.top || 0), (rect?.height || 240) - 360));
  contextMenu.value = { visible: true, x, y };
  holdControls(10 * 60 * 1000);
}

function closeContextMenu() {
  contextMenu.value.visible = false;
}

function ctxEmit(event: 'prev' | 'next' | 'toggle-playlist') {
  (emit as any)(event);
  closeContextMenu();
}

function ctxOpenSettings() {
  settingsOpen.value = true;
  closeContextMenu();
}

function ctxCall(fn: () => void) {
  fn();
  closeContextMenu();
}

function showShortcutHelp() {
  const sc = appSettings.value.player_shortcuts || {};
  const text = `快捷键：${sc.play_pause || 'Space'} 播放/暂停 · ${sc.seek_back || '←'}/${sc.seek_fwd || '→'} 快退/进 · J/L ±10s · ${sc.mute || 'M'} 静音 · ${sc.fullscreen || 'F'} 全屏 · ${sc.toggle_sub || 'C'} 字幕 · T 字号 · ,/. 字幕偏移 · R 旋转 · S 截图 · PageUp/PageDown 上/下一个`;
  flashOsd(text);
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

  if (ev.key === 'Escape') {
    closeContextMenu();
    speedPopoverOpen.value = false;
    settingsOpen.value = false;
    if (isWebFullscreen.value) {
      ev.preventDefault();
      ev.stopImmediatePropagation();
      isWebFullscreen.value = false;
      syncWebFullscreenClass(false);
      return;
    }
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
    void toggleFullscreen();
  } else if (matchesShortcut(key, sc.speed_down)) {
    stepSpeed(-1);
  } else if (matchesShortcut(key, sc.speed_up)) {
    stepSpeed(1);
  } else if (matchesShortcut(key, sc.toggle_sub)) {
    toggleSubtitles();
  } else if (matchesShortcut(key, sc.sub_earlier) || key === ',' || key === '，') {
    adjustSubOffset(-0.5);
  } else if (matchesShortcut(key, sc.sub_later) || key === '.' || key === '。') {
    adjustSubOffset(0.5);
  } else if (key === 't' || key === 'T') {
    cycleSubSize();
  } else if (matchesShortcut(key, sc.rotate) || key === 'r' || key === 'R') {
    rotateStep();
  } else if (matchesShortcut(key, sc.screenshot) || key === 's' || key === 'S') {
    captureFrame();
  } else {
    handled = false;
  }

  if (handled) {
    ev.preventDefault();
    ev.stopImmediatePropagation();
  }
}

function onDocumentMouseDown(ev: MouseEvent) {
  if (contextMenu.value.visible && !contextMenuRef.value?.contains(ev.target as Node)) {
    closeContextMenu();
  }
}

watch(
  () => [props.src, props.mediaKind, props.mediaId, props.episodeIndex],
  () => {
    didInitialSeek = false;
    isPlaying.value = false;
    isBuffering.value = false;
    currentTime.value = 0;
    duration.value = 0;
    bufferedEnd.value = 0;
    void loadSubtitles();
  },
  { immediate: true }
);

watch(volume, (val) => {
  try {
    localStorage.setItem(VOLUME_STORAGE_KEY, String(val));
  } catch {}
});
watch(muted, (val) => {
  try {
    localStorage.setItem(MUTED_STORAGE_KEY, val ? '1' : '0');
  } catch {}
});
watch(playbackRate, (rate) => {
  if (videoRef.value) videoRef.value.playbackRate = rate;
});
watch(subSize, (val) => {
  try {
    localStorage.setItem(SUB_SIZE_STORAGE_KEY, val);
  } catch {}
});
watch(subtitleOffset, (val) => {
  try {
    localStorage.setItem(SUB_OFFSET_STORAGE_KEY, String(val));
  } catch {}
});
watch(selectedSubPath, (path) => {
  if (path) lastSubPath.value = path;
  void nextTick().then(() => syncTextTrack());
});
watch([settingsOpen, () => contextMenu.value.visible], ([open, menuOpen]) => {
  if (!open && !menuOpen) holdControls();
});
watch(controlsVisible, (vis) => {
  if (!vis) controlsHovered.value = false;
});

onMounted(async () => {
  await nextTick();
  window.addEventListener('keydown', onGlobalKeyDown, { capture: true });
  document.addEventListener('mousedown', onDocumentMouseDown, true);
  document.addEventListener('fullscreenchange', updateFullscreenState);
  document.addEventListener('webkitfullscreenchange', updateFullscreenState);
  updateFullscreenState();

  if (appSettings.value.video_default_fullscreen && !isAnyFullscreen.value) {
    await toggleFullscreen();
  }
});

onBeforeUnmount(() => {
  window.removeEventListener('keydown', onGlobalKeyDown, { capture: true });
  document.removeEventListener('mousedown', onDocumentMouseDown, true);
  document.removeEventListener('fullscreenchange', updateFullscreenState);
  document.removeEventListener('webkitfullscreenchange', updateFullscreenState);
  syncWebFullscreenClass(false);
  clearControlsTimer();
  if (clickTimer !== null) clearTimeout(clickTimer);
  if (noticeTimer !== null) clearTimeout(noticeTimer);
  clearUploadedSubtitles();
  const v = videoRef.value;
  if (v && !v.paused) {
    try {
      v.pause();
    } catch {}
  }
});

defineExpose({
  pokeControls(sticky = false) {
    holdControls(sticky ? 10 * 60 * 1000 : CONTROLS_HOLD_MS);
  },
  seekTo(sec: number) {
    const v = videoRef.value;
    if (!v) return;
    const maxD = Number.isFinite(v.duration) ? v.duration : sec;
    const next = Math.max(0, Math.min(sec, maxD));
    v.currentTime = next;
    currentTime.value = next;
  },
  play() {
    void videoRef.value?.play().catch(() => {});
  },
  pause() {
    videoRef.value?.pause();
  },
});
</script>

<template>
  <div
    ref="rootRef"
    class="pvp-root"
    :class="{
      'pvp-fullscreen': isAnyFullscreen,
      'pvp-web-fullscreen': isWebFullscreen && !fullscreenTargetId,
      'pvp-floating-fs': useFloatingControlsInFullscreen,
    }"
    tabindex="0"
    @pointermove.passive="onPointerActivity"
    @contextmenu.capture.prevent="openContextMenu"
  >
    <div class="pvp-stage" @click="onStageClick" @dblclick.stop="onStageDblClick">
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
        @timeupdate="onTimeUpdate"
        @progress="updateBuffered"
        @play="onPlay"
        @pause="onPause"
        @ended="onEnded"
        @waiting="isBuffering = true"
        @canplay="isBuffering = false"
        @volumechange="onVolumeChangeEvent"
      >
        <track
          v-if="activeSubUrl"
          ref="trackRef"
          :key="activeSubUrl"
          kind="subtitles"
          :src="activeSubUrl"
          label="外挂字幕"
          srclang="zh"
          default
          @load="syncTextTrack"
        />
      </video>

      <!-- 自定义字幕渲染层：跟随全屏/字号即时响应；浮动底栏显示时自动抬高避免遮挡 -->
      <div
        v-if="activeCues.length"
        class="pvp-sub-overlay"
        :class="{ 'pvp-sub-raised': useFloatingControlsInFullscreen && controlsVisible }"
        :style="{ fontSize: subFontPx }"
      >
        <div v-for="(line, idx) in activeCues" :key="idx" class="pvp-sub-line">{{ line }}</div>
      </div>

      <!-- 缓冲 / 暂停中央提示 -->
      <div v-if="isBuffering" class="pvp-center-badge">⏳ 缓冲中...</div>
      <div v-else-if="!isPlaying && duration > 0" class="pvp-center-play" title="点击播放">▶</div>

      <!-- 隐藏文件选择器 -->
      <input
        ref="subtitleFileInput"
        type="file"
        accept=".vtt,.srt"
        style="display: none;"
        @change="addSubtitleFile"
      />

      <!-- 右键菜单 -->
      <div
        v-if="contextMenu.visible"
        ref="contextMenuRef"
        class="pvp-context-menu"
        :style="{ left: contextMenu.x + 'px', top: contextMenu.y + 'px' }"
        @click.stop
        @mousedown.stop
      >
        <button @click="ctxCall(togglePlay)">{{ isPlaying ? '⏸ 暂停' : '▶ 播放' }}</button>
        <button v-if="fullscreenTargetId" @click="ctxEmit('prev')">⏮ 上一个</button>
        <button v-if="fullscreenTargetId" @click="ctxEmit('next')">⏭ 下一个</button>
        <button v-if="fullscreenTargetId" @click="ctxEmit('toggle-playlist')">📋 显示/隐藏列表</button>
        <div class="pvp-menu-sep"></div>
        <button @click="ctxCall(captureFrame)">📸 截图</button>
        <button @click="ctxCall(toggleSubtitles)">💬 {{ selectedSubPath ? '关闭字幕' : '开启字幕' }}</button>
        <button @click="ctxCall(cycleSubSize)">🔠 字幕字号：{{ subSizeLabel }}</button>
        <button @click="ctxCall(() => adjustSubOffset(-0.5))">⏪ 字幕提前 0.5s</button>
        <button @click="ctxCall(() => adjustSubOffset(0.5))">⏩ 字幕延后 0.5s</button>
        <div class="pvp-menu-sep"></div>
        <button @click="ctxCall(rotateStep)">↻ 旋转画面 ({{ rotationDeg }}°)</button>
        <button @click="ctxCall(toggleMirror)">🪞 {{ mirrorH ? '关闭镜像' : '水平镜像' }}</button>
        <div class="pvp-menu-sep"></div>
        <button @click="ctxOpenSettings">⚙ 播放器设置</button>
        <button @click="ctxCall(toggleFullscreen)">{{ isAnyFullscreen ? '⮌ 退出全屏' : '⛶ 全屏' }}</button>
        <button @click="ctxCall(togglePip)">⧉ 画中画</button>
      </div>

      <!-- 右侧设置浮窗：全屏且右侧播放列表展开时自动左移避让，互不重叠 -->
      <div
        v-if="settingsOpen"
        class="pvp-settings-panel"
        :class="{ 'pvp-settings-shifted': isAnyFullscreen && playlistOpen }"
        @click.stop
        @mousedown.stop
      >
        <div class="pvp-settings-tabs">
          <button
            v-for="tab in settingsTabs"
            :key="tab.id"
            :class="{ active: settingsTab === tab.id }"
            @click="settingsTab = tab.id"
          >
            {{ tab.label }}
          </button>
        </div>

        <div class="pvp-settings-main">
          <div class="pvp-settings-header">
            <strong>{{ currentTabLabel }}</strong>
            <button class="pvp-settings-x" @click="settingsOpen = false">✕</button>
          </div>

          <div class="pvp-settings-content">
            <template v-if="settingsTab === 'subtitle'">
              <div class="pvp-sub-actions">
                <button :class="{ active: subtitleAdjustOpen }" @click="subtitleAdjustOpen = !subtitleAdjustOpen">⚙ 调整字幕</button>
                <button :class="{ active: subtitleSearchOpen }" @click="subtitleSearchOpen = !subtitleSearchOpen">🔎 搜索字幕</button>
                <button :class="{ active: subtitleAddOpen }" @click="subtitleAddOpen = !subtitleAddOpen">＋ 添加字幕</button>
              </div>

              <div v-if="subtitleAdjustOpen" class="pvp-inline-box">
                <div class="pvp-inline-row">
                  <span>字号</span>
                  <button
                    v-for="sz in subSizeOptions"
                    :key="sz"
                    :class="{ active: subSize === sz }"
                    @click="subSize = sz"
                  >
                    {{ sz === 'sm' ? '小' : sz === 'lg' ? '大' : '中' }}
                  </button>
                </div>
                <div class="pvp-inline-row">
                  <span>时间偏移</span>
                  <button @click="adjustSubOffset(-0.5)">-0.5s</button>
                  <button @click="adjustSubOffset(0.5)">+0.5s</button>
                  <button v-if="subtitleOffset !== 0" @click="subtitleOffset = 0">归零 ({{ subtitleOffset }}s)</button>
                  <span v-else style="color: var(--ui-faint);">{{ subtitleOffset }}s</span>
                </div>
              </div>

              <div v-if="subtitleSearchOpen" class="pvp-inline-box">
                <input
                  v-model="subtitleQuery"
                  type="text"
                  class="pvp-input"
                  placeholder="按语言 / 文件名筛选可用字幕..."
                />
              </div>

              <div v-if="subtitleAddOpen" class="pvp-inline-box">
                <button class="pvp-upload-btn" @click="subtitleFileInput?.click()">📂 选择本地 .vtt / .srt 字幕文件</button>
              </div>

              <div class="pvp-sub-list">
                <button
                  class="pvp-sub-row"
                  :class="{ selected: !selectedSubPath }"
                  @click="selectedSubPath = ''"
                >
                  <span class="pvp-radio" :class="{ on: !selectedSubPath }"></span>
                  <span>关闭字幕</span>
                </button>
                <button
                  v-for="s in filteredSubtitles"
                  :key="s.path"
                  class="pvp-sub-row"
                  :class="{ selected: selectedSubPath === s.path }"
                  @click="selectedSubPath = s.path"
                >
                  <span class="pvp-radio" :class="{ on: selectedSubPath === s.path }"></span>
                  <span>{{ subtitleLabel(s) }}</span>
                  <span class="pvp-sub-path">{{ s.name || s.path }}</span>
                </button>
                <div v-if="!filteredSubtitles.length" class="pvp-empty">当前目录未发现外挂字幕，可点「添加字幕」导入 .srt / .vtt</div>
              </div>
            </template>

            <template v-else-if="settingsTab === 'audio'">
              <template v-if="audioTracks.length">
                <button
                  v-for="t in audioTracks"
                  :key="t.index"
                  class="pvp-sub-row"
                  :class="{ selected: t.enabled }"
                  @click="selectAudioTrack(t.index)"
                >
                  <span class="pvp-radio" :class="{ on: t.enabled }"></span>
                  <span>{{ t.label }}</span>
                </button>
              </template>
              <div v-else class="pvp-empty">
                当前为默认音轨（浏览器仅在多音轨封装且开启实验特性时暴露音轨切换列表）。
              </div>
            </template>

            <template v-else-if="settingsTab === 'stream'">
              <div class="pvp-info-row"><span>直出原画</span><code>原始流直放 · 无二次压制</code></div>
              <div class="pvp-info-row" v-if="videoInfo.width"><span>分辨率</span><code>{{ videoInfo.width }} × {{ videoInfo.height }}</code></div>
              <div class="pvp-info-row"><span>缓冲状态</span><code>{{ bufferHealthy ? '就绪可拖拽' : '缓冲中' }}</code></div>
              <div class="pvp-info-row">
                <span>音量</span>
                <input
                  type="range"
                  min="0"
                  max="100"
                  :value="muted ? 0 : Math.round(volume * 100)"
                  class="pvp-range"
                  @input="onVolumeInput"
                />
                <code>{{ muted ? '静音' : Math.round(volume * 100) + '%' }}</code>
              </div>
              <div class="pvp-info-row"><span>文件名</span><code class="pvp-ellipsis">{{ title || src }}</code></div>
            </template>

            <template v-else-if="settingsTab === 'channel'">
              <div class="pvp-info-row"><span>输出模式</span><code>立体声直通</code></div>
              <div class="pvp-info-row">
                <span>静音</span>
                <button :class="{ active: muted }" @click="toggleMute">{{ muted ? '已静音' : '正常出声' }}</button>
              </div>
              <p class="pvp-hint">Web 播放器遵循系统默认多声道直通；如需源码透传 Atmos / DTS-HD，可配合外挂本地播放器。</p>
            </template>

            <template v-else-if="settingsTab === 'hdr'">
              <div class="pvp-info-row">
                <span>片源标识</span>
                <code v-if="hdrTags.length">{{ hdrTags.join(' · ') }}</code>
                <code v-else>标准动态范围 (SDR)</code>
              </div>
              <p class="pvp-hint">直出原画不改写色域元数据，支持 HDR 的显示器 / 浏览器会自动直通色调映射。</p>
            </template>

            <template v-else-if="settingsTab === 'image'">
              <div class="pvp-info-row"><span>旋转</span><button @click="rotateStep">↻ {{ rotationDeg }}°</button></div>
              <div class="pvp-info-row"><span>镜像</span><button :class="{ active: mirrorH }" @click="toggleMirror">{{ mirrorH ? '已开启' : '已关闭' }}</button></div>
              <div class="pvp-info-row">
                <span>画面比例</span>
                <button
                  v-for="mode in aspectOptions"
                  :key="mode"
                  :class="{ active: aspectMode === mode }"
                  @click="aspectMode = mode"
                >
                  {{ mode === 'default' ? '默认' : mode }}
                </button>
              </div>
            </template>

            <template v-else>
              <div class="pvp-info-row"><span>单文件循环</span><button :class="{ active: loopEnabled }" @click="toggleLoop">{{ loopEnabled ? '已开启' : '已关闭' }}</button></div>
              <div class="pvp-info-row">
                <span>全屏底栏</span>
                <button :class="{ active: autoHideFullscreenControls }" @click="toggleAutoHideFullscreenControls">
                  {{ autoHideFullscreenControls ? '自动隐藏' : '常显' }}
                </button>
              </div>
              <div class="pvp-info-row"><span>截图</span><button @click="captureFrame">📸 截取当前帧</button></div>
              <div class="pvp-info-row"><span>快捷键</span><button @click="showShortcutHelp">⌨️ 查看说明</button></div>
              <div class="pvp-hint">字幕字号 T · 偏移 ,/. · 旋转 R · 截图 S · 上下集 PageUp/PageDown</div>
            </template>
          </div>
        </div>
      </div>

      <div v-if="notice" class="pvp-notice">{{ notice }}</div>
    </div>

    <!-- 独立两行底部控制栏：第一行纯进度条，第二行纯按钮，物理隔离零遮挡 -->
    <div
      class="pvp-controls"
      :class="{
        'pvp-controls-hidden': !controlsVisible,
        'pvp-controls-floating': useFloatingControlsInFullscreen,
      }"
      @click.stop
      @mousedown.stop
      @pointerenter="controlsHovered = true; holdControls(10 * 60 * 1000)"
      @pointerleave="controlsHovered = false; holdControls()"
    >
      <!-- Row 1: 进度条 -->
      <div
        ref="progressWrapRef"
        class="pvp-progress-wrap"
        @pointerdown="onProgressPointerDown"
        @pointermove="onProgressPointerMove"
        @pointerup="onProgressPointerUp"
        @pointercancel="finishSeek(false)"
        @pointerleave="onProgressPointerLeave"
      >
        <div class="pvp-progress-track">
          <div class="pvp-progress-buf" :style="{ width: bufferedPct + '%' }"></div>
          <div class="pvp-progress-fill" :style="{ width: progressPct + '%' }"></div>
          <div class="pvp-progress-thumb" :style="{ left: progressPct + '%' }"></div>
        </div>
        <div
          v-if="previewTimeText"
          class="pvp-progress-tip"
          :style="{ left: previewLeftPct + '%' }"
        >
          {{ previewTimeText }}
        </div>
      </div>

      <!-- Row 2: 按键行 -->
      <div class="pvp-bar-row">
        <div class="pvp-bar-left">
          <button
            class="pvp-ctl-btn pvp-ctl-primary"
            :title="isPlaying ? '暂停 (Space)' : '播放 (Space)'"
            @click="togglePlay"
          >
            {{ isPlaying ? '⏸' : '▶' }}
          </button>
          <button
            v-if="fullscreenTargetId || mediaKind === 'movie'"
            class="pvp-ctl-btn"
            title="上一个 (PageUp / B)"
            @click="emit('prev')"
          >
            ⏮
          </button>
          <button
            v-if="fullscreenTargetId || mediaKind === 'movie'"
            class="pvp-ctl-btn"
            title="下一个 (PageDown / N)"
            @click="emit('next')"
          >
            ⏭
          </button>

          <span class="pvp-time">{{ formatSec(currentTime) }} / {{ formatSec(duration) }}</span>

          <div class="pvp-vol-dock">
            <button
              class="pvp-ctl-btn pvp-vol-btn"
              :title="muted ? '取消静音 (M)' : '静音 (M)'"
              @click="toggleMute"
            >
              {{ muted || volume === 0 ? '🔇' : volume < 0.5 ? '🔉' : '🔊' }}
            </button>
            <input
              type="range"
              min="0"
              max="100"
              :value="muted ? 0 : Math.round(volume * 100)"
              class="pvp-vol-range"
              title="调节音量"
              @input="onVolumeInput"
            />
            <span class="pvp-vol-val">{{ muted ? '0%' : Math.round(volume * 100) + '%' }}</span>
          </div>
        </div>

        <div class="pvp-bar-right">
          <div class="pvp-speed-wrap">
            <button
              class="pvp-ctl-btn pvp-ctl-text"
              title="倍速播放"
              @click="speedPopoverOpen = !speedPopoverOpen"
            >
              {{ playbackRate }}x
            </button>
            <div v-if="speedPopoverOpen" class="pvp-speed-menu" @click.stop>
              <button
                v-for="r in speedOptions"
                :key="r"
                :class="{ active: playbackRate === r }"
                @click="playbackRate = r; speedPopoverOpen = false; flashOsd(`倍速 ${r}x`)"
              >
                {{ r }}x
              </button>
            </div>
          </div>

          <button
            class="pvp-ctl-btn pvp-ctl-text"
            :class="{ active: Boolean(selectedSubPath) }"
            title="切换字幕 (C)"
            @click="allSubtitles.length ? toggleSubtitles() : ((settingsOpen = true), (settingsTab = 'subtitle'))"
          >
            💬 字幕
          </button>

          <button
            v-if="fullscreenTargetId"
            class="pvp-ctl-btn pvp-ctl-text"
            title="播放列表 (P)"
            @click="emit('toggle-playlist')"
          >
            📋 列表
          </button>

          <button
            class="pvp-ctl-btn"
            :class="{ active: settingsOpen }"
            title="播放器设置"
            @click="settingsOpen = !settingsOpen"
          >
            ⚙
          </button>

          <button
            class="pvp-ctl-btn"
            title="画中画"
            @click="togglePip"
          >
            ⧉
          </button>

          <button
            class="pvp-ctl-btn"
            :class="{ active: isAnyFullscreen }"
            :title="isAnyFullscreen ? '退出全屏 (F)' : '全屏 (F)'"
            @click="toggleFullscreen"
          >
            {{ isAnyFullscreen ? '⮌' : '⛶' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.pvp-root {
  position: relative;
  display: flex;
  flex-direction: column;
  width: 100%;
  background: #000;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid var(--ui-border);
  isolation: isolate;
  outline: none;
  user-select: none;
}

.pvp-root.pvp-fullscreen {
  height: 100%;
  border: none;
  border-radius: 0;
}

.pvp-root.pvp-web-fullscreen {
  position: fixed;
  inset: 0;
  z-index: 9999;
  width: 100vw;
  height: 100vh;
}

.pvp-stage {
  position: relative;
  width: 100%;
  height: min(68vh, 54vw);
  min-height: 240px;
  background: #000;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}

.pvp-root.pvp-fullscreen .pvp-stage {
  flex: 1;
  min-height: 0;
  height: auto;
}

.pvp-video {
  width: 100%;
  height: 100%;
  display: block;
  position: relative;
  z-index: 1;
  transition: transform 0.2s ease;
}

/* 隐藏浏览器默认 ::cue 字幕，改由下方自定义 DOM 叠层渲染以便随设置动态缩放 */
.pvp-video::cue {
  color: transparent;
  background: transparent;
}

.pvp-sub-overlay {
  position: absolute;
  left: 5%;
  right: 5%;
  bottom: 24px;
  z-index: 12;
  pointer-events: none;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  text-align: center;
  transition: bottom 0.16s ease;
}

.pvp-sub-overlay.pvp-sub-raised {
  bottom: 78px;
}

.pvp-sub-line {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 4px;
  color: #fff;
  line-height: 1.38;
  font-weight: 600;
  background: rgba(0, 0, 0, 0.52);
  text-shadow:
    0 1px 3px rgba(0, 0, 0, 0.95),
    0 0 8px rgba(0, 0, 0, 0.85);
}

.pvp-center-play {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  z-index: 14;
  width: 62px;
  height: 62px;
  border-radius: 999px;
  background: rgba(12, 16, 24, 0.72);
  border: 1.5px solid rgba(255, 255, 255, 0.35);
  color: #fff;
  font-size: 24px;
  display: flex;
  align-items: center;
  justify-content: center;
  padding-left: 4px;
  pointer-events: none;
  box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55);
}

.pvp-center-badge {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  z-index: 14;
  padding: 8px 14px;
  border-radius: 999px;
  background: rgba(12, 16, 24, 0.82);
  color: #fff;
  font-size: 13px;
  pointer-events: none;
}

/* 底部控制栏：独立两行，绝不让进度条盖住按键 */
.pvp-controls {
  position: relative;
  z-index: 30;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  background: rgba(10, 14, 22, 0.96);
  border-top: 1px solid rgba(148, 163, 184, 0.16);
  transform: translate3d(0, 0, 0);
  will-change: transform, opacity;
}

.pvp-controls.pvp-controls-floating {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  background: linear-gradient(180deg, rgba(10, 14, 22, 0.35) 0%, rgba(10, 14, 22, 0.92) 45%, rgba(10, 14, 22, 0.98) 100%);
  border-top: none;
}

.pvp-controls.pvp-controls-hidden {
  display: none;
}

.pvp-progress-wrap {
  position: relative;
  height: 22px;
  padding: 0 12px;
  display: flex;
  align-items: center;
  cursor: pointer;
  touch-action: none;
}

.pvp-progress-track {
  position: relative;
  width: 100%;
  height: 5px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.22);
  transition: height 0.12s ease;
}

.pvp-progress-wrap:hover .pvp-progress-track {
  height: 7px;
}

.pvp-progress-buf {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  border-radius: inherit;
  background: rgba(255, 255, 255, 0.32);
  pointer-events: none;
}

.pvp-progress-fill {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--ui-accent), #7dd3fc);
  box-shadow: 0 0 8px rgba(56, 189, 248, 0.45);
  pointer-events: none;
}

.pvp-progress-thumb {
  position: absolute;
  top: 50%;
  width: 13px;
  height: 13px;
  border-radius: 50%;
  background: #fff;
  border: 2px solid var(--ui-accent);
  box-shadow: 0 0 8px rgba(56, 189, 248, 0.75);
  transform: translate(-50%, -50%) scale(0.85);
  transition: transform 0.12s ease;
  pointer-events: none;
}

.pvp-progress-wrap:hover .pvp-progress-thumb {
  transform: translate(-50%, -50%) scale(1.1);
}

.pvp-progress-tip {
  position: absolute;
  bottom: 24px;
  transform: translateX(-50%);
  padding: 3px 7px;
  border-radius: 5px;
  background: rgba(9, 13, 20, 0.92);
  border: 1px solid var(--ui-border-strong);
  color: #fff;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  pointer-events: none;
  white-space: nowrap;
}

.pvp-bar-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 2px 10px 8px;
  min-height: 36px;
}

.pvp-bar-left,
.pvp-bar-right {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
}

.pvp-ctl-btn {
  background: transparent;
  border: 1px solid transparent;
  color: #e2e8f0;
  border-radius: 6px;
  padding: 4px 8px;
  font-size: 14px;
  line-height: 1.2;
  cursor: pointer;
  white-space: nowrap;
}

.pvp-ctl-btn:hover {
  background: rgba(255, 255, 255, 0.1);
  border-color: rgba(148, 163, 184, 0.25);
  color: #fff;
}

.pvp-ctl-btn.active {
  color: var(--ui-accent-soft);
  background: rgba(56, 189, 248, 0.16);
  border-color: rgba(56, 189, 248, 0.4);
}

.pvp-ctl-primary {
  font-size: 15px;
  min-width: 34px;
}

.pvp-ctl-text {
  font-size: 12px;
  padding: 4px 8px;
}

.pvp-time {
  font-size: 12px;
  color: rgba(226, 232, 240, 0.85);
  padding: 0 6px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.pvp-vol-dock {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-left: 2px;
}

.pvp-vol-btn {
  padding: 4px 6px;
}

.pvp-vol-range {
  width: 82px;
  height: 4px;
  accent-color: var(--ui-accent);
  cursor: pointer;
}

.pvp-vol-val {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.78);
  min-width: 32px;
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.pvp-speed-wrap {
  position: relative;
}

.pvp-speed-menu {
  position: absolute;
  bottom: calc(100% + 6px);
  right: 0;
  z-index: 45;
  background: rgba(12, 16, 24, 0.97);
  border: 1px solid var(--ui-border-strong);
  border-radius: 6px;
  padding: 4px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  box-shadow: 0 12px 30px rgba(0, 0, 0, 0.65);
}

.pvp-speed-menu button {
  background: transparent;
  border: none;
  color: var(--ui-text-soft);
  padding: 4px 12px;
  border-radius: 4px;
  font-size: 12px;
  text-align: center;
  cursor: pointer;
}

.pvp-speed-menu button:hover,
.pvp-speed-menu button.active {
  background: rgba(56, 189, 248, 0.2);
  color: var(--ui-accent-soft);
}

@media (max-width: 720px) {
  .pvp-vol-range,
  .pvp-vol-val {
    display: none;
  }
}

.pvp-context-menu {
  position: absolute;
  z-index: 40;
  width: 204px;
  max-height: calc(100% - 8px);
  overflow-y: auto;
  background: rgba(12, 16, 24, 0.97);
  border: 1px solid var(--ui-border-strong);
  border-radius: 6px;
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.7);
  padding: 4px;
  backdrop-filter: blur(8px);
}

.pvp-context-menu button {
  display: block;
  width: 100%;
  text-align: left;
  background: transparent;
  border: none;
  color: var(--ui-text-soft);
  border-radius: 4px;
  padding: 6px 9px;
  font-size: 12px;
  cursor: pointer;
}

.pvp-context-menu button:hover {
  background: var(--ui-border);
  color: var(--ui-accent-soft);
}

.pvp-menu-sep {
  height: 1px;
  background: var(--ui-border);
  margin: 4px;
}

.pvp-settings-panel {
  position: absolute;
  top: 12px;
  right: 12px;
  z-index: 35;
  width: min(460px, calc(100% - 24px));
  max-height: calc(100% - 88px);
  display: flex;
  background: rgba(12, 16, 24, 0.96);
  border: 1px solid var(--ui-border-strong);
  border-radius: 8px;
  box-shadow: 0 18px 45px rgba(0, 0, 0, 0.65);
  overflow: hidden;
  color: var(--ui-text);
  backdrop-filter: blur(8px);
  transition: right 0.16s ease;
}

.pvp-settings-panel.pvp-settings-shifted {
  right: calc(min(320px, 34vw) + 18px);
  max-width: calc(100% - min(320px, 34vw) - 30px);
}

.pvp-settings-tabs {
  width: 86px;
  flex-shrink: 0;
  background: rgba(0, 0, 0, 0.32);
  border-right: 1px solid var(--ui-border);
  display: flex;
  flex-direction: column;
  padding: 8px 0;
  overflow-y: auto;
}

.pvp-settings-tabs button {
  background: transparent;
  border: none;
  color: var(--ui-muted);
  text-align: center;
  padding: 9px 4px;
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
}

.pvp-settings-tabs button:hover {
  color: var(--ui-text);
}

.pvp-settings-tabs button.active {
  background: var(--ui-border);
  color: var(--ui-accent-soft);
  font-weight: 600;
}

.pvp-settings-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.pvp-settings-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 14px;
  border-bottom: 1px solid var(--ui-border);
  font-size: 13px;
}

.pvp-settings-x {
  background: transparent;
  border: none;
  color: var(--ui-muted);
  cursor: pointer;
  font-size: 14px;
}

.pvp-settings-x:hover {
  color: var(--ui-text-bright);
}

.pvp-settings-content {
  padding: 10px 14px 14px;
  overflow-y: auto;
  font-size: 12px;
}

.pvp-sub-actions {
  display: flex;
  gap: 8px;
  margin-bottom: 8px;
}

.pvp-sub-actions button,
.pvp-inline-row button,
.pvp-info-row button,
.pvp-upload-btn {
  background: var(--ui-border);
  border: 1px solid var(--ui-border-strong);
  border-radius: 4px;
  color: var(--ui-text-soft);
  padding: 4px 9px;
  font-size: 12px;
  cursor: pointer;
}

.pvp-sub-actions button:hover,
.pvp-sub-actions button.active,
.pvp-inline-row button:hover,
.pvp-inline-row button.active,
.pvp-info-row button:hover,
.pvp-info-row button.active,
.pvp-upload-btn:hover {
  border-color: var(--ui-accent);
  color: var(--ui-accent-soft);
}

.pvp-inline-box {
  background: rgba(30, 41, 59, 0.5);
  border: 1px solid var(--ui-border);
  border-radius: 5px;
  padding: 8px;
  margin-bottom: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.pvp-inline-row,
.pvp-info-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 28px;
}

.pvp-inline-row > span:first-child,
.pvp-info-row > span:first-child {
  width: 74px;
  flex-shrink: 0;
  color: var(--ui-muted);
}

.pvp-input {
  background: var(--ui-surface-deep);
  border: 1px solid var(--ui-border-strong);
  border-radius: 4px;
  color: var(--ui-text);
  padding: 5px 8px;
  font-size: 12px;
  width: 100%;
}

.pvp-range {
  flex: 1;
  accent-color: var(--ui-accent);
}

.pvp-sub-list {
  border-top: 1px solid var(--ui-border);
}

.pvp-sub-row {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  background: transparent;
  border: none;
  border-bottom: 1px solid var(--ui-border);
  color: var(--ui-text-soft);
  padding: 8px 6px;
  text-align: left;
  cursor: pointer;
  font-size: 12px;
}

.pvp-sub-row:hover {
  background: rgba(30, 41, 59, 0.55);
}

.pvp-sub-row.selected {
  color: var(--ui-accent-soft);
}

.pvp-radio {
  width: 13px;
  height: 13px;
  border-radius: 50%;
  border: 1px solid var(--ui-faint);
  flex-shrink: 0;
  position: relative;
}

.pvp-radio.on {
  border-color: var(--ui-accent);
}

.pvp-radio.on::after {
  content: '';
  position: absolute;
  inset: 3px;
  border-radius: 50%;
  background: var(--ui-accent);
}

.pvp-sub-path {
  margin-left: auto;
  color: var(--ui-faint);
  font-size: 10px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 45%;
}

.pvp-ellipsis {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 260px;
}

.pvp-hint,
.pvp-empty {
  color: var(--ui-muted);
  line-height: 1.6;
  margin-top: 8px;
}

.pvp-empty {
  padding: 18px 6px;
  text-align: center;
}

code {
  color: var(--ui-warn);
  font-size: 11px;
}

.pvp-notice {
  position: absolute;
  left: 50%;
  top: 22px;
  transform: translateX(-50%);
  z-index: 25;
  max-width: 92%;
  padding: 6px 12px;
  border-radius: 999px;
  background: rgba(9, 13, 20, 0.86);
  border: 1px solid rgba(148, 163, 184, 0.3);
  color: var(--ui-text-bright);
  font-size: 12px;
  line-height: 1.4;
  text-align: center;
  pointer-events: none;
}
</style>

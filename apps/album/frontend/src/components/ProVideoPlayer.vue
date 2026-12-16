<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { api } from '../api/client';
import type { SubtitleTrack } from '../types';
import { useToast } from '../composables/useToast';
import { useSettings } from '../composables/useSettings';
import PlayerContextMenu from './player/PlayerContextMenu.vue';
import PlayerControlBar from './player/PlayerControlBar.vue';
import PlayerSettingsPanel, { type PlayerSettingsTab } from './player/PlayerSettingsPanel.vue';
import { formatSec } from './player/playerUtils';
import { resolveStageAspect } from './player/stageAspect';
import { useHlsAttachment } from './player/useHlsAttachment';
import { SPLIT_CHROME, usePaneControl } from '../domains/cinema/composables/usePaneControl';
import { createStageClickController } from '../domains/cinema/composables/useStageClick';
import { useOnlineSubtitles } from '../domains/cinema/composables/useOnlineSubtitles';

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
    showTheaterButton?: boolean;
    theaterMode?: boolean;
    remuxMode?: boolean;
    remuxOffsetSec?: number;
    knownDurationSec?: number;
    streamType?: 'mp4' | 'hls';
    /** Another pane owns the keyboard (split view). */
    keyboardMuted?: boolean;
    /** What a double click on the picture does. A wall pane fills the wall
     *  instead of going fullscreen, so every pane answers the gesture alike. */
    dblclickMode?: 'fullscreen' | 'solo' | 'none';
    /** Show the page-level buttons (prev/next/queue/theater). Off for a pane. */
    pageActions?: boolean;
    /** Join the wall switch under this id instead of the page player's bus. */
    paneId?: string;
    /** Another pane is soloed over the wall: keep playing, make no sound. */
    silent?: boolean;
    /** Optional initial aspect ratio (width / height) before video metadata loads. */
    aspectHint?: number;
  }>(),
  {
    episodeIndex: 0,
    initialTime: 0,
    autoplay: true,
    poster: '',
    title: '',
    fullscreenTargetId: '',
    playlistOpen: false,
    showTheaterButton: false,
    theaterMode: false,
    remuxMode: false,
    remuxOffsetSec: 0,
    knownDurationSec: 0,
    dblclickMode: 'fullscreen',
    pageActions: true,
    paneId: '',
    silent: false,
    aspectHint: 0,
  }
);

const emit = defineEmits<{
  (e: 'timeupdate', currentTime: number, duration: number): void;
  (e: 'pause', currentTime: number, duration: number): void;
  (e: 'ended', duration: number): void;
  (e: 'prev'): void;
  (e: 'next'): void;
  (e: 'toggle-playlist'): void;
  (e: 'toggle-theater'): void;
  (e: 'remux-seek', targetSec: number): void;
  (e: 'media-error', code: number, message: string): void;
  (e: 'request-solo'): void;
  (e: 'video-dimensions', width: number, height: number): void;
}>();

const rootRef = ref<HTMLDivElement | null>(null);
const videoRef = ref<HTMLVideoElement | null>(null);
const trackRef = ref<HTMLTrackElement | null>(null);
const controlBarRef = ref<InstanceType<typeof PlayerControlBar> | null>(null);
const contextMenuRef = ref<InstanceType<typeof PlayerContextMenu> | null>(null);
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

const isPlaying = ref(false), isBuffering = ref(false);
const mediaErrorText = ref('');
const currentTime = ref(0), duration = ref(0), bufferedEnd = ref(0);
const volume = ref(restoreVolume());
const muted = ref(restoreMuted());
/** A pane that lost the wall's audio focus stays muted whatever its own volume
 *  says, so two films never talk at once; `muted` keeps the viewer's own choice. */
const effMuted = computed(() => props.silent || muted.value);
const loopEnabled = ref(false), autoHideFullscreenControls = ref(restoreAutoHideFs());
const playbackRate = ref(appSettings.value.video_default_speed || 1.0);
const rotationDeg = ref(0);
const mirrorH = ref(false);
const aspectMode = ref<'default' | '16:9' | '4:3' | 'stretch'>('default');
const notice = ref('');

const isNativeFullscreen = ref(false), isWebFullscreen = ref(false);
const isAnyFullscreen = computed(() => isNativeFullscreen.value || isWebFullscreen.value);
const controlsAwake = ref(true), controlsHovered = ref(false), isSeeking = ref(false);

const subtitles = ref<SubtitleTrack[]>([]);
const uploadedSubtitles = ref<(SubtitleTrack & { rawVtt: string })[]>([]);
const selectedSubPath = ref('');
const lastSubPath = ref('');
const onlineSub = useOnlineSubtitles({
  mediaKind: () => props.mediaKind, mediaId: () => props.mediaId, episodeIndex: () => props.episodeIndex ?? 0,
  subtitles, selectedSubPath, lastSubPath,
  onFeedback: (msg, kind) => { if (kind === 'warn' || kind === 'error') showToast(msg, kind); else flashOsd(msg); },
});
const subSize = ref<'sm' | 'md' | 'lg'>(restoreSubSize());
const subtitleOffset = ref(restoreSubOffset());
const activeCues = ref<string[]>([]);

const settingsOpen = ref(false);
const settingsTab = ref<PlayerSettingsTab>('subtitle');
const contextMenu = ref({ visible: false, x: 0, y: 0 });
const audioTracks = ref<{ index: number; label: string; enabled: boolean }[]>([]);
const videoInfo = ref({ width: 0, height: 0 });

const speedOptions = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0];
const { nativeSrc, destroyHls } = useHlsAttachment({ videoRef, src: computed(() => props.src), streamType: computed(() => props.streamType), autoplay: computed(() => props.autoplay), onFatalError: (c, m) => emit('media-error', c, m) });
let noticeTimer: number | null = null;
let controlsTimer: number | null = null;
let didInitialSeek = false;
// Long enough to read the bar, short enough that a paused wall goes quiet.
const CONTROLS_HOLD_MS = 2600;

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

// A wall pane behaves like fullscreen: floating bar, faded after idle. It is
// injected by the split host, so a standalone player keeps its docked bar.
const splitChrome = inject(SPLIT_CHROME, null);
const floatingControls = computed(() => (isAnyFullscreen.value && autoHideFullscreenControls.value) || Boolean(splitChrome?.value));

const controlsVisible = computed(() => {
  if (!floatingControls.value) return true;
  if (isSeeking.value || controlsHovered.value || settingsOpen.value || contextMenu.value.visible) return true;
  // Paused or playing, the bar fades after idle: the centre ▶ says how to resume,
  // and any pointer movement brings the bar back.
  return controlsAwake.value;
});

const stageAspect = computed(() =>
  resolveStageAspect({
    videoWidth: videoInfo.value.width,
    videoHeight: videoInfo.value.height,
    hintAspect: props.aspectHint,
    aspectMode: aspectMode.value,
    rotationDeg: rotationDeg.value,
  })
);
const rootAspectStyle = computed(() =>
  isAnyFullscreen.value ? undefined : ({ '--pvp-aspect': String(stageAspect.value) } as Record<string, string>)
);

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

function flashOsd(msg: string) {
  notice.value = msg;
  if (noticeTimer !== null) clearTimeout(noticeTimer);
  noticeTimer = window.setTimeout(() => {
    notice.value = '';
    noticeTimer = null;
  }, 1800);
}

function holdControls(ms = CONTROLS_HOLD_MS) {
  controlsAwake.value = true;
  if (controlsTimer !== null) {
    clearTimeout(controlsTimer);
    controlsTimer = null;
  }
  if (!floatingControls.value) return;
  controlsTimer = window.setTimeout(() => {
    controlsTimer = null;
    if (isSeeking.value || controlsHovered.value || settingsOpen.value || contextMenu.value.visible) {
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
  if (props.mediaKind === 'movie') {
    params.set('episode_index', String(props.episodeIndex ?? 0));
  }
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
  if (!v || !selectedSubPath.value) { activeCues.value = []; return; }
  const texts: string[] = [];
  for (let i = 0; i < v.textTracks.length; i++) {
    const track = v.textTracks[i];
    if (track.mode !== 'hidden') track.mode = 'hidden';
    const cues = track.activeCues;
    if (!cues) continue;
    for (let j = 0; j < cues.length; j++) {
      const cue = cues[j] as VTTCue;
      if (cue?.text) texts.push(cue.text.replace(/<[^>]+>/g, '').trim());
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
  onlineSub.resetForNewMedia();
  subtitles.value = []; selectedSubPath.value = ''; lastSubPath.value = ''; activeCues.value = [];
  if (!props.mediaKind || !props.mediaId || props.mediaId <= 0) return;
  try {
    const res = await api.getSubtitles(props.mediaKind, props.mediaId, props.episodeIndex ?? 0);
    subtitles.value = res.items || [];
    if (subtitles.value.length > 0) {
      selectedSubPath.value = subtitles.value[0].path;
      lastSubPath.value = subtitles.value[0].path;
    }
    void onlineSub.maybeAutoMatch(res.meta);
  } catch { subtitles.value = []; }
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
  const w = v?.videoWidth || 0;
  const h = v?.videoHeight || 0;
  videoInfo.value = { width: w, height: h };
  if (w > 0 && h > 0) emit('video-dimensions', w, h);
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
  mediaErrorText.value = '';
  const v = videoRef.value;
  if (!v) return;
  duration.value = Number.isFinite(v.duration) ? v.duration : 0;
  v.volume = volume.value;
  v.muted = effMuted.value;
  v.playbackRate = playbackRate.value;
  v.loop = loopEnabled.value;
  if (!didInitialSeek && props.initialTime > 3 && duration.value > props.initialTime + 4) {
    didInitialSeek = true;
    v.currentTime = props.initialTime;
    currentTime.value = props.initialTime;
  }
  refreshVideoInfo();
  if (v.readyState >= 1 && v.videoWidth === 0 && v.videoHeight === 0) emit('media-error', 3, '仅解码出音频无视频画面');
  refreshAudioTracks();
  updateBuffered();
  syncTextTrack();
}

const displayDuration = computed(() =>
  props.remuxMode && (props.knownDurationSec || 0) > 0 ? props.knownDurationSec : duration.value
);
const displayCurrentTime = computed(() =>
  props.remuxMode ? (props.remuxOffsetSec || 0) + currentTime.value : currentTime.value
);
const displayBufferedEnd = computed(() =>
  props.remuxMode ? (props.remuxOffsetSec || 0) + bufferedEnd.value : bufferedEnd.value
);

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
  emit('timeupdate', displayCurrentTime.value, displayDuration.value);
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
  holdControls();
  emit('pause', displayCurrentTime.value, displayDuration.value);
}

function onEnded() {
  isPlaying.value = false;
  isBuffering.value = false;
  controlsAwake.value = true;
  holdControls();
  const v = videoRef.value;
  emit('ended', v && Number.isFinite(v.duration) ? v.duration : duration.value);
}

function onVolumeChangeEvent() {
  const v = videoRef.value;
  if (!v) return;
  volume.value = v.volume;
  if (!props.silent) muted.value = v.muted;
}

function onMediaError() {
  isPlaying.value = false;
  isBuffering.value = false;
  const code = videoRef.value?.error?.code || 0;
  const detail = code === 3 || code === 4
    ? '文件可能未下载完整/已损坏，或当前编码不受浏览器直接支持，可尝试右上角「音轨/解码」切换转码或更换片源'
    : '媒体加载失败，请检查文件是否完整或切换其他集数';
  mediaErrorText.value = `无法播放${code ? `（代码 ${code}）` : ''}：${detail}`;
  emit('media-error', code, mediaErrorText.value);
}

function togglePlay(silent = false) {
  const v = videoRef.value;
  if (!v) return;
  if (v.paused) {
    v.play().catch(() => {});
    if (!silent) flashOsd('▶ 播放');
  } else {
    v.pause();
    if (!silent) flashOsd('⏸ 暂停');
  }
}

// The split host can pause/resume every pane at once; inert outside a split.
usePaneControl({ video: videoRef, playing: isPlaying, muted: effMuted, id: props.paneId || undefined });

const stageClick = createStageClickController({
  dismissOverlay: () => {
    const hadOverlay = contextMenu.value.visible || settingsOpen.value;
    closeContextMenu();
    controlBarRef.value?.closePopovers();
    if (settingsOpen.value) settingsOpen.value = false;
    return hadOverlay;
  },
  onSingleClick: () => togglePlay(false),
  onRollbackSingleClick: () => { togglePlay(true); notice.value = ''; },
  onDoubleClick: () => {
    if (props.dblclickMode === 'none') return;
    if (props.dblclickMode === 'solo') emit('request-solo');
    else void toggleFullscreen();
  },
});

function seekRelative(delta: number) {
  const v = videoRef.value;
  if (!v) return;
  if (props.remuxMode) {
    const maxD = displayDuration.value || 0;
    const base = displayCurrentTime.value;
    const next = Math.max(0, maxD > 0 ? Math.min(maxD - 1, base + delta) : base + delta);
    emit('remux-seek', Math.floor(next));
    flashOsd(`${delta >= 0 ? '⏩ +' : '⏪ '}${delta}s (${formatSec(next)})`);
    return;
  }
  const maxD = Number.isFinite(v.duration) ? v.duration : 0;
  const next = Math.max(0, Math.min(maxD || v.currentTime + delta, v.currentTime + delta));
  v.currentTime = next;
  currentTime.value = next;
  flashOsd(`${delta >= 0 ? '⏩ +' : '⏪ '}${delta}s (${formatSec(next)})`);
}

function seekAbsolute(sec: number) {
  const v = videoRef.value;
  if (!v) return;
  const maxD = displayDuration.value;
  if (!maxD) return;
  const target = Math.max(0, Math.min(maxD, sec));
  if (props.remuxMode) {
    emit('remux-seek', Math.floor(target));
    flashOsd(`⏩ 定位至 ${formatSec(target)}`);
    holdControls();
    return;
  }
  v.currentTime = target;
  currentTime.value = target;
  holdControls();
}

function setVolumeVal(val: number) {
  const clamped = Math.max(0, Math.min(1, Math.round(val * 100) / 100));
  volume.value = clamped;
  muted.value = clamped === 0;
  const v = videoRef.value;
  if (v) {
    v.volume = clamped;
    v.muted = effMuted.value;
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
    v.muted = effMuted.value;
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

function onSubtitleButtonClick() {
  if (allSubtitles.value.length) {
    toggleSubtitles();
  } else {
    settingsOpen.value = true;
    settingsTab.value = 'subtitle';
  }
}

function onSelectSpeed(rate: number) {
  playbackRate.value = rate;
  flashOsd(`倍速 ${rate}x`);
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
    controlBarRef.value?.closePopovers();
    settingsOpen.value = false;
    if (isWebFullscreen.value) {
      ev.preventDefault();
      ev.stopImmediatePropagation();
      isWebFullscreen.value = false;
      syncWebFullscreenClass(false);
      return;
    }
  }

  if (ev.shiftKey && ev.code === 'Space') return; // wall switch lives in the split host
  if (!appSettings.value.enable_video_shortcuts || props.keyboardMuted) return;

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
    if (props.showTheaterButton && !ev.shiftKey) {
      emit('toggle-theater');
    } else {
      cycleSubSize();
    }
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
    videoInfo.value = { width: 0, height: 0 };
    mediaErrorText.value = '';
    currentTime.value = 0;
    duration.value = 0;
    bufferedEnd.value = 0;
    void loadSubtitles();
  },
  { immediate: true }
);

watch(volume, (val) => { try { localStorage.setItem(VOLUME_STORAGE_KEY, String(val)); } catch {} });
watch(muted, (val) => { try { localStorage.setItem(MUTED_STORAGE_KEY, val ? '1' : '0'); } catch {} });
watch(playbackRate, (rate) => { if (videoRef.value) videoRef.value.playbackRate = rate; });
watch(subSize, (val) => { try { localStorage.setItem(SUB_SIZE_STORAGE_KEY, val); } catch {} });
watch(subtitleOffset, (val) => { try { localStorage.setItem(SUB_OFFSET_STORAGE_KEY, String(val)); } catch {} });
watch(selectedSubPath, (path) => {
  if (path) lastSubPath.value = path;
  void nextTick().then(() => syncTextTrack());
});
watch([settingsOpen, () => contextMenu.value.visible], ([open, menuOpen]) => { if (!open && !menuOpen) holdControls(); });
watch(controlsVisible, (vis) => { if (!vis) controlsHovered.value = false; });
watch(effMuted, (quiet) => { const v = videoRef.value; if (v) v.muted = quiet; });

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
  stageClick.dispose();
  if (noticeTimer !== null) clearTimeout(noticeTimer);
  clearUploadedSubtitles();
  destroyHls();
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
  hideControlsNow() {
    controlsHovered.value = false;
    clearControlsTimer();
    if (floatingControls.value && (isPlaying.value || splitChrome?.value) && !isSeeking.value && !settingsOpen.value && !contextMenu.value.visible) {
      controlsAwake.value = false;
    }
  },
  seekTo(sec: number) {
    if (props.remuxMode) {
      emit('remux-seek', Math.max(0, Math.floor(sec)));
      return;
    }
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
  getCurrentTime(): number {
    return displayCurrentTime.value;
  },
  getDuration(): number {
    return displayDuration.value;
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
      'pvp-floating-fs': floatingControls,
      'pvp-cursor-hidden': floatingControls && !controlsVisible,
    }"
    :style="rootAspectStyle"
    tabindex="0"
    @pointermove.passive="onPointerActivity"
    @contextmenu.capture.prevent="openContextMenu"
  >
    <div class="pvp-stage" @click="stageClick.onClick($event)" @dblclick.stop="stageClick.onDblClick()">
      <video
        ref="videoRef"
        :key="src"
        :src="nativeSrc || undefined"
        :poster="poster || undefined"
        :autoplay="autoplay"
        :loop="loopEnabled"
        playsinline
        preload="metadata"
        class="pvp-video"
        :style="videoStyle"
        @loadedmetadata="onLoadedMetadata"
        @resize="refreshVideoInfo"
        @timeupdate="onTimeUpdate"
        @progress="updateBuffered"
        @play="onPlay"
        @pause="onPause"
        @ended="onEnded"
        @waiting="isBuffering = true"
        @canplay="isBuffering = false; mediaErrorText = ''"
        @error="onMediaError"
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
        :class="{ 'pvp-sub-raised': floatingControls && controlsVisible }"
        :style="{ fontSize: subFontPx }"
      >
        <div v-for="(line, idx) in activeCues" :key="idx" class="pvp-sub-line">{{ line }}</div>
      </div>

      <!-- 缓冲 / 错误 / 暂停中央提示 -->
      <div v-if="mediaErrorText" class="pvp-center-badge pvp-center-error">{{ mediaErrorText }}</div>
      <div v-else-if="isBuffering" class="pvp-center-badge">⏳ 缓冲中...</div>
      <div v-else-if="!isPlaying && duration > 0" class="pvp-center-play" title="点击播放">▶</div>

      <!-- 隐藏文件选择器 -->
      <input
        ref="subtitleFileInput"
        type="file"
        accept=".vtt,.srt"
        style="display: none;"
        @change="addSubtitleFile"
      />

      <PlayerContextMenu
        ref="contextMenuRef"
        :visible="contextMenu.visible"
        :x="contextMenu.x"
        :y="contextMenu.y"
        :is-playing="isPlaying"
        :show-playlist-actions="Boolean(pageActions && fullscreenTargetId)"
        :has-selected-sub="Boolean(selectedSubPath)"
        :sub-size-label="subSizeLabel"
        :rotation-deg="rotationDeg"
        :mirror-h="mirrorH"
        :is-any-fullscreen="isAnyFullscreen"
        @toggle-play="ctxCall(togglePlay)"
        @prev="ctxEmit('prev')"
        @next="ctxEmit('next')"
        @toggle-playlist="ctxEmit('toggle-playlist')"
        @capture-frame="ctxCall(captureFrame)"
        @toggle-subtitles="ctxCall(toggleSubtitles)"
        @cycle-sub-size="ctxCall(cycleSubSize)"
        @sub-offset="(delta) => ctxCall(() => adjustSubOffset(delta))"
        @rotate="ctxCall(rotateStep)"
        @toggle-mirror="ctxCall(toggleMirror)"
        @open-settings="ctxOpenSettings"
        @toggle-fullscreen="ctxCall(toggleFullscreen)"
        @toggle-pip="ctxCall(togglePip)"
      />

      <PlayerSettingsPanel
        :open="settingsOpen"
        :shifted="isAnyFullscreen && playlistOpen"
        v-model:tab="settingsTab"
        :subtitles="allSubtitles"
        v-model:selected-sub-path="selectedSubPath"
        v-model:sub-size="subSize"
        :subtitle-offset="subtitleOffset"
        :audio-tracks="audioTracks"
        :video-info="videoInfo"
        :buffer-healthy="bufferHealthy"
        :volume="volume"
        :muted="effMuted"
        :title-text="title || src"
        :hdr-tags="hdrTags"
        :rotation-deg="rotationDeg"
        :mirror-h="mirrorH"
        v-model:aspect-mode="aspectMode"
        :loop-enabled="loopEnabled"
        :auto-hide-fullscreen-controls="autoHideFullscreenControls"
        :subtitle-meta="onlineSub.meta.value" :online-sub-auto-matching="onlineSub.autoMatching.value"
        :online-sub-searching="onlineSub.searching.value" :online-sub-downloading-url="onlineSub.downloadingUrl.value"
        :online-sub-results="onlineSub.results.value" :online-sub-error="onlineSub.searchError.value"
        :online-sub-query="onlineSub.searchQuery.value" :marked-hardsub="onlineSub.isMarkedHardsub()"
        @close="settingsOpen = false" @adjust-sub-offset="adjustSubOffset" @reset-sub-offset="subtitleOffset = 0"
        @pick-sub-file="subtitleFileInput?.click()" @update:online-sub-query="onlineSub.searchQuery.value = $event"
        @search-online-sub="onlineSub.runOnlineSearch($event)" @mount-online-sub="onlineSub.mountOnlineCandidate($event)"
        @toggle-hardsub="onlineSub.toggleHardsubMark()" @select-audio-track="selectAudioTrack"
        @volume-input="onVolumeInput" @toggle-mute="toggleMute" @rotate="rotateStep" @toggle-mirror="toggleMirror"
        @toggle-loop="toggleLoop" @toggle-auto-hide="toggleAutoHideFullscreenControls"
        @capture-frame="captureFrame" @show-shortcut-help="showShortcutHelp"
      />

      <div v-if="notice" class="pvp-notice">{{ notice }}</div>
    </div>

    <PlayerControlBar
      ref="controlBarRef"
      :visible="controlsVisible"
      :floating="floatingControls"
      :is-playing="isPlaying"
      :current-time="displayCurrentTime"
      :duration="displayDuration"
      :buffered-end="displayBufferedEnd"
      :volume="volume"
      :muted="effMuted"
      :playback-rate="playbackRate"
      :has-selected-sub="Boolean(selectedSubPath)"
      :show-nav-buttons="Boolean(pageActions && (fullscreenTargetId || mediaKind === 'movie'))"
      :show-playlist-button="Boolean(pageActions && fullscreenTargetId)"
      :show-theater-button="Boolean(showTheaterButton)"
      :theater-mode="Boolean(theaterMode)"
      :settings-open="settingsOpen"
      :is-any-fullscreen="isAnyFullscreen"
      @seek="seekAbsolute"
      @seeking-change="isSeeking = $event"
      @hover-change="controlsHovered = $event"
      @hold-controls="holdControls"
      @toggle-play="togglePlay"
      @prev="emit('prev')"
      @next="emit('next')"
      @toggle-mute="toggleMute"
      @volume-input="onVolumeInput"
      @select-speed="onSelectSpeed"
      @subtitle-click="onSubtitleButtonClick"
      @toggle-playlist="emit('toggle-playlist')"
      @toggle-theater="emit('toggle-theater')"
      @toggle-settings="settingsOpen = !settingsOpen"
      @toggle-pip="togglePip"
      @toggle-fullscreen="toggleFullscreen"
    />
  </div>
</template>

<style scoped>
.pvp-root { position: relative; display: flex; flex-direction: column; width: 100%; max-width: max(480px, calc(var(--pvp-max-h, 76vh) * var(--pvp-aspect, 1.7778))); margin: 0 auto; background: #000; border-radius: 10px; overflow: hidden; border: 1px solid var(--ui-border); isolation: isolate; outline: none; user-select: none; }
.pvp-root.pvp-fullscreen { max-width: none; height: 100%; border: none; border-radius: 0; }
.pvp-root.pvp-cursor-hidden, .pvp-root.pvp-cursor-hidden .pvp-stage, .pvp-root.pvp-cursor-hidden .pvp-video { cursor: none !important; }
.pvp-root.pvp-web-fullscreen { position: fixed; inset: 0; z-index: 9999; width: 100vw; height: 100vh; max-width: none; }
.pvp-stage { position: relative; width: 100%; height: auto; aspect-ratio: var(--pvp-aspect, 16 / 9); max-height: var(--pvp-max-h, 76vh); min-height: 220px; background: #000; overflow: hidden; display: flex; align-items: center; justify-content: center; cursor: pointer; }
.pvp-root.pvp-fullscreen .pvp-stage { flex: 1; min-height: 0; height: auto; max-height: none; aspect-ratio: auto; }

.pvp-video { width: 100%; height: 100%; display: block; position: relative; z-index: 1; transition: transform 0.2s ease; }

/* 隐藏浏览器默认 ::cue 字幕，改由下方自定义 DOM 叠层渲染以便随设置动态缩放 */
.pvp-video::cue {
  color: transparent;
  background: transparent;
}

.pvp-sub-overlay { position: absolute; left: 5%; right: 5%; bottom: 24px; z-index: 12; pointer-events: none; display: flex; flex-direction: column; align-items: center; gap: 4px; text-align: center; transition: bottom 0.16s ease; }

.pvp-sub-overlay.pvp-sub-raised {
  bottom: 78px;
}

.pvp-sub-line { display: inline-block; padding: 2px 10px; border-radius: 4px; color: #fff; line-height: 1.38; font-weight: 600; background: rgba(0, 0, 0, 0.52); text-shadow:
    0 1px 3px rgba(0, 0, 0, 0.95),
    0 0 8px rgba(0, 0, 0, 0.85); }

.pvp-center-play { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); z-index: 14; width: 62px; height: 62px; border-radius: 999px; background: rgba(12, 16, 24, 0.72); border: 1.5px solid rgba(255, 255, 255, 0.35); color: #fff; font-size: 24px; display: flex; align-items: center; justify-content: center; padding-left: 4px; pointer-events: none; box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55); }

.pvp-center-badge { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); z-index: 14; padding: 8px 14px; border-radius: 999px; background: rgba(12, 16, 24, 0.82); color: #fff; font-size: 13px; pointer-events: none; }
.pvp-center-error {
  border-radius: 10px; max-width: min(520px, 90%); line-height: 1.5; text-align: center;
  border: 1px solid var(--danger, #e07068); background: rgba(20, 12, 14, 0.9);
}

.pvp-notice { position: absolute; left: 50%; top: 22px; transform: translateX(-50%); z-index: 25; max-width: 92%; padding: 6px 12px; border-radius: 999px; background: rgba(9, 13, 20, 0.86); border: 1px solid rgba(148, 163, 184, 0.3); color: var(--ui-text-bright); font-size: 12px; line-height: 1.4; text-align: center; pointer-events: none; }
</style>

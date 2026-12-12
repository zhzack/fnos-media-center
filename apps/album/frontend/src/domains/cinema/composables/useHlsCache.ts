import { computed, onBeforeUnmount, ref, type ComputedRef } from 'vue';
import { movieApi } from '../../../api/movieApi';

export type HlsState = 'off' | 'building' | 'ready' | 'failed';
export type DecodePref = 'auto' | 'passthrough' | 'compatible';

export const DECODE_PREF_KEY = 'spatial_album_decode_pref';

export function readDecodePref(): DecodePref {
  try {
    const v = localStorage.getItem(DECODE_PREF_KEY);
    return v === 'passthrough' || v === 'compatible' || v === 'auto' ? v : 'auto';
  } catch {
    return 'auto';
  }
}

/**
 * Disk-backed HLS cache lifecycle for the movie player.
 *
 * When a stream needs remux/transcode we ask the backend to build an HLS cache
 * in the background. While it builds, playback continues on the legacy
 * live-remux stream; once ready the src switches to the cached manifest, so
 * seeks become native hls.js fragment fetches instead of re-running ffmpeg.
 *
 * The decode preference is persisted per device: Safari can pass HEVC through,
 * Windows Chrome often cannot — remembering the choice removes the per-video
 * "音轨/解码" dance on mixed-device setups.
 */
export function useHlsCache(opts: {
  movieId: () => number;
  episodeIndex: () => number;
  audio: () => number;
  needsTransform: ComputedRef<boolean>;
  currentSec: () => number;
  onReady?: () => void;
  onFailed?: (error: string) => void;
}) {
  const hlsState = ref<HlsState>('off');
  const hlsPlaylistUrl = ref('');
  const hlsKey = ref('');
  const hlsProgressNote = ref('');
  const hlsResumeSec = ref(0);
  const decodePref = ref<DecodePref>(readDecodePref());

  let hlsPollTimer: ReturnType<typeof setTimeout> | null = null;
  let hlsPollToken = 0;

  const isHls = computed(
    () => opts.needsTransform.value && hlsState.value === 'ready' && Boolean(hlsPlaylistUrl.value)
  );

  function setDecodePref(pref: DecodePref) {
    decodePref.value = pref;
    try { localStorage.setItem(DECODE_PREF_KEY, pref); } catch { /* storage disabled */ }
  }

  function stopHlsPolling() {
    hlsPollToken += 1;
    if (hlsPollTimer !== null) {
      clearTimeout(hlsPollTimer);
      hlsPollTimer = null;
    }
  }

  function resetHls() {
    stopHlsPolling();
    hlsState.value = 'off';
    hlsPlaylistUrl.value = '';
    hlsKey.value = '';
    hlsProgressNote.value = '';
    hlsResumeSec.value = 0;
  }

  async function pollHlsStatus(profile: 'passthrough' | 'transcode', token: number) {
    if (token !== hlsPollToken || !opts.needsTransform.value) return;
    try {
      const res = await movieApi.getHlsStatus(opts.movieId(), {
        index: opts.episodeIndex(),
        audio: opts.audio(),
        profile,
      });
      if (token !== hlsPollToken || !opts.needsTransform.value) return;
      if (res.ready) {
        hlsResumeSec.value = Math.max(0, Math.floor(opts.currentSec() || 0));
        hlsState.value = 'ready';
        hlsKey.value = res.key;
        hlsPlaylistUrl.value = res.playlist_url;
        hlsProgressNote.value = '';
        stopHlsPolling();
        opts.onReady?.();
        return;
      }
      if (res.state === 'failed') {
        hlsState.value = 'failed';
        hlsProgressNote.value = res.error || '缓存生成失败';
        stopHlsPolling();
        opts.onFailed?.('流畅缓存生成失败，将继续使用实时转码播放');
        return;
      }
      hlsState.value = 'building';
      hlsProgressNote.value = '后台生成流畅缓存中（首播可直接观看，转好后拖动进度条会更快）';
      hlsPollTimer = setTimeout(() => void pollHlsStatus(profile, token), 4000);
    } catch {
      if (token === hlsPollToken) {
        hlsState.value = 'failed';
        stopHlsPolling();
      }
    }
  }

  function startHlsCache(profile: 'passthrough' | 'transcode') {
    stopHlsPolling();
    hlsState.value = 'building';
    hlsPlaylistUrl.value = '';
    hlsProgressNote.value = '后台生成流畅缓存中…';
    const token = hlsPollToken;
    // Check immediately: a pre-warmed cache must turn into HLS src on the first
    // status call instead of spending 1.2s on the live-remux (re-encode) path.
    void pollHlsStatus(profile, token);
  }

  onBeforeUnmount(stopHlsPolling);

  return {
    hlsState,
    hlsPlaylistUrl,
    hlsKey,
    hlsProgressNote,
    hlsResumeSec,
    decodePref,
    isHls,
    setDecodePref,
    startHlsCache,
    stopHlsPolling,
    resetHls,
  };
}

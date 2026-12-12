import { movieApi } from '../../../api/movieApi';
import type { MovieItem, MovieMediaInfo } from '../../../types';
import { readDecodePref, type DecodePref } from './useHlsCache';

export type HlsProfile = 'passthrough' | 'transcode';

// One cache key per (movie, episode, profile). Prewarm is silent and idempotent:
// the backend dedups in-flight ffmpeg jobs, this map avoids extra API traffic.
const INFLIGHT = new Map<string, Promise<void>>();
const LOOKUP = new Map<string, Promise<void>>();
const TIMERS = new Map<string, ReturnType<typeof setTimeout>>();
const WARMED = new Set<string>();
const PREWARM_DELAY_MS = 1000; // avoid starting jobs while the user just scrolls past a detail page

function nativeHevc10(): boolean {
  if (typeof document === 'undefined') return true;
  const v = document.createElement('video');
  return Boolean(
    v.canPlayType('video/mp4; codecs="hev1.2.4.L120.B0"') ||
    v.canPlayType('video/mp4; codecs="hvc1.2.4.L120.B0"')
  );
}

/**
 * Mirror of MoviePlayerPage's auto-downgrade rules so the prewarm builds the
 * exact cache the player will ask for (same key, no rebuild on first play).
 * Returns null when the browser can play the file directly.
 */
export function chooseHlsProfile(
  mi: MovieMediaInfo | null | undefined,
  pref: DecodePref = readDecodePref(),
  hevc10Native: boolean = nativeHevc10()
): HlsProfile | null {
  const v = mi?.video;
  if (!mi || !mi.exists || !v) return null;
  if (!mi.duration_sec && !mi.file_size) return null; // unfinished/placeholder file

  const codec = String(v.codec || '');
  const isMkv = /MKV/i.test(mi.container || '');
  const isHevc = /hevc|h265/i.test(codec);
  const isHevc10 = Boolean(isHevc && ((v.bit_depth || 8) >= 10 || /main\s*10/i.test(v.profile || '') || /10/i.test(v.pix_fmt || '')));
  const isDv = /dv|dolby/i.test(v.dynamic_range || '');
  const unsafe = isDv || (isHevc10 && (isMkv || !hevc10Native)) || /vc1|mpeg2|mpeg4|wmv/i.test(codec);
  const audioRemux = Boolean((mi.audio_tracks || [])[0]?.needs_remux || mi.audio?.needs_remux);
  const mkvHevc = isMkv && isHevc;

  if (pref === 'compatible') return unsafe || isHevc ? 'transcode' : (audioRemux || mkvHevc ? 'passthrough' : null);
  if (pref === 'passthrough') return audioRemux || mkvHevc ? 'passthrough' : null;
  return unsafe ? 'transcode' : (audioRemux || mkvHevc ? 'passthrough' : null);
}

/** Trigger (or join) a background HLS build before the user presses play. */
export function prewarmHls(
  movieId: number,
  episodeIndex: number,
  mi: MovieMediaInfo | null | undefined,
  pref: DecodePref = readDecodePref(),
  hevc10Native?: boolean
): Promise<void> {
  const profile = chooseHlsProfile(mi, pref, hevc10Native);
  if (!profile || movieId <= 0) return Promise.resolve();
  const key = `${movieId}:${episodeIndex}:${profile}`;
  if (WARMED.has(key)) return Promise.resolve();
  const running = INFLIGHT.get(key);
  if (running) return running;

  // No force=true: a warm/in-flight cache is always reused, never rebuilt.
  const task = new Promise<void>((resolve) => {
    const timer = setTimeout(() => {
      TIMERS.delete(key);
      movieApi.getHlsStatus(movieId, { index: episodeIndex, profile })
        .then((res) => { if (res.ready || res.state === 'building') WARMED.add(key); })
        .catch(() => { /* best-effort: playback keeps its normal fallback */ })
        .then(() => resolve());
    }, PREWARM_DELAY_MS);
    TIMERS.set(key, timer);
  }).finally(() => INFLIGHT.delete(key));
  INFLIGHT.set(key, task);
  return task;
}

/** Convenience entry used on movie open: fetches media info only when needed. */
export function prewarmHlsForMovie(movie: MovieItem, episodeIndex: number, mi?: MovieMediaInfo | null): Promise<void> {
  if (!movie || movie.movie_id <= 0 || movie.source_mode === 'online') return Promise.resolve();
  if (!movie.videos?.[episodeIndex]) return Promise.resolve();
  if (mi !== undefined) return prewarmHls(movie.movie_id, episodeIndex, mi);

  const lookupKey = `${movie.movie_id}:${episodeIndex}`;
  const running = LOOKUP.get(lookupKey);
  if (running) return running;
  const task = movieApi.getMovieMediaInfo(movie.movie_id, episodeIndex)
    .then((res) => prewarmHls(movie.movie_id, episodeIndex, res?.mediainfo))
    .catch(() => {})
    .finally(() => LOOKUP.delete(lookupKey));
  LOOKUP.set(lookupKey, task);
  return task;
}

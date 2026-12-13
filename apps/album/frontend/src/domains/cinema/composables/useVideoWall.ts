import { computed, ref } from 'vue';
import type { MovieItem } from '../../../types';

/** One tile on the video wall. Snapshot fields are persisted so a reload can
 *  restore the grid without re-querying the catalog for every slot. */
export interface WallSlot {
  id: string;
  movieId: number;
  epIdx: number;
  title: string;
  epName: string;
  poster: string;
  videoPath: string;
  durationSec: number;
  /** Episode list captured at add time, so switching episodes never depends on
   *  whether the movie still happens to be in the picker's recent list. */
  episodes: { name: string; path: string }[];
}

export const MAX_WALL_TILES = 4;
const STORAGE_KEY = 'spatial_album_video_wall_v1';

function readStored(): WallSlot[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as WallSlot[];
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((s) => s && typeof s.movieId === 'number' && s.movieId > 0)
      .slice(0, MAX_WALL_TILES)
      .map((s) => ({ ...s, episodes: Array.isArray(s.episodes) ? s.episodes : [] }));
  } catch {
    return [];
  }
}

function writeStored(items: WallSlot[]) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(items));
  } catch {
    /* storage disabled: the wall still works for this session */
  }
}

// Module-level so switching tabs away and back keeps the same grid alive.
const slots = ref<WallSlot[]>(readStored());
const activeId = ref<string>(slots.value[0]?.id ?? '');
const notice = ref('');

function persist() {
  writeStored(slots.value.map((s) => ({ ...s })));
}

function nextId(): string {
  return `w${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
}

function slotFromMovie(movie: MovieItem, epIdx: number): WallSlot {
  const ep = movie.videos?.[epIdx];
  return {
    id: nextId(),
    movieId: movie.movie_id,
    epIdx,
    title: movie.title || movie.original_title || `#${movie.movie_id}`,
    epName: (movie.episode_count || 0) > 1 ? String(ep?.name || '') : '',
    poster: movie.poster_url || '',
    videoPath: ep?.path || movie.watch?.video_path || '',
    durationSec: Number(movie.watch?.duration_sec || 0),
    episodes: (movie.videos || []).map((v) => ({ name: String(v.name || ''), path: String(v.path || '') })),
  };
}

/** Add a movie/episode to the wall. Returns the slot, or null when full. */
function addSlot(movie: MovieItem, epIdx = 0): WallSlot | null {
  if (!movie || movie.movie_id <= 0) {
    notice.value = '在线播放暂不支持加入视频墙，请先下载到本地';
    return null;
  }
  const dup = slots.value.find((s) => s.movieId === movie.movie_id && s.epIdx === epIdx);
  if (dup) {
    activeId.value = dup.id;
    return dup;
  }
  if (slots.value.length >= MAX_WALL_TILES) {
    notice.value = `最多同时播放 ${MAX_WALL_TILES} 路，先关掉一格再加`;
    return null;
  }
  const slot = slotFromMovie(movie, epIdx);
  slots.value = [...slots.value, slot];
  activeId.value = slot.id;
  notice.value = '';
  persist();
  return slot;
}

function removeSlot(id: string) {
  slots.value = slots.value.filter((s) => s.id !== id);
  if (activeId.value === id) activeId.value = slots.value[0]?.id ?? '';
  persist();
}

function clearSlots() {
  slots.value = [];
  activeId.value = '';
  persist();
}

function setEpisode(id: string, epIdx: number, ep?: { name?: string; path?: string }) {
  const slot = slots.value.find((s) => s.id === id);
  if (!slot) return;
  slot.epIdx = epIdx;
  slot.epName = ep?.name ? String(ep.name) : '';
  slot.videoPath = ep?.path ? String(ep.path) : slot.videoPath;
  persist();
}

function activate(id: string) {
  activeId.value = id;
}

/** Move a tile to another grid position (drag & drop on the wall). */
function moveSlot(from: number, to: number) {
  const list = slots.value;
  if (from === to || from < 0 || to < 0 || from >= list.length || to >= list.length) return;
  const next = [...list];
  const [moved] = next.splice(from, 1);
  next.splice(to, 0, moved);
  slots.value = next;
  persist();
}

const canAdd = computed(() => slots.value.length < MAX_WALL_TILES);
const tileCount = computed(() => slots.value.length);

/** How many tiles may run a live transcode at once. The NAS has 4 cores and a
 *  live remux+transcode is ~1 core each; beyond this the whole wall stutters,
 *  so extra tiles wait for the disk cache instead. Direct-play and passthrough
 *  tiles are not limited (they are Range reads / stream copy). */
export const MAX_LIVE_TRANSCODES = 2;
let liveTranscodes = 0;

export function acquireLiveTranscode(): boolean {
  if (liveTranscodes >= MAX_LIVE_TRANSCODES) return false;
  liveTranscodes += 1;
  return true;
}

export function releaseLiveTranscode() {
  if (liveTranscodes > 0) liveTranscodes -= 1;
}

export function liveTranscodeCount(): number {
  return liveTranscodes;
}

export function useVideoWall() {
  return {
    slots,
    activeId,
    notice,
    canAdd,
    tileCount,
    addSlot,
    removeSlot,
    clearSlots,
    setEpisode,
    moveSlot,
    activate,
  };
}

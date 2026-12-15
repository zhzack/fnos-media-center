import { computed, ref } from 'vue';
import type { MovieItem } from '../../../types';
import { useToast } from '../../../composables/useToast';
import {
  layoutFor,
  leafCount,
  leafIds,
  preferredDir,
  removeLeaf,
  setBarRatio,
  splitLeaf,
  swapLeaves,
  type LayoutNode,
  type LayoutPreset,
} from './useWallLayout';

/** One pane of the player's split view. Snapshot fields are persisted so a
 *  reload can restore the panes without re-querying the catalog. */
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
  /** Bumped when a drag replaces this pane's film. The tile is keyed by it so a
   *  replacement remounts the player instead of leaving the old stream running. */
  rev?: number;
}

/** The pane that hosts the page's real player. It is never removed: closing the
 *  last extra pane simply returns the player to full width. */
export const MAIN_SLOT_ID = 'main';

const PRESET_STORAGE_KEY = 'spatial_album_player_split_preset_v1';
const LEGACY_STORAGE_KEY = 'spatial_album_player_split_v2';
const VALID_PRESETS: LayoutPreset[] = ['auto', 'grid', 'leftBig', 'topBig', 'rows', 'columns'];

function getStorage(): Storage | null {
  try {
    return typeof globalThis !== 'undefined' && 'localStorage' in globalThis ? globalThis.localStorage : null;
  } catch {
    return null;
  }
}

function readStoredPreset(): LayoutPreset {
  const store = getStorage();
  if (!store) return 'auto';
  try {
    const saved = store.getItem(PRESET_STORAGE_KEY) as LayoutPreset | null;
    if (saved && VALID_PRESETS.includes(saved)) return saved;
    // One-time migration: preserve layout preset preference, drop stale split slots
    const legacyRaw = store.getItem(LEGACY_STORAGE_KEY);
    if (legacyRaw) {
      store.removeItem(LEGACY_STORAGE_KEY);
      const parsed = JSON.parse(legacyRaw) as { preset?: LayoutPreset };
      if (parsed?.preset && VALID_PRESETS.includes(parsed.preset)) {
        store.setItem(PRESET_STORAGE_KEY, parsed.preset);
        return parsed.preset;
      }
    }
  } catch {
    /* ignore storage errors */
  }
  return 'auto';
}

// Split panes are session-scoped (memory only): exiting playback or reloading
// must never resurrect old split windows when opening a new movie.
const slots = ref<WallSlot[]>([]);
const tree = ref<LayoutNode>({ kind: 'leaf', slotId: MAIN_SLOT_ID });
const preset = ref<LayoutPreset>(readStoredPreset());
/** True once the user resized a divider or picked a preset by hand: from then on
 *  adding a pane splits the focused one instead of re-flowing the whole wall. */
const manual = ref(false);
const activeId = ref<string>(MAIN_SLOT_ID);
/** One pane temporarily filling the whole area. Memory only: a reload must not
 *  leave three panes hidden because of a gesture the user has forgotten. */
const soloId = ref('');
const notice = ref('');
/** Pixel aspect per pane, reported by each tile once its mediainfo lands. */
const aspects = ref<Record<string, number>>({ [MAIN_SLOT_ID]: 16 / 9 });
/** Aspect of the whole playback area, measured by the host. */
const boxAspect = ref(16 / 9);

function persistPreset() {
  const store = getStorage();
  if (!store) return;
  try {
    store.setItem(PRESET_STORAGE_KEY, preset.value);
  } catch {
    /* storage disabled: the split still works for this session */
  }
}

function allIds(): string[] {
  return [MAIN_SLOT_ID, ...slots.value.map((s) => s.id)];
}

function reflow() {
  tree.value = layoutFor(manual.value ? 'grid' : preset.value, allIds(), aspects.value, boxAspect.value);
}

/** Keep the persisted tree honest: a slot list and a tree that drifted apart
 *  (older payload, a crashed write) would render orphan panes. */
function ensureTree() {
  const expected = allIds();
  const current = leafIds(tree.value);
  const consistent =
    current.length === expected.length &&
    current.includes(MAIN_SLOT_ID) &&
    expected.every((id) => current.includes(id));
  if (!consistent) reflow();
}

ensureTree();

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

/** Add a movie/episode as an extra pane next to the player. */
function addSlot(movie: MovieItem, epIdx = 0): WallSlot | null {
  if (!movie || movie.movie_id <= 0) {
    notice.value = '在线播放暂不支持分屏，请先把片子下载到本地';
    return null;
  }
  const dup = slots.value.find((s) => s.movieId === movie.movie_id && s.epIdx === epIdx);
  if (dup) {
    activeId.value = dup.id;
    return dup;
  }
  const slot = slotFromMovie(movie, epIdx);
  slots.value = [...slots.value, slot];
  aspects.value = { ...aspects.value, [slot.id]: 16 / 9 };
  if (manual.value) {
    const focus = activeId.value || MAIN_SLOT_ID;
    tree.value = splitLeaf(tree.value, focus, preferredDir(boxAspect.value, aspects.value[focus] || 16 / 9), slot.id, 0.5);
  } else {
    tree.value = layoutFor(preset.value, allIds(), aspects.value, boxAspect.value);
  }
  activeId.value = slot.id;
  notice.value = '';
  return slot;
}

/** Swap the film inside one pane, keeping its slot id — and therefore its place
 *  in the tree — so a drop replaces what is playing instead of reshaping the
 *  wall. `rev` forces the tile to remount: a new movie must not reuse the old
 *  player, its HLS attachment or its cached permit. */
function replaceSlot(id: string, movie: MovieItem, epIdx = 0): WallSlot | null {
  const at = slots.value.findIndex((s) => s.id === id);
  if (at < 0) return null;
  if (!movie || movie.movie_id <= 0) {
    notice.value = '在线播放暂不支持分屏，请先把片子下载到本地';
    return null;
  }
  const next: WallSlot = { ...slotFromMovie(movie, epIdx), id, rev: (slots.value[at].rev || 0) + 1 };
  slots.value = slots.value.map((s, i) => (i === at ? next : s));
  aspects.value = { ...aspects.value, [id]: 16 / 9 };
  activeId.value = id;
  notice.value = '';
  if (!manual.value) tree.value = layoutFor(preset.value, allIds(), aspects.value, boxAspect.value);
  return next;
}

function removeSlot(id: string) {
  if (id === MAIN_SLOT_ID) return;
  // Removing the soloed pane must not leave the wall pointing at a dead slot:
  // every cell would then fail the v-show test and the area would go black.
  if (soloId.value === id) soloId.value = '';
  slots.value = slots.value.filter((s) => s.id !== id);
  tree.value = removeLeaf(tree.value, id);
  if (leafCount(tree.value) <= 1) {
    tree.value = { kind: 'leaf', slotId: MAIN_SLOT_ID };
    manual.value = false;
    soloId.value = '';
  }
  if (activeId.value === id) activeId.value = MAIN_SLOT_ID;
}

function clearSlots() {
  soloId.value = '';
  slots.value = [];
  tree.value = { kind: 'leaf', slotId: MAIN_SLOT_ID };
  activeId.value = MAIN_SLOT_ID;
  manual.value = false;
  notice.value = '';
}

/** Exit playback / leave movie session: always drop extra split panes so the
 *  next movie opens cleanly in single-screen mode. */
export function resetSessionSplit() {
  clearSlots();
}

/** Single-screen playback double-clicks into fullscreen; split-screen playback
 *  double-clicks to solo/restore the clicked pane. */
export function resolveDblclickMode(split: boolean): 'fullscreen' | 'solo' {
  return split ? 'solo' : 'fullscreen';
}

function setEpisode(id: string, epIdx: number, ep?: { name?: string; path?: string }) {
  const slot = slots.value.find((s) => s.id === id);
  if (!slot) return;
  slot.epIdx = epIdx;
  slot.epName = ep?.name ? String(ep.name) : '';
  slot.videoPath = ep?.path ? String(ep.path) : slot.videoPath;
}

function activate(id: string) {
  activeId.value = id;
}

/** Double-click on any pane: that pane fills the area, the others stay mounted
 *  (and playing) behind it, so restoring is instant and loses no buffered data. */
export function toggleSolo(id: string) {
  // One pane filling the box is just the normal single view: nothing to toggle.
  if (!isSplit.value) return;
  soloId.value = soloId.value === id ? '' : id;
  activeId.value = id;
}

export function clearSolo() {
  soloId.value = '';
}

/** Divider dragged: lock the user's proportions and stop auto re-flowing. */
function setSplitRatio(key: string, ratio: number) {
  tree.value = setBarRatio(tree.value, key, ratio);
  manual.value = true;
}

/** Swap the payload of two panes, keeping the layout shape (drag a pane onto
 *  another). Players are keyed by slot id, so both keep playing. Swapping is a
 *  deliberate layout edit, so it also pins the shape: an auto re-flow on the next
 *  aspect report would otherwise put both films right back where they were. */
function moveSlot(fromId: string, toId: string) {
  tree.value = swapLeaves(tree.value, fromId, toId);
  manual.value = true;
}

function applyPreset(next: LayoutPreset) {
  preset.value = next;
  manual.value = next !== 'auto';
  tree.value = layoutFor(next, allIds(), aspects.value, boxAspect.value);
  persistPreset();
}

/** Re-run the letterbox scorer, e.g. after the window changed shape. */
function autoFill() {
  preset.value = 'auto';
  manual.value = false;
  tree.value = layoutFor('auto', allIds(), aspects.value, boxAspect.value);
  persistPreset();
}

export function setAspect(slotId: string, aspect: number) {
  if (!Number.isFinite(aspect) || aspect <= 0) return;
  const prev = aspects.value[slotId];
  if (prev && Math.abs(prev - aspect) < 0.02) return;
  aspects.value = { ...aspects.value, [slotId]: aspect };
  if (!manual.value) tree.value = layoutFor(preset.value, allIds(), aspects.value, boxAspect.value);
}

export function setBoxAspect(aspect: number) {
  if (!Number.isFinite(aspect) || aspect <= 0) return;
  if (Math.abs(boxAspect.value - aspect) < 0.02) return;
  boxAspect.value = aspect;
  if (!manual.value) tree.value = layoutFor(preset.value, allIds(), aspects.value, boxAspect.value);
}

const canAdd = computed(() => true);
const tileCount = computed(() => slots.value.length);
const isSplit = computed(() => leafCount(tree.value) > 1);

// The wall-wide play/pause switch lives in its own module: it is shared by the
// player component and the panes, so it must not drag the wall store along.
import { allPaused, setAllPaused } from './usePaneControl';
export * from './usePaneControl';

/**
 * Add a title from anywhere in the app (catalog card, detail page) and report
 * the outcome inline: the caller stays on the catalog page, so a toast is the
 * only feedback it can give. The player picks the panes up when it opens.
 */
export function addMovieToWall(movie: MovieItem, epIdx = 0): boolean {
  const before = slots.value.length;
  const slot = addSlot(movie, epIdx);
  const { showToast } = useToast();
  if (!slot) {
    showToast(notice.value || '加入分屏失败', 'warn');
    return false;
  }
  showToast(
    slots.value.length > before ? `已加入分屏：${slot.title}` : `这一集已在分屏里：${slot.title}`,
    slots.value.length > before ? 'ok' : 'info'
  );
  return true;
}

/** How many panes may run a live transcode at once. Each live remux+transcode
 *  used ~1 core while software-encoded; VAAPI encoding dropped it to ~0.9 core
 *  for the whole wall, so the pane count is not limited — overflow panes wait
 *  for the disk cache instead of spawning another ffmpeg. */
export const MAX_LIVE_TRANSCODES = 4;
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
    tree,
    preset,
    manual,
    activeId,
    soloId,
    notice,
    aspects,
    boxAspect,
    canAdd,
    tileCount,
    isSplit,
    allPaused,
    setAllPaused,
    addSlot,
    replaceSlot,
    removeSlot,
    clearSlots,
    resetSessionSplit,
    resolveDblclickMode,
    setEpisode,
    moveSlot,
    activate,
    toggleSolo,
    clearSolo,
    setSplitRatio,
    applyPreset,
    autoFill,
    setAspect,
    setBoxAspect,
  };
}

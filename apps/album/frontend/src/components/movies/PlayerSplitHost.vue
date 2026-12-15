<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, provide, ref, watch } from 'vue';
import PlayerDropHint from './PlayerDropHint.vue';
import WallPanePlayer from './WallPanePlayer.vue';
import WallPicker from './WallPicker.vue';
import { flatten, type LayoutPreset, type LeafRect, type SplitBar } from '../../domains/cinema/composables/useWallLayout';
import {
  MAIN_SLOT_ID,
  SPLIT_CHROME,
  SPLIT_PANE_BUS,
  audibleIds,
  registerPaneControl, setAspect, setBoxAspect, unregisterPaneControl, useVideoWall,
} from '../../domains/cinema/composables/useVideoWall';
import { useSplitDrop } from '../../domains/cinema/composables/useSplitDrop';
import { useWallPicker } from '../../domains/cinema/composables/useWallPicker';

const props = defineProps<{ mainAspect?: number }>();
const emit = defineEmits<{
  (e: 'update:mainKeyboard', value: boolean): void;
  (e: 'close-main', slotId: string): void;
}>();

const {
  slots,
  tree,
  preset,
  notice,
  activeId,
  soloId,
  isSplit,
  tileCount,
  addSlot,
  replaceSlot,
  removeSlot,
  clearSlots,
  moveSlot,
  toggleSolo,
  clearSolo,
  setSplitRatio,
  applyPreset,
  autoFill,
  allPaused,
  setAllPaused,
} = useVideoWall();

// The page's player comes through the `primary` slot, so let it register here.
provide(SPLIT_PANE_BUS, {
  register: (ctl) => registerPaneControl(MAIN_SLOT_ID, ctl),
  unregister: () => unregisterPaneControl(MAIN_SLOT_ID),
});
// The film page always floats its bar, split or not: a docked bar that never
// fades reads as a different player from the panes beside it.
provide(SPLIT_CHROME, computed(() => true));

const rootRef = ref<HTMLElement | null>(null);
const layout = computed(() => flatten(tree.value));
const bars = computed(() => layout.value.bars);
/** The solo pane keeps its slot id but takes the whole box; the rest are hidden
 *  with v-show, so they stay mounted and keep their buffers instead of reloading
 *  the moment the user restores the layout. */
const rects = computed(() =>
  soloId.value
    ? layout.value.rects.map((r) => (r.slotId === soloId.value ? { ...r, x: 0, y: 0, w: 1, h: 1 } : r))
    : layout.value.rects
);
const fsActive = ref(false);
/** A pane may never be squeezed below this, otherwise its controls are unusable. */
const MIN_PANE_PX = 110;

const byId = computed<Record<string, (typeof slots.value)[number]>>(() =>
  Object.fromEntries(slots.value.map((s) => [s.id, s]))
);
const orderedIds = computed(() => [MAIN_SLOT_ID, ...slots.value.map((s) => s.id)]);

/** Closing the first tile cannot just drop it: the main area is the page's own
 *  player, so one of the other films has to take the stage. Prefer the focused
 *  pane, otherwise the first extra one, which is what the eye expects. */
function closeMainPane() {
  const next = activeId.value !== MAIN_SLOT_ID ? activeId.value : orderedIds.value[1];
  if (next) emit('close-main', next);
}

function cellStyle(r: LeafRect) {
  // A single pane must stay in normal flow: an absolutely positioned cell has no
  // intrinsic height, so the player would collapse to zero before the first split.
  if (!isSplit.value) return {};
  return {
    left: `${r.x * 100}%`,
    top: `${r.y * 100}%`,
    width: `${r.w * 100}%`,
    height: `${r.h * 100}%`,
  };
}

function barStyle(bar: SplitBar) {
  return {
    left: `${bar.x * 100}%`,
    top: `${bar.y * 100}%`,
    width: bar.dir === 'h' ? undefined : `${bar.w * 100}%`,
    height: bar.dir === 'h' ? `${bar.h * 100}%` : undefined,
  };
}

// --- divider dragging -------------------------------------------------------
const dragKey = ref('');
const dragDir = ref<'h' | 'v'>('h');
let dragArea: { x: number; y: number; w: number; h: number } | null = null;
let rootBox: DOMRect | null = null;

function onBarDown(ev: PointerEvent, bar: SplitBar) {
  dragKey.value = bar.key;
  dragDir.value = bar.dir;
  dragArea = bar.area;
  rootBox = rootRef.value?.getBoundingClientRect() ?? null;
  ev.preventDefault();
  ev.stopPropagation();
  // Listen on the window: the divider is only 10px wide, so a fast drag leaves
  // the element. Element-level pointer capture is not enough (and throws for
  // synthetic pointer events), which silently killed the drag.
  window.addEventListener('pointermove', onBarMove);
  window.addEventListener('pointerup', onBarUp);
  window.addEventListener('pointercancel', onBarUp);
}

function onBarMove(ev: PointerEvent) {
  if (!dragKey.value || !dragArea || !rootBox) return;
  const area = dragArea;
  const along = dragDir.value === 'h' ? rootBox.width : rootBox.height;
  if (!(along > 0)) return;
  const pointer =
    dragDir.value === 'h'
      ? (ev.clientX - rootBox.left) / rootBox.width
      : (ev.clientY - rootBox.top) / rootBox.height;
  const start = dragDir.value === 'h' ? area.x : area.y;
  const span = (dragDir.value === 'h' ? area.w : area.h) * along;
  if (!(span > 0)) return;
  const minRatio = Math.min(0.4, MIN_PANE_PX / span);
  const ratio = Math.min(1 - minRatio, Math.max(minRatio, ((pointer - start) * along) / span));
  setSplitRatio(dragKey.value, ratio);
}

function onBarUp() {
  if (!dragKey.value) return;
  dragKey.value = '';
  dragArea = null;
  window.removeEventListener('pointermove', onBarMove);
  window.removeEventListener('pointerup', onBarUp);
  window.removeEventListener('pointercancel', onBarUp);
}

// --- adding panes -----------------------------------------------------------
const {
  open: pickerOpen,
  query: pickerQuery,
  items: pickerItems,
  loading: pickerLoading,
  search: pickerSearch,
  openPicker,
  pick: pickMovie,
} = useWallPicker((movie) => addSlot(movie, 0));

// Dropping a playlist row on a side pane replaces that pane; the main pane (and
// Shift) add a new one. Dragging a pane by its badge trades two panes' places.
// Visual answer lives in PlayerDropHint.
const {
  visible: dropVisible,
  mode: dropMode,
  targetId: dropTargetId,
  paneFrom,
  targetRect: dropRect,
  badgePointerDown,
  onDragOver,
  onDragEnter,
  onDragLeave,
  onDrop,
} = useSplitDrop({
  rootRef,
  rects: () => rects.value,
  mainId: MAIN_SLOT_ID,
  add: (movie, epIdx) => addSlot(movie, epIdx),
  replace: (slotId, movie, epIdx) => replaceSlot(slotId, movie, epIdx),
  swap: (fromId, toId) => moveSlot(fromId, toId),
  fail: (msg) => (notice.value = msg),
});

// --- focus & keyboard -------------------------------------------------------
/** Typing in the search box must never reach the players. */
function isTypingTarget(target: EventTarget | null): boolean {
  const el = target as HTMLElement | null;
  if (!el) return false;
  return ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName) || el.isContentEditable;
}

function onHotkey(ev: KeyboardEvent) {
  if (isTypingTarget(ev.target)) return;
  if (ev.key === 'Escape' && soloId.value && !document.fullscreenElement) {
    // Escape normally means "back to the details page" on this screen, so the
    // solo exit has to consume the key before the page-level handler sees it.
    ev.preventDefault();
    ev.stopImmediatePropagation();
    clearSolo();
    return;
  }
  // Shift+Space is the wall switch: every pane, the main one included.
  if (ev.shiftKey && ev.code === 'Space') {
    ev.preventDefault();
    setAllPaused(!allPaused.value);
    return;
  }
  const n = Number(ev.key);
  if (!Number.isInteger(n) || n < 1) return;
  const id = orderedIds.value[n - 1];
  if (!id) return;
  ev.preventDefault();
  activate(id);
}

function activate(id: string) {
  activeId.value = id;
}

/** Whole-wall fullscreen. Every pane's own fullscreen button and F key target
 *  this same element, so the bar of any pane means the same thing. */
async function toggleStageFullscreen() {
  if (document.fullscreenElement) {
    await document.exitFullscreen().catch(() => {});
    return;
  }
  await rootRef.value?.requestFullscreen?.().catch(() => {});
}

function onFsChange() {
  fsActive.value = document.fullscreenElement === rootRef.value;
}

// The main player listens on `window` in the capture phase, so it has to be
// told when a side pane owns the keyboard, otherwise every keypress would
// pause / seek the main film as well.
watch(
  activeId,
  (id) => emit('update:mainKeyboard', id === MAIN_SLOT_ID),
  { immediate: true }
);

// --- layout wiring ----------------------------------------------------------
watch(
  () => props.mainAspect,
  (value) => {
    if (value && value > 0) setAspect(MAIN_SLOT_ID, value);
  },
  { immediate: true }
);

let observer: ResizeObserver | null = null;

onMounted(() => {
  const el = rootRef.value;
  if (!el) return;
  observer = new ResizeObserver(() => {
    const rect = el.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) setBoxAspect(rect.width / rect.height);
  });
  observer.observe(el);
  window.addEventListener('keydown', onHotkey, true);
  document.addEventListener('fullscreenchange', onFsChange);
});

onBeforeUnmount(() => {
  observer?.disconnect();
  window.removeEventListener('keydown', onHotkey, true);
  document.removeEventListener('fullscreenchange', onFsChange);
  window.removeEventListener('pointermove', onBarMove);
  window.removeEventListener('pointerup', onBarUp);
});

const presetOptions: { value: LayoutPreset; label: string }[] = [
  { value: 'auto', label: '自动填充' },
  { value: 'grid', label: '等分网格' },
  { value: 'leftBig', label: '左大 · 右侧竖排' },
  { value: 'topBig', label: '上大 · 下方横排' },
  { value: 'rows', label: '横向并排' },
  { value: 'columns', label: '纵向堆叠' },
];

function onPresetChange(ev: Event) {
  applyPreset((ev.target as HTMLSelectElement).value as LayoutPreset);
}
</script>

<template>
  <div
    ref="rootRef"
    id="player-split-stage"
    class="psh-root"
    :class="{ 'is-split': isSplit, 'is-solo': Boolean(soloId) }"
    @dragover="onDragOver"
    @dragenter="onDragEnter"
    @dragleave="onDragLeave"
    @drop="onDrop"
  >
    <div
      v-for="r in rects"
      v-show="!soloId || r.slotId === soloId"
      :key="r.slotId"
      class="psh-cell"
      :class="{ main: r.slotId === MAIN_SLOT_ID, active: activeId === r.slotId, single: !isSplit, dragging: paneFrom === r.slotId }"
      :style="cellStyle(r)"
      @pointerdown.capture="activate(r.slotId)"
    >
      <slot v-if="r.slotId === MAIN_SLOT_ID" name="primary"></slot>
      <button
        v-if="r.slotId === MAIN_SLOT_ID && isSplit && !soloId"
        type="button"
        class="psh-main-close"
        title="关闭这一格，由旁边的画面接管"
        @pointerdown.stop
        @click.stop="closeMainPane"
      >✕</button>
      <WallPanePlayer
        v-else-if="byId[r.slotId]"
        :key="byId[r.slotId]?.rev || 0"
        :slot="byId[r.slotId]"
        :active="activeId === r.slotId"
        :silent="Boolean(soloId) && r.slotId !== soloId"
        @remove="removeSlot(r.slotId)"
        @activate="activate(r.slotId)"
      />
      <span
        v-if="isSplit && !soloId"
        class="psh-badge"
        :class="{ audible: audibleIds.includes(r.slotId) }"
        title="拖动可与另一格交换位置；声音各格独立"
        @pointerdown="badgePointerDown($event, r.slotId)"
      >⠿ {{ orderedIds.indexOf(r.slotId) + 1 }}</span>
    </div>

    <div
      v-for="bar in bars"
      v-show="!soloId"
      :key="bar.key"
      class="psh-bar"
      :class="[bar.dir, { dragging: dragKey === bar.key }]"
      :style="barStyle(bar)"
      role="separator"
      :aria-orientation="bar.dir === 'h' ? 'vertical' : 'horizontal'"
      @pointerdown="onBarDown($event, bar)"
      @dblclick="autoFill"
    ></div>

    <div class="psh-tools">
      <span class="psh-count">{{ tileCount + 1 }} 格</span>
      <span
        v-if="isSplit"
        class="psh-audio"
        title="每一格的声音互不影响，可同时出声；点格内音量按钮即可静音某格"
      >{{ audibleIds.length ? `🔊 ${audibleIds.length}` : '🔇' }}</span>
      <button
        v-if="isSplit"
        type="button"
        class="psh-all"
        :title="(allPaused ? '让所有画面继续播放' : '暂停所有画面') + '（Shift+Space）'"
        @click="setAllPaused(!allPaused)"
      >{{ allPaused ? '▶ 全部播放' : '⏸ 全部暂停' }}</button>
      <select class="psh-select" :value="preset" title="选择布局" @change="onPresetChange">
        <option v-for="opt in presetOptions" :key="opt.value" :value="opt.value">{{ opt.label }}</option>
      </select>
      <button type="button" title="按画面宽高比重排，尽量少留黑边" @click="autoFill">⛶ 填充</button>
      <button type="button" title="再开一格" @click="openPicker">+ 分屏</button>
      <button v-if="isSplit" type="button" title="回到单画面" @click="clearSlots">退出分屏</button>
      <button v-if="soloId" type="button" class="psh-solo" title="还原分屏布局（Esc）" @click="clearSolo">▣ 还原</button>
      <button type="button" title="整墙全屏 / 退出全屏（F）" @click="toggleStageFullscreen">{{ fsActive ? '⤢ 退出全屏' : '⛶ 全屏' }}</button>
    </div>

    <p v-if="notice" class="psh-notice">{{ notice }}</p>

    <PlayerDropHint
      :visible="dropVisible"
      :mode="dropMode"
      :rect="dropRect"
      :same-pane="dropMode === 'swap' && paneFrom === dropTargetId"
    />

    <WallPicker
      v-if="pickerOpen"
      v-model:query="pickerQuery"
      :items="pickerItems"
      :loading="pickerLoading"
      :can-add="true"
      :max-tiles="0"
      @close="pickerOpen = false"
      @search="pickerSearch"
      @add="pickMovie"
    />
  </div>
</template>

<style scoped>
.psh-root { position: relative; width: 100%; height: 100%; overflow: hidden; background: #000; }
/* Fullscreen hands the element the whole screen; the split height would
   otherwise win and leave the wall as a strip in the middle. */
.psh-root:fullscreen, .psh-root:-webkit-full-screen { width: 100vw !important; height: 100vh !important; }
.psh-root:fullscreen .psh-cell.single, .psh-root:-webkit-full-screen .psh-cell.single { height: 100% !important; }
.psh-root:fullscreen .psh-cell :deep(.pvp-root), .psh-root:-webkit-full-screen .psh-cell :deep(.pvp-root) { height: 100% !important; border: none; border-radius: 0; }
.psh-root:fullscreen .psh-cell :deep(.pvp-stage), .psh-root:-webkit-full-screen .psh-cell :deep(.pvp-stage) { flex: 1 1 0 !important; height: auto !important; min-height: 0 !important; }
.psh-root.is-split {
  /* Panes are absolutely positioned, so the container needs a definite height:
     in split mode there is no player to give one, so anchor to the viewport. */
  height: min(68vh, 54vw);
  min-height: 260px;
}
.psh-cell { position: absolute; overflow: hidden; background: #000; }
.psh-cell.single { position: static; width: 100%; height: auto; }
.psh-cell.active:not(.single) {
  outline: 1px solid rgba(124, 92, 255, 0.85);
  outline-offset: -1px;
}
.psh-root.is-split .psh-cell :deep(.pvp-root) {
  height: 100%;
  border: none;
  border-radius: 0;
}
.psh-root.is-split .psh-cell :deep(.pvp-stage) {
  flex: 1 1 0;
  /* The page forces 100% on the stage when it goes fullscreen; in split mode the
     control bar needs its own row, otherwise the video overflows the pane. */
  height: auto !important;
  min-height: 0;
}
.psh-cell :deep(.wall-tile) {
  height: 100%;
  border: none;
  border-radius: 0;
}
/* The number badge doubles as the pane's drag handle: grabbing the "1" and
   dropping it on the "2" trades the two films. z-index sits above the pane's own
   title bar, so the pane chrome starts after it (see wpp-top padding). */
.psh-badge { position: absolute; top: 4px; left: 4px; z-index: 20; padding: 0 5px; font-size: 10px; line-height: 17px; color: rgba(226, 232, 240, 0.9); white-space: nowrap; cursor: grab; touch-action: none; background: rgba(0, 0, 0, 0.62); border: 1px solid rgba(148, 163, 184, 0.25); border-radius: 4px; }
.psh-main-close { position: absolute; top: 4px; right: 4px; z-index: 21; width: 20px; height: 19px; padding: 0; font-size: 10px; color: #dbe3ee; cursor: pointer; background: rgba(0, 0, 0, 0.62); border: 1px solid rgba(148, 163, 184, 0.25); border-radius: 4px; }
.psh-main-close:hover { color: #fff; background: rgba(239, 68, 68, 0.8); }
.psh-badge:hover { background: rgba(124, 92, 255, 0.6); }
.psh-badge:active { cursor: grabbing; }
.psh-badge.audible { color: #d7f8e4; border-color: rgba(52, 211, 153, 0.55); }
.psh-root.is-split .psh-cell:not(.main) :deep(.wpp-top) { padding-left: 46px; }
.psh-cell.dragging { opacity: 0.55; }
.psh-bar {
  position: absolute;
  z-index: 9;
  touch-action: none;
  background: transparent;
}
.psh-bar.h {
  width: 10px;
  margin-left: -5px;
  cursor: col-resize;
}
.psh-bar.v {
  height: 10px;
  margin-top: -5px;
  cursor: row-resize;
}
.psh-bar::after { content: ''; position: absolute; background: rgba(148, 163, 184, 0.35); border-radius: 999px; opacity: 0; transition: opacity 0.15s; }
.psh-bar.h::after { top: 6%; bottom: 6%; left: 4px; width: 2px; }
.psh-bar.v::after {
  left: 6%;
  right: 6%;
  top: 4px;
  height: 2px;
}
.psh-bar:hover::after,
.psh-bar.dragging::after {
  opacity: 1;
  background: var(--domain-cinema, #7c5cff);
}
.psh-tools { position: absolute; top: 8px; right: 8px; max-width: calc(100% - 16px); overflow-x: auto; z-index: 12; display: flex; align-items: center; gap: 4px; padding: 3px 5px; font-size: 11px; color: #dbe3ee; background: rgba(8, 12, 20, 0.72); border: 1px solid rgba(148, 163, 184, 0.22); border-radius: 7px; opacity: 0.35; transition: opacity 0.18s; }
.psh-root:hover .psh-tools,
.psh-tools:focus-within {
  opacity: 1;
}
.psh-tools button {
  padding: 2px 7px;
  font-size: 11px;
  color: #dbe3ee;
  cursor: pointer;
  background: rgba(124, 92, 255, 0.18);
  border: 0;
  border-radius: 5px;
}
.psh-tools button:hover {
  background: rgba(124, 92, 255, 0.42);
}
.psh-tools .psh-all { color: #d7f8e4; white-space: nowrap; background: rgba(52, 211, 153, 0.2); }
.psh-tools .psh-all:hover { background: rgba(52, 211, 153, 0.42); }
.psh-count { padding: 0 3px; color: rgba(148, 163, 184, 0.85); }
.psh-audio { padding: 0 3px; color: #a7f3d0; white-space: nowrap; }
.psh-select { padding: 1px 4px; font-size: 11px; color: #dbe3ee; cursor: pointer; background: rgba(16, 22, 32, 0.9); border: 1px solid rgba(148, 163, 184, 0.28); border-radius: 5px; }
.psh-notice { position: absolute; left: 50%; bottom: 12px; z-index: 12; padding: 4px 12px; font-size: 12px; color: #fde68a; background: rgba(0, 0, 0, 0.7); border-radius: 6px; transform: translateX(-50%); }
</style>

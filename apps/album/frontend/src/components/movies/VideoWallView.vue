<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { movieApi } from '../../api/movieApi';
import type { MovieItem } from '../../types';
import VideoWallTile from './VideoWallTile.vue';
import WallPicker from './WallPicker.vue';
import WallSplitter from './WallSplitter.vue';
import WallEpPicker from './WallEpPicker.vue';
import WallFullscreenHud from './WallFullscreenHud.vue';
import { MAX_WALL_TILES, useVideoWall } from '../../domains/cinema/composables/useVideoWall';
import { useWallReorder } from '../../domains/cinema/composables/useWallReorder';

const {
  slots,
  activeId,
  notice,
  canAdd,
  addSlot,
  removeSlot,
  clearSlots,
  activate,
  setEpisode,
  moveSlot,
  splitCol,
  splitRow,
  setSplit,
  resetSplit,
} = useVideoWall();

const wallRootRef = ref<HTMLElement | null>(null);
const isWallFullscreen = ref(false);

const pickerOpen = ref(false);
const query = ref('');
const results = ref<MovieItem[]>([]);
const loading = ref(false);
const recent = ref<MovieItem[]>([]);
const epPickerFor = ref<string>('');

/** Drag & drop reorder: players are keyed by slot id, so moving a tile never
 *  remounts (and never interrupts) its video. */
const { dragFrom, dropTo, onDragStart, onDragOver, onDragLeave, onDrop, onDragEnd, nudgeSlot } =
  useWallReorder({ count: () => slots.value.length, move: moveSlot });

const gridClass = computed(() => `g${Math.max(1, Math.min(MAX_WALL_TILES, slots.value.length || 1))}`);

/** The two dividers write straight into the grid template, so dragging one
 *  resizes rows/columns without remounting (and interrupting) any player. */
const gridStyle = computed<Record<string, string>>(() => ({
  '--col-a': `${splitCol.value}fr`,
  '--col-b': `${1 - splitCol.value}fr`,
  '--row-a': `${splitRow.value}fr`,
  '--row-b': `${1 - splitRow.value}fr`,
}));

async function toggleWallFullscreen() {
  const el = wallRootRef.value;
  const wallIsFull = document.fullscreenElement === el;
  // Leave any existing fullscreen first: browsers refuse a second request and a
  // tile may already be fullscreen (the wall then takes over from it).
  if (document.fullscreenElement) await document.exitFullscreen().catch(() => {});
  if (wallIsFull || !el) return;
  try {
    await el.requestFullscreen();
  } catch {
    /* browser refused: the wall stays in page layout */
  }
}

function onFullscreenChange() {
  // A single tile can also go fullscreen; only the wall element counts here.
  isWallFullscreen.value = document.fullscreenElement === wallRootRef.value;
}

/** Digits switch which tile owns the keyboard (Space / arrows / F / M). */
function onWallKey(ev: KeyboardEvent) {
  const el = ev.target as HTMLElement | null;
  if (el && ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName)) return;
  if (ev.key === 'Escape' && pickerOpen.value) {
    pickerOpen.value = false;
    return;
  }
  if (ev.key < '1' || ev.key > '4') return;
  const slot = slots.value[Number(ev.key) - 1];
  if (!slot) return;
  ev.preventDefault();
  activate(slot.id);
}

async function loadRecent() {
  try {
    const res = await movieApi.getMovies({
      library_id: 'all',
      category: '',
      scrape_status: 'all',
      only_watched: 'true',
      sort_by: 'recent',
      offset: '0',
      limit: '12',
    });
    recent.value = (res.movies || []) as MovieItem[];
  } catch {
    recent.value = [];
  }
}

async function search() {
  loading.value = true;
  try {
    const res = await movieApi.getMovies({
      library_id: 'all',
      category: '',
      scrape_status: 'all',
      only_watched: 'false',
      sort_by: 'recent',
      query: query.value.trim(),
      offset: '0',
      limit: '24',
    });
    results.value = (res.movies || []) as MovieItem[];
  } catch {
    results.value = [];
  } finally {
    loading.value = false;
  }
}

function openPicker() {
  pickerOpen.value = true;
  query.value = '';
  results.value = [];
  void loadRecent();
}

function addMovie(m: MovieItem) {
  const slot = addSlot(m, 0);
  if (slot) {
    pickerOpen.value = false;
    activeId.value = slot.id;
  }
}

function openEpPicker(id: string) {
  epPickerFor.value = epPickerFor.value === id ? '' : id;
}

function pickEpisode(slotId: string, idx: number, ep: { name?: string; path?: string }) {
  setEpisode(slotId, idx, ep);
  epPickerFor.value = '';
}

const displayed = computed(() => (query.value.trim() ? results.value : recent.value));

onMounted(() => {
  // Warm the "recently watched" list so the picker opens instantly.
  void loadRecent();
  document.addEventListener('fullscreenchange', onFullscreenChange);
  window.addEventListener('keydown', onWallKey);
});

onBeforeUnmount(() => {
  document.removeEventListener('fullscreenchange', onFullscreenChange);
  window.removeEventListener('keydown', onWallKey);
});
</script>

<template>
  <section ref="wallRootRef" class="wall-view" :class="{ 'is-fs': isWallFullscreen }">
    <header class="wall-head">
      <div class="wall-head-main">
        <h2>多屏播放</h2>
        <p>
          同屏最多 {{ MAX_WALL_TILES }} 路；双击画面全屏该格，拖动格间分隔线调比例，⠿ 换位置，
          数字键 1~{{ MAX_WALL_TILES }} 切焦点
        </p>
      </div>
      <div class="wall-head-actions">
        <span class="wall-count">{{ slots.length }}/{{ MAX_WALL_TILES }}</span>
        <button v-if="slots.length" type="button" class="wall-btn ghost" title="整墙全屏，Esc 退出" @click="toggleWallFullscreen">
          ⛶ 全屏
        </button>
        <button type="button" class="wall-btn" @click="openPicker">+ 添加影片</button>
        <button v-if="slots.length" type="button" class="wall-btn ghost" @click="clearSlots">清空</button>
      </div>
    </header>

    <p v-if="notice" class="wall-notice">{{ notice }}</p>

    <div v-if="!slots.length" class="wall-empty">
      <p>还没有画面</p>
      <button type="button" class="wall-btn" @click="openPicker">选择要同时播放的影片</button>
      <small>也可以直接在影视墙的片卡上点「⊞」加入；需要转码的片会先在后端生成缓存，就绪后自动开播。</small>
    </div>

    <div v-else class="wall-grid" :class="gridClass" :style="gridStyle">
      <div
        v-for="(slot, i) in slots"
        :key="slot.id"
        class="wall-cell"
        :class="{ dragging: dragFrom === i, 'drop-target': dropTo === i && dragFrom !== i }"
        @dragover.prevent="onDragOver(i)"
        @dragleave="onDragLeave(i)"
        @drop.prevent="onDrop(i)"
      >
        <button
          type="button"
          class="wall-grip"
          draggable="true"
          title="拖动调整位置（触屏可点按后移一位）"
          @dragstart.stop="onDragStart($event, i)"
          @dragend="onDragEnd"
          @click.stop="nudgeSlot(i)"
        >
          ⠿
        </button>
        <VideoWallTile
          :slot="slot"
          :active="activeId === slot.id"
          @remove="removeSlot(slot.id)"
          @activate="activate(slot.id)"
        />
        <button
          v-if="slot.episodes.length > 1"
          type="button"
          class="wall-ep-btn"
          @click="openEpPicker(slot.id)"
        >
          切集
        </button>
        <WallEpPicker
          v-if="epPickerFor === slot.id"
          :episodes="slot.episodes"
          :current="slot.epIdx"
          @pick="(idx, ep) => pickEpisode(slot.id, idx, ep)"
        />
      </div>

      <WallSplitter
        v-if="slots.length >= 2"
        axis="col"
        :ratio="splitCol"
        @drag="setSplit('col', $event)"
        @reset="resetSplit"
      />
      <WallSplitter
        v-if="slots.length >= 3"
        axis="row"
        :ratio="splitRow"
        @drag="setSplit('row', $event)"
        @reset="resetSplit"
      />
    </div>

    <WallFullscreenHud
      v-if="isWallFullscreen"
      @reset-split="resetSplit"
      @exit="toggleWallFullscreen"
    />

    <WallPicker
      v-if="pickerOpen"
      v-model:query="query"
      :items="displayed"
      :loading="loading"
      :can-add="canAdd"
      :max-tiles="MAX_WALL_TILES"
      @close="pickerOpen = false"
      @search="search"
      @add="addMovie"
    />
  </section>
</template>

<style scoped>
.wall-view {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 10px;
  /* Escape the page padding (16px 20px 88px) so the wall fills the viewport
     instead of sitting inside a wide frame. */
  height: calc(100dvh - var(--topbar-h, 56px) - 2px);
  min-height: 320px;
  margin: calc(-1 * var(--sp-4, 16px)) calc(-1 * var(--sp-5, 20px)) calc(-88px);
  padding: 8px 10px 10px;
}
@media (max-width: 767px) {
  .wall-view {
    height: calc(100dvh - var(--topbar-h, 56px) - 56px);
    margin: calc(-1 * var(--sp-4, 16px)) calc(-1 * var(--sp-4, 16px)) calc(-84px);
  }
}
.wall-view.is-fs {
  gap: 0;
  height: 100dvh;
  min-height: 0;
  margin: 0;
  padding: 0;
  background: #000;
}
.wall-view.is-fs .wall-head,
.wall-view.is-fs .wall-notice {
  display: none;
}
.wall-head {
  display: flex;
  gap: 16px;
  align-items: flex-start;
  justify-content: space-between;
}
.wall-head-main h2 {
  margin: 0;
  font-size: 18px;
}
.wall-head-main p {
  margin: 4px 0 0;
  font-size: 12px;
  color: var(--v2-muted, #8b98a9);
}
.wall-head-actions {
  display: flex;
  gap: 8px;
  align-items: center;
}
.wall-count {
  font-size: 12px;
  color: var(--v2-muted, #8b98a9);
  font-variant-numeric: tabular-nums;
}
.wall-btn {
  padding: 6px 12px;
  font-size: 12px;
  color: #fff;
  cursor: pointer;
  background: var(--domain-cinema, #7c5cff);
  border: 0;
  border-radius: 8px;
}
.wall-btn.ghost {
  color: var(--v2-text, #e5eaf2);
  background: rgba(255, 255, 255, 0.08);
}
.wall-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.wall-notice {
  margin: 0;
  padding: 6px 10px;
  font-size: 12px;
  color: #fde68a;
  background: rgba(253, 230, 138, 0.1);
  border-radius: 8px;
}
.wall-empty {
  display: flex;
  flex: 1;
  flex-direction: column;
  gap: 10px;
  align-items: center;
  justify-content: center;
  color: var(--v2-muted, #8b98a9);
  border: 1px dashed var(--v2-border, #1e2633);
  border-radius: 12px;
}
.wall-empty p {
  margin: 0;
  font-size: 14px;
}
.wall-empty small {
  max-width: 460px;
  font-size: 11px;
  text-align: center;
}
.wall-grid {
  position: relative;
  display: grid;
  flex: 1 1 0;
  gap: 4px;
  min-height: 0;
}
.wall-view.is-fs .wall-grid {
  gap: 2px;
}
.wall-view.is-fs :deep(.wall-tile) {
  border: 0;
  border-radius: 0;
}
.wall-grid.g1 {
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
}
.wall-grid.g2 {
  grid-template-columns: var(--col-a) var(--col-b);
  grid-template-rows: minmax(0, 1fr);
}
.wall-grid.g3,
.wall-grid.g4 {
  grid-template-columns: var(--col-a) var(--col-b);
  grid-template-rows: var(--row-a) var(--row-b);
}
.wall-grid.g3 .wall-cell:nth-child(3) {
  grid-column: span 2;
}
.wall-cell {
  position: relative;
  display: flex;
  min-height: 0;
}
.wall-cell :deep(.wall-tile) {
  flex: 1;
}
.wall-grip {
  position: absolute;
  top: 50%;
  left: 0;
  z-index: 6;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 18px;
  height: 54px;
  margin-top: -27px;
  font-size: 13px;
  color: #cbd5e1;
  cursor: grab;
  background: rgba(0, 0, 0, 0.45);
  border: 0;
  border-radius: 0 6px 6px 0;
  opacity: 0;
  transition: opacity 0.15s;
}
.wall-cell:hover .wall-grip,
.wall-grip:focus-visible {
  opacity: 1;
}
.wall-grip:active {
  cursor: grabbing;
}
.wall-cell.dragging {
  opacity: 0.45;
}
.wall-cell.drop-target::after {
  position: absolute;
  inset: 0;
  z-index: 7;
  pointer-events: none;
  content: '';
  border: 2px dashed var(--domain-cinema, #7c5cff);
  border-radius: 10px;
}
.wall-ep-btn {
  position: absolute;
  top: 34px;
  right: 8px;
  padding: 2px 8px;
  font-size: 11px;
  color: #dbe3ee;
  cursor: pointer;
  background: rgba(0, 0, 0, 0.55);
  border: 0;
  border-radius: 6px;
  transition: opacity 0.18s;
}
/* Pointer devices get the tile chrome on hover only; touch screens have no
   hover, so the button stays visible there. */
@media (hover: hover) {
  .wall-ep-btn {
    opacity: 0;
  }
  .wall-cell:hover .wall-ep-btn,
  .wall-ep-btn:focus-visible {
    opacity: 1;
  }
}
</style>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { movieApi } from '../../api/movieApi';
import type { MovieItem } from '../../types';
import VideoWallTile from './VideoWallTile.vue';
import { MAX_WALL_TILES, useVideoWall } from '../../domains/cinema/composables/useVideoWall';

const { slots, activeId, notice, canAdd, addSlot, removeSlot, clearSlots, activate, setEpisode } = useVideoWall();

const pickerOpen = ref(false);
const query = ref('');
const results = ref<MovieItem[]>([]);
const loading = ref(false);
const recent = ref<MovieItem[]>([]);
const epPickerFor = ref<string>('');

const gridClass = computed(() => `g${Math.max(1, Math.min(MAX_WALL_TILES, slots.value.length || 1))}`);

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
});
</script>

<template>
  <section class="wall-view">
    <header class="wall-head">
      <div class="wall-head-main">
        <h2>多屏播放</h2>
        <p>同屏最多 {{ MAX_WALL_TILES }} 路，各自独立进度、音量与画质</p>
      </div>
      <div class="wall-head-actions">
        <span class="wall-count">{{ slots.length }}/{{ MAX_WALL_TILES }}</span>
        <button type="button" class="wall-btn" @click="openPicker">+ 添加影片</button>
        <button v-if="slots.length" type="button" class="wall-btn ghost" @click="clearSlots">清空</button>
      </div>
    </header>

    <p v-if="notice" class="wall-notice">{{ notice }}</p>

    <div v-if="!slots.length" class="wall-empty">
      <p>还没有画面</p>
      <button type="button" class="wall-btn" @click="openPicker">选择要同时播放的影片</button>
      <small>提示：需要转码的片会先在后端生成缓存，就绪后自动开播；已有缓存的片秒开。</small>
    </div>

    <div v-else class="wall-grid" :class="gridClass">
      <div v-for="slot in slots" :key="slot.id" class="wall-cell">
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
        <div v-if="epPickerFor === slot.id" class="wall-ep-pop">
          <button
            v-for="(ep, idx) in slot.episodes"
            :key="idx"
            type="button"
            :class="{ on: idx === slot.epIdx }"
            @click="pickEpisode(slot.id, idx, ep)"
          >
            {{ ep.name || `第 ${idx + 1} 集` }}
          </button>
        </div>
      </div>
    </div>

    <div v-if="pickerOpen" class="wall-picker" @click.self="pickerOpen = false">
      <div class="wall-picker-panel">
        <header>
          <h3>添加到视频墙</h3>
          <button type="button" class="wall-btn ghost" @click="pickerOpen = false">关闭</button>
        </header>
        <div class="wall-search">
          <input
            v-model="query"
            type="search"
            placeholder="搜索片名，回车查找"
            @keyup.enter="search"
          />
          <button type="button" class="wall-btn" :disabled="loading" @click="search">查找</button>
        </div>
        <p class="wall-picker-hint">{{ query.trim() ? '搜索结果' : '继续观看' }}</p>
        <ul class="wall-picker-list">
          <li v-for="m in displayed" :key="m.movie_id">
            <button type="button" :disabled="!canAdd" @click="addMovie(m)">
              <img v-if="m.poster_url" :src="m.poster_url" alt="" loading="lazy" />
              <span class="wall-pick-title">{{ m.title }}</span>
              <span class="wall-pick-meta">
                {{ m.year || '' }} {{ m.episode_count > 1 ? `· ${m.episode_count} 集` : '' }}
              </span>
              <span v-if="m.watch?.percent" class="wall-pick-progress">{{ Math.round(m.watch.percent) }}%</span>
            </button>
          </li>
        </ul>
        <p v-if="!displayed.length && !loading" class="wall-picker-hint">没有匹配的影片</p>
        <p v-if="!canAdd" class="wall-picker-hint">已满 {{ MAX_WALL_TILES }} 路，先关掉一格再加</p>
      </div>
    </div>
  </section>
</template>

<style scoped>
.wall-view {
  display: flex;
  flex-direction: column;
  gap: 12px;
  /* The page container is content-sized, so a wall of videos must anchor its
     height to the viewport or the grid collapses to per-video intrinsic sizes. */
  height: calc(100dvh - var(--topbar-h, 56px) - 120px);
  min-height: 380px;
  padding: 16px 18px 18px;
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
  display: grid;
  flex: 1 1 0;
  gap: 8px;
  min-height: 0;
}
.wall-grid.g1 {
  grid-template-columns: minmax(0, 1fr);
  grid-template-rows: minmax(0, 1fr);
}
.wall-grid.g2 {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: minmax(0, 1fr);
}
.wall-grid.g3,
.wall-grid.g4 {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  grid-template-rows: repeat(2, minmax(0, 1fr));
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
}
.wall-ep-pop {
  position: absolute;
  top: 58px;
  right: 8px;
  z-index: 5;
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-height: 200px;
  padding: 6px;
  overflow: auto;
  background: #10151d;
  border: 1px solid var(--v2-border, #1e2633);
  border-radius: 8px;
}
.wall-ep-pop button {
  padding: 4px 10px;
  font-size: 11px;
  color: #dbe3ee;
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 5px;
}
.wall-ep-pop button:hover,
.wall-ep-pop button.on {
  background: rgba(124, 92, 255, 0.25);
}
.wall-picker {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: rgba(3, 6, 10, 0.72);
}
.wall-picker-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: min(720px, 100%);
  max-height: 78vh;
  padding: 16px;
  background: #0d1219;
  border: 1px solid var(--v2-border, #1e2633);
  border-radius: 12px;
}
.wall-picker-panel header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.wall-picker-panel h3 {
  margin: 0;
  font-size: 15px;
}
.wall-search {
  display: flex;
  gap: 8px;
}
.wall-search input {
  flex: 1;
  padding: 7px 10px;
  font-size: 12px;
  color: var(--v2-text, #e5eaf2);
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid var(--v2-border, #1e2633);
  border-radius: 8px;
}
.wall-picker-hint {
  margin: 0;
  font-size: 11px;
  color: var(--v2-muted, #8b98a9);
}
.wall-picker-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 8px;
  padding: 0;
  margin: 0;
  overflow: auto;
  list-style: none;
}
.wall-picker-list button {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  padding: 0 0 6px;
  overflow: hidden;
  color: var(--v2-text, #e5eaf2);
  text-align: left;
  cursor: pointer;
  background: rgba(255, 255, 255, 0.04);
  border: 0;
  border-radius: 8px;
}
.wall-picker-list button:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.wall-picker-list img {
  width: 100%;
  aspect-ratio: 2 / 3;
  object-fit: cover;
}
.wall-pick-title {
  padding: 0 6px;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.wall-pick-meta,
.wall-pick-progress {
  padding: 0 6px;
  font-size: 10px;
  color: var(--v2-muted, #8b98a9);
}
.wall-pick-progress {
  color: #8fb8ff;
}
</style>

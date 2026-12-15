<script setup lang="ts">
import { computed } from 'vue';
import type { MovieLibrary } from '../../types';
import { categoryTabs } from './movieUtils';

const props = defineProps<{
  libraryId: string;
  category: string;
  onlyWatched: boolean;
  onlyLiked: boolean;
  libraries: MovieLibrary[];
  categoryCounts: Record<string, number>;
  totalAll: number;
  likedCount: number;
  watchlistCount?: number;
  activeSubPage?: '' | 'discover' | 'watchlist';
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'update:libraryId', val: string): void;
  (e: 'update:category', val: string): void;
  (e: 'select-all'): void;
  (e: 'toggle-watched'): void;
  (e: 'toggle-liked'): void;
  (e: 'open-discover'): void;
  (e: 'open-watchlist'): void;
  (e: 'filter-change'): void;
  (e: 'open-libraries'): void;
}>();

const visibleLibraries = computed(() =>
  props.hideJav ? props.libraries.filter((l) => l.category !== 'jav') : props.libraries,
);

const visibleCategoryTabs = computed(() =>
  (props.hideJav ? categoryTabs.filter((t) => t.key !== 'jav') : categoryTabs).filter((t) => t.key !== ''),
);

const isAllActive = computed(
  () => !props.activeSubPage && props.libraryId === 'all' && props.category === '' && !props.onlyWatched && !props.onlyLiked,
);

const selectedCats = computed(() =>
  props.category.split(',').map((s) => s.trim()).filter(Boolean),
);

function selectCategory(key: string) {
  emit('update:category', selectedCats.value.length === 1 && selectedCats.value[0] === key ? '' : key);
  emit('filter-change');
}

function onLibraryChange(ev: Event) {
  emit('update:libraryId', (ev.target as HTMLSelectElement).value || 'all');
  emit('filter-change');
}
</script>

<template>
  <nav class="mw-nav-strip" aria-label="影视视图切换">
    <div class="mw-nav-pills">
      <button class="mw-nav-pill" :class="{ active: isAllActive }" @click="emit('select-all')">
        <span>全部影视</span>
        <span class="mw-pill-cnt">{{ totalAll }}</span>
      </button>

      <button
        v-for="tab in visibleCategoryTabs"
        :key="tab.key"
        class="mw-nav-pill"
        :class="{ active: !activeSubPage && !onlyLiked && !onlyWatched && selectedCats.includes(tab.key) }"
        @click="selectCategory(tab.key)"
      >
        <span>{{ tab.label }}</span>
        <span v-if="(categoryCounts[tab.key] || 0) > 0" class="mw-pill-cnt">{{ categoryCounts[tab.key] }}</span>
      </button>

      <span class="mw-nav-sep" aria-hidden="true"></span>

      <button class="mw-nav-pill" :class="{ active: !activeSubPage && onlyLiked }" @click="emit('toggle-liked')">
        <span>❤️ 喜欢</span>
        <span v-if="likedCount > 0" class="mw-pill-cnt">{{ likedCount }}</span>
      </button>
      <button class="mw-nav-pill" :class="{ active: !activeSubPage && onlyWatched }" @click="emit('toggle-watched')">
        <span>🕒 记录</span>
      </button>
      <button class="mw-nav-pill" :class="{ active: activeSubPage === 'discover' }" @click="emit('open-discover')">
        <span>🔥 发现</span>
      </button>
      <button class="mw-nav-pill" :class="{ active: activeSubPage === 'watchlist' }" @click="emit('open-watchlist')">
        <span>📌 想看</span>
        <span v-if="(watchlistCount || 0) > 0" class="mw-pill-cnt">{{ watchlistCount }}</span>
      </button>
    </div>

    <div class="mw-nav-right">
      <select
        v-if="visibleLibraries.length"
        :value="libraryId"
        class="mw-lib-select"
        title="按影视库目录筛选"
        @change="onLibraryChange"
      >
        <option value="all">🗂️ 全部媒体库 ({{ totalAll }})</option>
        <option v-for="lib in visibleLibraries" :key="lib.library_id" :value="lib.library_id">
          {{ lib.label }} ({{ lib.movie_count }})
        </option>
      </select>
      <button class="mw-lib-gear" title="管理影视库目录" @click="emit('open-libraries')">⚙️</button>
    </div>
  </nav>
</template>

<style scoped>
.mw-nav-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.mw-nav-pills {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}
.mw-nav-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 32px;
  padding: 0 12px;
  border-radius: var(--radius-full);
  border: 1px solid var(--border-subtle);
  background: var(--bg-surface);
  color: var(--fg-muted);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  cursor: pointer;
  transition: background var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease), border-color var(--dur-fast) var(--ease);
}
.mw-nav-pill:hover {
  background: var(--bg-hover);
  color: var(--fg-default);
  border-color: var(--border-default);
}
.mw-nav-pill.active {
  background: var(--brand-surface);
  color: var(--brand);
  border-color: var(--brand);
  font-weight: 600;
}
.mw-pill-cnt {
  font-size: 11px;
  opacity: 0.78;
  font-variant-numeric: tabular-nums;
}
.mw-nav-sep {
  width: 1px;
  height: 18px;
  background: var(--border-subtle);
  margin: 0 2px;
}
.mw-nav-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.mw-lib-select {
  height: 32px;
  padding: 0 10px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-default);
  background: var(--bg-surface);
  color: var(--fg-default);
  font-size: 12.5px;
  max-width: 220px;
}
.mw-lib-gear {
  width: 32px;
  height: 32px;
  padding: 0;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-subtle);
  background: var(--bg-surface);
  color: var(--fg-muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}
.mw-lib-gear:hover {
  border-color: var(--brand);
  color: var(--brand);
}
</style>

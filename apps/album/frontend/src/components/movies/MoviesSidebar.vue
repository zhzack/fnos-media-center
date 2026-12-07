<script setup lang="ts">
import { computed, ref } from 'vue';
import type { MovieLibrary } from '../../types';
import { categoryLabel, categoryTabs } from './movieUtils';

const props = defineProps<{
  libraryId: string;
  category: string;
  onlyWatched: boolean;
  onlyLiked: boolean;
  libraries: MovieLibrary[];
  categoryCounts: Record<string, number>;
  totalAll: number;
  likedCount: number;
  playlistCount: number;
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
  (e: 'open-playlist'): void;
  (e: 'open-libraries'): void;
}>();

const multiCatMode = ref(false);

const visibleLibraries = computed(() =>
  props.hideJav ? props.libraries.filter((l) => l.category !== 'jav') : props.libraries
);

const visibleCategoryTabs = computed(() =>
  props.hideJav ? categoryTabs.filter((t) => t.key !== 'jav') : categoryTabs
);

const selectedCats = computed(() =>
  props.category
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
);

function isCategoryActive(key: string): boolean {
  if (key === '') return selectedCats.value.length === 0;
  return selectedCats.value.includes(key);
}

function getCategoryCount(key: string): number {
  if (key === '') return props.totalAll;
  return props.categoryCounts[key] || 0;
}

function selectLibrary(lid: string) {
  const next = props.libraryId === lid ? 'all' : lid;
  emit('update:libraryId', next);
  emit('filter-change');
}

function selectCategory(key: string) {
  if (!multiCatMode.value || key === '') {
    emit('update:category', key);
    emit('filter-change');
    return;
  }
  const cur = new Set(selectedCats.value);
  if (cur.has(key)) cur.delete(key);
  else cur.add(key);
  emit('update:category', Array.from(cur).join(','));
  emit('filter-change');
}

function toggleMultiCat() {
  multiCatMode.value = !multiCatMode.value;
  if (!multiCatMode.value && selectedCats.value.length > 1) {
    emit('update:category', selectedCats.value[0] || '');
    emit('filter-change');
  }
}

function libIcon(cat?: string): string {
  if (cat === 'anime') return '🌸';
  if (cat === 'series') return '📺';
  if (cat === 'jav') return '🔞';
  return '🎞️';
}
</script>

<template>
  <aside class="mw-sidebar" aria-label="影视导航侧边栏">
    <!-- 快捷视图 -->
    <div class="sb-section">
      <button
        class="sb-item"
        :class="{ active: !activeSubPage && libraryId === 'all' && category === '' && !onlyWatched && !onlyLiked }"
        @click="emit('select-all')"
      >
        <span class="sb-label">🏠 全部影视</span>
        <span class="sb-count">{{ totalAll }}</span>
      </button>
      <button
        class="sb-item"
        :class="{ active: activeSubPage === 'discover' }"
        @click="emit('open-discover')"
      >
        <span class="sb-label">🔥 发现热门</span>
      </button>
      <button
        class="sb-item"
        :class="{ active: activeSubPage === 'watchlist' }"
        @click="emit('open-watchlist')"
      >
        <span class="sb-label">📌 想看清单</span>
        <span v-if="(watchlistCount || 0) > 0" class="sb-count">{{ watchlistCount }}</span>
      </button>
      <a
        href="#/hub?tab=bangumi"
        class="sb-item"
        style="text-decoration: none;"
        title="进入原生 AutoBangumi 自动追番、Mikan/Nyaa RSS 订阅与自动重命名入库"
      >
        <span class="sb-label">🌸 自动追番</span>
      </a>
      <button
        class="sb-item"
        :class="{ active: !activeSubPage && onlyLiked }"
        @click="emit('toggle-liked')"
      >
        <span class="sb-label">❤️ 喜欢 / 收藏</span>
        <span class="sb-count">{{ likedCount }}</span>
      </button>
      <button
        class="sb-item"
        :class="{ active: !activeSubPage && onlyWatched }"
        @click="emit('toggle-watched')"
      >
        <span class="sb-label">🕒 观看记录</span>
      </button>
      <button class="sb-item" @click="emit('open-playlist')">
        <span class="sb-label">📺 待播清单</span>
        <span class="sb-count">{{ playlistCount }}</span>
      </button>
    </div>

    <!-- 媒体库列表 -->
    <div class="sb-section">
      <div class="sb-head">
        <span>媒体库</span>
        <button class="sb-head-btn" title="管理影视库目录" @click="emit('open-libraries')">⚙️</button>
      </div>
      <div class="sb-list">
        <button
          v-for="lib in visibleLibraries"
          :key="lib.library_id"
          class="sb-item"
          :class="{ active: libraryId === lib.library_id }"
          :title="`${categoryLabel(lib.category)} · ${lib.root_path}`"
          @click="selectLibrary(lib.library_id)"
        >
          <span class="sb-label">{{ libIcon(lib.category) }} {{ lib.label }}</span>
          <span class="sb-count">{{ lib.movie_count }}</span>
        </button>
        <div v-if="!visibleLibraries.length" class="sb-empty">
          暂未配置目录
        </div>
      </div>
    </div>

    <!-- 分类筛选（支持单选与多选组合） -->
    <div class="sb-section">
      <div class="sb-head">
        <span>分类</span>
        <button
          class="sb-head-pill"
          :class="{ active: multiCatMode }"
          title="开启多选后可同时勾选多个类别"
          @click="toggleMultiCat"
        >
          {{ multiCatMode ? '✓ 多选' : '多选' }}
        </button>
      </div>
      <div class="sb-list">
        <button
          v-for="tab in visibleCategoryTabs"
          :key="tab.key"
          class="sb-item"
          :class="{ active: isCategoryActive(tab.key) }"
          @click="selectCategory(tab.key)"
        >
          <span class="sb-label">{{ tab.label }}</span>
          <span class="sb-count">{{ getCategoryCount(tab.key) }}</span>
        </button>
      </div>
    </div>
  </aside>
</template>

<style scoped>
.mw-sidebar {
  width: 216px;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding: 12px 10px;
  border-radius: 14px;
  background: rgba(13, 18, 29, 0.88);
  border: 1px solid rgba(148, 163, 184, 0.14);
  align-self: flex-start;
  position: sticky;
  top: 74px;
  max-height: calc(100vh - 94px);
  overflow-y: auto;
}

.sb-section {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.sb-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 4px 10px 2px;
  font-size: 11px;
  font-weight: 600;
  color: var(--muted);
  letter-spacing: 0.04em;
}

.sb-head-btn {
  border: none;
  background: transparent;
  padding: 2px 5px;
  font-size: 12px;
  color: var(--muted);
  border-radius: 6px;
}

.sb-head-btn:hover {
  background: rgba(148, 163, 184, 0.14);
  color: #fff;
}

.sb-head-pill {
  border: 1px solid rgba(148, 163, 184, 0.2);
  background: transparent;
  padding: 1px 7px;
  font-size: 10px;
  border-radius: 999px;
  color: var(--muted);
}

.sb-head-pill.active {
  background: rgba(56, 189, 248, 0.2);
  border-color: rgba(56, 189, 248, 0.5);
  color: #fff;
}

.sb-list {
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.sb-item {
  width: 100%;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 10px;
  border-radius: 10px;
  border: 1px solid transparent;
  background: transparent;
  color: rgba(226, 232, 240, 0.86);
  font-size: 13px;
  text-align: left;
  transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
}

.sb-item:hover {
  background: rgba(148, 163, 184, 0.1);
  border-color: rgba(148, 163, 184, 0.15);
  color: #fff;
}

.sb-item.active {
  background: linear-gradient(90deg, rgba(37, 99, 235, 0.85), rgba(59, 130, 246, 0.65));
  border-color: rgba(96, 165, 250, 0.55);
  color: #fff;
  font-weight: 600;
}

.sb-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sb-count {
  font-size: 11px;
  color: rgba(203, 213, 225, 0.72);
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}

.sb-item.active .sb-count {
  color: rgba(255, 255, 255, 0.92);
}

.sb-empty {
  font-size: 12px;
  color: var(--muted);
  padding: 6px 10px;
}

@media (max-width: 980px) {
  .mw-sidebar {
    width: 100%;
    position: static;
    max-height: none;
    flex-direction: row;
    flex-wrap: wrap;
    gap: 8px;
    padding: 10px;
  }

  .sb-section {
    flex-direction: row;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
  }

  .sb-list {
    flex-direction: row;
    flex-wrap: wrap;
  }

  .sb-head {
    padding: 2px 6px;
  }

  .sb-item {
    width: auto;
    padding: 5px 10px;
    font-size: 12px;
  }
}
</style>

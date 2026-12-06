<script setup lang="ts">
import { computed, ref } from 'vue';
import type { MovieLibrary } from '../../types';
import { categoryLabel, categoryTabs } from './movieUtils';

const props = defineProps<{
  category: string;
  groupBy: string;
  scrapeStatus: string;
  watchState: string;
  sortBy: string;
  libraryId: string;
  genre: string;
  year: string;
  query: string;
  onlyWatched: boolean;
  onlyLiked?: boolean;
  scanning: boolean;
  libraries: MovieLibrary[];
  genres: string[];
  years: string[];
  playlistCount: number;
  hideJav?: boolean;
  sidebarActive?: boolean;
  totalCount?: number;
}>();

const emit = defineEmits<{
  (e: 'update:category', val: string): void;
  (e: 'update:groupBy', val: string): void;
  (e: 'update:scrapeStatus', val: string): void;
  (e: 'update:watchState', val: string): void;
  (e: 'update:sortBy', val: string): void;
  (e: 'update:libraryId', val: string): void;
  (e: 'update:genre', val: string): void;
  (e: 'update:year', val: string): void;
  (e: 'update:query', val: string): void;
  (e: 'toggle-watched'): void;
  (e: 'search'): void;
  (e: 'filter-change'): void;
  (e: 'open-playlist'): void;
  (e: 'enqueue-visible'): void;
  (e: 'play-visible'): void;
  (e: 'batch-scrape'): void;
  (e: 'batch-organize-jav'): void;
  (e: 'rescan'): void;
  (e: 'open-libraries'): void;
}>();

const multiCatMode = ref(false);

const visibleCategoryTabs = computed(() =>
  props.hideJav ? categoryTabs.filter((t) => t.key !== 'jav') : categoryTabs
);

const visibleLibraries = computed(() =>
  props.hideJav ? props.libraries.filter((l) => l.category !== 'jav') : props.libraries
);

const selectedCats = computed(() =>
  props.category
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
);

function isTabActive(key: string): boolean {
  if (key === '') return selectedCats.value.length === 0;
  return selectedCats.value.includes(key);
}

function onCategoryClick(key: string) {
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

function toggleMultiCatMode() {
  multiCatMode.value = !multiCatMode.value;
  if (!multiCatMode.value && selectedCats.value.length > 1) {
    emit('update:category', selectedCats.value[0] || '');
    emit('filter-change');
  }
}

const currentHeading = computed(() => {
  if (props.onlyLiked) return '❤️ 喜欢 / 收藏';
  if (props.onlyWatched) return '🕒 观看记录';
  if (props.libraryId && props.libraryId !== 'all') {
    const lib = visibleLibraries.value.find((l) => l.library_id === props.libraryId);
    if (lib) return `🎞️ ${lib.label}`;
  }
  if (!selectedCats.value.length) return '🎬 全部影视';
  return selectedCats.value.map((c) => categoryLabel(c)).join(' + ');
});
</script>

<template>
  <div class="mw-toolbar-shell">
    <!-- Row 1: 标题 / 分类切换 + 搜索 + 核心入口 -->
    <div class="mw-bar-primary">
      <div v-if="sidebarActive" class="mw-view-heading">
        <h2>{{ currentHeading }}</h2>
        <span v-if="totalCount !== undefined" class="mw-view-count">已加载 {{ totalCount }} 项</span>
      </div>
      <div v-else class="mw-seg-tabs" role="tablist" aria-label="影视分类">
        <button
          v-for="tab in visibleCategoryTabs"
          :key="tab.key"
          class="mw-seg-btn"
          :class="{ active: isTabActive(tab.key) }"
          @click="onCategoryClick(tab.key)"
        >
          {{ tab.label }}
        </button>
        <button
          class="mw-seg-btn"
          :class="{ active: multiCatMode }"
          title="开启后可同时勾选多个类别组合浏览，配合分组展示"
          @click="toggleMultiCatMode"
        >
          ☑️ 多选
        </button>
      </div>

      <div class="mw-primary-right">
        <div class="mw-search-box">
          <input
            :value="query"
            type="text"
            :placeholder="hideJav ? '搜片名 / 导演 / 演员...' : '搜片名 / 导演 / 演员 / 番号...'"
            @input="emit('update:query', ($event.target as HTMLInputElement).value)"
            @keyup.enter="emit('search')"
          />
          <button class="btn-sm" @click="emit('search')">🔍 搜索</button>
        </div>

        <button
          class="btn-sm"
          :class="{ active: onlyWatched }"
          title="仅看有观看进度的影片"
          @click="emit('toggle-watched')"
        >
          🕒 观看记录
        </button>

        <button class="btn-sm" title="查看完整待播清单" @click="emit('open-playlist')">
          📺 待播 ({{ playlistCount }})
        </button>

        <button class="primary btn-sm" :disabled="scanning" @click="emit('rescan')">
          🔄 {{ scanning ? '提交中...' : '扫描影视库' }}
        </button>
      </div>
    </div>

    <!-- Row 2: 精细筛选条件 + 批量管理工具 -->
    <div class="mw-bar-secondary">
      <div class="mw-filters-group">
        <select
          v-if="!sidebarActive"
          :value="libraryId"
          @change="emit('update:libraryId', ($event.target as HTMLSelectElement).value); emit('filter-change')"
        >
          <option value="all">🗂️ 全部影视库</option>
          <option v-for="l in visibleLibraries" :key="l.library_id" :value="l.library_id">
            [{{ categoryLabel(l.category) }}] {{ l.label }} ({{ l.movie_count }})
          </option>
        </select>

        <select
          :value="genre"
          @change="emit('update:genre', ($event.target as HTMLSelectElement).value); emit('filter-change')"
        >
          <option value="">🎭 全部类型</option>
          <option v-for="g in genres" :key="g" :value="g">{{ g }}</option>
        </select>

        <select
          :value="year"
          @change="emit('update:year', ($event.target as HTMLSelectElement).value); emit('filter-change')"
        >
          <option value="">📅 全部年份</option>
          <option v-for="y in years" :key="y" :value="y">{{ y }}</option>
        </select>

        <select
          :value="scrapeStatus"
          title="按 NFO 刮削状态筛选"
          @change="emit('update:scrapeStatus', ($event.target as HTMLSelectElement).value); emit('filter-change')"
        >
          <option value="all">📋 全部状态</option>
          <option value="unscraped">⏳ 待刮削</option>
          <option value="scraped">✅ 已刮削</option>
        </select>

        <select
          :value="watchState"
          title="按已观看状态筛选"
          @change="emit('update:watchState', ($event.target as HTMLSelectElement).value); emit('filter-change')"
        >
          <option value="all">👁️ 观看状态</option>
          <option value="watched">✓ 已观看</option>
          <option value="in_progress">▶ 观看中</option>
          <option value="unwatched">○ 未观看</option>
        </select>

        <select
          :value="sortBy"
          title="排序方式"
          @change="emit('update:sortBy', ($event.target as HTMLSelectElement).value); emit('filter-change')"
        >
          <option value="recent">🕒 最近更新</option>
          <option value="user_rating">⭐ 我的评分</option>
          <option value="rating">🏆 站点评分</option>
          <option value="year">📅 发行年份</option>
          <option value="title">🔤 片名排序</option>
        </select>

        <select
          :value="groupBy"
          title="按多个类别或演员分组展示"
          @change="emit('update:groupBy', ($event.target as HTMLSelectElement).value)"
        >
          <option value="none">📑 平铺展示</option>
          <option value="actor">👤 按演员分组</option>
          <option value="category">🎬 按类别分组</option>
          <option value="genre">🎭 按类型分组</option>
          <option value="category_genre">🧩 类别 × 类型</option>
          <option value="year">📅 按年份分组</option>
          <option value="library">🗂️ 按影视库分组</option>
        </select>
      </div>

      <div class="mw-tools-group">
        <button class="btn-sm" title="清空待播清单并从当前筛选第一部连播" @click="emit('play-visible')">▶ 连播本页</button>
        <button class="btn-sm" title="把当前筛选结果加入待播清单" @click="emit('enqueue-visible')">➕ 全部待播</button>
        <button class="btn-sm" title="将未刮削作品加入后台队列批量刮削" @click="emit('batch-scrape')">✨ 批量刮削</button>
        <button
          v-if="!hideJav && (category === 'jav' || category === '')"
          class="btn-sm"
          title="按番号整理 JAV 目录结构并生成双封面/NFO"
          @click="emit('batch-organize-jav')"
        >
          📦 整理 JAV
        </button>
        <button class="btn-sm" @click="emit('open-libraries')">⚙️ 目录 ({{ visibleLibraries.length }})</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mw-toolbar-shell {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 12px;
  border-radius: 12px;
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid var(--border);
}

.mw-bar-primary,
.mw-bar-secondary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.mw-bar-secondary {
  padding-top: 8px;
  border-top: 1px solid rgba(148, 163, 184, 0.14);
}

.mw-seg-tabs {
  display: inline-flex;
  gap: 3px;
  flex-wrap: wrap;
  padding: 3px;
  border-radius: 9px;
  background: var(--ui-surface-sunken);
  border: 1px solid rgba(148, 163, 184, 0.16);
}

.mw-seg-btn {
  padding: 4px 10px;
  font-size: 12px;
  border-radius: 7px;
  border-color: transparent;
  background: transparent;
}

.mw-seg-btn.active {
  background: rgba(56, 189, 248, 0.22);
  border-color: rgba(56, 189, 248, 0.45);
  color: #fff;
  font-weight: 600;
}

.mw-view-heading {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.mw-view-heading h2 {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: #fff;
}

.mw-view-count {
  font-size: 12px;
  color: var(--muted);
}

.mw-primary-right,
.mw-filters-group,
.mw-tools-group {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.mw-search-box {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.mw-search-box input {
  width: 210px;
  padding: 4px 9px;
  font-size: 12px;
}

.mw-filters-group select {
  padding: 4px 8px;
  font-size: 12px;
}
</style>

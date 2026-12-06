<script setup lang="ts">
import type { MovieLibrary } from '../../types';
import { categoryLabel, categoryTabs } from './movieUtils';

defineProps<{
  category: string;
  scrapeStatus: string;
  libraryId: string;
  genre: string;
  year: string;
  query: string;
  onlyWatched: boolean;
  scanning: boolean;
  libraries: MovieLibrary[];
  genres: string[];
  years: string[];
  playlistCount: number;
}>();

const emit = defineEmits<{
  (e: 'update:category', val: string): void;
  (e: 'update:scrapeStatus', val: string): void;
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

function onCategoryClick(key: string) {
  emit('update:category', key);
  emit('filter-change');
}
</script>

<template>
  <div class="mw-toolbar-shell">
    <!-- Row 1: 分类切换 + 搜索 + 核心入口 -->
    <div class="mw-bar-primary">
      <div class="mw-seg-tabs" role="tablist" aria-label="影视分类">
        <button
          v-for="tab in categoryTabs"
          :key="tab.key"
          class="mw-seg-btn"
          :class="{ active: category === tab.key }"
          @click="onCategoryClick(tab.key)"
        >
          {{ tab.label }}
        </button>
      </div>

      <div class="mw-primary-right">
        <div class="mw-search-box">
          <input
            :value="query"
            type="text"
            placeholder="搜片名 / 导演 / 演员 / 番号..."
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
          :value="libraryId"
          @change="emit('update:libraryId', ($event.target as HTMLSelectElement).value); emit('filter-change')"
        >
          <option value="all">🗂️ 全部影视库</option>
          <option v-for="l in libraries" :key="l.library_id" :value="l.library_id">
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
      </div>

      <div class="mw-tools-group">
        <button class="btn-sm" title="清空待播清单并从当前筛选第一部连播" @click="emit('play-visible')">▶ 连播本页</button>
        <button class="btn-sm" title="把当前筛选结果加入待播清单" @click="emit('enqueue-visible')">➕ 全部待播</button>
        <button class="btn-sm" title="将未刮削作品加入后台队列批量刮削" @click="emit('batch-scrape')">✨ 批量刮削</button>
        <button
          v-if="category === 'jav' || category === ''"
          class="btn-sm"
          title="按番号整理 JAV 目录结构并生成双封面/NFO"
          @click="emit('batch-organize-jav')"
        >
          📦 整理 JAV
        </button>
        <button class="btn-sm" @click="emit('open-libraries')">⚙️ 目录 ({{ libraries.length }})</button>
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

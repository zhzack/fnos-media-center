<script setup lang="ts">
import { computed, ref } from 'vue';
import type { MovieLibrary } from '../../types';
import { categoryTabs, type CoverOrientation } from './movieUtils';

const props = defineProps<{
  category: string;
  groupBy: string;
  cardDensity?: 'compact' | 'normal' | 'large' | 'list';
  coverOrientation?: CoverOrientation;
  scrapeStatus: string;
  watchState: string;
  sortBy: string;
  libraryId: string;
  genre: string;
  year: string;
  decade: string;
  resolution: string;
  dynamicRange: string;
  audioSpec: string;
  country: string;
  collection?: string;
  query: string;
  onlyWatched: boolean;
  onlyLiked?: boolean;
  scanning: boolean;
  libraries: MovieLibrary[];
  genres: string[];
  years: string[];
  countries?: string[];
  collections?: string[];
  playlistCount: number;
  hideJav?: boolean;
  sidebarActive?: boolean;
  totalCount?: number;
}>();

const emit = defineEmits<{
  (e: 'update:category', val: string): void;
  (e: 'update:groupBy', val: string): void;
  (e: 'update:cardDensity', val: 'compact' | 'normal' | 'large' | 'list'): void;
  (e: 'update:coverOrientation', val: CoverOrientation): void;
  (e: 'update:scrapeStatus', val: string): void;
  (e: 'update:watchState', val: string): void;
  (e: 'update:sortBy', val: string): void;
  (e: 'update:libraryId', val: string): void;
  (e: 'update:genre', val: string): void;
  (e: 'update:year', val: string): void;
  (e: 'update:decade', val: string): void;
  (e: 'update:resolution', val: string): void;
  (e: 'update:dynamicRange', val: string): void;
  (e: 'update:audioSpec', val: string): void;
  (e: 'update:country', val: string): void;
  (e: 'update:collection', val: string): void;
  (e: 'update:query', val: string): void;
  (e: 'toggle-watched'): void;
  (e: 'toggle-liked'): void;
  (e: 'reset-filters'): void;
  (e: 'search'): void;
  (e: 'filter-change'): void;
  (e: 'open-playlist'): void;
  (e: 'enqueue-visible'): void;
  (e: 'play-visible'): void;
  (e: 'batch-scrape'): void;
  (e: 'backfill-posters'): void;
  (e: 'backfill-metadata'): void;
  (e: 'backfill-subtitles'): void;
  (e: 'batch-organize-jav'): void;
  (e: 'rescan'): void;
  (e: 'open-libraries'): void;
}>();

const multiCatMode = ref(false);
const filterPanelOpen = ref(false);
const manageMenuOpen = ref(false);

const resolutionOptions = [
  { key: '', label: '全部' },
  { key: '4K', label: '4K' },
  { key: '1080P', label: '1080P' },
  { key: '720P', label: '720P' },
  { key: '480P', label: '480P' },
  { key: 'other', label: '其他' },
];

const dynamicRangeOptions = [
  { key: '', label: '全部' },
  { key: 'DV', label: '杜比视界' },
  { key: 'HDR10', label: 'HDR10' },
  { key: 'SDR', label: 'SDR' },
];

const audioOptions = [
  { key: '', label: '全部' },
  { key: 'Atmos', label: '杜比全景声' },
  { key: 'TrueHD', label: 'TrueHD' },
  { key: 'DTS', label: 'DTS' },
  { key: 'DD+', label: '杜比环绕 (DD+)' },
  { key: 'AAC', label: 'AAC' },
  { key: 'Stereo', label: '立体声' },
  { key: 'Other', label: '其他' },
];

const decadeOptions = [
  { key: '', label: '全部' },
  { key: 'this_year', label: '今年' },
  { key: '2020s', label: '2020年代' },
  { key: '2010s', label: '2010年代' },
  { key: '2000s', label: '2000年代' },
  { key: '1990s', label: '1990年代' },
  { key: '1980s', label: '1980年代' },
  { key: 'older', label: '更早' },
];

const visibleCategoryTabs = computed(() =>
  props.hideJav ? categoryTabs.filter((t) => t.key !== 'jav') : categoryTabs
);

const visibleLibraries = computed(() =>
  props.hideJav ? props.libraries.filter((l) => l.category !== 'jav') : props.libraries
);

const countryOptions = computed(() => {
  const base = ['欧美', '华语'];
  const merged = [...base];
  for (const c of props.countries || []) {
    if (!merged.includes(c)) merged.push(c);
  }
  return merged;
});

const selectedCats = computed(() =>
  props.category
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
);

const activeFilterCount = computed(() => {
  let count = 0;
  if (props.category) count += 1;
  if (props.genre) count += 1;
  if (props.year || props.decade) count += 1;
  if (props.resolution) count += 1;
  if (props.dynamicRange) count += 1;
  if (props.audioSpec) count += 1;
  if (props.country) count += 1;
  if (props.collection) count += 1;
  if (props.scrapeStatus !== 'all') count += 1;
  if (props.watchState !== 'all') count += 1;
  if (props.onlyLiked) count += 1;
  return count;
});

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
</script>

<template>
  <div class="mw-toolbar-shell" @click="manageMenuOpen = false">
    <!-- 单行紧凑观影控制栏：筛选/排序/分组/视图 + 搜索/待播/库管理菜单 -->
    <div class="mw-bar-primary">
      <div class="mw-left-cluster">
        <button
          class="btn-sm mw-filter-trigger"
          :class="{ active: filterPanelOpen || activeFilterCount > 0 }"
          @click="filterPanelOpen = !filterPanelOpen"
        >
          <span>筛选</span>
          <span v-if="activeFilterCount > 0" class="mw-filter-badge">{{ activeFilterCount }}</span>
          <span>{{ filterPanelOpen ? '▴' : '▾' }}</span>
        </button>

        <button v-if="activeFilterCount > 0" class="btn-sm" title="清空当前全部筛选条件" @click="emit('reset-filters')">
          ↺ 重置
        </button>

        <select
          :value="sortBy"
          class="mw-slim-select"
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
          class="mw-slim-select"
          title="分组方式"
          @change="emit('update:groupBy', ($event.target as HTMLSelectElement).value)"
        >
          <option value="none">📑 平铺展示</option>
          <option value="collection">📚 系列合集</option>
          <option value="actor">👤 按演员</option>
          <option v-if="!hideJav" value="jav_prefix">🏷️ 番号前缀</option>
          <option value="category">🎬 按类别</option>
          <option value="genre">🎭 按类型</option>
          <option value="category_genre">🧩 类别 × 类型</option>
          <option value="year">📅 按年份</option>
          <option value="library">🗂️ 按媒体库</option>
        </select>

        <select
          :value="cardDensity || 'normal'"
          class="mw-slim-select"
          title="海报密度"
          @change="emit('update:cardDensity', ($event.target as HTMLSelectElement).value as any)"
        >
          <option value="normal">▦ 标准</option>
          <option value="compact">⊞ 紧凑</option>
          <option value="large">🖼️ 大图</option>
          <option value="list">☰ 列表</option>
        </select>

        <button class="btn-sm" :class="{ active: coverOrientation === 'landscape' }" title="切换竖屏海报 / 横屏宽图" @click="emit('update:coverOrientation', coverOrientation === 'landscape' ? 'poster' : 'landscape')">
          {{ coverOrientation === 'landscape' ? '▭ 横版' : '▯ 竖版' }}
        </button>

        <span v-if="totalCount !== undefined" class="mw-view-count">{{ totalCount }} 部</span>
      </div>

      <div class="mw-primary-right">
        <div class="mw-search-box">
          <input
            :value="query"
            type="text"
            :placeholder="hideJav ? '过滤当前墙：片名 / 导演 / 演员...' : '过滤当前墙：片名 / 演员 / 番号...'"
            @input="emit('update:query', ($event.target as HTMLInputElement).value)"
            @keyup.enter="emit('search')"
          />
          <button class="btn-sm" @click="emit('search')">🔍</button>
        </div>

        <button class="btn-sm" title="查看待播清单" @click="emit('open-playlist')">
          📺 待播 ({{ playlistCount }})
        </button>

        <div class="mw-manage-wrap" @click.stop>
          <button
            class="btn-sm"
            :class="{ active: manageMenuOpen || scanning }"
            title="扫描、连播、批量刮削与目录运维"
            @click="manageMenuOpen = !manageMenuOpen"
          >
            {{ scanning ? '⏳ 扫描中' : '⚙ 库管理 ▾' }}
          </button>
          <div v-if="manageMenuOpen" class="mw-manage-menu">
            <div class="mw-manage-group-title">播放队列</div>
            <button class="mw-manage-item" @click="manageMenuOpen = false; emit('play-visible')">▶ 连播当前列表</button>
            <button class="mw-manage-item" @click="manageMenuOpen = false; emit('enqueue-visible')">➕ 全部加入待播</button>
            <div class="mw-manage-divider"></div>
            <div class="mw-manage-group-title">片库维护</div>
            <button class="mw-manage-item" :disabled="scanning" @click="manageMenuOpen = false; emit('rescan')">🔄 扫描影视库</button>
            <button class="mw-manage-item" @click="manageMenuOpen = false; emit('batch-scrape')">✨ 批量刮削未匹配</button>
            <button class="mw-manage-item" @click="manageMenuOpen = false; emit('backfill-posters')">🖼️ 补齐缺失封面</button>
            <button class="mw-manage-item" @click="manageMenuOpen = false; emit('backfill-metadata')">🌍 补全地区与系列</button>
            <button class="mw-manage-item" @click="manageMenuOpen = false; emit('backfill-subtitles')">💬 补齐外语片中文字幕</button>
            <button v-if="!hideJav && (category === 'jav' || category === '')" class="mw-manage-item" @click="manageMenuOpen = false; emit('batch-organize-jav')">📦 批量整理 JAV</button>
            <div class="mw-manage-divider"></div>
            <button class="mw-manage-item" @click="manageMenuOpen = false; emit('open-libraries')">🗂️ 管理影视库目录 ({{ visibleLibraries.length }})</button>
          </div>
        </div>
      </div>
    </div>

    <!-- 飞牛风格：可展开/收起多维详细筛选矩阵面板 -->
    <div v-if="filterPanelOpen" class="mw-filter-drawer">
      <div class="mw-f-row">
        <span class="mw-f-label">影视分类</span>
        <div class="mw-f-chips">
          <button
            v-for="tab in visibleCategoryTabs"
            :key="tab.key"
            class="mw-f-chip"
            :class="{ active: isTabActive(tab.key) }"
            @click="onCategoryClick(tab.key)"
          >
            {{ tab.label }}
          </button>
          <button
            class="mw-f-chip"
            :class="{ active: multiCatMode }"
            title="开启后可同时勾选多个类别"
            @click="toggleMultiCatMode"
          >
            {{ multiCatMode ? '✓ 多选' : '+ 多选' }}
          </button>
        </div>
      </div>

      <div v-if="genres.length" class="mw-f-row">
        <span class="mw-f-label">类型</span>
        <div class="mw-f-chips">
          <button
            class="mw-f-chip"
            :class="{ active: genre === '' }"
            @click="emit('update:genre', ''); emit('filter-change')"
          >
            全部
          </button>
          <button
            v-for="g in genres"
            :key="g"
            class="mw-f-chip"
            :class="{ active: genre === g }"
            @click="emit('update:genre', genre === g ? '' : g); emit('filter-change')"
          >
            {{ g }}
          </button>
        </div>
      </div>

      <div v-if="collections && collections.length" class="mw-f-row">
        <span class="mw-f-label">系列合集</span>
        <div class="mw-f-chips">
          <button
            class="mw-f-chip"
            :class="{ active: !collection }"
            @click="emit('update:collection', ''); emit('filter-change')"
          >
            全部
          </button>
          <button
            v-for="col in collections"
            :key="col"
            class="mw-f-chip"
            :class="{ active: collection === col }"
            @click="emit('update:collection', collection === col ? '' : col); emit('filter-change')"
          >
            📚 {{ col }}
          </button>
        </div>
      </div>

      <div class="mw-f-row">
        <span class="mw-f-label">分辨率</span>
        <div class="mw-f-chips">
          <button
            v-for="opt in resolutionOptions"
            :key="opt.key || 'all'"
            class="mw-f-chip"
            :class="{ active: resolution === opt.key }"
            @click="emit('update:resolution', opt.key); emit('filter-change')"
          >
            {{ opt.label }}
          </button>
        </div>
      </div>

      <div class="mw-f-row">
        <span class="mw-f-label">视频动态范围</span>
        <div class="mw-f-chips">
          <button
            v-for="opt in dynamicRangeOptions"
            :key="opt.key || 'all'"
            class="mw-f-chip"
            :class="{ active: dynamicRange === opt.key }"
            @click="emit('update:dynamicRange', opt.key); emit('filter-change')"
          >
            {{ opt.label }}
          </button>
        </div>
      </div>

      <div class="mw-f-row">
        <span class="mw-f-label">音频规格</span>
        <div class="mw-f-chips">
          <button
            v-for="opt in audioOptions"
            :key="opt.key || 'all'"
            class="mw-f-chip"
            :class="{ active: audioSpec === opt.key }"
            @click="emit('update:audioSpec', opt.key); emit('filter-change')"
          >
            {{ opt.label }}
          </button>
        </div>
      </div>

      <div class="mw-f-row">
        <span class="mw-f-label">国家/地区</span>
        <div class="mw-f-chips">
          <button
            class="mw-f-chip"
            :class="{ active: country === '' }"
            @click="emit('update:country', ''); emit('filter-change')"
          >
            全部
          </button>
          <button
            v-for="c in countryOptions"
            :key="c"
            class="mw-f-chip"
            :class="{ active: country === c }"
            @click="emit('update:country', country === c ? '' : c); emit('filter-change')"
          >
            {{ c }}
          </button>
        </div>
      </div>

      <div class="mw-f-row">
        <span class="mw-f-label">发行年份</span>
        <div class="mw-f-chips">
          <button
            v-for="opt in decadeOptions"
            :key="opt.key || 'all'"
            class="mw-f-chip"
            :class="{ active: decade === opt.key && !year }"
            @click="emit('update:year', ''); emit('update:decade', opt.key); emit('filter-change')"
          >
            {{ opt.label }}
          </button>
          <select
            :value="year"
            class="mw-f-year-select"
            title="精确年份"
            @change="emit('update:decade', ''); emit('update:year', ($event.target as HTMLSelectElement).value); emit('filter-change')"
          >
            <option value="">精确年份</option>
            <option v-for="y in years" :key="y" :value="y">{{ y }}</option>
          </select>
        </div>
      </div>

      <div class="mw-f-row">
        <span class="mw-f-label">匹配状态</span>
        <div class="mw-f-chips">
          <button
            v-for="opt in [
              { key: 'all', label: '全部' },
              { key: 'unscraped', label: '未匹配 / 待刮削' },
              { key: 'missing_poster', label: '🖼️ 缺封面' },
              { key: 'scraped', label: '已匹配 (NFO)' },
            ]"
            :key="opt.key"
            class="mw-f-chip"
            :class="{ active: scrapeStatus === opt.key }"
            @click="emit('update:scrapeStatus', opt.key); emit('filter-change')"
          >{{ opt.label }}</button>
        </div>
      </div>

      <div class="mw-f-row">
        <span class="mw-f-label">观看与收藏</span>
        <div class="mw-f-chips">
          <button
            class="mw-f-chip"
            :class="{ active: watchState === 'all' && !onlyLiked }"
            @click="emit('update:watchState', 'all'); if (onlyLiked) emit('toggle-liked'); else emit('filter-change')"
          >
            全部
          </button>
          <button
            class="mw-f-chip"
            :class="{ active: watchState === 'watched' }"
            @click="emit('update:watchState', watchState === 'watched' ? 'all' : 'watched'); emit('filter-change')"
          >
            已观看
          </button>
          <button
            class="mw-f-chip"
            :class="{ active: watchState === 'in_progress' }"
            @click="emit('update:watchState', watchState === 'in_progress' ? 'all' : 'in_progress'); emit('filter-change')"
          >
            观看中
          </button>
          <button
            class="mw-f-chip"
            :class="{ active: watchState === 'unwatched' }"
            @click="emit('update:watchState', watchState === 'unwatched' ? 'all' : 'unwatched'); emit('filter-change')"
          >
            未观看
          </button>
          <button
            class="mw-f-chip"
            :class="{ active: onlyLiked }"
            @click="emit('toggle-liked')"
          >
            ❤️ 我的喜欢
          </button>
        </div>
      </div>

      <div class="mw-f-footer">
        <button v-if="activeFilterCount > 0" class="btn-sm" @click="emit('reset-filters')">
          ↺ 清空全部筛选
        </button>
        <button class="mw-f-collapse" @click="filterPanelOpen = false">
          收起 ⌃
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mw-toolbar-shell {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 14px;
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
}

.mw-bar-primary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.mw-manage-wrap { position: relative; }
.mw-manage-menu {
  position: absolute; top: calc(100% + 6px); right: 0; z-index: 40; min-width: 210px;
  padding: 8px; border-radius: var(--radius-md); background: var(--bg-raised);
  border: 1px solid var(--border-default); box-shadow: var(--shadow-2);
  display: flex; flex-direction: column; gap: 3px;
}
.mw-manage-group-title { font-size: 11px; color: var(--fg-muted); padding: 4px 8px 2px; }
.mw-manage-divider { height: 1px; background: var(--border-subtle); margin: 4px 0; }
.mw-manage-item {
  text-align: left; padding: 7px 10px; border-radius: var(--radius-sm); border: none;
  background: transparent; color: var(--fg-default); font-size: 12.5px; cursor: pointer;
}
.mw-manage-item:hover:not(:disabled) { background: var(--bg-hover); color: var(--brand); }
.mw-manage-item:disabled { opacity: 0.55; cursor: not-allowed; }

.mw-left-cluster,
.mw-primary-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.mw-view-count {
  font-size: 12px;
  color: var(--fg-muted);
}

.mw-filter-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  border-radius: 999px;
  padding: 4px 12px;
}

.mw-filter-badge {
  font-size: 10px;
  padding: 0 5px;
  border-radius: 999px;
  background: var(--brand);
  color: var(--fg-inverse);
  font-weight: 700;
}

.mw-slim-select {
  padding: 4px 10px;
  font-size: 12px;
  border-radius: 999px;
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

.mw-filter-drawer {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  border: 1px solid var(--border-subtle);
}

.mw-f-row {
  display: flex;
  align-items: flex-start;
  gap: 12px;
}

.mw-f-label {
  width: 84px;
  flex-shrink: 0;
  font-size: 12px;
  color: var(--fg-muted);
  padding-top: 3px;
}

.mw-f-chips {
  flex: 1;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  align-items: center;
}

.mw-f-chip {
  padding: 2px 10px;
  font-size: 12px;
  border-radius: 6px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--fg-default);
}

.mw-f-chip:hover {
  background: var(--bg-hover);
  color: var(--fg-default);
}

.mw-f-chip.active {
  color: var(--brand);
  background: var(--brand-surface);
  border-color: var(--brand);
  font-weight: 600;
}

.mw-f-year-select { padding: 2px 8px; font-size: 12px; }
.mw-f-footer { display: flex; align-items: center; justify-content: center; gap: 14px; padding-top: 6px; border-top: 1px solid var(--border-subtle); }
.mw-f-collapse { border: none; background: transparent; color: var(--fg-muted); font-size: 12px; padding: 2px 10px; }
.mw-f-collapse:hover { color: var(--fg-default); }
@media (max-width: 720px) {
  .mw-f-row { flex-direction: column; gap: 4px; }
  .mw-f-label { width: auto; }
}
</style>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue';
import type { Stats } from '../types';

const props = defineProps<{
  stats?: Stats | null;
  movieTotal?: number | null;
  runningTasks?: number;
  theme?: 'dark' | 'light';
  sidebarCollapsed?: boolean;
}>();

const emit = defineEmits<{
  (e: 'toggle-sidebar'): void;
  (e: 'open-tasks'): void;
  (e: 'show-help'): void;
  (e: 'toggle-theme'): void;
  (e: 'navigate', tab: string): void;
}>();

const searchInput = ref<HTMLInputElement | null>(null);
const query = ref('');
const openMenu = ref(false);

const QUICK_DESTINATIONS = [
  { tab: 'photos', label: '空间相册', hint: '照片与时间轴浏览', keys: '相册 照片 photo photos' },
  { tab: 'videos', label: '自拍视频', hint: '视频剪辑与列表', keys: '自拍 视频 video videos' },
  { tab: 'movies', label: '影视墙', hint: '电影 / 剧集 / 收藏', keys: '影视 电影 剧集 movie movies' },
  { tab: 'hub', label: '搜片与追番', hint: '万能搜片 / AutoBangumi / 下载队列', keys: '搜片 下载 追番 hub bangumi' },
  { tab: 'studio3d', label: '3D 重建与算力', hint: '高斯重建 / 算力节点', keys: '3d 算力 重建 studio' },
  { tab: 'duplicates', label: '重复查重', hint: 'MD5 / 副本识别清理', keys: '查重 重复 dup duplicates' },
  { tab: 'trash', label: '回收站', hint: '已删除媒体恢复与清空', keys: '回收站 删除 trash' },
  { tab: 'settings', label: '系统设置', hint: '播放偏好 / 代理 / 存储挂载', keys: '设置 配置 settings' },
];

const filteredDestinations = computed(() => {
  const q = query.value.trim().toLowerCase();
  if (!q) return QUICK_DESTINATIONS;
  return QUICK_DESTINATIONS.filter(
    (d) => d.label.toLowerCase().includes(q) || d.keys.includes(q) || d.hint.toLowerCase().includes(q),
  );
});

function pickDestination(tab: string) {
  openMenu.value = false;
  query.value = '';
  searchInput.value?.blur();
  emit('navigate', tab);
}

function submitFirst() {
  const first = filteredDestinations.value[0];
  if (first) {
    pickDestination(first.tab);
  }
}

function handleSearchBlur() {
  window.setTimeout(() => {
    openMenu.value = false;
  }, 150);
}

function formatCompact(n?: number | null): string {
  if (n === null || n === undefined) return '—';
  if (n >= 10000) return `${(n / 1000).toFixed(1)}k`;
  return n.toLocaleString();
}

function onGlobalKeydown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault();
    openMenu.value = true;
    searchInput.value?.focus();
    searchInput.value?.select();
  } else if (e.key === 'Escape' && openMenu.value) {
    openMenu.value = false;
    searchInput.value?.blur();
  }
}

onMounted(() => window.addEventListener('keydown', onGlobalKeydown));
onUnmounted(() => window.removeEventListener('keydown', onGlobalKeydown));
</script>

<template>
  <header class="v2-topbar">
    <div class="v2-brand-group">
      <button
        type="button"
        class="v2-icon-btn v2-collapse-btn"
        :title="props.sidebarCollapsed ? '展开侧边栏' : '收起侧边栏'"
        @click="emit('toggle-sidebar')"
      >
        <svg viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h16" /></svg>
      </button>
      <div class="v2-brand-mark" aria-hidden="true">
        <svg viewBox="0 0 24 24">
          <rect x="3" y="4" width="18" height="16" rx="2.5" />
          <path d="M3 15l5-5 4 4 3-3 6 6" />
        </svg>
      </div>
      <span class="v2-brand-name">媒体中心</span>
    </div>

    <div class="v2-search-wrap">
      <div class="v2-search" @click="searchInput?.focus()">
        <svg viewBox="0 0 24 24"><circle cx="11" cy="11" r="7" /><path d="M20 20l-3.5-3.5" /></svg>
        <input
          ref="searchInput"
          v-model="query"
          type="search"
          placeholder="快速跳转模块：照片、影视、追番、设置…"
          @focus="openMenu = true"
          @blur="handleSearchBlur"
          @keydown.enter.prevent="submitFirst"
        />
        <span class="v2-kbd">⌘K</span>
      </div>
      <div v-if="openMenu" class="v2-search-pop" role="listbox">
        <button
          v-for="d in filteredDestinations"
          :key="d.tab"
          type="button"
          class="v2-search-opt"
          @mousedown.prevent="pickDestination(d.tab)"
        >
          <span class="v2-search-opt-title">{{ d.label }}</span>
          <span class="v2-search-opt-hint">{{ d.hint }}</span>
        </button>
        <div v-if="!filteredDestinations.length" class="v2-search-empty">未找到匹配功能模块</div>
      </div>
    </div>

    <div class="v2-top-summary">
      <span v-if="props.stats" class="v2-stat-chip" title="已索引活跃照片 / 视频 / 影视数量">
        {{ formatCompact(props.stats.active_photos) }} 照片 · {{ props.stats.video_count || 0 }} 视频
        <template v-if="props.movieTotal !== null && props.movieTotal !== undefined">
          · {{ props.movieTotal }} 影视
        </template>
      </span>
    </div>

    <div class="v2-top-actions">
      <button
        type="button"
        class="v2-icon-btn"
        title="查看后台任务队列"
        @click="emit('open-tasks')"
      >
        <svg viewBox="0 0 24 24">
          <path d="M12 3v3M12 18v3M3 12h3M18 12h3" />
          <circle cx="12" cy="12" r="4" />
        </svg>
        <span v-if="(props.runningTasks || 0) > 0" class="v2-dot" />
      </button>

      <button
        type="button"
        class="v2-icon-btn"
        title="快捷键与帮助"
        @click="emit('show-help')"
      >
        <svg viewBox="0 0 24 24">
          <circle cx="12" cy="12" r="9" />
          <path d="M9.5 9.2a2.6 2.6 0 014.9 1c0 1.8-2.4 2.2-2.4 3.6" />
          <circle cx="12" cy="17.2" r="0.6" fill="currentColor" />
        </svg>
      </button>

      <button
        type="button"
        class="v2-icon-btn"
        :title="props.theme === 'light' ? '切换暗色主题' : '切换浅色主题'"
        @click="emit('toggle-theme')"
      >
        <svg v-if="props.theme === 'light'" viewBox="0 0 24 24">
          <path d="M21 12.8A9 9 0 1111.2 3a7 7 0 109.8 9.8z" />
        </svg>
        <svg v-else viewBox="0 0 24 24">
          <circle cx="12" cy="12" r="4" />
          <path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" />
        </svg>
      </button>

      <div class="v2-avatar" title="飞牛 NAS 空间相册">G</div>
    </div>
  </header>
</template>

<style scoped>
.v2-topbar {
  grid-column: 1 / -1;
  position: sticky;
  top: 0;
  z-index: var(--ui-z-header);
  height: var(--topbar-h);
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  padding: 0 var(--sp-4) 0 var(--sp-3);
  background: var(--bg-surface);
  border-bottom: 1px solid var(--border-subtle);
}
.v2-brand-group {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-shrink: 0;
}
.v2-brand-mark {
  width: 26px;
  height: 26px;
  border-radius: 7px;
  background: var(--brand);
  display: grid;
  place-items: center;
  flex-shrink: 0;
}
.v2-brand-mark svg {
  width: 15px;
  height: 15px;
  stroke: var(--fg-inverse);
  fill: none;
  stroke-width: 1.8;
}
.v2-brand-name {
  font-size: 14px;
  font-weight: 600;
  letter-spacing: -0.01em;
  color: var(--fg-default);
  white-space: nowrap;
}
.v2-search-wrap {
  position: relative;
  flex: 0 1 380px;
  margin-left: var(--sp-2);
}
.v2-search {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  height: 34px;
  padding: 0 var(--sp-3);
  border: 1px solid var(--border-subtle);
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
  color: var(--fg-muted);
  cursor: text;
  transition: border-color var(--dur-fast) var(--ease), background var(--dur-fast) var(--ease);
}
.v2-search:hover { border-color: var(--border-default); }
.v2-search:focus-within {
  border-color: var(--brand);
  background: var(--bg-surface);
  box-shadow: 0 0 0 3px var(--brand-surface);
}
.v2-search svg {
  width: 15px;
  height: 15px;
  stroke: currentColor;
  fill: none;
  stroke-width: 1.7;
  flex-shrink: 0;
}
.v2-search input {
  flex: 1;
  min-width: 0;
  border: none;
  background: transparent;
  padding: 0;
  font-size: 13px;
  color: var(--fg-default);
  box-shadow: none;
}
.v2-search input:focus { outline: none; box-shadow: none; background: transparent; }
.v2-search input:hover { background: transparent; border: none; }
.v2-kbd {
  font-size: 11px;
  padding: 1px 5px;
  border: 1px solid var(--border-default);
  border-radius: var(--radius-xs);
  background: var(--bg-surface);
  color: var(--fg-muted);
  font-family: var(--font-mono);
  flex-shrink: 0;
}
.v2-search-pop {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  right: 0;
  background: var(--bg-raised);
  border: 1px solid var(--border-default);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-3);
  padding: var(--sp-1);
  display: flex;
  flex-direction: column;
  gap: 2px;
  z-index: var(--ui-z-modal);
}
.v2-search-opt {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
  padding: 7px 10px;
  border: none;
  border-radius: var(--radius-sm);
  background: transparent;
  text-align: left;
}
.v2-search-opt:hover { background: var(--bg-hover); border: none; }
.v2-search-opt-title { font-size: 13px; font-weight: 500; color: var(--fg-default); }
.v2-search-opt-hint { font-size: 11px; color: var(--fg-subtle); }
.v2-search-empty { padding: 10px; text-align: center; font-size: 12px; color: var(--fg-muted); }

.v2-top-summary {
  margin-left: auto;
  display: flex;
  align-items: center;
}
.v2-stat-chip {
  font-size: 11.5px;
  color: var(--fg-muted);
  background: var(--bg-sunken);
  border: 1px solid var(--border-subtle);
  padding: 3px 10px;
  border-radius: var(--radius-full);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.v2-top-actions {
  display: flex;
  align-items: center;
  gap: var(--sp-1);
}
.v2-icon-btn {
  width: 34px;
  height: 34px;
  padding: 0;
  border: none;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--fg-muted);
  display: grid;
  place-items: center;
  position: relative;
}
.v2-icon-btn:hover { background: var(--bg-hover); color: var(--fg-default); border: none; }
.v2-icon-btn svg {
  width: 17px;
  height: 17px;
  stroke: currentColor;
  fill: none;
  stroke-width: 1.7;
}
.v2-dot {
  position: absolute;
  top: 7px;
  right: 7px;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--accent-v2);
  border: 1.5px solid var(--bg-surface);
}
.v2-avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: var(--brand-surface);
  color: var(--brand);
  display: grid;
  place-items: center;
  font-size: 11px;
  font-weight: 600;
  margin-left: var(--sp-1);
}

@media (max-width: 1023px) {
  .v2-top-summary { display: none; }
  .v2-collapse-btn { display: none; }
}
@media (max-width: 767px) {
  .v2-search-wrap { display: none; }
  .v2-top-actions { margin-left: auto; }
}
</style>

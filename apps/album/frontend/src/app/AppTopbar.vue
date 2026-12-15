<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { movieApi } from '../api/movieApi';
import { useSettings } from '../composables/useSettings';
import { isPlainLeftClick, movieDetailHref, moviePlayHref } from '../components/movies/movieUtils';
import { extractMatchingActors, filterDestinations } from './globalSearchUtils';
import type { MovieItem, Stats } from '../types';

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
  (e: 'open-movie', movieId: number, play: boolean): void;
  (e: 'open-actor', actor: string): void;
  (e: 'search-online', query: string): void;
}>();

const { appSettings } = useSettings();
const searchInput = ref<HTMLInputElement | null>(null);
const query = ref('');
const openMenu = ref(false);
const searching = ref(false);
const movieHits = ref<MovieItem[]>([]);
let searchTimer: number | null = null;
let searchSeq = 0;

const trimmedQuery = computed(() => query.value.trim());
const filteredDestinations = computed(() => filterDestinations(query.value));
const actorHits = computed(() => extractMatchingActors(movieHits.value, trimmedQuery.value, 4));

watch(trimmedQuery, (q) => {
  if (searchTimer !== null) {
    clearTimeout(searchTimer);
    searchTimer = null;
  }
  if (!q) {
    movieHits.value = [];
    searching.value = false;
    return;
  }
  searching.value = true;
  const seq = ++searchSeq;
  searchTimer = window.setTimeout(async () => {
    try {
      const res = await movieApi.getMovies({ query: q, limit: '8', offset: '0' });
      if (seq !== searchSeq) return;
      const hideJav = Boolean(appSettings.value.hide_jav);
      const raw = (res.movies || []) as MovieItem[];
      movieHits.value = (hideJav ? raw.filter((m) => m.category !== 'jav') : raw).slice(0, 6);
    } catch {
      if (seq === searchSeq) movieHits.value = [];
    } finally {
      if (seq === searchSeq) searching.value = false;
    }
  }, 220);
});

function closeSearch() {
  openMenu.value = false;
  query.value = '';
  movieHits.value = [];
  searchInput.value?.blur();
}

function pickDestination(tab: string) {
  closeSearch();
  emit('navigate', tab);
}

function pickMovie(ev: MouseEvent, movieId: number, play: boolean) {
  if (!isPlainLeftClick(ev)) return;
  ev.preventDefault();
  closeSearch();
  emit('open-movie', movieId, play);
}

function pickActor(actor: string) {
  closeSearch();
  emit('open-actor', actor);
}

function pickOnlineSearch() {
  const q = trimmedQuery.value;
  if (!q) return;
  closeSearch();
  emit('search-online', q);
}

function submitFirst() {
  if (movieHits.value.length) {
    const first = movieHits.value[0];
    closeSearch();
    emit('open-movie', first.movie_id, false);
    return;
  }
  if (actorHits.value.length) {
    pickActor(actorHits.value[0]);
    return;
  }
  if (trimmedQuery.value) {
    pickOnlineSearch();
    return;
  }
  const first = filteredDestinations.value[0];
  if (first) pickDestination(first.tab);
}

function handleSearchBlur() {
  window.setTimeout(() => {
    openMenu.value = false;
  }, 180);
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
onUnmounted(() => {
  window.removeEventListener('keydown', onGlobalKeydown);
  if (searchTimer !== null) clearTimeout(searchTimer);
});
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
          placeholder="全局搜索影片、演员、番号或跳转模块…"
          @focus="openMenu = true"
          @blur="handleSearchBlur"
          @keydown.enter.prevent="submitFirst"
        />
        <span class="v2-kbd">⌘K</span>
      </div>
      <div v-if="openMenu" class="v2-search-pop" role="listbox">
        <template v-if="trimmedQuery">
          <div v-if="searching" class="v2-search-empty">⏳ 正在检索本地片库…</div>
          <template v-if="movieHits.length">
            <div class="v2-search-sec">本地片库（点击进详情 · 右侧直接播）</div>
            <div v-for="m in movieHits" :key="m.movie_id" class="v2-movie-hit">
              <a
                :href="movieDetailHref(m.movie_id)"
                class="v2-movie-hit-main"
                @mousedown.prevent="pickMovie($event, m.movie_id, false)"
              >
                <img :src="m.poster_url" class="v2-hit-poster" loading="lazy" />
                <div class="v2-hit-meta">
                  <span class="v2-search-opt-title">{{ m.title }}</span>
                  <span class="v2-search-opt-hint">{{ [m.year, m.rating > 0 ? `★ ${m.rating.toFixed(1)}` : '', m.original_title && m.original_title !== m.title ? m.original_title : ''].filter(Boolean).join(' · ') }}</span>
                </div>
              </a>
              <a
                :href="moviePlayHref(m.movie_id)"
                class="v2-hit-play"
                title="直接播放（中键/右键可新标签页播放）"
                @mousedown.prevent="pickMovie($event, m.movie_id, true)"
              >▶</a>
            </div>
          </template>

          <template v-if="actorHits.length">
            <div class="v2-search-sec">演员主页</div>
            <div class="v2-actor-chips">
              <button
                v-for="actor in actorHits"
                :key="actor"
                type="button"
                class="v2-actor-chip"
                @mousedown.prevent="pickActor(actor)"
              >
                👤 {{ actor }}
              </button>
            </div>
          </template>

          <button type="button" class="v2-search-opt v2-online-opt" @mousedown.prevent="pickOnlineSearch">
            <span class="v2-search-opt-title">🌐 去全网搜片 / 在线观看「{{ trimmedQuery }}」</span>
            <span class="v2-search-opt-hint">搜片追番 ↗</span>
          </button>
        </template>

        <template v-if="filteredDestinations.length">
          <div v-if="trimmedQuery" class="v2-search-sec">快速跳转模块</div>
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
        </template>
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
.v2-brand-mark { width: 26px; height: 26px; border-radius: 7px; background: var(--brand); display: grid; place-items: center; flex-shrink: 0; }
.v2-brand-mark svg { width: 15px; height: 15px; stroke: var(--fg-inverse); fill: none; stroke-width: 1.8; }
.v2-brand-name { font-size: 14px; font-weight: 600; letter-spacing: -0.01em; color: var(--fg-default); white-space: nowrap; }
.v2-search-wrap { position: relative; flex: 0 1 460px; margin-left: var(--sp-2); }
.v2-search {
  display: flex; align-items: center; gap: var(--sp-2); height: 34px; padding: 0 var(--sp-3);
  border: 1px solid var(--border-subtle); border-radius: var(--radius-sm); background: var(--bg-sunken);
  color: var(--fg-muted); cursor: text; transition: border-color var(--dur-fast) var(--ease), background var(--dur-fast) var(--ease);
}
.v2-search:hover { border-color: var(--border-default); }
.v2-search:focus-within { border-color: var(--brand); background: var(--bg-surface); box-shadow: 0 0 0 3px var(--brand-surface); }
.v2-search svg { width: 15px; height: 15px; stroke: currentColor; fill: none; stroke-width: 1.7; flex-shrink: 0; }
.v2-search input { flex: 1; min-width: 0; border: none; background: transparent; padding: 0; font-size: 13px; color: var(--fg-default); box-shadow: none; }
.v2-search input:focus { outline: none; box-shadow: none; background: transparent; }
.v2-search input:hover { background: transparent; border: none; }
.v2-kbd { font-size: 11px; padding: 1px 5px; border: 1px solid var(--border-default); border-radius: var(--radius-xs); background: var(--bg-surface); color: var(--fg-muted); font-family: var(--font-mono); flex-shrink: 0; }
.v2-search-pop {
  position: absolute; top: calc(100% + 6px); left: 0; right: 0; max-height: 70vh; overflow-y: auto;
  background: var(--bg-raised); border: 1px solid var(--border-default); border-radius: var(--radius-md);
  box-shadow: var(--shadow-3); padding: var(--sp-1); display: flex; flex-direction: column; gap: 2px; z-index: var(--ui-z-modal);
}
.v2-search-opt { display: flex; align-items: center; justify-content: space-between; gap: var(--sp-2); padding: 7px 10px; border: none; border-radius: var(--radius-sm); background: transparent; text-align: left; }
.v2-search-opt:hover { background: var(--bg-hover); border: none; }
.v2-search-opt-title { font-size: 13px; font-weight: 500; color: var(--fg-default); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v2-search-opt-hint { font-size: 11px; color: var(--fg-subtle); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.v2-search-empty { padding: 10px; text-align: center; font-size: 12px; color: var(--fg-muted); }
.v2-search-sec { font-size: 11px; color: var(--fg-muted); padding: 6px 10px 2px; }
.v2-movie-hit { display: flex; align-items: center; gap: 6px; padding: 4px 6px; border-radius: var(--radius-sm); }
.v2-movie-hit:hover { background: var(--bg-hover); }
.v2-movie-hit-main { flex: 1; min-width: 0; display: flex; align-items: center; gap: 8px; text-decoration: none; color: inherit; }
.v2-hit-poster { width: 28px; height: 40px; border-radius: 4px; object-fit: cover; flex-shrink: 0; background: var(--bg-sunken); }
.v2-hit-meta { min-width: 0; display: flex; flex-direction: column; gap: 2px; }
.v2-hit-play { width: 28px; height: 28px; border-radius: var(--radius-full); flex-shrink: 0; text-decoration: none; display: inline-flex; align-items: center; justify-content: center; font-size: 11px; background: var(--brand-surface); color: var(--brand); border: 1px solid var(--brand); }
.v2-hit-play:hover { background: var(--brand); color: var(--fg-inverse); }
.v2-actor-chips { display: flex; flex-wrap: wrap; gap: 6px; padding: 4px 8px 6px; }
.v2-actor-chip { padding: 3px 10px; border-radius: var(--radius-full); font-size: 12px; border: 1px solid var(--border-default); background: var(--bg-sunken); color: var(--fg-default); cursor: pointer; }
.v2-actor-chip:hover { border-color: var(--brand); color: var(--brand); background: var(--brand-surface); }
.v2-online-opt { border-top: 1px solid var(--border-subtle); margin-top: 2px; }
.v2-online-opt .v2-search-opt-title { color: var(--brand); }
.v2-top-summary { margin-left: auto; display: flex; align-items: center; }
.v2-stat-chip { font-size: 11.5px; color: var(--fg-muted); background: var(--bg-sunken); border: 1px solid var(--border-subtle); padding: 3px 10px; border-radius: var(--radius-full); white-space: nowrap; font-variant-numeric: tabular-nums; }
.v2-top-actions { display: flex; align-items: center; gap: var(--sp-1); }
.v2-icon-btn { width: 34px; height: 34px; padding: 0; border: none; border-radius: var(--radius-sm); background: transparent; color: var(--fg-muted); display: grid; place-items: center; position: relative; }
.v2-icon-btn:hover { background: var(--bg-hover); color: var(--fg-default); border: none; }
.v2-icon-btn svg { width: 17px; height: 17px; stroke: currentColor; fill: none; stroke-width: 1.7; }
.v2-dot { position: absolute; top: 7px; right: 7px; width: 6px; height: 6px; border-radius: 50%; background: var(--accent-v2); border: 1.5px solid var(--bg-surface); }
.v2-avatar { width: 26px; height: 26px; border-radius: 50%; background: var(--brand-surface); color: var(--brand); display: grid; place-items: center; font-size: 11px; font-weight: 600; margin-left: var(--sp-1); }
@media (max-width: 1023px) { .v2-top-summary, .v2-collapse-btn { display: none; } }
@media (max-width: 767px) { .v2-search-wrap { display: none; } .v2-top-actions { margin-left: auto; } }
</style>

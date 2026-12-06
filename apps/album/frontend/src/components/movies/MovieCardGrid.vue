<script setup lang="ts">
import { computed, ref } from 'vue';
import type { MovieItem, MovieLibrary } from '../../types';
import { categoryLabel, withPosterBust } from './movieUtils';

const props = defineProps<{
  movies: MovieItem[];
  libraries?: MovieLibrary[];
  groupBy?: string;
  loading: boolean;
  scrapingId: number | null;
  organizingId: number | null;
  posterBump: Record<number, number>;
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'open-movie', movie: MovieItem): void;
  (e: 'open-actor', actor: string): void;
  (e: 'toggle-like', movie: MovieItem): void;
  (e: 'toggle-watched', movie: MovieItem): void;
  (e: 'auto-scrape', movie: MovieItem): void;
  (e: 'enqueue', movie: MovieItem): void;
  (e: 'organize-jav', movie: MovieItem): void;
  (e: 'manual-match', movie: MovieItem): void;
  (e: 'delete-movie', movie: MovieItem): void;
  (e: 'play-group', movies: MovieItem[]): void;
}>();

const collapsedGroups = ref<Set<string>>(new Set());

function toggleGroupCollapse(key: string) {
  const next = new Set(collapsedGroups.value);
  if (next.has(key)) next.delete(key);
  else next.add(key);
  collapsedGroups.value = next;
}

const libraryLabelMap = computed(() => {
  const map: Record<string, string> = {};
  for (const l of props.libraries || []) {
    map[l.library_id] = `${categoryLabel(l.category)} · ${l.label}`;
  }
  return map;
});

type MovieSection = {
  key: string;
  title: string;
  actorName?: string;
  movies: MovieItem[];
};

const CATEGORY_ORDER: Record<string, number> = {
  movie: 1,
  series: 2,
  anime: 3,
  jav: 4,
};

const sections = computed<MovieSection[]>(() => {
  const mode = props.groupBy || 'none';
  if (mode === 'none' || !props.movies.length) {
    return [{ key: 'all', title: '', movies: props.movies }];
  }

  const buckets = new Map<string, MovieSection>();
  const pushTo = (key: string, title: string, m: MovieItem, actorName?: string) => {
    let sec = buckets.get(key);
    if (!sec) {
      sec = { key, title, actorName, movies: [] };
      buckets.set(key, sec);
    }
    sec.movies.push(m);
  };

  for (const m of props.movies) {
    const cat = m.category || 'movie';
    if (mode === 'actor') {
      const actors = m.actors && m.actors.length ? m.actors : [];
      if (!actors.length) {
        pushTo('a:unknown', '👤 暂无演员信息', m);
      } else {
        for (const a of actors.slice(0, 5)) pushTo(`a:${a}`, `👤 ${a}`, m, a);
      }
    } else if (mode === 'category') {
      pushTo(cat, categoryLabel(cat), m);
    } else if (mode === 'genre') {
      const gs = m.genres && m.genres.length ? m.genres : ['未分类'];
      for (const g of gs) pushTo(`g:${g}`, `🎭 ${g}`, m);
    } else if (mode === 'category_genre') {
      const gs = m.genres && m.genres.length ? [m.genres[0]] : ['未分类'];
      for (const g of gs) pushTo(`${cat}:${g}`, `${categoryLabel(cat)} · ${g}`, m);
    } else if (mode === 'year') {
      const yr = m.year || '未知年份';
      pushTo(`y:${yr}`, yr === '未知年份' ? '📅 未知年份' : `📅 ${yr}`, m);
    } else if (mode === 'library') {
      const lid = m.library_id || 'unknown';
      pushTo(`l:${lid}`, libraryLabelMap.value[lid] || lid, m);
    }
  }

  const list = Array.from(buckets.values());
  if (mode === 'category') {
    list.sort((a, b) => (CATEGORY_ORDER[a.key] || 99) - (CATEGORY_ORDER[b.key] || 99));
  } else if (mode === 'year') {
    list.sort((a, b) => b.key.localeCompare(a.key));
  } else {
    list.sort((a, b) => b.movies.length - a.movies.length || a.title.localeCompare(b.title));
  }
  return list;
});

function resPillLabel(m: MovieItem): string {
  const tier = (m.resolution_tier || '').toUpperCase();
  if (tier === '4K') return '4K';
  if (tier === '1080P') return '1080';
  if (tier === '720P') return '720';
  if (tier === '480P') return '480';
  return '';
}

function cardSubtitle(m: MovieItem): string {
  const sc = m.season_count || m.seasons?.length || 0;
  if (sc > 1) {
    return [`共 ${sc} 季`, m.year].filter(Boolean).join(' · ');
  }
  if ((m.episode_count || 0) > 1 || m.category === 'tv' || m.category === 'anime') {
    const parts: string[] = [];
    if ((m.episode_count || 0) > 1) parts.push(`共 ${m.episode_count} 集`);
    else if (sc === 1) parts.push('第 1 季');
    if (m.year) parts.push(m.year);
    if (parts.length) return parts.join(' · ');
  }
  if (m.year) {
    const g = m.genres?.[0];
    return g ? `${m.year} · ${g}` : m.year;
  }
  return m.genres.slice(0, 2).join(' · ') || (m.has_nfo ? '已刮削' : '待刮削');
}
</script>

<template>
  <div v-if="!movies.length && !loading" class="sentinel">
    暂无影视作品，请点击上方「⚙️ 目录」添加电影目录后点击「扫描影视库」
  </div>

  <div v-else class="mw-sections">
    <section v-for="sec in sections" :key="sec.key" class="mw-section-block">
      <div v-if="sec.title" class="mw-group-header">
        <button class="mw-group-toggle" @click="toggleGroupCollapse(sec.key)">
          <span>{{ collapsedGroups.has(sec.key) ? '▸' : '▾' }}</span>
          <strong>{{ sec.title }}</strong>
          <span class="pill">{{ sec.movies.length }} 部</span>
        </button>
        <div style="display: flex; gap: 6px; align-items: center;">
          <button
            v-if="sec.actorName"
            class="btn-sm"
            title="进入演员专题页"
            @click="emit('open-actor', sec.actorName)"
          >
            👤 人物主页
          </button>
          <button
            class="btn-sm"
            title="按此分组从第一部开始连播"
            @click="emit('play-group', sec.movies)"
          >
            ▶ 连播本组
          </button>
        </div>
      </div>

      <div v-if="!collapsedGroups.has(sec.key)" class="poster-grid">
        <div
          v-for="m in sec.movies"
          :key="`${sec.key}-${m.movie_id}`"
          class="poster-card"
          @click="emit('open-movie', m)"
        >
          <div class="poster-wrap">
            <img :src="withPosterBust(m.poster_url, m.movie_id, posterBump)" loading="lazy" />
            <div class="badges-tl">
              <span v-if="m.rating > 0" class="tag tag-rating">{{ m.rating.toFixed(1) }}</span>
              <span v-else class="tag">{{ categoryLabel(m.category) }}</span>
              <span v-if="m.user_rating && m.user_rating > 0" class="tag" style="background: rgba(56,189,248,0.92); color: var(--ui-bg);">我 {{ m.user_rating }}</span>
            </div>
            <div class="badges-tr">
              <span v-if="m.liked" class="tag" style="background: rgba(239,68,68,0.92); color: #fff;">♥</span>
              <span v-if="m.watched || m.watch?.completed" class="tag" style="background: rgba(16,185,129,0.9); color: #fff;">✓</span>
              <span v-if="!m.has_nfo" class="tag" style="background: rgba(245,158,11,0.92); color: var(--ui-bg);">待刮削</span>
            </div>
            <div v-if="resPillLabel(m)" class="badge-res-br">
              {{ resPillLabel(m) }}
            </div>

            <!-- 悬停浮现卡片操作 -->
            <div class="poster-hover-actions" @click.stop>
              <button
                class="card-mini-btn"
                :title="m.liked ? '取消喜欢' : '标记喜欢'"
                @click="emit('toggle-like', m)"
              >
                {{ m.liked ? '❤️' : '🤍' }}
              </button>
              <button
                class="card-mini-btn"
                :title="m.watched || m.watch?.completed ? '标记未看' : '标记已看'"
                @click="emit('toggle-watched', m)"
              >
                {{ m.watched || m.watch?.completed ? '✅' : '👁️' }}
              </button>
              <button
                class="card-mini-btn"
                :disabled="scrapingId === m.movie_id"
                :title="m.has_nfo ? '单部重新自动刮削' : '单部立即自动刮削'"
                @click="emit('auto-scrape', m)"
              >
                {{ scrapingId === m.movie_id ? '...' : '✨' }}
              </button>
              <button
                class="card-mini-btn"
                title="加入待播清单"
                @click="emit('enqueue', m)"
              >
                ➕
              </button>
              <button
                v-if="!hideJav && m.category === 'jav'"
                class="card-mini-btn"
                :disabled="organizingId === m.movie_id"
                title="整理归档该 JAV 影片并生成双封面/NFO"
                @click="emit('organize-jav', m)"
              >
                📦
              </button>
              <button
                class="card-mini-btn"
                title="从网络手动搜索并匹配该作品"
                @click="emit('manual-match', m)"
              >
                🔍
              </button>
              <button
                class="card-mini-btn card-mini-danger"
                title="移出影视墙（保留磁盘文件，重扫不会再恢复）"
                @click="emit('delete-movie', m)"
              >
                🗑️
              </button>
            </div>

            <div v-if="m.watch?.percent > 0" class="poster-progress">
              <span :style="{ width: `${m.watch.percent}%` }"></span>
            </div>
          </div>

          <div class="poster-title" :title="m.title">{{ m.title }}</div>
          <div class="poster-sub">{{ cardSubtitle(m) }}</div>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.mw-sections {
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.mw-section-block {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.mw-group-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 6px 10px;
  border-radius: 8px;
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid var(--border);
}

.mw-group-toggle {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  background: transparent;
  border: none;
  padding: 0;
  color: var(--ui-text-bright);
  font-size: 14px;
  cursor: pointer;
}

.poster-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(172px, 1fr));
  gap: 14px;
}

.poster-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
  cursor: pointer;
  transition: border-color 0.15s, transform 0.15s;
}

.poster-card:hover {
  border-color: var(--accent);
  transform: translateY(-2px);
}

.poster-wrap {
  position: relative;
  aspect-ratio: 2 / 3;
  background: var(--ui-surface-sunken);
  overflow: hidden;
}

.poster-wrap img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.tag-rating {
  background: rgba(245, 158, 11, 0.94);
  color: #111827;
  font-weight: 700;
  font-variant-numeric: tabular-nums;
}

.badge-res-br {
  position: absolute;
  right: 7px;
  bottom: 8px;
  z-index: 3;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 10px;
  font-weight: 700;
  letter-spacing: 0.03em;
  color: #f8fafc;
  background: rgba(15, 23, 42, 0.78);
  border: 1px solid rgba(148, 163, 184, 0.4);
  backdrop-filter: blur(4px);
  pointer-events: none;
  transition: opacity 0.14s ease;
}

.poster-card:hover .badge-res-br {
  opacity: 0;
}

.poster-hover-actions {
  position: absolute;
  left: 6px;
  right: 6px;
  bottom: 8px;
  z-index: 4;
  display: flex;
  justify-content: center;
  gap: 4px;
  padding: 5px 6px;
  border-radius: 8px;
  background: rgba(9, 13, 20, 0.86);
  backdrop-filter: blur(6px);
  border: 1px solid rgba(148, 163, 184, 0.25);
  opacity: 0;
  transform: translateY(4px);
  transition: opacity 0.14s ease, transform 0.14s ease;
}

.poster-card:hover .poster-hover-actions,
.poster-card:focus-within .poster-hover-actions {
  opacity: 1;
  transform: translateY(0);
}

@media (hover: none) {
  .poster-hover-actions {
    opacity: 1;
    transform: translateY(0);
  }
}

.poster-progress {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 4px;
  background: rgba(0, 0, 0, 0.6);
  z-index: 5;
}

.poster-progress > span {
  display: block;
  height: 100%;
  background: var(--accent);
}

.poster-title {
  padding: 8px 10px 2px;
  font-size: 13px;
  font-weight: 600;
  color: var(--ui-text-strong);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.poster-sub {
  padding: 0 10px 8px;
  font-size: 11px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.card-mini-btn {
  background: var(--ui-surface-alt);
  color: var(--ui-text);
  border: 1px solid var(--ui-border-alt);
  border-radius: 5px;
  padding: 2px 6px;
  font-size: 11px;
  cursor: pointer;
  line-height: 1.3;
}

.card-mini-btn:hover {
  border-color: var(--ui-accent);
  color: #fff;
}

.card-mini-danger {
  color: var(--ui-err-soft);
}
</style>

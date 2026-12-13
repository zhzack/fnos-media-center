<script setup lang="ts">
import { computed, ref } from 'vue';
import type { DownloadRaceItem, MovieDownloadItem, MovieItem, MovieLibrary } from '../../types';
import { categoryLabel, withPosterBust } from './movieUtils';
import { addMovieToWall } from '../../domains/cinema/composables/useVideoWall';

const props = defineProps<{
  movies: MovieItem[];
  downloads?: MovieDownloadItem[];
  races?: DownloadRaceItem[];
  libraries?: MovieLibrary[];
  groupBy?: string;
  cardDensity?: 'compact' | 'normal' | 'large' | 'list';
  loading: boolean;
  scrapingId: number | null;
  organizingId: number | null;
  posterBump: Record<number, number>;
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'open-movie', movie: MovieItem): void;
  (e: 'play-movie', movie: MovieItem): void;
  (e: 'open-actor', actor: string): void;
  (e: 'toggle-like', movie: MovieItem): void;
  (e: 'toggle-watched', movie: MovieItem): void;
  (e: 'auto-scrape', movie: MovieItem): void;
  (e: 'enqueue', movie: MovieItem): void;
  (e: 'organize-jav', movie: MovieItem): void;
  (e: 'manual-match', movie: MovieItem): void;
  (e: 'delete-movie', movie: MovieItem): void;
  (e: 'play-group', movies: MovieItem[]): void;
  (e: 'remove-download', dlId: string): void;
  (e: 'rescan-downloads'): void;
  (e: 'keep-race-winner', raceId: string, gid: string): void;
  (e: 'switch-race-source', raceId: string, gid: string): void;
  (e: 'apply-race-replacement', raceId: string, gid?: string): void;
  (e: 'cancel-race', raceId: string): void;
}>();

function detailHref(m: MovieItem): string {
  return `#/movies?movieId=${m.movie_id}`;
}

function playHref(m: MovieItem): string {
  return `#/movies?movieId=${m.movie_id}&play=1`;
}

function onDetailLinkClick(e: MouseEvent, m: MovieItem) {
  if (e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
  e.preventDefault();
  emit('open-movie', m);
}

function onPlayLinkClick(e: MouseEvent, m: MovieItem) {
  if (e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;
  e.preventDefault();
  e.stopPropagation();
  emit('play-movie', m);
}

function ringOffset(progress: number): number {
  const pct = Math.max(0, Math.min(100, Number(progress) || 0));
  const circumference = 2 * Math.PI * 24;
  return circumference * (1 - pct / 100);
}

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
    if (mode === 'collection') {
      const colls = m.collections && m.collections.length ? m.collections : (m.collection_name ? [m.collection_name] : []);
      if (!colls.length) {
        pushTo('c:__single__', '🎞️ 独立单部作品', m);
      } else {
        for (const col of colls) pushTo(`c:${col}`, `📚 ${col}`, m);
      }
    } else if (mode === 'actor') {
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
  if (mode === 'collection') {
    for (const sec of list) {
      if (sec.key !== 'c:__single__') {
        sec.movies.sort((a, b) => (a.year || '9999').localeCompare(b.year || '9999') || a.title.localeCompare(b.title));
      }
    }
    list.sort((a, b) => {
      if (a.key === 'c:__single__') return 1;
      if (b.key === 'c:__single__') return -1;
      return b.movies.length - a.movies.length || a.title.localeCompare(b.title);
    });
  } else if (mode === 'category') {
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
  <div v-if="races && races.length" class="race-strip">
    <div v-for="race in races" :key="race.race_id" class="race-card">
      <div class="race-head">
        <div class="race-head-left">
          <img v-if="race.poster_url" :src="race.poster_url" class="race-thumb" />
          <div style="min-width: 0;">
            <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap;">
              <strong style="color: var(--ui-text-bright); font-size: 13.5px;">
                {{ race.target_movie_id ? '🔄 换源洗版' : '🏁 多源竞速' }} · {{ race.title }}
              </strong>
              <span class="tag art">
                {{
                  race.status === 'racing'
                    ? `竞速中 (${race.concurrency} 源并发 · <${race.min_speed_kbps} KB/s 自动换源)`
                    : race.status === 'ready_to_replace'
                      ? '✅ 新片源就绪 · 待替换原片'
                      : race.status === 'replaced'
                        ? '🎉 已完成洗版替换'
                        : race.status === 'completed'
                          ? '✅ 竞速完成'
                          : race.status
                }}
              </span>
            </div>
            <div v-if="race.logs && race.logs.length" class="race-last-log">
              {{ race.logs[race.logs.length - 1] }}
            </div>
          </div>
        </div>
        <div style="display: flex; gap: 6px; align-items: center; flex-shrink: 0;">
          <button
            v-if="race.status === 'ready_to_replace'"
            class="primary btn-sm"
            @click="emit('apply-race-replacement', race.race_id, race.winner_gid)"
          >
            🔄 备份旧片并立即替换原片
          </button>
          <button
            v-if="race.status === 'completed'"
            class="primary btn-sm"
            @click="emit('rescan-downloads')"
          >
            🍿 扫描入库
          </button>
          <button class="btn-sm" title="关闭并清理此竞速卡片" @click="emit('cancel-race', race.race_id)">
            ✕
          </button>
        </div>
      </div>

      <div class="race-tasks-list">
        <div v-for="t in race.active_tasks" :key="`${race.race_id}-${t.gid}-${t.candidate_index}`" class="race-task-row">
          <div style="flex: 1; min-width: 0;">
            <div style="display: flex; align-items: center; gap: 6px; font-size: 12px;">
              <span class="tag">#{{ t.candidate_index + 1 }}</span>
              <span class="race-task-title" :title="t.title">{{ t.title }}</span>
              <span v-if="t.resolution" class="tag">{{ t.resolution }}</span>
              <span
                class="tag"
                :style="
                  t.status === 'completed'
                    ? 'color: var(--success);'
                    : t.status === 'switched_slow' || t.status === 'cancelled_by_winner'
                      ? 'opacity:0.65;'
                      : 'color: var(--brand);'
                "
              >
                {{
                  t.status === 'completed'
                    ? '🏆 已完成'
                    : t.status === 'switched_slow'
                      ? '⚡ 低速已切换'
                      : t.status === 'cancelled_by_winner'
                        ? '🧹 已自动删除'
                        : `${Math.round(t.progress || 0)}% · ${t.speed_str || '准备中'}`
                }}
              </span>
              <span v-if="t.size_total" style="font-size: 11px; color: var(--muted);">
                {{ t.size_done ? `${t.size_done} / ${t.size_total}` : t.size_total }}
              </span>
            </div>
            <div v-if="t.status === 'downloading' || t.status === 'completed'" class="race-bar">
              <span :style="{ width: `${t.status === 'completed' ? 100 : Math.max(3, t.progress || 0)}%` }"></span>
            </div>
          </div>
          <div v-if="t.status === 'downloading' && race.status === 'racing'" style="display: flex; gap: 4px; flex-shrink: 0;">
            <button
              class="card-mini-btn"
              title="速度太慢？立即删除此任务并切换下一条备用片源"
              @click="emit('switch-race-source', race.race_id, t.gid)"
            >
              ⚡ 换备用源
            </button>
            <button
              class="card-mini-btn"
              title="只保留这条高速任务，立即删除同片的其他并发任务"
              @click="emit('keep-race-winner', race.race_id, t.gid)"
            >
              🏆 留此删其余
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>

  <div v-if="!movies.length && !(downloads && downloads.length) && !(races && races.length) && !loading" class="sentinel">
    暂无影视作品，请点击上方「⚙️ 目录」添加电影目录后点击「扫描影视库」
  </div>

  <div v-else class="mw-sections">
    <section v-for="(sec, secIdx) in sections" :key="sec.key" class="mw-section-block">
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

      <div
        v-if="!collapsedGroups.has(sec.key)"
        class="poster-grid"
        :class="`density-${cardDensity || 'normal'}`"
      >
        <!-- 手机安装 App 风格的「正在下载入库」进度卡片 -->
        <template v-if="secIdx === 0 && downloads && downloads.length">
          <div
            v-for="dl in downloads"
            :key="`dl-${dl.id}`"
            class="poster-card poster-card-dl"
            :title="`${dl.title} — ${dl.status === 'completed' ? '已完成，点击扫描入库' : `下载中 ${dl.progress}%`}`"
            @click="dl.status === 'completed' ? emit('rescan-downloads') : undefined"
          >
            <div class="poster-wrap poster-dl-wrap">
              <img v-if="dl.poster_url" :src="dl.poster_url" loading="lazy" class="poster-dl-img" />
              <div v-else class="poster-dl-fallback">⬇️</div>

              <div class="poster-dl-veil">
                <div class="poster-dl-ring-wrap">
                  <svg class="poster-dl-svg" viewBox="0 0 60 60">
                    <circle class="poster-dl-track" cx="30" cy="30" r="24" />
                    <circle
                      class="poster-dl-arc"
                      :class="{ done: dl.status === 'completed' }"
                      cx="30"
                      cy="30"
                      r="24"
                      :stroke-dasharray="2 * Math.PI * 24"
                      :stroke-dashoffset="ringOffset(dl.status === 'completed' ? 100 : dl.progress)"
                    />
                  </svg>
                  <span class="poster-dl-pct">
                    {{ dl.status === 'completed' ? '✓' : `${Math.round(dl.progress || 0)}%` }}
                  </span>
                </div>
                <span class="poster-dl-status-txt">
                  {{
                    dl.status === 'completed'
                      ? '已完成 · 点击入库'
                      : dl.status === 'paused'
                        ? '已暂停'
                        : dl.client === 'qb'
                          ? 'qB 下载中'
                          : (dl.speed_str || '正在拉取元数据')
                  }}
                </span>
              </div>

              <button
                class="poster-dl-close"
                title="移除下载卡片"
                @click.stop="emit('remove-download', dl.id)"
              >
                ✕
              </button>

              <div class="poster-progress">
                <span :style="{ width: `${dl.status === 'completed' ? 100 : Math.max(4, dl.progress || 0)}%` }"></span>
              </div>
            </div>
            <div class="poster-title" :title="dl.title">{{ dl.title }}</div>
            <div class="poster-sub">
              {{ dl.size_done && dl.size_total ? `${dl.size_done} / ${dl.size_total}` : (dl.year ? `${dl.year} · 下载中` : '下载任务') }}
            </div>
          </div>
        </template>

        <div
          v-for="m in sec.movies"
          :key="`${sec.key}-${m.movie_id}`"
          class="poster-card"
        >
          <div class="poster-wrap">
            <!-- 封面详情链接（独立 <a>，不嵌套其他链接，支持中键/Ctrl/右键新标签页） -->
            <a
              :href="detailHref(m)"
              class="poster-cover-link"
              :title="`查看「${m.title}」详情（中键/Ctrl 可新标签页打开）`"
              @click="onDetailLinkClick($event, m)"
            >
              <img :src="withPosterBust(m.poster_url, m.movie_id, posterBump)" loading="lazy" />
            </a>

            <!-- 中央悬浮快捷播放按钮（直接播放，支持中键/Ctrl新标签页播放） -->
            <a
              :href="playHref(m)"
              class="poster-play-fab"
              :title="
                m.watch?.position_sec > 5 && !m.watch?.completed
                  ? '继续上次播放（中键/Ctrl 可在新标签页播放）'
                  : '直接播放（剧集默认从头播 / 中键可新标签页播放）'
              "
              @click="onPlayLinkClick($event, m)"
            >
              <span class="poster-play-tri">▶</span>
            </a>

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
              <a
                :href="detailHref(m)"
                target="_blank"
                rel="noopener"
                class="card-mini-btn card-mini-link"
                title="在新标签页打开详情"
              >
                ↗
              </a>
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
              <button class="card-mini-btn" title="加入分屏播放" @click="addMovieToWall(m)">⊞</button>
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

          <a
            :href="detailHref(m)"
            class="poster-footer-link"
            @click="onDetailLinkClick($event, m)"
          >
            <div class="poster-title" :title="m.title">{{ m.title }}</div>
            <div class="poster-sub">{{ cardSubtitle(m) }}</div>
          </a>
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
  border-radius: var(--radius-sm);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
}

.mw-group-toggle {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  background: transparent;
  border: none;
  padding: 0;
  color: var(--fg-default);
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

.poster-cover-link {
  display: block;
  width: 100%;
  height: 100%;
  color: inherit;
  text-decoration: none;
}

.poster-grid.density-compact {
  grid-template-columns: repeat(auto-fill, minmax(132px, 1fr)) !important;
  gap: 10px !important;
}

.poster-grid.density-large {
  grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)) !important;
  gap: 18px !important;
}

.poster-grid.density-list {
  grid-template-columns: 1fr !important;
  gap: 10px !important;
}

.poster-grid.density-list .poster-card {
  display: flex;
  flex-direction: row;
  align-items: center;
  padding: 8px;
  gap: 14px;
}

.poster-grid.density-list .poster-wrap {
  width: 78px;
  flex-shrink: 0;
  border-radius: 8px;
}

.poster-grid.density-list .poster-footer-link {
  flex: 1;
  min-width: 0;
}

.poster-grid.density-list .poster-play-fab {
  width: 34px;
  height: 34px;
}

.poster-footer-link {
  display: block;
  color: inherit;
  text-decoration: none;
}

.poster-play-fab {
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%) scale(0.88);
  z-index: 4;
  width: 52px;
  height: 52px;
  border-radius: 50%;
  background: rgba(15, 23, 42, 0.78);
  border: 2px solid rgba(255, 255, 255, 0.85);
  color: #fff;
  display: flex;
  align-items: center;
  justify-content: center;
  text-decoration: none;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.55);
  backdrop-filter: blur(4px);
  opacity: 0;
  transition: opacity 0.16s ease, transform 0.16s ease, background 0.16s ease;
}

.poster-play-tri {
  font-size: 20px;
  margin-left: 3px;
  line-height: 1;
}

.poster-card:hover .poster-play-fab, .poster-card:focus-within .poster-play-fab {
  opacity: 1;
  transform: translate(-50%, -50%) scale(1);
}

.poster-play-fab:hover {
  background: rgba(37, 99, 235, 0.92);
  border-color: #fff;
  transform: translate(-50%, -50%) scale(1.08);
}

@media (hover: none) {
  .poster-play-fab {
    opacity: 0.9;
    width: 42px;
    height: 42px;
  }
}

.card-mini-link {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  text-decoration: none;
}

/* 手机安装 App 风格的下载进度海报卡 */
.poster-card-dl {
  border-color: var(--brand);
}

.poster-dl-img {
  filter: blur(2px) brightness(0.42);
  transform: scale(1.04);
}

.poster-dl-fallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 40px;
  background: var(--bg-sunken);
}

.poster-dl-veil {
  position: absolute;
  inset: 0;
  z-index: 3;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 8px;
  background: rgba(9, 13, 22, 0.45);
  padding: 12px;
}

.poster-dl-ring-wrap {
  position: relative;
  width: 64px;
  height: 64px;
  display: flex;
  align-items: center;
  justify-content: center;
}

.poster-dl-svg {
  width: 64px;
  height: 64px;
  transform: rotate(-90deg);
}

.poster-dl-track {
  fill: none;
  stroke: rgba(148, 163, 184, 0.25);
  stroke-width: 5;
}

.poster-dl-arc {
  fill: none;
  stroke: #38bdf8;
  stroke-width: 5;
  stroke-linecap: round;
  transition: stroke-dashoffset 0.35s ease;
}

.poster-dl-arc.done {
  stroke: #10b981;
}

.poster-dl-pct {
  position: absolute;
  font-size: 13px;
  font-weight: 700;
  color: #f8fafc;
  font-variant-numeric: tabular-nums;
}

.poster-dl-status-txt {
  font-size: 11px;
  font-weight: 600;
  color: #e2e8f0;
  background: rgba(15, 23, 42, 0.8);
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid rgba(56, 189, 248, 0.35);
  max-width: 100%;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.poster-dl-close {
  position: absolute;
  top: 6px;
  right: 6px;
  z-index: 5;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background: rgba(15, 23, 42, 0.85);
  color: #cbd5e1;
  border: 1px solid rgba(148, 163, 184, 0.3);
  font-size: 11px;
  line-height: 1;
  padding: 0;
  cursor: pointer;
}

.poster-dl-close:hover {
  background: rgba(239, 68, 68, 0.9);
  color: #fff;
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

.poster-card:hover .poster-hover-actions, .poster-card:focus-within .poster-hover-actions {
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

.race-strip {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 12px;
}

.race-card {
  background: var(--bg-surface);
  border: 1px solid var(--brand);
  border-radius: var(--radius-md);
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.race-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.race-head-left {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
  flex: 1;
}

.race-thumb {
  width: 34px;
  height: 50px;
  object-fit: cover;
  border-radius: 5px;
  flex-shrink: 0;
}

.race-last-log {
  font-size: 11.5px;
  color: var(--muted);
  margin-top: 2px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.race-tasks-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.race-task-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: var(--radius-sm);
  background: var(--bg-sunken);
}

.race-task-title {
  color: var(--fg-default);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 360px;
}

.race-bar {
  margin-top: 4px;
  height: 4px;
  border-radius: 99px;
  background: var(--bg-hover);
  overflow: hidden;
}

.race-bar > span {
  display: block;
  height: 100%;
  background: linear-gradient(90deg, var(--brand), var(--success));
  transition: width 0.3s ease;
}
</style>

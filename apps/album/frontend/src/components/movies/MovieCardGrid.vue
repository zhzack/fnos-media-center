<script setup lang="ts">
import type { MovieItem } from '../../types';
import { categoryLabel, withPosterBust } from './movieUtils';

defineProps<{
  movies: MovieItem[];
  loading: boolean;
  scrapingId: number | null;
  organizingId: number | null;
  posterBump: Record<number, number>;
}>();

const emit = defineEmits<{
  (e: 'open-movie', movie: MovieItem): void;
  (e: 'auto-scrape', movie: MovieItem): void;
  (e: 'enqueue', movie: MovieItem): void;
  (e: 'organize-jav', movie: MovieItem): void;
  (e: 'manual-match', movie: MovieItem): void;
  (e: 'delete-movie', movie: MovieItem): void;
}>();
</script>

<template>
  <div v-if="!movies.length && !loading" class="sentinel">
    暂无影视作品，请点击上方「⚙️ 目录」添加电影目录后点击「扫描影视库」
  </div>

  <div v-else class="poster-grid">
    <div
      v-for="m in movies"
      :key="m.movie_id"
      class="poster-card"
      @click="emit('open-movie', m)"
    >
      <div class="poster-wrap">
        <img :src="withPosterBust(m.poster_url, m.movie_id, posterBump)" loading="lazy" />
        <div class="badges-tl">
          <span class="tag">{{ categoryLabel(m.category) }}</span>
          <span v-if="m.rating > 0" class="tag" style="background: rgba(245,158,11,0.9); color: var(--ui-bg);">★ {{ m.rating }}</span>
          <span v-if="m.episode_count > 1" class="tag">{{ m.episode_count }}集</span>
        </div>
        <div class="badges-tr">
          <span v-if="!m.has_nfo" class="tag" style="background: rgba(245,158,11,0.92); color: var(--ui-bg);">待刮削</span>
          <span v-if="m.year" class="tag">{{ m.year }}</span>
        </div>

        <!-- 悬停浮现卡片操作，避免底部常驻 5 个按钮挤占标题/类型 -->
        <div class="poster-hover-actions" @click.stop>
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
            v-if="m.category === 'jav'"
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
            title="从影视墙移除"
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
      <div class="poster-sub">
        {{ m.genres.slice(0, 2).join(' · ') || (m.has_nfo ? '已刮削' : '待刮削') }}
      </div>
    </div>
  </div>
</template>

<style scoped>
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

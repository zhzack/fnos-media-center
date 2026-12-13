<script setup lang="ts">
import type { MovieItem } from '../../types';

const props = defineProps<{
  query: string;
  items: MovieItem[];
  loading: boolean;
  canAdd: boolean;
  /** 0 means "no fixed limit"; the hint is then hidden. */
  maxTiles?: number;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'update:query', value: string): void;
  (e: 'search'): void;
  (e: 'add', movie: MovieItem): void;
}>();

function onInput(ev: Event) {
  emit('update:query', (ev.target as HTMLInputElement).value);
}
</script>

<template>
  <div class="wall-picker" @click.self="emit('close')">
    <div class="wall-picker-panel">
      <header>
        <h3>添加到分屏</h3>
        <button type="button" class="wall-btn ghost" @click="emit('close')">关闭</button>
      </header>
      <div class="wall-search">
        <input
          :value="props.query"
          type="search"
          placeholder="搜索片名，回车查找"
          @input="onInput"
          @keyup.enter="emit('search')"
        />
        <button type="button" class="wall-btn" :disabled="props.loading" @click="emit('search')">
          查找
        </button>
      </div>
      <p class="wall-picker-hint">{{ props.query.trim() ? '搜索结果' : '继续观看' }}</p>
      <ul class="wall-picker-list">
        <li v-for="m in props.items" :key="m.movie_id">
          <button type="button" :disabled="!props.canAdd" @click="emit('add', m)">
            <img v-if="m.poster_url" :src="m.poster_url" alt="" loading="lazy" />
            <span class="wall-pick-title">{{ m.title }}</span>
            <span class="wall-pick-meta">
              {{ m.year || '' }} {{ m.episode_count > 1 ? `· ${m.episode_count} 集` : '' }}
            </span>
            <span v-if="m.watch?.percent" class="wall-pick-progress">
              {{ Math.round(m.watch.percent) }}%
            </span>
          </button>
        </li>
      </ul>
      <p v-if="!props.items.length && !props.loading" class="wall-picker-hint">没有匹配的影片</p>
      <p v-if="!props.canAdd" class="wall-picker-hint">
        已满 {{ props.maxTiles }} 路，先关掉一格再加
      </p>
    </div>
  </div>
</template>

<style scoped>
.wall-picker {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
  background: rgba(3, 6, 10, 0.72);
}
.wall-picker-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
  width: min(720px, 100%);
  max-height: 78vh;
  padding: 16px;
  background: #0d1219;
  border: 1px solid var(--v2-border, #1e2633);
  border-radius: 12px;
}
.wall-picker-panel header {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.wall-picker-panel h3 {
  margin: 0;
  font-size: 15px;
}
.wall-search {
  display: flex;
  gap: 8px;
}
.wall-search input {
  flex: 1;
  padding: 7px 10px;
  font-size: 12px;
  color: var(--v2-text, #e5eaf2);
  background: rgba(255, 255, 255, 0.06);
  border: 1px solid var(--v2-border, #1e2633);
  border-radius: 8px;
}
.wall-btn {
  padding: 6px 12px;
  font-size: 12px;
  color: #fff;
  cursor: pointer;
  background: var(--domain-cinema, #7c5cff);
  border: 0;
  border-radius: 8px;
}
.wall-btn.ghost {
  color: var(--v2-text, #e5eaf2);
  background: rgba(255, 255, 255, 0.08);
}
.wall-btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.wall-picker-hint {
  margin: 0;
  font-size: 11px;
  color: var(--v2-muted, #8b98a9);
}
.wall-picker-list {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 8px;
  padding: 0;
  margin: 0;
  overflow: auto;
  list-style: none;
}
.wall-picker-list button {
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 100%;
  padding: 0 0 6px;
  overflow: hidden;
  color: var(--v2-text, #e5eaf2);
  text-align: left;
  cursor: pointer;
  background: rgba(255, 255, 255, 0.04);
  border: 0;
  border-radius: 8px;
}
.wall-picker-list button:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}
.wall-picker-list img {
  width: 100%;
  aspect-ratio: 2 / 3;
  object-fit: cover;
}
.wall-pick-title {
  padding: 0 6px;
  font-size: 12px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.wall-pick-meta,
.wall-pick-progress {
  padding: 0 6px;
  font-size: 10px;
  color: var(--v2-muted, #8b98a9);
}
.wall-pick-progress {
  color: #8fb8ff;
}
</style>

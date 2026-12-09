<script setup lang="ts">
import { formatDuration } from '../../composables/useFormat';
import type { MovieItem } from '../../types';
import { categoryLabel } from './movieUtils';

defineProps<{
  continueList: MovieItem[];
  visibleHistory: MovieItem[];
  hiddenHistoryMovies: MovieItem[];
  historyCategories: string[];
  historyExpanded: boolean;
  historyCategory: string;
  showHiddenHistory: boolean;
}>();

const emit = defineEmits<{
  (e: 'update:historyExpanded', val: boolean): void;
  (e: 'update:historyCategory', val: string): void;
  (e: 'update:showHiddenHistory', val: boolean): void;
  (e: 'open-movie', movie: MovieItem): void;
  (e: 'hide-history', movie: MovieItem): void;
  (e: 'restore-history', movie: MovieItem): void;
}>();
</script>

<template>
  <div class="cw-section">
    <div class="cw-head">
      <button
        class="cw-toggle"
        :aria-expanded="historyExpanded"
        @click="emit('update:historyExpanded', !historyExpanded)"
      >
        <span class="cw-caret">{{ historyExpanded ? '▾' : '▸' }}</span>
        <strong>▶ 历史播放</strong>
        <span class="cw-count">{{ visibleHistory.length }} 条</span>
        <span class="cw-hint">{{ historyExpanded ? '点击收起' : '点击展开' }}</span>
      </button>

      <div v-if="historyExpanded" class="cw-filters">
        <button :class="{ active: historyCategory === 'all' }" @click="emit('update:historyCategory', 'all')">
          全部 {{ continueList.length }}
        </button>
        <button
          v-for="cat in historyCategories"
          :key="cat"
          :class="{ active: historyCategory === cat }"
          @click="emit('update:historyCategory', cat)"
        >
          {{ categoryLabel(cat) }} {{ continueList.filter(m => (m.category || 'movie') === cat).length }}
        </button>
        <button v-if="hiddenHistoryMovies.length" @click="emit('update:showHiddenHistory', !showHiddenHistory)">
          已隐藏 {{ hiddenHistoryMovies.length }}
        </button>
      </div>
    </div>

    <template v-if="historyExpanded">
      <ScrollArea v-if="visibleHistory.length" direction="x" thin class="cw-strip">
        <div
          v-for="m in visibleHistory"
          :key="'cw-' + m.movie_id"
          class="cw-card"
          @click="emit('open-movie', m)"
        >
          <img :src="m.fanart_url || m.poster_url" loading="lazy" />
          <span v-if="m.source_mode === 'online'" class="cw-online-badge">
            {{ m.online_meta?.inLibrary ? '✅ 已入库' : '🌐 在线' }}
          </span>
          <div class="cw-overlay">
            <div class="cw-title">{{ m.title }}</div>
            <div class="cw-meta">
              <template v-if="m.source_mode === 'online' && m.online_meta?.resumeHint?.episodeNumber">E{{ m.online_meta.resumeHint.episodeNumber }} · </template>
              {{ m.watch.completed ? '已看完' : `已看 ${formatDuration(m.watch.position_sec)} / ${formatDuration(m.watch.duration_sec)}` }}
            </div>
            <div class="cw-bar"><span :style="{ width: `${m.watch.percent}%` }"></span></div>
          </div>
          <button class="cw-hide" :title="m.source_mode === 'online' ? '删除该在线观看记录' : '从历史记录移除（保留播放进度）'" @click.stop="emit('hide-history', m)">✕</button>
        </div>
      </ScrollArea>
      <div v-else class="cw-empty">该分类暂无历史记录</div>

      <div v-if="showHiddenHistory && hiddenHistoryMovies.length" class="cw-hidden">
        <span>已隐藏记录：</span>
        <button v-for="m in hiddenHistoryMovies" :key="'hid-' + m.movie_id" @click="emit('restore-history', m)">
          ↩ {{ m.title }}
        </button>
      </div>
    </template>
  </div>
</template>

<style scoped>
.cw-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.cw-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
}
.cw-toggle {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  background: transparent;
  border: none;
  padding: 0;
  font-size: 14px;
  font-weight: 700;
  color: var(--ui-text-strong);
  cursor: pointer;
}
.cw-toggle:hover { color: var(--ui-accent-soft); }
.cw-caret { font-size: 12px; color: var(--muted); }
.cw-count, .cw-hint { font-size: 11px; font-weight: 400; color: var(--muted); }
.cw-hint { color: var(--ui-faint); }
.cw-filters { display: flex; gap: 6px; flex-wrap: wrap; }
.cw-filters button {
  background: var(--surface2);
  border: 1px solid var(--border);
  color: var(--muted);
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 11px;
  cursor: pointer;
}
.cw-filters button:hover, .cw-filters button.active {
  border-color: var(--accent);
  color: var(--ui-accent-soft);
}
.cw-strip { display: flex; gap: 12px; padding-bottom: 6px; }
.cw-online-badge {
  position: absolute; top: 6px; left: 6px; padding: 1px 6px; border-radius: 5px;
  background: rgba(14, 165, 233, 0.88); color: #fff; font-size: 10px; font-weight: 700; z-index: 2;
}
.cw-empty { font-size: 12px; color: var(--muted); padding: 14px 4px; }
.cw-hidden {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 11px;
  color: var(--muted);
}
.cw-hidden button {
  background: var(--surface2);
  border: 1px solid var(--border);
  color: var(--ui-text-soft);
  border-radius: 999px;
  padding: 3px 9px;
  cursor: pointer;
  font-size: 11px;
}
.cw-hidden button:hover {
  border-color: var(--ui-accent);
  color: var(--ui-accent-soft);
}
.cw-hide {
  position: absolute;
  top: 6px;
  right: 6px;
  z-index: 2;
  width: 22px;
  height: 22px;
  border-radius: 50%;
  background: rgba(9, 13, 20, 0.78);
  border: 1px solid rgba(148, 163, 184, 0.45);
  color: var(--ui-text-soft);
  cursor: pointer;
  font-size: 11px;
  line-height: 1;
}
.cw-hide:hover {
  border-color: var(--ui-err);
  color: var(--ui-err-soft);
}
.cw-card {
  position: relative;
  width: 240px;
  height: 136px;
  border-radius: 10px;
  overflow: hidden;
  flex-shrink: 0;
  cursor: pointer;
  border: 1px solid var(--border);
}
.cw-card img { width: 100%; height: 100%; object-fit: cover; }
.cw-overlay {
  position: absolute;
  inset: 0;
  padding: 10px;
  background: linear-gradient(to top, rgba(9, 13, 20, 0.95) 0%, rgba(9, 13, 20, 0.2) 70%);
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  gap: 4px;
}
.cw-title {
  font-size: 13px;
  font-weight: 650;
  color: #fff;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.cw-meta { font-size: 11px; color: var(--muted); }
.cw-bar {
  height: 4px;
  border-radius: 99px;
  background: rgba(255, 255, 255, 0.18);
  overflow: hidden;
}
.cw-bar > span { display: block; height: 100%; background: var(--accent); }
</style>

<script setup lang="ts">
import { formatBytes } from '../../composables/useFormat';
import type { MovieItem, PlaylistItem } from '../../types';
import { categoryLabel, withPosterBust } from './movieUtils';
import { setSplitDragData } from '../../domains/cinema/composables/useSplitDrag';
import type { WallSlot } from '../../domains/cinema/composables/useVideoWall';

defineProps<{
  activeMovie: MovieItem | null;
  activeEpIdx: number;
  playlist: PlaylistItem[];
  currentKey: string;
  currentEntriesCount: number;
  visibleHistory: MovieItem[];
  historyExpanded: boolean;
  historyCategory: string;
  historyCategories: string[];
  posterBump: Record<number, number>;
  wallSlots: WallSlot[];
  wallActiveId: string;
  wallSoloId: string;
}>();

const emit = defineEmits<{
  (e: 'play-episode', idx: number): void;
  (e: 'play-playlist-item', item: PlaylistItem): void;
  (e: 'move-playlist-item', idx: number, delta: number): void;
  (e: 'remove-playlist-item', itemId: string): void;
  (e: 'update:historyExpanded', val: boolean): void;
  (e: 'update:historyCategory', val: string): void;
  (e: 'play-history-movie', movie: MovieItem): void;
  (e: 'focus-wall-slot', id: string): void;
  (e: 'solo-wall-slot', id: string): void;
  (e: 'remove-wall-slot', id: string): void;
}>();

function playlistEntryKey(item: PlaylistItem): string {
  return item.media_kind === 'photo'
    ? `photo:${item.media_id}`
    : `movie:${item.media_id}:${item.episode_index || 0}`;
}

/** Rows are drag sources for the split view: dropping one on the player opens it
 *  in a new pane instead of replacing what is playing. */
function onRowDragStart(ev: DragEvent, mediaId: number, epIdx: number) {
  if (!mediaId) return;
  setSplitDragData(ev, { mediaId, epIdx });
}

/** A history row carries no episode index; recover it from the last played path
 *  so dragging a multi-episode entry opens the episode the user actually watched. */
function historyEpIdx(m: MovieItem): number {
  const idx = (m.videos || []).findIndex((v) => v.path === m.watch?.video_path);
  return idx > 0 ? idx : 0;
}
</script>

<template>
  <aside class="playlist-pane">
    <div class="pl-head">
      <strong>播放列表</strong>
      <span class="pl-head-sub">{{ currentEntriesCount }} 项</span>
    </div>
    <div class="pl-scroll sa-scroll--y sa-scroll--thin">
      <template v-if="wallSlots.length">
        <div class="pl-section-title">分屏中 · {{ wallSlots.length }}</div>
        <div
          v-for="(s, i) in wallSlots"
          :key="'wall-' + s.id"
          class="pl-row"
          :class="{ active: wallActiveId === s.id }"
          draggable="true"
          title="点击聚焦这一格；双击独占；拖到画面可替换其它格"
          @dragstart="onRowDragStart($event, s.movieId, s.epIdx)"
          @click="emit('focus-wall-slot', s.id)"
          @dblclick="emit('solo-wall-slot', s.id)"
        >
          <span class="pl-index">{{ i + 2 }}</span>
          <img v-if="s.poster" :src="s.poster" class="pl-thumb" draggable="false" />
          <div class="pl-text">
            <div class="pl-title">{{ s.title }}</div>
            <div class="pl-sub">{{ s.epName || '分屏播放中' }}{{ wallSoloId === s.id ? ' · 独占' : '' }}</div>
          </div>
          <span class="pl-ops" @click.stop>
            <button class="pl-op" title="独占这一格" @click="emit('solo-wall-slot', s.id)">▣</button>
            <button class="pl-op" title="移出分屏" @click="emit('remove-wall-slot', s.id)">✕</button>
          </span>
        </div>
      </template>
      <template v-if="activeMovie && activeMovie.videos.length > 1">
        <div class="pl-section-title">本片剧集 · {{ activeMovie.videos.length }}</div>
        <div
          v-for="(v, idx) in activeMovie.videos"
          :key="'ep-' + v.path"
          class="pl-row"
          :class="{ active: activeEpIdx === idx }"
          draggable="true"
          title="拖到画面即可分屏播放"
          @dragstart="onRowDragStart($event, activeMovie.movie_id, idx)"
          @click="emit('play-episode', idx)"
        >
          <span class="pl-index">{{ idx + 1 }}</span>
          <div class="pl-text">
            <div class="pl-title">{{ v.name }}</div>
            <div class="pl-sub">{{ formatBytes(v.size) }}</div>
          </div>
          <span v-if="activeEpIdx === idx" class="pl-playing">▶</span>
        </div>
      </template>

      <div class="pl-section-title">待播清单 · {{ playlist.length }}</div>
      <div v-if="!playlist.length" class="pl-empty">在影片卡片或选集里点「➕ 待播」加入</div>
      <div
        v-for="(item, idx) in playlist"
        :key="item.item_id"
        class="pl-row"
        :class="{ active: currentKey === playlistEntryKey(item) }"
        :draggable="item.media_kind === 'movie'"
        :title="item.media_kind === 'movie' ? '拖到画面即可分屏播放' : ''"
        @dragstart="onRowDragStart($event, item.media_id, item.episode_index || 0)"
        @click="emit('play-playlist-item', item)"
      >
        <span class="pl-index">{{ idx + 1 }}</span>
        <img v-if="item.thumb_url" :src="item.thumb_url" class="pl-thumb" draggable="false" />
        <div class="pl-text">
          <div class="pl-title">{{ item.title }}</div>
          <div class="pl-sub">{{ item.subtitle }}</div>
        </div>
        <span class="pl-ops" @click.stop>
          <button class="pl-op" title="上移" @click="emit('move-playlist-item', idx, -1)">↑</button>
          <button class="pl-op" title="下移" @click="emit('move-playlist-item', idx, 1)">↓</button>
          <button class="pl-op" title="从清单移除" @click="emit('remove-playlist-item', item.item_id)">✕</button>
        </span>
      </div>

      <div
        class="pl-section-title pl-fold"
        :title="historyExpanded ? '点击收起历史播放' : '点击展开历史播放'"
        @click="emit('update:historyExpanded', !historyExpanded)"
      >
        <span>{{ historyExpanded ? '▾' : '▸' }} 历史播放 · {{ visibleHistory.length }}</span>
        <select
          v-if="historyExpanded"
          :value="historyCategory"
          class="pl-history-select"
          title="按分类筛选历史"
          @click.stop
          @change="emit('update:historyCategory', ($event.target as HTMLSelectElement).value)"
        >
          <option value="all">全部分类</option>
          <option v-for="cat in historyCategories" :key="cat" :value="cat">{{ categoryLabel(cat) }}</option>
        </select>
      </div>
      <template v-if="historyExpanded">
        <div v-if="!visibleHistory.length" class="pl-empty">暂无历史播放记录</div>
        <div
          v-for="m in visibleHistory.slice(0, 30)"
          :key="'hist-' + m.movie_id"
          class="pl-row"
          :class="{ active: currentKey.startsWith(`movie:${m.movie_id}:`) }"
          draggable="true"
          title="拖到画面即可分屏播放"
          @dragstart="onRowDragStart($event, m.movie_id, historyEpIdx(m))"
          @click="emit('play-history-movie', m)"
        >
          <img
            v-if="m.poster_url"
            :src="withPosterBust(m.poster_url, m.movie_id, posterBump)"
            class="pl-thumb"
            draggable="false"
          />
          <span v-else class="pl-index">▶</span>
          <div class="pl-text">
            <div class="pl-title">{{ m.title }}</div>
            <div class="pl-sub">
              {{ categoryLabel(m.category) }} · {{ m.watch?.completed ? '已看完' : `${Math.round(m.watch?.percent || 0)}%` }}
            </div>
          </div>
          <span class="pl-playing">▶</span>
        </div>
      </template>
    </div>
  </aside>
</template>

<style scoped>
.playlist-pane {
  background: var(--surface2);
  border: 1px solid var(--border);
  border-radius: 8px;
  overflow: hidden;
  max-height: min(70vh, 56.25vw);
  display: flex;
  flex-direction: column;
}
.pl-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 8px 10px;
  border-bottom: 1px solid var(--border);
  font-size: 13px;
  color: var(--ui-text-strong);
}
.pl-head-sub { font-size: 11px; color: var(--muted); }
.pl-scroll { overflow-y: auto; padding: 6px; display: flex; flex-direction: column; gap: 3px; }
.pl-section-title {
  font-size: 11px;
  color: var(--muted);
  padding: 6px 4px 2px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}
.pl-fold { cursor: pointer; user-select: none; border-radius: 4px; }
.pl-fold:hover { color: var(--brand); background: var(--bg-hover); }
.pl-history-select {
  background: var(--bg-surface);
  border: 1px solid var(--border-default);
  border-radius: 4px;
  color: var(--fg-default);
  font-size: 10px;
  padding: 2px 4px;
  cursor: pointer;
}
.pl-row {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 6px;
  border-radius: 6px;
  cursor: pointer;
  border: 1px solid transparent;
  background: var(--bg-surface);
}
.pl-row[draggable='true'] {
  cursor: grab;
}
.pl-row[draggable='true']:active {
  cursor: grabbing;
}
.pl-row:hover { border-color: var(--border-strong); background: var(--bg-hover); }
.pl-row.active { border-color: var(--brand); background: var(--brand-surface); }
.pl-index { font-size: 10px; color: var(--muted); width: 18px; text-align: right; flex-shrink: 0; }
.pl-thumb { width: 32px; height: 44px; object-fit: cover; border-radius: 3px; flex-shrink: 0; }
.pl-text { flex: 1; min-width: 0; }
.pl-title { font-size: 12px; color: var(--ui-text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pl-sub { font-size: 10px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pl-playing { color: var(--ui-accent); font-size: 11px; }
.pl-ops { display: flex; gap: 2px; flex-shrink: 0; }
.pl-op { background: transparent; border: none; color: var(--ui-muted); cursor: pointer; font-size: 11px; padding: 2px 3px; }
.pl-op:hover { color: var(--ui-accent-soft); }
.pl-empty { font-size: 11px; color: var(--muted); padding: 10px 6px; text-align: center; }

@media (max-width: 1080px) {
  .playlist-pane { max-height: 280px; }
}
</style>

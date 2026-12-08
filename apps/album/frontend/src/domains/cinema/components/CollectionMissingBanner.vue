<script setup lang="ts">
import type { CollectionMissingResult, DiscoverItem } from '@/types';

defineProps<{
  collection: string;
  loading: boolean;
  result: CollectionMissingResult | null;
  busyId: string;
}>();

const emit = defineEmits<{
  (e: 'exit'): void;
  (e: 'download-part', part: DiscoverItem): void;
  (e: 'watchlist-part', part: DiscoverItem): void;
}>();
</script>

<template>
  <div v-if="collection && (loading || (result && result.total_parts > 0))" class="mw-missing-box">
    <div class="mw-missing-head">
      <div>
        <strong>📦 {{ collection }} · 合集完整度检测</strong>
        <span v-if="loading" class="mw-missing-sub">⏳ 正在对照 TMDB 核对系列作品...</span>
        <span v-else-if="result" class="mw-missing-sub">
          已收藏 {{ result.owned_count }} / {{ result.total_parts }} 部
          <template v-if="result.missing.length"> · 还缺 {{ result.missing.length }} 部</template>
          <template v-else> · 🎉 已全套收齐！</template>
        </span>
      </div>
      <button class="btn-sm" @click="emit('exit')">✕ 退出系列</button>
    </div>
    <div v-if="result?.missing?.length" class="mw-missing-strip">
      <div v-for="mp in result.missing" :key="mp.tmdb_id" class="mw-missing-card">
        <div class="mw-missing-poster">
          <img v-if="mp.poster_url" :src="mp.poster_url" loading="lazy" :alt="mp.title" />
          <div v-else class="mw-missing-ph">🎞️</div>
          <span class="mw-missing-tag">缺片</span>
        </div>
        <div class="mw-missing-title" :title="mp.title">{{ mp.title }}</div>
        <div class="mw-missing-yr">{{ mp.year || '待定' }} · ★{{ mp.rating || '-' }}</div>
        <div class="mw-missing-btns">
          <button
            class="btn-sm primary"
            :disabled="busyId === String(mp.tmdb_id)"
            @click="emit('download-part', mp)"
          >
            {{ busyId === String(mp.tmdb_id) ? '⏳' : '🎯 补齐' }}
          </button>
          <button
            class="btn-sm"
            :disabled="mp.in_watchlist"
            title="加入想看清单"
            @click="emit('watchlist-part', mp)"
          >
            {{ mp.in_watchlist ? '📌' : '☆' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mw-missing-box {
  padding: 12px 14px;
  border-radius: var(--radius-md);
  background: var(--bg-surface);
  border: 1px solid var(--border-default);
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.mw-missing-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}
.mw-missing-sub { margin-left: 10px; font-size: 12.5px; color: var(--fg-muted); }
.mw-missing-strip { display: flex; gap: 10px; overflow-x: auto; padding-bottom: 4px; }
.mw-missing-card {
  width: 124px; flex-shrink: 0; display: flex; flex-direction: column; gap: 4px; padding: 6px;
  border-radius: var(--radius-md); background: var(--bg-sunken); border: 1px dashed var(--border-default);
}
.mw-missing-poster { position: relative; aspect-ratio: 2 / 3; border-radius: 7px; overflow: hidden; background: var(--bg-hover); }
.mw-missing-poster img { width: 100%; height: 100%; object-fit: cover; filter: grayscale(65%) opacity(0.78); }
.mw-missing-ph { width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; font-size: 24px; }
.mw-missing-tag {
  position: absolute; top: 5px; left: 5px; padding: 1px 6px; border-radius: 5px;
  background: var(--warning-surface); color: var(--warning); font-size: 10px; font-weight: 700;
}
.mw-missing-title { font-size: 12px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.mw-missing-yr { font-size: 11px; color: var(--muted); }
.mw-missing-btns { display: flex; gap: 4px; margin-top: 2px; }
.mw-missing-btns > .primary { flex: 1; }
</style>

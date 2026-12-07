<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import type { MovieItem } from '../../types';

const props = defineProps<{
  visible: boolean;
  primary: MovieItem | null;
  allMovies: MovieItem[];
  busy: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'confirm', secondaryIds: number[]): void;
}>();

const search = ref('');
const selectedIds = ref<Set<number>>(new Set());

watch(
  () => [props.visible, props.primary?.movie_id],
  () => {
    selectedIds.value = new Set();
    if (props.primary) {
      // Pre-fill first 3 chars of title or folder name to surface likely sibling seasons right away
      const clean = (props.primary.title || '').replace(/第.+季|Season\s*\d+|S\d+/gi, '').trim();
      search.value = clean.slice(0, 6);
    } else {
      search.value = '';
    }
  }
);

const candidates = computed(() => {
  if (!props.primary) return [];
  const q = search.value.trim().toLowerCase();
  return props.allMovies
    .filter((m) => m.movie_id !== props.primary!.movie_id && m.library_id === props.primary!.library_id)
    .filter((m) => {
      if (!q) return true;
      return (
        (m.title || '').toLowerCase().includes(q) ||
        (m.original_title || '').toLowerCase().includes(q) ||
        (m.folder_path || '').toLowerCase().includes(q)
      );
    })
    .slice(0, 40);
});

function toggle(id: number) {
  const next = new Set(selectedIds.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  selectedIds.value = next;
}
</script>

<template>
  <div v-if="visible && primary" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box" style="max-width: 660px; width: 92vw;">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
        <h3 style="margin: 0;">🔗 合并同剧其他目录到「{{ primary.title }}」</h3>
        <button class="btn-sm" @click="emit('close')">✕</button>
      </div>
      <p style="margin: 0 0 10px; font-size: 12.5px; color: var(--muted);">
        适合把并列目录（如 <code>恶魔召唤你 S02</code>、<code>Yuru Camp S3</code>、<code>Dandadan</code>）合并为同一部剧的多季卡片，不会移动硬盘原文件，随时可在详情页解除合并。
      </p>
      <input
        v-model="search"
        type="text"
        placeholder="筛选同库中的其他作品/目录名..."
        style="width: 100%; margin-bottom: 10px;"
      />
      <div class="mm-list">
        <label v-for="c in candidates" :key="c.movie_id" class="mm-item" :class="{ checked: selectedIds.has(c.movie_id) }">
          <input type="checkbox" :checked="selectedIds.has(c.movie_id)" @change="toggle(c.movie_id)" />
          <div class="mm-info">
            <div class="mm-title">{{ c.title }} <span class="mm-eps">({{ c.episode_count }} 集)</span></div>
            <div class="mm-path">{{ c.folder_path }}</div>
          </div>
        </label>
        <div v-if="!candidates.length" style="text-align: center; padding: 20px; color: var(--muted); font-size: 13px;">
          当前媒体库中未找到匹配的其他目录，可清空关键词查看全部
        </div>
      </div>
      <div style="display: flex; justify-content: flex-end; gap: 8px; margin-top: 12px;">
        <button class="btn-sm" @click="emit('close')">取消</button>
        <button
          class="btn-sm primary"
          :disabled="busy || selectedIds.size === 0"
          @click="emit('confirm', Array.from(selectedIds))"
        >
          {{ busy ? '合并重扫中...' : `确认合并 (${selectedIds.size} 个目录)` }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mm-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: 48vh;
  overflow-y: auto;
}

.mm-item {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 8px 10px;
  border-radius: 9px;
  border: 1px solid rgba(148, 163, 184, 0.16);
  background: rgba(15, 23, 42, 0.65);
  cursor: pointer;
}

.mm-item.checked {
  border-color: rgba(59, 130, 246, 0.6);
  background: rgba(37, 99, 235, 0.16);
}

.mm-info {
  min-width: 0;
  flex: 1;
}

.mm-title {
  font-size: 13px;
  font-weight: 600;
}

.mm-eps {
  font-weight: 400;
  color: var(--muted);
  font-size: 12px;
}

.mm-path {
  font-size: 11.5px;
  color: var(--muted);
  word-break: break-all;
  margin-top: 2px;
}
</style>

<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { api } from '../api/client';
import { useInfiniteScroll } from '../composables/useInfiniteScroll';
import { useToast } from '../composables/useToast';
import AsyncBoundary from '../design/patterns/AsyncBoundary.vue';
import DataToolbar from '../design/patterns/DataToolbar.vue';
import PageHeader from '../design/patterns/PageHeader.vue';
import type { Photo } from '../types';

const emit = defineEmits<{
  (e: 'updated'): void;
}>();

const { showToast } = useToast();

const photos = ref<Photo[]>([]);
const pendingRo = ref<any[]>([]);
const offset = ref(0);
const hasMore = ref(false);
const loading = ref(false);
const loadError = ref<string | null>(null);
const sentinelRef = ref<HTMLElement | null>(null);

async function loadData(reset = true) {
  if (reset) {
    offset.value = 0;
    hasMore.value = false;
    loadError.value = null;
  } else if (loading.value || !hasMore.value) {
    return;
  }
  loading.value = true;
  try {
    const [trashRes, roRes] = await Promise.all([
      api.getTrash(offset.value, 60),
      reset ? api.getPendingRo() : Promise.resolve(null),
    ]);
    const list = trashRes.photos || [];
    if (reset) {
      photos.value = list;
    } else {
      photos.value.push(...list);
    }
    hasMore.value = Boolean(trashRes.has_more);
    offset.value = trashRes.next_offset ?? photos.value.length;
    if (roRes) {
      pendingRo.value = roRes.items || [];
    }
  } catch (err: any) {
    const msg = err?.message || '未知错误';
    if (reset && !photos.value.length) loadError.value = msg;
    showToast('加载回收站失败: ' + msg, 'error');
  } finally {
    loading.value = false;
  }
}

useInfiniteScroll(sentinelRef, () => !loading.value && hasMore.value, () => loadData(false));

onMounted(() => {
  loadData();
});

async function handleRestoreOne(p: Photo) {
  try {
    await api.restoreTrash([p.photo_id]);
    showToast(`已还原 ${p.file_name}`, 'ok', 2000);
    await loadData();
    emit('updated');
  } catch (err: any) {
    showToast('还原失败: ' + err.message, 'error');
  }
}

async function handleRestoreAll() {
  const ids = photos.value.map((p) => p.photo_id);
  if (!ids.length) return;
  try {
    await api.restoreTrash(ids);
    showToast(`已还原 ${ids.length} 张照片`, 'ok', 3000);
    await loadData();
    emit('updated');
  } catch (err: any) {
    showToast('还原失败: ' + err.message, 'error');
  }
}

async function handlePurgeAll() {
  if (!confirm('彻底清空回收站？可写盘将永久从硬盘删除，只读盘仅清理相册记录。')) return;
  try {
    const res = await api.purgeTrash([]);
    const purged = res.result?.purged ?? 0;
    showToast(`已清空 ${purged} 项照片`, 'info', 3000);
    await loadData();
    emit('updated');
  } catch (err: any) {
    showToast('清空失败: ' + err.message, 'error');
  }
}

async function handleExecutePendingRo() {
  try {
    const res = await api.executePendingRo();
    const r = res.result || {};
    showToast(`已物理删除 ${r.deleted} 个文件（仍只读 ${r.still_readonly} 个）`, r.still_readonly ? 'warn' : 'ok', 4000);
    await loadData();
  } catch (err: any) {
    showToast('执行补删失败: ' + err.message, 'error');
  }
}

async function handleClearPendingRo() {
  try {
    await api.clearPendingRo();
    showToast('已清空只读待删清单', 'info');
    await loadData();
  } catch (err: any) {
    showToast('清空失败: ' + err.message, 'error');
  }
}
</script>

<template>
  <div class="trash-pane">
    <PageHeader
      title="🗑️ 回收站"
      subtitle="可点击单张还原；只读盘清空时保留待删清单，磁盘恢复可写后一键补删源文件。"
      domain="photo"
    >
      <template #actions>
        <button :disabled="!photos.length" @click="handleRestoreAll">↩️ 全部还原</button>
        <button class="danger" :disabled="!photos.length" @click="handlePurgeAll">🔥 清空回收站</button>
      </template>
    </PageHeader>

    <DataToolbar v-if="pendingRo.length > 0" class="trash-ro-bar">
      <template #left>
        <span class="trash-ro-text">
          ⚠️ 存在 {{ pendingRo.length }} 个因磁盘只读未物理删除的文件清单，可写后点击补删。
        </span>
      </template>
      <template #right>
        <button class="danger btn-sm" @click="handleExecutePendingRo">🧹 补删磁盘源文件</button>
        <button class="btn-sm" @click="handleClearPendingRo">忽略清单</button>
      </template>
    </DataToolbar>

    <AsyncBoundary
      :loading="loading"
      :error="loadError"
      :empty="photos.length === 0"
      loading-text="正在加载回收站..."
      empty-title="回收站为空"
      empty-hint="已删除的照片会先暂存这里，可随时恢复或彻底清理。"
      @retry="loadData(true)"
    >
      <div class="grid">
        <div
          v-for="p in photos"
          :key="p.photo_id"
          class="card"
          title="点击还原此照片"
          @click="handleRestoreOne(p)"
        >
          <div class="badges-tl">
            <span v-if="p.has_live_photo" class="tag live">◉ LIVE</span>
            <span v-if="p.trash_reason === 'readonly_logical'" class="tag ro">只读逻辑删</span>
          </div>
          <div class="card-thumb-wrap">
            <img :src="p.thumb_url" loading="lazy" />
          </div>
          <div class="card-cap">{{ p.file_name }} (点此还原)</div>
        </div>
      </div>

      <div ref="sentinelRef" class="trash-sentinel">
        <span v-if="loading && photos.length">⏳ 正在自动加载更多...</span>
        <span v-else-if="hasMore">向下滚动自动加载</span>
      </div>
    </AsyncBoundary>
  </div>
</template>

<style scoped>
.trash-pane {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}
.trash-ro-bar {
  background: var(--warning-surface);
  border-color: var(--warning);
}
.trash-ro-text {
  font-size: var(--text-xs);
  color: var(--warning);
}
.trash-sentinel {
  text-align: center;
  padding: var(--sp-4);
  color: var(--fg-muted);
  font-size: var(--text-sm);
}
</style>

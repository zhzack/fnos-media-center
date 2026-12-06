<script setup lang="ts">
import { ref, onMounted } from 'vue';
import { api } from '../api/client';
import { useToast } from '../composables/useToast';
import { useInfiniteScroll } from '../composables/useInfiniteScroll';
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
const sentinelRef = ref<HTMLElement | null>(null);

async function loadData(reset = true) {
  if (reset) {
    offset.value = 0;
    hasMore.value = false;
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
    showToast('加载回收站失败: ' + err.message, 'error');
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
  const ids = photos.value.map(p => p.photo_id);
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
  <div class="pane">
    <div class="toolbar">
      <span class="meta" style="flex: 1;">
        移入回收站的照片可随时点击单张或批量还原。注：若所在磁盘为只读挂载，清空时会保留待删路径清单，磁盘恢复可写后可一键补删源文件。
      </span>
      <button :disabled="!photos.length" @click="handleRestoreAll">↩️ 全部还原</button>
      <button class="danger" :disabled="!photos.length" @click="handlePurgeAll">🔥 清空回收站</button>
    </div>

    <!-- Pending RO notice banner -->
    <div v-if="pendingRo.length > 0" class="ro-notice">
      <span>
        ⚠️ 存在 {{ pendingRo.length }} 个此前因磁盘只读未物理删除的文件清单。若磁盘已改为可读写，可点击右侧执行补删。
      </span>
      <div style="display: flex; gap: 8px;">
        <button class="danger btn-sm" @click="handleExecutePendingRo">🧹 补删磁盘源文件</button>
        <button class="btn-sm" @click="handleClearPendingRo">忽略清单</button>
      </div>
    </div>

    <div v-if="!photos.length && loading" class="sentinel">加载中...</div>
    <div v-else-if="!photos.length" class="sentinel">回收站为空，暂无已删除照片</div>

    <div v-else class="grid">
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

    <div ref="sentinelRef" class="sentinel" style="text-align: center; padding: 16px; color: var(--muted); font-size: 13px;">
      <span v-if="loading && photos.length">⏳ 正在自动加载更多...</span>
      <span v-else-if="hasMore">向下滚动自动加载</span>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue';
import { api } from '../api/client';
import { formatBytes } from '../composables/useFormat';
import { useToast } from '../composables/useToast';
import { useInfiniteScroll } from '../composables/useInfiniteScroll';
import AsyncBoundary from '../design/patterns/AsyncBoundary.vue';
import DataToolbar from '../design/patterns/DataToolbar.vue';
import PageHeader from '../design/patterns/PageHeader.vue';
import type { DuplicateGroup, DuplicateSummary } from '../types';

const emit = defineEmits<{
  (e: 'updated'): void;
}>();

const { showToast } = useToast();

const kind = ref<'all' | 'exact' | 'name_copy'>('all');
const offset = ref(0);
const limit = ref(25);
const hasMore = ref(false);
const loading = ref(false);
const loadError = ref<string | null>(null);
const sentinelRef = ref<HTMLElement | null>(null);

useInfiniteScroll(sentinelRef, () => !loading.value && hasMore.value, () => loadData(false));
const groups = ref<DuplicateGroup[]>([]);
const summary = ref<DuplicateSummary | null>(null);

const selectedIds = ref<Set<number>>(new Set());
const scanning = ref(false);
const resolvingAll = ref(false);
const scanStatusText = ref('');

async function loadData(reset = false) {
  if (reset) {
    offset.value = 0;
    hasMore.value = false;
    loadError.value = null;
    groups.value = [];
    selectedIds.value.clear();
  }
  loading.value = true;
  try {
    const res = await api.getDuplicates(kind.value, offset.value, limit.value);
    summary.value = res.summary;
    hasMore.value = res.has_more;
    offset.value = res.next_offset;
    if (reset) {
      groups.value = res.groups || [];
    } else {
      groups.value.push(...(res.groups || []));
    }
  } catch (err: any) {
    const msg = err?.message || '未知错误';
    if (!groups.value.length) loadError.value = msg;
    showToast('加载查重数据失败: ' + msg, 'error');
  } finally {
    loading.value = false;
  }
}

onMounted(() => {
  loadData(true);
});

function toggleSelect(photoId: number) {
  if (selectedIds.value.has(photoId)) {
    selectedIds.value.delete(photoId);
  } else {
    selectedIds.value.add(photoId);
  }
}

function selectGroupCopies(grp: DuplicateGroup) {
  const redundantPids = grp.photos.filter(p => !p.is_suggested_keep).map(p => p.photo_id);
  const allSelected = redundantPids.every(id => selectedIds.value.has(id));
  if (allSelected) {
    redundantPids.forEach(id => selectedIds.value.delete(id));
  } else {
    redundantPids.forEach(id => selectedIds.value.add(id));
  }
}

function selectAllRedundant() {
  groups.value.forEach(grp => {
    grp.photos.forEach(p => {
      if (!p.is_suggested_keep) {
        selectedIds.value.add(p.photo_id);
      }
    });
  });
  showToast(`已勾选当前已加载 ${groups.value.length} 组中的 ${selectedIds.value.size} 张冗余副本（原图已自动保护）`, 'info');
}

async function handleResolveAll(permanent = false) {
  if (!summary.value || summary.value.total_reclaimable_photos <= 0) {
    showToast('当前没有可清理的冗余副本', 'info');
    return;
  }
  const kindLabel =
    kind.value === 'exact'
      ? 'MD5 完全一致'
      : kind.value === 'name_copy'
        ? '衍生副本命名'
        : '全部类型';
  const countHint =
    kind.value === 'all'
      ? `${summary.value.total_reclaimable_photos.toLocaleString()} 张 / ${formatBytes(summary.value.total_reclaimable_bytes)}`
      : kind.value === 'exact'
        ? `${summary.value.exact_group_count.toLocaleString()} 组 / ${formatBytes(summary.value.exact_reclaimable_bytes)}`
        : `${summary.value.name_copy_group_count.toLocaleString()} 组 / ${formatBytes(summary.value.name_copy_reclaimable_bytes)}`;
  const msg = permanent
    ? `⚠️ 危险操作：确认直接对整个数据库的【${kindLabel}】全部冗余副本（${countHint}）执行永久物理删除？\n每组推荐保留的原件将自动保护，但副本删除后无法恢复！`
    : `🚀 确认一键将整个数据库的【${kindLabel}】全部冗余副本（${countHint}）移入回收站？\n每组「推荐保留」的原图都会自动跳过保护，移入回收站后仍可随时还原。`;
  if (!confirm(msg)) return;

  resolvingAll.value = true;
  try {
    const res = await api.resolveAllDuplicates(kind.value, permanent, true, false);
    if (res.queued) {
      showToast(
        `🚀 已提交全库后台清理任务（共 ${res.target_count} 张 / ${res.group_count} 组，预计释放 ${formatBytes(res.reclaimable_bytes)}），可在右上角任务队列查看实时进度`,
        'ok',
        5000
      );
    } else {
      const moved = res.result?.physical_moved ?? res.target_count;
      showToast(
        permanent
          ? `✅ 已全库永久清理 ${moved} 张冗余副本（释放 ${formatBytes(res.reclaimable_bytes)}）`
          : `✅ 已全库移入回收站 ${moved} 张冗余副本（释放 ${formatBytes(res.reclaimable_bytes)}）`,
        'ok',
        4000
      );
      selectedIds.value.clear();
      await loadData(true);
      emit('updated');
    }
  } catch (err: any) {
    showToast('全库清理失败: ' + err.message, 'error');
  } finally {
    resolvingAll.value = false;
  }
}

function clearSelection() {
  selectedIds.value.clear();
}

async function handleScanHashes() {
  scanning.value = true;
  scanStatusText.value = '正在计算内容哈希...';
  try {
    let scannedTotal = 0;
    while (true) {
      const res = await api.scanDuplicates(1000);
      scannedTotal += res.scanned || 0;
      scanStatusText.value = `已计算 ${scannedTotal} 个文件哈希 (剩余 ${res.remaining || 0})...`;
      if (res.done || res.scanned === 0) break;
    }
    showToast(`哈希扫描完成，已更新 ${scannedTotal} 个文件`, 'ok');
    scanStatusText.value = '';
    await loadData(true);
    emit('updated');
  } catch (err: any) {
    showToast('扫描哈希失败: ' + err.message, 'error');
  } finally {
    scanning.value = false;
  }
}

async function handleResolve(permanent = false) {
  const ids = Array.from(selectedIds.value);
  if (!ids.length) return;
  if (permanent && !confirm(`⚠️ 危险操作：确认永久彻底删除选中的 ${ids.length} 张副本文件？此操作直接物理删除源文件，不可撤销！`)) {
    return;
  }

  try {
    const res = await api.batchResolveDuplicates(ids, permanent, true);
    const moved = res.result?.physical_moved ?? ids.length;
    showToast(
      permanent ? `已永久彻底删除 ${moved} 个副本文件！` : `已移入回收站 ${moved} 个副本文件（支持撤销）`,
      'ok',
      3500
    );
    selectedIds.value.clear();
    await loadData(true);
    emit('updated');
  } catch (err: any) {
    showToast('清理失败: ' + err.message, 'error');
  }
}

const totalSelectedBytes = ref(0);
function computeSelectedBytes() {
  let bytes = 0;
  groups.value.forEach(g => {
    g.photos.forEach(p => {
      if (selectedIds.value.has(p.photo_id)) {
        bytes += (p.file_size || 0);
      }
    });
  });
  return bytes;
}
</script>

<template>
  <div class="pane">
    <PageHeader
      title="🪞 重复照片查重与清理"
      subtitle="智能识别 MD5 完全一致副本与衍生命名副本，每组原件自动受保护"
      domain="photo"
    >
      <template #actions>
        <button :disabled="scanning" @click="handleScanHashes">
          ⚡ {{ scanning ? '正在计算哈希...' : '立即扫描哈希' }}
        </button>
        <button @click="loadData(true)">🔄 刷新</button>
      </template>
    </PageHeader>

    <!-- Top Summary Banner -->
    <div v-if="summary" class="dup-summary-banner">
      <div class="dup-summary-item">
        <span class="dup-summary-num">{{ summary.total_group_count.toLocaleString() }}</span>
        <span class="dup-summary-lbl">发现重复组</span>
      </div>
      <div class="dup-summary-item">
        <span class="dup-summary-num">{{ summary.total_reclaimable_photos.toLocaleString() }}</span>
        <span class="dup-summary-lbl">冗余副本照片</span>
      </div>
      <div class="dup-summary-item highlight">
        <span class="dup-summary-num">{{ formatBytes(summary.total_reclaimable_bytes) }}</span>
        <span class="dup-summary-lbl">可释放存储空间</span>
      </div>
      <div v-if="summary.unhashed_collision_count > 0" class="dup-summary-item">
        <span class="dup-summary-num" style="color: var(--warn);">{{ summary.unhashed_collision_count.toLocaleString() }}</span>
        <span class="dup-summary-lbl">未哈希大小碰撞项</span>
      </div>
    </div>

    <!-- Toolbar -->
    <DataToolbar>
      <template #left>
        <select v-model="kind" @change="loadData(true)">
          <option value="all">全部重复 (MD5完全一致 + 衍生副本命名)</option>
          <option value="exact">仅内容完全相同 (MD5 / 大小)</option>
          <option value="name_copy">仅衍生副本命名 (_2 / 副本 / (1))</option>
        </select>

        <select v-model.number="limit" title="每页加载的重复组数量" @change="loadData(true)">
          <option :value="25">每次加载 25 组</option>
          <option :value="100">每次加载 100 组</option>
          <option :value="200">每次加载 200 组</option>
          <option :value="500">每次加载 500 组</option>
        </select>

        <button @click="selectAllRedundant">
          ✨ 勾选已加载页 ({{ groups.length }} 组)
        </button>
      </template>

      <template #right>
        <span v-if="scanStatusText" class="meta" style="color: var(--accent);">
          {{ scanStatusText }}
        </span>

        <button
          v-if="summary && summary.total_reclaimable_photos > 0"
          class="primary"
          :disabled="resolvingAll"
          title="无需翻页，直接对整个数据库中的所有冗余副本移入回收站（每组原图自动保护）"
          @click="handleResolveAll(false)"
        >
          {{ resolvingAll ? '⏳ 处理中...' : `🚀 一键全库移入回收站 (${summary.total_reclaimable_photos.toLocaleString()} 张 · ${formatBytes(summary.total_reclaimable_bytes)})` }}
        </button>

        <button
          v-if="summary && summary.total_reclaimable_photos > 0"
          class="danger"
          :disabled="resolvingAll"
          title="直接对全库所有冗余副本执行物理永久删除（每组原图自动保护）"
          @click="handleResolveAll(true)"
        >
          🔥 全库永久清理
        </button>
      </template>
    </DataToolbar>

    <!-- Duplicate Groups List -->
    <AsyncBoundary
      :loading="loading"
      :error="loadError"
      :empty="!groups.length"
      loading-text="正在智能分析相册中的完全重复与衍生副本..."
      empty-title="🎉 未发现任何重复或衍生副本文件！相册非常整洁。"
      @retry="loadData(true)"
    >
      <div style="display: flex; flex-direction: column; gap: 14px;">
      <div v-for="grp in groups" :key="grp.group_id" class="dup-group-card">
        <div class="dup-group-header">
          <div class="dup-group-title">
            <span
              v-if="grp.kind === 'exact'"
              class="tag art"
              style="background: rgba(56,189,248,0.18); border-color: var(--ui-accent); color: var(--ui-accent-soft);"
            >
              MD5 完全一致
            </span>
            <span
              v-else-if="grp.kind === 'name_copy'"
              class="tag raw"
              style="background: rgba(251,191,36,0.15); border-color: var(--ui-warn); color: var(--ui-warn-soft);"
            >
              衍生副本命名
            </span>
            <span v-else class="tag" style="background: rgba(168,85,247,0.18); border-color: var(--ui-purple); color: var(--ui-purple-soft);">
              内容相同+副本
            </span>

            <span>{{ grp.base_stem || '未命名前缀' }}</span>
            <span class="meta">{{ grp.match_reason }}</span>
          </div>

          <div class="dup-group-meta">
            <span>共 {{ grp.count }} 项 · 冗余可释放 <strong>{{ formatBytes(grp.reclaimable_size) }}</strong></span>
            <button class="btn-sm" @click="selectGroupCopies(grp)">
              勾选该组副本
            </button>
          </div>
        </div>

        <div class="dup-photos-row">
          <div
            v-for="p in grp.photos"
            :key="p.photo_id"
            :class="[
              'dup-item-card',
              p.is_suggested_keep ? 'is-keep' : 'is-redundant',
              { selected: selectedIds.has(p.photo_id) }
            ]"
            @click="toggleSelect(p.photo_id)"
          >
            <div class="card-thumb-wrap">
              <div class="badges-tl">
                <span v-if="p.is_suggested_keep" class="dup-badge keep">⭐ 推荐保留 (原件)</span>
                <span v-else class="dup-badge copy">⚠️ 冗余副本 {{ p.copy_tag ? `(${p.copy_tag})` : '' }}</span>
              </div>

              <div class="badges-tr">
                <div class="sel-box">{{ selectedIds.has(p.photo_id) ? '✓' : '' }}</div>
              </div>

              <img :src="p.thumb_url" loading="lazy" />
            </div>

            <div class="dup-item-info">
              <div class="dup-item-name" :title="p.file_name">{{ p.file_name }}</div>
              <div>{{ p.width && p.height ? `${p.width}×${p.height} · ` : '' }}{{ formatBytes(p.file_size) }}</div>
              <div class="dup-item-path" :title="p.file_path">{{ p.file_path }}</div>
            </div>
          </div>
        </div>
      </div>

      <!-- Infinite scroll sentinel -->
      <div ref="sentinelRef" class="sentinel" style="text-align: center; padding: 16px; color: var(--muted); font-size: 13px;">
        <span v-if="loading">⏳ 正在自动加载更多重复组...</span>
        <span v-else-if="hasMore">向下滚动自动加载</span>
        <span v-else-if="groups.length > 0">已展示全部 {{ groups.length }} 组</span>
      </div>
      </div>
    </AsyncBoundary>

    <!-- Floating Batch Resolve Bar -->
    <div v-if="selectedIds.size > 0" class="batch-bar">
      <span style="font-weight: 600; font-size: 13px;">
        已选 {{ selectedIds.size }} 张副本 (共 {{ formatBytes(computeSelectedBytes()) }})
      </span>
      <button class="btn-sm" @click="selectAllRedundant">✨ 勾选全部冗余副本</button>
      <button class="btn-sm" @click="clearSelection">取消选择</button>
      <button class="primary btn-sm" @click="handleResolve(false)">🗑️ 移入回收站</button>
      <button class="danger btn-sm" @click="handleResolve(true)">🔥 永久彻底删除</button>
    </div>
  </div>
</template>

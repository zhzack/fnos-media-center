<script setup lang="ts">
import { ref, onMounted } from 'vue';
import { api } from '../api/client';
import { formatBytes } from '../composables/useFormat';
import { useToast } from '../composables/useToast';
import { useInfiniteScroll } from '../composables/useInfiniteScroll';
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
const sentinelRef = ref<HTMLElement | null>(null);

useInfiniteScroll(sentinelRef, () => !loading.value && hasMore.value, () => loadData(false));
const groups = ref<DuplicateGroup[]>([]);
const summary = ref<DuplicateSummary | null>(null);

const selectedIds = ref<Set<number>>(new Set());
const scanning = ref(false);
const scanStatusText = ref('');

async function loadData(reset = false) {
  if (reset) {
    offset.value = 0;
    hasMore.value = false;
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
    showToast('加载查重数据失败: ' + err.message, 'error');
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
  showToast(`已智能勾选全部 ${selectedIds.value.size} 张冗余副本（原图已自动保护）`, 'info');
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
    <div class="toolbar">
      <select v-model="kind" @change="loadData(true)">
        <option value="all">全部重复 (MD5完全一致 + 衍生副本命名)</option>
        <option value="exact">仅内容完全相同 (MD5 / 大小)</option>
        <option value="name_copy">仅衍生副本命名 (_2 / 副本 / (1))</option>
      </select>

      <button class="primary" @click="selectAllRedundant">
        ✨ 智能勾选全部冗余副本
      </button>

      <button :disabled="scanning" @click="handleScanHashes">
        ⚡ {{ scanning ? '正在计算哈希...' : '立即扫描哈希' }}
      </button>

      <button @click="loadData(true)">🔄 刷新</button>

      <span v-if="scanStatusText" class="meta" style="color: var(--accent); margin-left: auto;">
        {{ scanStatusText }}
      </span>
    </div>

    <!-- Duplicate Groups List -->
    <div v-if="loading && !groups.length" class="sentinel">
      正在智能分析相册中的完全重复与衍生副本...
    </div>

    <div v-else-if="!groups.length" class="sentinel">
      🎉 未发现任何重复或衍生副本文件！相册非常整洁。
    </div>

    <div v-else style="display: flex; flex-direction: column; gap: 14px;">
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

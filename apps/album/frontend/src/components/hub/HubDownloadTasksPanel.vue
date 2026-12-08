<script setup lang="ts">
import { computed, ref } from 'vue';
import { api } from '../../api/client';
import { useToast } from '../../composables/useToast';

const props = defineProps<{
  globalSpeed: string;
  active: any[];
  waiting: any[];
  stopped: any[];
  qbConnected?: boolean;
  qbSpeed?: string;
  qbTasks?: any[];
}>();

const emit = defineEmits<{
  (e: 'refresh'): void;
}>();

const { showToast } = useToast();
const showMetadata = ref(false);
const purging = ref(false);
const engineFilter = ref<'all' | 'qb' | 'aria2'>('all');

function isMetadataTask(t: any): boolean {
  return String(t?.name || '').trim().startsWith('[METADATA]');
}

const hiddenMetadataCount = computed(() => (props.stopped || []).filter((t) => isMetadataTask(t)).length);
const visibleStopped = computed(() =>
  showMetadata.value ? (props.stopped || []) : (props.stopped || []).filter((t) => !isMetadataTask(t))
);

const qbItems = computed(() => (props.qbTasks || []).map((t) => ({ ...t, _engine: 'qb' as const })));
const ariaItems = computed(() =>
  [...(props.active || []), ...(props.waiting || []), ...visibleStopped.value].map((t) => ({
    ...t,
    _engine: 'aria2' as const,
  }))
);

const allTasks = computed(() => {
  if (engineFilter.value === 'qb') return qbItems.value;
  if (engineFilter.value === 'aria2') return ariaItems.value;
  return [...qbItems.value, ...ariaItems.value];
});

function statusLabel(st: string): { text: string; style: string } {
  if (st === 'active') return { text: '⬇️ 下载中', style: 'background: var(--success-surface); color: var(--success); border-color: var(--success);' };
  if (st === 'waiting') return { text: '⏳ 等待中', style: 'background: var(--info-surface); color: var(--info); border-color: var(--info);' };
  if (st === 'paused') return { text: '⏸️ 已暂停', style: 'background: var(--warning-surface); color: var(--warning); border-color: var(--warning);' };
  if (st === 'complete') return { text: '✅ 已完成', style: 'background: var(--success-surface); color: var(--success); border-color: var(--success);' };
  if (st === 'removed') return { text: '⚪ 已移除', style: '' };
  return { text: '❌ 出错', style: 'background: var(--danger-surface); color: var(--danger); border-color: var(--danger);' };
}

async function handleAriaAction(action: string, gid: string) {
  try {
    const res = await api.hubTaskAction(action, gid);
    if (!res.success) throw new Error(res.error || '操作失败');
    emit('refresh');
  } catch (err: any) {
    showToast('Aria2 操作失败: ' + err.message, 'error');
  }
}

async function handleQbAction(action: string, hash: string) {
  try {
    const res = await api.hubQbAction(action, hash);
    if (!res.success) throw new Error(res.error || '操作失败');
    emit('refresh');
  } catch (err: any) {
    showToast('qBittorrent 操作失败: ' + err.message, 'error');
  }
}

async function handlePurgeStopped() {
  purging.value = true;
  try {
    const res = await api.hubTaskAction('purge', '');
    if (!res.success) throw new Error(res.error || '清理失败');
    showToast('已清除 Aria2 历史与元数据记录', 'ok');
    emit('refresh');
  } catch (err: any) {
    showToast('清除失败: ' + err.message, 'error');
  } finally {
    purging.value = false;
  }
}
</script>

<template>
  <div style="display: flex; flex-direction: column; gap: 10px;">
    <div class="row-card" style="justify-content: space-between; flex-wrap: wrap; gap: 10px;">
      <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
        <strong style="font-size: 14px; color: var(--fg-default);">📥 双引擎下载监控 ({{ allTasks.length }})</strong>
        <span class="tag" :style="qbConnected ? 'color: var(--success); border-color: var(--success);' : 'color: var(--fg-muted);'">
          🌀 qB {{ qbConnected ? `在线 ⚡ ${qbSpeed || '0 B/s'}` : '离线' }}
        </span>
        <span class="tag art">⚡ Aria2 {{ globalSpeed || '0 B/s' }}</span>
      </div>
      <div style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap;">
        <button class="btn-sm" :class="{ active: engineFilter === 'all' }" @click="engineFilter = 'all'">全部</button>
        <button class="btn-sm" :class="{ active: engineFilter === 'qb' }" @click="engineFilter = 'qb'">🌀 qB ({{ qbItems.length }})</button>
        <button class="btn-sm" :class="{ active: engineFilter === 'aria2' }" @click="engineFilter = 'aria2'">⚡ Aria2 ({{ ariaItems.length }})</button>
        <button v-if="hiddenMetadataCount > 0" class="btn-sm" @click="showMetadata = !showMetadata">
          {{ showMetadata ? '🙈 隐藏' : '👁️ 显示' }}元数据 ({{ hiddenMetadataCount }})
        </button>
        <button v-if="(stopped || []).length > 0" class="btn-sm" :disabled="purging" @click="handlePurgeStopped">
          {{ purging ? '清理中...' : '🧹 清除 Aria2 记录' }}
        </button>
        <button class="btn-sm" @click="emit('refresh')">🔄 刷新</button>
      </div>
    </div>

    <div v-if="!allTasks.length" class="sentinel" style="padding: 28px; text-align: center; color: var(--fg-muted);">
      暂无进行中、等待或历史记录的下载任务
    </div>

    <div v-for="t in allTasks" :key="`${t._engine}-${t.hash || t.gid}`" class="row-card" style="flex-direction: column; align-items: stretch; gap: 8px;">
      <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap;">
        <div style="display: flex; align-items: center; gap: 6px; min-width: 0; flex: 1;">
          <span class="tag" :style="t._engine === 'qb' ? 'color: var(--brand); border-color: var(--brand);' : ''">
            {{ t._engine === 'qb' ? '🌀 qB' : '⚡ Aria2' }}
          </span>
          <strong style="font-size: 13px; color: var(--fg-default); word-break: break-all;">{{ t.name || t.gid || t.hash }}</strong>
        </div>
        <div style="display: flex; gap: 6px; align-items: center;">
          <span v-if="t._engine === 'qb' && t.category" class="tag">{{ t.category }}</span>
          <span v-if="t._engine === 'qb' && t.sequential" class="tag" style="color: var(--success);">⚡ 顺序</span>
          <span class="tag" :style="statusLabel(t.status).style">{{ statusLabel(t.status).text }}</span>
        </div>
      </div>

      <div style="height: 6px; border-radius: 999px; background: var(--bg-sunken); border: 1px solid var(--border-subtle); overflow: hidden;">
        <div
          style="height: 100%; background: linear-gradient(90deg, var(--brand), var(--brand-hover)); transition: width 0.3s;"
          :style="{ width: `${t.progress || 0}%`, minWidth: (t.progress || 0) > 0 ? '4px' : '0' }"
        ></div>
      </div>

      <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
        <div class="meta" style="display: flex; gap: 10px; flex-wrap: wrap;">
          <span>进度: <b style="color: var(--fg-default);">{{ t.progress }}%</b> ({{ t.size_done }} / {{ t.size_total }})</span>
          <span>下行: <b>{{ t.speed_str }}</b> · 上传: {{ t.upload_speed_str || '0 B/s' }}</span>
          <span>节点/做种: {{ t.seeds ?? 0 }}</span>
          <span v-if="t.dir">📁 {{ t.dir }}</span>
          <span v-if="t.error_msg" style="color: var(--danger);">{{ t.error_msg }}</span>
        </div>

        <div v-if="t._engine === 'qb'" style="display: flex; gap: 6px; flex-wrap: wrap;">
          <button
            class="btn-sm"
            :class="{ active: t.sequential }"
            title="开启/关闭顺序下载（利于边下边看与首尾预览）"
            @click="handleQbAction('toggle_sequential', t.hash)"
          >
            {{ t.sequential ? '✓ 顺序下载' : '⚡ 顺序下载' }}
          </button>
          <button v-if="t.status === 'active' || t.status === 'waiting'" class="btn-sm" @click="handleQbAction('pause', t.hash)">⏸️ 暂停</button>
          <button v-if="t.status === 'paused'" class="btn-sm" @click="handleQbAction('resume', t.hash)">▶️ 继续</button>
          <button class="danger btn-sm" @click="handleQbAction('remove', t.hash)">🗑️ 移除</button>
        </div>
        <div v-else style="display: flex; gap: 6px;">
          <button v-if="t.status === 'active' || t.status === 'waiting'" class="btn-sm" @click="handleAriaAction('pause', t.gid)">⏸️ 暂停</button>
          <button v-if="t.status === 'paused'" class="btn-sm" @click="handleAriaAction('unpause', t.gid)">▶️ 继续</button>
          <button v-if="t.status === 'active' || t.status === 'waiting' || t.status === 'paused'" class="danger btn-sm" @click="handleAriaAction('remove', t.gid)">🗑️ 移除</button>
          <button v-else class="btn-sm" @click="handleAriaAction('remove_result', t.gid)">🧹 清除记录</button>
        </div>
      </div>
    </div>
  </div>
</template>

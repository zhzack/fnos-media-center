<script setup lang="ts">
import { onBeforeUnmount, ref, watch } from 'vue';
import { api } from '../api/client';
import type { AppTask } from '../types';
import { useToast } from '../composables/useToast';

const props = defineProps<{
  visible: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'running-count', cnt: number): void;
  (e: 'finished'): void;
}>();

const { showToast } = useToast();

const tasks = ref<AppTask[]>([]);
const runningCount = ref(0);
const expandedLogs = ref<Record<string, boolean>>({});
let pollTimer: number | null = null;
let prevRunning = 0;

async function refreshTasks() {
  try {
    const res = await api.getTasks();
    tasks.value = res.items || [];
    runningCount.value = res.running_count || 0;
    emit('running-count', runningCount.value);
    if (prevRunning > 0 && runningCount.value === 0) {
      emit('finished');
    }
    prevRunning = runningCount.value;
  } catch {}
}

function syncPolling() {
  if (pollTimer !== null) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  if (props.visible || runningCount.value > 0) {
    pollTimer = window.setInterval(refreshTasks, props.visible ? 1400 : 3000);
  }
}

watch(
  () => [props.visible, runningCount.value],
  () => {
    if (props.visible) refreshTasks();
    syncPolling();
  },
  { immediate: true }
);

async function handleCancel(t: AppTask) {
  try {
    await api.cancelTask(t.task_id);
    showToast(`已请求取消「${t.title}」`, 'info');
    await refreshTasks();
  } catch (err: any) {
    showToast('取消失败: ' + err.message, 'error');
  }
}

async function handleClear() {
  try {
    await api.clearFinishedTasks();
    await refreshTasks();
    showToast('已清理历史完成任务', 'ok');
  } catch (err: any) {
    showToast('清理失败: ' + err.message, 'error');
  }
}

function statusBadge(st: string): { text: string; color: string } {
  if (st === 'running') return { text: '⏳ 执行中', color: 'var(--info)' };
  if (st === 'done') return { text: '✅ 已完成', color: 'var(--success)' };
  if (st === 'cancelled') return { text: '⚪ 已取消', color: 'var(--fg-muted)' };
  return { text: '❌ 失败', color: 'var(--danger)' };
}

defineExpose({ refreshTasks });

onBeforeUnmount(() => {
  if (pollTimer !== null) clearInterval(pollTimer);
});
</script>

<template>
  <div v-if="visible" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box" style="max-width: 780px; width: 94vw; max-height: 86vh; display: flex; flex-direction: column; gap: 12px;">
      <div class="modal-header">
        <span>📋 后台任务与进度中心 ({{ runningCount }} 运行中)</span>
        <div style="display: flex; gap: 8px; align-items: center;">
          <button class="btn-sm" @click="refreshTasks">🔄 刷新</button>
          <button class="btn-sm" @click="handleClear">🧹 清空已完成</button>
          <button class="modal-close" @click="emit('close')">✕</button>
        </div>
      </div>

      <div style="display: flex; flex-direction: column; gap: 10px; overflow-y: auto; max-height: 68vh; padding-right: 4px;">
        <div v-if="!tasks.length" style="text-align: center; padding: 36px; color: var(--muted);">
          暂无后台任务记录。发起扫描、批量刮削、JAV 整理或跨盘文件转移时，可在此实时追踪进度与执行日志。
        </div>

        <div
          v-for="t in tasks"
          :key="t.task_id"
          class="row-card"
          style="flex-direction: column; align-items: stretch; gap: 8px;"
        >
          <div style="display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;">
            <div style="display: flex; align-items: center; gap: 8px;">
              <span class="tag" :style="{ color: statusBadge(t.status).color, borderColor: statusBadge(t.status).color }">
                {{ statusBadge(t.status).text }}
              </span>
              <strong style="color: var(--ui-text-bright);">{{ t.title }}</strong>
            </div>

            <div style="display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--muted);">
              <span v-if="t.total > 0">{{ t.processed }} / {{ t.total }} ({{ t.progress_pct }}%)</span>
              <button v-if="t.status === 'running'" class="danger btn-sm" @click="handleCancel(t)">⏹ 取消</button>
              <button class="btn-sm" @click="expandedLogs[t.task_id] = !expandedLogs[t.task_id]">
                {{ expandedLogs[t.task_id] ? '收起日志' : `日志 (${t.logs.length})` }}
              </button>
            </div>
          </div>

          <!-- Progress Bar -->
          <div style="height: 6px; border-radius: 99px; background: var(--bg-sunken); overflow: hidden;">
            <div
              style="height: 100%; transition: width 0.25s ease;"
              :style="{
                width: `${t.status === 'done' ? 100 : t.progress_pct}%`,
                background: t.status === 'error' ? 'var(--ui-err)' : (t.status === 'done' ? 'var(--ui-ok)' : 'var(--ui-accent)'),
              }"
            ></div>
          </div>

          <div style="font-size: 12px; color: var(--ui-text-soft); display: flex; justify-content: space-between; flex-wrap: wrap; gap: 6px;">
            <span>{{ t.error_msg || t.current_step }}</span>
            <span style="color: var(--muted); font-size: 11px;">
              {{ (t.finished_at || t.created_at).slice(0, 19).replace('T', ' ') }}
            </span>
          </div>

          <div v-if="t.status === 'done' && Object.keys(t.result || {}).length" style="font-size: 12px; color: var(--ui-ok-soft); background: rgba(52,211,153,0.08); padding: 6px 10px; border-radius: 6px;">
            结果摘要：
            <span v-if="t.result.added !== undefined">新增 {{ t.result.added }} · 更新 {{ t.result.updated }} · 清理 {{ t.result.pruned }} · 有效 {{ t.result.total_active }}</span>
            <span v-else-if="t.result.upserted !== undefined">共入库 {{ t.result.total_movies }} 部影视</span>
            <span v-else-if="t.result.scraped !== undefined">成功刮削 {{ t.result.scraped }} / {{ t.result.total }} 部{{ t.result.missed?.length ? ` · 未匹配 ${t.result.missed.length} 部` : '' }}</span>
            <span v-else-if="t.result.organized !== undefined">成功整理 {{ t.result.organized }} / {{ t.result.total }} 部{{ t.result.failed?.length ? ` · 跳过 ${t.result.failed.length} 部` : '' }}</span>
            <span v-else-if="t.result.transferred !== undefined">已传输 {{ t.result.transferred }} / {{ t.result.total }} 项 → {{ t.result.target_dir }}</span>
            <span v-else>{{ JSON.stringify(t.result) }}</span>
          </div>

          <pre
            v-if="expandedLogs[t.task_id] && t.logs.length"
            style="margin: 0; padding: 8px 10px; background: var(--ui-bg-deep); border: 1px solid var(--border); border-radius: 6px; font-size: 11px; color: var(--ui-muted); max-height: 180px; overflow-y: auto; white-space: pre-wrap;"
          >{{ t.logs.join('\n') }}</pre>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref } from 'vue';
import { api } from '../../api/client';
import { useToast } from '../../composables/useToast';

const props = defineProps<{
  quarantineBytes: number;
  backups: any[];
  recentPlans: any[];
}>();

const emit = defineEmits<{
  (e: 'refresh'): void;
}>();

const { showToast } = useToast();
const busy = ref('');
const quarantineData = ref<any | null>(null);

function fmtSize(bytes: number): string {
  const n = Number(bytes || 0);
  if (n >= 1073741824) return `${(n / 1073741824).toFixed(2)} GB`;
  if (n >= 1048576) return `${(n / 1048576).toFixed(1)} MB`;
  if (n >= 1024) return `${Math.round(n / 1024)} KB`;
  return `${n} B`;
}

async function runBackup() {
  busy.value = 'backup';
  try {
    const res = await api.libraryBackup();
    showToast(`WAL 热备份完成：${res.backup?.name}（${fmtSize(res.backup?.size)}）`, 'ok');
    emit('refresh');
  } catch (err: any) {
    showToast('备份失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
  }
}

async function runRollback(planId: string) {
  if (!window.confirm(`确定回滚计划 ${planId} 吗？\n已移动/隔离的文件将尽可能还原回原位置（不会覆盖已存在文件）。`)) {
    return;
  }
  busy.value = 'rollback';
  try {
    const res = await api.libraryRollback(planId);
    showToast(`回滚完成：还原 ${res.reverted} 项 · 跳过 ${res.skipped} · 失败 ${res.failed?.length || 0}`, 'ok');
    emit('refresh');
    if (quarantineData.value) await loadQuarantine();
  } catch (err: any) {
    showToast('回滚失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
  }
}

async function loadQuarantine() {
  busy.value = 'quarantine';
  try {
    quarantineData.value = await api.libraryQuarantineList();
  } catch (err: any) {
    showToast('读取隔离区失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
  }
}

async function restoreItem(item: any) {
  let targetPath = '';
  if (!item.original_path) {
    const input = window.prompt(`未记录「${item.name}」的原始路径，请输入要还原到的绝对路径：`);
    if (!input) return;
    targetPath = input.trim();
  }
  busy.value = 'restore';
  try {
    const res = await api.libraryQuarantineRestore(item.rel_path, targetPath);
    showToast(`已还原至：${res.restored}`, 'ok');
    await loadQuarantine();
    emit('refresh');
  } catch (err: any) {
    showToast('还原失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
  }
}

async function purgeOne(item: any) {
  if (!window.confirm(`确定永久删除隔离项「${item.name}」（${fmtSize(item.size)}）吗？此操作不可恢复。`)) return;
  busy.value = 'purge';
  try {
    const res = await api.libraryQuarantinePurge([item.rel_path], false);
    showToast(`已释放 ${fmtSize(res.freed_bytes)}`, 'ok');
    await loadQuarantine();
    emit('refresh');
  } catch (err: any) {
    showToast('清理失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
  }
}

async function purgeAll() {
  if (!window.confirm(`确定清空整个隔离区（当前 ${fmtSize(props.quarantineBytes)}）吗？此操作不可恢复。`)) return;
  busy.value = 'purge-all';
  try {
    const res = await api.libraryQuarantinePurge([], true);
    showToast(`隔离区已清空，释放 ${fmtSize(res.freed_bytes)}`, 'ok');
    await loadQuarantine();
    emit('refresh');
  } catch (err: any) {
    showToast('清空失败: ' + err.message, 'error');
  } finally {
    busy.value = '';
  }
}
</script>

<template>
  <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
      <div>
        <strong style="font-size: 13px; color: var(--ui-text-strong);">🛡️ 安全备份、计划回滚与隔离区</strong>
        <div class="meta">
          隔离区占用 <b>{{ fmtSize(props.quarantineBytes) }}</b> · 数据库热备份 <b>{{ props.backups.length }}</b> 份
          · 可回滚计划 <b>{{ props.recentPlans.length }}</b> 条
        </div>
      </div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap;">
        <button class="btn-sm" :disabled="!!busy" @click="runBackup">💾 一键 WAL 备份数据库</button>
        <button class="btn-sm" :disabled="!!busy" @click="loadQuarantine">📦 查看隔离区</button>
        <button v-if="props.quarantineBytes > 0" class="btn-sm" :disabled="!!busy" @click="purgeAll">🧹 清空隔离区</button>
      </div>
    </div>

    <details v-if="props.recentPlans.length">
      <summary class="meta">↩️ 最近整理计划（可一键回滚，共 {{ props.recentPlans.length }} 条）</summary>
      <div style="margin-top: 6px; display: flex; flex-direction: column; gap: 4px; font-size: 11px;">
        <div
          v-for="p in props.recentPlans"
          :key="p.plan_id"
          style="display: flex; justify-content: space-between; align-items: center; gap: 8px; padding: 4px 6px; border: 1px solid var(--border-subtle); border-radius: 6px;"
        >
          <span>
            <b>{{ p.plan_id }}</b>（{{ p.mode }}）· {{ p.created_at }}
            · 移动 {{ p.counts?.move || 0 }} / 改名 {{ p.counts?.rename || 0 }} / 隔离 {{ p.counts?.quarantine || 0 }}
          </span>
          <button class="btn-sm" :disabled="!!busy" @click="runRollback(p.plan_id)">↩️ 回滚</button>
        </div>
      </div>
    </details>

    <details v-if="props.backups.length">
      <summary class="meta">💾 数据库 WAL 备份记录（最近 {{ props.backups.length }} 份）</summary>
      <div style="margin-top: 6px; font-size: 11px; display: flex; flex-direction: column; gap: 3px;">
        <div v-for="b in props.backups" :key="b.name" class="meta">
          · {{ b.name }}（{{ fmtSize(b.size) }}）
        </div>
      </div>
    </details>

    <div v-if="quarantineData" style="display: flex; flex-direction: column; gap: 6px;">
      <div class="meta">
        隔离区清单：共 <b>{{ quarantineData.count }}</b> 项（{{ fmtSize(quarantineData.total_bytes) }}）
      </div>
      <div
        v-if="quarantineData.items?.length"
        style="max-height: 260px; overflow: auto; border: 1px solid var(--border-subtle); border-radius: 8px;"
      >
        <table style="width: 100%; border-collapse: collapse; font-size: 11px;">
          <tbody>
            <tr
              v-for="item in quarantineData.items"
              :key="item.rel_path"
              style="border-bottom: 1px solid var(--border-subtle);"
            >
              <td style="padding: 5px 8px; color: var(--fg-default);">
                {{ item.is_dir ? '📁' : '📄' }} {{ item.name }}
                <div v-if="item.original_path" class="meta">原路径：{{ item.original_path }}</div>
              </td>
              <td style="padding: 5px 8px; white-space: nowrap; color: var(--fg-muted);">{{ fmtSize(item.size) }}</td>
              <td style="padding: 5px 8px; text-align: right; white-space: nowrap;">
                <button class="btn-sm" :disabled="!!busy" @click="restoreItem(item)">♻️ 还原</button>
                <button class="btn-sm" style="margin-left: 4px;" :disabled="!!busy" @click="purgeOne(item)">🗑️</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-else class="meta">✅ 隔离区为空。</div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from 'vue';
import { api } from '../../api/client';
import { useToast } from '../../composables/useToast';

const props = defineProps<{
  paths: any[];
  activeTask: any | null;
  history: any[];
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'refresh'): void;
  (e: 'sync-movies'): void;
}>();

const { showToast } = useToast();

const busy = ref(false);
const cronMode = ref<'all' | 'movie' | 'jav'>('all');
const junkReport = ref<any | null>(null);
const inspectingTask = ref<any | null>(null);

const visiblePaths = computed(() =>
  (props.paths || []).filter((p) => !props.hideJav || !p.is_jav)
);

function detectPathCat(p: any): 'jav' | 'movie' {
  if (props.hideJav) return 'movie';
  if (p?.is_jav) return 'jav';
  const name = String(p?.name || '').toLowerCase();
  const path = String(p?.path || '').toLowerCase();
  return name.includes('🔞') || name.includes('jav') || path.includes('jav') ? 'jav' : 'movie';
}

async function handleRefreshFeiniu() {
  try {
    const res = await api.hubRefreshFeiniu();
    showToast(res.message || '已下发飞牛影视媒体库刷新指令', 'ok');
  } catch (err: any) {
    showToast('刷新失败: ' + err.message, 'error');
  }
}

async function handleOrganize(dir: string, cat: 'movie' | 'jav', action: string, dryRun = false) {
  busy.value = true;
  try {
    const res = await api.hubOrganizeScrape(dir, cat, action, dryRun);
    if (!res.success) throw new Error(res.error || '启动失败');
    showToast(res.message || '后台整理刮削任务已启动', 'ok');
    emit('refresh');
  } catch (err: any) {
    showToast('启动失败: ' + err.message, 'error');
  } finally {
    busy.value = false;
  }
}

async function handleCronOrganize() {
  const mode = props.hideJav && cronMode.value === 'jav' ? 'movie' : cronMode.value;
  busy.value = true;
  try {
    const res = await api.hubCronOrganize(mode);
    if (!res.success) throw new Error(res.error || '启动失败');
    showToast(res.message || '多库计划整理与刮削任务已启动', 'ok');
    emit('refresh');
  } catch (err: any) {
    showToast('计划任务启动失败: ' + err.message, 'error');
  } finally {
    busy.value = false;
  }
}

async function handleCleanJunk(dir: string, dryRun: boolean) {
  if (!dryRun && !confirm(`确认清理目录「${dir}」中的 macOS ._* 隐藏缓存、.torrent/.url 垃圾及空文件夹？`)) {
    return;
  }
  busy.value = true;
  try {
    const res = await api.hubCleanJunk(dir, dryRun);
    if (!res.success) throw new Error(res.error || '扫描失败');
    junkReport.value = res;
    if (dryRun) {
      showToast(`预演检测到 ${res.junk_count} 个垃圾文件、${res.empty_dirs} 个空目录（共 ${res.freed_str}）`, 'info');
    } else {
      showToast(`已清理 ${res.junk_count} 个垃圾文件、${res.empty_dirs} 个空目录，释放 ${res.freed_str}`, 'ok');
    }
  } catch (err: any) {
    showToast('垃圾清理失败: ' + err.message, 'error');
  } finally {
    busy.value = false;
  }
}

async function openTaskLogs(taskId: string) {
  try {
    const res = await api.hubOrganizeTaskLogs(taskId);
    if (!res.success || !res.task) throw new Error(res.error || '未找到日志');
    inspectingTask.value = res.task;
  } catch (err: any) {
    showToast('读取日志失败: ' + err.message, 'error');
  }
}
</script>

<template>
  <div style="display: flex; flex-direction: column; gap: 12px;">
    <!-- Global Controls -->
    <div class="row-card" style="justify-content: space-between; flex-wrap: wrap; gap: 10px;">
      <div>
        <strong style="color: var(--ui-text-bright); font-size: 14px;">🎬 飞牛影视联动 · 自动整理刮削 · 深度清理</strong>
        <div class="meta">支持目录结构重命名规范、TMDB/豆瓣{{ hideJav ? '' : ' / DMM' }} 海报 NFO 刮削、飞牛 `trim-media` 元数据刷新与垃圾清理</div>
      </div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center;">
        <select v-model="cronMode" title="计划任务处理范围">
          <option value="all">{{ hideJav ? '⚡ 全部电影库' : '⚡ 全库联动 (电影 + JAV)' }}</option>
          <option value="movie">🎬 仅常规电影库</option>
          <option v-if="!hideJav" value="jav">🔞 仅番号库</option>
        </select>
        <button class="primary btn-sm" :disabled="busy" @click="handleCronOrganize">🚀 执行全库计划流</button>
        <button class="btn-sm" @click="handleRefreshFeiniu">🔄 刷新飞牛影视</button>
        <button class="btn-sm" @click="emit('sync-movies')">🍿 同步到影视墙</button>
      </div>
    </div>

    <!-- Active Streaming Task Card -->
    <div
      v-if="activeTask && (!hideJav || activeTask.category !== 'jav')"
      class="row-card"
      style="flex-direction: column; align-items: stretch; gap: 8px; border-color: var(--brand); background: var(--brand-surface);"
    >
      <div style="display: flex; justify-content: space-between; align-items: center; gap: 8px;">
        <strong style="color: var(--fg-default);">
          ⏳ {{ activeTask.category_desc }} · {{ activeTask.action_desc }}
        </strong>
        <span class="tag art">{{ activeTask.progress }}% · 已运行 {{ activeTask.duration_sec || 0 }}s</span>
      </div>
      <div class="meta">{{ activeTask.step }} · 📁 {{ activeTask.target_dir }}</div>
      <div style="height: 8px; border-radius: 999px; background: var(--bg-sunken); overflow: hidden;">
        <div style="height: 100%; background: var(--brand);" :style="{ width: `${activeTask.progress || 5}%` }"></div>
      </div>
      <pre style="margin: 0; max-height: 160px; overflow-y: auto; padding: 8px; border-radius: 6px; background: var(--bg-sunken); border: 1px solid var(--border-subtle); font-size: 11px; color: var(--fg-default); white-space: pre-wrap;">{{ (activeTask.logs || []).join('\n') }}</pre>
    </div>

    <!-- Junk Clean Preview / Result Card -->
    <div v-if="junkReport" class="row-card" style="flex-direction: column; align-items: stretch; gap: 8px;">
      <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
        <strong style="color: var(--ui-text-strong);">
          🧹 {{ junkReport.dry_run ? '垃圾文件预演扫描结果' : '垃圾文件清理完成' }}：{{ junkReport.target_dir }}
        </strong>
        <div style="display: flex; gap: 6px;">
          <button
            v-if="junkReport.dry_run && (junkReport.junk_count > 0 || junkReport.empty_dirs > 0)"
            class="danger btn-sm"
            :disabled="busy"
            @click="handleCleanJunk(junkReport.target_dir, false)"
          >
            确认彻底清理 ({{ junkReport.freed_str }})
          </button>
          <button class="btn-sm" @click="junkReport = null">收起</button>
        </div>
      </div>
      <div class="meta">
        匹配苹果 `._*` / `.DS_Store` / `.torrent` / `.url` 等垃圾文件 <b>{{ junkReport.junk_count }}</b> 个，空目录 <b>{{ junkReport.empty_dirs }}</b> 个，可/已释放 <b>{{ junkReport.freed_str }}</b>
      </div>
      <pre v-if="junkReport.sample_files?.length" style="margin: 0; max-height: 120px; overflow-y: auto; padding: 8px; border-radius: 6px; background: var(--surface2); font-size: 11px;">{{ junkReport.sample_files.join('\n') }}</pre>
    </div>

    <!-- Feiniu Libraries & Storage Directories -->
    <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 8px;">
      <strong style="font-size: 13px; color: var(--ui-text-strong);">📁 飞牛影视库与挂载盘目录 ({{ visiblePaths.length }})</strong>
      <div v-for="p in visiblePaths" :key="p.path" class="row-card" style="background: var(--surface2); justify-content: space-between; flex-wrap: wrap; gap: 8px;">
        <div>
          <div style="font-weight: 600; font-size: 13px; color: var(--ui-text-bright);">
            {{ p.name }}
            <span class="tag" style="margin-left: 6px;">{{ detectPathCat(p) === 'jav' ? '🔞 番号' : '🎬 电影' }}</span>
          </div>
          <div class="meta">{{ p.path }}</div>
        </div>
        <div style="display: flex; gap: 6px; flex-wrap: wrap;">
          <button class="primary btn-sm" :disabled="busy" @click="handleOrganize(p.path, detectPathCat(p), 'all', false)">🚀 整理并刮削</button>
          <button class="btn-sm" :disabled="busy" @click="handleOrganize(p.path, detectPathCat(p), 'organize', false)">📁 仅整理</button>
          <button class="btn-sm" :disabled="busy" @click="handleOrganize(p.path, detectPathCat(p), 'organize', true)">👁️ 预演</button>
          <button class="btn-sm" :disabled="busy" @click="handleOrganize(p.path, detectPathCat(p), 'scrape', false)">🎨 仅刮削</button>
          <button class="btn-sm" :disabled="busy" @click="handleCleanJunk(p.path, true)">🧹 扫垃圾</button>
        </div>
      </div>
    </div>

    <!-- Recent Organize History -->
    <div v-if="history.length" class="row-card" style="flex-direction: column; align-items: stretch; gap: 8px;">
      <strong style="font-size: 13px; color: var(--ui-text-strong);">📜 近期整理刮削任务</strong>
      <div v-for="ot in history.slice(0, 12)" :key="ot.task_id" class="row-card" style="background: var(--surface2); justify-content: space-between; flex-wrap: wrap; gap: 8px;">
        <div>
          <strong style="font-size: 13px;">{{ ot.category_desc }} · {{ ot.action_desc }}</strong>
          <span class="tag" style="margin-left: 6px;">{{ ot.status === 'completed' ? '✅ 完成' : (ot.status === 'failed' ? '❌ 失败' : '⏳ 运行中') }}</span>
          <div class="meta">📁 {{ ot.target_dir }} · {{ ot.start_time }} · 耗时 {{ ot.duration_sec || 0 }}s</div>
        </div>
        <button class="btn-sm" @click="openTaskLogs(ot.task_id)">📜 查看日志</button>
      </div>
    </div>

    <!-- Task Log Modal -->
    <div v-if="inspectingTask" class="modal-backdrop" @click.self="inspectingTask = null">
      <div class="modal-box" style="max-width: 780px; width: 92vw;">
        <div class="modal-header">
          <span>📜 任务执行日志 · {{ inspectingTask.category_desc }}</span>
          <button class="modal-close" @click="inspectingTask = null">✕</button>
        </div>
        <div class="meta" style="margin-bottom: 8px;">
          任务 ID：{{ inspectingTask.task_id }} · 目录：{{ inspectingTask.target_dir }} · 耗时 {{ inspectingTask.duration_sec || 0 }}s
        </div>
        <pre style="max-height: 55vh; overflow-y: auto; padding: 10px; border-radius: 8px; background: var(--bg-sunken); border: 1px solid var(--border-subtle); font-size: 12px; color: var(--fg-default); white-space: pre-wrap;">{{ (inspectingTask.logs || []).join('\n') || '暂无日志' }}</pre>
      </div>
    </div>
  </div>
</template>

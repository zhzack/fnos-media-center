<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue';
import { api } from '../api/client';
import { useToast } from '../composables/useToast';

const emit = defineEmits<{
  (e: 'refresh-movies'): void;
}>();

const { showToast } = useToast();

const query = ref('');
const searchType = ref('auto');
const preferChinese = ref(true);
const searching = ref(false);
const results = ref<any[]>([]);

const paths = ref<any[]>([]);
const selectedDir = ref('');
const tasks = ref<any[]>([]);
const orgTasks = ref<any[]>([]);
const scraping = ref(false);

let pollTimer: number | null = null;

async function loadInit() {
  try {
    const [pRes, tRes, oRes] = await Promise.all([
      api.hubPaths(),
      api.hubTasks(),
      api.hubOrganizeTasks(),
    ]);
    paths.value = pRes.paths || pRes || [];
    if (!selectedDir.value && Array.isArray(paths.value) && paths.value.length) {
      selectedDir.value = paths.value[0].path || paths.value[0];
    }
    tasks.value = tRes.tasks || [];
    orgTasks.value = oRes.tasks || [];
  } catch {}
}

async function refreshTasks() {
  try {
    const [tRes, oRes] = await Promise.all([api.hubTasks(), api.hubOrganizeTasks()]);
    tasks.value = tRes.tasks || [];
    orgTasks.value = oRes.tasks || [];
  } catch {}
}

onMounted(() => {
  loadInit();
  pollTimer = window.setInterval(refreshTasks, 4000);
});
onUnmounted(() => {
  if (pollTimer !== null) clearInterval(pollTimer);
});

async function handleSearch() {
  if (!query.value.trim()) return;
  searching.value = true;
  results.value = [];
  try {
    const res = await api.hubSearch({
      query: query.value.trim(),
      type: searchType.value,
      chinese: preferChinese.value,
    });
    if (!res.success) throw new Error(res.error || '检索失败');
    results.value = res.results || [];
    showToast(`找到 ${results.value.length} 条资源`, results.value.length ? 'ok' : 'info');
  } catch (err: any) {
    showToast('检索失败: ' + err.message, 'error');
  } finally {
    searching.value = false;
  }
}

async function handleDownload(item: any) {
  try {
    const res = await api.hubDownload({
      magnet: item.magnet,
      title: item.title,
      dir: selectedDir.value,
    });
    if (!res.success) throw new Error(res.error || '添加失败');
    showToast(`已推送至 Aria2 下载：${item.title}`, 'ok');
    await refreshTasks();
  } catch (err: any) {
    showToast('推送下载失败: ' + err.message, 'error');
  }
}

async function handleTaskAction(action: string, gid: string) {
  try {
    await api.hubTaskAction(action, gid);
    await refreshTasks();
  } catch (err: any) {
    showToast('操作失败: ' + err.message, 'error');
  }
}

async function handleOrganizeScrape() {
  if (!selectedDir.value) return showToast('请先选择目标目录', 'warn');
  scraping.value = true;
  try {
    const res = await api.hubOrganizeScrape(selectedDir.value, 'movie', 'all');
    if (!res.success) throw new Error(res.error || '启动失败');
    showToast('已触发目录整理与海报刮削，完成后可刷新影视墙', 'ok');
    await refreshTasks();
  } catch (err: any) {
    showToast('触发刮削失败: ' + err.message, 'error');
  } finally {
    scraping.value = false;
  }
}

async function handleSyncToMovieWall() {
  try {
    await api.rescanMovies();
    showToast('影视墙已同步最新刮削资料！', 'ok');
    emit('refresh-movies');
  } catch (err: any) {
    showToast('同步失败: ' + err.message, 'error');
  }
}
</script>

<template>
  <div class="pane">
    <!-- Search Bar -->
    <div class="toolbar">
      <input
        v-model="query"
        type="text"
        placeholder="输入电影名 / 剧集 / 番号（如 Oppenheimer、SSIS-001）..."
        style="min-width: 300px; flex: 1;"
        @keyup.enter="handleSearch"
      />
      <select v-model="searchType">
        <option value="auto">智能识别</option>
        <option value="movie">电影 / 剧集</option>
        <option value="jav">番号磁力</option>
      </select>
      <label class="chk-lbl">
        <input v-model="preferChinese" type="checkbox" />
        <span>中字优先</span>
      </label>
      <button class="primary" :disabled="searching" @click="handleSearch">
        {{ searching ? '⏳ 检索中...' : '🔍 立即搜片' }}
      </button>
    </div>

    <!-- Download Target & Scrape Actions -->
    <div class="toolbar" style="background: var(--surface); padding: 10px 14px; border-radius: 10px; border: 1px solid var(--border);">
      <span class="meta">下载 / 刮削目标目录：</span>
      <select v-model="selectedDir" style="flex: 1; min-width: 240px;">
        <option v-for="p in paths" :key="p.path || p" :value="p.path || p">
          {{ p.name ? `${p.name} (${p.path})` : p }}
        </option>
      </select>
      <button :disabled="scraping" @click="handleOrganizeScrape">✨ 一键整理与刮削海报</button>
      <button class="primary" @click="handleSyncToMovieWall">🍿 同步到影视墙</button>
    </div>

    <!-- Search Results -->
    <div v-if="results.length" style="display: flex; flex-direction: column; gap: 8px;">
      <strong style="font-size: 14px;">🧲 检索结果 ({{ results.length }})</strong>
      <div v-for="(item, idx) in results" :key="idx" class="row-card">
        <div style="flex: 1; overflow: hidden;">
          <div style="font-weight: 600; font-size: 13px; color: var(--ui-text-strong);">{{ item.title }}</div>
          <div style="display: flex; gap: 6px; flex-wrap: wrap; margin-top: 4px; align-items: center;">
            <span class="tag art">{{ item.resolution || 'HD' }}</span>
            <span class="tag">{{ item.size }}</span>
            <span class="tag">做种 {{ item.seeders }}</span>
            <span class="tag">{{ item.source }}</span>
            <span v-for="t in (item.tags || [])" :key="t" class="tag live">{{ t }}</span>
          </div>
        </div>
        <button class="primary btn-sm" @click="handleDownload(item)">⬇️ 下载到 NAS</button>
      </div>
    </div>

    <!-- Aria2 Active Tasks -->
    <div style="display: flex; flex-direction: column; gap: 8px;">
      <div style="display: flex; justify-content: space-between; align-items: center;">
        <strong style="font-size: 14px;">📥 Aria2 下载任务 ({{ tasks.length }})</strong>
        <button class="btn-sm" @click="refreshTasks">刷新状态</button>
      </div>
      <div v-if="!tasks.length" class="sentinel">暂无进行中或近期 Aria2 下载任务</div>
      <div v-for="t in tasks" :key="t.gid" class="row-card">
        <div style="flex: 1; overflow: hidden;">
          <div style="font-weight: 600; font-size: 13px; color: var(--ui-text-strong); white-space: nowrap; overflow: hidden; text-overflow: ellipsis;">
            {{ t.title || t.gid }}
          </div>
          <div class="meta" style="margin-top: 3px;">
            状态: {{ t.status }} · 进度: {{ t.progress }}% · 速度: {{ t.speed }} · 大小: {{ t.completed }} / {{ t.total }}
          </div>
        </div>
        <div style="display: flex; gap: 6px;">
          <button v-if="t.status === 'active'" class="btn-sm" @click="handleTaskAction('pause', t.gid)">暂停</button>
          <button v-if="t.status === 'paused'" class="btn-sm" @click="handleTaskAction('unpause', t.gid)">继续</button>
          <button class="danger btn-sm" @click="handleTaskAction('remove', t.gid)">移除</button>
        </div>
      </div>
    </div>

    <!-- Scrape Tasks -->
    <div v-if="orgTasks.length" style="display: flex; flex-direction: column; gap: 8px;">
      <strong style="font-size: 14px;">🗂️ 近期整理与刮削任务</strong>
      <div v-for="ot in orgTasks" :key="ot.id" class="row-card">
        <div>
          <strong style="font-size: 13px;">{{ ot.dir }}</strong>
          <div class="meta">状态: {{ ot.status }} · {{ ot.message || '' }}</div>
        </div>
      </div>
    </div>
  </div>
</template>

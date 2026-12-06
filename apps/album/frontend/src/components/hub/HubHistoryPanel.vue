<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { api } from '../../api/client';
import { useToast } from '../../composables/useToast';

const props = defineProps<{
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'search-query', q: string): void;
}>();

const { showToast } = useToast();

const loading = ref(false);
const movieHistory = ref<any[]>([]);
const javHistory = ref<any[]>([]);
const filterText = ref('');

async function loadHistory() {
  loading.value = true;
  try {
    const res = await api.hubHistory();
    movieHistory.value = res.movies || [];
    javHistory.value = props.hideJav ? [] : (res.javs || []);
  } catch (err: any) {
    showToast('加载历史台账失败: ' + err.message, 'error');
  } finally {
    loading.value = false;
  }
}

async function copyAllMagnets() {
  try {
    const res = await api.hubHistoryMagnets();
    const list = res.current_magnets?.length ? res.current_magnets : (res.all_magnets || []);
    if (!list.length) return showToast('历史磁链库为空', 'info');
    await navigator.clipboard.writeText(list.join('\n'));
    showToast(`已复制 ${list.length} 条历史磁力链接`, 'ok');
  } catch (err: any) {
    showToast('读取历史磁链失败: ' + err.message, 'error');
  }
}

async function copyMagnet(mag: string) {
  if (!mag) return;
  try {
    await navigator.clipboard.writeText(mag);
    showToast('已复制磁力链接', 'ok');
  } catch {
    showToast('复制失败', 'warn');
  }
}

function matchFilter(obj: Record<string, any>): boolean {
  const kw = filterText.value.trim().toLowerCase();
  if (!kw) return true;
  return Object.values(obj).some((v) => String(v || '').toLowerCase().includes(kw));
}

onMounted(loadHistory);
</script>

<template>
  <div style="display: flex; flex-direction: column; gap: 12px;">
    <div class="row-card" style="justify-content: space-between; flex-wrap: wrap; gap: 8px;">
      <div style="display: flex; align-items: center; gap: 10px; flex: 1; min-width: 240px;">
        <strong style="color: var(--ui-text-bright);">📜 搜索与下载历史台账</strong>
        <input v-model="filterText" type="text" placeholder="按片名 / 番号 / 日期过滤..." style="max-width: 240px;" />
      </div>
      <div style="display: flex; gap: 6px; flex-wrap: wrap;">
        <button v-if="!hideJav" class="btn-sm" @click="copyAllMagnets">📋 导出/复制历史磁链</button>
        <button class="btn-sm" :disabled="loading" @click="loadHistory">🔄 刷新</button>
      </div>
    </div>

    <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 8px;">
      <strong style="font-size: 13px; color: var(--ui-text-strong);">🎬 电影历史记录 ({{ movieHistory.filter(matchFilter).length }})</strong>
      <div v-if="!movieHistory.filter(matchFilter).length" class="meta">暂无电影检索下载台账</div>
      <div
        v-for="(m, idx) in movieHistory.filter(matchFilter)"
        :key="'mh-' + idx"
        class="row-card"
        style="background: var(--surface2); justify-content: space-between; gap: 8px;"
      >
        <div style="flex: 1; overflow: hidden;">
          <div style="font-weight: 600; font-size: 13px; color: var(--ui-text-bright);">{{ m['电影标题'] || m['标题'] || '未命名' }}</div>
          <div class="meta">{{ m['检索时间'] }} · {{ m['分辨率'] }} · {{ m['体积'] }} · 做种 {{ m['做种数'] }} · {{ m['来源'] }}</div>
        </div>
        <div style="display: flex; gap: 6px; flex-shrink: 0;">
          <button class="btn-sm" @click="emit('search-query', m['电影标题'] || m['标题'] || '')">🔍 再搜</button>
          <button class="btn-sm" @click="copyMagnet(m['磁力链接'])">📋 复制</button>
        </div>
      </div>
    </div>

    <div v-if="!hideJav" class="row-card" style="flex-direction: column; align-items: stretch; gap: 8px;">
      <strong style="font-size: 13px; color: var(--ui-text-strong);">🔞 番号历史记录 ({{ javHistory.filter(matchFilter).length }})</strong>
      <div v-if="!javHistory.filter(matchFilter).length" class="meta">暂无番号检索下载台账</div>
      <div
        v-for="(j, idx) in javHistory.filter(matchFilter)"
        :key="'jh-' + idx"
        class="row-card"
        style="background: var(--surface2); justify-content: space-between; gap: 8px;"
      >
        <div style="flex: 1; overflow: hidden;">
          <div style="font-weight: 600; font-size: 13px; color: var(--ui-text-bright);">[{{ j['番号'] }}] {{ j['标题'] }}</div>
          <div class="meta">{{ j['检索时间'] }} · {{ j['大小'] }} · 做种 {{ j['做种数'] }} · {{ j['标签'] }}</div>
        </div>
        <div style="display: flex; gap: 6px; flex-shrink: 0;">
          <button class="btn-sm" @click="emit('search-query', j['番号'] || '')">🔍 再搜</button>
          <button class="btn-sm" @click="copyMagnet(j['磁力链接'])">📋 复制</button>
        </div>
      </div>
    </div>
  </div>
</template>

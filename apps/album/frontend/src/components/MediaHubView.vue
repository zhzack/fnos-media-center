<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { api } from '../api/client';
import { useSettings } from '../composables/useSettings';
import { useToast } from '../composables/useToast';
import HubCodeSnifferPanel from './hub/HubCodeSnifferPanel.vue';
import HubCompareVideosPanel from './hub/HubCompareVideosPanel.vue';
import HubConfigPanel from './hub/HubConfigPanel.vue';
import HubDownloadTasksPanel from './hub/HubDownloadTasksPanel.vue';
import HubHistoryPanel from './hub/HubHistoryPanel.vue';
import HubOrganizePanel from './hub/HubOrganizePanel.vue';
import HubSearchPanel from './hub/HubSearchPanel.vue';

const emit = defineEmits<{
  (e: 'refresh-movies'): void;
}>();

const { showToast } = useToast();
const { appSettings } = useSettings();

const subTab = ref<'search' | 'tasks' | 'sniffer' | 'organize' | 'compare' | 'history' | 'settings'>('search');

const paths = ref<any[]>([]);
const selectedDir = ref(localStorage.getItem('media_hub_selected_dir') || '');
const globalSpeed = ref('0 B/s');
const activeTasks = ref<any[]>([]);
const waitingTasks = ref<any[]>([]);
const stoppedTasks = ref<any[]>([]);
const orgActiveTask = ref<any | null>(null);
const orgHistory = ref<any[]>([]);

const externalQuery = ref('');
const externalTrigger = ref(0);
let pollTimer: number | null = null;

const visiblePaths = computed(() =>
  (paths.value || []).filter((p) => !appSettings.value.hide_jav || !p.is_jav)
);

watch(selectedDir, (val) => {
  try {
    if (val) localStorage.setItem('media_hub_selected_dir', val);
  } catch {}
});

watch(
  () => appSettings.value.hide_jav,
  (hidden) => {
    if (hidden && subTab.value === 'sniffer') subTab.value = 'search';
    void loadInit();
  }
);

async function loadInit() {
  try {
    const [pRes, tRes, oRes] = await Promise.all([
      api.hubPaths(),
      api.hubTasks(),
      api.hubOrganizeTasks(),
    ]);
    paths.value = pRes.paths || [];
    const list = visiblePaths.value;
    if ((!selectedDir.value || !list.some((p) => p.path === selectedDir.value)) && list.length) {
      selectedDir.value = list[0].path || '';
    }
    applyAria2State(tRes);
    applyOrganizeState(oRes);
  } catch {}
}

function applyAria2State(tRes: any) {
  if (!tRes) return;
  globalSpeed.value = tRes.global_speed || '0 B/s';
  activeTasks.value = tRes.active || [];
  waitingTasks.value = tRes.waiting || [];
  stoppedTasks.value = tRes.stopped || [];
}

function applyOrganizeState(oRes: any) {
  if (!oRes) return;
  orgActiveTask.value = oRes.active_task || null;
  orgHistory.value = oRes.history || [];
}

async function refreshTasks() {
  try {
    const [tRes, oRes] = await Promise.all([api.hubTasks(), api.hubOrganizeTasks()]);
    applyAria2State(tRes);
    applyOrganizeState(oRes);
  } catch {}
}

function jumpSearch(q: string) {
  externalQuery.value = q;
  externalTrigger.value += 1;
  subTab.value = 'search';
}

async function handleSyncToMovieWall() {
  try {
    await api.rescanMovies();
    showToast('影视墙已同步最新刮削资料', 'ok');
    emit('refresh-movies');
  } catch (err: any) {
    showToast('同步失败: ' + err.message, 'error');
  }
}

onMounted(() => {
  void loadInit();
  pollTimer = window.setInterval(refreshTasks, 3000);
});

onUnmounted(() => {
  if (pollTimer !== null) clearInterval(pollTimer);
});
</script>

<template>
  <div class="pane">
    <!-- Hub Sub-Navigation -->
    <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px; border-bottom: 1px solid var(--border); padding-bottom: 10px;">
      <div style="display: flex; gap: 6px; flex-wrap: wrap;">
        <button class="btn-sm" :class="{ active: subTab === 'search' }" @click="subTab = 'search'">
          🔍 万能搜片
        </button>
        <button class="btn-sm" :class="{ active: subTab === 'tasks' }" @click="subTab = 'tasks'">
          ⬇️ 下载任务
          <span v-if="activeTasks.length" class="nav-badge">{{ activeTasks.length }}</span>
        </button>
        <button v-if="!appSettings.hide_jav" class="btn-sm" :class="{ active: subTab === 'sniffer' }" @click="subTab = 'sniffer'">
          ✂️ 番号嗅探
        </button>
        <button class="btn-sm" :class="{ active: subTab === 'organize' }" @click="subTab = 'organize'">
          🎬 整理刮削与清理
          <span v-if="orgActiveTask" class="nav-badge pulse">1</span>
        </button>
        <button class="btn-sm" :class="{ active: subTab === 'compare' }" @click="subTab = 'compare'">
          🆚 多盘查重
        </button>
        <button class="btn-sm" :class="{ active: subTab === 'history' }" @click="subTab = 'history'">
          📜 历史台账
        </button>
        <button class="btn-sm" :class="{ active: subTab === 'settings' }" @click="subTab = 'settings'">
          ⚙️ 站点与配置
        </button>
      </div>

      <span class="tag art" title="Aria2 实时下行速度">⚡ {{ globalSpeed }}</span>
    </div>

    <HubSearchPanel
      v-show="subTab === 'search'"
      v-model:selected-dir="selectedDir"
      :paths="visiblePaths"
      :hide-jav="appSettings.hide_jav"
      :external-query="externalQuery"
      :external-trigger="externalTrigger"
      @refresh-tasks="refreshTasks"
      @sync-movies="handleSyncToMovieWall"
    />

    <HubDownloadTasksPanel
      v-if="subTab === 'tasks'"
      :global-speed="globalSpeed"
      :active="activeTasks"
      :waiting="waitingTasks"
      :stopped="stoppedTasks"
      @refresh="refreshTasks"
    />

    <HubCodeSnifferPanel
      v-if="!appSettings.hide_jav && subTab === 'sniffer'"
      @search-codes="jumpSearch"
    />

    <HubOrganizePanel
      v-if="subTab === 'organize'"
      :paths="visiblePaths"
      :active-task="orgActiveTask"
      :history="orgHistory"
      :hide-jav="appSettings.hide_jav"
      @refresh="refreshTasks"
      @sync-movies="handleSyncToMovieWall"
    />

    <HubCompareVideosPanel
      v-if="subTab === 'compare'"
      :paths="visiblePaths"
      :hide-jav="appSettings.hide_jav"
    />

    <HubHistoryPanel
      v-if="subTab === 'history'"
      :hide-jav="appSettings.hide_jav"
      @search-query="jumpSearch"
    />

    <HubConfigPanel
      v-if="subTab === 'settings'"
      :hide-jav="appSettings.hide_jav"
    />
  </div>
</template>

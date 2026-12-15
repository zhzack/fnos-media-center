<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute } from 'vue-router';
import { api } from '../api/client';
import { useSettings } from '../composables/useSettings';
import { useToast } from '../composables/useToast';
import DataToolbar from '../design/patterns/DataToolbar.vue';
import PageHeader from '../design/patterns/PageHeader.vue';
import HubBangumiPanel from './hub/HubBangumiPanel.vue';
import HubCodeSnifferPanel from './hub/HubCodeSnifferPanel.vue';
import HubCompareVideosPanel from './hub/HubCompareVideosPanel.vue';
import HubConfigPanel from './hub/HubConfigPanel.vue';
import HubDownloadTasksPanel from './hub/HubDownloadTasksPanel.vue';
import HubHistoryPanel from './hub/HubHistoryPanel.vue';
import HubLibraryPanel from './hub/HubLibraryPanel.vue';
import HubOrganizePanel from './hub/HubOrganizePanel.vue';
import HubSearchPanel from './hub/HubSearchPanel.vue';

const emit = defineEmits<{
  (e: 'refresh-movies'): void;
}>();

const route = useRoute();
const { showToast } = useToast();
const { appSettings } = useSettings();

type HubSubTab = 'search' | 'bangumi' | 'tasks' | 'sniffer' | 'organize' | 'library' | 'compare' | 'history' | 'settings';
const VALID_HUB_TABS: HubSubTab[] = ['search', 'bangumi', 'tasks', 'sniffer', 'organize', 'library', 'compare', 'history', 'settings'];
const HUB_SUBTAB_KEY = 'spatial_album_hub_subtab';

function readInitialHubSubTab(): HubSubTab {
  const hash = window.location.hash || '';
  const qIdx = hash.indexOf('?');
  if (hash.startsWith('#/hub') && qIdx >= 0) {
    const t = new URLSearchParams(hash.slice(qIdx + 1)).get('tab') as HubSubTab | null;
    if (t && VALID_HUB_TABS.includes(t)) return t;
  }
  try {
    const saved = sessionStorage.getItem(HUB_SUBTAB_KEY) as HubSubTab | null;
    if (saved && VALID_HUB_TABS.includes(saved)) return saved;
  } catch {}
  return 'search';
}

const subTab = ref<HubSubTab>(readInitialHubSubTab());
const toolsMenuOpen = ref(false);
const TOOL_TABS: { id: HubSubTab; label: string; hideWhenJav?: boolean }[] = [
  { id: 'sniffer', label: '✂️ 番号嗅探', hideWhenJav: true },
  { id: 'organize', label: '🎬 整理刮削与清理' },
  { id: 'library', label: '📚 目录整理' },
  { id: 'compare', label: '🆚 多盘查重' },
  { id: 'history', label: '📜 历史台账' },
  { id: 'settings', label: '⚙️ 站点与配置' },
];
const visibleToolTabs = computed(() =>
  TOOL_TABS.filter((t) => !t.hideWhenJav || !appSettings.value.hide_jav),
);
const activeToolLabel = computed(
  () => visibleToolTabs.value.find((t) => t.id === subTab.value)?.label || '',
);

function consumeHashQuerySearch() {
  const hash = window.location.hash || '';
  if (!hash.startsWith('#/hub')) return;
  const qIdx = hash.indexOf('?');
  if (qIdx < 0) return;
  const q = (new URLSearchParams(hash.slice(qIdx + 1)).get('q') || '').trim();
  if (q) jumpSearch(q);
}

function syncHubHash() {
  try {
    sessionStorage.setItem(HUB_SUBTAB_KEY, subTab.value);
  } catch {}
  const cur = window.location.hash || '';
  if (cur && !cur.startsWith('#/hub')) return;
  const next = subTab.value === 'search' ? '#/hub' : `#/hub?tab=${subTab.value}`;
  if (window.location.hash !== next && !cur.includes('q=')) {
    window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}${next}`);
  }
}

function onHubHashChange() {
  const hash = window.location.hash || '';
  if (!hash.startsWith('#/hub')) return;
  const qIdx = hash.indexOf('?');
  const params = qIdx >= 0 ? new URLSearchParams(hash.slice(qIdx + 1)) : new URLSearchParams();
  const t = (params.get('tab') as HubSubTab | null) || 'search';
  if (t && VALID_HUB_TABS.includes(t) && t !== subTab.value) {
    subTab.value = t;
  }
  const q = (params.get('q') || '').trim();
  if (q) jumpSearch(q);
}

watch(subTab, syncHubHash);
watch(() => route.fullPath, onHubHashChange);

const paths = ref<any[]>([]);
const selectedDir = ref(localStorage.getItem('media_hub_selected_dir') || '');
const globalSpeed = ref('0 B/s');
const qbConnected = ref(false);
const qbSpeed = ref('0 B/s');
const qbTasks = ref<any[]>([]);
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
    const [pRes, tRes, qbRes, oRes] = await Promise.all([
      api.hubPaths(),
      api.hubTasks(),
      api.hubQbTasks().catch(() => null),
      api.hubOrganizeTasks(),
    ]);
    paths.value = pRes.paths || [];
    const list = visiblePaths.value;
    if ((!selectedDir.value || !list.some((p) => p.path === selectedDir.value)) && list.length) {
      selectedDir.value = list[0].path || '';
    }
    applyAria2State(tRes);
    applyQbState(qbRes);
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

function applyQbState(qbRes: any) {
  if (!qbRes) return;
  qbConnected.value = Boolean(qbRes.connected);
  qbSpeed.value = qbRes.global_speed || '0 B/s';
  qbTasks.value = qbRes.tasks || [];
}

function applyOrganizeState(oRes: any) {
  if (!oRes) return;
  orgActiveTask.value = oRes.active_task || null;
  orgHistory.value = oRes.history || [];
}

async function refreshTasks() {
  try {
    const [tRes, qbRes, oRes] = await Promise.all([
      api.hubTasks(),
      api.hubQbTasks().catch(() => null),
      api.hubOrganizeTasks(),
    ]);
    applyAria2State(tRes);
    applyQbState(qbRes);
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
  consumeHashQuerySearch();
  syncHubHash();
  window.addEventListener('hashchange', onHubHashChange);
  window.addEventListener('popstate', onHubHashChange);
  void loadInit();
  pollTimer = window.setInterval(refreshTasks, 3000);
});

onUnmounted(() => {
  window.removeEventListener('hashchange', onHubHashChange);
  window.removeEventListener('popstate', onHubHashChange);
  if (pollTimer !== null) clearInterval(pollTimer);
});
</script>

<template>
  <div class="pane" @click="toolsMenuOpen = false">
    <PageHeader
      title="下载搜片与追番中心"
      subtitle="全网磁力/BT 搜片 · AutoBangumi 自动追番 · 下载队列与片库工具箱"
      domain="acquire"
    >
      <template #actions>
        <span v-if="qbConnected" class="tag hub-qb-speed" title="qBittorrent 实时下行">🌀 {{ qbSpeed }}</span>
        <span class="tag art" title="Aria2 实时下行速度">⚡ {{ globalSpeed }}</span>
      </template>
    </PageHeader>

    <!-- 4 大核心一级入口：搜片 · 追番 · 下载队列 · 运维工具箱 -->
    <DataToolbar>
      <template #left>
        <button class="btn-sm" :class="{ active: subTab === 'search' }" @click="subTab = 'search'">
          🔍 全网搜片
        </button>
        <button class="btn-sm" :class="{ active: subTab === 'bangumi' }" @click="subTab = 'bangumi'">
          🌸 自动追番
        </button>
        <button class="btn-sm" :class="{ active: subTab === 'tasks' }" @click="subTab = 'tasks'">
          ⬇️ 下载队列
          <span v-if="activeTasks.length + qbTasks.filter((t) => t.status === 'active').length > 0" class="nav-badge">
            {{ activeTasks.length + qbTasks.filter((t) => t.status === 'active').length }}
          </span>
        </button>

        <div class="hub-tools-wrap" @click.stop>
          <button
            class="btn-sm"
            :class="{ active: Boolean(activeToolLabel) || toolsMenuOpen }"
            title="嗅探、整理、查重、历史与引擎配置"
            @click="toolsMenuOpen = !toolsMenuOpen"
          >
            {{ activeToolLabel ? `${activeToolLabel} ▾` : '🧰 运维工具箱 ▾' }}
            <span v-if="orgActiveTask" class="nav-badge pulse">1</span>
          </button>
          <div v-if="toolsMenuOpen" class="hub-tools-menu">
            <button
              v-for="item in visibleToolTabs"
              :key="item.id"
              class="hub-tool-item"
              :class="{ active: subTab === item.id }"
              @click="subTab = item.id; toolsMenuOpen = false"
            >
              <span>{{ item.label }}</span>
              <span v-if="item.id === 'organize' && orgActiveTask" class="nav-badge pulse">1</span>
            </button>
          </div>
        </div>
      </template>
    </DataToolbar>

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

    <HubBangumiPanel
      v-if="subTab === 'bangumi'"
      @refresh-movies="emit('refresh-movies')"
      @refresh-tasks="refreshTasks"
    />

    <HubDownloadTasksPanel
      v-if="subTab === 'tasks'"
      :global-speed="globalSpeed"
      :active="activeTasks"
      :waiting="waitingTasks"
      :stopped="stoppedTasks"
      :qb-connected="qbConnected"
      :qb-speed="qbSpeed"
      :qb-tasks="qbTasks"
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

    <HubLibraryPanel v-show="subTab === 'library'" :hide-jav="appSettings.hide_jav" />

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

<style scoped>
.hub-qb-speed { color: var(--success); }
.hub-tools-wrap { position: relative; }
.hub-tools-menu {
  position: absolute; top: calc(100% + 6px); left: 0; z-index: 40; min-width: 196px;
  padding: 6px; border-radius: var(--radius-md); background: var(--bg-raised);
  border: 1px solid var(--border-default); box-shadow: var(--shadow-2);
  display: flex; flex-direction: column; gap: 2px;
}
.hub-tool-item {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 7px 10px; border-radius: var(--radius-sm); border: none;
  background: transparent; color: var(--fg-default); font-size: 12.5px; text-align: left; cursor: pointer;
}
.hub-tool-item:hover { background: var(--bg-hover); color: var(--brand); }
.hub-tool-item.active { background: var(--brand-surface); color: var(--brand); font-weight: 600; }
</style>

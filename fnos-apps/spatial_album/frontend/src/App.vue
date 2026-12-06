<script setup lang="ts">
import { ref, watch, onMounted, onBeforeUnmount } from 'vue';
import HeaderNav from './components/HeaderNav.vue';
import PhotoBrowser from './components/PhotoBrowser.vue';
import MoviesWallView from './components/MoviesWallView.vue';
import MediaHubView from './components/MediaHubView.vue';
import Compute3DView from './components/Compute3DView.vue';
import DuplicatesView from './components/DuplicatesView.vue';
import TrashView from './components/TrashView.vue';
import SettingsView from './components/SettingsView.vue';
import TaskCenterDrawer from './components/TaskCenterDrawer.vue';
import HoneyviewLightbox from './components/HoneyviewLightbox.vue';
import HelpModal from './components/HelpModal.vue';
import ToastHost from './components/ToastHost.vue';
import { api } from './api/client';
import { useSettings } from './composables/useSettings';
import type { Stats, DuplicateSummary, Photo } from './types';

const { loadAppSettings } = useSettings();

const VALID_TABS = ['photos', 'videos', 'movies', 'hub', 'studio3d', 'duplicates', 'trash', 'settings'];
const ACTIVE_TAB_KEY = 'spatial_album_active_tab';

function tabFromHash(): string {
  return window.location.hash.replace(/^#\/?/, '').split(/[?&]/)[0];
}

function initialTab(): string {
  let stored = '';
  try {
    stored = localStorage.getItem(ACTIVE_TAB_KEY) || '';
  } catch {}
  const candidate = tabFromHash() || stored;
  return VALID_TABS.includes(candidate) ? candidate : 'photos';
}

function syncTabState(tab: string) {
  try {
    localStorage.setItem(ACTIVE_TAB_KEY, tab);
  } catch {}
  const hash = `#/${tab}`;
  if (window.location.hash !== hash) {
    window.history.replaceState(null, '', `${window.location.pathname}${window.location.search}${hash}`);
  }
}

function onHashChange() {
  const tab = tabFromHash();
  if (VALID_TABS.includes(tab) && tab !== activeTab.value) {
    activeTab.value = tab;
  }
}

const activeTab = ref(initialTab());
const stats = ref<Stats | null>(null);
const dupSummary = ref<DuplicateSummary | null>(null);
const showHelp = ref(false);
const showTasks = ref(false);
const runningTaskCount = ref(0);
const taskDrawerRef = ref<InstanceType<typeof TaskCenterDrawer> | null>(null);

const lightboxVisible = ref(false);
const lightboxPhotos = ref<Photo[]>([]);
const lightboxIndex = ref(0);

function openTasksDrawer() {
  showTasks.value = true;
  taskDrawerRef.value?.refreshTasks();
}

function handleTasksFinished() {
  refreshStats();
}

async function refreshStats() {
  try {
    const [albRes, dupRes] = await Promise.all([
      api.getAlbums(true),
      api.getDuplicateSummary(),
    ]);
    stats.value = albRes.stats;
    dupSummary.value = dupRes;
  } catch {}
}

watch(activeTab, syncTabState);

onMounted(() => {
  syncTabState(activeTab.value);
  window.addEventListener('hashchange', onHashChange);
  loadAppSettings();
  refreshStats();
});

onBeforeUnmount(() => {
  window.removeEventListener('hashchange', onHashChange);
});

function handleOpenPhoto(photo: Photo, allPhotos: Photo[], index: number) {
  lightboxPhotos.value = allPhotos;
  lightboxIndex.value = index;
  lightboxVisible.value = true;
}
</script>

<template>
  <div id="app-root">
    <HeaderNav
      :active-tab="activeTab"
      :stats="stats"
      :dup-summary="dupSummary"
      :running-tasks="runningTaskCount"
      @update:active-tab="activeTab = $event"
      @open-tasks="openTasksDrawer"
    />

    <main>
      <PhotoBrowser
        v-if="activeTab === 'photos' || activeTab === 'videos'"
        :media-type-preset="activeTab === 'videos' ? 'video' : 'all'"
        @open-photo="handleOpenPhoto"
        @show-help="showHelp = true"
        @updated="refreshStats"
        @open-tasks="openTasksDrawer"
      />

      <MoviesWallView
        v-else-if="activeTab === 'movies'"
        @open-tasks="openTasksDrawer"
      />

      <MediaHubView
        v-else-if="activeTab === 'hub'"
        @refresh-movies="activeTab = 'movies'"
      />

      <Compute3DView
        v-else-if="activeTab === 'studio3d'"
        @updated="refreshStats"
      />

      <DuplicatesView
        v-else-if="activeTab === 'duplicates'"
        @updated="refreshStats"
      />

      <TrashView
        v-else-if="activeTab === 'trash'"
        @updated="refreshStats"
      />

      <SettingsView
        v-else-if="activeTab === 'settings'"
        @updated="refreshStats"
        @open-tasks="openTasksDrawer"
      />
    </main>

    <TaskCenterDrawer
      ref="taskDrawerRef"
      :visible="showTasks"
      @close="showTasks = false"
      @running-count="runningTaskCount = $event"
      @finished="handleTasksFinished"
    />

    <HoneyviewLightbox
      :visible="lightboxVisible"
      :photos="lightboxPhotos"
      :current-index="lightboxIndex"
      @close="lightboxVisible = false"
      @update:current-index="lightboxIndex = $event"
      @deleted="refreshStats"
    />

    <HelpModal :visible="showHelp" @close="showHelp = false" />
    <ToastHost />
  </div>
</template>

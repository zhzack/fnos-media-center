<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import HeaderNav from '../components/HeaderNav.vue';
import TaskCenterDrawer from '../components/TaskCenterDrawer.vue';
import HoneyviewLightbox from '../components/HoneyviewLightbox.vue';
import HelpModal from '../components/HelpModal.vue';
import ToastHost from '../components/ToastHost.vue';
import { useSettings } from '../composables/useSettings';
import { useTheme } from '../shared/theme';
import { useShellStore } from './shellStore';
import type { Photo } from '../types';

const route = useRoute();
const router = useRouter();
const shell = useShellStore();
const { loadAppSettings } = useSettings();
const { theme, toggleTheme } = useTheme();

const taskDrawerRef = ref<InstanceType<typeof TaskCenterDrawer> | null>(null);
const activeTab = computed(() => (typeof route.name === 'string' ? route.name : 'photos'));

function navigateTab(tab: string) {
  if (tab === activeTab.value) return;
  router.push({ name: tab });
}

function openTasksDrawer() {
  shell.showTasks = true;
  taskDrawerRef.value?.refreshTasks();
}

function setPhotoQuery(photoId: number | null, push = false) {
  const tab = activeTab.value;
  if (tab !== 'photos' && tab !== 'videos') return;
  const nextQuery: Record<string, string> = {};
  for (const [k, v] of Object.entries(route.query)) {
    if (k !== 'photoId' && typeof v === 'string') nextQuery[k] = v;
  }
  if (photoId) nextQuery.photoId = String(photoId);
  if (push) router.push({ name: tab, query: nextQuery });
  else router.replace({ name: tab, query: nextQuery });
}

watch(
  () => [route.name, route.query.photoId] as const,
  ([name, rawPid]) => {
    if ((name !== 'photos' && name !== 'videos') || !shell.lightboxVisible) return;
    const pid = Number(rawPid || 0);
    if (!pid) {
      shell.closeLightbox();
    } else {
      const idx = shell.lightboxPhotos.findIndex((p) => p.photo_id === pid);
      if (idx >= 0) shell.lightboxIndex = idx;
    }
  },
);

function handleOpenPhoto(photo: Photo, allPhotos: Photo[], index: number) {
  const wasOpen = shell.lightboxVisible;
  shell.openLightbox(allPhotos, index);
  setPhotoQuery(photo.photo_id, !wasOpen);
}

function handleLightboxIndexChange(idx: number) {
  shell.lightboxIndex = idx;
  const cur = shell.lightboxPhotos[idx];
  if (cur) setPhotoQuery(cur.photo_id);
}

function handleCloseLightbox() {
  shell.closeLightbox();
  setPhotoQuery(null);
}

onMounted(() => {
  loadAppSettings();
  shell.refreshStats();
});
</script>

<template>
  <div id="app-root">
    <HeaderNav
      :active-tab="activeTab"
      :stats="shell.stats"
      :dup-summary="shell.dupSummary"
      :running-tasks="shell.runningTaskCount"
      :theme="theme"
      @update:active-tab="navigateTab"
      @open-tasks="openTasksDrawer"
      @toggle-theme="toggleTheme"
    />

    <main>
      <router-view v-slot="{ Component }">
        <component
          :is="Component"
          @open-photo="handleOpenPhoto"
          @show-help="shell.showHelp = true"
          @updated="shell.refreshStats"
          @open-tasks="openTasksDrawer"
          @refresh-movies="navigateTab('movies')"
        />
      </router-view>
    </main>

    <TaskCenterDrawer
      ref="taskDrawerRef"
      :visible="shell.showTasks"
      @close="shell.showTasks = false"
      @running-count="shell.runningTaskCount = $event"
      @finished="shell.refreshStats"
    />

    <HoneyviewLightbox
      :visible="shell.lightboxVisible"
      :photos="shell.lightboxPhotos"
      :current-index="shell.lightboxIndex"
      @close="handleCloseLightbox"
      @update:current-index="handleLightboxIndexChange"
      @deleted="shell.refreshStats"
    />

    <HelpModal :visible="shell.showHelp" @close="shell.showHelp = false" />
    <ToastHost />
  </div>
</template>

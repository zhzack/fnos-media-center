<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import HelpModal from '../components/HelpModal.vue';
import HoneyviewLightbox from '../components/HoneyviewLightbox.vue';
import TaskCenterDrawer from '../components/TaskCenterDrawer.vue';
import ToastHost from '../components/ToastHost.vue';
import { useSettings } from '../composables/useSettings';
import { useTheme } from '../shared/theme';
import AppSidebar from './AppSidebar.vue';
import AppTopbar from './AppTopbar.vue';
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
  if (tab === activeTab.value) {
    shell.requestTabReset(tab);
    if (Object.keys(route.query).length > 0) {
      router.replace({ name: tab, query: {} });
    }
    return;
  }
  router.push({ name: tab });
}

function handleTopOpenMovie(movieId: number, play: boolean) {
  const query: Record<string, string> = { movieId: String(movieId) };
  if (play) query.play = '1';
  void router.push({ name: 'movies', query });
}

function handleTopOpenActor(actor: string) {
  void router.push({ name: 'movies', query: { actor } });
}

function handleTopSearchOnline(q: string) {
  void router.push({ name: 'hub', query: { tab: 'search', q } });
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
  <div id="app-root" class="v2-shell" :class="{ collapsed: shell.sidebarCollapsed }">
    <AppTopbar
      :stats="shell.stats"
      :movie-total="shell.movieTotal"
      :running-tasks="shell.runningTaskCount"
      :theme="theme"
      :sidebar-collapsed="shell.sidebarCollapsed"
      @toggle-sidebar="shell.toggleSidebar"
      @open-tasks="openTasksDrawer"
      @show-help="shell.showHelp = true"
      @toggle-theme="toggleTheme"
      @navigate="navigateTab"
      @open-movie="handleTopOpenMovie"
      @open-actor="handleTopOpenActor"
      @search-online="handleTopSearchOnline"
    />

    <AppSidebar
      :active-tab="activeTab"
      :collapsed="shell.sidebarCollapsed"
      :stats="shell.stats"
      :dup-summary="shell.dupSummary"
      :movie-total="shell.movieTotal"
      :running-tasks="shell.runningTaskCount"
      @navigate="navigateTab"
      @open-tasks="openTasksDrawer"
    />

    <main class="v2-main">
      <div class="v2-page">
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
      </div>
    </main>

    <nav class="v2-mob-nav" aria-label="移动导航">
      <button type="button" :class="{ active: activeTab === 'photos' }" @click="navigateTab('photos')">
        <svg viewBox="0 0 24 24"><rect x="3" y="4" width="18" height="16" rx="2.5" /><circle cx="9" cy="10" r="1.6" /><path d="M4 17l5-5 4 4 3-3 4 4" /></svg>
        <span>照片</span>
      </button>
      <button type="button" :class="{ active: activeTab === 'movies' }" @click="navigateTab('movies')">
        <svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2.5" /><path d="M3 9h18M8 5v4M16 5v4" /></svg>
        <span>影视</span>
      </button>
      <button type="button" :class="{ active: activeTab === 'hub' }" @click="navigateTab('hub')">
        <svg viewBox="0 0 24 24"><path d="M12 4v10M8 11l4 4 4-4" /><path d="M4 18h16" /></svg>
        <span>搜片</span>
      </button>
      <button type="button" :class="{ active: activeTab === 'settings' }" @click="navigateTab('settings')">
        <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="3" /><path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1" /></svg>
        <span>设置</span>
      </button>
    </nav>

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

<style scoped>
.v2-shell {
  --shell-nav-w: var(--nav-w);
  display: grid;
  grid-template-columns: var(--shell-nav-w) minmax(0, 1fr);
  grid-template-rows: var(--topbar-h) minmax(0, 1fr);
  min-height: 100vh;
}
.v2-shell.collapsed {
  --shell-nav-w: var(--nav-w-collapsed);
}
.v2-main {
  min-width: 0;
  background: var(--bg-app);
}
.v2-page {
  width: 100%;
  max-width: 100%;
  margin: 0;
  padding: var(--sp-4) var(--sp-5) 88px;
}
.v2-mob-nav {
  display: none;
}

@media (max-width: 1023px) {
  .v2-shell {
    --shell-nav-w: var(--nav-w-collapsed);
  }
}
@media (max-width: 767px) {
  .v2-shell {
    grid-template-columns: 1fr;
    grid-template-rows: var(--topbar-h) minmax(0, 1fr);
  }
  .v2-page {
    padding: var(--sp-4) var(--sp-4) 84px;
  }
  .v2-mob-nav {
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    height: 56px;
    z-index: var(--ui-z-header);
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    background: var(--bg-surface);
    border-top: 1px solid var(--border-subtle);
  }
  .v2-mob-nav button {
    border: none;
    border-radius: 0;
    background: transparent;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 2px;
    font-size: 11px;
    color: var(--fg-muted);
    padding: 0;
  }
  .v2-mob-nav button.active {
    color: var(--brand);
    font-weight: 500;
  }
  .v2-mob-nav svg {
    width: 18px;
    height: 18px;
    stroke: currentColor;
    fill: none;
    stroke-width: 1.7;
  }
}
</style>

import { ref } from 'vue';
import { defineStore } from 'pinia';
import { api } from '../api/client';
import type { DuplicateSummary, Photo, Stats } from '../types';

const SIDEBAR_KEY = 'spatial_album_sidebar_collapsed';

function readSidebarCollapsed(): boolean {
  try {
    return localStorage.getItem(SIDEBAR_KEY) === '1';
  } catch {
    return false;
  }
}

export const useShellStore = defineStore('shell', () => {
  const stats = ref<Stats | null>(null);
  const dupSummary = ref<DuplicateSummary | null>(null);
  const movieTotal = ref<number | null>(null);
  const showHelp = ref(false);
  const showTasks = ref(false);
  const runningTaskCount = ref(0);
  const sidebarCollapsed = ref(readSidebarCollapsed());

  const lightboxVisible = ref(false);
  const lightboxPhotos = ref<Photo[]>([]);
  const lightboxIndex = ref(0);
  const tabResetSeq = ref(0);
  const lastResetTab = ref('');

  function requestTabReset(tab: string): void {
    lastResetTab.value = tab;
    tabResetSeq.value += 1;
  }

  function toggleSidebar(): void {
    sidebarCollapsed.value = !sidebarCollapsed.value;
    try {
      localStorage.setItem(SIDEBAR_KEY, sidebarCollapsed.value ? '1' : '0');
    } catch {}
  }

  async function refreshStats(): Promise<void> {
    try {
      const [albRes, dupRes, movRes] = await Promise.all([
        api.getAlbums(true),
        api.getDuplicateSummary(),
        api.getMovies({ limit: '1' }).catch(() => null),
      ]);
      stats.value = albRes.stats;
      dupSummary.value = dupRes;
      if (movRes && typeof movRes.total === 'number') {
        movieTotal.value = movRes.total;
      }
    } catch {}
  }

  function openLightbox(allPhotos: Photo[], index: number): void {
    lightboxPhotos.value = allPhotos;
    lightboxIndex.value = index;
    lightboxVisible.value = true;
  }

  function closeLightbox(): void {
    lightboxVisible.value = false;
  }

  return {
    stats,
    dupSummary,
    movieTotal,
    showHelp,
    showTasks,
    runningTaskCount,
    sidebarCollapsed,
    lightboxVisible,
    lightboxPhotos,
    lightboxIndex,
    tabResetSeq,
    lastResetTab,
    toggleSidebar,
    refreshStats,
    openLightbox,
    closeLightbox,
    requestTabReset,
  };
});

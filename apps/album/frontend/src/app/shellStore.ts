import { ref } from 'vue';
import { defineStore } from 'pinia';
import { api } from '../api/client';
import type { DuplicateSummary, Photo, Stats } from '../types';

export const useShellStore = defineStore('shell', () => {
  const stats = ref<Stats | null>(null);
  const dupSummary = ref<DuplicateSummary | null>(null);
  const showHelp = ref(false);
  const showTasks = ref(false);
  const runningTaskCount = ref(0);

  const lightboxVisible = ref(false);
  const lightboxPhotos = ref<Photo[]>([]);
  const lightboxIndex = ref(0);

  async function refreshStats(): Promise<void> {
    try {
      const [albRes, dupRes] = await Promise.all([
        api.getAlbums(true),
        api.getDuplicateSummary(),
      ]);
      stats.value = albRes.stats;
      dupSummary.value = dupRes;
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
    showHelp,
    showTasks,
    runningTaskCount,
    lightboxVisible,
    lightboxPhotos,
    lightboxIndex,
    refreshStats,
    openLightbox,
    closeLightbox,
  };
});

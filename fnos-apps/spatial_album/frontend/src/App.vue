<script setup lang="ts">
import { ref, onMounted } from 'vue';
import HeaderNav from './components/HeaderNav.vue';
import PhotoBrowser from './components/PhotoBrowser.vue';
import MoviesWallView from './components/MoviesWallView.vue';
import MediaHubView from './components/MediaHubView.vue';
import Compute3DView from './components/Compute3DView.vue';
import DuplicatesView from './components/DuplicatesView.vue';
import TrashView from './components/TrashView.vue';
import MountsAndDisksView from './components/MountsAndDisksView.vue';
import HoneyviewLightbox from './components/HoneyviewLightbox.vue';
import HelpModal from './components/HelpModal.vue';
import ToastHost from './components/ToastHost.vue';
import { api } from './api/client';
import type { Stats, DuplicateSummary, Photo } from './types';

const activeTab = ref('photos');
const stats = ref<Stats | null>(null);
const dupSummary = ref<DuplicateSummary | null>(null);
const showHelp = ref(false);

const lightboxVisible = ref(false);
const lightboxPhotos = ref<Photo[]>([]);
const lightboxIndex = ref(0);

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

onMounted(() => {
  refreshStats();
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
      @update:active-tab="activeTab = $event"
    />

    <main>
      <PhotoBrowser
        v-if="activeTab === 'photos' || activeTab === 'videos'"
        :media-type-preset="activeTab === 'videos' ? 'video' : 'all'"
        @open-photo="handleOpenPhoto"
        @show-help="showHelp = true"
        @updated="refreshStats"
      />

      <MoviesWallView
        v-else-if="activeTab === 'movies'"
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

      <MountsAndDisksView
        v-else-if="activeTab === 'storage'"
        @updated="refreshStats"
      />
    </main>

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

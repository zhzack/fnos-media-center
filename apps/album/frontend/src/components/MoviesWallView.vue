<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue';
import { useRoute, useRouter } from 'vue-router';
import { useSettings } from '@/composables/useSettings';
import { useToast } from '@/composables/useToast';
import ContinueWatchingStrip from './movies/ContinueWatchingStrip.vue';
import MovieActorPage from './movies/MovieActorPage.vue';
import MovieCardGrid from './movies/MovieCardGrid.vue';
import MovieDetailPage from './movies/MovieDetailPage.vue';
import MovieDiscoverView from './movies/MovieDiscoverView.vue';
import MovieLibraryModal from './movies/MovieLibraryModal.vue';
import MovieMatchModal from './movies/MovieMatchModal.vue';
import MovieMergeModal from './movies/MovieMergeModal.vue';
import MoviePlayerPage from './movies/MoviePlayerPage.vue';
import MovieReplaceModal from './movies/MovieReplaceModal.vue';
import MoviesNavStrip from './movies/MoviesNavStrip.vue';
import MoviesToolbar from './movies/MoviesToolbar.vue';
import PlaylistQueueModal from './movies/PlaylistQueueModal.vue';
import CollectionMissingBanner from '@/domains/cinema/components/CollectionMissingBanner.vue';
import ClientBatchScrapeBar from '@/domains/cinema/components/ClientBatchScrapeBar.vue';
import PhotoQueuePlayerModal from '@/domains/cinema/components/PhotoQueuePlayerModal.vue';
import { useCinemaCatalog } from '@/domains/cinema/composables/useCinemaCatalog';
import { filterDownloadsForWall, filterRacesForWall, useCinemaDownloads } from '@/domains/cinema/composables/useCinemaDownloads';
import { useCinemaPlayback } from '@/domains/cinema/composables/useCinemaPlayback';
import { useCinemaScrape } from '@/domains/cinema/composables/useCinemaScrape';
import { useOnlineCinema } from '@/domains/cinema/composables/useOnlineCinema';
import { useShellStore } from '@/app/shellStore';
import { resetSessionSplit } from '@/domains/cinema/composables/useVideoWall';
import { usePlayerFullscreenStage } from '@/domains/cinema/composables/usePlayerFullscreenStage';
import type { MovieItem } from '@/types';
import '@/domains/cinema/cinemaWall.css';

const emit = defineEmits<{ (e: 'open-tasks'): void }>();

const route = useRoute();
const router = useRouter();
const shell = useShellStore();
const onlineCinema = useOnlineCinema();
const { showToast } = useToast();
const { appSettings } = useSettings();
const hideJav = computed(() => Boolean(appSettings.value.hide_jav));
const defaultAutoPlayNext = computed(() => Boolean(appSettings.value.video_auto_play_next));

const activeMovie = ref<MovieItem | null>(null);
const activeEpIdx = ref(0);
const isPlaying = ref(false);

const catalog = useCinemaCatalog({
  activeMovie,
  hideJav,
  showToast,
  onOpenTasks: () => emit('open-tasks'),
});

let clearStageIdleImpl = () => {};
const playback = useCinemaPlayback({
  activeMovie,
  isPlaying,
  activeEpIdx,
  movies: catalog.movies,
  continueList: catalog.continueList,
  activeActor: catalog.activeActor,
  actorMovies: catalog.actorMovies,
  actorMoviesLoading: catalog.actorMoviesLoading,
  activeActorPage: catalog.activeActorPage,
  actorReturnMovie: catalog.actorReturnMovie,
  activeSubPage: catalog.activeSubPage,
  browseScrollY: catalog.browseScrollY,
  hideJav,
  defaultAutoPlayNext,
  loadMovies: catalog.loadMovies,
  loadHistory: catalog.loadHistory,
  loadWatchlist: catalog.loadWatchlist,
  saveMoviesBrowseState: catalog.saveMoviesBrowseState,
  clearStageIdle: () => clearStageIdleImpl(),
  showToast,
});

const scrape = useCinemaScrape({
  hideJav,
  movies: catalog.movies,
  continueList: catalog.continueList,
  actorMovies: catalog.actorMovies,
  activeMovie,
  isPlaying,
  onlyLiked: catalog.onlyLiked,
  likedCount: catalog.likedCount,
  posterBump: catalog.posterBump,
  scrapingId: catalog.scrapingId,
  organizingId: catalog.organizingId,
  loadLibraries: catalog.loadLibraries,
  loadMovies: catalog.loadMovies,
  stopProgressTicker: playback.stopProgressTicker,
  showToast,
});

const downloads = useCinemaDownloads({
  hideJav,
  showToast,
  loadLibraries: catalog.loadLibraries,
  loadMovies: catalog.loadMovies,
  applyUpdatedMovieToLists: scrape.applyUpdatedMovieToLists,
});

const wallDownloadFilters = computed(() => ({
  category: catalog.category.value,
  libraryId: catalog.libraryId.value,
  libraries: catalog.libraries.value,
  query: catalog.query.value,
  onlyWatched: catalog.onlyWatched.value,
  onlyLiked: catalog.onlyLiked.value,
  watchState: catalog.watchState.value,
  scrapeStatus: catalog.scrapeStatus.value,
  collection: catalog.collection.value,
  genre: catalog.genre.value,
  year: catalog.year.value,
  decade: catalog.decade.value,
  resolution: catalog.resolution.value,
  dynamicRange: catalog.dynamicRange.value,
  audioSpec: catalog.audioSpec.value,
  country: catalog.country.value,
}));
const visibleDownloads = computed(() => filterDownloadsForWall(downloads.downloadingItems.value, wallDownloadFilters.value));
const visibleRaces = computed(() => filterRacesForWall(downloads.downloadRaces.value, wallDownloadFilters.value));

const stageCtrl = usePlayerFullscreenStage({
  stageFullscreen: playback.stageFullscreen,
  showPlayerPlaylist: playback.showPlayerPlaylist,
  playlistPinned: playback.playlistPinned,
  isPlaying,
  activeMovie,
  activeQueuePhoto: playback.activeQueuePhoto,
  activeActorPage: catalog.activeActorPage,
  playerPageRef: playback.playerPageRef,
  showMatchModal: scrape.showMatchModal,
  showLibModal: catalog.showLibModal,
  showPlaylistModal: playback.showPlaylistModal,
  onEscapeShowDetails: playback.showMovieDetails,
  onEscapeCloseMovie: playback.closeMovie,
  onEscapeBackActor: playback.backFromActorPage,
  onPlayNext: () => playback.playNext(),
  onPlayPrev: playback.playPrev,
  onTogglePlaylist: playback.togglePlayerPlaylist,
});
clearStageIdleImpl = stageCtrl.clearStageIdle;

watch(hideJav, (hidden) => {
  if (hidden) {
    if (catalog.category.value === 'jav') catalog.category.value = '';
    if (playback.historyCategory.value === 'jav') playback.historyCategory.value = 'all';
    if (scrape.matchSource.value === 'jav') scrape.matchSource.value = 'auto';
    const selectedLib = catalog.libraries.value.find((l) => l.library_id === catalog.libraryId.value);
    if (selectedLib && selectedLib.category === 'jav') catalog.libraryId.value = 'all';
  }
  void catalog.loadLibraries();
  void catalog.loadMovies(true);
  void playback.loadPlaylist();
});

const lifecycle = catalog.setupWallLifecycle({
  loadPlaylist: playback.loadPlaylist,
  loadDownloads: downloads.loadDownloads,
  restoreRouteFromHash: playback.restoreRouteFromHash,
  markRouteSyncReady: playback.markRouteSyncReady,
  onMoviesRouteChange: playback.onMoviesRouteChange,
  mountStageListeners: stageCtrl.mountStageListeners,
  unmountStageListeners: stageCtrl.unmountStageListeners,
  stopDownloadPolling: downloads.stopDownloadPolling,
  stopProgressTicker: playback.stopProgressTicker,
});

watch(() => onlineCinema.pendingOpen.value, (pend) => {
  if (!pend || !onlineCinema.onlineMovie.value) return;
  playback.openMovie(onlineCinema.onlineMovie.value, pend.autoPlay, pend.epIdx, pend.seekSec);
  onlineCinema.pendingOpen.value = null;
}, { immediate: true });
watch(() => onlineCinema.onlineMovie.value, (m) => { if (m && activeMovie.value?.source_mode === 'online') activeMovie.value = m; });
watch(() => onlineCinema.dlBridge.autoSwitchSeq.value, () => {
  const loc = onlineCinema.dlBridge.readyLocalMovie.value;
  if (loc && activeMovie.value?.source_mode === 'online') void playback.switchOnlineToLocal(loc);
});
async function handleCloseMovie() {
  const wasOnline = activeMovie.value?.source_mode === 'online';
  const ret = wasOnline ? onlineCinema.returnRoute.value : null;
  if (wasOnline) onlineCinema.cleanupSession();
  await playback.closeMovie();
  if (ret) void router.push(ret);
}
watch(() => route.fullPath, () => { void playback.onMoviesRouteChange(); });
watch(() => shell.tabResetSeq, () => {
  if (shell.lastResetTab !== 'movies') return;
  if (activeMovie.value?.source_mode === 'online') onlineCinema.cleanupSession();
  void playback.resetToWallHome();
});

onMounted(lifecycle.mount);
onUnmounted(() => { resetSessionSplit(); lifecycle.unmount(); });
</script>

<template>
  <div class="pane">
    <div v-if="!activeMovie" class="mw-browse-layout mw-browse-full">
      <div class="mw-browse-main">
        <MoviesNavStrip
          v-model:library-id="catalog.libraryId.value"
          v-model:category="catalog.category.value"
          :only-watched="catalog.onlyWatched.value"
          :only-liked="catalog.onlyLiked.value"
          :libraries="catalog.libraries.value"
          :category-counts="catalog.categoryCounts.value"
          :total-all="catalog.totalAll.value"
          :liked-count="catalog.likedCount.value"
          :watchlist-count="catalog.watchlist.value.length"
          :active-sub-page="catalog.activeSubPage.value"
          :hide-jav="hideJav"
          @select-all="catalog.selectAllSidebar"
          @open-discover="playback.openSubPage('discover')"
          @open-watchlist="playback.openSubPage('watchlist')"
          @toggle-liked="catalog.toggleOnlyLiked"
          @toggle-watched="catalog.toggleOnlyWatched"
          @filter-change="catalog.activeSubPage.value = ''; catalog.activeActorPage.value = ''; catalog.actorReturnMovie.value = null; catalog.loadMovies(true)"
          @open-libraries="catalog.showLibModal.value = true"
        />
        <MovieDiscoverView
          v-if="catalog.activeSubPage.value"
          :mode="catalog.activeSubPage.value"
          :watchlist="catalog.watchlist.value"
          :hide-jav="hideJav"
          @back="catalog.activeSubPage.value = ''"
          @open-movie-id="playback.openMovieById"
          @download-started="downloads.loadDownloads"
          @watchlist-updated="catalog.watchlist.value = $event"
        />

        <MovieActorPage
          v-else-if="catalog.activeActorPage.value"
          :actor-name="catalog.activeActorPage.value"
          :poster-bump="catalog.posterBump.value"
          :hide-jav="hideJav"
          @back="playback.backFromActorPage"
          @open-movie="playback.openMovie($event, false)"
          @play-movie="(m, list) => playback.playFromList(m, list)"
          @open-movie-id="playback.openMovieById"
          @play-group="playback.playGroupMovies"
          @download-started="downloads.loadDownloads"
        />

        <template v-else>
          <MoviesToolbar
            v-model:category="catalog.category.value"
            v-model:group-by="catalog.groupBy.value"
            v-model:card-density="catalog.cardDensity.value" v-model:cover-orientation="catalog.coverOrientation.value"
            v-model:scrape-status="catalog.scrapeStatus.value"
            v-model:watch-state="catalog.watchState.value"
            v-model:sort-by="catalog.sortBy.value"
            v-model:library-id="catalog.libraryId.value"
            v-model:genre="catalog.genre.value"
            v-model:year="catalog.year.value"
            v-model:decade="catalog.decade.value"
            v-model:resolution="catalog.resolution.value"
            v-model:dynamic-range="catalog.dynamicRange.value"
            v-model:audio-spec="catalog.audioSpec.value"
            v-model:country="catalog.country.value"
            v-model:collection="catalog.collection.value"
            v-model:query="catalog.query.value"
            :only-watched="catalog.onlyWatched.value"
            :only-liked="catalog.onlyLiked.value"
            :scanning="catalog.scanning.value"
            :libraries="catalog.libraries.value"
            :genres="catalog.genres.value"
            :years="catalog.years.value"
            :countries="catalog.countries.value"
            :collections="catalog.collections.value"
            :playlist-count="playback.playlist.value.length"
            :hide-jav="hideJav"
            :sidebar-active="true"
            :total-count="catalog.totalFiltered.value"
            @toggle-watched="catalog.toggleOnlyWatched"
            @toggle-liked="catalog.toggleOnlyLiked"
            @reset-filters="catalog.resetFilters"
            @search="catalog.loadMovies(true)"
            @filter-change="catalog.loadMovies(true)"
            @open-playlist="playback.showPlaylistModal.value = true"
            @enqueue-visible="playback.enqueueAllVisible"
            @play-visible="playback.playAllVisible"
            @batch-scrape="scrape.clientScrapeMode.value ? scrape.startClientBatchScrape(catalog.category.value) : catalog.handleBatchScrapeUnscraped()"
            @backfill-posters="scrape.startMissingPosterBackfill(catalog.category.value)"
            @backfill-metadata="catalog.handleBackfillMetadata"
            @backfill-subtitles="catalog.handleBackfillSubtitles"
            @batch-organize-jav="catalog.handleBatchOrganizeJav"
            @rescan="catalog.handleRescan(true)"
            @open-libraries="catalog.showLibModal.value = true"
          />

          <ClientBatchScrapeBar :state="scrape.clientBatch.value" @cancel="scrape.cancelClientBatchScrape" />
          <ContinueWatchingStrip
            v-if="catalog.continueList.value.length && !catalog.onlyWatched.value && !catalog.onlyLiked.value && !catalog.query.value"
            :continue-list="catalog.continueList.value"
            :visible-history="playback.visibleHistory.value"
            :hidden-history-movies="playback.hiddenHistoryMovies.value"
            :history-categories="playback.historyCategories.value"
            v-model:history-expanded="playback.historyExpanded.value"
            v-model:history-category="playback.historyCategory.value"
            v-model:show-hidden-history="playback.showHiddenHistory.value"
            @open-movie="playback.openMovie($event, true)"
            @hide-history="playback.hideHistory"
            @restore-history="playback.restoreHistory"
          />

          <CollectionMissingBanner
            :collection="catalog.collection.value"
            :loading="catalog.collectionMissingLoading.value"
            :result="catalog.collectionMissing.value"
            :busy-id="downloads.missingDlBusy.value"
            @exit="catalog.collection.value = ''; catalog.loadMovies(true)"
            @download-part="downloads.smartDownloadMissingPart"
            @watchlist-part="downloads.addMissingPartToWatchlist($event, catalog.watchlist)"
          />

          <MovieCardGrid
            :movies="catalog.movies.value"
            :downloads="visibleDownloads"
            :races="visibleRaces"
            :libraries="catalog.libraries.value"
            :group-by="catalog.groupBy.value"
            :card-density="catalog.cardDensity.value" :cover-orientation="catalog.coverOrientation.value"
            :loading="catalog.loading.value"
            :scraping-id="catalog.scrapingId.value"
            :organizing-id="catalog.organizingId.value"
            :poster-bump="catalog.posterBump.value"
            :hide-jav="hideJav"
            @open-movie="playback.openMovie($event, false)"
            @play-movie="(m, list) => playback.playFromList(m, list || catalog.movies.value)"
            @open-actor="playback.openActorPage($event, null)"
            @remove-download="downloads.handleRemoveDownload"
            @rescan-downloads="downloads.handleRescanDownloads"
            @keep-race-winner="downloads.handleKeepRaceWinner"
            @switch-race-source="downloads.handleSwitchRaceSource"
            @apply-race-replacement="downloads.handleApplyRaceReplacement"
            @cancel-race="downloads.handleCancelRace"
            @toggle-like="scrape.handleSetMarks($event, { liked: !$event.liked })"
            @toggle-watched="scrape.handleSetMarks($event, { watched: !($event.watched || $event.watch?.completed) })"
            @auto-scrape="scrape.handleAutoScrape"
            @enqueue="playback.addMovieToQueue($event, 0)"
            @organize-jav="scrape.handleOrganizeJav"
            @manual-match="scrape.openManualMatch"
            @delete-movie="scrape.handleDeleteMovie($event, false)"
            @play-group="playback.playGroupMovies"
          />

          <div :ref="(el) => { catalog.sentinelRef.value = el as HTMLElement | null; }" class="mw-sentinel">
            <span v-if="catalog.loading.value">⏳ 正在自动加载更多影片...</span>
            <span v-else-if="catalog.hasMore.value">向下滚动自动加载更多</span>
            <span v-else-if="catalog.movies.value.length > 0">已展示全部 {{ catalog.movies.value.length }} 部影视</span>
          </div>
        </template>
      </div>
    </div>

    <div v-else-if="activeMovie" class="mw-movie-unified">
      <MoviePlayerPage
        v-if="isPlaying"
        :ref="(el) => { playback.playerPageRef.value = el as any; }"
        :movie="activeMovie" :active-ep-idx="activeEpIdx" :initial-seek-time="playback.initialSeekTime.value"
        :stage-fullscreen="playback.stageFullscreen.value" :show-player-playlist="playback.showPlayerPlaylist.value"
        :queue-position-label="playback.queuePositionLabel.value" :repeat-label="playback.repeatLabel.value"
        :shuffle-enabled="playback.shuffleEnabled.value" v-model:auto-play-next="playback.autoPlayNext.value"
        :playlist="playback.playlist.value" :current-key="playback.currentKey.value"
        :current-entries-count="playback.currentEntries.value.length" :visible-history="playback.visibleHistory.value"
        v-model:history-expanded="playback.historyExpanded.value" v-model:history-category="playback.historyCategory.value"
        :history-categories="playback.historyCategories.value" :poster-bump="catalog.posterBump.value"
        @back-detail="playback.showMovieDetails" @close-library="handleCloseMovie"
        @timeupdate="playback.onPlayerTimeUpdate" @pause="playback.onPlayerPause" @ended="playback.onPlayerEnded"
        @prev="playback.playPrev" @next="playback.playNext()" @toggle-playlist="playback.togglePlayerPlaylist"
        @cycle-repeat="playback.cycleRepeatMode" @toggle-shuffle="playback.toggleShuffle"
        @play-episode="playback.playEpisode" @play-playlist-item="playback.playPlaylistItem"
        @move-playlist-item="playback.movePlaylistItem" @remove-playlist-item="playback.removePlaylistItem"
        @play-history-movie="playback.playHistoryMovie" @switch-local="playback.switchOnlineToLocal"
        @promote-pane="(id, ep) => playback.promotePane(id, ep)"
      />
      <MovieDetailPage
        :movie="activeMovie" :active-ep-idx="activeEpIdx" :inline-playing="isPlaying"
        v-model:auto-play-next="playback.autoPlayNext.value" :poster-bump="catalog.posterBump.value"
        :scraping-id="catalog.scrapingId.value" :organizing-id="catalog.organizingId.value"
        :active-actor="catalog.activeActor.value" :actor-movies="catalog.actorMovies.value"
        :actor-movies-loading="catalog.actorMoviesLoading.value" :hide-jav="hideJav"
        @back="handleCloseMovie" @play-episode="playback.playEpisode" @play-whole-movie="playback.playWholeMovie"
        @add-to-queue="playback.addMovieToQueue" @auto-scrape="scrape.handleAutoScrape"
        @manual-match="scrape.openManualMatch" @replace-movie="downloads.openReplaceModal"
        @organize-jav="scrape.handleOrganizeJav" @set-category="scrape.handleSetMovieCategory"
        @set-marks="scrape.handleSetMarks" @clear-scrape="scrape.handleClearScrape"
        @clean-filenames="scrape.handleCleanFilenames" @delete-movie="scrape.handleDeleteMovie"
        @show-actor="playback.openActorPage($event, activeMovie)"
        @clear-actor="catalog.activeActor.value = ''; catalog.actorMovies.value = []"
        @open-actor-movie="playback.openMovie($event, false)"
        @play-actor-movie="(m, list) => playback.playFromList(m, list)"
        @remove-episode="(m, p, idx, del) => playback.handleRemoveEpisode(m, p, idx, del, scrape.applyUpdatedMovieToLists)"
        @open-merge="scrape.openMergeModal" @unmerge-movie="scrape.handleUnmergeMovie"
        @switch-local="playback.switchOnlineToLocal"
      />
    </div>

    <MovieLibraryModal
      :visible="catalog.showLibModal.value"
      :libraries="catalog.libraries.value"
      :hide-jav="hideJav"
      @close="catalog.showLibModal.value = false"
      @add-library="catalog.handleAddMovieLib"
      @update-library="catalog.saveEditMovieLib"
      @delete-library="catalog.handleDeleteMovieLib"
      @restored-ignored="catalog.handleRescan(true)"
    />

    <PhotoQueuePlayerModal
      :ref="(el) => { playback.photoPlayerRef.value = el as any; }"
      :photo="playback.activeQueuePhoto.value"
      :playing="isPlaying"
      :queue-position-label="playback.queuePositionLabel.value"
      :repeat-label="playback.repeatLabel.value"
      :shuffle-enabled="playback.shuffleEnabled.value"
      v-model:auto-play-next="playback.autoPlayNext.value"
      @close="playback.activeQueuePhoto.value = null; isPlaying = false"
      @ended="playback.onPlayerEnded"
      @prev="playback.playPrev"
      @next="playback.playNext()"
      @cycle-repeat="playback.cycleRepeatMode"
      @toggle-shuffle="playback.toggleShuffle"
    />

    <PlaylistQueueModal
      :visible="playback.showPlaylistModal.value"
      :playlist="playback.playlist.value"
      v-model:auto-play-next="playback.autoPlayNext.value"
      :repeat-label="playback.repeatLabel.value"
      :shuffle-enabled="playback.shuffleEnabled.value"
      @close="playback.showPlaylistModal.value = false"
      @cycle-repeat="playback.cycleRepeatMode"
      @toggle-shuffle="playback.toggleShuffle"
      @clear="playback.handleClearPlaylist"
      @move="playback.movePlaylistItem"
      @play="playback.playPlaylistItem"
      @remove="playback.removePlaylistItem"
    />

    <MovieMatchModal
      :visible="scrape.showMatchModal.value"
      :target="scrape.matchTarget.value"
      v-model:query="scrape.matchQuery.value"
      v-model:year="scrape.matchYear.value"
      v-model:source="scrape.matchSource.value"
      :loading="scrape.matchLoading.value"
      :applying="scrape.matchApplying.value"
      :has-searched="scrape.matchHasSearched.value" :from-cache="scrape.matchFromCache.value" :via-client="scrape.matchViaClient.value" :client-scrape-mode="scrape.clientScrapeMode.value"
      :candidates="scrape.matchCandidates.value" :history="scrape.matchHistory.value" :hide-jav="hideJav"
      @close="scrape.showMatchModal.value = false" @toggle-client-scrape="scrape.setClientScrapeMode"
      @search="(refresh) => scrape.searchMatchCandidates(Boolean(refresh))"
      @apply="scrape.applyMatchCandidate"
      @load-history="scrape.loadHistoryMatchItem"
    />

    <MovieMergeModal
      :visible="scrape.showMergeModal.value"
      :primary="scrape.mergePrimary.value"
      :all-movies="scrape.mergeCandidatesPool.value"
      :busy="scrape.mergeBusy.value"
      @close="scrape.showMergeModal.value = false"
      @confirm="scrape.confirmMergeMovies"
    />

    <MovieReplaceModal
      :visible="downloads.showReplaceModal.value"
      :movie="downloads.replaceTarget.value"
      :hide-jav="hideJav"
      @close="downloads.showReplaceModal.value = false"
      @started="downloads.onRaceStarted"
    />
  </div>
</template>

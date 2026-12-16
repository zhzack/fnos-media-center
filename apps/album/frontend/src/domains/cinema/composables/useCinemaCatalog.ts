import { nextTick, ref, watch, type Ref } from 'vue';
import { movieApi } from '@/api/movieApi';
import { useInfiniteScroll } from '@/composables/useInfiniteScroll';
import type {
  CollectionMissingResult,
  MovieItem,
  MovieLibrary,
  WatchlistItem,
} from '@/types';

export const MOVIES_BROWSE_STATE_KEY = 'spatial_album_movies_browse_state';

export interface CatalogDeps {
  activeMovie: Ref<MovieItem | null>;
  hideJav: Ref<boolean>;
  showToast: (msg: string, kind?: 'ok' | 'error' | 'info' | 'warn', durationMs?: number) => void;
  onOpenTasks: () => void;
}

export function useCinemaCatalog(deps: CatalogDeps) {
  const libraries = ref<MovieLibrary[]>([]);
  const movies = ref<MovieItem[]>([]);
  const continueList = ref<MovieItem[]>([]);
  const genres = ref<string[]>([]);
  const years = ref<string[]>([]);
  const countries = ref<string[]>([]);
  const collections = ref<string[]>([]);
  const categoryCounts = ref<Record<string, number>>({});
  const totalAll = ref(0);
  const totalFiltered = ref(0);
  const likedCount = ref(0);
  const browseScrollY = ref(0);

  const activeActorPage = ref('');
  const actorReturnMovie = ref<MovieItem | null>(null);
  const activeSubPage = ref<'' | 'discover' | 'watchlist'>('');
  const watchlist = ref<WatchlistItem[]>([]);
  const collectionMissing = ref<CollectionMissingResult | null>(null);
  const collectionMissingLoading = ref(false);

  const libraryId = ref('all');
  const category = ref('');
  const groupBy = ref<string>((() => {
    try { return localStorage.getItem('spatial_album_movie_group_by') || 'none'; } catch { return 'none'; }
  })());
  const cardDensity = ref<'compact' | 'normal' | 'large' | 'list'>((() => {
    try {
      const v = localStorage.getItem('spatial_album_movie_density') || 'normal';
      return v === 'compact' || v === 'large' || v === 'list' ? v : 'normal';
    } catch { return 'normal'; }
  })());
  const coverOrientation = ref<'poster' | 'landscape'>((() => {
    try {
      return localStorage.getItem('spatial_album_movie_cover_orientation') === 'landscape' ? 'landscape' : 'poster';
    } catch { return 'poster'; }
  })());

  const scrapeStatus = ref('all');
  const watchState = ref('all');
  const sortBy = ref('recent');
  const genre = ref('');
  const year = ref('');
  const decade = ref('');
  const resolution = ref('');
  const dynamicRange = ref('');
  const audioSpec = ref('');
  const country = ref('');
  const collection = ref('');
  const query = ref('');
  const onlyWatched = ref(false);
  const onlyLiked = ref(false);

  const offset = ref(0);
  const hasMore = ref(false);
  const loading = ref(false);
  const scanning = ref(false);
  const sentinelRef = ref<HTMLElement | null>(null);
  const posterBump = ref<Record<number, number>>({});
  const showLibModal = ref(false);
  const organizingId = ref<number | null>(null);
  const scrapingId = ref<number | null>(null);
  const activeActor = ref('');
  const actorMovies = ref<MovieItem[]>([]);
  const actorMoviesLoading = ref(false);

  watch(cardDensity, (val) => {
    try { localStorage.setItem('spatial_album_movie_density', val); } catch {}
  });
  watch(coverOrientation, (val) => {
    try { localStorage.setItem('spatial_album_movie_cover_orientation', val); } catch {}
  });

  watch(groupBy, (val) => {
    try { localStorage.setItem('spatial_album_movie_group_by', val); } catch {}
    if (val !== 'none' && movies.value.length < 300 && hasMore.value) {
      void loadMovies(true);
    }
  });

  watch(
    () => deps.hideJav.value,
    (hidden) => {
      if (hidden && groupBy.value === 'jav_prefix') {
        groupBy.value = 'none';
      }
    },
    { immediate: true },
  );

  watch(collection, async (val) => {
    collectionMissing.value = null;
    const clean = (val || '').trim();
    if (!clean) return;
    collectionMissingLoading.value = true;
    try {
      const res = await movieApi.getCollectionMissing(clean);
      if (collection.value.trim() === clean && res.total_parts > 0) {
        collectionMissing.value = res;
      }
    } catch {
    } finally {
      collectionMissingLoading.value = false;
    }
  });

  async function loadLibraries() {
    try {
      const res = await movieApi.getMovieLibraries();
      libraries.value = res.libraries || [];
    } catch {}
  }

  function saveMoviesBrowseState() {
    if (deps.activeMovie.value || activeActorPage.value || activeSubPage.value) return;
    try {
      sessionStorage.setItem(
        MOVIES_BROWSE_STATE_KEY,
        JSON.stringify({
          libraryId: libraryId.value,
          category: category.value,
          collection: collection.value,
          scrapeStatus: scrapeStatus.value,
          watchState: watchState.value,
          sortBy: sortBy.value,
          genre: genre.value,
          year: year.value,
          decade: decade.value,
          resolution: resolution.value,
          dynamicRange: dynamicRange.value,
          audioSpec: audioSpec.value,
          country: country.value,
          query: query.value,
          onlyWatched: onlyWatched.value,
          onlyLiked: onlyLiked.value,
          loadedCount: Math.max(40, movies.value.length),
          scrollY: Math.round(window.scrollY || 0),
        }),
      );
    } catch {}
  }

  async function loadMovies(reset = false, initialLimit?: number) {
    if (reset) {
      offset.value = 0;
      hasMore.value = false;
    } else if (loading.value || !hasMore.value) {
      return;
    }
    loading.value = true;
    try {
      const baseLim = groupBy.value !== 'none' && offset.value === 0 ? 300 : 40;
      const reqLim = reset && initialLimit ? Math.min(300, Math.max(baseLim, initialLimit)) : baseLim;
      const res = await movieApi.getMovies({
        library_id: libraryId.value,
        category: category.value,
        scrape_status: scrapeStatus.value,
        watch_state: watchState.value,
        sort_by: sortBy.value,
        genre: genre.value,
        year: year.value,
        decade: decade.value,
        resolution: resolution.value,
        dynamic_range: dynamicRange.value,
        audio_spec: audioSpec.value,
        country: country.value,
        collection: collection.value,
        query: query.value,
        only_watched: String(onlyWatched.value),
        only_liked: String(onlyLiked.value),
        offset: String(offset.value),
        limit: String(reqLim),
      });
      const list = res.movies || [];
      if (reset) {
        movies.value = list;
        const prevOnline = continueList.value.filter((x) => x.source_mode === 'online');
        const localCw = (res.continue_watching || []) as MovieItem[];
        const localIds = new Set(localCw.map((x) => x.movie_id));
        continueList.value = [...localCw, ...prevOnline.filter((o) => !(o.online_meta?.localMovieId && localIds.has(o.online_meta.localMovieId)))].sort((a, b) =>
          String(b.watch?.last_watched_at || '').localeCompare(String(a.watch?.last_watched_at || ''))
        );
        genres.value = res.genres || [];
        years.value = res.years || [];
        countries.value = res.countries || [];
        collections.value = res.collections || [];
        categoryCounts.value = res.category_counts || {};
        totalAll.value = res.total_all ?? res.total ?? 0;
        totalFiltered.value = res.total ?? list.length;
        likedCount.value = res.liked_count ?? 0;
      } else {
        movies.value.push(...list);
      }
      hasMore.value = Boolean(res.has_more);
      offset.value = res.next_offset ?? movies.value.length;
      saveMoviesBrowseState();
    } catch (err: any) {
      deps.showToast('加载影视墙失败: ' + err.message, 'error');
    } finally {
      loading.value = false;
    }
  }

  function onlineHistoryToMovieItem(h: any): MovieItem {
    let hash = 0;
    const mk = String(h.media_key || h.title || '');
    for (let i = 0; i < mk.length; i += 1) hash = (hash * 31 + mk.charCodeAt(i)) | 0;
    const cat = h.media_type === 'anime' ? 'anime' : h.media_type === 'tv' ? 'series' : 'movie';
    return {
      movie_id: -Math.max(1000, Math.abs(hash) % 900000000),
      source_mode: 'online',
      online_meta: {
        mediaType: (h.media_type === 'anime' || h.media_type === 'tv' ? h.media_type : 'movie'),
        mediaKey: mk,
        bangumiId: h.bangumi_id || '',
        tmdbId: Number(h.tmdb_id || 0),
        inLibrary: Boolean(h.in_library),
        localMovieId: h.local_movie_id || null,
        resumeHint: {
          engine: h.engine === 'kazumi' ? 'kazumi' : 'torrent',
          ruleName: h.rule_name || '',
          sourceUrl: h.source_url || '',
          roadIdx: Number(h.road_idx || 0),
          magnet: h.magnet || '',
          torrentUrl: h.torrent_url || '',
          infoHash: h.info_hash || '',
          torrFileId: Number(h.torr_file_id || 0),
          episodeIndex: Number(h.episode_index || 0),
          episodeNumber: Number(h.episode_number || 0),
          positionSec: Number(h.position_sec || 0),
          durationSec: Number(h.duration_sec || 0),
        },
      },
      library_id: 'online',
      category: cat,
      folder_path: '',
      title: String(h.title || ''),
      original_title: String(h.original_title || ''),
      year: String(h.year || ''),
      rating: 0,
      runtime_min: 0,
      plot: '',
      genres: [],
      director: '',
      actors: [],
      has_nfo: true,
      poster_url: String(h.poster_url || ''),
      fanart_url: String(h.fanart_url || h.poster_url || ''),
      videos: [],
      episode_count: 0,
      episode_progress: h.episode_progress || {},
      file_size: 0,
      watch: {
        video_path: String(h.episode_name || h.episode_key || ''),
        position_sec: Number(h.position_sec || 0),
        duration_sec: Number(h.duration_sec || 0),
        percent: Number(h.percent || 0),
        completed: Boolean(h.completed),
        last_watched_at: String(h.last_watched_at || ''),
      },
    };
  }

  function mergeHistoryLists(localList: MovieItem[], onlineRaw: any[]): MovieItem[] {
    const localIds = new Set(localList.map((m) => m.movie_id));
    const onlineItems = (onlineRaw || [])
      .map(onlineHistoryToMovieItem)
      .filter((om) => !(om.online_meta?.localMovieId && localIds.has(om.online_meta.localMovieId)));
    return [...localList, ...onlineItems].sort((a, b) =>
      String(b.watch?.last_watched_at || '').localeCompare(String(a.watch?.last_watched_at || ''))
    );
  }

  async function loadHistory() {
    try {
      const [res, onlineRes] = await Promise.all([
        movieApi.getMovies({
          library_id: 'all',
          category: '',
          scrape_status: 'all',
          only_watched: 'true',
          offset: '0',
          limit: '120',
        }),
        movieApi.getOnlineHistory(40).catch(() => ({ items: [] })),
      ]);
      continueList.value = mergeHistoryLists((res.movies || []) as MovieItem[], onlineRes.items || []);
    } catch {}
  }

  async function loadWatchlist() {
    try {
      const res = await movieApi.getWatchlist();
      watchlist.value = res.items || [];
    } catch {}
  }

  useInfiniteScroll(sentinelRef, () => !loading.value && hasMore.value, () => loadMovies(false));

  async function handleRescan(background: boolean = true) {
    scanning.value = true;
    try {
      const res: any = await movieApi.rescanMovies(undefined, background);
      if (res.queued) {
        deps.showToast('已加入「影视库扫描」后台任务', 'ok');
        deps.onOpenTasks();
        return;
      }
      deps.showToast(`影视库扫描完成：共 ${res.total_movies || 0} 部作品`, 'ok');
      await loadLibraries();
      await loadMovies(true);
    } catch (err: any) {
      deps.showToast('扫描失败: ' + err.message, 'error');
    } finally {
      scanning.value = false;
    }
  }

  async function handleBatchScrapeUnscraped() {
    try {
      await movieApi.scrapeBatch({ category: category.value, only_unscraped: true });
      deps.showToast('已发起「批量联网刮削未匹配影片」后台任务', 'ok');
      deps.onOpenTasks();
    } catch (err: any) {
      deps.showToast('发起批量刮削失败: ' + err.message, 'error');
    }
  }

  async function handleBackfillMetadata() {
    try {
      const res = await movieApi.backfillMetadata(false);
      if (!res.queued || !res.target_count) {
        deps.showToast('全部已刮削作品均已有地区信息，无需重复补全', 'info', 2800);
        return;
      }
      deps.showToast(`已发起「补全国家地区与系列合集」后台任务（${res.target_count} 部）`, 'ok');
      deps.onOpenTasks();
    } catch (err: any) {
      deps.showToast('发起补全任务失败: ' + err.message, 'error');
    }
  }

  async function handleBackfillSubtitles() {
    try {
      const res = await movieApi.backfillSubtitles(category.value);
      if (!res.queued || !res.target_count) {
        deps.showToast(res.message || '暂无需要补齐字幕的外语影片', 'info', 2800);
        return;
      }
      deps.showToast(`已发起「批量补齐外语片中文字幕」后台任务（${res.target_count} 部）`, 'ok');
      deps.onOpenTasks();
    } catch (err: any) {
      deps.showToast('发起字幕补齐失败: ' + err.message, 'error');
    }
  }

  async function handleBatchOrganizeJav() {
    try {
      await movieApi.organizeJavBatch({ only_unscraped: false });
      deps.showToast('已发起「JAV 影片批量归档整理」后台任务', 'ok');
      deps.onOpenTasks();
    } catch (err: any) {
      deps.showToast('发起 JAV 批量整理失败: ' + err.message, 'error');
    }
  }

  async function saveEditMovieLib(lid: string, payload: { label: string; root_path: string; category: string }) {
    try {
      await movieApi.updateMovieLibrary(lid, payload);
      deps.showToast('影视库配置已更新', 'ok');
      await loadLibraries();
      await loadMovies(true);
    } catch (err: any) {
      deps.showToast('更新影视库失败: ' + err.message, 'error');
    }
  }

  async function handleAddMovieLib(payload: { label: string; rootPath: string; category: string }) {
    try {
      await movieApi.addMovieLibrary(payload.label, payload.rootPath, payload.category);
      deps.showToast(`已添加影视库「${payload.label}」，正在扫描...`, 'ok');
      await handleRescan();
    } catch (err: any) {
      deps.showToast('添加失败: ' + err.message, 'error');
    }
  }

  async function handleDeleteMovieLib(lid: string) {
    if (!confirm('确认从影视墙移除此目录？（不删除硬盘文件）')) return;
    await movieApi.deleteMovieLibrary(lid);
    await loadLibraries();
    await loadMovies(true);
  }

  function selectAllSidebar() {
    activeSubPage.value = '';
    activeActorPage.value = '';
    actorReturnMovie.value = null;
    libraryId.value = 'all';
    category.value = '';
    collection.value = '';
    onlyWatched.value = false;
    onlyLiked.value = false;
    watchState.value = 'all';
    void loadMovies(true);
  }

  function resetFilters() {
    category.value = '';
    scrapeStatus.value = 'all';
    watchState.value = 'all';
    genre.value = '';
    year.value = '';
    decade.value = '';
    resolution.value = '';
    dynamicRange.value = '';
    audioSpec.value = '';
    country.value = '';
    collection.value = '';
    query.value = '';
    onlyWatched.value = false;
    onlyLiked.value = false;
    void loadMovies(true);
  }

  function toggleOnlyLiked() {
    activeSubPage.value = '';
    activeActorPage.value = '';
    actorReturnMovie.value = null;
    onlyLiked.value = !onlyLiked.value;
    if (onlyLiked.value) onlyWatched.value = false;
    void loadMovies(true);
  }

  function toggleOnlyWatched() {
    activeSubPage.value = '';
    activeActorPage.value = '';
    actorReturnMovie.value = null;
    onlyWatched.value = !onlyWatched.value;
    if (onlyWatched.value) onlyLiked.value = false;
    void loadMovies(true);
  }

  function restoreBrowseStateFromSession(): { savedScrollY: number; savedCount: number } {
    let savedScrollY = 0;
    let savedCount = 40;
    try {
      const raw = sessionStorage.getItem(MOVIES_BROWSE_STATE_KEY);
      if (raw) {
        const st = JSON.parse(raw);
        if (st && typeof st === 'object') {
          if (typeof st.libraryId === 'string') libraryId.value = st.libraryId;
          if (typeof st.category === 'string') category.value = st.category;
          if (typeof st.collection === 'string') collection.value = st.collection;
          if (typeof st.scrapeStatus === 'string') scrapeStatus.value = st.scrapeStatus;
          if (typeof st.watchState === 'string') watchState.value = st.watchState;
          if (typeof st.sortBy === 'string') sortBy.value = st.sortBy;
          if (typeof st.genre === 'string') genre.value = st.genre;
          if (typeof st.year === 'string') year.value = st.year;
          if (typeof st.decade === 'string') decade.value = st.decade;
          if (typeof st.resolution === 'string') resolution.value = st.resolution;
          if (typeof st.dynamicRange === 'string') dynamicRange.value = st.dynamicRange;
          if (typeof st.audioSpec === 'string') audioSpec.value = st.audioSpec;
          if (typeof st.country === 'string') country.value = st.country;
          if (typeof st.query === 'string') query.value = st.query;
          if (typeof st.onlyWatched === 'boolean') onlyWatched.value = st.onlyWatched;
          if (typeof st.onlyLiked === 'boolean') onlyLiked.value = st.onlyLiked;
          if (typeof st.loadedCount === 'number' && st.loadedCount > 40) savedCount = st.loadedCount;
          if (typeof st.scrollY === 'number' && st.scrollY > 0) savedScrollY = st.scrollY;
        }
      }
    } catch {}
    return { savedScrollY, savedCount };
  }

  function setupWallLifecycle(hooks: {
    loadPlaylist: () => Promise<void>;
    loadDownloads: () => Promise<void>;
    restoreRouteFromHash: () => Promise<boolean>;
    markRouteSyncReady: () => void;
    onMoviesRouteChange: () => void;
    mountStageListeners: () => void;
    unmountStageListeners: () => void;
    stopDownloadPolling: () => void;
    stopProgressTicker: () => void;
  }) {
    let movieScrollTimer: number | null = null;
    const onScroll = () => {
      if (deps.activeMovie.value || activeActorPage.value) return;
      if (movieScrollTimer !== null) return;
      movieScrollTimer = window.setTimeout(() => {
        movieScrollTimer = null;
        saveMoviesBrowseState();
      }, 180);
    };

    const mount = async () => {
      hooks.mountStageListeners();
      window.addEventListener('scroll', onScroll, { passive: true });
      window.addEventListener('beforeunload', saveMoviesBrowseState);
      window.addEventListener('hashchange', hooks.onMoviesRouteChange);
      window.addEventListener('popstate', hooks.onMoviesRouteChange);
      await Promise.all([loadLibraries(), hooks.loadPlaylist(), hooks.loadDownloads(), loadWatchlist()]);
      const restoredDirect = await hooks.restoreRouteFromHash();
      const { savedScrollY, savedCount } = restoredDirect ? { savedScrollY: 0, savedCount: 40 } : restoreBrowseStateFromSession();
      hooks.markRouteSyncReady();
      await loadMovies(true, savedCount);
      while (!restoredDirect && movies.value.length < savedCount && hasMore.value) {
        const beforeLen = movies.value.length;
        await loadMovies(false);
        if (movies.value.length <= beforeLen) break;
      }
      await loadHistory();
      if (!restoredDirect && savedScrollY > 0) {
        await nextTick();
        window.scrollTo({ top: savedScrollY, behavior: 'instant' as ScrollBehavior });
        window.setTimeout(() => window.scrollTo({ top: savedScrollY, behavior: 'instant' as ScrollBehavior }), 100);
      }
    };

    const unmount = () => {
      saveMoviesBrowseState();
      hooks.stopDownloadPolling();
      if (movieScrollTimer !== null) {
        clearTimeout(movieScrollTimer);
        movieScrollTimer = null;
      }
      hooks.unmountStageListeners();
      window.removeEventListener('scroll', onScroll);
      window.removeEventListener('beforeunload', saveMoviesBrowseState);
      window.removeEventListener('hashchange', hooks.onMoviesRouteChange);
      window.removeEventListener('popstate', hooks.onMoviesRouteChange);
      hooks.stopProgressTicker();
    };

    return { mount, unmount };
  }

  return {
    libraries, movies, continueList, genres, years, countries, collections,
    categoryCounts, totalAll, totalFiltered, likedCount, browseScrollY,
    activeActorPage, actorReturnMovie, activeSubPage, watchlist,
    collectionMissing, collectionMissingLoading, libraryId, category, groupBy,
    cardDensity, coverOrientation, scrapeStatus, watchState, sortBy, genre, year, decade,
    resolution, dynamicRange, audioSpec, country, collection, query,
    onlyWatched, onlyLiked, offset, hasMore, loading, scanning, sentinelRef,
    posterBump, showLibModal, organizingId, scrapingId, activeActor,
    actorMovies, actorMoviesLoading,
    loadLibraries, loadMovies, loadHistory, loadWatchlist, handleRescan,
    handleBatchScrapeUnscraped, handleBackfillMetadata, handleBackfillSubtitles, handleBatchOrganizeJav,
    saveEditMovieLib, handleAddMovieLib, handleDeleteMovieLib,
    selectAllSidebar, resetFilters, toggleOnlyLiked, toggleOnlyWatched,
    saveMoviesBrowseState, restoreBrowseStateFromSession, setupWallLifecycle,
  };
}

import { ref, type Ref } from 'vue';
import { api } from '@/api/client';
import { movieApi } from '@/api/movieApi';
import { pickBestTorrent } from '@/components/movies/torrentSmartPick';
import type { DiscoverItem, DownloadRaceItem, MovieDownloadItem, MovieItem, MovieLibrary } from '@/types';

export interface WallDownloadFilterState {
  category: string;
  libraryId: string;
  libraries: MovieLibrary[];
  query: string;
  onlyWatched: boolean;
  onlyLiked: boolean;
  watchState: string;
  scrapeStatus: string;
  collection: string;
  genre: string;
  year: string;
  decade: string;
  resolution: string;
  dynamicRange: string;
  audioSpec: string;
  country: string;
}

function normPath(raw?: string): string {
  return String(raw || '').trim().replace(/\\/g, '/').replace(/\/+$/, '').toLowerCase();
}

function hasNarrowWallFilters(f: WallDownloadFilterState): boolean {
  return Boolean(
    f.onlyWatched
    || f.onlyLiked
    || f.watchState === 'watched'
    || f.scrapeStatus === 'scraped'
    || f.collection
    || f.genre
    || f.year
    || f.decade
    || f.resolution
    || f.dynamicRange
    || f.audioSpec
    || f.country
  );
}

function matchesLibraryFilter(itemCat: string, itemLibId: string | undefined, saveDir: string | undefined, f: WallDownloadFilterState): boolean {
  if (!f.libraryId || f.libraryId === 'all') return true;
  if (itemLibId) return itemLibId === f.libraryId;
  const lib = f.libraries.find((l) => l.library_id === f.libraryId);
  if (!lib) return true;
  const sNorm = normPath(saveDir);
  const rNorm = normPath(lib.root_path);
  if (sNorm && rNorm) return sNorm === rNorm || sNorm.startsWith(`${rNorm}/`);
  return itemCat === String(lib.category || 'movie').toLowerCase();
}

export function filterDownloadsForWall(items: MovieDownloadItem[], f: WallDownloadFilterState): MovieDownloadItem[] {
  if (!items.length || hasNarrowWallFilters(f)) return [];
  const catFilter = f.category.trim().toLowerCase();
  const qFilter = f.query.trim().toLowerCase();
  return items.filter((dl) => {
    if (dl.status === 'queued') return false;
    const dlCat = String(dl.category || 'movie').toLowerCase();
    if (catFilter && dlCat !== catFilter) return false;
    if (!matchesLibraryFilter(dlCat, dl.library_id, dl.save_dir, f)) return false;
    if (qFilter) {
      const hay = `${dl.title || ''} ${dl.original_title || ''}`.toLowerCase();
      if (!hay.includes(qFilter)) return false;
    }
    return true;
  });
}

export function filterRacesForWall(races: DownloadRaceItem[], f: WallDownloadFilterState): DownloadRaceItem[] {
  if (!races.length || hasNarrowWallFilters(f)) return [];
  const catFilter = f.category.trim().toLowerCase();
  const qFilter = f.query.trim().toLowerCase();
  const lib = f.libraryId && f.libraryId !== 'all' ? f.libraries.find((l) => l.library_id === f.libraryId) : undefined;
  return races.filter((r) => {
    const rCat = String(r.category || 'movie').toLowerCase();
    if (catFilter && rCat !== catFilter) return false;
    if (lib && rCat !== String(lib.category || 'movie').toLowerCase()) return false;
    if (qFilter) {
      const hay = `${r.title || ''} ${r.original_title || ''}`.toLowerCase();
      if (!hay.includes(qFilter)) return false;
    }
    return true;
  });
}

export interface DownloadsDeps {
  hideJav: Ref<boolean>;
  showToast: (msg: string, kind?: 'ok' | 'error' | 'info' | 'warn', durationMs?: number) => void;
  loadLibraries: () => Promise<void>;
  loadMovies: (reset?: boolean) => Promise<void>;
  applyUpdatedMovieToLists: (updated: MovieItem) => void;
}

export function useCinemaDownloads(deps: DownloadsDeps) {
  const downloadingItems = ref<MovieDownloadItem[]>([]);
  const downloadRaces = ref<DownloadRaceItem[]>([]);
  const showReplaceModal = ref(false);
  const replaceTarget = ref<MovieItem | null>(null);
  const missingDlBusy = ref('');
  let dlPollTimer: number | null = null;

  function stopDownloadPolling() {
    if (dlPollTimer !== null) {
      clearInterval(dlPollTimer);
      dlPollTimer = null;
    }
  }

  async function handleRescanDownloads() {
    try {
      const syncRes = await movieApi.completeSyncDownloads();
      await deps.loadLibraries();
      await deps.loadMovies(true);
      await loadDownloads();
      if (syncRes?.auto_scraped?.length) {
        deps.showToast(`✨ 已入库并自动刮削：${syncRes.auto_scraped.slice(0, 3).join('、')}`, 'ok', 4200);
      }
    } catch {}
  }

  async function loadDownloads() {
    try {
      const prevDownloading = new Set(downloadingItems.value.filter((d) => d.status === 'downloading').map((d) => d.id));
      const prevRacing = new Set(downloadRaces.value.filter((r) => r.status === 'racing').map((r) => r.race_id));
      const [dlRes, raceRes] = await Promise.all([
        movieApi.getDownloads(),
        movieApi.getDownloadRaces(true).catch(() => ({ items: [] as DownloadRaceItem[] })),
      ]);
      const list = dlRes.items || [];
      const races = raceRes.items || [];
      downloadingItems.value = list;
      downloadRaces.value = races;

      const newlyCompleted = list.filter((d) => d.status === 'completed' && prevDownloading.has(d.id));
      if (newlyCompleted.length) {
        deps.showToast(`✅「${newlyCompleted[0].title}」已下载完成，正在扫描入库...`, 'ok', 4000);
        void handleRescanDownloads();
      }
      const newlyReplaced = races.filter((r) => r.status === 'replaced' && prevRacing.has(r.race_id));
      if (newlyReplaced.length) {
        deps.showToast(`🔄「${newlyReplaced[0].title}」已完成洗版替换（旧文件已备份）`, 'ok', 4500);
        void deps.loadMovies(true);
      }
      const newlyReadyReplace = races.filter((r) => r.status === 'ready_to_replace' && prevRacing.has(r.race_id));
      if (newlyReadyReplace.length) {
        deps.showToast(`🏆「${newlyReadyReplace[0].title}」新片源已就绪，请在影视墙顶部点击确认替换原片`, 'ok', 5000);
      }

      const hasActive = list.some((d) => d.status === 'downloading') || races.some((r) => r.status === 'racing');
      if (hasActive && dlPollTimer === null) {
        dlPollTimer = window.setInterval(() => { void loadDownloads(); }, 4000);
      } else if (!hasActive) {
        stopDownloadPolling();
      }
    } catch {}
  }

  function openReplaceModal(m: MovieItem) {
    replaceTarget.value = m;
    showReplaceModal.value = true;
  }

  function onRaceStarted(race: DownloadRaceItem) {
    downloadRaces.value = [race, ...downloadRaces.value.filter((r) => r.race_id !== race.race_id)];
    void loadDownloads();
  }

  async function handleKeepRaceWinner(raceId: string, gid: string) {
    try {
      const res = await movieApi.keepRaceWinner(raceId, gid, true);
      if (res.race) downloadRaces.value = downloadRaces.value.map((r) => (r.race_id === raceId ? res.race : r));
      deps.showToast('🏆 已保留所选高速任务并删除其余并发竞争任务', 'ok', 2800);
    } catch (err: any) {
      deps.showToast('操作失败: ' + err.message, 'error');
    }
  }

  async function handleSwitchRaceSource(raceId: string, gid: string) {
    try {
      const res = await movieApi.switchRaceSource(raceId, gid);
      if (res.race) downloadRaces.value = downloadRaces.value.map((r) => (r.race_id === raceId ? res.race : r));
      deps.showToast('⚡ 已放弃慢速链接并切换至下一条备用片源', 'ok', 2800);
    } catch (err: any) {
      deps.showToast('切换备用源失败: ' + err.message, 'warn');
    }
  }

  async function handleApplyRaceReplacement(raceId: string, gid: string = '') {
    if (!confirm('确认将已下载完成的新片源替换本地影片？旧视频文件将自动安全移动到 replaced_backup/ 目录，海报、NFO 和观影进度均会保留。')) {
      return;
    }
    try {
      const res = await movieApi.applyRaceReplacement(raceId, gid);
      if (res.race) downloadRaces.value = downloadRaces.value.map((r) => (r.race_id === raceId ? res.race : r));
      if (res.movie) deps.applyUpdatedMovieToLists(res.movie);
      deps.showToast(`🎉 洗版替换完成！旧片已安全备份至 ${res.backup_dir || 'replaced_backup'}`, 'ok', 4500);
    } catch (err: any) {
      deps.showToast('替换本地影片失败: ' + err.message, 'error');
    }
  }

  async function handleCancelRace(raceId: string) {
    try {
      await movieApi.cancelDownloadRace(raceId, true);
      downloadRaces.value = downloadRaces.value.filter((r) => r.race_id !== raceId);
      deps.showToast('已关闭并清理该竞速任务', 'info', 2200);
    } catch (err: any) {
      deps.showToast('取消竞速失败: ' + err.message, 'error');
    }
  }

  async function handleRemoveDownload(dlId: string) {
    try {
      const res = await movieApi.removeDownload(dlId);
      downloadingItems.value = res.items || [];
    } catch {}
  }

  async function smartDownloadMissingPart(part: DiscoverItem) {
    missingDlBusy.value = `${part.tmdb_id}`;
    try {
      const q = `${part.original_title || part.title} ${part.year || ''}`.trim();
      const res = await api.hubSearch({ query: q, type: 'movie', chinese: true, min_seeds: 1, sort: 'smart' });
      const picked = pickBestTorrent(res.results || [], { preferChinese: true });
      if (!picked) {
        deps.showToast(`暂未自动搜到「${part.title}」的健康片源，建议到聚合中心手动检索`, 'warn', 3200);
        return;
      }
      const pathsRes = await api.hubPaths();
      const firstDir = (pathsRes.paths || []).find((p: any) => !deps.hideJav.value || !/jav|番号/i.test(String(p.label || p.path || '')))?.path || '';
      const dlRes = await api.hubDownload({
        magnet: picked.item.magnet,
        title: picked.item.title || part.title,
        dir: firstDir,
        torrent_url: picked.item.torrent_url || '',
        type: 'movie',
        size: picked.item.size || '',
        seeders: picked.item.seeders || 0,
        resolution: picked.item.resolution || '',
        source: picked.item.source || '',
        hash: picked.item.hash || '',
        tags: picked.item.tags || [],
        record_history: true,
      });
      if (!dlRes.success) throw new Error(dlRes.error || '添加下载失败');
      await movieApi.trackDownload({
        title: part.title,
        original_title: part.original_title || '',
        poster_url: part.poster_url || '',
        year: part.year || '',
        category: 'movie',
        gid: String(dlRes.gid || ''),
        info_hash: String(picked.item.hash || ''),
        save_dir: firstDir,
        client: 'aria2',
        status: 'downloading',
        progress: 0,
        size_total: picked.item.size || '',
        speed_str: '已推入 Aria2',
      });
      await loadDownloads();
      deps.showToast(`🎯 已智能选优补齐下载「${part.title}」（${picked.reasons.join(' · ') || '最佳种源'}）`, 'ok', 3800);
    } catch (err: any) {
      deps.showToast('补全下载失败: ' + err.message, 'error');
    } finally {
      missingDlBusy.value = '';
    }
  }

  async function addMissingPartToWatchlist(part: DiscoverItem, watchlistRef: Ref<any[]>) {
    try {
      const res = await movieApi.addWatchlist({
        tmdb_id: part.tmdb_id,
        media_type: part.media_type || 'movie',
        title: part.title,
        original_title: part.original_title || '',
        year: part.year || '',
        rating: part.rating || 0,
        poster_url: part.poster_url || '',
        overview: part.overview || '',
      });
      watchlistRef.value = res.items || [];
      part.in_watchlist = true;
      deps.showToast(`📌 已将缺片「${part.title}」加入想看清单`, 'ok', 2200);
    } catch (err: any) {
      deps.showToast('加入想看失败: ' + err.message, 'error');
    }
  }

  return {
    downloadingItems, downloadRaces, showReplaceModal, replaceTarget, missingDlBusy,
    stopDownloadPolling, loadDownloads, openReplaceModal, onRaceStarted,
    handleKeepRaceWinner, handleSwitchRaceSource, handleApplyRaceReplacement,
    handleCancelRace, handleRemoveDownload, handleRescanDownloads,
    smartDownloadMissingPart, addMissingPartToWatchlist,
  };
}

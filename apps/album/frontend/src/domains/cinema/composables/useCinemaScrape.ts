import { ref, type Ref } from 'vue';
import { movieApi } from '@/api/movieApi';
import { categoryLabel } from '@/components/movies/movieUtils';
import type { MovieCandidate, MovieItem } from '@/types';

export interface ScrapeDeps {
  hideJav: Ref<boolean>;
  movies: Ref<MovieItem[]>;
  continueList: Ref<MovieItem[]>;
  actorMovies: Ref<MovieItem[]>;
  activeMovie: Ref<MovieItem | null>;
  isPlaying: Ref<boolean>;
  onlyLiked: Ref<boolean>;
  likedCount: Ref<number>;
  posterBump: Ref<Record<number, number>>;
  scrapingId: Ref<number | null>;
  organizingId: Ref<number | null>;
  loadLibraries: () => Promise<void>;
  loadMovies: (reset?: boolean) => Promise<void>;
  stopProgressTicker: () => void;
  showToast: (msg: string, kind?: 'ok' | 'error' | 'info' | 'warn', durationMs?: number) => void;
}

export function useCinemaScrape(deps: ScrapeDeps) {
  const showMatchModal = ref(false);
  const matchTarget = ref<MovieItem | null>(null);
  const matchQuery = ref('');
  const matchYear = ref('');
  const matchSource = ref('auto');
  const matchLoading = ref(false);
  const matchApplying = ref(false);
  const matchHasSearched = ref(false);
  const matchFromCache = ref(false);
  const matchCandidates = ref<MovieCandidate[]>([]);
  const matchHistory = ref<any[]>([]);

  const showMergeModal = ref(false);
  const mergePrimary = ref<MovieItem | null>(null);
  const mergeBusy = ref(false);
  const mergeCandidatesPool = ref<MovieItem[]>([]);

  function applyUpdatedMovieToLists(updated: MovieItem) {
    deps.posterBump.value = { ...deps.posterBump.value, [updated.movie_id]: Date.now() };
    const idx = deps.movies.value.findIndex((x) => x.movie_id === updated.movie_id);
    if (idx >= 0) deps.movies.value[idx] = updated;
    const cIdx = deps.continueList.value.findIndex((x) => x.movie_id === updated.movie_id);
    if (cIdx >= 0) deps.continueList.value[cIdx] = updated;
    const aIdx = deps.actorMovies.value.findIndex((x) => x.movie_id === updated.movie_id);
    if (aIdx >= 0) deps.actorMovies.value[aIdx] = updated;
    if (deps.activeMovie.value?.movie_id === updated.movie_id) deps.activeMovie.value = updated;
  }

  async function loadMatchHistory(movieId: number) {
    try {
      const [forMovie, recent] = await Promise.all([
        movieApi.getScrapeHistory({ movie_id: movieId, limit: 10 }),
        movieApi.getScrapeHistory({ limit: 12 }),
      ]);
      const seen = new Set<number>();
      const merged: any[] = [];
      for (const h of [...(forMovie.items || []), ...(recent.items || [])]) {
        if (!seen.has(h.history_id)) {
          seen.add(h.history_id);
          merged.push(h);
        }
      }
      matchHistory.value = merged.slice(0, 14);
    } catch {
      matchHistory.value = [];
    }
  }

  function openManualMatch(m: MovieItem) {
    matchTarget.value = m;
    matchQuery.value = m.title || '';
    matchYear.value = m.year || '';
    matchSource.value = !deps.hideJav.value && m.category === 'jav' ? 'jav' : 'auto';
    matchCandidates.value = [];
    matchHasSearched.value = false;
    matchFromCache.value = false;
    showMatchModal.value = true;
    void loadMatchHistory(m.movie_id);
  }

  async function handleOrganizeJav(m: MovieItem) {
    deps.organizingId.value = m.movie_id;
    deps.showToast(`正在按番号整理「${m.title}」并生成双规格封面/NFO...`, 'info');
    try {
      const res = await movieApi.organizeJav(m.movie_id);
      if (res.movie) applyUpdatedMovieToLists(res.movie);
      deps.showToast(`整理完成：${res.organize?.code} → ${res.organize?.target_dir}`, 'ok', 4000);
    } catch (err: any) {
      deps.showToast('JAV 单部整理失败: ' + err.message, 'error');
    } finally {
      deps.organizingId.value = null;
    }
  }

  async function handleAutoScrape(m: MovieItem) {
    deps.scrapingId.value = m.movie_id;
    deps.showToast(`正在为「${m.title}」联网单部刮削...`, 'info');
    try {
      const res = await movieApi.scrapeMovie(m.movie_id, { mode: 'auto' });
      if (res.movie) applyUpdatedMovieToLists(res.movie);
      deps.showToast(`「${res.movie?.title || m.title}」单部刮削完成并写入 NFO/海报`, 'ok');
    } catch (err: any) {
      deps.showToast(`自动刮削未匹配: ${err.message} — 正在打开手动搜索...`, 'warn', 3500);
      openManualMatch(m);
    } finally {
      deps.scrapingId.value = null;
    }
  }

  function loadHistoryMatchItem(item: any) {
    matchQuery.value = item.query || item.matched_title || matchQuery.value;
    matchYear.value = item.year || '';
    if (item.source && (!deps.hideJav.value || item.source !== 'jav')) {
      matchSource.value =
        ['tmdb', 'bangumi', 'douban', 'tvmaze', 'itunes', 'jikan'].includes(item.source) ? item.source : 'auto';
    }
    if (Array.isArray(item.candidates) && item.candidates.length) {
      matchCandidates.value = item.candidates;
      matchHasSearched.value = true;
      matchFromCache.value = true;
      deps.showToast(`💾 已从数据库历史载入「${item.matched_title || item.query}」的 ${item.candidates.length} 条候选`, 'info', 2200);
    }
  }

  async function searchMatchCandidates(refresh: boolean = false) {
    if (!matchTarget.value || !matchQuery.value.trim()) return;
    matchLoading.value = true;
    matchHasSearched.value = true;
    try {
      const res = await movieApi.getMovieCandidates(
        matchTarget.value.movie_id,
        matchQuery.value.trim(),
        matchYear.value.trim(),
        matchSource.value,
        refresh,
      );
      matchCandidates.value = res.items || [];
      matchFromCache.value = Boolean(res.from_cache);
      void loadMatchHistory(matchTarget.value.movie_id);
    } catch (err: any) {
      deps.showToast('搜索网络候选失败: ' + err.message, 'error');
    } finally {
      matchLoading.value = false;
    }
  }

  async function applyMatchCandidate(cand: MovieCandidate) {
    if (!matchTarget.value) return;
    matchApplying.value = true;
    try {
      const res = await movieApi.scrapeMovie(matchTarget.value.movie_id, { mode: 'apply', candidate: cand });
      if (res.movie) applyUpdatedMovieToLists(res.movie);
      deps.showToast(`已成功匹配「${res.movie?.title || cand.title}」并更新 NFO 与海报`, 'ok');
      showMatchModal.value = false;
    } catch (err: any) {
      deps.showToast('应用匹配结果失败: ' + err.message, 'error');
    } finally {
      matchApplying.value = false;
    }
  }

  async function handleSetMovieCategory(m: MovieItem, newCat: string) {
    try {
      const res = await movieApi.setMovieCategory(m.movie_id, newCat);
      if (res.movie) applyUpdatedMovieToLists(res.movie);
      deps.showToast(`已标记为「${categoryLabel(newCat)}」`, 'ok');
    } catch (err: any) {
      deps.showToast('标记分类失败: ' + err.message, 'error');
    }
  }

  async function handleSetMarks(
    m: MovieItem,
    payload: { liked?: boolean; watched?: boolean; user_rating?: number },
  ) {
    try {
      const prevLiked = Boolean(m.liked);
      const res = await movieApi.setMovieMarks(m.movie_id, payload);
      if (res.movie) {
        applyUpdatedMovieToLists(res.movie);
        if (payload.liked !== undefined && payload.liked !== prevLiked) {
          deps.likedCount.value = Math.max(0, deps.likedCount.value + (payload.liked ? 1 : -1));
          if (deps.onlyLiked.value && !payload.liked) {
            deps.movies.value = deps.movies.value.filter((x) => x.movie_id !== m.movie_id);
          }
        }
      }
      if (payload.liked !== undefined) deps.showToast(payload.liked ? '❤️ 已加入喜欢 / 收藏' : '已取消喜欢', 'ok', 1800);
      else if (payload.watched !== undefined) deps.showToast(payload.watched ? '✅ 已标记为已观看' : '已取消已观看标记', 'ok', 1800);
      else if (payload.user_rating !== undefined) {
        deps.showToast(payload.user_rating > 0 ? `⭐ 已评分：${payload.user_rating} 分` : '已清除个人评分', 'ok', 1800);
      }
    } catch (err: any) {
      deps.showToast('更新标记失败: ' + err.message, 'error');
    }
  }

  async function handleClearScrape(m: MovieItem) {
    if (!confirm(`确认清理「${m.title}」已刮削的错误信息？\n将会删除 NFO 与错误海报并恢复为视频原始文件名信息（保留原视频、喜欢/评分与观看记录）。`)) {
      return;
    }
    try {
      const res = await movieApi.clearScrapeMetadata(m.movie_id, true);
      if (res.movie) applyUpdatedMovieToLists(res.movie);
      deps.showToast(`已清理误刮削信息，恢复原始片名「${res.movie?.title || ''}」`, 'ok', 3200);
    } catch (err: any) {
      deps.showToast('清理刮削信息失败: ' + err.message, 'error');
    }
  }

  async function handleCleanFilenames(m: MovieItem) {
    try {
      const res = await movieApi.cleanMovieFilenames(m.movie_id);
      if (res.movie) applyUpdatedMovieToLists(res.movie);
      deps.showToast(res.renamed_count > 0 ? `已去除广告前缀并规范重命名 ${res.renamed_count} 个视频文件` : '当前视频文件名已规范，无需修改', res.renamed_count > 0 ? 'ok' : 'info', 2500);
    } catch (err: any) {
      deps.showToast('清理文件名失败: ' + err.message, 'error');
    }
  }

  async function handleDeleteMovie(m: MovieItem, deleteFiles: boolean) {
    const warnText = deleteFiles
      ? `⚠️ 危险操作：确认彻底删除「${m.title}」的硬盘目录与所有视频文件？\n路径：${m.folder_path}`
      : `确认仅从影视墙列表移除「${m.title}」？（保留硬盘文件）`;
    if (!confirm(warnText)) return;
    try {
      await movieApi.deleteMovie(m.movie_id, deleteFiles);
      deps.movies.value = deps.movies.value.filter((x) => x.movie_id !== m.movie_id);
      deps.continueList.value = deps.continueList.value.filter((x) => x.movie_id !== m.movie_id);
      if (deps.activeMovie.value?.movie_id === m.movie_id) {
        deps.stopProgressTicker();
        deps.activeMovie.value = null;
        deps.isPlaying.value = false;
      }
      await deps.loadLibraries();
      deps.showToast(deleteFiles ? `已彻底删除「${m.title}」硬盘文件` : `已从列表移除「${m.title}」`, 'ok');
    } catch (err: any) {
      deps.showToast('删除失败: ' + err.message, 'error');
    }
  }

  async function openMergeModal(m: MovieItem) {
    mergePrimary.value = m;
    showMergeModal.value = true;
    try {
      const res = await movieApi.getMovies({ library_id: m.library_id, limit: '300' });
      mergeCandidatesPool.value = res.movies || [];
    } catch {
      mergeCandidatesPool.value = deps.movies.value;
    }
  }

  async function confirmMergeMovies(secondaryIds: number[]) {
    if (!mergePrimary.value || !secondaryIds.length) return;
    mergeBusy.value = true;
    try {
      const res = await movieApi.mergeMovies(mergePrimary.value.movie_id, secondaryIds);
      showMergeModal.value = false;
      if (res.movie) {
        deps.activeMovie.value = res.movie;
        applyUpdatedMovieToLists(res.movie);
      }
      await deps.loadLibraries();
      await deps.loadMovies(true);
      deps.showToast(`✅ 已成功合并 ${secondaryIds.length} 个目录为同一多季剧集`, 'ok', 3200);
    } catch (err: any) {
      deps.showToast('合并目录失败: ' + err.message, 'error');
    } finally {
      mergeBusy.value = false;
    }
  }

  async function handleUnmergeMovie(m: MovieItem) {
    if (!confirm(`确认解除「${m.title}」的跨目录合并并恢复为独立作品卡片？`)) return;
    try {
      await movieApi.unmergeMovie(m.movie_id);
      await deps.loadLibraries();
      await deps.loadMovies(true);
      const refreshed = await movieApi.getMovie(m.movie_id);
      if (refreshed?.movie) deps.activeMovie.value = refreshed.movie;
      deps.showToast('已解除跨目录合并并刷新剧集', 'ok', 2600);
    } catch (err: any) {
      deps.showToast('解除合并失败: ' + err.message, 'error');
    }
  }

  return {
    showMatchModal, matchTarget, matchQuery, matchYear, matchSource,
    matchLoading, matchApplying, matchHasSearched, matchFromCache,
    matchCandidates, matchHistory, showMergeModal, mergePrimary,
    mergeBusy, mergeCandidatesPool,
    applyUpdatedMovieToLists, handleOrganizeJav, handleAutoScrape,
    openManualMatch, loadHistoryMatchItem, searchMatchCandidates,
    applyMatchCandidate, handleSetMovieCategory, handleSetMarks,
    handleClearScrape, handleCleanFilenames, handleDeleteMovie,
    openMergeModal, confirmMergeMovies, handleUnmergeMovie,
  };
}

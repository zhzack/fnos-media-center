import { computed, ref, type Ref } from 'vue';
import { movieApi } from '@/api/movieApi';
import { categoryLabel } from '@/components/movies/movieUtils';
import { useSettings } from '@/composables/useSettings';
import {
  enrichCandidateInBrowser,
  fetchCandidateAssetsInBrowser,
  isSourceBrowserSupported,
  searchCandidatesInBrowser,
} from '@/domains/cinema/clientScraper';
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
  const { appSettings, loadAppSettings, saveAppSettings } = useSettings();
  const clientScrapeMode = computed(() => Boolean(appSettings.value.client_scrape_enabled));

  const showMatchModal = ref(false);
  const matchTarget = ref<MovieItem | null>(null);
  const matchQuery = ref('');
  const matchYear = ref('');
  const matchSource = ref('auto');
  const matchLoading = ref(false);
  const matchApplying = ref(false);
  const matchHasSearched = ref(false);
  const matchFromCache = ref(false);
  const matchViaClient = ref(false);
  const matchCandidates = ref<MovieCandidate[]>([]);
  const matchHistory = ref<any[]>([]);

  const clientBatch = ref({
    running: false,
    processed: 0,
    total: 0,
    ok: 0,
    failed: 0,
    skipped: 0,
    currentTitle: '',
  });
  let clientBatchAbort: AbortController | null = null;

  const showMergeModal = ref(false);
  const mergePrimary = ref<MovieItem | null>(null);
  const mergeBusy = ref(false);
  const mergeCandidatesPool = ref<MovieItem[]>([]);

  async function setClientScrapeMode(enabled: boolean) {
    appSettings.value = { ...appSettings.value, client_scrape_enabled: enabled };
    try {
      await saveAppSettings({ client_scrape_enabled: enabled });
      deps.showToast(
        enabled
          ? '🌐 已开启「本机浏览器网络刮削」（TMDB / Bangumi / TVMaze / Jikan 将走当前设备网络）'
          : '已切换回 NAS 服务端刮削模式',
        'info',
        2600,
      );
    } catch {
      deps.showToast(
        enabled ? '🌐 本次会话已启用本机浏览器刮削' : '已切换回 NAS 服务端刮削模式',
        'info',
        2200,
      );
    }
  }

  function rawHintForMovie(m: MovieItem): string {
    const vp = m.videos?.[0]?.name || '';
    const folderName = (m.folder_path || '').replace(/\\/g, '/').split('/').pop() || '';
    const raw = (vp && vp.replace(/\.[^.]+$/, '')) || folderName;
    return raw.replace(/^(?:www\.)?[A-Za-z0-9.-]+@/, '').trim();
  }

  function pickSafeCandidate(
    items: MovieCandidate[],
    opts: { targetYear?: string; mediaHint?: string; episodeCount?: number; requirePoster?: boolean } = {},
  ): MovieCandidate | null {
    const ty = (opts.targetYear || '').trim().slice(0, 4);
    const hint = (opts.mediaHint || '').trim().toLowerCase();
    const epCnt = Number(opts.episodeCount || 1);
    for (const c of items || []) {
      if (opts.requirePoster && !c.poster_url) continue;
      if (hint === 'movie' && epCnt <= 1 && String(c.media_type || '').toLowerCase() === 'tv') continue;
      const cy = String(c.year || '').trim().slice(0, 4);
      if (/^\d{4}$/.test(ty) && /^\d{4}$/.test(cy) && Math.abs(Number(cy) - Number(ty)) >= 3) continue;
      if (c.match_score !== undefined && Number(c.match_score) < 58) continue;
      return c;
    }
    return null;
  }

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
    matchViaClient.value = false;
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

  async function applyCandidateWithClientNetwork(
    m: MovieItem,
    cand: MovieCandidate,
    opts: { signal?: AbortSignal } = {},
  ) {
    const cfg = await loadAppSettings();
    const tmdbKey = String(cfg.tmdb_api_key || '').trim();
    const { candidate: enriched } = await enrichCandidateInBrowser(cand, tmdbKey, opts.signal);
    const clientAssets = await fetchCandidateAssetsInBrowser(enriched, {
      includeSeasons: enriched.media_type === 'tv',
      signal: opts.signal,
    });
    return movieApi.scrapeMovie(m.movie_id, {
      mode: 'apply',
      query: m.title || '',
      year: enriched.year || m.year || '',
      source: enriched.source || 'auto',
      candidate: enriched,
      skip_enrich: true,
      client_assets: clientAssets,
    });
  }

  async function handleAutoScrape(m: MovieItem) {
    deps.scrapingId.value = m.movie_id;
    const useClient = clientScrapeMode.value && m.category !== 'jav';
    deps.showToast(
      useClient
        ? `🌐 正在用本机浏览器网络为「${m.title}」单部刮削...`
        : `正在为「${m.title}」联网单部刮削...`,
      'info',
    );
    try {
      if (useClient) {
        const cfg = await loadAppSettings();
        const hintQuery = m.has_nfo ? rawHintForMovie(m) || m.title : m.title || rawHintForMovie(m);
        const searched = await searchCandidatesInBrowser(hintQuery, {
          tmdbApiKey: cfg.tmdb_api_key,
          mediaHint: m.category || '',
          yearHint: m.has_nfo ? '' : (m.year || ''),
          episodeCount: Number(m.episode_count || 1),
          source: 'auto',
        });
        if (!searched.items.length) {
          throw new Error(
            searched.warnings[0] || `本机网络未匹配到「${hintQuery}」`,
          );
        }
        const res = await applyCandidateWithClientNetwork(m, searched.items[0]);
        if (res.movie) applyUpdatedMovieToLists(res.movie);
        deps.showToast(`🌐 「${res.movie?.title || m.title}」本机网络刮削完成并写入 NFO/海报`, 'ok');
        return;
      }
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
    matchViaClient.value = false;
    try {
      const target = matchTarget.value;
      const shouldTryBrowser = clientScrapeMode.value && isSourceBrowserSupported(matchSource.value);
      if (shouldTryBrowser) {
        const cfg = await loadAppSettings();
        const res = await searchCandidatesInBrowser(matchQuery.value.trim(), {
          tmdbApiKey: cfg.tmdb_api_key,
          year: matchYear.value.trim(),
          source: matchSource.value,
          mediaHint: target.category || '',
          yearHint: target.has_nfo ? '' : (target.year || ''),
          episodeCount: Number(target.episode_count || 1),
        });
        if (res.warnings.length) {
          deps.showToast(res.warnings[0], 'info', 2800);
        }
        if (!res.fallbackRecommended) {
          matchCandidates.value = res.items;
          matchFromCache.value = false;
          matchViaClient.value = true;
          return;
        }
      }
      const res = await movieApi.getMovieCandidates(
        target.movie_id,
        matchQuery.value.trim(),
        matchYear.value.trim(),
        matchSource.value,
        refresh,
      );
      matchCandidates.value = res.items || [];
      matchFromCache.value = Boolean(res.from_cache);
      void loadMatchHistory(target.movie_id);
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
      const target = matchTarget.value;
      const useClientApply = clientScrapeMode.value && isSourceBrowserSupported(cand.source || '');
      const res = useClientApply
        ? await applyCandidateWithClientNetwork(target, cand)
        : await movieApi.scrapeMovie(target.movie_id, { mode: 'apply', candidate: cand });
      if (res.movie) applyUpdatedMovieToLists(res.movie);
      deps.showToast(
        useClientApply
          ? `🌐 已用本机网络匹配「${res.movie?.title || cand.title}」并同步海报与 NFO`
          : `已成功匹配「${res.movie?.title || cand.title}」并更新 NFO 与海报`,
        'ok',
      );
      showMatchModal.value = false;
    } catch (err: any) {
      deps.showToast('应用匹配结果失败: ' + err.message, 'error');
    } finally {
      matchApplying.value = false;
    }
  }

  function cancelClientBatchScrape() {
    if (clientBatchAbort) {
      clientBatchAbort.abort();
      clientBatchAbort = null;
    }
  }

  async function startClientBatchScrape(categoryFilter: string = '') {
    if (clientBatch.value.running) {
      deps.showToast('浏览器本机批量刮削正在运行中', 'info');
      return;
    }
    const cfg = await loadAppSettings();
    const res = await movieApi.getMovies({
      scrape_status: 'unscraped',
      ...(categoryFilter ? { category: categoryFilter } : {}),
      limit: '300',
    });
    const allItems: MovieItem[] = (res.movies || []).filter((m: MovieItem) => m.category !== 'jav');
    if (!allItems.length) {
      deps.showToast('当前筛选范围内没有需要浏览器刮削的未匹配影片（JAV 请使用服务端或本地脚本）', 'info', 3200);
      return;
    }
    clientBatchAbort = new AbortController();
    const signal = clientBatchAbort.signal;
    clientBatch.value = {
      running: true,
      processed: 0,
      total: allItems.length,
      ok: 0,
      failed: 0,
      skipped: 0,
      currentTitle: '',
    };
    deps.showToast(`🌐 开始使用本机浏览器网络批量刮削 ${allItems.length} 部未匹配影片（请保持页面打开）`, 'info', 3500);

    try {
      for (const m of allItems) {
        if (signal.aborted) break;
        clientBatch.value.currentTitle = m.title || rawHintForMovie(m);
        try {
          const queryText = rawHintForMovie(m) || m.title;
          const searched = await searchCandidatesInBrowser(queryText, {
            tmdbApiKey: cfg.tmdb_api_key,
            mediaHint: m.category || '',
            yearHint: m.year || '',
            episodeCount: Number(m.episode_count || 1),
            source: 'auto',
            signal,
          });
          if (signal.aborted) break;
          const picked = pickSafeCandidate(searched.items, {
            targetYear: m.year || '',
            mediaHint: m.category || '',
            episodeCount: Number(m.episode_count || 1),
          });
          if (!picked) {
            clientBatch.value.failed += 1;
          } else {
            const applied = await applyCandidateWithClientNetwork(m, picked, { signal });
            if (applied.movie) applyUpdatedMovieToLists(applied.movie);
            clientBatch.value.ok += 1;
          }
        } catch {
          if (signal.aborted) break;
          clientBatch.value.failed += 1;
        }
        clientBatch.value.processed += 1;
        // Brief pacing delay to stay polite with TMDB/Bangumi rate limits
        if (!signal.aborted && clientBatch.value.processed < allItems.length) {
          await new Promise((r) => window.setTimeout(r, 220));
        }
      }
    } finally {
      const wasAborted = signal.aborted;
      const summary = { ...clientBatch.value };
      clientBatch.value.running = false;
      clientBatch.value.currentTitle = '';
      clientBatchAbort = null;
      deps.showToast(
        wasAborted
          ? `已停止本机批量刮削：完成 ${summary.processed}/${summary.total}（成功 ${summary.ok}，未匹配 ${summary.failed}）`
          : `🌐 本机批量刮削完成：成功 ${summary.ok} / 共 ${summary.total}（未匹配 ${summary.failed}）`,
        summary.ok > 0 ? 'ok' : 'warn',
        4500,
      );
      if (summary.ok > 0) {
        await deps.loadMovies(true);
      }
    }
  }

  async function startMissingPosterBackfill(categoryFilter: string = '') {
    if (clientBatch.value.running) {
      deps.showToast('批量任务正在运行中', 'info');
      return;
    }
    const cfg = await loadAppSettings();
    const res = await movieApi.getMovies({
      scrape_status: 'missing_poster',
      ...(categoryFilter ? { category: categoryFilter } : {}),
      limit: '300',
    });
    const useClientDefault = Boolean(clientScrapeMode.value);
    const allItems: MovieItem[] = (res.movies || []).filter(
      (m: MovieItem) => !(deps.hideJav.value && m.category === 'jav'),
    );
    if (!allItems.length) {
      deps.showToast('当前筛选范围内没有缺少封面的影片', 'ok', 2800);
      return;
    }
    clientBatchAbort = new AbortController();
    const signal = clientBatchAbort.signal;
    clientBatch.value = {
      running: true,
      processed: 0,
      total: allItems.length,
      ok: 0,
      failed: 0,
      skipped: 0,
      currentTitle: '',
    };
    deps.showToast(
      `🖼️ 开始为 ${allItems.length} 部缺封面影片补齐海报（保留已有 NFO${useClientDefault ? ' · 走本机浏览器网络' : ''}）`,
      'info',
      3500,
    );

    try {
      for (const m of allItems) {
        if (signal.aborted) break;
        const label = m.title || rawHintForMovie(m);
        clientBatch.value.currentTitle = `补封面: ${label}`;
        try {
          const isJav = m.category === 'jav';
          const qPrimary = m.has_nfo && m.title ? m.title : (rawHintForMovie(m) || m.title);
          const qAlt = rawHintForMovie(m);
          let savedOk = false;

          if (useClientDefault && !isJav) {
            const searched = await searchCandidatesInBrowser(qPrimary, {
              tmdbApiKey: cfg.tmdb_api_key,
              mediaHint: m.category || '',
              yearHint: m.year || '',
              episodeCount: Number(m.episode_count || 1),
              source: 'auto',
              signal,
            });
            let picked = pickSafeCandidate(searched.items, {
              targetYear: m.year || '',
              mediaHint: m.category || '',
              episodeCount: Number(m.episode_count || 1),
              requirePoster: true,
            });
            if (!picked && qAlt && qAlt !== qPrimary && !signal.aborted) {
              const s2 = await searchCandidatesInBrowser(qAlt, {
                tmdbApiKey: cfg.tmdb_api_key,
                mediaHint: m.category || '',
                yearHint: m.year || '',
                episodeCount: Number(m.episode_count || 1),
                source: 'auto',
                signal,
              });
              picked = pickSafeCandidate(s2.items, {
                targetYear: m.year || '',
                mediaHint: m.category || '',
                episodeCount: Number(m.episode_count || 1),
                requirePoster: true,
              });
            }
            if (picked && !signal.aborted) {
              const assets = await fetchCandidateAssetsInBrowser(picked, { includeSeasons: false, signal });
              if (assets.poster_b64 || assets.fanart_b64) {
                const artRes = await movieApi.saveMovieArtwork(m.movie_id, {
                  poster_url: picked.poster_url || '',
                  fanart_url: picked.fanart_url || picked.poster_url || '',
                  client_assets: {
                    poster_b64: assets.poster_b64,
                    fanart_b64: assets.fanart_b64,
                    fallback_server_download: false,
                  },
                });
                if (artRes.movie) applyUpdatedMovieToLists(artRes.movie);
                savedOk = Boolean(artRes.poster_ok);
              }
            }
          } else {
            const cRes = await movieApi.getMovieCandidates(
              m.movie_id,
              qPrimary,
              m.year || '',
              isJav ? 'jav' : 'auto',
              false,
            );
            const picked = pickSafeCandidate(cRes.items || [], {
              targetYear: m.year || '',
              mediaHint: m.category || '',
              episodeCount: Number(m.episode_count || 1),
              requirePoster: true,
            });
            if (picked && picked.poster_url) {
              const artRes = await movieApi.saveMovieArtwork(m.movie_id, {
                poster_url: picked.poster_url,
                fanart_url: picked.fanart_url || picked.poster_url,
              });
              if (artRes.movie) applyUpdatedMovieToLists(artRes.movie);
              savedOk = Boolean(artRes.poster_ok);
            }
          }
          if (savedOk) clientBatch.value.ok += 1;
          else clientBatch.value.failed += 1;
        } catch {
          if (signal.aborted) break;
          clientBatch.value.failed += 1;
        }
        clientBatch.value.processed += 1;
        if (!signal.aborted && clientBatch.value.processed < allItems.length) {
          await new Promise((r) => window.setTimeout(r, 180));
        }
      }
    } finally {
      const wasAborted = signal.aborted;
      const summary = { ...clientBatch.value };
      clientBatch.value.running = false;
      clientBatch.value.currentTitle = '';
      clientBatchAbort = null;
      deps.showToast(
        wasAborted
          ? `已停止补封面：完成 ${summary.processed}/${summary.total}（成功 ${summary.ok}，失败 ${summary.failed}）`
          : `🖼️ 补封面完成：成功 ${summary.ok} / 共 ${summary.total}（未拉到 ${summary.failed}）`,
        summary.ok > 0 ? 'ok' : 'warn',
        4500,
      );
      if (summary.ok > 0) await deps.loadMovies(true);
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
    clientScrapeMode, setClientScrapeMode, clientBatch, startClientBatchScrape, startMissingPosterBackfill, cancelClientBatchScrape,
    showMatchModal, matchTarget, matchQuery, matchYear, matchSource,
    matchLoading, matchApplying, matchHasSearched, matchFromCache, matchViaClient,
    matchCandidates, matchHistory, showMergeModal, mergePrimary,
    mergeBusy, mergeCandidatesPool,
    applyUpdatedMovieToLists, handleOrganizeJav, handleAutoScrape,
    openManualMatch, loadHistoryMatchItem, searchMatchCandidates,
    applyMatchCandidate, handleSetMovieCategory, handleSetMarks,
    handleClearScrape, handleCleanFilenames, handleDeleteMovie,
    openMergeModal, confirmMergeMovies, handleUnmergeMovie,
  };
}

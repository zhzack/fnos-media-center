import { computed, ref } from 'vue';
import type { Router } from 'vue-router';
import { bangumiApi } from '@/api/bangumiApi';
import { hubApi } from '@/api/hubApi';
import { movieApi } from '@/api/movieApi';
import { useToast } from '@/composables/useToast';
import { rankTorrentResults } from '@/components/movies/torrentSmartPick';
import type { MovieItem, MovieVideoFile } from '@/types';

export interface OnlineEpItem { index: number; title: string; url: string }
export interface OnlineRoadItem { name: string; episodes: OnlineEpItem[] }
export interface OnlineTorrFile { id: number; path: string; name: string; length: number; is_video: boolean; suggested_transcode: boolean }

export interface OnlineMediaSeed {
  title: string;
  originalTitle?: string;
  year?: string;
  rating?: number;
  plot?: string;
  posterUrl?: string;
  fanartUrl?: string;
  mediaType: 'anime' | 'movie' | 'tv';
  bangumiId?: string;
  tmdbId?: number;
  subscribed?: boolean;
  airDate?: string;
  airWeekday?: number;
  saveDir?: string;
  initialMagnet?: string;
  initialTorrentUrl?: string;
  returnRoute?: { name: string; query?: Record<string, string> };
}

export function fmtOnlineBytes(n: number): string {
  if (!n || n <= 0) return '0 B';
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

// Module-level shared session so /hub and /movies share live online state without duplicating views.
const onlineMovie = ref<MovieItem | null>(null);
const pendingOpen = ref<{ autoPlay: boolean; seq: number } | null>(null);
const returnRoute = ref<{ name: string; query?: Record<string, string> } | null>(null);
const engine = ref<'kazumi' | 'torrent'>('torrent');
const searchQuery = ref('');
const loadingMeta = ref(false);
const loadingSources = ref(false);

const rules = ref<any[]>([]);
const kazumiResults = ref<any[]>([]);
const selectedShow = ref<any | null>(null);
const chaptersLoading = ref(false);
const roads = ref<OnlineRoadItem[]>([]);
const activeRoadIdx = ref(0);
const resolvingEp = ref(false);
const kazumiError = ref('');
const resolvedEpCache = ref<Record<string, { stream_url: string; stream_type: string; referer: string; user_agent: string; page_url: string }>>({});
const activeResolved = ref<{ stream_url: string; stream_type: string; referer: string; user_agent: string; page_url: string } | null>(null);
const fallbackPageUrl = ref('');

const torrResults = ref<any[]>([]);
const selectedTorrent = ref<any | null>(null);
const torrPreparing = ref(false);
const torrError = ref('');
const torrHash = ref('');
const torrStat = ref('');
const torrActivePeers = ref(0);
const torrTotalPeers = ref(0);
const torrSpeed = ref(0);
const torrLoaded = ref(0);
const torrTotal = ref(0);
const torrFiles = ref<OnlineTorrFile[]>([]);
const torrAutoDrop = ref(true);
const pushingQb = ref(false);
const subscribing = ref(false);

let pollTimer: number | null = null;
let openSeq = 0;
let sessionToken = 0;

function hashNegativeId(seed: string): number {
  let h = 0;
  for (let i = 0; i < seed.length; i += 1) h = (h * 31 + seed.charCodeAt(i)) | 0;
  return -Math.max(1000, Math.abs(h) % 900000000);
}

function stopTorrPoll() {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
}

function dropTorrServer() {
  stopTorrPoll();
  if (torrAutoDrop.value && torrHash.value) {
    void hubApi.hubTorrServerDrop(torrHash.value).catch(() => {});
  }
  torrHash.value = '';
  torrFiles.value = [];
  torrStat.value = '';
  torrError.value = '';
  torrActivePeers.value = 0;
  torrTotalPeers.value = 0;
  torrSpeed.value = 0;
  torrLoaded.value = 0;
  torrTotal.value = 0;
}

function syncVideosToMovie(videos: MovieVideoFile[]) {
  if (!onlineMovie.value) return;
  onlineMovie.value = {
    ...onlineMovie.value,
    videos,
    episode_count: videos.length,
  };
}

function applyKazumiRoadVideos(roadIdx: number) {
  activeRoadIdx.value = roadIdx;
  const eps = roads.value[roadIdx]?.episodes || [];
  const videos: MovieVideoFile[] = eps.map((ep, i) => ({
    name: ep.title || `第 ${i + 1} 集`,
    path: ep.url,
    size: 0,
    season: 1,
    episode: ep.index || i + 1,
    online_url: ep.url,
  }));
  syncVideosToMovie(videos);
}

function applyTorrFilesToMovie(files: OnlineTorrFile[]) {
  const vids = files.filter((f) => f.is_video);
  const useList = vids.length ? vids : files;
  const videos: MovieVideoFile[] = useList.map((f, i) => ({
    name: f.name || `文件 ${i + 1}`,
    path: f.path || f.name,
    size: f.length || 0,
    season: 1,
    episode: i + 1,
    torr_file_id: f.id,
    suggested_transcode: f.suggested_transcode,
  }));
  syncVideosToMovie(videos);
}

export function useOnlineCinema() {
  const { showToast } = useToast();

  async function loadRules() {
    try { rules.value = (await hubApi.hubOnlineRules()).rules || []; } catch {}
  }

  async function selectKazumiShow(item: any, tok = sessionToken): Promise<boolean> {
    selectedShow.value = item;
    chaptersLoading.value = true;
    roads.value = [];
    activeRoadIdx.value = 0;
    kazumiError.value = '';
    activeResolved.value = null;
    try {
      const res = await hubApi.hubOnlineChapters(item.rule_name, item.source_url);
      if (tok !== sessionToken) return false;
      roads.value = res.roads || [];
      if (!roads.value.length) {
        kazumiError.value = '未解析出在线分集目录，可切换「⚡ 磁力秒播」';
        return false;
      }
      applyKazumiRoadVideos(0);
      return true;
    } catch (err: any) {
      if (tok === sessionToken) kazumiError.value = '拉取分集目录失败: ' + err.message;
      return false;
    } finally {
      if (tok === sessionToken) chaptersLoading.value = false;
    }
  }

  async function resolveKazumiEpisode(epIdx: number): Promise<boolean> {
    if (!selectedShow.value || !onlineMovie.value) return false;
    const ep = onlineMovie.value.videos[epIdx];
    const epUrl = ep?.online_url || ep?.path || '';
    if (!epUrl) return false;
    const cacheKey = `${selectedShow.value.rule_name}:${epUrl}`;
    if (resolvedEpCache.value[cacheKey]) {
      activeResolved.value = resolvedEpCache.value[cacheKey];
      fallbackPageUrl.value = activeResolved.value.page_url || epUrl;
      kazumiError.value = '';
      return true;
    }
    resolvingEp.value = true;
    kazumiError.value = '';
    activeResolved.value = null;
    fallbackPageUrl.value = epUrl.startsWith('http') ? epUrl : '';
    try {
      const res = await hubApi.hubOnlineResolve(selectedShow.value.rule_name, epUrl);
      if (res.page_url) fallbackPageUrl.value = res.page_url;
      if (!res.success || !res.stream_url) {
        kazumiError.value = res.error || '当前线路未能解析直链，可切换其他线路或「⚡ 磁力秒播」';
        return false;
      }
      const info = {
        stream_url: res.stream_url,
        stream_type: res.stream_type || 'hls',
        referer: res.referer || '',
        user_agent: res.user_agent || '',
        page_url: res.page_url || epUrl,
      };
      resolvedEpCache.value[cacheKey] = info;
      activeResolved.value = info;
      return true;
    } catch (err: any) {
      kazumiError.value = '解析在线视频流失败: ' + err.message;
      return false;
    } finally {
      resolvingEp.value = false;
    }
  }

  function applyTorrInfo(res: any, tok: number) {
    if (tok !== sessionToken) return;
    if (res.hash) torrHash.value = String(res.hash);
    torrStat.value = String(res.stat_string || '');
    torrActivePeers.value = Number(res.active_peers || 0);
    torrTotalPeers.value = Number(res.total_peers || 0);
    torrSpeed.value = Number(res.download_speed || 0);
    torrLoaded.value = Number(res.loaded_size || 0);
    torrTotal.value = Number(res.torrent_size || 0);
    if (Array.isArray(res.files) && res.files.length) {
      const hadFiles = torrFiles.value.length > 0;
      torrFiles.value = res.files;
      if (!hadFiles || engine.value === 'torrent') {
        applyTorrFilesToMovie(res.files);
      }
    }
  }

  async function selectTorrent(item: any, tok = sessionToken): Promise<boolean> {
    if (!item || (!item.magnet && !item.torrent_url)) return false;
    dropTorrServer();
    selectedTorrent.value = item;
    torrPreparing.value = true;
    torrError.value = '';
    torrStat.value = '正在连接 NAS TorrServer 解析种子元数据...';
    torrAutoDrop.value = true;
    try {
      const res = await hubApi.hubTorrServerPrepare({
        magnet: item.magnet || '',
        torrent_url: item.torrent_url || '',
        title: item.title || onlineMovie.value?.title || searchQuery.value,
        poster: onlineMovie.value?.poster_url || '',
      });
      if (tok !== sessionToken) return false;
      applyTorrInfo(res, tok);
      pollTimer = window.setInterval(async () => {
        if (!torrHash.value || tok !== sessionToken) return;
        try { applyTorrInfo(await hubApi.hubTorrServerInfo(torrHash.value), tok); } catch {}
      }, 2500);
      return true;
    } catch (err: any) {
      if (tok === sessionToken) torrError.value = err?.message || '连接 TorrServer 失败，请确认 NAS 8095 端口在线';
      return false;
    } finally {
      if (tok === sessionToken) torrPreparing.value = false;
    }
  }

  async function searchSources(customQ?: string, tok = sessionToken) {
    const m = onlineMovie.value;
    const q = (customQ !== undefined ? customQ : searchQuery.value || m?.title || '').trim();
    if (!q || !m) return;
    searchQuery.value = q;
    loadingSources.value = true;
    kazumiResults.value = [];
    torrResults.value = [];
    selectedShow.value = null;
    selectedTorrent.value = null;
    roads.value = [];
    activeResolved.value = null;
    kazumiError.value = '';
    dropTorrServer();

    const mType = m.online_meta?.mediaType || 'movie';
    const orig = (m.original_title || '').trim();
    const yr = (m.year || '').trim();

    const searchTorr = async () => {
      const candidates: string[] = [];
      if (mType !== 'anime' && yr && !q.includes(yr)) candidates.push(`${q} ${yr}`);
      candidates.push(q);
      if (orig && orig.toLowerCase() !== q.toLowerCase()) {
        if (mType !== 'anime' && yr) candidates.push(`${orig} ${yr}`);
        candidates.push(orig);
      }
      const srcs = mType === 'anime' ? ['acgnx', 'nyaa', 'mikan', 'solidtorrents', 'apibay'] : undefined;
      for (const tryQ of candidates) {
        try {
          const res = await hubApi.hubSearch({ query: tryQ, type: 'movie', sources: srcs, chinese: true, min_seeds: 0, sort: 'smart' });
          if (tok !== sessionToken) return [];
          if (res?.success && (res.results || []).length) {
            return rankTorrentResults(res.results, { preferChinese: true }).map((r) => ({ ...r.item, _reasons: r.reasons }));
          }
        } catch {}
      }
      return [];
    };

    const searchKaz = async () => {
      if (mType !== 'anime') return [];
      if (!rules.value.length) await loadRules();
      if (!rules.value.some((r) => r.enabled)) return [];
      try {
        let items = (await hubApi.hubOnlineSearch(q)).items || [];
        if (!items.length && orig && orig.toLowerCase() !== q.toLowerCase()) {
          items = (await hubApi.hubOnlineSearch(orig)).items || [];
        }
        return items;
      } catch { return []; }
    };

    try {
      const [kList, tList] = await Promise.all([searchKaz(), searchTorr()]);
      if (tok !== sessionToken) return;
      kazumiResults.value = kList;
      torrResults.value = tList;

      if (mType === 'anime' && kList.length) {
        engine.value = 'kazumi';
        const chOk = await selectKazumiShow(kList[0], tok);
        if (chOk) {
          const resOk = await resolveKazumiEpisode(0);
          if (resOk) return;
        }
        if (tList.length && tok === sessionToken) {
          engine.value = 'torrent';
          await selectTorrent(tList[0], tok);
        }
      } else if (tList.length) {
        engine.value = 'torrent';
        await selectTorrent(tList[0], tok);
      } else if (kList.length) {
        engine.value = 'kazumi';
        await selectKazumiShow(kList[0], tok);
      }
    } finally {
      if (tok === sessionToken) loadingSources.value = false;
    }
  }

  async function enrichMetadata(seed: OnlineMediaSeed, tok: number) {
    loadingMeta.value = true;
    try {
      if (seed.bangumiId && /^\d+$/.test(seed.bangumiId)) {
        const res = await bangumiApi.getSubjectDetail(seed.bangumiId);
        const d = res.subject;
        if (tok !== sessionToken || !onlineMovie.value || !d) return;
        const dirRow = (d.infobox || []).find((x: any) => x.key === '导演' || x.key === '动画制作');
        onlineMovie.value = {
          ...onlineMovie.value,
          title: d.title || onlineMovie.value.title,
          original_title: d.original_title || onlineMovie.value.original_title,
          year: (d.air_date || '').slice(0, 4) || onlineMovie.value.year,
          rating: d.rating || onlineMovie.value.rating,
          plot: d.summary || onlineMovie.value.plot,
          genres: (d.tags || []).slice(0, 6),
          director: dirRow?.value || onlineMovie.value.director,
          poster_url: d.poster_url || onlineMovie.value.poster_url,
          fanart_url: d.poster_url || onlineMovie.value.fanart_url,
          online_meta: {
            ...onlineMovie.value.online_meta!,
            subscribed: Boolean(d.subscribed || seed.subscribed),
            airDate: d.air_date || seed.airDate,
            rank: d.rank || 0,
            bgmUrl: d.bgm_url || '',
            infobox: d.infobox || [],
          },
        };
      } else if (seed.tmdbId && seed.tmdbId > 0) {
        const res = await movieApi.getRemoteDetail(seed.tmdbId, seed.mediaType);
        const d = res.detail;
        if (tok !== sessionToken || !onlineMovie.value || !d) return;
        onlineMovie.value = {
          ...onlineMovie.value,
          title: d.title || onlineMovie.value.title,
          original_title: d.original_title || onlineMovie.value.original_title,
          year: d.year || onlineMovie.value.year,
          rating: d.rating || onlineMovie.value.rating,
          runtime_min: d.runtime_min || 0,
          country: d.country || '',
          collection_name: d.collection_name || '',
          plot: d.plot || onlineMovie.value.plot,
          genres: d.genres || [],
          director: d.director || '',
          actors: d.actors || [],
          poster_url: d.poster_url || onlineMovie.value.poster_url,
          fanart_url: d.fanart_url || d.poster_url || onlineMovie.value.fanart_url,
        };
      }
    } catch {
    } finally {
      if (tok === sessionToken) loadingMeta.value = false;
    }
  }

  function openOnlineMedia(seed: OnlineMediaSeed, options?: { autoPlay?: boolean; router?: Router }) {
    sessionToken += 1;
    const tok = sessionToken;
    dropTorrServer();
    resolvedEpCache.value = {};
    activeResolved.value = null;
    kazumiError.value = '';
    torrError.value = '';
    returnRoute.value = seed.returnRoute || null;
    searchQuery.value = seed.title;
    engine.value = seed.initialMagnet || seed.initialTorrentUrl || seed.mediaType !== 'anime' ? 'torrent' : 'kazumi';

    const cat = seed.mediaType === 'anime' ? 'anime' : seed.mediaType === 'tv' ? 'series' : 'movie';
    onlineMovie.value = {
      movie_id: hashNegativeId(`${seed.mediaType}:${seed.bangumiId || seed.tmdbId || seed.title}`),
      source_mode: 'online',
      online_meta: {
        mediaType: seed.mediaType,
        bangumiId: seed.bangumiId,
        tmdbId: seed.tmdbId,
        subscribed: Boolean(seed.subscribed),
        airDate: seed.airDate,
        airWeekday: seed.airWeekday,
        saveDir: seed.saveDir || '',
      },
      library_id: 'online',
      category: cat,
      folder_path: '',
      title: seed.title,
      original_title: seed.originalTitle || '',
      year: seed.year || (seed.airDate || '').slice(0, 4),
      rating: seed.rating || 0,
      runtime_min: 0,
      plot: seed.plot || '',
      genres: [],
      director: '',
      actors: [],
      has_nfo: true,
      poster_url: seed.posterUrl || '',
      fanart_url: seed.fanartUrl || seed.posterUrl || '',
      videos: [],
      episode_count: 0,
      file_size: 0,
      watch: { video_path: '', position_sec: 0, duration_sec: 0, percent: 0, completed: false, last_watched_at: '' },
    };

    openSeq += 1;
    pendingOpen.value = { autoPlay: Boolean(options?.autoPlay), seq: openSeq };

    if (options?.router && options.router.currentRoute.value.name !== 'movies') {
      void options.router.push({ name: 'movies', query: { online: '1' } });
    }

    void enrichMetadata(seed, tok);
    if (seed.initialMagnet || seed.initialTorrentUrl) {
      const directItem = { title: seed.title, magnet: seed.initialMagnet || '', torrent_url: seed.initialTorrentUrl || '', source: '直通磁力' };
      torrResults.value = [directItem];
      void selectTorrent(directItem, tok);
    } else {
      void searchSources(seed.title, tok);
    }
  }

  function switchEngine(next: 'kazumi' | 'torrent') {
    engine.value = next;
    if (next === 'kazumi') {
      if (roads.value.length) applyKazumiRoadVideos(activeRoadIdx.value);
      else if (kazumiResults.value.length) void selectKazumiShow(kazumiResults.value[0]);
    } else {
      if (torrFiles.value.length) applyTorrFilesToMovie(torrFiles.value);
      else if (torrResults.value.length) void selectTorrent(torrResults.value[0]);
    }
  }

  function getStreamUrl(epIdx: number, mode: { remux: boolean; transcodeVideo: boolean }): { url: string; streamType: 'hls' | 'mp4' } {
    if (engine.value === 'kazumi') {
      const info = activeResolved.value;
      if (!info?.stream_url) return { url: '', streamType: 'mp4' };
      const remux = mode.remux || mode.transcodeVideo;
      return {
        url: hubApi.resolveOnlineProxyUrl({ url: info.stream_url, referer: info.referer, ua: info.user_agent, remux }),
        streamType: !remux && info.stream_type === 'hls' ? 'hls' : 'mp4',
      };
    }
    if (!torrHash.value || !onlineMovie.value?.videos?.length) return { url: '', streamType: 'mp4' };
    const vid = onlineMovie.value.videos[epIdx] || onlineMovie.value.videos[0];
    const fid = vid?.torr_file_id || 1;
    return {
      url: hubApi.resolveTorrServerStreamUrl({
        hash: torrHash.value,
        index: fid,
        remux: mode.remux || mode.transcodeVideo,
        transcode_video: mode.transcodeVideo,
      }),
      streamType: 'mp4',
    };
  }

  async function saveCurrentToQb(saveDir?: string): Promise<boolean> {
    const it = selectedTorrent.value || torrResults.value[0];
    const link = it?.magnet || it?.torrent_url || '';
    if (!link) {
      showToast('当前没有可推送的磁力/种子源，请先切换到「⚡ 磁力秒播」选源', 'warn');
      return false;
    }
    pushingQb.value = true;
    try {
      const mType = onlineMovie.value?.online_meta?.mediaType || 'movie';
      const cat = mType === 'anime' ? 'Bangumi' : mType === 'tv' ? 'TV' : 'Movie';
      const dir = saveDir || onlineMovie.value?.online_meta?.saveDir || '';
      const res = await hubApi.hubQbPush({ magnets: [link], savepath: dir || undefined, category: cat });
      if (!res.success) throw new Error(res.error || '推送失败');
      torrAutoDrop.value = false;
      showToast(`📥 已推送「${onlineMovie.value?.title || it.title}」至 qBittorrent 永久下载`, 'ok', 3600);
      return true;
    } catch (err: any) {
      showToast('推送 qBittorrent 失败: ' + err.message, 'error');
      return false;
    } finally {
      pushingQb.value = false;
    }
  }

  async function subscribeCurrentAnime(source: 'acgnx' | 'mikan' | 'nyaa' | 'dmhy' = 'acgnx'): Promise<boolean> {
    const m = onlineMovie.value;
    if (!m) return false;
    subscribing.value = true;
    try {
      const res = await bangumiApi.quickSubscribe({
        title: m.title,
        official_title: m.title,
        source,
        bangumi_id: m.online_meta?.bangumiId || '',
        poster_url: m.poster_url || '',
        air_weekday: m.online_meta?.airWeekday || 0,
        poll_now: true,
      });
      onlineMovie.value = { ...m, online_meta: { ...m.online_meta!, subscribed: true } };
      const pushed = res.poll?.pushed_count || 0;
      showToast(`🌸 已订阅追番「${m.title}」（${source.toUpperCase()}）${pushed > 0 ? `并推送 ${pushed} 集` : ''}`, 'ok', 4000);
      return true;
    } catch (err: any) {
      showToast('订阅追番失败: ' + err.message, 'error');
      return false;
    } finally {
      subscribing.value = false;
    }
  }

  function cleanupSession() {
    sessionToken += 1;
    dropTorrServer();
    onlineMovie.value = null;
    pendingOpen.value = null;
    activeResolved.value = null;
    resolvedEpCache.value = {};
  }

  const isBusy = computed(() => loadingSources.value || chaptersLoading.value || resolvingEp.value || torrPreparing.value);

  return {
    onlineMovie, pendingOpen, returnRoute, engine, searchQuery, loadingMeta, loadingSources, isBusy,
    rules, kazumiResults, selectedShow, chaptersLoading, roads, activeRoadIdx, resolvingEp, kazumiError, activeResolved, fallbackPageUrl,
    torrResults, selectedTorrent, torrPreparing, torrError, torrHash, torrStat, torrActivePeers, torrTotalPeers, torrSpeed, torrLoaded, torrTotal, torrFiles, torrAutoDrop, pushingQb, subscribing,
    openOnlineMedia, searchSources, switchEngine, selectKazumiShow, applyKazumiRoadVideos, resolveKazumiEpisode, selectTorrent, getStreamUrl, saveCurrentToQb, subscribeCurrentAnime, loadRules, cleanupSession,
  };
}

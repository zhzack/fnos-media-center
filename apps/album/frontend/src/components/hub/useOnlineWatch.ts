import Hls from 'hls.js';
import { computed, nextTick, ref, type Ref } from 'vue';
import { hubApi } from '../../api/hubApi';
import { useToast } from '../../composables/useToast';
import { rankTorrentResults } from '../movies/torrentSmartPick';

export interface EpItem { index: number; title: string; url: string }
export interface RoadItem { name: string; episodes: EpItem[] }
export interface TorrFile { id: number; path: string; name: string; length: number; is_video: boolean; suggested_transcode: boolean }
export type WatchMediaType = 'anime' | 'movie' | 'tv';
export type WatchEngine = 'torrent' | 'kazumi';
export type TorrStreamMode = 'direct' | 'remux' | 'transcode';

export function fmtWatchBytes(n: number): string {
  if (!n || n <= 0) return '0 B';
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

export function useOnlineWatch(opts: {
  mediaType: Ref<WatchMediaType>;
  originalTitle: Ref<string>;
  year: Ref<string>;
  poster: Ref<string>;
  saveDir: Ref<string>;
  onSavedToQb: () => void;
}) {
  const { showToast } = useToast();

  const engine = ref<WatchEngine>('torrent');
  const query = ref('');

  // ---- Kazumi direct stream state ----
  const rules = ref<any[]>([]);
  const showRuleMgr = ref(false);
  const syncIndexUrl = ref('');
  const syncNamesText = ref('');
  const jsonImportText = ref('');
  const ruleBusy = ref(false);
  const kazumiSearching = ref(false);
  const kazumiResults = ref<any[]>([]);
  const selectedShow = ref<any | null>(null);
  const chaptersLoading = ref(false);
  const roads = ref<RoadItem[]>([]);
  const activeRoadIdx = ref(0);
  const activeEp = ref<EpItem | null>(null);
  const resolving = ref(false);
  const kazumiError = ref('');
  const resolvedStream = ref<{ stream_url: string; stream_type: string; referer: string; user_agent: string; page_url: string } | null>(null);
  const fallbackPageUrl = ref('');
  const useRemux = ref(false);
  const kazumiVideoRef = ref<HTMLVideoElement | null>(null);
  let hlsInstance: Hls | null = null;

  // ---- TorrServer instant stream state ----
  const torrSearching = ref(false);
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
  const torrFiles = ref<TorrFile[]>([]);
  const torrFileIdx = ref(1);
  const torrMode = ref<TorrStreamMode>('direct');
  const torrAutoDrop = ref(true);
  const pushingQb = ref(false);
  const torrFallbackNotified = ref(false);
  let pollTimer: number | null = null;

  const enabledRuleCount = computed(() => rules.value.filter((r) => r.enabled).length);
  const currentEpisodes = computed(() => roads.value[activeRoadIdx.value]?.episodes || []);
  const torrVideoFiles = computed(() => {
    const vids = torrFiles.value.filter((f) => f.is_video);
    return vids.length ? vids : torrFiles.value;
  });
  const torrStreamSrc = computed(() => {
    if (!torrHash.value || !torrFiles.value.length) return '';
    return hubApi.resolveTorrServerStreamUrl({
      hash: torrHash.value,
      index: torrFileIdx.value,
      remux: torrMode.value === 'remux' || torrMode.value === 'transcode',
      transcode_video: torrMode.value === 'transcode',
    });
  });

  function destroyHls() {
    if (hlsInstance) {
      hlsInstance.destroy();
      hlsInstance = null;
    }
  }

  function stopTorrPoll() {
    if (pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function dropActiveTorrent() {
    stopTorrPoll();
    if (torrAutoDrop.value && torrHash.value) {
      void hubApi.hubTorrServerDrop(torrHash.value).catch(() => {});
    }
    torrHash.value = '';
    torrFiles.value = [];
    torrStat.value = '';
    torrError.value = '';
  }

  function cleanup() {
    destroyHls();
    dropActiveTorrent();
  }

  async function loadRules() {
    try {
      const res = await hubApi.hubOnlineRules();
      rules.value = res.rules || [];
    } catch {}
  }

  async function handleImportJson() {
    const txt = jsonImportText.value.trim();
    if (!txt) return showToast('请先粘贴 Kazumi 规则 JSON 内容', 'warn');
    ruleBusy.value = true;
    try {
      const res = await hubApi.hubOnlineImportRules(txt);
      showToast(`已导入规则：新增 ${res.added} 条，更新 ${res.updated} 条`, 'ok');
      jsonImportText.value = '';
      await loadRules();
    } catch (err: any) {
      showToast('导入失败: ' + err.message, 'error');
    } finally {
      ruleBusy.value = false;
    }
  }

  async function handleSyncIndex() {
    const u = syncIndexUrl.value.trim();
    if (!u) return showToast('请先填入规则仓库 index.json 链接', 'warn');
    const names = syncNamesText.value.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean);
    ruleBusy.value = true;
    try {
      const res = await hubApi.hubOnlineSyncRules({ index_url: u, names: names.length ? names : undefined, limit: 8 });
      showToast(`已同步 ${res.synced_names?.length || 0} 条规则`, 'ok');
      await loadRules();
      showRuleMgr.value = false;
    } catch (err: any) {
      showToast('同步规则失败: ' + err.message, 'error');
    } finally {
      ruleBusy.value = false;
    }
  }

  async function handleToggleRule(r: any) {
    try { await hubApi.hubOnlineToggleRule(r.name, !r.enabled); await loadRules(); } catch {}
  }

  async function handleDeleteRule(r: any) {
    try { await hubApi.hubOnlineDeleteRule(r.name); await loadRules(); } catch {}
  }

  // ---- Kazumi playback ----
  async function attachKazumiMedia() {
    destroyHls();
    await nextTick();
    const video = kazumiVideoRef.value;
    const info = resolvedStream.value;
    if (!video || !info) return;
    const proxiedUrl = hubApi.resolveOnlineProxyUrl({
      url: info.stream_url,
      referer: info.referer,
      ua: info.user_agent,
      remux: useRemux.value,
    });
    if (!useRemux.value && info.stream_type === 'hls' && Hls.isSupported()) {
      hlsInstance = new Hls({ enableWorker: true, lowLatencyMode: false });
      hlsInstance.loadSource(proxiedUrl);
      hlsInstance.attachMedia(video);
      hlsInstance.on(Hls.Events.MANIFEST_PARSED, () => { void video.play().catch(() => {}); });
      hlsInstance.on(Hls.Events.ERROR, (_evt, data) => {
        if (data.fatal) {
          if (!useRemux.value) {
            useRemux.value = true;
            showToast('HLS 分片直连异常，已自动切换 FFmpeg 兼容流', 'info', 3000);
            void attachKazumiMedia();
          } else {
            kazumiError.value = `流播放失败 (${data.details})`;
          }
        }
      });
    } else {
      video.src = proxiedUrl;
      void video.play().catch(() => {});
    }
  }

  async function playEpisode(ep: EpItem, silentFail = false): Promise<boolean> {
    if (!selectedShow.value) return false;
    activeEp.value = ep;
    resolving.value = true;
    kazumiError.value = '';
    resolvedStream.value = null;
    fallbackPageUrl.value = ep.url.startsWith('http') ? ep.url : '';
    useRemux.value = false;
    destroyHls();
    try {
      const res = await hubApi.hubOnlineResolve(selectedShow.value.rule_name, ep.url);
      if (res.page_url) fallbackPageUrl.value = res.page_url;
      if (!res.success || !res.stream_url) {
        if (!silentFail) kazumiError.value = res.error || '未能解析出可播放流地址，建议切换「⚡ 磁力秒播」';
        return false;
      }
      resolvedStream.value = {
        stream_url: res.stream_url,
        stream_type: res.stream_type || 'hls',
        referer: res.referer || '',
        user_agent: res.user_agent || '',
        page_url: res.page_url || '',
      };
      await attachKazumiMedia();
      return true;
    } catch (err: any) {
      if (!silentFail) kazumiError.value = '解析播放流失败: ' + err.message;
      return false;
    } finally {
      resolving.value = false;
    }
  }

  async function selectShow(item: any): Promise<boolean> {
    selectedShow.value = item;
    chaptersLoading.value = true;
    roads.value = [];
    activeRoadIdx.value = 0;
    activeEp.value = null;
    resolvedStream.value = null;
    kazumiError.value = '';
    destroyHls();
    try {
      const res = await hubApi.hubOnlineChapters(item.rule_name, item.source_url);
      roads.value = res.roads || [];
      for (let i = 0; i < roads.value.length; i++) {
        const eps = roads.value[i]?.episodes || [];
        if (!eps.length) continue;
        activeRoadIdx.value = i;
        const ok = await playEpisode(eps[0], i < roads.value.length - 1);
        if (ok) return true;
      }
      kazumiError.value = '当前规则线路均未能提取直链，已为您备好「⚡ 磁力秒播」可一键切过去看';
      return false;
    } catch (err: any) {
      kazumiError.value = '获取分集目录失败: ' + err.message;
      return false;
    } finally {
      chaptersLoading.value = false;
    }
  }

  function toggleRemux() {
    useRemux.value = !useRemux.value;
    if (resolvedStream.value) void attachKazumiMedia();
  }

  // ---- TorrServer playback ----
  function applyTorrInfo(res: any, pickDefault = false) {
    if (res.hash) torrHash.value = String(res.hash);
    torrStat.value = String(res.stat_string || '');
    torrActivePeers.value = Number(res.active_peers || 0);
    torrTotalPeers.value = Number(res.total_peers || 0);
    torrSpeed.value = Number(res.download_speed || 0);
    torrLoaded.value = Number(res.loaded_size || 0);
    torrTotal.value = Number(res.torrent_size || 0);
    if (Array.isArray(res.files) && res.files.length) {
      const first = !torrFiles.value.length;
      torrFiles.value = res.files;
      if (pickDefault || first) {
        const defId = Number(res.default_file_index || res.files[0].id || 1);
        torrFileIdx.value = defId;
        const picked = res.files.find((f: TorrFile) => f.id === defId);
        torrMode.value = picked?.suggested_transcode ? 'transcode' : 'direct';
      }
    }
  }

  async function selectTorrent(item: any) {
    if (!item || (!item.magnet && !item.torrent_url)) return;
    dropActiveTorrent();
    selectedTorrent.value = item;
    torrPreparing.value = true;
    torrError.value = '';
    torrStat.value = '正在连接 NAS TorrServer 解析种子元数据...';
    torrAutoDrop.value = true;
    torrFallbackNotified.value = false;
    try {
      const res = await hubApi.hubTorrServerPrepare({
        magnet: item.magnet || '',
        torrent_url: item.torrent_url || '',
        title: item.title || query.value,
        poster: opts.poster.value || '',
      });
      applyTorrInfo(res, true);
      pollTimer = window.setInterval(async () => {
        if (!torrHash.value) return;
        try { applyTorrInfo(await hubApi.hubTorrServerInfo(torrHash.value), false); } catch {}
      }, 2500);
    } catch (err: any) {
      torrError.value = err?.message || '连接 TorrServer 失败，请确认 NAS 8095 端口服务在线';
    } finally {
      torrPreparing.value = false;
    }
  }

  function handleTorrVideoError() {
    if (!torrStreamSrc.value) return;
    if (torrMode.value === 'direct') {
      torrMode.value = 'transcode';
      if (!torrFallbackNotified.value) {
        torrFallbackNotified.value = true;
        showToast('自动切换为 H.264/AAC 兼容转码流以适配浏览器', 'info', 3500);
      }
    } else if (torrMode.value === 'remux') {
      torrMode.value = 'transcode';
    }
  }

  function handleSelectTorrFile(fid: number) {
    torrFileIdx.value = fid;
    const f = torrFiles.value.find((x) => x.id === fid);
    if (f?.suggested_transcode && torrMode.value === 'direct') torrMode.value = 'transcode';
  }

  async function saveTorrentToQb() {
    const it = selectedTorrent.value;
    const link = it?.magnet || it?.torrent_url || '';
    if (!link) return;
    pushingQb.value = true;
    try {
      const cat = opts.mediaType.value === 'anime' ? 'Bangumi' : opts.mediaType.value === 'tv' ? 'TV' : 'Movie';
      const res = await hubApi.hubQbPush({ magnets: [link], savepath: opts.saveDir.value || undefined, category: cat });
      if (!res.success) throw new Error(res.error || '推送失败');
      torrAutoDrop.value = false;
      showToast('📥 已转存至 qBittorrent 永久下载队列', 'ok');
      opts.onSavedToQb();
    } catch (err: any) {
      showToast('转存 qB 失败: ' + err.message, 'error');
    } finally {
      pushingQb.value = false;
    }
  }

  // ---- Dual Search ----
  async function searchTorrents(q: string): Promise<any[]> {
    torrSearching.value = true;
    torrResults.value = [];
    selectedTorrent.value = null;
    dropActiveTorrent();
    try {
      const isAnime = opts.mediaType.value === 'anime';
      const yr = opts.year.value.trim();
      const orig = opts.originalTitle.value.trim();
      const candidates: string[] = [];
      if (!isAnime && yr && !q.includes(yr)) candidates.push(`${q} ${yr}`);
      candidates.push(q);
      if (orig && orig.toLowerCase() !== q.toLowerCase()) {
        if (!isAnime && yr) candidates.push(`${orig} ${yr}`);
        candidates.push(orig);
      }
      const srcs = isAnime ? ['acgnx', 'nyaa', 'mikan', 'solidtorrents', 'apibay'] : undefined;
      let found: any[] = [];
      for (const tryQ of candidates) {
        const res = await hubApi.hubSearch({ query: tryQ, type: 'movie', sources: srcs, chinese: true, min_seeds: 0, sort: 'smart' });
        if (res?.success && (res.results || []).length) {
          found = res.results;
          break;
        }
      }
      const ranked = rankTorrentResults(found, { preferChinese: true }).map((r) => ({ ...r.item, _reasons: r.reasons }));
      torrResults.value = ranked;
      return ranked;
    } catch (err: any) {
      torrError.value = '磁力源检索失败: ' + err.message;
      return [];
    } finally {
      torrSearching.value = false;
    }
  }

  async function searchKazumi(q: string): Promise<any[]> {
    if (!enabledRuleCount.value) {
      kazumiResults.value = [];
      return [];
    }
    kazumiSearching.value = true;
    kazumiResults.value = [];
    selectedShow.value = null;
    roads.value = [];
    resolvedStream.value = null;
    kazumiError.value = '';
    destroyHls();
    try {
      const res = await hubApi.hubOnlineSearch(q);
      let items = res.items || [];
      const orig = opts.originalTitle.value.trim();
      if (!items.length && orig && orig.toLowerCase() !== q.toLowerCase()) {
        const res2 = await hubApi.hubOnlineSearch(orig);
        items = res2.items || [];
      }
      kazumiResults.value = items;
      return items;
    } catch {
      return [];
    } finally {
      kazumiSearching.value = false;
    }
  }

  async function handleUnifiedSearch(autoPlayFirst = true) {
    const q = query.value.trim();
    if (!q) return showToast('请输入片名或番剧名称', 'warn');

    if (opts.mediaType.value !== 'anime') {
      engine.value = 'torrent';
      const list = await searchTorrents(q);
      if (autoPlayFirst && list.length) {
        void selectTorrent(list[0]);
      } else if (!list.length) {
        showToast('未搜到匹配磁力片源，可尝试改用原名或简化片名重试', 'info');
      }
      return;
    }

    // Anime: run BOTH Kazumi direct + TorrServer magnet search concurrently
    const [kItems, tItems] = await Promise.all([searchKazumi(q), searchTorrents(q)]);
    if (kItems.length) {
      engine.value = 'kazumi';
      if (autoPlayFirst) {
        const ok = await selectShow(kItems[0]);
        if (!ok && tItems.length) {
          engine.value = 'torrent';
          showToast('直链源暂不可用，已自动切换至「⚡ 磁力秒播」', 'info', 3500);
          void selectTorrent(tItems[0]);
        }
      }
    } else if (tItems.length) {
      engine.value = 'torrent';
      if (autoPlayFirst) void selectTorrent(tItems[0]);
    } else {
      showToast('直链源与磁力源均未找到匹配结果，可尝试输入简短关键词或日文原名', 'info');
    }
  }

  function switchEngine(next: WatchEngine) {
    engine.value = next;
    if (next === 'torrent' && !selectedTorrent.value && torrResults.value.length) {
      void selectTorrent(torrResults.value[0]);
    } else if (next === 'kazumi' && !selectedShow.value && kazumiResults.value.length) {
      void selectShow(kazumiResults.value[0]);
    }
  }

  return {
    engine, query, rules, showRuleMgr, syncIndexUrl, syncNamesText, jsonImportText, ruleBusy, enabledRuleCount,
    kazumiSearching, kazumiResults, selectedShow, chaptersLoading, roads, activeRoadIdx, activeEp, currentEpisodes,
    resolving, kazumiError, resolvedStream, fallbackPageUrl, useRemux, kazumiVideoRef,
    torrSearching, torrResults, selectedTorrent, torrPreparing, torrError, torrHash, torrStat,
    torrActivePeers, torrTotalPeers, torrSpeed, torrLoaded, torrTotal, torrFiles, torrVideoFiles, torrFileIdx,
    torrMode, torrAutoDrop, pushingQb, torrStreamSrc,
    loadRules, handleImportJson, handleSyncIndex, handleToggleRule, handleDeleteRule,
    selectShow, playEpisode, toggleRemux, selectTorrent, handleTorrVideoError, handleSelectTorrFile,
    saveTorrentToQb, handleUnifiedSearch, switchEngine, cleanup,
  };
}

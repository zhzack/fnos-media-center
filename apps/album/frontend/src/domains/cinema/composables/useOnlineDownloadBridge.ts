import { ref } from 'vue';
import { bangumiApi } from '@/api/bangumiApi';
import { hubApi } from '@/api/hubApi';
import { movieApi } from '@/api/movieApi';
import type { MovieItem } from '@/types';

const AUTO_SWITCH_KEY = 'spatial_album_auto_switch_local';

const dlActive = ref(false);
const dlStatus = ref<'idle' | 'downloading' | 'archiving' | 'ready'>('idle');
const dlProgress = ref(0);
const dlSpeedStr = ref('');
const dlEtaStr = ref('');
const dlClient = ref('');
const readyLocalMovie = ref<MovieItem | null>(null);
const autoSwitchSeq = ref(0);
const autoSwitchToLocal = ref<boolean>((() => {
  try { return localStorage.getItem(AUTO_SWITCH_KEY) !== '0'; } catch { return true; }
})());

let pollTimer: number | null = null;
let watchToken = 0;
let lastSyncAt = 0;
let currentTarget: { title: string; originalTitle: string; mediaType: 'anime' | 'movie' | 'tv'; infoHash: string } | null = null;

function normKey(s: string): string {
  return (s || '').toLowerCase().replace(/[\s_\-.[\]()【】（）:：/\\]+/g, '');
}

function fmtSpeed(bytesPerSec: number): string {
  if (!bytesPerSec || bytesPerSec <= 0) return '';
  if (bytesPerSec < 1024 * 1024) return `${(bytesPerSec / 1024).toFixed(0)} KB/s`;
  return `${(bytesPerSec / (1024 * 1024)).toFixed(1)} MB/s`;
}

function fmtEta(sec: number): string {
  if (!sec || sec <= 0 || sec >= 86400 * 7) return '';
  if (sec < 60) return `${Math.round(sec)}s`;
  const m = Math.floor(sec / 60);
  const s = Math.round(sec % 60);
  if (m < 60) return `${m}m${s ? `${s}s` : ''}`;
  return `${Math.floor(m / 60)}h${m % 60}m`;
}

const QB_DONE_STATES = new Set(['uploading', 'stalledup', 'pausedup', 'queuedup', 'forcedup', 'checkingup', 'stoppedup']);

export function matchLocalEpisodeIndex(localMovie: MovieItem, epNumber?: number | null, fallbackIdx = 0): number {
  const vids = localMovie.videos || [];
  if (!vids.length) return 0;
  if (epNumber && epNumber > 0) {
    const exact = vids.findIndex((v) => v.episode === epNumber);
    if (exact >= 0) return exact;
  }
  return Math.max(0, Math.min(fallbackIdx, vids.length - 1));
}

export function useOnlineDownloadBridge() {
  function setAutoSwitchToLocal(val: boolean) {
    autoSwitchToLocal.value = val;
    try { localStorage.setItem(AUTO_SWITCH_KEY, val ? '1' : '0'); } catch {}
  }

  function stopMonitoring() {
    watchToken += 1;
    if (pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
    dlActive.value = false;
    dlStatus.value = 'idle';
    dlProgress.value = 0;
    dlSpeedStr.value = '';
    dlEtaStr.value = '';
    dlClient.value = '';
    readyLocalMovie.value = null;
    currentTarget = null;
  }

  async function checkTick(tok: number) {
    const tgt = currentTarget;
    if (!tgt || tok !== watchToken) return;
    const tKey = normKey(tgt.title);
    const oKey = normKey(tgt.originalTitle);
    const hashLow = (tgt.infoHash || '').trim().toLowerCase();

    let matchedQb: any = null;
    try {
      const qbRes = await hubApi.hubQbTasks();
      if (tok !== watchToken) return;
      const list = qbRes?.tasks || qbRes?.items || [];
      matchedQb = list.find((t: any) => {
        const th = String(t.hash || t.info_hash || '').toLowerCase();
        if (hashLow && th && (th === hashLow || th.startsWith(hashLow) || hashLow.startsWith(th))) return true;
        const tn = normKey(String(t.name || t.title || ''));
        return Boolean(tn && ((tKey.length >= 2 && tn.includes(tKey)) || (oKey.length >= 3 && tn.includes(oKey))));
      });
    } catch {}

    let matchedBgCompleted = false;
    let matchedBgDownloading = false;
    if (tgt.mediaType === 'anime') {
      try {
        const bgRes = await bangumiApi.getItems({ limit: 30 });
        if (tok !== watchToken) return;
        const related = (bgRes?.items || []).filter((it: any) => {
          const on = normKey(String(it.official_title || it.raw_title || ''));
          return Boolean(on && ((tKey.length >= 2 && on.includes(tKey)) || (oKey.length >= 3 && on.includes(oKey))));
        });
        if (related.some((it: any) => it.status === 'archived' || it.status === 'completed')) matchedBgCompleted = true;
        if (related.some((it: any) => it.status === 'downloading' || it.status === 'queued')) matchedBgDownloading = true;
      } catch {}
    }

    let shouldTrySync = false;
    let shouldCheckLocal = dlStatus.value === 'archiving' || matchedBgCompleted;

    if (matchedQb) {
      dlActive.value = true;
      dlClient.value = 'qB';
      const rawProg = Number(matchedQb.progress ?? 0);
      const pct = rawProg <= 1 ? Math.round(rawProg * 1000) / 10 : Math.round(rawProg * 10) / 10;
      const stLow = String(matchedQb.state || '').toLowerCase();
      const speed = Number(matchedQb.dlspeed || matchedQb.speed || 0);
      const eta = Number(matchedQb.eta || 0);
      dlProgress.value = Math.max(0, Math.min(100, pct));
      dlSpeedStr.value = fmtSpeed(speed);
      dlEtaStr.value = fmtEta(eta);

      if (pct >= 99.5 || QB_DONE_STATES.has(stLow)) {
        dlStatus.value = 'archiving';
        shouldTrySync = true;
        shouldCheckLocal = true;
      } else {
        dlStatus.value = 'downloading';
      }
    } else if (matchedBgDownloading && dlStatus.value !== 'archiving') {
      dlActive.value = true;
      dlClient.value = '追番';
      dlStatus.value = 'downloading';
    } else if (matchedBgCompleted) {
      dlActive.value = true;
      dlStatus.value = 'archiving';
      shouldTrySync = true;
      shouldCheckLocal = true;
    }

    if (shouldTrySync && Date.now() - lastSyncAt > 12000) {
      lastSyncAt = Date.now();
      try {
        if (tgt.mediaType === 'anime') await bangumiApi.syncDownloads();
        else await movieApi.completeSyncDownloads();
      } catch {}
    }

    if (shouldCheckLocal && tok === watchToken) {
      try {
        const res = await movieApi.resolveLocalMovie(tgt.title, tgt.originalTitle);
        if (tok !== watchToken) return;
        if (res?.found && res.movie) {
          readyLocalMovie.value = res.movie as MovieItem;
          dlActive.value = true;
          dlStatus.value = 'ready';
          dlProgress.value = 100;
          dlSpeedStr.value = '';
          dlEtaStr.value = '';
          if (pollTimer !== null) {
            window.clearInterval(pollTimer);
            pollTimer = null;
          }
          if (autoSwitchToLocal.value) {
            autoSwitchSeq.value += 1;
          }
        }
      } catch {}
    }
  }

  function startMonitoring(opts: {
    title: string;
    originalTitle?: string;
    mediaType: 'anime' | 'movie' | 'tv';
    infoHash?: string;
    markStarted?: boolean;
  }) {
    watchToken += 1;
    const tok = watchToken;
    if (pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
    readyLocalMovie.value = null;
    currentTarget = {
      title: opts.title,
      originalTitle: opts.originalTitle || '',
      mediaType: opts.mediaType,
      infoHash: opts.infoHash || '',
    };
    if (opts.markStarted) {
      dlActive.value = true;
      dlStatus.value = 'downloading';
      dlProgress.value = 0;
      dlClient.value = opts.mediaType === 'anime' ? '追番/qB' : 'qB';
    }
    void checkTick(tok);
    pollTimer = window.setInterval(() => {
      void checkTick(tok);
    }, 4000);
  }

  return {
    dlActive, dlStatus, dlProgress, dlSpeedStr, dlEtaStr, dlClient,
    readyLocalMovie, autoSwitchSeq, autoSwitchToLocal,
    setAutoSwitchToLocal, startMonitoring, stopMonitoring,
  };
}

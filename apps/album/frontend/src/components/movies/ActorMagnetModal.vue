<script setup lang="ts">
import { ref, watch } from 'vue';
import { hubApi, movieApi } from '../../api/client';
import { useToast } from '../../composables/useToast';
import type { ActorRemoteWork } from '../../types';
import { rankTorrentResults } from './torrentSmartPick';

const props = defineProps<{
  visible: boolean;
  work: ActorRemoteWork | null;
  hideJav?: boolean;
  dlPaths: { label: string; path: string }[];
  dlDir: string;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'update:dlDir', val: string): void;
  (e: 'download-started'): void;
  (e: 'open-torrent-stream', item: any): void;
}>();

const { showToast } = useToast();

const dlQuery = ref('');
const dlResFilter = ref('');
const dlPreferChinese = ref(true);
const dlLoading = ref(false);
const dlResults = ref<any[]>([]);
const dlError = ref('');
const pushingIdx = ref<number | null>(null);
const searchHistory = ref<any[]>([]);

function onDirChange(val: string) {
  emit('update:dlDir', val);
  if (val) {
    try {
      localStorage.setItem('media_hub_selected_dir', val);
    } catch {}
  }
}

async function loadSearchHistory() {
  try {
    const res = await movieApi.getSearchHistory();
    searchHistory.value = res.items || [];
  } catch {}
}

async function runHubSearch(overrideQuery?: string, allowAutoFallback = true) {
  const q = (overrideQuery !== undefined ? overrideQuery : dlQuery.value).trim();
  if (!q) return;
  dlQuery.value = q;
  dlLoading.value = true;
  dlError.value = '';
  dlResults.value = [];
  try {
    const res = await hubApi.hubSearch({
      query: q,
      type: props.hideJav ? 'movie' : 'auto',
      chinese: dlPreferChinese.value,
      uncensored: false,
      res: dlResFilter.value || null,
      min_seeds: 1,
      sort: 'smart',
    });
    if (!res?.success) {
      throw new Error(res?.error || '检索失败');
    }
    let found = res.results || [];
    const orig = props.work?.original_title?.trim() || '';
    if (!found.length && allowAutoFallback && orig && orig.toLowerCase() !== q.toLowerCase()) {
      const altQ = props.work?.year ? `${orig} ${props.work.year}` : orig;
      const altRes = await hubApi.hubSearch({
        query: altQ,
        type: props.hideJav ? 'movie' : 'auto',
        chinese: dlPreferChinese.value,
        uncensored: false,
        res: dlResFilter.value || null,
        min_seeds: 1,
        sort: 'smart',
      });
      if (altRes?.success && (altRes.results || []).length) {
        found = altRes.results;
        dlQuery.value = altQ;
      }
    }
    dlResults.value = rankTorrentResults(found, {
      preferChinese: dlPreferChinese.value,
      preferRes: dlResFilter.value,
    }).map((r) => r.item);
    if (found.length) {
      movieApi
        .saveSearchHistory({
          query: dlQuery.value,
          search_type: 'movie',
          result_count: found.length,
          meta: props.work
            ? {
                title: props.work.title,
                original_title: props.work.original_title,
                year: props.work.year,
                poster_url: props.work.poster_url,
              }
            : {},
          results: found.slice(0, 12),
        })
        .then((h) => {
          searchHistory.value = h.items || [];
        })
        .catch(() => {});
    }
  } catch (err: any) {
    dlError.value = err?.message || '连接 8090 影视中枢失败，请确认下载服务已运行';
  } finally {
    dlLoading.value = false;
  }
}

async function pushToAria2(item: any, idx: number) {
  pushingIdx.value = idx;
  try {
    if (props.dlDir) {
      try {
        localStorage.setItem('media_hub_selected_dir', props.dlDir);
      } catch {}
    }
    const res = await hubApi.hubDownload({
      magnet: item.magnet,
      title: item.title,
      dir: props.dlDir,
      torrent_url: item.torrent_url || '',
      code: item.code || '',
      type: 'movie',
      size: item.size || '',
      seeders: item.seeders || 0,
      resolution: item.resolution || '',
      source: item.source || '',
      hash: item.hash || '',
      tags: item.tags || [],
      record_history: true,
    });
    if (!res?.success) throw new Error(res?.error || '推送 Aria2 失败');
    await movieApi.trackDownload({
      title: props.work?.title || item.title,
      original_title: props.work?.original_title || '',
      poster_url: props.work?.poster_url || '',
      year: props.work?.year || '',
      media_type: props.work?.media_type || 'movie',
      category: props.work?.media_type === 'tv' ? 'series' : 'movie',
      gid: String(res.gid || ''),
      info_hash: String(item.hash || ''),
      save_dir: props.dlDir || '',
      client: 'aria2',
      status: 'downloading',
      progress: 0,
      size_total: item.size || '',
      speed_str: '已推入 Aria2',
    });
    emit('download-started');
    showToast(`✅ 已推入 Aria2 下载并加入影视墙进度：${props.work?.title || item.title}`, 'ok', 3500);
  } catch (err: any) {
    showToast(`推送 Aria2 失败: ${err.message}`, 'error');
  } finally {
    pushingIdx.value = null;
  }
}

async function pushToQb(item: any, idx: number) {
  pushingIdx.value = idx;
  try {
    if (!item.magnet) throw new Error('该条目缺少磁力链接');
    const res = await hubApi.hubQbPush({
      magnets: [item.magnet],
      category: 'Movie',
      savepath: props.dlDir || '',
    });
    if (!res?.success) throw new Error(res?.error || '推送 qBittorrent 失败');
    await movieApi.trackDownload({
      title: props.work?.title || item.title,
      original_title: props.work?.original_title || '',
      poster_url: props.work?.poster_url || '',
      year: props.work?.year || '',
      media_type: props.work?.media_type || 'movie',
      category: props.work?.media_type === 'tv' ? 'series' : 'movie',
      info_hash: String(item.hash || ''),
      save_dir: props.dlDir || '',
      client: 'qb',
      status: 'downloading',
      progress: 5,
      size_total: item.size || '',
      speed_str: 'qB 下载中',
    });
    emit('download-started');
    showToast(`🟢 已推送至 qBittorrent 并加入影视墙进度：${props.work?.title || item.title}`, 'ok', 3500);
  } catch (err: any) {
    showToast(`推送 qBittorrent 失败: ${err.message}`, 'error');
  } finally {
    pushingIdx.value = null;
  }
}

async function copyMagnet(magnet: string) {
  try {
    await navigator.clipboard.writeText(magnet);
    showToast('已复制磁力链接', 'ok', 1800);
  } catch {
    showToast('复制失败，请手动复制', 'warn');
  }
}

watch(
  () => [props.visible, props.work] as const,
  ([visible, work]) => {
    if (!visible || !work) return;
    const qBase = work.title || work.original_title || '';
    dlQuery.value = work.year && !qBase.includes(work.year) ? `${qBase} ${work.year}` : qBase;
    dlResFilter.value = '';
    dlResults.value = [];
    dlError.value = '';
    void loadSearchHistory();
    void runHubSearch();
  },
  { immediate: true }
);
</script>

<template>
  <div v-if="visible && work" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box map-dl-modal">
      <div class="modal-header">
        <span>⬇️ 检索资源并推送下载 · {{ work.title }} <template v-if="work.year">({{ work.year }})</template></span>
        <button class="modal-close" @click="emit('close')">✕</button>
      </div>

      <div class="map-dl-controls">
        <input
          v-model="dlQuery"
          type="text"
          class="map-dl-query"
          placeholder="输入片名、原名或年份..."
          @keyup.enter="runHubSearch()"
        />
        <button
          v-if="work.original_title && work.original_title !== work.title"
          class="btn-sm"
          title="用原外文片名重新检索（常可搜出更多高清种源）"
          @click="runHubSearch(work.year ? `${work.original_title} ${work.year}` : work.original_title)"
        >
          🔤 用原名搜 ({{ work.original_title }})
        </button>
        <select v-model="dlResFilter" class="map-dl-res" @change="runHubSearch()">
          <option value="">全分辨率</option>
          <option value="4K">仅 4K</option>
          <option value="1080p">仅 1080P</option>
        </select>
        <label class="chk-lbl map-dl-chk">
          <input v-model="dlPreferChinese" type="checkbox" @change="runHubSearch()" />
          中字/国语优先
        </label>
        <button class="primary btn-sm" :disabled="dlLoading" @click="runHubSearch()">
          {{ dlLoading ? '搜索中...' : '🔎 搜索磁力' }}
        </button>
      </div>

      <div class="map-dl-dirrow">
        <span>保存目录：</span>
        <select
          v-if="dlPaths.length"
          :value="dlDir"
          class="map-dl-dir-input"
          @change="onDirChange(($event.target as HTMLSelectElement).value)"
        >
          <option v-for="p in dlPaths" :key="p.path" :value="p.path">{{ p.label }} ({{ p.path }})</option>
        </select>
        <input
          v-else
          :value="dlDir"
          type="text"
          class="map-dl-dir-input"
          placeholder="留空则使用下载器默认保存目录"
          @input="onDirChange(($event.target as HTMLInputElement).value)"
        />
      </div>

      <div v-if="searchHistory.length" class="map-dl-dirrow map-dl-history">
        <span>🕒 最近检索记录：</span>
        <button
          v-for="h in searchHistory.slice(0, 6)"
          :key="h.id"
          class="btn-sm map-dl-hist-btn"
          :title="`秒恢复「${h.query}」的 ${h.result_count} 条结果`"
          @click="dlQuery = h.query; dlResults = h.results || []; dlError = ''"
        >
          {{ h.query }} ({{ h.result_count }})
        </button>
      </div>

      <div class="map-dl-results">
        <div v-if="dlLoading" class="map-dl-empty">⏳ 正在跨站检索高清片源（SolidTorrents / TPB / Nyaa / Jackett）...</div>
        <div v-else-if="dlError" class="map-dl-empty map-dl-err">⚠️ {{ dlError }}</div>
        <div v-else-if="!dlResults.length" class="map-dl-empty">
          未找到匹配种源，可尝试点击上方「🔤 用原名搜」或去掉年份后重新搜索。
        </div>
        <div v-for="(item, idx) in dlResults" :key="`${item.hash || item.title}-${idx}`" class="map-dl-row">
          <div class="map-dl-info">
            <div class="map-dl-title">
              <span v-if="item.recommended || idx === 0" class="tag tag-success-soft map-dl-pick">⚡ 智能优选</span>
              {{ item.title }}
            </div>
            <div class="map-dl-meta">
              <span v-if="item.resolution && item.resolution !== 'Unknown'" class="tag">{{ item.resolution }}</span>
              <span v-if="item.size" class="tag">{{ item.size }}</span>
              <span class="tag tag-seeder">🌱 做种 {{ item.seeders || 0 }}</span>
              <span v-if="item.source" class="tag">{{ item.source }}</span>
              <span v-for="tg in (item.tags || []).slice(0, 3)" :key="tg" class="tag">{{ tg }}</span>
            </div>
          </div>
          <div class="map-dl-btns">
            <button
              v-if="item.magnet || item.torrent_url"
              class="primary btn-sm"
              title="免下载直接通过 TorrServer 在线观看"
              @click="emit('open-torrent-stream', item)"
            >
              ⚡ 在线播
            </button>
            <button class="btn-sm" :disabled="pushingIdx === idx" @click="pushToAria2(item, idx)">⬇️ Aria2</button>
            <button class="btn-sm" :disabled="pushingIdx === idx" title="推送到 qBittorrent" @click="pushToQb(item, idx)">
              🟢 qB
            </button>
            <button v-if="item.magnet" class="btn-sm" title="复制磁力链接" @click="copyMagnet(item.magnet)">📋</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.map-dl-modal {
  max-width: 860px;
  width: 94vw;
  max-height: 88vh;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.map-dl-controls {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.map-dl-query {
  flex: 1;
  min-width: 180px;
}
.map-dl-res {
  width: 100px;
}
.map-dl-chk {
  font-size: 12px;
}
.map-dl-dirrow {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--fg-muted);
}
.map-dl-dir-input {
  flex: 1;
  max-width: 420px;
}
.map-dl-history {
  gap: 6px;
}
.map-dl-hist-btn {
  font-size: 11px;
  padding: 2px 8px;
}
.map-dl-results {
  display: flex;
  flex-direction: column;
  gap: 8px;
  overflow-y: auto;
  max-height: 55vh;
  padding-right: 4px;
}
.map-dl-empty {
  padding: 28px 12px;
  text-align: center;
  color: var(--fg-muted);
  font-size: 13px;
}
.map-dl-err {
  color: var(--danger);
}
.map-dl-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  border: 1px solid var(--border-subtle);
}
.map-dl-info {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.map-dl-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--fg-default);
  word-break: break-word;
}
.map-dl-pick {
  margin-right: 6px;
}
.map-dl-meta {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.map-dl-btns {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}
@media (max-width: 680px) {
  .map-dl-row {
    flex-direction: column;
    align-items: stretch;
  }
}
</style>

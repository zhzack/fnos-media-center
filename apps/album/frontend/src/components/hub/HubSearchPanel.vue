<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { useRouter } from 'vue-router';
import { api, movieApi } from '../../api/client';
import { useToast } from '../../composables/useToast';
import type { SearchHistoryEntry } from '../../types';
import { pickBestTorrent } from '../movies/torrentSmartPick';
import HubSourceMatrixBar from './HubSourceMatrixBar.vue';
import { useOnlineCinema } from '@/domains/cinema/composables/useOnlineCinema';

const props = defineProps<{
  paths: any[];
  selectedDir: string;
  hideJav?: boolean;
  externalQuery?: string;
  externalTrigger?: number;
}>();

const emit = defineEmits<{
  (e: 'update:selectedDir', val: string): void;
  (e: 'refresh-tasks'): void;
  (e: 'sync-movies'): void;
}>();

const router = useRouter();
const { showToast } = useToast();
const onlineCinema = useOnlineCinema();

const query = ref('');
const searchType = ref('auto');
const selectedSources = ref<string[]>(['solidtorrents', 'apibay', 'nyaa', 'acgnx', 'torznab']);
const preferChinese = ref(true);
const preferUncensored = ref(false);
const resFilter = ref<string>('');
const sortMode = ref<'smart' | 'seeds' | 'size'>('smart');
const minSeeds = ref(1);

const searching = ref(false);
const verifyingTrackers = ref(false);
const batchBusy = ref(false);
const results = ref<any[]>([]);
const resultType = ref<'movie' | 'jav' | ''>('');
const movieMeta = ref<any>(null);
const hasChinese = ref(false);
const extractedCodes = ref<string[]>([]);
const blockedNotice = ref('');
const selectedIndices = ref<Set<number>>(new Set());
const searchHistory = ref<SearchHistoryEntry[]>([]);
const smartDownloading = ref(false);
function openOnlineSearchPage() {
  const q = query.value.trim();
  if (!q) return showToast('请先输入片名或番剧名', 'warn');
  const poster = movieMeta.value?.poster ? `https://image.tmdb.org/t/p/w500${movieMeta.value.poster}` : '';
  onlineCinema.openOnlineMedia({ title: movieMeta.value?.title || q, originalTitle: movieMeta.value?.original_title || '', year: movieMeta.value?.year || '', posterUrl: poster, mediaType: searchType.value === 'anime' ? 'anime' : 'movie', tmdbId: movieMeta.value?.tmdb_id || movieMeta.value?.id, saveDir: props.selectedDir || '', returnRoute: { name: 'hub' } }, { autoPlay: false, router });
}
function openStreamModal(item: any) {
  const poster = movieMeta.value?.poster ? `https://image.tmdb.org/t/p/w500${movieMeta.value.poster}` : '';
  onlineCinema.openOnlineMedia({ title: movieMeta.value?.title || item.title || query.value, originalTitle: movieMeta.value?.original_title || '', year: movieMeta.value?.year || '', posterUrl: poster, mediaType: searchType.value === 'anime' ? 'anime' : 'movie', tmdbId: movieMeta.value?.tmdb_id || movieMeta.value?.id, saveDir: props.selectedDir || '', initialMagnet: item.magnet || '', initialTorrentUrl: item.torrent_url || '', returnRoute: { name: 'hub' } }, { autoPlay: true, router });
}

async function loadSearchHistory() {
  try {
    const res = await movieApi.getSearchHistory();
    searchHistory.value = res.items || [];
  } catch {}
}

function restoreFromHistory(entry: SearchHistoryEntry) {
  query.value = entry.query;
  resultType.value = (entry.search_type as 'movie' | 'jav') || 'movie';
  movieMeta.value = entry.meta || null;
  results.value = entry.results || [];
  selectedIndices.value = new Set();
  showToast(`已从记录秒恢复「${entry.query}」的 ${results.value.length} 条结果`, 'ok', 2200);
}

async function deleteHistoryEntry(id: string) {
  try {
    const res = await movieApi.deleteSearchHistory(id);
    searchHistory.value = res.items || [];
  } catch {}
}

onMounted(() => {
  void loadSearchHistory();
});

watch(
  () => props.hideJav,
  (hidden) => {
    if (hidden) {
      if (searchType.value === 'jav') searchType.value = 'auto';
      preferUncensored.value = false;
      if (resultType.value === 'jav') {
        results.value = [];
        resultType.value = '';
        extractedCodes.value = [];
      }
    }
  }
);

watch(
  () => [props.externalQuery, props.externalTrigger],
  ([newQ, trig]) => {
    if (typeof newQ === 'string' && newQ.trim() && Number(trig) > 0) {
      query.value = newQ.trim();
      searchType.value = props.hideJav ? 'auto' : 'jav';
      void handleSearch();
    }
  }
);

const allSelected = computed(
  () => results.value.length > 0 && selectedIndices.value.size === results.value.length
);

const selectedItems = computed(() =>
  Array.from(selectedIndices.value)
    .sort((a, b) => a - b)
    .map((idx) => results.value[idx])
    .filter(Boolean)
);

function toggleSelectAll() {
  if (allSelected.value) {
    selectedIndices.value = new Set();
  } else {
    selectedIndices.value = new Set(results.value.map((_, i) => i));
  }
}

function toggleItem(idx: number) {
  const next = new Set(selectedIndices.value);
  if (next.has(idx)) next.delete(idx);
  else next.add(idx);
  selectedIndices.value = next;
}

async function handleSearch() {
  const q = query.value.trim();
  if (!q) {
    showToast('请输入想要搜索的片名或内容', 'warn');
    return;
  }
  searching.value = true;
  results.value = [];
  movieMeta.value = null;
  extractedCodes.value = [];
  blockedNotice.value = '';
  selectedIndices.value = new Set();

  try {
    const res = await api.hubSearch({
      query: q,
      type: props.hideJav && (searchType.value === 'jav' || searchType.value === 'anime_adult') ? 'movie' : searchType.value,
      sources: selectedSources.value,
      chinese: preferChinese.value,
      uncensored: props.hideJav ? false : preferUncensored.value,
      res: resFilter.value || null,
      min_seeds: Number(minSeeds.value) || 0,
      sort: sortMode.value,
    });
    if (!res.success) {
      if (res.blocked) blockedNotice.value = res.error || '目标网站开启了人机验证';
      throw new Error(res.error || '检索失败');
    }
    results.value = res.results || [];
    resultType.value = res.type || 'movie';
    movieMeta.value = res.meta || null;
    hasChinese.value = Boolean(res.has_chinese);
    extractedCodes.value = res.extracted_codes || [];
    showToast(`找到 ${results.value.length} 条资源`, results.value.length ? 'ok' : 'info');
    if (results.value.length) {
      movieApi
        .saveSearchHistory({
          query: q,
          search_type: resultType.value || 'movie',
          result_count: results.value.length,
          meta: movieMeta.value || {},
          results: results.value.slice(0, 15),
        })
        .then((h) => {
          searchHistory.value = h.items || [];
        })
        .catch(() => {});
    }
  } catch (err: any) {
    showToast('检索失败: ' + err.message, 'error');
  } finally {
    searching.value = false;
  }
}

async function handleSmartAutoDownload() {
  const q = query.value.trim();
  if (!q) {
    showToast('请先输入想要智能找源下载的片名', 'warn');
    return;
  }
  smartDownloading.value = true;
  try {
    if (!results.value.length || query.value.trim() !== q) {
      await handleSearch();
    }
    const picked = pickBestTorrent(results.value, {
      preferChinese: preferChinese.value,
      preferRes: resFilter.value,
    });
    const best = picked?.item || results.value[0];
    if (!best) {
      showToast('暂未找到可自动下载的健康种源', 'warn');
      return;
    }
    if (picked?.reasons?.length) {
      showToast(`🎯 智能优选命中：${picked.reasons.join(' · ')}`, 'info', 2500);
    }
    await handleDownload(best);
  } finally {
    smartDownloading.value = false;
  }
}

async function handleStartMultiSourceRace() {
  const q = query.value.trim();
  if (!results.value.length && !q) {
    showToast('请先搜索或输入想要多源竞速下载的片名', 'warn');
    return;
  }
  smartDownloading.value = true;
  try {
    if (!results.value.length) {
      await handleSearch();
    }
    const chosen = selectedItems.value.length ? selectedItems.value : results.value;
    const pool = selectedItems.value.length
      ? [...selectedItems.value, ...results.value.filter((_, idx) => !selectedIndices.value.has(idx))]
      : [...results.value];
    if (!pool.length) {
      showToast('暂无可启动多源竞速的有效磁力/种子', 'warn');
      return;
    }
    const posterUrl = movieMeta.value?.poster ? `https://image.tmdb.org/t/p/w500${movieMeta.value.poster}` : '';
    const conc = Math.min(Math.max(2, selectedItems.value.length || 2), Math.min(3, pool.length));
    await movieApi.startDownloadRace({
      title: movieMeta.value?.title || q || chosen[0].title,
      original_title: movieMeta.value?.original_title || '',
      poster_url: posterUrl,
      year: movieMeta.value?.year || '',
      media_type: resultType.value === 'jav' ? 'jav' : 'movie',
      category: resultType.value === 'jav' && !props.hideJav ? 'jav' : 'movie',
      save_dir: props.selectedDir || '',
      replace_mode: 'none',
      concurrency: conc,
      min_speed_kbps: 150,
      stall_timeout_sec: 90,
      auto_cancel_others: true,
      candidates: pool.slice(0, 12),
    });
    showToast(
      `🏁 已启动 ${conc} 源并发竞速下载（共 ${Math.min(12, pool.length)} 条备用源），低速自动切换，首个完成后自动删其余慢任务！`,
      'ok',
      4500
    );
    emit('refresh-tasks');
  } catch (err: any) {
    showToast('启动多源竞速失败: ' + err.message, 'error');
  } finally {
    smartDownloading.value = false;
  }
}

async function handleDownload(item: any) {
  try {
    const res = await api.hubDownload({
      magnet: item.magnet,
      title: item.title,
      dir: props.selectedDir,
      torrent_url: item.torrent_url || '',
      code: item.code || '',
      type: resultType.value || 'movie',
      size: item.size || '',
      seeders: item.seeders || 0,
      resolution: item.resolution || '',
      source: item.source || '',
      hash: item.hash || '',
      tags: item.tags || [],
      record_history: true,
    });
    if (!res.success) throw new Error(res.error || '添加失败');
    const viaTag = res.via === 'torrent' ? '（种子直通免元数据等待）' : '';
    const posterUrl = movieMeta.value?.poster ? `https://image.tmdb.org/t/p/w500${movieMeta.value.poster}` : '';
    void movieApi.trackDownload({
      title: movieMeta.value?.title || item.title,
      original_title: movieMeta.value?.original_title || '',
      poster_url: posterUrl,
      year: movieMeta.value?.year || '',
      category: resultType.value === 'jav' && !props.hideJav ? 'jav' : 'movie',
      gid: String(res.gid || ''),
      info_hash: String(item.hash || ''),
      save_dir: props.selectedDir || '',
      client: 'aria2',
      status: 'downloading',
      progress: 0,
      size_total: item.size || '',
      speed_str: '已推入 Aria2',
    });
    showToast(`已推送至 Aria2 下载${viaTag}，可在影视墙查看进度：${movieMeta.value?.title || item.title}`, 'ok');
    emit('refresh-tasks');
  } catch (err: any) {
    showToast('推送下载失败: ' + err.message, 'error');
  }
}

async function handlePushQb(items: any[]) {
  if (!items.length) return showToast('请先勾选至少一条资源', 'warn');
  batchBusy.value = true;
  try {
    const magnets = items.map((x) => x.magnet).filter(Boolean);
    const res = await api.hubQbPush({
      magnets,
      category: resultType.value === 'jav' && !props.hideJav ? 'JAV' : 'Movie',
      savepath: props.selectedDir || '',
    });
    if (!res.success) throw new Error(res.error || '推送 qBittorrent 失败');
    const posterUrl = movieMeta.value?.poster ? `https://image.tmdb.org/t/p/w500${movieMeta.value.poster}` : '';
    if (items[0]) {
      void movieApi.trackDownload({
        title: movieMeta.value?.title || items[0].title,
        original_title: movieMeta.value?.original_title || '',
        poster_url: posterUrl,
        year: movieMeta.value?.year || '',
        category: resultType.value === 'jav' && !props.hideJav ? 'jav' : 'movie',
        info_hash: String(items[0].hash || ''),
        save_dir: props.selectedDir || '',
        client: 'qb',
        status: 'downloading',
        progress: 5,
        size_total: items[0].size || '',
        speed_str: 'qB 下载中',
      });
    }
    showToast(`已推送 ${res.count} 条任务到 qBittorrent (${res.host}) 并同步至影视墙进度`, 'ok');
  } catch (err: any) {
    showToast('qBittorrent 推送失败: ' + err.message, 'error');
  } finally {
    batchBusy.value = false;
  }
}

async function handleBatchDownload() {
  const list = selectedItems.value;
  if (!list.length) return showToast('请先勾选至少一条资源', 'warn');
  batchBusy.value = true;
  let okCount = 0;
  try {
    for (const item of list) {
      const res = await api.hubDownload({
        magnet: item.magnet,
        title: item.title,
        dir: props.selectedDir,
        torrent_url: item.torrent_url || '',
        code: item.code || '',
        type: resultType.value || 'movie',
        size: item.size || '',
        seeders: item.seeders || 0,
        resolution: item.resolution || '',
        source: item.source || '',
        hash: item.hash || '',
        tags: item.tags || [],
        record_history: true,
      });
      if (res.success) okCount++;
    }
    showToast(`批量下发完成：${okCount}/${list.length} 条已推入 Aria2`, okCount ? 'ok' : 'warn');
    emit('refresh-tasks');
  } finally {
    batchBusy.value = false;
  }
}

async function handleVerifyTrackers() {
  const targetList = selectedItems.value.length ? selectedItems.value : results.value.slice(0, 12);
  const hashes = targetList.map((x) => x.hash).filter(Boolean);
  if (!hashes.length) return showToast('没有可校验的种子 Hash', 'warn');
  verifyingTrackers.value = true;
  try {
    const res = await api.hubVerifyTrackers(hashes);
    if (!res.success) throw new Error(res.error || '探测失败');
    const stats = res.stats || {};
    let hitCount = 0;
    results.value = results.value.map((r) => {
      if (r.hash && stats[r.hash]) {
        hitCount++;
        return {
          ...r,
          verified_seeds: stats[r.hash].seeders,
          verified_leechers: stats[r.hash].leechers,
          verified_tracker: stats[r.hash].tracker,
        };
      }
      return r;
    });
    showToast(`实时 UDP Tracker 校验完成，命中 ${hitCount}/${hashes.length} 条做种信息`, 'ok');
  } catch (err: any) {
    showToast('Tracker 探针失败: ' + err.message, 'error');
  } finally {
    verifyingTrackers.value = false;
  }
}

async function handleArchiveSelected() {
  const list = selectedItems.value.length ? selectedItems.value : results.value.slice(0, 10);
  if (!list.length) return;
  try {
    const res = await api.hubHistoryArchive({
      type: resultType.value || 'movie',
      items: list,
    });
    if (!res.success) throw new Error(res.error || '归档失败');
    showToast(`已归档 ${res.archived} 条记录并更新 magnets.txt`, 'ok');
  } catch (err: any) {
    showToast('归档失败: ' + err.message, 'error');
  }
}

async function copyText(text: string, msg = '已复制到剪贴板') {
  try {
    await navigator.clipboard.writeText(text);
    showToast(msg, 'ok');
  } catch {
    showToast('浏览器剪贴板写入失败，请手动复制', 'warn');
  }
}

function copySelectedMagnets() {
  const list = selectedItems.value.length ? selectedItems.value : results.value;
  const text = list.map((x) => x.magnet).filter(Boolean).join('\n');
  if (!text) return;
  void copyText(text, `已复制 ${list.length} 条磁力链接`);
}
</script>

<template>
  <div style="display: flex; flex-direction: column; gap: 12px;">
    <!-- Search Controls -->
    <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
      <div class="toolbar" style="margin: 0;">
        <input
          v-model="query"
          type="text"
          :placeholder="hideJav ? '输入电影片名、剧集或番剧名 (如 奥本海默、葬送的芙莉莲)...' : '输入电影/番剧名、番号或网址...'"
          style="min-width: 280px; flex: 1;"
          @keyup.enter="handleSearch"
        />
        <button class="primary" :disabled="searching" @click="handleSearch">{{ searching ? '⏳ 检索中...' : '🔍 全网搜片' }}</button>
        <button class="btn-sm" style="background: var(--success-surface); border-color: var(--success); color: var(--success);" :disabled="searching || smartDownloading" title="自动全网检索并一键下载最优健康高清片源" @click="handleSmartAutoDownload">{{ smartDownloading ? '⏳ 优选下载中...' : '⚡ 智能找源一键下' }}</button>
        <button class="btn-sm" style="background: var(--brand-surface); border-color: var(--brand); color: var(--brand);" :disabled="searching || smartDownloading" title="同时保留 2 个以上不同片源并发竞速，低速自动切换备用源，首个完成后自动删除其余慢速任务" @click="handleStartMultiSourceRace">🏁 多源竞速下</button>
        <button class="btn-sm" title="进入统一影院详情/播放器在线观看" @click="openOnlineSearchPage">📺 在线直看</button>
      </div>
      <HubSourceMatrixBar v-model="searchType" v-model:selected-sources="selectedSources" :hide-jav="hideJav" />

      <!-- 最近搜索与已查片源记录（点击秒恢复，无需重搜） -->
      <div
        v-if="searchHistory.length"
        style="display: flex; align-items: center; gap: 6px; flex-wrap: wrap; padding-top: 6px; border-top: 1px dashed var(--border-subtle);"
      >
        <span class="meta" style="font-size: 11px;">🕒 搜索记录:</span>
        <span v-for="entry in searchHistory.slice(0, 10)" :key="entry.id" style="display: inline-flex; align-items: center; gap: 4px; background: var(--bg-sunken); border: 1px solid var(--border-default); border-radius: 999px; padding: 2px 8px; font-size: 11px;">
          <button style="background: none; border: none; color: var(--fg-default); cursor: pointer; padding: 0; font-size: 11px;" :title="`点击立即恢复「${entry.query}」已记录的 ${entry.result_count} 条结果`" @click="restoreFromHistory(entry)">
            {{ entry.query }} ({{ entry.result_count }})
          </button>
          <button style="background: none; border: none; color: var(--fg-muted); cursor: pointer; padding: 0 0 0 2px; font-size: 10px;" title="删除该条记录" @click="deleteHistoryEntry(entry.id)">✕</button>
        </span>
      </div>

      <!-- Filter Chips + Directory Picker -->
      <div style="display: flex; flex-wrap: wrap; gap: 10px; align-items: center; justify-content: space-between; padding-top: 8px; border-top: 1px solid var(--border);">
        <div style="display: flex; gap: 10px; flex-wrap: wrap; align-items: center;">
          <label class="chk-lbl">
            <input v-model="preferChinese" type="checkbox" />
            <span>🇨🇳 中字 / 国语优先</span>
          </label>
          <label v-if="!hideJav" class="chk-lbl">
            <input v-model="preferUncensored" type="checkbox" />
            <span>🔓 无码破解优先</span>
          </label>
          <select v-model="resFilter" title="分辨率过滤">
            <option value="">🎞️ 全部分辨率</option>
            <option value="4k">4K UHD</option>
            <option value="1080p">1080p</option>
            <option value="720p">720p</option>
          </select>
          <select v-model="sortMode" title="排序策略">
            <option value="smart">⚡ 智能推荐排序</option>
            <option value="seeds">🟢 按做种数排序</option>
            <option value="size">💾 按文件体积排序</option>
          </select>
          <label style="display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: var(--muted);">
            <span>最少做种:</span>
            <input v-model.number="minSeeds" type="number" min="0" max="500" style="width: 64px; padding: 4px 6px;" />
          </label>
        </div>

        <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center; flex: 1; min-width: 280px; justify-content: flex-end;">
          <span class="meta">保存目录:</span>
          <select
            :value="selectedDir"
            style="max-width: 260px;"
            @change="emit('update:selectedDir', ($event.target as HTMLSelectElement).value)"
          >
            <option v-for="p in paths" :key="p.path || p" :value="p.path || p">
              {{ p.name ? `${p.name} (${p.path})` : p }}
            </option>
          </select>
          <input
            :value="selectedDir"
            type="text"
            placeholder="或输入自定义保存路径"
            style="min-width: 180px; max-width: 240px;"
            @input="emit('update:selectedDir', ($event.target as HTMLInputElement).value)"
          />
          <button class="btn-sm" @click="emit('sync-movies')">🍿 同步影视墙</button>
        </div>
      </div>
    </div>

    <!-- Cloudflare Warning -->
    <div v-if="blockedNotice" class="row-card" style="border-color: var(--warning); background: var(--warning-surface);">
      <span style="font-size: 13px; color: var(--warning);">⚠️ {{ blockedNotice }}</span>
    </div>

    <!-- Extracted URL Codes -->
    <div v-if="!hideJav && extractedCodes.length" class="row-card" style="gap: 8px; flex-wrap: wrap;">
      <span class="meta">✂️ 从网页识别出 {{ extractedCodes.length }} 个番号：</span>
      <span v-for="c in extractedCodes" :key="c" class="tag live">{{ c }}</span>
    </div>

    <!-- TMDB Movie Banner -->
    <div v-if="resultType === 'movie' && movieMeta" class="row-card" style="gap: 16px; align-items: flex-start;">
      <img
        v-if="movieMeta.poster"
        :src="`https://image.tmdb.org/t/p/w300${movieMeta.poster}`"
        style="width: 84px; aspect-ratio: 2/3; object-fit: cover; border-radius: 8px; flex-shrink: 0; background: var(--ui-bg-deep);"
      />
      <div style="flex: 1; display: flex; flex-direction: column; gap: 6px;">
        <div style="display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap;">
          <strong style="font-size: 17px; color: var(--ui-text-bright);">{{ movieMeta.title }}</strong>
          <span v-if="movieMeta.original_title" class="meta">({{ movieMeta.original_title }})</span>
        </div>
        <div style="display: flex; gap: 8px; flex-wrap: wrap;">
          <span v-if="movieMeta.year" class="tag">📅 {{ movieMeta.year }}</span>
          <span v-if="movieMeta.rating" class="tag" style="color: var(--ui-warn);">★ {{ Number(movieMeta.rating).toFixed(1) }}</span>
          <span class="tag art">🎬 TMDB 官方信息</span>
        </div>
        <p style="margin: 0; font-size: 12px; color: var(--ui-text-soft); line-height: 1.5;">
          {{ movieMeta.overview || '暂无剧情简介。' }}
        </p>
      </div>
    </div>

    <!-- No-Chinese Tip -->
    <div
      v-if="resultType === 'movie' && preferChinese && !hasChinese && results.length"
      class="row-card"
      style="border-color: var(--warning); background: var(--warning-surface);"
    >
      <span style="font-size: 12px; color: var(--warning);">
        💡 当前影片未找到内嵌中文字幕压制版，已自动为您优选最高清晰度、做种最多的高清原盘/原声资源（可在播放器挂载外挂字幕）。
      </span>
    </div>

    <!-- Results List + Batch Action Bar -->
    <div v-if="results.length" style="display: flex; flex-direction: column; gap: 8px;">
      <div class="row-card" style="justify-content: space-between; flex-wrap: wrap; gap: 8px; padding: 8px 12px; background: var(--surface2);">
        <div style="display: flex; gap: 10px; align-items: center;">
          <label class="chk-lbl">
            <input :checked="allSelected" type="checkbox" @change="toggleSelectAll" />
            <strong>全选 ({{ selectedIndices.size }} / {{ results.length }})</strong>
          </label>
        </div>
        <div style="display: flex; gap: 6px; flex-wrap: wrap;">
          <button class="btn-sm" :disabled="verifyingTrackers" @click="handleVerifyTrackers">
            {{ verifyingTrackers ? '⏳ 校验中...' : '📡 UDP Tracker 实时校验做种' }}
          </button>
          <button class="btn-sm" :disabled="batchBusy || !selectedIndices.size" @click="handleBatchDownload">
            ⬇️ 批量下 Aria2
          </button>
          <button
            class="btn-sm"
            style="border-color: var(--brand); color: var(--brand);"
            :disabled="smartDownloading || !results.length"
            title="将勾选的多个片源同时并发竞速下载（其余作备用），低速自动切换，首个完成后自动取消其他任务"
            @click="handleStartMultiSourceRace"
          >
            🏁 竞速并发下 ({{ Math.min(3, Math.max(2, selectedIndices.size || 2)) }} 源)
          </button>
          <button class="btn-sm" :disabled="batchBusy || !selectedIndices.size" @click="handlePushQb(selectedItems)">
            📤 批量推 qBittorrent
          </button>
          <button class="btn-sm" @click="handleArchiveSelected">💾 归档台账</button>
          <button class="btn-sm" @click="copySelectedMagnets">📋 复制磁链</button>
        </div>
      </div>

      <div v-for="(item, idx) in results" :key="idx" class="row-card" style="gap: 10px; align-items: center;">
        <input :checked="selectedIndices.has(idx)" type="checkbox" @change="toggleItem(idx)" />
        <div style="flex: 1; overflow: hidden;">
          <div style="font-weight: 600; font-size: 13px; color: var(--ui-text-strong); word-break: break-word;">
            <span
              v-if="item.recommended || idx === 0"
              class="tag"
              style="background: var(--success-surface); color: var(--success); border: 1px solid var(--success); margin-right: 6px;"
            >
              ⚡ 智能优选
            </span>
            <span v-if="item.code" class="tag live" style="margin-right: 6px;">{{ item.code }}</span>
            {{ item.title }}
          </div>
          <div style="display: flex; gap: 6px; flex-wrap: wrap; margin-top: 5px; align-items: center;">
            <span class="tag art">{{ item.resolution || 'HD' }}</span>
            <span class="tag">💾 {{ item.size }}</span>
            <span class="tag">🟢 做种 {{ item.seeders }}</span>
            <span
              v-if="item.verified_seeds !== undefined"
              class="tag"
              style="background: var(--success-surface); color: var(--success); border: 1px solid var(--success);"
              :title="item.verified_tracker || ''"
            >
              📡 实测在线 {{ item.verified_seeds }}
            </span>
            <span class="tag">{{ item.source }}</span>
            <span v-if="item.torrent_url" class="tag" title="支持预载 .torrent 种子文件直通下载">⚡ 种子直通</span>
            <span v-for="t in (item.tags || [])" :key="t" class="tag live">{{ t }}</span>
          </div>
        </div>
        <div style="display: flex; gap: 6px; flex-wrap: wrap; flex-shrink: 0;">
          <button class="primary btn-sm" @click="handleDownload(item)">⬇️ 下载</button>
          <button class="btn-sm" style="border-color: var(--brand); color: var(--brand);" title="通过 TorrServer 边下边播（免等待下载完成）" @click="openStreamModal(item)">⚡ 边下边播</button>
          <button class="btn-sm" title="推送到 qBittorrent WebUI" @click="handlePushQb([item])">📤 qB</button>
          <a :href="item.magnet" class="btn-sm" style="text-decoration: none; display: inline-flex; align-items: center; padding: 5px 10px; border: 1px solid var(--border); border-radius: 6px; color: var(--ui-text-soft); background: var(--surface2);" title="调用本地默认 BT 客户端打开 (迅雷/BitComet/qB)">🧲 打开</a>
          <button class="btn-sm" @click="copyText(item.magnet)">📋</button>
        </div>
      </div>
    </div>
  </div>
</template>

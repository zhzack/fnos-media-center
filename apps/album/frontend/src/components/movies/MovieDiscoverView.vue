<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { api, movieApi } from '../../api/client';
import { useToast } from '../../composables/useToast';
import type { DiscoverItem, WatchlistItem } from '../../types';
import { pickBestTorrent, rankTorrentResults } from './torrentSmartPick';
import { useOnlineCinema } from '@/domains/cinema/composables/useOnlineCinema';

const props = defineProps<{
  mode: 'discover' | 'watchlist';
  watchlist: WatchlistItem[];
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'back'): void;
  (e: 'open-movie-id', movieId: number): void;
  (e: 'download-started'): void;
  (e: 'watchlist-updated', items: WatchlistItem[]): void;
}>();

const { showToast } = useToast();
const onlineCinema = useOnlineCinema();

const discoverKind = ref<'trending' | 'popular_movie' | 'popular_tv' | 'anime' | 'top_rated'>('trending');
const discoverPage = ref(1);
const discoverItems = ref<DiscoverItem[]>([]);
const loading = ref(false);
const autoPickingKey = ref('');

const sourceModalOpen = ref(false);
const sourceTarget = ref<{ title: string; original_title?: string; year?: string; poster_url?: string; media_type?: string } | null>(null);
const sourceQuery = ref('');
const sourceLoading = ref(false);
const sourceResults = ref<any[]>([]);
const sourceDownloadDir = ref('');
const hubPaths = ref<any[]>([]);
function openOnlineWork(
  w: { tmdb_id?: number; title: string; original_title?: string; year?: string; rating?: number; overview?: string; poster_url?: string; fanart_url?: string; media_type?: string },
  autoPlay = false
) {
  void loadHubPaths();
  onlineCinema.openOnlineMedia(
    {
      title: w.title,
      originalTitle: w.original_title || '',
      year: w.year || '',
      rating: w.rating || 0,
      plot: w.overview || '',
      posterUrl: w.poster_url || '',
      fanartUrl: w.fanart_url || w.poster_url || '',
      mediaType: discoverKind.value === 'anime' ? 'anime' : (w.media_type === 'tv' ? 'tv' : 'movie'),
      tmdbId: w.tmdb_id,
      saveDir: sourceDownloadDir.value || '',
    },
    { autoPlay }
  );
}
function openStreamSource(item: any) {
  if (!item?.magnet && !item?.torrent_url) return;
  sourceModalOpen.value = false;
  onlineCinema.openOnlineMedia(
    {
      title: sourceTarget.value?.title || item.title || '',
      originalTitle: sourceTarget.value?.original_title || '',
      year: sourceTarget.value?.year || '',
      posterUrl: sourceTarget.value?.poster_url || '',
      mediaType: discoverKind.value === 'anime' ? 'anime' : (sourceTarget.value?.media_type === 'tv' ? 'tv' : 'movie'),
      saveDir: sourceDownloadDir.value || '',
      initialMagnet: item.magnet || '',
      initialTorrentUrl: item.torrent_url || '',
    },
    { autoPlay: true }
  );
}

const kindTabs: Array<{ key: typeof discoverKind.value; label: string }> = [
  { key: 'trending', label: '🔥 本周热门' },
  { key: 'popular_movie', label: '🎥 热门电影' },
  { key: 'popular_tv', label: '📺 热播剧集' },
  { key: 'anime', label: '🌸 日本新番' },
  { key: 'top_rated', label: '🏆 高分经典' },
];

const watchlistIdSet = computed(() => {
  const s = new Set<number>();
  for (const w of props.watchlist) {
    if (w.tmdb_id) s.add(w.tmdb_id);
  }
  return s;
});

async function loadHubPaths() {
  if (hubPaths.value.length) return;
  try {
    const res = await api.hubPaths();
    const list = (res.paths || []).filter((p: any) => !props.hideJav || !/jav|番号/i.test(String(p.label || p.path || '')));
    hubPaths.value = list;
    if (list.length && !sourceDownloadDir.value) {
      sourceDownloadDir.value = list[0].path || '';
    }
  } catch {}
}

async function loadDiscover(resetPage = false) {
  if (props.mode !== 'discover') return;
  if (resetPage) discoverPage.value = 1;
  loading.value = true;
  try {
    const res = await movieApi.getDiscover(discoverKind.value, discoverPage.value);
    discoverItems.value = res.items || [];
  } catch (err: any) {
    showToast('加载 TMDB 发现榜单失败: ' + err.message, 'error');
  } finally {
    loading.value = false;
  }
}

watch(
  () => [props.mode, discoverKind.value],
  () => {
    if (props.mode === 'discover') void loadDiscover(true);
  },
  { immediate: true }
);

onMounted(() => {
  void loadHubPaths();
});

async function toggleWatchlist(item: {
  tmdb_id?: number;
  id?: string;
  media_type?: string;
  title: string;
  original_title?: string;
  year?: string;
  rating?: number;
  poster_url?: string;
  overview?: string;
}) {
  const existing = props.watchlist.find(
    (w) => (item.tmdb_id && w.tmdb_id === item.tmdb_id) || (item.id && w.id === item.id)
  );
  try {
    if (existing) {
      const res = await movieApi.removeWatchlist(existing.id);
      emit('watchlist-updated', res.items || []);
      showToast(`已从想看清单移除「${item.title}」`, 'info', 2000);
    } else {
      const res = await movieApi.addWatchlist({
        tmdb_id: item.tmdb_id || 0,
        media_type: item.media_type || 'movie',
        title: item.title,
        original_title: item.original_title || '',
        year: item.year || '',
        rating: item.rating || 0,
        poster_url: item.poster_url || '',
        overview: item.overview || '',
      });
      emit('watchlist-updated', res.items || []);
      showToast(`📌 已加入想看清单：「${item.title}」`, 'ok', 2000);
    }
  } catch (err: any) {
    showToast('更新想看清单失败: ' + err.message, 'error');
  }
}

async function dispatchMagnetDownload(
  work: { title: string; original_title?: string; year?: string; poster_url?: string; media_type?: string },
  torrent: any,
  client: 'aria2' | 'qb' = 'aria2'
) {
  await loadHubPaths();
  const saveDir = sourceDownloadDir.value || hubPaths.value[0]?.path || '';
  if (client === 'qb') {
    const res = await api.hubQbPush({
      magnets: [torrent.magnet],
      category: work.media_type === 'tv' ? 'TV' : 'Movie',
      savepath: saveDir,
    });
    if (!res.success) throw new Error(res.error || '推送 qBittorrent 失败');
    await movieApi.trackDownload({
      title: work.title,
      original_title: work.original_title || '',
      poster_url: work.poster_url || '',
      year: work.year || '',
      media_type: work.media_type || 'movie',
      category: work.media_type === 'tv' ? 'series' : 'movie',
      info_hash: String(torrent.hash || ''),
      save_dir: saveDir,
      client: 'qb',
      status: 'downloading',
      progress: 3,
      size_total: torrent.size || '',
      speed_str: '已推入 qB',
    });
  } else {
    const res = await api.hubDownload({
      magnet: torrent.magnet,
      title: torrent.title || work.title,
      dir: saveDir,
      torrent_url: torrent.torrent_url || '',
      type: 'movie',
      size: torrent.size || '',
      seeders: torrent.seeders || 0,
      resolution: torrent.resolution || '',
      source: torrent.source || '',
      hash: torrent.hash || '',
      tags: torrent.tags || [],
      record_history: true,
    });
    if (!res.success) throw new Error(res.error || '添加 Aria2 失败');
    await movieApi.trackDownload({
      title: work.title,
      original_title: work.original_title || '',
      poster_url: work.poster_url || '',
      year: work.year || '',
      media_type: work.media_type || 'movie',
      category: work.media_type === 'tv' ? 'series' : 'movie',
      gid: String(res.gid || ''),
      info_hash: String(torrent.hash || ''),
      save_dir: saveDir,
      client: 'aria2',
      status: 'downloading',
      progress: 0,
      size_total: torrent.size || '',
      speed_str: '已推入 Aria2',
    });
  }
  emit('download-started');
}

async function smartAutoDownload(work: {
  title: string;
  original_title?: string;
  year?: string;
  poster_url?: string;
  media_type?: string;
}) {
  const key = `${work.title}:${work.year || ''}`;
  autoPickingKey.value = key;
  try {
    const q = `${work.original_title || work.title} ${work.year || ''}`.trim();
    const res = await api.hubSearch({ query: q, type: 'movie', chinese: true, min_seeds: 1, sort: 'smart' });
    let list = res.results || [];
    if (!list.length && work.original_title && work.original_title !== work.title) {
      const res2 = await api.hubSearch({ query: work.title, type: 'movie', chinese: true, min_seeds: 0, sort: 'smart' });
      list = res2.results || [];
    }
    const picked = pickBestTorrent(list, { preferChinese: true });
    if (!picked) {
      showToast(`暂未自动搜到「${work.title}」的健康片源，已打开手动寻源`, 'warn', 3000);
      await openSourcePicker(work);
      return;
    }
    await dispatchMagnetDownload(work, picked.item, 'aria2');
    const tagStr = picked.reasons.length ? `（${picked.reasons.join(' · ')}）` : '';
    showToast(`🎯 已智能选优并开始下载「${work.title}」${tagStr}`, 'ok', 3800);
  } catch (err: any) {
    showToast('自动寻源下载失败: ' + err.message, 'error');
  } finally {
    autoPickingKey.value = '';
  }
}

async function openSourcePicker(work: {
  title: string;
  original_title?: string;
  year?: string;
  poster_url?: string;
  media_type?: string;
}) {
  sourceTarget.value = work;
  sourceQuery.value = `${work.original_title || work.title} ${work.year || ''}`.trim();
  sourceModalOpen.value = true;
  await loadHubPaths();
  await runSourceSearch();
}

async function runSourceSearch() {
  const q = sourceQuery.value.trim();
  if (!q) return;
  sourceLoading.value = true;
  sourceResults.value = [];
  try {
    const res = await api.hubSearch({ query: q, type: 'movie', chinese: true, min_seeds: 0, sort: 'smart' });
    const ranked = rankTorrentResults(res.results || [], { preferChinese: true });
    sourceResults.value = ranked.map((r) => ({ ...r.item, _smartScore: r.score, _smartReasons: r.reasons }));
  } catch (err: any) {
    showToast('搜片源失败: ' + err.message, 'error');
  } finally {
    sourceLoading.value = false;
  }
}

async function downloadChosenSource(item: any, client: 'aria2' | 'qb') {
  if (!sourceTarget.value) return;
  try {
    await dispatchMagnetDownload(sourceTarget.value, item, client);
    showToast(`已推送「${sourceTarget.value.title}」至 ${client === 'qb' ? 'qBittorrent' : 'Aria2'}，可在影视墙查看安装进度`, 'ok', 3500);
    sourceModalOpen.value = false;
  } catch (err: any) {
    showToast('推送下载失败: ' + err.message, 'error');
  }
}
</script>

<template>
  <div class="mdv-shell">
    <div class="mdv-header">
      <div class="mdv-head-left">
        <button class="btn-sm" @click="emit('back')">← 返回影视墙</button>
        <h2>{{ mode === 'discover' ? '🔥 TMDB 热门发现与新番榜单' : `📌 我的想看清单 (${watchlist.length})` }}</h2>
      </div>

      <div v-if="mode === 'discover'" class="mdv-tabs">
        <button
          v-for="t in kindTabs"
          :key="t.key"
          class="mdv-tab"
          :class="{ active: discoverKind === t.key }"
          @click="discoverKind = t.key"
        >
          {{ t.label }}
        </button>
      </div>
    </div>

    <!-- Discover Grid -->
    <template v-if="mode === 'discover'">
      <div v-if="loading" class="mdv-empty">⏳ 正在从 TMDB 加载榜单并比对本地片库...</div>
      <div v-else-if="!discoverItems.length" class="mdv-empty">
        暂无榜单数据（请确认已在设置中填写 TMDB API Key 并配置代理）
      </div>
      <div v-else class="mdv-grid">
        <div v-for="item in discoverItems" :key="`${item.media_type}-${item.tmdb_id}`" class="mdv-card">
          <div class="mdv-poster" style="cursor: pointer;" @click="item.in_library && item.local_movie_id ? emit('open-movie-id', item.local_movie_id) : openOnlineWork(item, false)">
            <img v-if="item.poster_url" :src="item.poster_url" loading="lazy" :alt="item.title" />
            <div v-else class="mdv-poster-ph">🎬</div>
            <span v-if="item.rating > 0" class="mdv-rating">★ {{ item.rating.toFixed(1) }}</span>
            <span class="mdv-type">{{ item.media_type === 'tv' ? '剧集' : '电影' }}</span>
            <span v-if="item.in_library" class="mdv-owned">✓ 已入库</span>
          </div>
          <div class="mdv-info">
            <div class="mdv-title" :title="item.title">{{ item.title }}</div>
            <div class="mdv-sub">{{ item.year || '未知年份' }}</div>
            <div class="mdv-actions">
              <button
                v-if="item.in_library && item.local_movie_id"
                class="btn-sm primary"
                @click="emit('open-movie-id', item.local_movie_id)"
              >
                ▶ 播放
              </button>
              <template v-else>
                <button class="btn-sm primary" title="免下载在线秒播观看" @click="openOnlineWork(item, true)">▶ 在线</button>
                <button class="btn-sm" :disabled="autoPickingKey === `${item.title}:${item.year || ''}`" title="自动筛选高分中字健康片源并立即开始下载" @click="smartAutoDownload(item)">{{ autoPickingKey === `${item.title}:${item.year || ''}` ? '...' : '⬇️' }}</button>
                <button class="btn-sm" title="手动挑选磁力源" @click="openSourcePicker(item)">🔍</button>
              </template>
              <button
                class="btn-sm"
                :class="{ 'mdv-wl-active': item.in_watchlist || watchlistIdSet.has(item.tmdb_id) }"
                :title="(item.in_watchlist || watchlistIdSet.has(item.tmdb_id)) ? '移出想看' : '加入想看清单'"
                @click="toggleWatchlist(item)"
              >
                {{ (item.in_watchlist || watchlistIdSet.has(item.tmdb_id)) ? '📌' : '☆' }}
              </button>
            </div>
          </div>
        </div>
      </div>

      <div v-if="discoverItems.length" class="mdv-pager">
        <button class="btn-sm" :disabled="discoverPage <= 1 || loading" @click="discoverPage--; loadDiscover()">← 上一页</button>
        <span>第 {{ discoverPage }} 页</span>
        <button class="btn-sm" :disabled="discoverPage >= 10 || loading" @click="discoverPage++; loadDiscover()">下一页 →</button>
      </div>
    </template>

    <!-- Watchlist Grid -->
    <template v-else>
      <div v-if="!watchlist.length" class="mdv-empty">
        想看清单还是空的，去「🔥 发现热门」或合集缺片列表里点击 ☆ 收藏想看的影视吧！
      </div>
      <div v-else class="mdv-grid">
        <div v-for="w in watchlist" :key="w.id" class="mdv-card">
          <div class="mdv-poster" style="cursor: pointer;" @click="openOnlineWork(w, false)">
            <img v-if="w.poster_url" :src="w.poster_url" loading="lazy" :alt="w.title" />
            <div v-else class="mdv-poster-ph">📌</div>
            <span v-if="w.rating > 0" class="mdv-rating">★ {{ w.rating.toFixed(1) }}</span>
            <span class="mdv-type">{{ w.media_type === 'tv' ? '剧集' : '电影' }}</span>
          </div>
          <div class="mdv-info">
            <div class="mdv-title" :title="w.title">{{ w.title }}</div>
            <div class="mdv-sub">{{ w.year || '未知年份' }}</div>
            <div class="mdv-actions">
              <button class="btn-sm primary" title="免下载在线秒播观看" @click="openOnlineWork(w, true)">▶ 在线</button>
              <button class="btn-sm" :disabled="autoPickingKey === `${w.title}:${w.year || ''}`" title="自动筛选健康片源下载" @click="smartAutoDownload(w)">{{ autoPickingKey === `${w.title}:${w.year || ''}` ? '...' : '⬇️' }}</button>
              <button class="btn-sm" title="手动挑源" @click="openSourcePicker(w)">🔍</button>
              <button class="btn-sm danger" title="移出想看清单" @click="toggleWatchlist(w)">✕</button>
            </div>
          </div>
        </div>
      </div>
    </template>

    <!-- 手动挑源弹窗 -->
    <div v-if="sourceModalOpen" class="modal-backdrop" @click.self="sourceModalOpen = false">
      <div class="modal-box" style="max-width: 780px; width: 94vw;">
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
          <h3 style="margin: 0;">🔍 寻源下载：{{ sourceTarget?.title }}</h3>
          <button class="btn-sm" @click="sourceModalOpen = false">✕</button>
        </div>
        <div style="display: flex; gap: 8px; margin-bottom: 10px; flex-wrap: wrap;">
          <input v-model="sourceQuery" type="text" style="flex: 1; min-width: 220px;" @keyup.enter="runSourceSearch" />
          <select v-if="hubPaths.length" v-model="sourceDownloadDir" style="max-width: 220px;">
            <option v-for="p in hubPaths" :key="p.path" :value="p.path">{{ p.label || p.path }}</option>
          </select>
          <button class="btn-sm primary" :disabled="sourceLoading" @click="runSourceSearch">
            {{ sourceLoading ? '搜索中...' : '重新搜索' }}
          </button>
        </div>
        <div v-if="sourceLoading" class="mdv-empty">⏳ 正在检索磁力与 BT 片源并智能评分...</div>
        <div v-else-if="!sourceResults.length" class="mdv-empty">未找到匹配片源，可尝试缩短或改用英文片名搜索</div>
        <div v-else class="mdv-src-list">
          <div v-for="(item, idx) in sourceResults.slice(0, 15)" :key="idx" class="mdv-src-row">
            <div class="mdv-src-main">
              <div class="mdv-src-title">
                <span v-if="idx === 0" class="mdv-best-tag">🎯 推荐最优</span>
                {{ item.title }}
              </div>
              <div class="mdv-src-meta">
                <span>{{ item.size || '-' }}</span>
                <span>🌱 {{ item.seeders || 0 }}</span>
                <span v-for="r in (item._smartReasons || [])" :key="r" class="mdv-reason">{{ r }}</span>
              </div>
            </div>
            <div class="mdv-src-btns">
              <button v-if="item.magnet || item.torrent_url" class="btn-sm primary" @click="openStreamSource(item)">⚡ 在线播</button>
              <button class="btn-sm" @click="downloadChosenSource(item, 'aria2')">Aria2</button>
              <button class="btn-sm" @click="downloadChosenSource(item, 'qb')">qB</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mdv-shell { display: flex; flex-direction: column; gap: 14px; }
.mdv-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; padding: 12px 16px; border-radius: var(--radius-md); background: var(--bg-surface); border: 1px solid var(--border-subtle); }
.mdv-head-left { display: flex; align-items: center; gap: 12px; }
.mdv-head-left h2 { margin: 0; font-size: 16px; }
.mdv-tabs { display: flex; gap: 6px; flex-wrap: wrap; }
.mdv-tab { padding: 6px 12px; border-radius: 999px; border: 1px solid var(--border-default); background: var(--bg-sunken); color: var(--fg-default); font-size: 12.5px; }
.mdv-tab.active { background: var(--brand-surface); border-color: var(--brand); color: var(--brand); font-weight: 600; }
.mdv-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(168px, 1fr)); gap: 14px; }

.mdv-card {
  display: flex;
  flex-direction: column;
  border-radius: var(--radius-md);
  overflow: hidden;
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
}

.mdv-poster {
  position: relative;
  aspect-ratio: 2 / 3;
  background: var(--bg-sunken);
}

.mdv-poster img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.mdv-poster-ph {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 36px;
}

.mdv-rating {
  position: absolute;
  top: 7px;
  left: 7px;
  padding: 2px 6px;
  border-radius: 6px;
  background: rgba(15, 23, 42, 0.85);
  color: #fbbf24;
  font-size: 11px;
  font-weight: 700;
}

.mdv-type {
  position: absolute;
  top: 7px;
  right: 7px;
  padding: 2px 6px;
  border-radius: 6px;
  background: rgba(15, 23, 42, 0.82);
  color: #cbd5e1;
  font-size: 10.5px;
}

.mdv-owned {
  position: absolute;
  bottom: 7px;
  left: 7px;
  padding: 2px 7px;
  border-radius: 6px;
  background: rgba(16, 185, 129, 0.9);
  color: #fff;
  font-size: 11px;
  font-weight: 600;
}

.mdv-info {
  padding: 9px 10px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.mdv-title {
  font-size: 13px;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.mdv-sub {
  font-size: 11.5px;
  color: var(--muted);
}

.mdv-actions {
  display: flex;
  gap: 5px;
  margin-top: 2px;
}

.mdv-actions > .primary {
  flex: 1;
}

.mdv-wl-active {
  border-color: var(--warning) !important;
  background: var(--warning-surface) !important;
  color: var(--warning) !important;
}

.mdv-empty {
  text-align: center;
  padding: 36px 16px;
  color: var(--muted);
  font-size: 13.5px;
}

.mdv-pager {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 14px;
  padding: 8px 0;
  font-size: 13px;
}

.mdv-src-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 56vh;
  overflow-y: auto;
}

.mdv-src-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 9px 12px;
  border-radius: var(--radius-md);
  background: var(--bg-sunken);
  border: 1px solid var(--border-subtle);
}

.mdv-src-main {
  min-width: 0;
  flex: 1;
}

.mdv-src-title {
  font-size: 12.5px;
  font-weight: 500;
  word-break: break-all;
}

.mdv-best-tag {
  display: inline-block;
  margin-right: 6px;
  padding: 1px 6px;
  border-radius: 6px;
  background: var(--success-surface);
  color: var(--success);
  font-size: 11px;
}

.mdv-src-meta {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 4px;
  font-size: 11.5px;
  color: var(--fg-muted);
}

.mdv-reason {
  padding: 1px 6px;
  border-radius: 5px;
  background: var(--brand-surface);
  color: var(--brand);
}

.mdv-src-btns {
  display: flex;
  gap: 6px;
  flex-shrink: 0;
}
</style>

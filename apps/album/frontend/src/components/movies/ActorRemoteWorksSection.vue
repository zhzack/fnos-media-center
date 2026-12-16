<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { hubApi, movieApi } from '../../api/client';
import { useToast } from '../../composables/useToast';
import type { ActorRemoteWork } from '../../types';
import { pickBestTorrent } from './torrentSmartPick';

const props = defineProps<{
  works: ActorRemoteWork[];
  hideJav?: boolean;
  dlDir: string;
}>();

const emit = defineEmits<{
  (e: 'open-movie-id', movieId: number): void;
  (e: 'open-online', work: ActorRemoteWork, autoPlay: boolean): void;
  (e: 'open-search', work: ActorRemoteWork): void;
  (e: 'download-started'): void;
  (e: 'ensure-paths'): void;
}>();

const { showToast } = useToast();

const remoteFilter = ref<'all' | 'missing' | 'movie' | 'tv'>('all');
const smartBusyId = ref<number | null>(null);
const watchlistIdSet = ref<Set<number>>(new Set());

const filterTabs = [
  { k: 'all', label: '全部' },
  { k: 'missing', label: '☁️ 未入库' },
  { k: 'movie', label: '🎬 电影' },
  { k: 'tv', label: '📺 剧集' },
] as const;

const filteredRemoteWorks = computed(() => {
  const list = props.works || [];
  if (remoteFilter.value === 'missing') return list.filter((w) => !w.in_library);
  if (remoteFilter.value === 'movie') return list.filter((w) => w.media_type === 'movie');
  if (remoteFilter.value === 'tv') return list.filter((w) => w.media_type === 'tv');
  return list;
});

async function refreshWatchlistIds() {
  try {
    const res = await movieApi.getWatchlist();
    watchlistIdSet.value = new Set((res.items || []).map((w) => Number(w.tmdb_id || 0)).filter(Boolean));
  } catch {}
}

async function toggleRemoteWatchlist(rw: ActorRemoteWork) {
  try {
    const resList = await movieApi.getWatchlist();
    const found = (resList.items || []).find((w) => w.tmdb_id === rw.tmdb_id);
    if (found) {
      const r = await movieApi.removeWatchlist(found.id);
      watchlistIdSet.value = new Set((r.items || []).map((w) => Number(w.tmdb_id || 0)).filter(Boolean));
      showToast(`已从想看清单移除「${rw.title}」`, 'info', 2000);
    } else {
      const r = await movieApi.addWatchlist({
        tmdb_id: rw.tmdb_id,
        media_type: rw.media_type,
        title: rw.title,
        original_title: rw.original_title,
        year: rw.year,
        rating: rw.rating,
        poster_url: rw.poster_url,
        overview: rw.overview,
      });
      watchlistIdSet.value = new Set((r.items || []).map((w) => Number(w.tmdb_id || 0)).filter(Boolean));
      showToast(`📌 已加入想看清单：「${rw.title}」`, 'ok', 2000);
    }
  } catch (err: any) {
    showToast('更新想看清单失败: ' + err.message, 'error');
  }
}

async function smartAutoDownload(work: ActorRemoteWork) {
  smartBusyId.value = work.tmdb_id;
  showToast(`⚡ 正在为「${work.title}」智能搜寻最佳高清片源...`, 'info', 2800);
  try {
    emit('ensure-paths');
    const tries = [
      work.year ? `${work.title} ${work.year}` : work.title,
      work.original_title && work.original_title !== work.title
        ? work.year
          ? `${work.original_title} ${work.year}`
          : work.original_title
        : '',
    ].filter(Boolean);

    let best: any = null;
    let bestReasons: string[] = [];
    let usedQ = tries[0] || work.title;
    let foundList: any[] = [];
    for (const qTry of tries) {
      const res = await hubApi.hubSearch({
        query: qTry,
        type: props.hideJav ? 'movie' : 'auto',
        chinese: true,
        uncensored: false,
        min_seeds: 1,
        sort: 'smart',
      });
      if (res?.success && (res.results || []).length) {
        foundList = res.results;
        const picked = pickBestTorrent(foundList, { preferChinese: true });
        best = picked?.item || foundList[0];
        bestReasons = picked?.reasons || [];
        usedQ = qTry;
        break;
      }
    }
    if (!best) {
      showToast(`未自动找到「${work.title}」的高健康度片源，为您打开手动检索面板`, 'warn', 3500);
      emit('open-search', work);
      return;
    }
    void movieApi.saveSearchHistory({
      query: usedQ,
      search_type: 'movie',
      result_count: foundList.length,
      meta: { title: work.title, original_title: work.original_title, year: work.year, poster_url: work.poster_url },
      results: foundList.slice(0, 12),
    });

    const dlRes = await hubApi.hubDownload({
      magnet: best.magnet,
      title: best.title,
      dir: props.dlDir,
      torrent_url: best.torrent_url || '',
      code: best.code || '',
      type: 'movie',
      size: best.size || '',
      seeders: best.seeders || 0,
      resolution: best.resolution || '',
      source: best.source || '',
      hash: best.hash || '',
      tags: best.tags || [],
      record_history: true,
    });
    if (!dlRes?.success) throw new Error(dlRes?.error || '推送下载失败');
    await movieApi.trackDownload({
      title: work.title,
      original_title: work.original_title || '',
      poster_url: work.poster_url || '',
      year: work.year || '',
      media_type: work.media_type || 'movie',
      category: work.media_type === 'tv' ? 'series' : 'movie',
      gid: String(dlRes.gid || ''),
      info_hash: String(best.hash || ''),
      save_dir: props.dlDir || '',
      client: 'aria2',
      status: 'downloading',
      progress: 0,
      size_total: best.size || '',
      speed_str: '已推入 Aria2',
    });
    emit('download-started');
    const tagStr = bestReasons.length ? bestReasons.join(' · ') : `${best.resolution || 'HD'} · ${best.size || ''}`;
    showToast(`🎯 已智能优选并开始下载「${work.title}」(${tagStr})，可在影视墙实时查看安装进度`, 'ok', 4200);
  } catch (err: any) {
    showToast(`智能找源下载失败: ${err.message}`, 'error');
  } finally {
    smartBusyId.value = null;
  }
}

onMounted(() => {
  void refreshWatchlistIds();
});
</script>

<template>
  <section v-if="works.length" class="arw-section">
    <div class="arw-head">
      <div class="arw-title-wrap">
        <h2>更多参演 / 执导作品</h2>
        <span class="arw-count">共 {{ works.length }} 部（可直接在线观看或找源下载）</span>
      </div>
      <div class="arw-filters">
        <button
          v-for="tab in filterTabs"
          :key="tab.k"
          class="btn-sm"
          :class="{ active: remoteFilter === tab.k }"
          @click="remoteFilter = tab.k"
        >
          {{ tab.label }}
        </button>
      </div>
    </div>

    <div class="arw-grid">
      <div
        v-for="rw in filteredRemoteWorks"
        :key="`rw-${rw.media_type}-${rw.tmdb_id}`"
        class="arw-card"
        @click="rw.in_library && rw.local_movie_id ? emit('open-movie-id', rw.local_movie_id) : emit('open-online', rw, false)"
      >
        <div class="arw-poster-wrap">
          <img v-if="rw.poster_url" :src="rw.poster_url" loading="lazy" :alt="rw.title" />
          <div v-else class="arw-placeholder">🎬</div>
          <div class="badges-tl">
            <span v-if="rw.rating > 0" class="tag tag-rating">{{ rw.rating.toFixed(1) }}</span>
            <span class="tag">{{ rw.media_type === 'tv' ? '剧集' : '电影' }}</span>
          </div>
          <div class="badges-tr">
            <span v-if="rw.in_library" class="tag tag-watched">✓ 已在库</span>
            <span v-else class="tag tag-downloadable">可下载</span>
          </div>
        </div>
        <div class="arw-meta">
          <div class="arw-card-title" :title="rw.title">{{ rw.title }}</div>
          <div class="arw-card-sub">
            <span class="arw-subtxt">{{ rw.year || '未知年份' }}</span>
            <button
              v-if="rw.in_library && rw.local_movie_id"
              class="btn-sm arw-btn"
              @click.stop="emit('open-movie-id', rw.local_movie_id)"
            >
              ▶ 观看
            </button>
            <div v-else class="arw-btn-group">
              <button class="primary btn-sm arw-btn" title="进入统一播放器免下载在线观看" @click.stop="emit('open-online', rw, true)">
                ▶ 在线
              </button>
              <button
                class="btn-sm arw-btn"
                :disabled="smartBusyId === rw.tmdb_id"
                title="自动找最佳高清片源并推入下载"
                @click.stop="smartAutoDownload(rw)"
              >
                {{ smartBusyId === rw.tmdb_id ? '...' : '⬇️' }}
              </button>
              <button class="btn-sm arw-btn" title="展开完整磁力列表自行挑选下载或播放" @click.stop="emit('open-search', rw)">
                🔍
              </button>
              <button
                class="btn-sm arw-btn"
                :title="watchlistIdSet.has(rw.tmdb_id) ? '移出想看清单' : '加入想看清单'"
                @click.stop="toggleRemoteWatchlist(rw)"
              >
                {{ watchlistIdSet.has(rw.tmdb_id) ? '📌' : '☆' }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.arw-section { display: flex; flex-direction: column; gap: 12px; }
.arw-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.arw-title-wrap { display: flex; align-items: baseline; gap: 10px; }
.arw-head h2 { margin: 0; font-size: 16px; color: var(--fg-default); }
.arw-count { font-size: 12px; color: var(--fg-muted); }
.arw-filters { display: flex; gap: 6px; flex-wrap: wrap; }
.arw-filters .btn-sm.active { background: var(--brand-surface); border-color: var(--brand); color: var(--brand); }
.arw-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(168px, 1fr)); gap: 14px; }
.arw-card { background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 10px; overflow: hidden; cursor: pointer; transition: border-color 0.15s ease, transform 0.15s ease; }
.arw-card:hover { border-color: var(--brand); transform: translateY(-2px); }
.arw-poster-wrap { position: relative; width: 100%; aspect-ratio: 2 / 3; background: var(--bg-sunken); overflow: hidden; }
.arw-poster-wrap img { width: 100%; height: 100%; object-fit: cover; display: block; }
.arw-placeholder { width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; font-size: 38px; color: var(--fg-subtle); }
.arw-meta { padding: 8px 10px 9px; }
.arw-card-title { font-size: 13px; font-weight: 600; color: var(--fg-default); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.arw-card-sub { margin-top: 2px; font-size: 11px; color: var(--fg-muted); display: flex; justify-content: space-between; align-items: center; gap: 6px; }
.arw-subtxt { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.arw-btn-group { display: flex; gap: 3px; }
.arw-btn { padding: 2px 7px; font-size: 11px; flex-shrink: 0; }
@media (max-width: 680px) {
  .arw-grid { grid-template-columns: repeat(auto-fill, minmax(136px, 1fr)); }
}
</style>

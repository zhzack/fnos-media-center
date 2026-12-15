<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { hubApi, movieApi } from '../../api/client';
import { useToast } from '../../composables/useToast';
import type { ActorProfile, ActorRemoteWork, MovieItem } from '../../types';
import { categoryLabel, isPlainLeftClick, movieDetailHref, moviePlayHref, withPosterBust } from './movieUtils';
import { pickBestTorrent, rankTorrentResults } from './torrentSmartPick';
import { useOnlineCinema } from '@/domains/cinema/composables/useOnlineCinema';

const props = defineProps<{
  actorName: string;
  posterBump: Record<number, number>;
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'back'): void;
  (e: 'open-movie', movie: MovieItem): void;
  (e: 'play-movie', movie: MovieItem, contextMovies: MovieItem[]): void;
  (e: 'open-movie-id', movieId: number): void;
  (e: 'play-group', movies: MovieItem[]): void;
  (e: 'download-started'): void;
}>();

function onActorPlayClick(ev: MouseEvent, m: MovieItem, list: MovieItem[]) {
  if (!isPlainLeftClick(ev)) return;
  ev.preventDefault();
  ev.stopPropagation();
  emit('play-movie', m, list);
}
function onActorDetailClick(ev: MouseEvent, m: MovieItem) {
  if (!isPlainLeftClick(ev)) return;
  ev.preventDefault();
  ev.stopPropagation();
  emit('open-movie', m);
}

const { showToast } = useToast();
const onlineCinema = useOnlineCinema();

const loading = ref(false);
const profile = ref<ActorProfile | null>(null);
const bioExpanded = ref(false);
const viewMode = ref<'grid' | 'list'>((() => {
  try {
    return localStorage.getItem('spatial_album_actor_view') === 'list' ? 'list' : 'grid';
  } catch {
    return 'grid';
  }
})());

// Remote filmography filter & quick magnet download modal
const remoteFilter = ref<'all' | 'missing' | 'movie' | 'tv'>('all');
const dlModalOpen = ref(false);
const dlWork = ref<ActorRemoteWork | null>(null);
const dlQuery = ref('');
const dlResFilter = ref('');
const dlPreferChinese = ref(true);
const dlLoading = ref(false);
const dlResults = ref<any[]>([]);
const dlError = ref('');
const dlPaths = ref<{ label: string; path: string }[]>([]);
const dlDir = ref((() => {
  try {
    return localStorage.getItem('media_hub_selected_dir') || '';
  } catch {
    return '';
  }
})());
const pushingIdx = ref<number | null>(null);
const smartBusyId = ref<number | null>(null);
const searchHistory = ref<any[]>([]);
const watchlistIdSet = ref<Set<number>>(new Set());

function openOnlineWork(work: ActorRemoteWork, autoPlay = false) {
  void ensureHubPaths();
  onlineCinema.openOnlineMedia(
    {
      title: work.title,
      originalTitle: work.original_title || '',
      year: work.year || '',
      rating: work.rating || 0,
      plot: work.overview || '',
      posterUrl: work.poster_url || '',
      mediaType: work.media_type === 'tv' ? 'tv' : 'movie',
      tmdbId: work.tmdb_id,
      saveDir: dlDir.value || '',
    },
    { autoPlay }
  );
}
function openTorrentStream(item: any) {
  if (!item?.magnet && !item?.torrent_url) return;
  dlModalOpen.value = false;
  onlineCinema.openOnlineMedia(
    {
      title: dlWork.value?.title || item.title || '',
      originalTitle: dlWork.value?.original_title || '',
      year: dlWork.value?.year || '',
      posterUrl: dlWork.value?.poster_url || '',
      mediaType: dlWork.value?.media_type === 'tv' ? 'tv' : 'movie',
      tmdbId: dlWork.value?.tmdb_id,
      saveDir: dlDir.value || '',
      initialMagnet: item.magnet || '',
      initialTorrentUrl: item.torrent_url || '',
    },
    { autoPlay: true }
  );
}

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

const filteredRemoteWorks = computed(() => {
  const list = profile.value?.remote_works || [];
  if (remoteFilter.value === 'missing') return list.filter((w) => !w.in_library);
  if (remoteFilter.value === 'movie') return list.filter((w) => w.media_type === 'movie');
  if (remoteFilter.value === 'tv') return list.filter((w) => w.media_type === 'tv');
  return list;
});

function setViewMode(mode: 'grid' | 'list') {
  viewMode.value = mode;
  try {
    localStorage.setItem('spatial_album_actor_view', mode);
  } catch {}
}

async function ensureHubPaths() {
  if (dlPaths.value.length) return;
  try {
    const res = await hubApi.hubPaths();
    const list = res?.paths || res?.dirs || [];
    if (Array.isArray(list)) {
      dlPaths.value = list
        .map((p: any) =>
          typeof p === 'string'
            ? { label: p, path: p }
            : { label: String(p.label || p.name || p.path || ''), path: String(p.path || p.value || '') }
        )
        .filter((x: { path: string }) => Boolean(x.path));
      if (!dlDir.value && dlPaths.value.length) {
        dlDir.value = dlPaths.value[0].path;
      }
    }
  } catch {}
}

async function loadSearchHistory() {
  try {
    const res = await movieApi.getSearchHistory();
    searchHistory.value = res.items || [];
  } catch {}
}

function openWorkSearch(work: ActorRemoteWork) {
  dlWork.value = work;
  const qBase = work.title || work.original_title || '';
  dlQuery.value = work.year && !qBase.includes(work.year) ? `${qBase} ${work.year}` : qBase;
  dlResFilter.value = '';
  dlResults.value = [];
  dlError.value = '';
  dlModalOpen.value = true;
  void ensureHubPaths();
  void loadSearchHistory();
  void runHubSearch();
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
    // 智能回退：中文片名无种源时，自动用原外文片名补搜一次
    const orig = dlWork.value?.original_title?.trim() || '';
    if (!found.length && allowAutoFallback && orig && orig.toLowerCase() !== q.toLowerCase()) {
      const altQ = dlWork.value?.year ? `${orig} ${dlWork.value.year}` : orig;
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
          meta: dlWork.value
            ? {
                title: dlWork.value.title,
                original_title: dlWork.value.original_title,
                year: dlWork.value.year,
                poster_url: dlWork.value.poster_url,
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

async function smartAutoDownload(work: ActorRemoteWork) {
  smartBusyId.value = work.tmdb_id;
  showToast(`⚡ 正在为「${work.title}」智能搜寻最佳高清片源...`, 'info', 2800);
  try {
    await ensureHubPaths();
    const tries = [
      work.year ? `${work.title} ${work.year}` : work.title,
      work.original_title && work.original_title !== work.title
        ? (work.year ? `${work.original_title} ${work.year}` : work.original_title)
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
      openWorkSearch(work);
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
      dir: dlDir.value,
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
      save_dir: dlDir.value || '',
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

async function pushToAria2(item: any, idx: number) {
  pushingIdx.value = idx;
  try {
    if (dlDir.value) {
      try {
        localStorage.setItem('media_hub_selected_dir', dlDir.value);
      } catch {}
    }
    const res = await hubApi.hubDownload({
      magnet: item.magnet,
      title: item.title,
      dir: dlDir.value,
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
      title: dlWork.value?.title || item.title,
      original_title: dlWork.value?.original_title || '',
      poster_url: dlWork.value?.poster_url || '',
      year: dlWork.value?.year || '',
      media_type: dlWork.value?.media_type || 'movie',
      category: dlWork.value?.media_type === 'tv' ? 'series' : 'movie',
      gid: String(res.gid || ''),
      info_hash: String(item.hash || ''),
      save_dir: dlDir.value || '',
      client: 'aria2',
      status: 'downloading',
      progress: 0,
      size_total: item.size || '',
      speed_str: '已推入 Aria2',
    });
    emit('download-started');
    showToast(`✅ 已推入 Aria2 下载并加入影视墙进度：${dlWork.value?.title || item.title}`, 'ok', 3500);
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
      savepath: dlDir.value || '',
    });
    if (!res?.success) throw new Error(res?.error || '推送 qBittorrent 失败');
    await movieApi.trackDownload({
      title: dlWork.value?.title || item.title,
      original_title: dlWork.value?.original_title || '',
      poster_url: dlWork.value?.poster_url || '',
      year: dlWork.value?.year || '',
      media_type: dlWork.value?.media_type || 'movie',
      category: dlWork.value?.media_type === 'tv' ? 'series' : 'movie',
      info_hash: String(item.hash || ''),
      save_dir: dlDir.value || '',
      client: 'qb',
      status: 'downloading',
      progress: 5,
      size_total: item.size || '',
      speed_str: 'qB 下载中',
    });
    emit('download-started');
    showToast(`🟢 已推送至 qBittorrent 并加入影视墙进度：${dlWork.value?.title || item.title}`, 'ok', 3500);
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

const initials = computed(() => {
  const clean = (props.actorName || '').trim();
  if (!clean) return '?';
  if (/[\u4e00-\u9fff]/.test(clean)) return clean.slice(0, 2);
  const parts = clean.split(/\s+/);
  return parts.length >= 2 ? (parts[0][0] + parts[1][0]).toUpperCase() : clean.slice(0, 2).toUpperCase();
});

const hue = computed(() => {
  let h = 0;
  for (let i = 0; i < props.actorName.length; i += 1) {
    h = (h * 31 + props.actorName.charCodeAt(i)) % 360;
  }
  return h;
});

const allActorMovies = computed(() => {
  if (!profile.value) return [];
  const seen = new Set<number>();
  const out: MovieItem[] = [];
  for (const m of [...profile.value.acted_movies, ...profile.value.directed_movies]) {
    if (!seen.has(m.movie_id)) {
      seen.add(m.movie_id);
      out.push(m);
    }
  }
  return out;
});

async function loadProfile(name: string) {
  if (!name.trim()) return;
  loading.value = true;
  bioExpanded.value = false;
  void refreshWatchlistIds();
  try {
    const res = await movieApi.getActorProfile(name);
    if (props.actorName === name) {
      profile.value = res.actor || null;
    }
  } catch {
    profile.value = null;
  } finally {
    loading.value = false;
  }
}

watch(
  () => props.actorName,
  (name) => {
    void loadProfile(name);
  },
  { immediate: true }
);
</script>

<template>
  <div class="map-shell">
    <!-- 顶部返回按钮（匹配飞牛人物专题页） -->
    <div class="map-topbar">
      <button class="map-back-btn" title="返回上一页 (Esc)" @click="emit('back')">
        <span>←</span>
        <span>返回</span>
      </button>
    </div>

    <div v-if="loading && !profile" class="map-loading">⏳ 正在加载「{{ actorName }}」的人物资料与作品分组...</div>

    <template v-else-if="profile">
      <!-- 上半部分：头像卡片 + 姓名/外文名/简介/快捷连播 -->
      <section class="map-hero">
        <div
          class="map-portrait"
          :style="
            !profile.has_avatar
              ? { background: `linear-gradient(145deg, hsl(${hue} 52% 28%), hsl(${(hue + 40) % 360} 58% 16%))` }
              : undefined
          "
        >
          <img v-if="profile.has_avatar && profile.avatar_url" :src="profile.avatar_url" :alt="profile.name" />
          <span v-else class="map-portrait-initials">{{ initials }}</span>
        </div>

        <div class="map-info">
          <h1 class="map-name">{{ profile.name }}</h1>
          <div v-if="profile.original_name && profile.original_name !== profile.name" class="map-orig">
            {{ profile.original_name }}
          </div>

          <div class="map-stats-row">
            <span class="map-stat-pill">🎬 站内作品 {{ profile.total_works }} 部</span>
            <span v-if="profile.avg_rating > 0" class="map-stat-pill gold">★ 均分 {{ profile.avg_rating }}</span>
            <span v-if="profile.birthday" class="map-stat-pill">🎂 {{ profile.birthday }}</span>
            <span v-if="profile.place_of_birth" class="map-stat-pill">📍 {{ profile.place_of_birth }}</span>
            <span v-for="g in profile.genres" :key="g" class="map-genre-pill">{{ g }}</span>
          </div>

          <div v-if="profile.biography" class="map-bio-wrap">
            <p class="map-bio" :class="{ collapsed: !bioExpanded }">{{ profile.biography }}</p>
            <button v-if="profile.biography.length > 140" class="map-bio-toggle" @click="bioExpanded = !bioExpanded">
              {{ bioExpanded ? '收起' : '更多' }}
            </button>
          </div>
          <p v-else class="map-bio muted">
            已为你聚合「{{ profile.name }}」在当前媒体库中的全部参演与执导作品。
          </p>

          <div class="map-actions">
            <button
              v-if="allActorMovies.length"
              class="primary btn-sm"
              @click="emit('play-group', allActorMovies)"
            >
              ▶ 连播全部作品 ({{ allActorMovies.length }})
            </button>
            <div class="map-view-switch" role="group" aria-label="视图切换">
              <button
                class="btn-sm"
                :class="{ active: viewMode === 'grid' }"
                title="海报墙视图"
                @click="setViewMode('grid')"
              >
                ▦ 海报墙
              </button>
              <button
                class="btn-sm"
                :class="{ active: viewMode === 'list' }"
                title="详细列表视图"
                @click="setViewMode('list')"
              >
                ☰ 列表
              </button>
            </div>
          </div>
        </div>
      </section>

      <!-- 作为演员 -->
      <section v-if="profile.acted_movies.length" class="map-section">
        <div class="map-sec-head">
          <h2>作为演员</h2>
          <span class="map-sec-count">共 {{ profile.acted_movies.length }} 部</span>
        </div>

        <div v-if="viewMode === 'list'" class="map-list">
          <div v-for="m in profile.acted_movies" :key="`acted-list-${m.movie_id}`" class="map-list-row">
            <a
              :href="moviePlayHref(m.movie_id)"
              class="map-list-thumb-link"
              title="点击直接播放并载入演员作品列表（右键可新标签页播放）"
              @click="onActorPlayClick($event, m, profile.acted_movies)"
            >
              <img :src="withPosterBust(m.poster_url, m.movie_id, posterBump)" class="map-list-thumb" loading="lazy" />
            </a>
            <div class="map-list-body">
              <a :href="movieDetailHref(m.movie_id)" class="map-list-title map-link" @click="onActorDetailClick($event, m)">
                <strong>{{ m.title }}</strong>
                <span v-if="m.original_title && m.original_title !== m.title" class="map-list-orig">{{ m.original_title }}</span>
              </a>
              <div class="map-list-meta">
                <span>{{ categoryLabel(m.category) }}</span>
                <span v-if="m.year">{{ m.year }}</span>
                <span v-if="m.runtime_min">{{ m.runtime_min }} 分钟</span>
                <span v-if="m.rating > 0" class="gold">★ {{ m.rating }}</span>
                <span v-if="m.user_rating && m.user_rating > 0" class="sky">我 {{ m.user_rating }} 分</span>
                <span v-if="m.liked" class="red">❤️ 喜欢</span>
                <span v-if="m.watched || m.watch?.completed" class="green">✓ 已观看</span>
                <span v-for="g in m.genres.slice(0, 3)" :key="g" class="map-list-tag">{{ g }}</span>
              </div>
              <p v-if="m.plot" class="map-list-plot">{{ m.plot }}</p>
            </div>
            <div class="map-list-btns">
              <a :href="moviePlayHref(m.movie_id)" class="primary btn-sm map-list-play map-btn-link" @click="onActorPlayClick($event, m, profile.acted_movies)">▶ 播放</a>
              <a :href="movieDetailHref(m.movie_id)" class="btn-sm map-list-play map-btn-link" @click="onActorDetailClick($event, m)">详情</a>
            </div>
          </div>
        </div>

        <div v-else class="map-poster-grid">
          <div v-for="m in profile.acted_movies" :key="`acted-${m.movie_id}`" class="map-poster-card">
            <div class="map-poster-wrap">
              <a
                :href="moviePlayHref(m.movie_id)"
                class="map-cover-link"
                :title="`直接播放「${m.title}」并加入演员播放列表（中键/右键可新标签页播放）`"
                @click="onActorPlayClick($event, m, profile.acted_movies)"
              >
                <img :src="withPosterBust(m.poster_url, m.movie_id, posterBump)" loading="lazy" />
                <span class="map-play-fab">▶</span>
              </a>
              <div class="badges-tl">
                <span v-if="m.rating > 0" class="tag" style="background: rgba(245, 158, 11, 0.92); color: #0b101b;">
                  {{ m.rating }}
                </span>
                <span v-if="m.user_rating && m.user_rating > 0" class="tag" style="background: rgba(56, 189, 248, 0.9); color: #0b101b;">
                  我 {{ m.user_rating }}
                </span>
              </div>
              <div class="badges-tr">
                <span v-if="m.liked" class="tag" style="background: rgba(239, 68, 68, 0.9); color: #fff;">♥</span>
                <span v-if="m.watched || m.watch?.completed" class="tag" style="background: rgba(16, 185, 129, 0.88); color: #fff;">✓</span>
              </div>
            </div>
            <a :href="movieDetailHref(m.movie_id)" class="map-poster-meta map-link" @click="onActorDetailClick($event, m)">
              <div class="map-poster-title" :title="m.title">{{ m.title }}</div>
              <div class="map-poster-sub">
                <span>{{ m.year || categoryLabel(m.category) }}</span>
              </div>
            </a>
          </div>
        </div>
      </section>

      <!-- 作为导演 -->
      <section v-if="profile.directed_movies.length" class="map-section">
        <div class="map-sec-head">
          <h2>作为导演</h2>
          <span class="map-sec-count">共 {{ profile.directed_movies.length }} 部</span>
        </div>

        <div v-if="viewMode === 'list'" class="map-list">
          <div v-for="m in profile.directed_movies" :key="`dir-list-${m.movie_id}`" class="map-list-row">
            <a
              :href="moviePlayHref(m.movie_id)"
              class="map-list-thumb-link"
              title="点击直接播放并载入导演作品列表（右键可新标签页播放）"
              @click="onActorPlayClick($event, m, profile.directed_movies)"
            >
              <img :src="withPosterBust(m.poster_url, m.movie_id, posterBump)" class="map-list-thumb" loading="lazy" />
            </a>
            <div class="map-list-body">
              <a :href="movieDetailHref(m.movie_id)" class="map-list-title map-link" @click="onActorDetailClick($event, m)">
                <strong>{{ m.title }}</strong>
                <span v-if="m.original_title && m.original_title !== m.title" class="map-list-orig">{{ m.original_title }}</span>
              </a>
              <div class="map-list-meta">
                <span>{{ categoryLabel(m.category) }}</span>
                <span v-if="m.year">{{ m.year }}</span>
                <span v-if="m.runtime_min">{{ m.runtime_min }} 分钟</span>
                <span v-if="m.rating > 0" class="gold">★ {{ m.rating }}</span>
                <span v-if="m.user_rating && m.user_rating > 0" class="sky">我 {{ m.user_rating }} 分</span>
                <span v-if="m.liked" class="red">❤️ 喜欢</span>
                <span v-if="m.watched || m.watch?.completed" class="green">✓ 已观看</span>
                <span v-for="g in m.genres.slice(0, 3)" :key="g" class="map-list-tag">{{ g }}</span>
              </div>
              <p v-if="m.plot" class="map-list-plot">{{ m.plot }}</p>
            </div>
            <div class="map-list-btns">
              <a :href="moviePlayHref(m.movie_id)" class="primary btn-sm map-list-play map-btn-link" @click="onActorPlayClick($event, m, profile.directed_movies)">▶ 播放</a>
              <a :href="movieDetailHref(m.movie_id)" class="btn-sm map-list-play map-btn-link" @click="onActorDetailClick($event, m)">详情</a>
            </div>
          </div>
        </div>

        <div v-else class="map-poster-grid">
          <div v-for="m in profile.directed_movies" :key="`dir-${m.movie_id}`" class="map-poster-card">
            <div class="map-poster-wrap">
              <a
                :href="moviePlayHref(m.movie_id)"
                class="map-cover-link"
                :title="`直接播放「${m.title}」并加入导演播放列表（中键/右键可新标签页播放）`"
                @click="onActorPlayClick($event, m, profile.directed_movies)"
              >
                <img :src="withPosterBust(m.poster_url, m.movie_id, posterBump)" loading="lazy" />
                <span class="map-play-fab">▶</span>
              </a>
              <div class="badges-tl">
                <span v-if="m.rating > 0" class="tag" style="background: rgba(245, 158, 11, 0.92); color: #0b101b;">
                  {{ m.rating }}
                </span>
                <span v-if="m.user_rating && m.user_rating > 0" class="tag" style="background: rgba(56, 189, 248, 0.9); color: #0b101b;">
                  我 {{ m.user_rating }}
                </span>
              </div>
              <div class="badges-tr">
                <span v-if="m.liked" class="tag" style="background: rgba(239, 68, 68, 0.9); color: #fff;">♥</span>
                <span v-if="m.watched || m.watch?.completed" class="tag" style="background: rgba(16, 185, 129, 0.88); color: #fff;">✓</span>
              </div>
            </div>
            <a :href="movieDetailHref(m.movie_id)" class="map-poster-meta map-link" @click="onActorDetailClick($event, m)">
              <div class="map-poster-title" :title="m.title">{{ m.title }}</div>
              <div class="map-poster-sub">
                <span>{{ m.year || categoryLabel(m.category) }}</span>
              </div>
            </a>
          </div>
        </div>
      </section>

      <!-- 🌟 演员其他作品与一键检索下载（来自 TMDB 全量履历） -->
      <section v-if="profile.remote_works && profile.remote_works.length" class="map-section">
        <div class="map-sec-head" style="justify-content: space-between; flex-wrap: wrap;">
          <div style="display: flex; align-items: baseline; gap: 10px;">
            <h2>更多参演 / 执导作品</h2>
            <span class="map-sec-count">共 {{ profile.remote_works.length }} 部（可直接在线观看或找源下载）</span>
          </div>
          <div class="map-remote-filters">
            <button
              v-for="tab in ([
                { k: 'all', label: '全部' },
                { k: 'missing', label: '☁️ 未入库' },
                { k: 'movie', label: '🎬 电影' },
                { k: 'tv', label: '📺 剧集' },
              ] as const)"
              :key="tab.k"
              class="btn-sm"
              :class="{ active: remoteFilter === tab.k }"
              @click="remoteFilter = tab.k"
            >
              {{ tab.label }}
            </button>
          </div>
        </div>

        <div class="map-poster-grid">
          <div
            v-for="rw in filteredRemoteWorks"
            :key="`rw-${rw.media_type}-${rw.tmdb_id}`"
            class="map-poster-card map-remote-card"
            @click="rw.in_library && rw.local_movie_id ? emit('open-movie-id', rw.local_movie_id) : openOnlineWork(rw, false)"
          >
            <div class="map-poster-wrap">
              <img v-if="rw.poster_url" :src="rw.poster_url" loading="lazy" :alt="rw.title" />
              <div v-else class="map-remote-placeholder">🎬</div>
              <div class="badges-tl">
                <span v-if="rw.rating > 0" class="tag" style="background: rgba(245, 158, 11, 0.92); color: #0b101b;">
                  {{ rw.rating.toFixed(1) }}
                </span>
                <span class="tag">{{ rw.media_type === 'tv' ? '剧集' : '电影' }}</span>
              </div>
              <div class="badges-tr">
                <span
                  v-if="rw.in_library"
                  class="tag"
                  style="background: rgba(16, 185, 129, 0.92); color: #fff;"
                >
                  ✓ 已在库
                </span>
                <span
                  v-else
                  class="tag"
                  style="background: rgba(37, 99, 235, 0.9); color: #fff;"
                >
                  可下载
                </span>
              </div>
            </div>
            <div class="map-poster-meta">
              <div class="map-poster-title" :title="rw.title">{{ rw.title }}</div>
              <div class="map-poster-sub" style="display: flex; justify-content: space-between; align-items: center; gap: 6px;">
                <span class="map-rw-subtxt">{{ rw.year || '未知年份' }}</span>
                <button
                  v-if="rw.in_library && rw.local_movie_id"
                  class="btn-sm map-rw-btn"
                  @click.stop="emit('open-movie-id', rw.local_movie_id)"
                >
                  ▶ 观看
                </button>
                <div v-else style="display: flex; gap: 3px;">
                  <button class="primary btn-sm map-rw-btn" title="进入统一播放器免下载在线观看" @click.stop="openOnlineWork(rw, true)">▶ 在线</button>
                  <button class="btn-sm map-rw-btn" :disabled="smartBusyId === rw.tmdb_id" title="自动找最佳高清片源并推入下载" @click.stop="smartAutoDownload(rw)">{{ smartBusyId === rw.tmdb_id ? '...' : '⬇️' }}</button>
                  <button class="btn-sm map-rw-btn" title="展开完整磁力列表自行挑选下载或播放" @click.stop="openWorkSearch(rw)">🔍</button>
                  <button class="btn-sm map-rw-btn" :title="watchlistIdSet.has(rw.tmdb_id) ? '移出想看清单' : '加入想看清单'" @click.stop="toggleRemoteWatchlist(rw)">{{ watchlistIdSet.has(rw.tmdb_id) ? '📌' : '☆' }}</button>
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>
    </template>

    <!-- 磁力检索与下载推送弹窗（联动 Media Hub 8090 -> Aria2 / qBittorrent） -->
    <div v-if="dlModalOpen && dlWork" class="modal-backdrop" @click.self="dlModalOpen = false">
      <div class="modal-box map-dl-modal">
        <div class="modal-header">
          <span>⬇️ 检索资源并推送下载 · {{ dlWork.title }} <template v-if="dlWork.year">({{ dlWork.year }})</template></span>
          <button class="modal-close" @click="dlModalOpen = false">✕</button>
        </div>

        <div class="map-dl-controls">
          <input
            v-model="dlQuery"
            type="text"
            placeholder="输入片名、原名或年份..."
            style="flex: 1; min-width: 180px;"
            @keyup.enter="runHubSearch()"
          />
          <button
            v-if="dlWork.original_title && dlWork.original_title !== dlWork.title"
            class="btn-sm"
            title="用原外文片名重新检索（常可搜出更多高清种源）"
            @click="runHubSearch(dlWork.year ? `${dlWork.original_title} ${dlWork.year}` : dlWork.original_title)"
          >
            🔤 用原名搜 ({{ dlWork.original_title }})
          </button>
          <select v-model="dlResFilter" style="width: 100px;" @change="runHubSearch()">
            <option value="">全分辨率</option>
            <option value="4K">仅 4K</option>
            <option value="1080p">仅 1080P</option>
          </select>
          <label class="chk-lbl" style="font-size: 12px;">
            <input v-model="dlPreferChinese" type="checkbox" @change="runHubSearch()" />
            中字/国语优先
          </label>
          <button class="primary btn-sm" :disabled="dlLoading" @click="runHubSearch()">
            {{ dlLoading ? '搜索中...' : '🔎 搜索磁力' }}
          </button>
        </div>

        <div class="map-dl-dirrow">
          <span>保存目录：</span>
          <select v-if="dlPaths.length" v-model="dlDir" style="flex: 1; max-width: 420px;">
            <option v-for="p in dlPaths" :key="p.path" :value="p.path">{{ p.label }} ({{ p.path }})</option>
          </select>
          <input
            v-else
            v-model="dlDir"
            type="text"
            placeholder="留空则使用下载器默认保存目录"
            style="flex: 1; max-width: 420px;"
          />
        </div>

        <div v-if="searchHistory.length" class="map-dl-dirrow" style="gap: 6px;">
          <span>🕒 最近检索记录：</span>
          <button
            v-for="h in searchHistory.slice(0, 6)"
            :key="h.id"
            class="btn-sm"
            style="font-size: 11px; padding: 2px 8px;"
            :title="`秒恢复「${h.query}」的 ${h.result_count} 条结果`"
            @click="dlQuery = h.query; dlResults = h.results || []; dlError = ''"
          >
            {{ h.query }} ({{ h.result_count }})
          </button>
        </div>

        <div class="map-dl-results">
          <div v-if="dlLoading" class="map-dl-empty">⏳ 正在跨站检索高清片源（SolidTorrents / TPB / Nyaa / Jackett）...</div>
          <div v-else-if="dlError" class="map-dl-empty" style="color: #fca5a5;">⚠️ {{ dlError }}</div>
          <div v-else-if="!dlResults.length" class="map-dl-empty">
            未找到匹配种源，可尝试点击上方「🔤 用原名搜」或去掉年份后重新搜索。
          </div>
          <div
            v-for="(item, idx) in dlResults"
            :key="`${item.hash || item.title}-${idx}`"
            class="map-dl-row"
          >
            <div class="map-dl-info">
              <div class="map-dl-title">
                <span v-if="item.recommended || idx === 0" class="tag" style="background: rgba(16,185,129,0.22); color: #34d399; margin-right: 6px;">⚡ 智能优选</span>
                {{ item.title }}
              </div>
              <div class="map-dl-meta">
                <span v-if="item.resolution && item.resolution !== 'Unknown'" class="tag">{{ item.resolution }}</span>
                <span v-if="item.size" class="tag">{{ item.size }}</span>
                <span class="tag" style="color: #34d399;">🌱 做种 {{ item.seeders || 0 }}</span>
                <span v-if="item.source" class="tag">{{ item.source }}</span>
                <span v-for="tg in (item.tags || []).slice(0, 3)" :key="tg" class="tag">{{ tg }}</span>
              </div>
            </div>
            <div class="map-dl-btns">
              <button v-if="item.magnet || item.torrent_url" class="primary btn-sm" title="免下载直接通过 TorrServer 在线观看" @click="openTorrentStream(item)">⚡ 在线播</button>
              <button class="btn-sm" :disabled="pushingIdx === idx" @click="pushToAria2(item, idx)">⬇️ Aria2</button>
              <button class="btn-sm" :disabled="pushingIdx === idx" title="推送到 qBittorrent" @click="pushToQb(item, idx)">🟢 qB</button>
              <button v-if="item.magnet" class="btn-sm" title="复制磁力链接" @click="copyMagnet(item.magnet)">📋</button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.map-shell {
  display: flex;
  flex-direction: column;
  gap: 22px;
  padding: 4px 2px 32px;
}

.map-topbar {
  display: flex;
  align-items: center;
  gap: 12px;
}

.map-back-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 14px;
  border-radius: 999px;
  background: var(--bg-surface);
  border: 1px solid var(--border-default);
  color: var(--fg-default);
  font-size: 13px;
}

.map-back-btn:hover {
  border-color: var(--brand);
}

.map-loading {
  padding: 40px 0;
  text-align: center;
  color: var(--fg-muted);
}

.map-hero {
  display: flex;
  gap: 24px;
  align-items: flex-start;
  flex-wrap: wrap;
}

.map-portrait {
  width: 170px;
  aspect-ratio: 3 / 4;
  border-radius: var(--radius-lg);
  overflow: hidden;
  border: 1px solid var(--border-subtle);
  background: var(--bg-sunken);
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  box-shadow: var(--shadow-2);
}

.map-portrait img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.map-portrait-initials {
  font-size: 46px;
  font-weight: 700;
  color: var(--fg-default);
}

.map-info {
  flex: 1;
  min-width: 260px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.map-name {
  margin: 0;
  font-size: clamp(22px, 2.5vw, 30px);
  color: var(--fg-default);
}

.map-orig {
  font-size: 13px;
  color: var(--fg-muted);
  margin-top: -6px;
}

.map-stats-row {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.map-stat-pill,
.map-genre-pill {
  font-size: 11.5px;
  padding: 2px 9px;
  border-radius: 999px;
  background: var(--bg-sunken);
  border: 1px solid var(--border-default);
  color: var(--fg-default);
}

.map-stat-pill.gold {
  color: var(--warning);
  border-color: var(--warning);
}

.map-bio-wrap {
  position: relative;
  max-width: 960px;
}

.map-bio {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  color: var(--fg-default);
}

.map-bio.collapsed {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.map-bio.muted {
  color: var(--fg-muted);
}

.map-bio-toggle {
  border: none;
  background: transparent;
  padding: 2px 0;
  color: var(--brand);
  font-size: 12px;
}

.map-actions { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; padding-top: 4px; }
.map-view-switch { display: inline-flex; gap: 4px; padding: 2px; border-radius: 8px; background: var(--bg-surface); border: 1px solid var(--border-subtle); }
.map-section { display: flex; flex-direction: column; gap: 12px; }
.map-sec-head { display: flex; align-items: baseline; gap: 10px; }
.map-sec-head h2 { margin: 0; font-size: 16px; color: var(--fg-default); }
.map-sec-count { font-size: 12px; color: var(--muted); }
.map-poster-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(168px, 1fr)); gap: 14px; }
.map-poster-card { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; cursor: pointer; transition: border-color 0.15s ease, transform 0.15s ease; }
.map-poster-card:hover { border-color: var(--accent); transform: translateY(-2px); }
.map-poster-wrap { position: relative; width: 100%; aspect-ratio: 2 / 3; background: #0d131f; overflow: hidden; }
.map-poster-wrap img { width: 100%; height: 100%; object-fit: cover; display: block; }
.map-poster-meta { padding: 8px 10px 9px; }
.map-poster-title { font-size: 13px; font-weight: 600; color: var(--ui-text-strong); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.map-poster-sub { margin-top: 2px; font-size: 11px; color: var(--muted); }
.map-list { display: flex; flex-direction: column; gap: 10px; }
.map-list-row { display: flex; align-items: center; gap: 14px; padding: 10px 14px; border-radius: var(--radius-md); background: var(--bg-surface); border: 1px solid var(--border-subtle); cursor: pointer; transition: border-color 0.15s ease, background 0.15s ease; }

.map-list-row:hover {
  border-color: var(--brand);
  background: var(--bg-hover);
}

.map-list-thumb {
  width: 64px;
  aspect-ratio: 2 / 3;
  border-radius: 7px;
  object-fit: cover;
  flex-shrink: 0;
  background: var(--bg-sunken);
}

.map-list-body {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.map-list-title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 14px;
  color: var(--fg-default);
}

.map-list-orig {
  font-size: 12px;
  color: var(--fg-muted);
}

.map-list-meta {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
  font-size: 12px;
  color: var(--fg-muted);
}

.map-list-meta .gold { color: var(--warning); font-weight: 600; }
.map-list-meta .sky { color: var(--brand); font-weight: 600; }
.map-list-meta .red { color: var(--danger); }
.map-list-meta .green { color: var(--success); }

.map-list-tag {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 999px;
  background: var(--bg-sunken);
  border: 1px solid var(--border-default);
}

.map-list-plot {
  margin: 0;
  font-size: 12px;
  color: var(--fg-muted);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.map-list-play {
  flex-shrink: 0;
}

.map-remote-filters {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}

.map-remote-filters .btn-sm.active {
  background: var(--brand-surface);
  border-color: var(--brand);
  color: var(--brand);
}

.map-remote-placeholder {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 38px;
  color: rgba(148, 163, 184, 0.35);
}

.map-rw-subtxt {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.map-rw-btn {
  padding: 2px 7px;
  font-size: 11px;
  flex-shrink: 0;
}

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

.map-dl-dirrow {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--muted);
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
  color: var(--muted);
  font-size: 13px;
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

.map-link { color: inherit; text-decoration: none; display: block; }
.map-cover-link { position: relative; display: block; width: 100%; height: 100%; color: inherit; text-decoration: none; }
.map-play-fab { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%) scale(0.92); width: 44px; height: 44px; border-radius: 999px; background: rgba(15, 23, 42, 0.78); border: 1px solid rgba(255, 255, 255, 0.28); color: #fff; display: flex; align-items: center; justify-content: center; font-size: 16px; opacity: 0; transition: opacity 0.16s ease, transform 0.16s ease; pointer-events: none; }
.map-poster-card:hover .map-play-fab { opacity: 1; transform: translate(-50%, -50%) scale(1); }
.map-list-thumb-link { display: block; flex-shrink: 0; }
.map-list-btns { display: flex; gap: 6px; flex-shrink: 0; align-items: center; }
.map-btn-link { text-decoration: none; display: inline-flex; align-items: center; justify-content: center; }
@media (max-width: 680px) {
  .map-poster-grid {
    grid-template-columns: repeat(auto-fill, minmax(136px, 1fr));
  }

  .map-list-play {
    display: none;
  }

  .map-dl-row {
    flex-direction: column;
    align-items: stretch;
  }
}
</style>

<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { hubApi, movieApi } from '../../api/client';
import type { ActorProfile, ActorRemoteWork, MovieItem } from '../../types';
import { categoryLabel, isPlainLeftClick, movieDetailHref, moviePlayHref, withPosterBust } from './movieUtils';
import { useOnlineCinema } from '@/domains/cinema/composables/useOnlineCinema';
import ActorMagnetModal from './ActorMagnetModal.vue';
import ActorRemoteWorksSection from './ActorRemoteWorksSection.vue';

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

const dlModalOpen = ref(false);
const dlWork = ref<ActorRemoteWork | null>(null);
const dlPaths = ref<{ label: string; path: string }[]>([]);
const dlDir = ref((() => {
  try {
    return localStorage.getItem('media_hub_selected_dir') || '';
  } catch {
    return '';
  }
})());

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

function openWorkSearch(work: ActorRemoteWork) {
  dlWork.value = work;
  dlModalOpen.value = true;
  void ensureHubPaths();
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

const localSections = computed(() => {
  if (!profile.value) return [];
  const out: { key: string; title: string; roleLabel: string; movies: MovieItem[] }[] = [];
  if (profile.value.acted_movies.length) {
    out.push({ key: 'acted', title: '作为演员', roleLabel: '演员', movies: profile.value.acted_movies });
  }
  if (profile.value.directed_movies.length) {
    out.push({ key: 'dir', title: '作为导演', roleLabel: '导演', movies: profile.value.directed_movies });
  }
  return out;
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
    <div class="map-topbar">
      <button class="map-back-btn" title="返回上一页 (Esc)" @click="emit('back')">
        <span>←</span>
        <span>返回</span>
      </button>
    </div>

    <div v-if="loading && !profile" class="map-loading">⏳ 正在加载「{{ actorName }}」的人物资料与作品分组...</div>

    <template v-else-if="profile">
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

      <section v-for="sec in localSections" :key="sec.key" class="map-section">
        <div class="map-sec-head">
          <h2>{{ sec.title }}</h2>
          <span class="map-sec-count">共 {{ sec.movies.length }} 部</span>
        </div>

        <div v-if="viewMode === 'list'" class="map-list">
          <div v-for="m in sec.movies" :key="`${sec.key}-list-${m.movie_id}`" class="map-list-row">
            <a
              :href="moviePlayHref(m.movie_id)"
              class="map-list-thumb-link"
              :title="`点击直接播放并载入${sec.roleLabel}作品列表（右键可新标签页播放）`"
              @click="onActorPlayClick($event, m, sec.movies)"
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
              <a :href="moviePlayHref(m.movie_id)" class="primary btn-sm map-list-play map-btn-link" @click="onActorPlayClick($event, m, sec.movies)">▶ 播放</a>
              <a :href="movieDetailHref(m.movie_id)" class="btn-sm map-list-play map-btn-link" @click="onActorDetailClick($event, m)">详情</a>
            </div>
          </div>
        </div>

        <div v-else class="map-poster-grid">
          <div v-for="m in sec.movies" :key="`${sec.key}-${m.movie_id}`" class="map-poster-card">
            <div class="map-poster-wrap">
              <a
                :href="moviePlayHref(m.movie_id)"
                class="map-cover-link"
                :title="`直接播放「${m.title}」并加入${sec.roleLabel}播放列表（中键/右键可新标签页播放）`"
                @click="onActorPlayClick($event, m, sec.movies)"
              >
                <img :src="withPosterBust(m.poster_url, m.movie_id, posterBump)" loading="lazy" />
                <span class="map-play-fab">▶</span>
              </a>
              <div class="badges-tl">
                <span v-if="m.rating > 0" class="tag tag-rating">{{ m.rating }}</span>
                <span v-if="m.user_rating && m.user_rating > 0" class="tag tag-user-score">我 {{ m.user_rating }}</span>
              </div>
              <div class="badges-tr">
                <span v-if="m.liked" class="tag tag-liked">♥</span>
                <span v-if="m.watched || m.watch?.completed" class="tag tag-watched">✓</span>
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

      <ActorRemoteWorksSection
        v-if="profile.remote_works && profile.remote_works.length"
        :works="profile.remote_works"
        :hide-jav="hideJav"
        :dl-dir="dlDir"
        @open-movie-id="emit('open-movie-id', $event)"
        @open-online="(rw, auto) => openOnlineWork(rw, auto)"
        @open-search="openWorkSearch"
        @download-started="emit('download-started')"
        @ensure-paths="ensureHubPaths"
      />
    </template>

    <ActorMagnetModal
      :visible="dlModalOpen"
      :work="dlWork"
      :hide-jav="hideJav"
      :dl-paths="dlPaths"
      :dl-dir="dlDir"
      @close="dlModalOpen = false"
      @update:dl-dir="dlDir = $event"
      @download-started="emit('download-started')"
      @open-torrent-stream="openTorrentStream"
    />
  </div>
</template>

<style scoped>
.map-shell { display: flex; flex-direction: column; gap: 22px; padding: 4px 2px 32px; }
.map-topbar { display: flex; align-items: center; gap: 12px; }
.map-back-btn { display: inline-flex; align-items: center; gap: 6px; padding: 6px 14px; border-radius: 999px; background: var(--bg-surface); border: 1px solid var(--border-default); color: var(--fg-default); font-size: 13px; }
.map-back-btn:hover { border-color: var(--brand); }
.map-loading { padding: 40px 0; text-align: center; color: var(--fg-muted); }
.map-hero { display: flex; gap: 24px; align-items: flex-start; flex-wrap: wrap; }
.map-portrait { width: 170px; aspect-ratio: 3 / 4; border-radius: var(--radius-lg); overflow: hidden; border: 1px solid var(--border-subtle); background: var(--bg-sunken); display: flex; align-items: center; justify-content: center; flex-shrink: 0; box-shadow: var(--shadow-2); }
.map-portrait img { width: 100%; height: 100%; object-fit: cover; display: block; }
.map-portrait-initials { font-size: 46px; font-weight: 700; color: var(--fg-default); }
.map-info { flex: 1; min-width: 260px; display: flex; flex-direction: column; gap: 10px; }
.map-name { margin: 0; font-size: clamp(22px, 2.5vw, 30px); color: var(--fg-default); }
.map-orig { font-size: 13px; color: var(--fg-muted); margin-top: -6px; }
.map-stats-row { display: flex; gap: 8px; flex-wrap: wrap; }
.map-stat-pill, .map-genre-pill { font-size: 11.5px; padding: 2px 9px; border-radius: 999px; background: var(--bg-sunken); border: 1px solid var(--border-default); color: var(--fg-default); }
.map-stat-pill.gold { color: var(--warning); border-color: var(--warning); }
.map-bio-wrap { position: relative; max-width: 960px; }
.map-bio { margin: 0; font-size: 13px; line-height: 1.7; color: var(--fg-default); }
.map-bio.collapsed { display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.map-bio.muted { color: var(--fg-muted); }
.map-bio-toggle { border: none; background: transparent; padding: 2px 0; color: var(--brand); font-size: 12px; }
.map-actions { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; padding-top: 4px; }
.map-view-switch { display: inline-flex; gap: 4px; padding: 2px; border-radius: 8px; background: var(--bg-surface); border: 1px solid var(--border-subtle); }
.map-section { display: flex; flex-direction: column; gap: 12px; }
.map-sec-head { display: flex; align-items: baseline; gap: 10px; }
.map-sec-head h2 { margin: 0; font-size: 16px; color: var(--fg-default); }
.map-sec-count { font-size: 12px; color: var(--fg-muted); }
.map-poster-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(168px, 1fr)); gap: 14px; }
.map-poster-card { background: var(--bg-surface); border: 1px solid var(--border-subtle); border-radius: 10px; overflow: hidden; cursor: pointer; transition: border-color 0.15s ease, transform 0.15s ease; }
.map-poster-card:hover { border-color: var(--brand); transform: translateY(-2px); }
.map-poster-wrap { position: relative; width: 100%; aspect-ratio: 2 / 3; background: var(--bg-sunken); overflow: hidden; }
.map-poster-wrap img { width: 100%; height: 100%; object-fit: cover; display: block; }
.map-poster-meta { padding: 8px 10px 9px; }
.map-poster-title { font-size: 13px; font-weight: 600; color: var(--fg-default); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.map-poster-sub { margin-top: 2px; font-size: 11px; color: var(--fg-muted); }
.map-list { display: flex; flex-direction: column; gap: 10px; }
.map-list-row { display: flex; align-items: center; gap: 14px; padding: 10px 14px; border-radius: var(--radius-md); background: var(--bg-surface); border: 1px solid var(--border-subtle); cursor: pointer; transition: border-color 0.15s ease, background 0.15s ease; }
.map-list-row:hover { border-color: var(--brand); background: var(--bg-hover); }
.map-list-thumb { width: 64px; aspect-ratio: 2 / 3; border-radius: 7px; object-fit: cover; flex-shrink: 0; background: var(--bg-sunken); }
.map-list-body { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 4px; }
.map-list-title { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; font-size: 14px; color: var(--fg-default); }
.map-list-orig { font-size: 12px; color: var(--fg-muted); }
.map-list-meta { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; font-size: 12px; color: var(--fg-muted); }
.map-list-meta .gold { color: var(--warning); font-weight: 600; }
.map-list-meta .sky { color: var(--brand); font-weight: 600; }
.map-list-meta .red { color: var(--danger); }
.map-list-meta .green { color: var(--success); }
.map-list-tag { font-size: 11px; padding: 1px 7px; border-radius: 999px; background: var(--bg-sunken); border: 1px solid var(--border-default); }
.map-list-plot { margin: 0; font-size: 12px; color: var(--fg-muted); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.map-list-play { flex-shrink: 0; }
.map-link { color: inherit; text-decoration: none; display: block; }
.map-cover-link { position: relative; display: block; width: 100%; height: 100%; color: inherit; text-decoration: none; }
.map-play-fab { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%) scale(0.92); width: 44px; height: 44px; border-radius: 999px; background: rgba(15, 23, 42, 0.78); border: 1px solid rgba(255, 255, 255, 0.28); color: #fff; display: flex; align-items: center; justify-content: center; font-size: 16px; opacity: 0; transition: opacity 0.16s ease, transform 0.16s ease; pointer-events: none; }
.map-poster-card:hover .map-play-fab { opacity: 1; transform: translate(-50%, -50%) scale(1); }
.map-list-thumb-link { display: block; flex-shrink: 0; }
.map-list-btns { display: flex; gap: 6px; flex-shrink: 0; align-items: center; }
.map-btn-link { text-decoration: none; display: inline-flex; align-items: center; justify-content: center; }
@media (max-width: 680px) {
  .map-poster-grid { grid-template-columns: repeat(auto-fill, minmax(136px, 1fr)); }
  .map-list-play { display: none; }
}
</style>

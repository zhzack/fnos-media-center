<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { movieApi } from '../../api/movieApi';
import { formatBytes } from '../../composables/useFormat';
import type { EpisodeMetaItem, MovieItem } from '../../types';
import { withPosterBust } from './movieUtils';

const props = defineProps<{
  movie: MovieItem;
  activeEpIdx: number;
  autoPlayNext: boolean;
  posterBump: Record<number, number>;
  isOnline: boolean;
}>();

const emit = defineEmits<{
  (e: 'play-episode', idx: number): void;
  (e: 'add-to-queue', movie: MovieItem, epIdx: number): void;
  (e: 'clean-filenames', movie: MovieItem): void;
  (e: 'remove-episode', movie: MovieItem, epPath: string, epIdx: number, deleteFile: boolean): void;
  (e: 'update:autoPlayNext', val: boolean): void;
}>();

const selectedSeason = ref<number | null>(null);
const showEpFileRows = ref(false);
const episodeMetaMap = ref<Record<number, EpisodeMetaItem>>({});

const seasonsList = computed(() => props.movie.seasons || []);

const activeSeasonNum = computed(() => {
  if (!seasonsList.value.length) return null;
  if (selectedSeason.value !== null && seasonsList.value.some((s) => s.season === selectedSeason.value)) {
    return selectedSeason.value;
  }
  const activeV = props.movie.videos?.[props.activeEpIdx];
  if (activeV && typeof activeV.season === 'number' && seasonsList.value.some((s) => s.season === activeV.season)) {
    return activeV.season;
  }
  return seasonsList.value[0].season;
});

const visibleEpisodes = computed(() => {
  const all = (props.movie.videos || []).map((v, idx) => ({ v, origIdx: idx }));
  if (!seasonsList.value.length || activeSeasonNum.value === null) return all;
  const filtered = all.filter((item) => (item.v.season ?? 1) === activeSeasonNum.value);
  return filtered.length ? filtered : all;
});

const hasEpisodeMeta = computed(() => Object.keys(episodeMetaMap.value).length > 0);
const hasDirtyFilename = computed(() =>
  (props.movie.videos || []).some((v) =>
    /(?:@|\.(?:com|net|org|cc|tv|me|io|vip)@|^\[[^\]]*\.[^\]]+\])/i.test(v.name || ''),
  ),
);

function epProgressFor(vpath: string) {
  return props.movie.episode_progress?.[vpath] || null;
}

function epMetaFor(v: MovieItem['videos'][number], origIdx: number): EpisodeMetaItem | null {
  const epNum = typeof v.episode === 'number' && v.episode > 0 ? v.episode : origIdx + 1;
  return episodeMetaMap.value[epNum] || null;
}

function formatEpChip(v: MovieItem['videos'][number], origIdx: number): string {
  return typeof v.episode === 'number' && v.episode > 0 ? `第 ${v.episode} 集` : `P${origIdx + 1}`;
}

async function loadEpisodeMeta(movieId: number, seasonNum: number | null) {
  episodeMetaMap.value = {};
  if (movieId <= 0 || seasonNum === null || (props.movie.videos?.length || 0) <= 1) return;
  try {
    const res = await movieApi.getEpisodeMeta(movieId, seasonNum);
    if (props.movie.movie_id !== movieId) return;
    const map: Record<number, EpisodeMetaItem> = {};
    for (const ep of res.episodes || []) {
      if (ep.episode > 0) map[ep.episode] = ep;
    }
    episodeMetaMap.value = map;
  } catch {
    /* fallback to compact episode pills */
  }
}

watch(
  () => [props.movie.movie_id, props.activeEpIdx] as const,
  () => {
    const activeV = props.movie.videos?.[props.activeEpIdx];
    if (activeV && typeof activeV.season === 'number') selectedSeason.value = activeV.season;
    else if ((props.movie.seasons || []).length) selectedSeason.value = props.movie.seasons![0].season;
    else selectedSeason.value = null;
    showEpFileRows.value = (props.movie.videos?.length || 0) <= 1;
  },
  { immediate: true },
);

watch(
  () => [props.movie.movie_id, activeSeasonNum.value] as const,
  ([mid, sNum]) => {
    void loadEpisodeMeta(mid, sNum);
  },
  { immediate: true },
);
</script>

<template>
  <!-- 季海报卡片（剧集 / 多季聚合展示，点击切换下方分集） -->
  <section v-if="seasonsList.length > 0" class="mdp-section">
    <div class="mdp-section-head">
      <h2>季海报与选季 ({{ seasonsList.length }})</h2>
      <span class="mdp-hint">点击季海报切换下方分集列表</span>
    </div>
    <div class="mdp-seasons-strip">
      <button
        v-for="s in seasonsList"
        :key="s.season"
        class="mdp-season-card"
        :class="{ active: s.season === activeSeasonNum }"
        @click="selectedSeason = s.season"
      >
        <div class="mdp-season-poster">
          <img
            :src="withPosterBust(s.poster_url || movie.poster_url, movie.movie_id, posterBump)"
            loading="lazy"
            :alt="s.title"
          />
          <span v-if="movie.rating > 0" class="mdp-season-rating">{{ movie.rating.toFixed(1) }}</span>
        </div>
        <div class="mdp-season-title">{{ s.title }}</div>
        <div class="mdp-season-sub">
          共 {{ s.episode_count }} 集<template v-if="movie.year"> · {{ movie.year }}</template>
        </div>
      </button>
    </div>
  </section>

  <!-- 选集 / 视频文件清单 -->
  <section v-if="movie.videos.length > 0" class="mdp-section">
    <div class="mdp-section-head">
      <h2>
        选集
        <template v-if="seasonsList.length && activeSeasonNum !== null">
          · 第 {{ activeSeasonNum }} 季 ({{ visibleEpisodes.length }})
        </template>
        <template v-else> / 视频文件 ({{ movie.videos.length }}) </template>
      </h2>
      <div class="mdp-ep-head-tools">
        <button v-if="!isOnline && movie.videos.length > 1" class="btn-sm" @click="showEpFileRows = !showEpFileRows">
          {{ showEpFileRows ? '🎞 紧凑选集' : '📁 文件管理' }}
        </button>
        <button
          v-if="!isOnline && hasDirtyFilename"
          class="btn-sm"
          title="自动去除 4k688.com@ 等广告前缀并同步重命名配套字幕"
          @click="emit('clean-filenames', movie)"
        >
          ✂️ 去广告重命名
        </button>
        <label class="chk-lbl">
          <input
            :checked="autoPlayNext"
            type="checkbox"
            @change="emit('update:autoPlayNext', ($event.target as HTMLInputElement).checked)"
          />
          <span>播完自动下一集 / 下一待播</span>
        </label>
      </div>
    </div>

    <div v-if="!showEpFileRows && visibleEpisodes.length > 1 && hasEpisodeMeta" class="mdp-ep-rich-grid">
      <button
        v-for="{ v, origIdx } in visibleEpisodes"
        :key="v.path"
        class="mdp-ep-rich-card"
        :class="{ active: origIdx === activeEpIdx, watched: epProgressFor(v.path)?.completed }"
        :title="v.name"
        @click="emit('play-episode', origIdx)"
      >
        <div class="mdp-ep-still-wrap">
          <img
            v-if="epMetaFor(v, origIdx)?.still_url"
            :src="epMetaFor(v, origIdx)!.still_url"
            loading="lazy"
            :alt="epMetaFor(v, origIdx)?.name || v.name"
          />
          <div v-else class="mdp-ep-still-fallback">▶ {{ formatEpChip(v, origIdx) }}</div>
          <span v-if="epProgressFor(v.path)?.completed" class="mdp-ep-done-badge">✓ 已看</span>
          <span v-else-if="epMetaFor(v, origIdx)?.runtime" class="mdp-ep-dur-badge">
            {{ epMetaFor(v, origIdx)!.runtime }}m
          </span>
          <div v-if="(epProgressFor(v.path)?.percent || 0) > 1" class="mdp-ep-prog-bar">
            <div class="mdp-ep-prog-fill" :style="{ width: `${epProgressFor(v.path)!.percent}%` }"></div>
          </div>
        </div>
        <div class="mdp-ep-rich-body">
          <div class="mdp-ep-rich-title">
            <span class="mdp-ep-rich-num">{{ formatEpChip(v, origIdx) }}</span>
            <span class="mdp-ep-rich-name">{{ epMetaFor(v, origIdx)?.name || v.name }}</span>
          </div>
          <p v-if="epMetaFor(v, origIdx)?.overview" class="mdp-ep-rich-ov">
            {{ epMetaFor(v, origIdx)!.overview }}
          </p>
          <div class="mdp-ep-rich-meta">
            <span v-if="epMetaFor(v, origIdx)?.air_date">{{ epMetaFor(v, origIdx)!.air_date }}</span>
            <span>{{ formatBytes(v.size) }}</span>
          </div>
        </div>
      </button>
    </div>

    <div v-else-if="!showEpFileRows && visibleEpisodes.length > 1" class="mdp-ep-pills">
      <button
        v-for="{ v, origIdx } in visibleEpisodes"
        :key="v.path"
        class="mdp-ep-pill"
        :class="{ active: origIdx === activeEpIdx, watched: epProgressFor(v.path)?.completed }"
        :title="v.name"
        @click="emit('play-episode', origIdx)"
      >
        <span>{{ formatEpChip(v, origIdx) }}</span>
        <span v-if="epProgressFor(v.path)?.completed" class="mdp-pill-done">✓</span>
        <span v-else-if="(epProgressFor(v.path)?.percent || 0) > 2" class="mdp-pill-prog">
          <span :style="{ width: `${epProgressFor(v.path)!.percent}%` }"></span>
        </span>
      </button>
    </div>

    <div v-if="showEpFileRows || visibleEpisodes.length <= 1" class="mdp-episodes-grid">
      <div v-for="{ v, origIdx } in visibleEpisodes" :key="v.path" class="mdp-ep-row" :class="{ active: origIdx === activeEpIdx }">
        <button class="mdp-ep-play" @click="emit('play-episode', origIdx)">
          <span class="mdp-ep-idx">{{ formatEpChip(v, origIdx) }}</span>
          <span class="mdp-ep-name">{{ v.name }}</span>
          <span class="mdp-ep-size">{{ formatBytes(v.size) }}</span>
        </button>
        <div v-if="!isOnline" class="mdp-ep-actions">
          <button class="btn-sm" title="加入待播清单" @click="emit('add-to-queue', movie, origIdx)">➕ 待播</button>
          <button class="btn-sm" title="仅从选集移除" @click="emit('remove-episode', movie, v.path, origIdx, false)">🧹 移出</button>
          <button class="danger btn-sm" title="删除硬盘文件" @click="emit('remove-episode', movie, v.path, origIdx, true)">🗑️ 删文件</button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.mdp-section { display: flex; flex-direction: column; gap: 12px; }
.mdp-section-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.mdp-section-head h2 { margin: 0; font-size: 16px; color: var(--fg-default); }
.mdp-hint { font-size: 12px; color: var(--fg-muted); }
.mdp-ep-head-tools { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.mdp-seasons-strip { display: flex; gap: 14px; overflow-x: auto; padding-bottom: 6px; }
.mdp-season-card {
  flex: 0 0 132px; display: flex; flex-direction: column; align-items: center; gap: 4px; padding: 6px;
  border-radius: var(--radius-md); background: var(--bg-surface); border: 1.5px solid var(--border-subtle);
  cursor: pointer; transition: transform 0.14s ease, border-color 0.14s ease;
}
.mdp-season-card:hover { transform: translateY(-2px); border-color: var(--brand); }
.mdp-season-card.active { border-color: var(--brand); background: var(--brand-surface); }
.mdp-season-poster { position: relative; width: 100%; aspect-ratio: 2 / 3; border-radius: 7px; overflow: hidden; background: var(--bg-sunken); }
.mdp-season-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.mdp-season-rating { position: absolute; top: 6px; left: 6px; padding: 2px 6px; border-radius: 5px; font-size: 11px; font-weight: 700; background: var(--warning); color: var(--fg-inverse); }
.mdp-season-title { margin-top: 2px; font-size: 13px; font-weight: 600; color: var(--fg-default); }
.mdp-season-sub { font-size: 11px; color: var(--fg-muted); }
.mdp-ep-pills { display: flex; flex-wrap: wrap; gap: 8px; }
.mdp-ep-pill {
  position: relative; overflow: hidden; padding: 7px 14px; border-radius: 8px; font-size: 13px; font-weight: 500;
  color: var(--fg-default); background: var(--bg-surface); border: 1px solid var(--border-default); cursor: pointer;
  transition: background 0.12s ease, border-color 0.12s ease;
}
.mdp-ep-pill:hover { border-color: var(--brand); background: var(--bg-hover); }
.mdp-ep-pill.active { background: var(--brand); border-color: var(--brand); color: var(--fg-inverse); font-weight: 600; }
.mdp-ep-pill.watched { border-color: var(--success); color: var(--success); }
.mdp-pill-done { margin-left: 4px; font-size: 11px; color: var(--success); }
.mdp-pill-prog { position: absolute; left: 0; right: 0; bottom: 0; height: 2.5px; background: var(--bg-sunken); }
.mdp-pill-prog > span { display: block; height: 100%; background: var(--brand); }
.mdp-episodes-grid { display: flex; flex-direction: column; gap: 8px; }
.mdp-ep-row { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 8px 12px; border-radius: var(--radius-md); background: var(--bg-surface); border: 1px solid var(--border-subtle); }
.mdp-ep-row.active { border-color: var(--brand); }
.mdp-ep-play { flex: 1; min-width: 0; display: flex; align-items: center; gap: 10px; border: none; background: transparent; padding: 4px 0; text-align: left; color: var(--fg-default); }
.mdp-ep-idx { font-size: 11px; padding: 2px 7px; border-radius: 6px; background: var(--brand-surface); color: var(--brand); font-weight: 600; }
.mdp-ep-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; }
.mdp-ep-size { font-size: 11px; color: var(--fg-muted); margin-left: auto; flex-shrink: 0; }
.mdp-ep-actions { display: flex; gap: 6px; flex-shrink: 0; }
.mdp-ep-rich-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 12px; }
.mdp-ep-rich-card {
  display: flex; flex-direction: column; text-align: left; padding: 0; border-radius: var(--radius-md); overflow: hidden;
  background: var(--bg-surface); border: 1px solid var(--border-subtle); color: var(--fg-default);
  transition: transform 0.16s ease, border-color 0.16s ease;
}
.mdp-ep-rich-card:hover { transform: translateY(-2px); border-color: var(--brand); }
.mdp-ep-rich-card.active { border-color: var(--brand); box-shadow: 0 0 0 1px var(--brand); }
.mdp-ep-still-wrap { position: relative; aspect-ratio: 16 / 9; background: var(--bg-sunken); overflow: hidden; }
.mdp-ep-still-wrap img { width: 100%; height: 100%; object-fit: cover; display: block; }
.mdp-ep-still-fallback { width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; font-size: 13px; color: var(--fg-muted); }
.mdp-ep-done-badge, .mdp-ep-dur-badge { position: absolute; top: 6px; right: 6px; padding: 2px 7px; border-radius: 6px; font-size: 11px; font-weight: 600; background: rgba(15, 23, 42, 0.82); color: #fff; }
.mdp-ep-done-badge { background: var(--success); color: #fff; }
.mdp-ep-prog-bar { position: absolute; left: 0; right: 0; bottom: 0; height: 3px; background: rgba(255, 255, 255, 0.22); }
.mdp-ep-prog-fill { height: 100%; background: var(--brand); }
.mdp-ep-rich-body { padding: 10px 12px; display: flex; flex-direction: column; gap: 5px; }
.mdp-ep-rich-title { display: flex; align-items: baseline; gap: 6px; font-size: 13px; font-weight: 600; }
.mdp-ep-rich-num { color: var(--brand); flex-shrink: 0; }
.mdp-ep-rich-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mdp-ep-rich-ov { margin: 0; font-size: 12px; line-height: 1.45; color: var(--fg-muted); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
.mdp-ep-rich-meta { display: flex; justify-content: space-between; font-size: 11px; color: var(--fg-muted); }
@media (max-width: 760px) {
  .mdp-ep-row { flex-direction: column; align-items: stretch; }
}
</style>

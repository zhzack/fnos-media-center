<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { movieApi } from '../../api/movieApi';
import type { MovieItem } from '../../types';
import { categoryLabel, isPlainLeftClick, moviePlayHref, withPosterBust } from './movieUtils';

const props = defineProps<{
  movie: MovieItem;
  activeEpIdx: number;
  posterBump: Record<number, number>;
  isOnline: boolean;
}>();

const emit = defineEmits<{
  (e: 'back'): void;
  (e: 'play-episode', idx: number): void;
}>();

const fanartList = ref<{ index: number; name: string; url: string }[]>([]);
const fanartIdx = ref(0);
const fanartHovered = ref(false);
const fanartAutoPlay = ref(true);
let fanartTimer: number | null = null;

const seasonsCount = computed(() => props.movie.season_count || props.movie.seasons?.length || 0);

function stopFanartTimer() {
  if (fanartTimer !== null) {
    clearInterval(fanartTimer);
    fanartTimer = null;
  }
}

function syncFanartTimer() {
  stopFanartTimer();
  if (fanartList.value.length > 1 && fanartAutoPlay.value && !fanartHovered.value) {
    fanartTimer = window.setInterval(() => {
      if (fanartList.value.length > 1) {
        fanartIdx.value = (fanartIdx.value + 1) % fanartList.value.length;
      }
    }, 4000);
  }
}

async function loadFanarts(movieId: number) {
  stopFanartTimer();
  fanartList.value = [];
  fanartIdx.value = 0;
  if (props.isOnline || movieId <= 0) return;
  try {
    const res = await movieApi.getMovieFanarts(movieId);
    if (props.movie.movie_id !== movieId) return;
    fanartList.value = res.items || [];
    syncFanartTimer();
  } catch {
    /* keep fallback poster/fanart */
  }
}

const currentFanartUrl = computed(() => {
  if (props.isOnline) return props.movie.fanart_url || props.movie.poster_url || '';
  const item = fanartList.value[fanartIdx.value];
  if (item?.url) return withPosterBust(item.url, props.movie.movie_id, props.posterBump);
  return withPosterBust(props.movie.fanart_url || props.movie.poster_url, props.movie.movie_id, props.posterBump);
});

function stepFanart(delta: number) {
  const n = fanartList.value.length;
  if (n <= 1) return;
  fanartIdx.value = (fanartIdx.value + delta + n) % n;
  syncFanartTimer();
}

function onPosterPlayClick(ev: MouseEvent) {
  if (!isPlainLeftClick(ev)) return;
  ev.preventDefault();
  emit('play-episode', props.activeEpIdx);
}

watch(
  () => [props.movie.movie_id, props.posterBump[props.movie.movie_id]] as const,
  ([mid]) => {
    void loadFanarts(mid);
  },
  { immediate: true },
);

watch(() => [fanartAutoPlay.value, fanartHovered.value, fanartList.value.length], syncFanartTimer);
onBeforeUnmount(stopFanartTimer);
</script>

<template>
  <section
    class="mdp-hero"
    @mouseenter="fanartHovered = true"
    @mouseleave="fanartHovered = false"
  >
    <img :key="currentFanartUrl" :src="currentFanartUrl" class="mdp-hero-bg" :alt="movie.title" />
    <div class="mdp-hero-vignette"></div>

    <div class="mdp-hero-topbar">
      <button class="mdp-back-pill" title="返回影视墙 (Esc)" @click="emit('back')">
        <span class="mdp-back-arrow">←</span>
        <span>返回影视库</span>
      </button>

      <div v-if="fanartList.length > 1" class="mdp-fanart-controls" @click.stop>
        <button class="mdp-fanart-btn" title="上一张横版海报" @click="stepFanart(-1)">‹</button>
        <div class="mdp-fanart-dots">
          <button
            v-for="(item, idx) in fanartList"
            :key="item.url"
            class="mdp-fanart-dot"
            :class="{ active: idx === fanartIdx }"
            :title="item.name"
            @click="fanartIdx = idx; syncFanartTimer()"
          ></button>
        </div>
        <span class="mdp-fanart-counter">{{ fanartIdx + 1 }} / {{ fanartList.length }}</span>
        <button class="mdp-fanart-btn" title="下一张横版海报" @click="stepFanart(1)">›</button>
        <button
          class="mdp-fanart-btn"
          :title="fanartAutoPlay ? '暂停横版海报轮播' : '开启横版海报轮播'"
          @click="fanartAutoPlay = !fanartAutoPlay"
        >
          {{ fanartAutoPlay ? '⏸' : '▶' }}
        </button>
      </div>
    </div>

    <div class="mdp-hero-bottom">
      <div class="mdp-container mdp-hero-title-wrap">
        <a
          v-if="!isOnline"
          :href="moviePlayHref(movie.movie_id, activeEpIdx)"
          class="mdp-poster-side"
          title="点击直接播放（中键/右键可新标签页播放）"
          @click="onPosterPlayClick"
        >
          <img :src="withPosterBust(movie.poster_url, movie.movie_id, posterBump)" :alt="movie.title" />
        </a>
        <div v-else class="mdp-poster-side">
          <img v-if="movie.poster_url" :src="movie.poster_url" :alt="movie.title" />
        </div>
        <div class="mdp-title-block">
          <div class="mdp-title-eyebrow">
            <span class="mdp-cat-pill">{{ categoryLabel(movie.category) }}</span>
            <span v-if="isOnline" class="mdp-soft-pill mdp-online-pill">🌐 在线片源</span>
            <span v-else-if="!movie.has_nfo" class="mdp-warn-pill">⏳ 待刮削</span>
            <span v-if="seasonsCount > 1" class="mdp-soft-pill">共 {{ seasonsCount }} 季</span>
            <span v-if="movie.episode_count > 1" class="mdp-soft-pill">共 {{ movie.episode_count }} 集</span>
          </div>
          <h1 class="mdp-title">{{ movie.title }}</h1>
          <div v-if="movie.original_title && movie.original_title !== movie.title" class="mdp-original-title">
            {{ movie.original_title }}
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.mdp-container { max-width: 1420px; margin: 0 auto; padding: 0 28px; }
.mdp-hero { position: relative; width: 100%; height: clamp(360px, 52vh, 540px); overflow: hidden; background: var(--bg-sunken); }
.mdp-hero-bg { width: 100%; height: 100%; object-fit: cover; object-position: center 22%; display: block; transition: opacity 0.35s ease; }
.mdp-hero-vignette {
  position: absolute; inset: 0; pointer-events: none;
  background:
    linear-gradient(180deg, rgba(16, 18, 20, 0.48) 0%, rgba(16, 18, 20, 0.08) 38%, rgba(16, 18, 20, 0.72) 82%, var(--bg-app) 100%),
    linear-gradient(90deg, rgba(16, 18, 20, 0.68) 0%, rgba(16, 18, 20, 0.14) 52%, transparent 100%);
}
.mdp-hero-topbar { position: absolute; top: 18px; left: 24px; right: 24px; z-index: 5; display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.mdp-back-pill {
  display: inline-flex; align-items: center; gap: 8px; padding: 7px 14px; border-radius: 999px;
  background: rgba(15, 23, 42, 0.68); border: 1px solid rgba(255, 255, 255, 0.2);
  color: #fff; font-size: 13px; font-weight: 600; backdrop-filter: blur(10px);
}
.mdp-back-pill:hover { background: rgba(30, 41, 59, 0.9); border-color: var(--brand); }
.mdp-fanart-controls {
  display: inline-flex; align-items: center; gap: 8px; padding: 5px 12px; border-radius: 999px;
  background: rgba(9, 13, 20, 0.68); border: 1px solid rgba(255, 255, 255, 0.16); backdrop-filter: blur(8px);
}
.mdp-fanart-btn { width: 24px; height: 24px; padding: 0; border-radius: 999px; border: none; background: transparent; color: #fff; font-size: 15px; display: inline-flex; align-items: center; justify-content: center; }
.mdp-fanart-btn:hover { background: var(--brand-surface); }
.mdp-fanart-dots { display: inline-flex; align-items: center; gap: 5px; }
.mdp-fanart-dot { width: 7px; height: 7px; padding: 0; border-radius: 999px; border: none; background: rgba(255, 255, 255, 0.35); }
.mdp-fanart-dot.active { width: 18px; background: var(--brand); }
.mdp-fanart-counter { font-size: 11px; color: rgba(255, 255, 255, 0.85); }
.mdp-hero-bottom { position: absolute; left: 0; right: 0; bottom: 22px; z-index: 4; }
.mdp-hero-title-wrap { display: flex; align-items: flex-end; gap: 20px; }
.mdp-poster-side {
  width: 108px; aspect-ratio: 2 / 3; border-radius: 10px; overflow: hidden; display: block;
  border: 1px solid rgba(255, 255, 255, 0.18); box-shadow: 0 14px 36px rgba(0, 0, 0, 0.65);
  flex-shrink: 0; background: var(--bg-sunken);
}
.mdp-poster-side img { width: 100%; height: 100%; object-fit: cover; display: block; }
.mdp-title-block { display: flex; flex-direction: column; gap: 6px; min-width: 0; }
.mdp-title-eyebrow { display: flex; gap: 8px; flex-wrap: wrap; }
.mdp-cat-pill, .mdp-warn-pill, .mdp-soft-pill {
  font-size: 11px; padding: 2px 9px; border-radius: 999px;
  background: rgba(15, 23, 42, 0.76); border: 1px solid rgba(148, 163, 184, 0.25); color: rgba(255, 255, 255, 0.9);
}
.mdp-online-pill { border-color: var(--brand); color: var(--brand); }
.mdp-warn-pill { background: var(--warning); border-color: var(--warning); color: var(--fg-inverse); font-weight: 600; }
.mdp-title { margin: 0; font-size: clamp(24px, 3vw, 38px); line-height: 1.15; color: #fff; text-shadow: 0 2px 16px rgba(0, 0, 0, 0.75); }
.mdp-original-title { font-size: 14px; color: rgba(255, 255, 255, 0.78); }
@media (max-width: 760px) {
  .mdp-container { padding: 0 14px; }
  .mdp-hero { height: auto; min-height: 290px; }
  .mdp-poster-side { width: 74px; }
}
</style>

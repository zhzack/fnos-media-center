<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { movieApi } from '../../api/movieApi';
import type { ActorProfile, MovieItem } from '../../types';
import { categoryLabel, withPosterBust } from './movieUtils';

const props = defineProps<{
  actorName: string;
  posterBump: Record<number, number>;
}>();

const emit = defineEmits<{
  (e: 'back'): void;
  (e: 'open-movie', movie: MovieItem): void;
  (e: 'play-group', movies: MovieItem[]): void;
}>();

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

function setViewMode(mode: 'grid' | 'list') {
  viewMode.value = mode;
  try {
    localStorage.setItem('spatial_album_actor_view', mode);
  } catch {}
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
          <div
            v-for="m in profile.acted_movies"
            :key="`acted-list-${m.movie_id}`"
            class="map-list-row"
            @click="emit('open-movie', m)"
          >
            <img :src="withPosterBust(m.poster_url, m.movie_id, posterBump)" class="map-list-thumb" loading="lazy" />
            <div class="map-list-body">
              <div class="map-list-title">
                <strong>{{ m.title }}</strong>
                <span v-if="m.original_title && m.original_title !== m.title" class="map-list-orig">{{ m.original_title }}</span>
              </div>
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
            <button class="primary btn-sm map-list-play" @click.stop="emit('open-movie', m)">查看 / 播放</button>
          </div>
        </div>

        <div v-else class="map-poster-grid">
          <div
            v-for="m in profile.acted_movies"
            :key="`acted-${m.movie_id}`"
            class="map-poster-card"
            @click="emit('open-movie', m)"
          >
            <div class="map-poster-wrap">
              <img :src="withPosterBust(m.poster_url, m.movie_id, posterBump)" loading="lazy" />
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
            <div class="map-poster-meta">
              <div class="map-poster-title" :title="m.title">{{ m.title }}</div>
              <div class="map-poster-sub">
                <span>{{ m.year || categoryLabel(m.category) }}</span>
              </div>
            </div>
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
          <div
            v-for="m in profile.directed_movies"
            :key="`dir-list-${m.movie_id}`"
            class="map-list-row"
            @click="emit('open-movie', m)"
          >
            <img :src="withPosterBust(m.poster_url, m.movie_id, posterBump)" class="map-list-thumb" loading="lazy" />
            <div class="map-list-body">
              <div class="map-list-title">
                <strong>{{ m.title }}</strong>
                <span v-if="m.original_title && m.original_title !== m.title" class="map-list-orig">{{ m.original_title }}</span>
              </div>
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
            <button class="primary btn-sm map-list-play" @click.stop="emit('open-movie', m)">查看 / 播放</button>
          </div>
        </div>

        <div v-else class="map-poster-grid">
          <div
            v-for="m in profile.directed_movies"
            :key="`dir-${m.movie_id}`"
            class="map-poster-card"
            @click="emit('open-movie', m)"
          >
            <div class="map-poster-wrap">
              <img :src="withPosterBust(m.poster_url, m.movie_id, posterBump)" loading="lazy" />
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
            <div class="map-poster-meta">
              <div class="map-poster-title" :title="m.title">{{ m.title }}</div>
              <div class="map-poster-sub">
                <span>{{ m.year || categoryLabel(m.category) }}</span>
              </div>
            </div>
          </div>
        </div>
      </section>
    </template>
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
  background: rgba(15, 23, 42, 0.78);
  border: 1px solid rgba(148, 163, 184, 0.24);
  color: #fff;
  font-size: 13px;
}

.map-back-btn:hover {
  border-color: var(--accent);
}

.map-loading {
  padding: 40px 0;
  text-align: center;
  color: var(--muted);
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
  border-radius: 12px;
  overflow: hidden;
  border: 1px solid rgba(255, 255, 255, 0.14);
  background: #101724;
  display: flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  box-shadow: 0 12px 30px rgba(0, 0, 0, 0.45);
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
  color: rgba(255, 255, 255, 0.9);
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
  color: #fff;
}

.map-orig {
  font-size: 13px;
  color: #94a3b8;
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
  background: rgba(30, 41, 59, 0.8);
  border: 1px solid rgba(148, 163, 184, 0.22);
  color: #cbd5e1;
}

.map-stat-pill.gold {
  color: #fbbf24;
  border-color: rgba(251, 191, 36, 0.35);
}

.map-bio-wrap {
  position: relative;
  max-width: 960px;
}

.map-bio {
  margin: 0;
  font-size: 13px;
  line-height: 1.7;
  color: rgba(226, 232, 240, 0.86);
}

.map-bio.collapsed {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.map-bio.muted {
  color: var(--muted);
}

.map-bio-toggle {
  border: none;
  background: transparent;
  padding: 2px 0;
  color: #38bdf8;
  font-size: 12px;
}

.map-actions {
  display: flex;
  gap: 10px;
  align-items: center;
  flex-wrap: wrap;
  padding-top: 4px;
}

.map-view-switch {
  display: inline-flex;
  gap: 4px;
  padding: 2px;
  border-radius: 8px;
  background: rgba(15, 23, 42, 0.72);
  border: 1px solid rgba(148, 163, 184, 0.2);
}

.map-section {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.map-sec-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.map-sec-head h2 {
  margin: 0;
  font-size: 16px;
  color: #fff;
}

.map-sec-count {
  font-size: 12px;
  color: var(--muted);
}

/* 海报网格样式（独立作用域确保水平网格排列与固定比例封面） */
.map-poster-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(168px, 1fr));
  gap: 14px;
}

.map-poster-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
  cursor: pointer;
  transition: border-color 0.15s ease, transform 0.15s ease;
}

.map-poster-card:hover {
  border-color: var(--accent);
  transform: translateY(-2px);
}

.map-poster-wrap {
  position: relative;
  width: 100%;
  aspect-ratio: 2 / 3;
  background: #0d131f;
  overflow: hidden;
}

.map-poster-wrap img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.map-poster-meta {
  padding: 8px 10px 9px;
}

.map-poster-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--ui-text-strong);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.map-poster-sub {
  margin-top: 2px;
  font-size: 11px;
  color: var(--muted);
}

/* 列表模式样式 */
.map-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.map-list-row {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 10px 14px;
  border-radius: 12px;
  background: rgba(15, 23, 42, 0.78);
  border: 1px solid rgba(148, 163, 184, 0.16);
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease;
}

.map-list-row:hover {
  border-color: var(--accent);
  background: rgba(30, 41, 59, 0.85);
}

.map-list-thumb {
  width: 64px;
  aspect-ratio: 2 / 3;
  border-radius: 7px;
  object-fit: cover;
  flex-shrink: 0;
  background: #0d131f;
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
  color: #fff;
}

.map-list-orig {
  font-size: 12px;
  color: var(--muted);
}

.map-list-meta {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
  font-size: 12px;
  color: #94a3b8;
}

.map-list-meta .gold { color: #fbbf24; font-weight: 600; }
.map-list-meta .sky { color: #38bdf8; font-weight: 600; }
.map-list-meta .red { color: #f87171; }
.map-list-meta .green { color: #34d399; }

.map-list-tag {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 999px;
  background: rgba(30, 41, 59, 0.9);
  border: 1px solid rgba(148, 163, 184, 0.2);
}

.map-list-plot {
  margin: 0;
  font-size: 12px;
  color: rgba(203, 213, 225, 0.72);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.map-list-play {
  flex-shrink: 0;
}

@media (max-width: 680px) {
  .map-poster-grid {
    grid-template-columns: repeat(auto-fill, minmax(136px, 1fr));
  }

  .map-list-play {
    display: none;
  }
}
</style>

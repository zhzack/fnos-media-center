<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { movieApi } from '../../api/movieApi';
import { useToast } from '../../composables/useToast';
import { formatDuration } from '../../composables/useFormat';
import type { MovieItem, MovieMediaInfo } from '../../types';
import { categoryLabel, isPlainLeftClick, movieDetailHref, moviePlayHref, withPosterBust } from './movieUtils';
import MovieDetailHero from './MovieDetailHero.vue';
import MovieDetailEpisodes from './MovieDetailEpisodes.vue';
import MovieDetailFileInfo from './MovieDetailFileInfo.vue';
import OnlineSourceStrip from './OnlineSourceStrip.vue';
import { prewarmHls } from '../../domains/cinema/composables/useHlsPrewarm';

const props = defineProps<{
  movie: MovieItem;
  activeEpIdx: number;
  autoPlayNext: boolean;
  posterBump: Record<number, number>;
  scrapingId: number | null;
  organizingId: number | null;
  activeActor: string;
  actorMovies: MovieItem[];
  actorMoviesLoading: boolean;
  hideJav?: boolean;
  inlinePlaying?: boolean;
}>();

const emit = defineEmits<{
  (e: 'back'): void;
  (e: 'play-episode', idx: number): void;
  (e: 'play-whole-movie', movie: MovieItem): void;
  (e: 'add-to-queue', movie: MovieItem, epIdx: number): void;
  (e: 'auto-scrape', movie: MovieItem): void;
  (e: 'manual-match', movie: MovieItem): void;
  (e: 'replace-movie', movie: MovieItem): void;
  (e: 'organize-jav', movie: MovieItem): void;
  (e: 'set-category', movie: MovieItem, category: string): void;
  (e: 'set-marks', movie: MovieItem, payload: { liked?: boolean; watched?: boolean; user_rating?: number }): void;
  (e: 'clear-scrape', movie: MovieItem): void;
  (e: 'clean-filenames', movie: MovieItem): void;
  (e: 'delete-movie', movie: MovieItem, deleteFiles: boolean): void;
  (e: 'show-actor', actor: string): void;
  (e: 'clear-actor'): void;
  (e: 'open-actor-movie', movie: MovieItem): void;
  (e: 'play-actor-movie', movie: MovieItem, list: MovieItem[]): void;
  (e: 'remove-episode', movie: MovieItem, epPath: string, epIdx: number, deleteFile: boolean): void;
  (e: 'open-merge', movie: MovieItem): void;
  (e: 'unmerge-movie', movie: MovieItem): void;
  (e: 'update:autoPlayNext', val: boolean): void;
  (e: 'switch-local', localMovie: MovieItem): void;
}>();

const { showToast } = useToast();
const isOnline = computed(() => props.movie.source_mode === 'online' || props.movie.movie_id <= 0);
const mediaInfo = ref<MovieMediaInfo | null>(null);
const moreMenuOpen = ref(false);
const ratingOpen = ref(false);
const extMenuOpen = ref(false);

const isWatched = computed(() => Boolean(props.movie.watched || props.movie.watch?.completed));
const ratingScores = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10];

const activeEpLabel = computed(() => {
  const v = props.movie.videos?.[props.activeEpIdx];
  if (v && typeof v.episode === 'number' && v.episode > 0) return `第 ${v.episode} 集`;
  if ((props.movie.videos?.length || 0) > 1) return `第 ${props.activeEpIdx + 1} 集`;
  return '';
});

const playCtaLabel = computed(() => {
  const pos = props.movie.watch?.position_sec || 0;
  const done = Boolean(props.movie.watch?.completed);
  if (pos > 5 && !done) {
    return activeEpLabel.value ? `继续 ${activeEpLabel.value} · ${formatDuration(pos)}` : `继续播放 · ${formatDuration(pos)}`;
  }
  return activeEpLabel.value || '立即播放';
});

const formattedRuntime = computed(() => {
  const mins = props.movie.runtime_min || (mediaInfo.value?.duration_sec ? Math.round(mediaInfo.value.duration_sec / 60) : 0);
  if (!mins) return '';
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return h > 0 ? `${h} 小时 ${m} 分钟` : `${m} 分钟`;
});

const resolutionBadge = computed(() => {
  const h = mediaInfo.value?.height || 0;
  if (h >= 2000) return '4K';
  if (h >= 1000) return '1080P';
  if (h >= 700) return '720P';
  return '';
});

const castMembers = computed(() => {
  const list: { name: string; role: string; isDirector?: boolean; initials: string; hue: number }[] = [];
  const makeInitials = (name: string) => {
    const clean = name.trim();
    if (!clean) return '?';
    if (/[\u4e00-\u9fff]/.test(clean)) return clean.slice(0, 2);
    const parts = clean.split(/\s+/);
    return parts.length >= 2 ? (parts[0][0] + parts[1][0]).toUpperCase() : clean.slice(0, 2).toUpperCase();
  };
  const makeHue = (name: string) => {
    let hash = 0;
    for (let i = 0; i < name.length; i += 1) hash = (hash * 31 + name.charCodeAt(i)) % 360;
    return hash;
  };
  if (props.movie.director) {
    for (const d of props.movie.director.split(/[,/]/).map((s) => s.trim()).filter(Boolean)) {
      list.push({ name: d, role: '导演', isDirector: true, initials: makeInitials(d), hue: makeHue(d) });
    }
  }
  for (const a of props.movie.actors || []) {
    if (!a.trim()) continue;
    list.push({ name: a, role: '演员', isDirector: false, initials: makeInitials(a), hue: makeHue(a) });
  }
  return list;
});

function openExternalFromDetail(kind: 'potplayer' | 'iina' | 'mpv' | 'infuse' | 'm3u') {
  extMenuOpen.value = false;
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  const url = `${origin}/api/v1/movies/${props.movie.movie_id}/stream?index=${props.activeEpIdx}`;
  if (kind === 'm3u') {
    window.open(`/api/v1/movies/${props.movie.movie_id}/playlist.m3u?index=${props.activeEpIdx}`, '_blank');
    return;
  }
  const map: Record<string, string> = {
    potplayer: `potplayer://${url}`,
    iina: `iina://weblink?url=${encodeURIComponent(url)}`,
    mpv: `mpv://${url}`,
    infuse: `infuse://x-callback-url/play?url=${encodeURIComponent(url)}`,
  };
  window.location.href = map[kind];
  showToast(`正在唤起 ${kind.toUpperCase()}...`, 'info', 2500);
}

async function loadMediaInfo(m: MovieItem, epIdx: number) {
  mediaInfo.value = null;
  moreMenuOpen.value = false;
  if (m.source_mode === 'online' || m.movie_id <= 0 || !(m.videos || []).length) return;
  try {
    const res = await movieApi.getMovieMediaInfo(m.movie_id, epIdx);
    if (props.movie.movie_id !== m.movie_id) return;
    mediaInfo.value = res?.mediainfo || null;
    void prewarmHls(m.movie_id, epIdx, mediaInfo.value);
  } catch {
    /* ignore mediainfo lookup failures */
  }
}

watch(
  () => [props.movie.movie_id, props.activeEpIdx, props.posterBump[props.movie.movie_id]],
  () => {
    void loadMediaInfo(props.movie, props.activeEpIdx);
  },
  { immediate: true },
);

function onActorCardPlay(ev: MouseEvent, am: MovieItem) {
  if (!isPlainLeftClick(ev)) return;
  ev.preventDefault();
  emit('play-actor-movie', am, props.actorMovies);
}
function onActorCardDetail(ev: MouseEvent, am: MovieItem) {
  if (!isPlainLeftClick(ev)) return;
  ev.preventDefault();
  emit('open-actor-movie', am);
}
</script>

<template>
  <div class="mdp-shell" :class="{ 'inline-playing': inlinePlaying }" @click="moreMenuOpen = false; ratingOpen = false; extMenuOpen = false">
    <MovieDetailHero
      v-if="!inlinePlaying"
      :movie="movie"
      :active-ep-idx="activeEpIdx"
      :poster-bump="posterBump"
      :is-online="isOnline"
      @back="emit('back')"
      @play-episode="emit('play-episode', $event)"
    />

    <div class="mdp-container mdp-content">
      <div v-if="inlinePlaying" class="mdp-inline-head">
        <h2>{{ movie.title }}</h2>
        <span v-if="movie.original_title && movie.original_title !== movie.title" class="mdp-inline-orig">{{ movie.original_title }}</span>
      </div>

      <div class="mdp-action-bar">
        <div class="mdp-action-left">
          <button v-if="!inlinePlaying" class="mdp-play-cta" :disabled="isOnline && !movie.videos.length" @click="emit('play-episode', activeEpIdx)">
            <span class="cta-icon">▶</span>
            <span>{{ isOnline ? (movie.videos.length ? `在线播放 · ${playCtaLabel}` : '⏳ 正在寻源...') : playCtaLabel }}</span>
          </button>

          <template v-if="!isOnline">
            <button class="mdp-circle-btn" :class="{ liked: movie.liked }" :title="movie.liked ? '取消喜欢' : '标记喜欢 / 收藏'" @click="emit('set-marks', movie, { liked: !movie.liked })">{{ movie.liked ? '❤️' : '🤍' }}</button>
            <button class="mdp-circle-btn" :class="{ watched: isWatched }" :title="isWatched ? '已观看（点击取消）' : '标记为已观看'" @click="emit('set-marks', movie, { watched: !isWatched })">{{ isWatched ? '✅' : '👁️' }}</button>

            <div class="mdp-more-wrap" @click.stop>
              <button
                class="mdp-pill-btn"
                :class="{ scored: (movie.user_rating || 0) > 0 }"
                title="点击为本片个人打分（1-10分）"
                @click="ratingOpen = !ratingOpen; moreMenuOpen = false"
              >
                {{ (movie.user_rating || 0) > 0 ? `⭐ 我的 ${movie.user_rating} 分` : '☆ 个人评分' }}
              </button>
              <div v-if="ratingOpen" class="mdp-rating-popover">
                <div class="mdp-menu-title">给「{{ movie.title }}」打分（1 - 10）</div>
                <div class="mdp-score-grid">
                  <button
                    v-for="s in ratingScores"
                    :key="s"
                    class="mdp-score-btn"
                    :class="{ active: movie.user_rating === s }"
                    @click="emit('set-marks', movie, { user_rating: s }); ratingOpen = false"
                  >
                    {{ s }}
                  </button>
                </div>
                <button v-if="(movie.user_rating || 0) > 0" class="mdp-menu-item" @click="emit('set-marks', movie, { user_rating: 0 }); ratingOpen = false">
                  清除个人评分
                </button>
              </div>
            </div>

            <button class="mdp-circle-btn" title="把所有分集加入待播清单并连播" @click="emit('play-whole-movie', movie)">⏯</button>
            <button class="mdp-circle-btn" title="加入待播清单" @click="emit('add-to-queue', movie, activeEpIdx)">➕</button>

            <div class="mdp-more-wrap" @click.stop>
              <button class="mdp-pill-btn" title="用本地 PotPlayer / IINA / MPV / Infuse 或 .m3u 播放" @click="extMenuOpen = !extMenuOpen; moreMenuOpen = false; ratingOpen = false">
                📺 外部播放
              </button>
              <div v-if="extMenuOpen" class="mdp-more-menu">
                <div class="mdp-menu-title">外部硬解播放器</div>
                <button class="mdp-menu-item" @click="openExternalFromDetail('potplayer')">🎬 PotPlayer (Win)</button>
                <button class="mdp-menu-item" @click="openExternalFromDetail('iina')">🍏 IINA (macOS)</button>
                <button class="mdp-menu-item" @click="openExternalFromDetail('mpv')">⚡ MPV</button>
                <button class="mdp-menu-item" @click="openExternalFromDetail('infuse')">📱 Infuse</button>
                <div class="mdp-menu-divider"></div>
                <button class="mdp-menu-item" @click="openExternalFromDetail('m3u')">📥 下载 .m3u 全季列表</button>
              </div>
            </div>

            <div class="mdp-more-wrap" @click.stop>
              <button
                class="mdp-pill-btn"
                :class="{ scored: moreMenuOpen || scrapingId === movie.movie_id || organizingId === movie.movie_id }"
                title="刮削、匹配、换源、分类与文件管理"
                @click="moreMenuOpen = !moreMenuOpen; ratingOpen = false; extMenuOpen = false"
              >
                {{ scrapingId === movie.movie_id ? '⏳ 刮削中' : organizingId === movie.movie_id ? '⏳ 整理中' : '⚙ 影片管理 ▾' }}
              </button>
              <div v-if="moreMenuOpen" class="mdp-more-menu">
                <div class="mdp-menu-title">元数据与片源</div>
                <button class="mdp-menu-item" :disabled="scrapingId === movie.movie_id" @click="moreMenuOpen = false; emit('auto-scrape', movie)">{{ movie.has_nfo ? '✨ 重新自动刮削' : '✨ 联网自动刮削' }}</button>
                <button class="mdp-menu-item" @click="moreMenuOpen = false; emit('manual-match', movie)">🔍 手动搜索匹配</button>
                <button class="mdp-menu-item" @click="moreMenuOpen = false; emit('replace-movie', movie)">🔄 换源洗版（自动备份旧片）</button>
                <button v-if="!hideJav && movie.category === 'jav'" class="mdp-menu-item" :disabled="organizingId === movie.movie_id" @click="moreMenuOpen = false; emit('organize-jav', movie)">📦 JAV 规范整理</button>
                <div class="mdp-menu-divider"></div>
                <div class="mdp-menu-title">所属分类</div>
                <select :value="movie.category || 'movie'" @change="emit('set-category', movie, ($event.target as HTMLSelectElement).value); moreMenuOpen = false">
                  <option value="movie">🎥 电影</option>
                  <option value="series">📺 剧集</option>
                  <option value="anime">🌸 动漫</option>
                  <option v-if="!hideJav" value="jav">🔞 JAV</option>
                </select>
                <div class="mdp-menu-divider"></div>
                <button class="mdp-menu-item" title="把同部剧的其他并列文件夹（如 S02 / 第2季）合并为同一部多季剧集" @click="moreMenuOpen = false; emit('open-merge', movie)">🔗 合并同剧其他目录</button>
                <button v-if="(movie.merged_count || 0) > 0" class="mdp-menu-item" title="撤销跨目录合并并恢复独立卡片" @click="moreMenuOpen = false; emit('unmerge-movie', movie)">↩️ 解除跨目录合并 ({{ movie.merged_count }})</button>
                <button class="mdp-menu-item" title="移除视频文件名中的网站广告前缀（如 4k688.com@）" @click="moreMenuOpen = false; emit('clean-filenames', movie)">✂️ 规范清理视频文件名</button>
                <button class="mdp-menu-item" title="删除错配的 NFO/海报并恢复视频原始文件名" @click="moreMenuOpen = false; emit('clear-scrape', movie)">🩹 清理刮削信息，还原原始名</button>
                <button class="mdp-menu-item" @click="moreMenuOpen = false; emit('delete-movie', movie, false)">🧹 仅移出影视墙（保留文件）</button>
                <button class="mdp-menu-item danger" @click="moreMenuOpen = false; emit('delete-movie', movie, true)">🗑️ 彻底删除硬盘文件</button>
              </div>
            </div>
          </template>
        </div>

        <div class="mdp-meta-right">
          <span v-if="movie.rating > 0" class="mdp-rating-badge">{{ movie.rating }} 分</span>
          <span v-if="movie.year" class="mdp-meta-text">{{ movie.year }}</span>
          <span v-if="formattedRuntime" class="mdp-meta-text">{{ formattedRuntime }}</span>
          <span v-if="movie.country" class="mdp-meta-text">{{ movie.country }}</span>
          <span v-for="g in movie.genres.slice(0, 4)" :key="g" class="mdp-genre-text">{{ g }}</span>
          <span v-if="resolutionBadge || movie.resolution_tier" class="mdp-tech-badge">{{ resolutionBadge || movie.resolution_tier }}</span>
          <span v-if="mediaInfo?.video?.codec" class="mdp-tech-badge">{{ mediaInfo.video.codec }}</span>
          <span v-if="mediaInfo?.video?.dynamic_range || movie.dynamic_range" class="mdp-tech-badge">{{ mediaInfo?.video?.dynamic_range || movie.dynamic_range }}</span>
          <span v-if="movie.audio_spec" class="mdp-tech-badge">{{ movie.audio_spec }}</span>
          <span v-if="mediaInfo?.container" class="mdp-tech-badge">{{ mediaInfo.container }}</span>
        </div>
      </div>

      <p v-if="movie.plot" class="mdp-plot">{{ movie.plot }}</p>

      <section v-if="castMembers.length" class="mdp-section">
        <div class="mdp-section-head">
          <h2>演职人员</h2>
          <span v-if="activeActor" class="mdp-hint">正在查看「{{ activeActor }}」的相关作品</span>
        </div>
        <div class="mdp-cast-strip">
          <button
            v-for="person in castMembers"
            :key="`${person.role}:${person.name}`"
            class="mdp-cast-card"
            :class="{ active: activeActor === person.name }"
            :title="`打开 ${person.name} 的演员主页与作品分组`"
            @click="emit('show-actor', person.name)"
          >
            <div class="mdp-cast-avatar" :style="{ background: `linear-gradient(135deg, hsl(${person.hue} 55% 32%), hsl(${(person.hue + 40) % 360} 62% 18%))` }">
              <span>{{ person.initials }}</span>
            </div>
            <div class="mdp-cast-name">{{ person.name }}</div>
            <div class="mdp-cast-role" :class="{ director: person.isDirector }">{{ person.role }}</div>
          </button>
        </div>

        <div v-if="activeActor" class="mdp-actor-works">
          <div class="mdp-actor-works-head">
            <strong>🎬 {{ activeActor }} 的相关作品（{{ actorMovies.length }}）</strong>
            <button class="btn-sm" @click="emit('clear-actor')">收起</button>
          </div>
          <div v-if="actorMoviesLoading" class="mdp-actor-empty">加载中...</div>
          <div v-else-if="!actorMovies.length" class="mdp-actor-empty">暂无相关作品</div>
          <div v-else class="mdp-actor-grid">
            <div v-for="am in actorMovies" :key="am.movie_id" class="mdp-actor-card" :title="am.title">
              <a :href="moviePlayHref(am.movie_id)" title="点击直接播放（右键可新标签页播放）" @click="onActorCardPlay($event, am)">
                <img :src="withPosterBust(am.poster_url, am.movie_id, posterBump)" loading="lazy" />
              </a>
              <a :href="movieDetailHref(am.movie_id)" class="mdp-actor-card-title" @click="onActorCardDetail($event, am)">{{ am.title }}</a>
              <div class="mdp-actor-card-sub">{{ am.year || '未知年份' }} · {{ categoryLabel(am.category) }}</div>
            </div>
          </div>
        </div>
      </section>

      <OnlineSourceStrip v-if="isOnline" :movie="movie" @switch-local="emit('switch-local', $event)" />

      <MovieDetailEpisodes
        :movie="movie"
        :active-ep-idx="activeEpIdx"
        :auto-play-next="autoPlayNext"
        :poster-bump="posterBump"
        :is-online="isOnline"
        @play-episode="emit('play-episode', $event)"
        @add-to-queue="(m, i) => emit('add-to-queue', m, i)"
        @clean-filenames="emit('clean-filenames', $event)"
        @remove-episode="(m, p, i, d) => emit('remove-episode', m, p, i, d)"
        @update:auto-play-next="emit('update:autoPlayNext', $event)"
      />

      <MovieDetailFileInfo
        v-if="!isOnline"
        :movie="movie"
        :active-ep-idx="activeEpIdx"
        :media-info="mediaInfo"
        @delete-movie="(m, d) => emit('delete-movie', m, d)"
      />
    </div>
  </div>
</template>

<style scoped>
.mdp-shell { margin: -14px -18px 0; min-height: calc(100vh - 60px); background: var(--bg-app); color: var(--fg-default); padding-bottom: 64px; }
.mdp-shell.inline-playing { margin: 0 -18px 0; min-height: auto; border-top: 1px solid var(--border-subtle); }
.mdp-container { max-width: 1420px; margin: 0 auto; padding: 0 28px; }
.mdp-content { padding-top: 18px; display: flex; flex-direction: column; gap: 24px; }
.mdp-inline-head { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.mdp-inline-head h2 { margin: 0; font-size: 20px; color: var(--fg-default); }
.mdp-inline-orig { font-size: 13px; color: var(--fg-muted); }
.mdp-action-bar { display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap; }
.mdp-action-left { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.mdp-play-cta {
  display: inline-flex; align-items: center; gap: 8px; padding: 10px 26px; border-radius: 999px; border: none;
  background: var(--brand); color: var(--fg-inverse); font-size: 15px; font-weight: 700; box-shadow: var(--shadow-2);
  transition: background var(--dur-fast) var(--ease), transform var(--dur-fast) var(--ease);
}
.mdp-play-cta:hover { background: var(--brand-hover); transform: translateY(-1px); }
.mdp-circle-btn {
  width: 38px; height: 38px; padding: 0; border-radius: 999px; background: var(--bg-surface);
  border: 1px solid var(--border-default); color: var(--fg-default); display: inline-flex; align-items: center; justify-content: center; font-size: 14px;
}
.mdp-circle-btn:hover, .mdp-circle-btn.active { background: var(--brand-surface); border-color: var(--brand); color: var(--brand); }
.mdp-circle-btn.liked { background: var(--danger-surface); border-color: var(--danger); }
.mdp-circle-btn.watched { background: var(--success-surface); border-color: var(--success); }
.mdp-pill-btn { padding: 7px 14px; border-radius: 999px; background: var(--bg-surface); border: 1px solid var(--border-default); color: var(--fg-default); font-size: 12.5px; }
.mdp-pill-btn.scored { background: var(--brand-surface); border-color: var(--brand); color: var(--brand); }
.mdp-pill-btn:hover { border-color: var(--brand); color: var(--brand); }
.mdp-more-wrap { position: relative; }
.mdp-rating-popover {
  position: absolute; top: 44px; left: 0; z-index: 32; width: 240px; padding: 12px; border-radius: var(--radius-md);
  background: var(--bg-raised); border: 1px solid var(--border-default); box-shadow: var(--shadow-2); display: flex; flex-direction: column; gap: 8px;
}
.mdp-score-grid { display: grid; grid-template-columns: repeat(5, 1fr); gap: 6px; }
.mdp-score-btn { padding: 6px 0; border-radius: 8px; font-size: 12.5px; font-weight: 600; background: var(--bg-sunken); border: 1px solid var(--border-default); color: var(--fg-default); }
.mdp-score-btn:hover, .mdp-score-btn.active { background: var(--brand-surface); border-color: var(--brand); color: var(--brand); }
.mdp-more-menu {
  position: absolute; top: 44px; left: 0; z-index: 30; min-width: 220px; padding: 10px; border-radius: var(--radius-md);
  background: var(--bg-raised); border: 1px solid var(--border-default); box-shadow: var(--shadow-2); display: flex; flex-direction: column; gap: 8px;
}
.mdp-menu-title { font-size: 11px; color: var(--fg-muted); }
.mdp-menu-divider { height: 1px; background: var(--border-subtle); }
.mdp-menu-item { text-align: left; padding: 7px 10px; border-radius: 8px; border-color: transparent; background: transparent; font-size: 12.5px; color: var(--fg-default); }
.mdp-menu-item:hover { background: var(--bg-hover); }
.mdp-menu-item.danger { color: var(--danger); }
.mdp-meta-right { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; font-size: 13px; }
.mdp-rating-badge { color: var(--warning); font-weight: 700; }
.mdp-meta-text { color: var(--fg-default); }
.mdp-genre-text { color: var(--fg-muted); }
.mdp-tech-badge { padding: 2px 7px; border-radius: 5px; font-size: 11px; font-weight: 600; background: var(--bg-sunken); border: 1px solid var(--border-default); color: var(--fg-default); }
.mdp-plot { font-size: 14px; line-height: 1.75; color: var(--fg-default); max-width: 1100px; }
.mdp-section { display: flex; flex-direction: column; gap: 12px; }
.mdp-section-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.mdp-section-head h2 { font-size: 16px; font-weight: 600; color: var(--fg-default); margin: 0; }
.mdp-hint { font-size: 12px; color: var(--brand); }
.mdp-cast-strip { display: flex; gap: 14px; overflow-x: auto; padding-bottom: 6px; }
.mdp-cast-card { width: 90px; flex-shrink: 0; display: flex; flex-direction: column; align-items: center; gap: 6px; padding: 6px 4px; border: 1px solid transparent; border-radius: 12px; background: transparent; text-align: center; }
.mdp-cast-card:hover { background: var(--bg-hover); border-color: var(--border-subtle); }
.mdp-cast-card.active { background: var(--brand-surface); border-color: var(--brand); }
.mdp-cast-avatar { width: 64px; height: 64px; border-radius: 999px; display: flex; align-items: center; justify-content: center; color: #fff; font-size: 18px; font-weight: 700; border: 2px solid rgba(255, 255, 255, 0.16); }
.mdp-cast-name { width: 100%; font-size: 12px; color: var(--fg-default); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.mdp-cast-role { font-size: 11px; color: var(--fg-muted); }
.mdp-cast-role.director { color: var(--brand); }
.mdp-actor-works { padding: 14px; border-radius: var(--radius-md); background: var(--bg-surface); border: 1px solid var(--brand); display: flex; flex-direction: column; gap: 12px; }
.mdp-actor-works-head { display: flex; align-items: center; justify-content: space-between; }
.mdp-actor-empty { font-size: 13px; color: var(--fg-muted); padding: 8px 0; }
.mdp-actor-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(128px, 1fr)); gap: 12px; }
.mdp-actor-card { cursor: pointer; background: var(--bg-sunken); border: 1px solid var(--border-subtle); border-radius: var(--radius-md); overflow: hidden; transition: transform 0.14s ease, border-color 0.14s ease; }
.mdp-actor-card:hover { transform: translateY(-2px); border-color: var(--brand); }
.mdp-actor-card a { color: inherit; text-decoration: none; display: block; }
.mdp-actor-card img { width: 100%; aspect-ratio: 2 / 3; object-fit: cover; display: block; }
.mdp-actor-card-title { padding: 6px 8px 2px; font-size: 12px; font-weight: 600; color: var(--fg-default); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.mdp-actor-card-sub { padding: 0 8px 7px; font-size: 11px; color: var(--fg-muted); }
@media (max-width: 760px) { .mdp-container { padding: 0 14px; } }
</style>

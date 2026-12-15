<script setup lang="ts">
import { computed } from 'vue';
import { formatBytes } from '../../composables/useFormat';
import { useToast } from '../../composables/useToast';
import type { MovieItem, MovieMediaInfo } from '../../types';

const props = defineProps<{
  movie: MovieItem;
  activeEpIdx: number;
  mediaInfo: MovieMediaInfo | null;
}>();

const emit = defineEmits<{
  (e: 'delete-movie', movie: MovieItem, deleteFiles: boolean): void;
}>();

const { showToast } = useToast();
const activeVideoPath = computed(
  () => props.movie.videos?.[props.activeEpIdx]?.path || props.movie.folder_path,
);

async function copyPath() {
  try {
    await navigator.clipboard.writeText(activeVideoPath.value);
    showToast('已复制文件路径', 'ok', 1800);
  } catch {
    showToast('复制失败，请手动选中复制', 'warn');
  }
}
</script>

<template>
  <section class="mdp-section">
    <div class="mdp-section-head">
      <h2>文件信息</h2>
    </div>
    <div class="mdp-file-card">
      <div class="mdp-file-info-rows">
        <div class="mdp-file-line">
          <span class="mdp-file-label">文件位置：</span>
          <code class="mdp-file-path">{{ activeVideoPath }}</code>
          <button class="mdp-copy-btn" title="复制路径" @click="copyPath">📋 复制</button>
        </div>
        <div class="mdp-file-meta-grid">
          <span><strong>文件大小：</strong>{{ formatBytes(movie.file_size) }}</span>
          <span v-if="mediaInfo?.resolution"><strong>分辨率：</strong>{{ mediaInfo.resolution }}</span>
          <span v-if="mediaInfo?.video?.codec"><strong>视频编码：</strong>{{ mediaInfo.video.codec }}</span>
          <span v-if="mediaInfo?.audio?.codec"><strong>音频编码：</strong>{{ mediaInfo.audio.codec }}</span>
          <span v-if="mediaInfo?.modified_at"><strong>修改日期：</strong>{{ mediaInfo.modified_at.slice(0, 10) }}</span>
        </div>
        <div class="mdp-ext-links">
          <span class="mdp-file-label">链接：</span>
          <a
            :href="movie.imdb_id ? `https://www.imdb.com/title/${encodeURIComponent(movie.imdb_id)}/` : `https://www.imdb.com/find/?q=${encodeURIComponent(movie.original_title || movie.title)}`"
            target="_blank"
            rel="noopener noreferrer"
            class="mdp-ext-link"
          >
            IMDb{{ movie.imdb_id ? ` (${movie.imdb_id})` : ' 检索' }} ↗
          </a>
          <a
            :href="movie.tmdb_id ? `https://www.themoviedb.org/${movie.category === 'series' || movie.category === 'anime' ? 'tv' : 'movie'}/${encodeURIComponent(movie.tmdb_id)}` : `https://www.themoviedb.org/search?query=${encodeURIComponent(movie.title)}`"
            target="_blank"
            rel="noopener noreferrer"
            class="mdp-ext-link"
          >
            TMDB{{ movie.tmdb_id ? ` #${movie.tmdb_id}` : ' 检索' }} ↗
          </a>
          <a
            :href="`https://search.douban.com/movie/subject_search?search_text=${encodeURIComponent(movie.title)}`"
            target="_blank"
            rel="noopener noreferrer"
            class="mdp-ext-link"
          >
            豆瓣 ↗
          </a>
        </div>
      </div>

      <div class="mdp-file-danger">
        <button class="btn-sm" title="保留硬盘文件，重扫不再自动扫回" @click="emit('delete-movie', movie, false)">
          🧹 移出影视墙
        </button>
        <button class="danger btn-sm" @click="emit('delete-movie', movie, true)">
          🗑️ 删除硬盘文件
        </button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.mdp-section { display: flex; flex-direction: column; gap: 12px; }
.mdp-section-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.mdp-section-head h2 { margin: 0; font-size: 16px; color: var(--fg-default); }
.mdp-file-card {
  display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap;
  padding: 14px 18px; border-radius: var(--radius-md); background: var(--bg-surface);
  border: 1px solid var(--border-subtle); font-size: 12.5px; color: var(--fg-muted);
}
.mdp-file-info-rows { display: flex; flex-direction: column; gap: 8px; min-width: 0; flex: 1; }
.mdp-file-line { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mdp-file-path { color: var(--fg-default); word-break: break-all; font-size: 12px; }
.mdp-copy-btn { padding: 2px 8px; font-size: 11px; border-radius: 6px; }
.mdp-file-meta-grid { display: flex; gap: 18px; flex-wrap: wrap; }
.mdp-ext-links { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; margin-top: 4px; }
.mdp-ext-link {
  padding: 3px 9px; border-radius: 999px; border: 1px solid var(--border-default);
  background: var(--bg-sunken); color: var(--brand); font-size: 12px; text-decoration: none;
  transition: border-color 0.15s ease, color 0.15s ease, background 0.15s ease;
}
.mdp-ext-link:hover { border-color: var(--brand); background: var(--brand-surface); color: var(--brand); }
.mdp-file-danger { display: flex; gap: 8px; flex-shrink: 0; }
</style>

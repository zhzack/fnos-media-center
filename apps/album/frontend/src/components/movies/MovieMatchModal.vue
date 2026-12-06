<script setup lang="ts">
import { computed } from 'vue';
import type { MovieCandidate, MovieItem } from '../../types';

const props = defineProps<{
  visible: boolean;
  target: MovieItem | null;
  query: string;
  year: string;
  source: string;
  loading: boolean;
  applying: boolean;
  candidates: MovieCandidate[];
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'update:query', val: string): void;
  (e: 'update:year', val: string): void;
  (e: 'update:source', val: string): void;
  (e: 'search'): void;
  (e: 'apply', cand: MovieCandidate): void;
}>();

const rawSourceHint = computed(() => {
  const m = props.target;
  if (!m) return '';
  const vp = m.videos?.[0]?.name || '';
  const folderName = (m.folder_path || '').replace(/\\/g, '/').split('/').pop() || '';
  const raw = (vp && vp.replace(/\.[^.]+$/, '')) || folderName;
  return raw.replace(/^(?:www\.)?[A-Za-z0-9.-]+@/, '').trim();
});

function searchWithOriginalName() {
  if (!rawSourceHint.value) return;
  emit('update:query', rawSourceHint.value);
  emit('update:year', '');
  setTimeout(() => emit('search'), 0);
}
</script>

<template>
  <div v-if="visible && target" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box" style="max-width: 820px; width: 94vw; max-height: 88vh; display: flex; flex-direction: column; gap: 12px;">
      <div class="modal-header">
        <span>🔍 手动网络匹配 · {{ target.title }}</span>
        <button class="modal-close" @click="emit('close')">✕</button>
      </div>

      <div class="toolbar">
        <select
          :value="source"
          @change="emit('update:source', ($event.target as HTMLSelectElement).value); emit('search')"
        >
          <option value="auto">
            {{ hideJav ? '🌐 智能全源 (TMDB + Bangumi + TVMaze + 豆瓣 + iTunes)' : '🌐 智能全源 (TMDB + Bangumi + TVMaze + 豆瓣 + iTunes + JAV)' }}
          </option>
          <option value="tmdb">🎬 TMDB (电影 / 剧集)</option>
          <option value="bangumi">🌸 Bangumi 番剧计划 (动漫/特摄)</option>
          <option value="jikan">⛩️ MyAnimeList (Jikan 日英漫)</option>
          <option value="tvmaze">📺 TVMaze (欧美/国际剧集)</option>
          <option value="itunes">🍎 Apple TV / iTunes</option>
          <option value="douban">🫘 豆瓣电影</option>
          <option v-if="!hideJav" value="jav">🔞 JAV (R18.dev + DMM)</option>
        </select>
        <input
          :value="query"
          type="text"
          :placeholder="hideJav ? '输入影片名、剧集名或原名...' : '输入影片名、原名或番号...'"
          style="flex: 1; min-width: 220px;"
          @input="emit('update:query', ($event.target as HTMLInputElement).value)"
          @keyup.enter="emit('search')"
        />
        <input
          :value="year"
          type="text"
          placeholder="年份 (可选)"
          style="max-width: 96px;"
          @input="emit('update:year', ($event.target as HTMLInputElement).value)"
          @keyup.enter="emit('search')"
        />
        <button class="primary btn-sm" :disabled="loading" @click="emit('search')">
          {{ loading ? '搜索中...' : '🔎 搜索候选' }}
        </button>
      </div>

      <div style="font-size: 12px; color: var(--muted); display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;">
        <span>当前路径：{{ target.folder_path }}</span>
        <div style="display: flex; align-items: center; gap: 8px;">
          <button
            v-if="rawSourceHint && rawSourceHint !== query"
            class="btn-sm"
            title="当原有 NFO 刮削错误时，用原始目录/文件名重新搜索"
            @click="searchWithOriginalName"
          >
            📂 用原文件名重搜 ({{ rawSourceHint }})
          </button>
          <span v-if="target.has_nfo" style="color: #fbbf24;">重新应用后将自动清理旧 NFO 与旧海报</span>
        </div>
      </div>

      <div style="display: flex; flex-direction: column; gap: 10px; overflow-y: auto; max-height: 58vh; padding-right: 4px;">
        <div v-if="loading" style="text-align: center; padding: 30px; color: var(--muted);">
          ⏳ 正在向网络媒体库查询匹配结果...
        </div>
        <div v-else-if="!candidates.length" style="text-align: center; padding: 30px; color: var(--muted);">
          未找到匹配候选，请尝试删减文件名中的分辨率/字幕组标签，仅保留片名或番号重新搜索。
        </div>
        <div
          v-for="cand in candidates"
          :key="`${cand.source}-${cand.source_id}-${cand.media_type}`"
          class="row-card"
          style="align-items: flex-start; gap: 14px;"
        >
          <img
            v-if="cand.poster_url"
            :src="cand.poster_url"
            style="width: 72px; aspect-ratio: 2/3; object-fit: cover; border-radius: 6px; flex-shrink: 0; background: var(--ui-bg-deep);"
          />
          <div style="flex: 1; display: flex; flex-direction: column; gap: 4px;">
            <div style="display: flex; align-items: center; gap: 8px; flex-wrap: wrap;">
              <strong style="color: var(--ui-text-bright); font-size: 15px;">{{ cand.title }}</strong>
              <span v-if="cand.year" class="tag">{{ cand.year }}</span>
              <span class="tag art">{{ cand.source.toUpperCase() }} · {{ cand.media_type }}</span>
              <span v-if="cand.rating > 0" class="tag" style="color: var(--ui-warn);">★ {{ cand.rating }}</span>
            </div>
            <div v-if="cand.original_title && cand.original_title !== cand.title" style="font-size: 12px; color: var(--muted);">
              {{ cand.original_title }}
            </div>
            <div v-if="cand.actors && cand.actors.length" style="font-size: 12px; color: var(--ui-text-soft);">
              演员：{{ cand.actors.slice(0, 5).join(' / ') }}
            </div>
            <p v-if="cand.overview" style="margin: 2px 0 0; font-size: 12px; color: var(--ui-muted); line-height: 1.5; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden;">
              {{ cand.overview }}
            </p>
          </div>
          <button
            class="primary btn-sm"
            style="flex-shrink: 0;"
            :disabled="applying"
            @click="emit('apply', cand)"
          >
            {{ applying ? '写入中...' : '✅ 应用匹配' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

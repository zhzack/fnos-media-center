<script setup lang="ts">
import { computed } from 'vue';
import type { MovieCandidate, MovieItem, ScrapeHistoryItem } from '../../types';

const props = defineProps<{
  visible: boolean;
  target: MovieItem | null;
  query: string;
  year: string;
  source: string;
  loading: boolean;
  applying: boolean;
  hasSearched: boolean;
  fromCache?: boolean;
  viaClient?: boolean;
  clientScrapeMode?: boolean;
  candidates: MovieCandidate[];
  history?: ScrapeHistoryItem[];
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'update:query', val: string): void;
  (e: 'update:year', val: string): void;
  (e: 'update:source', val: string): void;
  (e: 'toggle-client-scrape', val: boolean): void;
  (e: 'search', refresh?: boolean): void;
  (e: 'apply', cand: MovieCandidate): void;
  (e: 'load-history', item: ScrapeHistoryItem): void;
}>();

const rawSourceHint = computed(() => {
  const m = props.target;
  if (!m) return '';
  const vp = m.videos?.[0]?.name || '';
  const folderName = (m.folder_path || '').replace(/\\/g, '/').split('/').pop() || '';
  const raw = (vp && vp.replace(/\.[^.]+$/, '')) || folderName;
  return raw.replace(/^(?:www\.)?[A-Za-z0-9.-]+@/, '').trim();
});

function fillOriginalName() {
  if (!rawSourceHint.value) return;
  emit('update:query', rawSourceHint.value);
  emit('update:year', '');
}

function fillCurrentTitle() {
  if (!props.target?.title) return;
  emit('update:query', props.target.title);
  emit('update:year', props.target.year || '');
}

function confidenceMeta(conf?: string) {
  if (conf === 'high') return { text: '高匹配', cls: 'mmm-conf-high' };
  if (conf === 'medium') return { text: '中匹配', cls: 'mmm-conf-mid' };
  if (conf === 'low') return { text: '低匹配', cls: 'mmm-conf-low' };
  return null;
}
</script>

<template>
  <div v-if="visible && target" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box mmm-box">
      <div class="modal-header">
        <span>🔍 手动网络匹配 · {{ target.title }}</span>
        <div class="mmm-header-right">
          <label
            class="chk-lbl mmm-client-chk"
            title="开启后直接通过你当前浏览器的网络/代理请求 TMDB、Bangumi、TVMaze、Jikan 并上传海报到 NAS，绕过服务器代理（豆瓣/iTunes/JAV 因浏览器跨域限制仍自动走服务端）"
          >
            <input
              :checked="Boolean(clientScrapeMode)"
              type="checkbox"
              @change="emit('toggle-client-scrape', ($event.target as HTMLInputElement).checked)"
            />
            <span>🌐 用本机浏览器网络刮削</span>
          </label>
          <button class="modal-close" @click="emit('close')">✕</button>
        </div>
      </div>

      <div class="toolbar">
        <select :value="source" @change="emit('update:source', ($event.target as HTMLSelectElement).value)">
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
          class="mmm-query-in"
          :placeholder="hideJav ? '确认或修改片名、剧集名或原名后点击搜索...' : '确认或修改片名、原名或番号后点击搜索...'"
          @input="emit('update:query', ($event.target as HTMLInputElement).value)"
          @keyup.enter="emit('search', false)"
        />
        <input
          :value="year"
          type="text"
          class="mmm-year-in"
          placeholder="年份 (可选)"
          @input="emit('update:year', ($event.target as HTMLInputElement).value)"
          @keyup.enter="emit('search', false)"
        />
        <button class="primary btn-sm" :disabled="loading || !query.trim()" @click="emit('search', false)">
          {{ loading ? '搜索中...' : '🔎 搜索候选' }}
        </button>
        <button
          v-if="hasSearched"
          class="btn-sm"
          :disabled="loading || !query.trim()"
          title="忽略数据库缓存，重新实时联网查询"
          @click="emit('search', true)"
        >
          🔄 强刷重搜
        </button>
      </div>

      <div class="mmm-meta-bar">
        <span class="mmm-path">当前路径：{{ target.folder_path }}</span>
        <div class="mmm-meta-actions">
          <button
            v-if="rawSourceHint && rawSourceHint !== query"
            class="btn-sm"
            title="把原始目录/文件名填入搜索框（不会自动发起搜索，方便你先删减杂项再搜）"
            @click="fillOriginalName"
          >
            📂 填原文件名
          </button>
          <button v-if="target.title && target.title !== query" class="btn-sm" title="填入当前片名" @click="fillCurrentTitle">
            🎬 填当前片名
          </button>
          <span v-if="viaClient" class="tag mmm-ok">🌐 本机浏览器网络直连</span>
          <span v-else-if="fromCache" class="tag mmm-brand">💾 命中数据库缓存</span>
          <span v-if="target.has_nfo" class="mmm-warn">重新应用后自动清理旧 NFO/旧海报</span>
        </div>
      </div>

      <div v-if="history && history.length" class="mmm-history-box">
        <div class="mmm-history-head">
          <span>🗂️ 搜刮历史与本地数据库缓存（点一下直接载入，无需重复联网）</span>
          <span class="mmm-muted">{{ history.length }} 条</span>
        </div>
        <div class="mmm-history-list">
          <button
            v-for="h in history.slice(0, 12)"
            :key="h.history_id"
            class="btn-sm mmm-hist-btn"
            :title="`关键词: ${h.query} · 命中 ${h.candidate_count} 项 (${h.created_at})`"
            @click="emit('load-history', h)"
          >
            <span>{{ h.action === 'apply' || h.action === 'auto_scrape' ? '✅' : '🕘' }}</span>
            <span>{{ h.matched_title || h.query }}</span>
            <span v-if="h.year" class="mmm-dim">({{ h.year }})</span>
            <span v-if="h.candidates?.length" class="mmm-dim">· {{ h.candidates.length }}</span>
          </button>
        </div>
      </div>

      <div class="mmm-results">
        <div v-if="loading" class="mmm-empty">⏳ 正在向网络媒体库查询匹配结果（结果将自动存入数据库缓存）...</div>
        <div v-else-if="!hasSearched && !candidates.length" class="mmm-empty mmm-empty-dashed">
          <div class="mmm-empty-title">✋ 已默认暂停自动搜索，请先检查上方片名、年份或数据源</div>
          <div class="mmm-empty-sub">
            确认无误后点击 <strong>「🔎 搜索候选」</strong>（按 Enter 也可搜索），或直接点击上方历史缓存记录瞬间复用。
          </div>
        </div>
        <div v-else-if="!candidates.length" class="mmm-empty">
          未找到匹配候选，请尝试删减文件名中的分辨率/字幕组标签，仅保留片名或番号重新搜索。
        </div>
        <div
          v-for="cand in candidates"
          :key="`${cand.source}-${cand.source_id}-${cand.media_type}`"
          class="row-card mmm-cand-row"
        >
          <img v-if="cand.poster_url" :src="cand.poster_url" class="mmm-cand-poster" />
          <div class="mmm-cand-body">
            <div class="mmm-cand-head">
              <strong class="mmm-cand-title">{{ cand.title }}</strong>
              <span v-if="cand.year" class="tag">{{ cand.year }}</span>
              <span class="tag art">{{ cand.source.toUpperCase() }} · {{ cand.media_type }}</span>
              <span v-if="confidenceMeta(cand.match_confidence)" :class="['tag', confidenceMeta(cand.match_confidence)!.cls]">
                {{ confidenceMeta(cand.match_confidence)!.text }}
              </span>
              <span v-if="cand.rating > 0" class="tag mmm-warn">★ {{ cand.rating }}</span>
            </div>
            <div v-if="cand.original_title && cand.original_title !== cand.title" class="mmm-cand-sub">{{ cand.original_title }}</div>
            <div v-if="cand.actors && cand.actors.length" class="mmm-cand-actors">演员：{{ cand.actors.slice(0, 5).join(' / ') }}</div>
            <p v-if="cand.overview" class="mmm-cand-plot">{{ cand.overview }}</p>
          </div>
          <button class="primary btn-sm mmm-apply-btn" :disabled="applying" @click="emit('apply', cand)">
            {{ applying ? '写入中...' : '✅ 应用匹配' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mmm-box { max-width: 860px; width: 94vw; max-height: 90vh; display: flex; flex-direction: column; gap: 12px; }
.mmm-header-right { display: flex; align-items: center; gap: 10px; }
.mmm-client-chk { font-size: 12px; color: var(--fg-muted); }
.mmm-query-in { flex: 1; min-width: 220px; }
.mmm-year-in { max-width: 96px; }
.mmm-meta-bar { font-size: 12px; color: var(--fg-muted); display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.mmm-path { word-break: break-all; }
.mmm-meta-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.mmm-ok, .mmm-conf-high { color: var(--success); }
.mmm-brand { color: var(--brand); }
.mmm-warn, .mmm-conf-mid { color: var(--warning); }
.mmm-conf-low { color: var(--danger); }
.mmm-muted { color: var(--fg-muted); }
.mmm-dim { opacity: 0.7; }
.mmm-history-box { background: var(--bg-sunken); border: 1px solid var(--border-subtle); border-radius: 10px; padding: 8px 10px; display: flex; flex-direction: column; gap: 6px; }
.mmm-history-head { font-size: 12px; color: var(--fg-default); display: flex; justify-content: space-between; align-items: center; }
.mmm-history-list { display: flex; gap: 6px; flex-wrap: wrap; max-height: 76px; overflow-y: auto; }
.mmm-hist-btn { font-size: 11.5px; padding: 3px 8px; }
.mmm-results { display: flex; flex-direction: column; gap: 10px; overflow-y: auto; max-height: 54vh; padding-right: 4px; }
.mmm-empty { text-align: center; padding: 30px; color: var(--fg-muted); }
.mmm-empty-dashed { padding: 32px 18px; border: 1px dashed var(--border-subtle); border-radius: 10px; }
.mmm-empty-title { font-size: 14px; color: var(--fg-default); margin-bottom: 6px; }
.mmm-empty-sub { font-size: 12px; line-height: 1.6; }
.mmm-cand-row { align-items: flex-start; gap: 14px; }
.mmm-cand-poster { width: 72px; aspect-ratio: 2 / 3; object-fit: cover; border-radius: 6px; flex-shrink: 0; background: var(--bg-sunken); }
.mmm-cand-body { flex: 1; display: flex; flex-direction: column; gap: 4px; }
.mmm-cand-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.mmm-cand-title { color: var(--fg-default); font-size: 15px; }
.mmm-cand-sub { font-size: 12px; color: var(--fg-muted); }
.mmm-cand-actors { font-size: 12px; color: var(--fg-default); }
.mmm-cand-plot { margin: 2px 0 0; font-size: 12px; color: var(--fg-muted); line-height: 1.5; display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
.mmm-apply-btn { flex-shrink: 0; }
</style>

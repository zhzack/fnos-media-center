<script setup lang="ts">
import type { OnlineSubtitleCandidate, SubtitleMeta } from '../../types';

defineProps<{
  meta: SubtitleMeta | null;
  autoMatching: boolean;
  searching: boolean;
  downloadingUrl: string;
  results: OnlineSubtitleCandidate[];
  error: string;
  query: string;
  markedHardsub: boolean;
  open: boolean;
}>();

const emit = defineEmits<{
  (e: 'update:query', val: string): void;
  (e: 'search', customQuery?: string): void;
  (e: 'mount', cand: OnlineSubtitleCandidate): void;
  (e: 'toggle-hardsub'): void;
}>();
</script>

<template>
  <div v-if="meta && (meta.status === 'embedded_bitmap_only' || meta.status === 'likely_hardsub' || autoMatching)" class="pss-banner">
    <span v-if="autoMatching">⏳ 正在按文件哈希与片名自动匹配在线中文字幕…</span>
    <span v-else>{{ meta.reason }}</span>
    <button
      v-if="!autoMatching && meta.status !== 'external_text' && meta.status !== 'embedded_text'"
      type="button"
      class="pss-mini-btn"
      @click="emit('toggle-hardsub')"
    >
      {{ markedHardsub ? '取消硬字幕标记' : '🈶 已有硬字幕' }}
    </button>
  </div>

  <div v-if="open" class="pss-box">
    <div class="pss-row">
      <input
        :value="query"
        type="text"
        class="pss-input"
        placeholder="留空按文件哈希+片名自动匹配，或输入关键词重搜..."
        @input="emit('update:query', ($event.target as HTMLInputElement).value)"
        @keyup.enter="emit('search')"
      />
      <button type="button" class="pss-go" :disabled="searching" @click="emit('search')">
        {{ searching ? '搜索中…' : '🔎 搜索' }}
      </button>
    </div>

    <div v-if="searching" class="pss-msg">⏳ 正在并行检索迅雷/射手精准哈希与在线字幕库…</div>
    <div v-else-if="error" class="pss-msg pss-err">⚠️ {{ error }}</div>
    <div v-else-if="results.length" class="pss-list">
      <div v-for="cand in results" :key="cand.url" class="pss-item">
        <div class="pss-item-main">
          <div class="pss-item-tags">
            <span class="pss-tag" :class="{ exact: cand.hash_match }">{{ cand.source_label }}</span>
            <span class="pss-tag">{{ cand.lang_label }}</span>
            <span class="pss-tag">{{ cand.ext.replace('.', '').toUpperCase() }}</span>
          </div>
          <div class="pss-item-name" :title="cand.name">{{ cand.name }}</div>
        </div>
        <button
          type="button"
          class="pss-mount"
          :disabled="Boolean(downloadingUrl)"
          @click="emit('mount', cand)"
        >
          {{ downloadingUrl === cand.url ? '挂载中…' : '⬇ 挂载' }}
        </button>
      </div>
    </div>
    <div v-else class="pss-msg">点击「搜索」自动按当前影片匹配在线字幕（无需手打片名）</div>
  </div>
</template>

<style scoped>
.pss-banner {
  display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
  padding: 7px 9px; border-radius: var(--radius-sm); font-size: 11.5px; line-height: 1.45;
  background: var(--brand-surface); border: 1px solid var(--brand); color: var(--fg-default);
}
.pss-mini-btn {
  padding: 2px 8px; border-radius: var(--radius-full); font-size: 11px; flex-shrink: 0;
  border: 1px solid var(--border-default); background: var(--bg-raised); color: var(--fg-default); cursor: pointer;
}
.pss-mini-btn:hover { border-color: var(--brand); color: var(--brand); }
.pss-box {
  display: flex; flex-direction: column; gap: 8px; padding: 8px;
  border-radius: var(--radius-sm); background: var(--bg-sunken); border: 1px solid var(--border-subtle);
}
.pss-row { display: flex; gap: 6px; }
.pss-input {
  flex: 1; min-width: 0; padding: 5px 8px; font-size: 12px; border-radius: var(--radius-sm);
  border: 1px solid var(--border-default); background: var(--bg-surface); color: var(--fg-default);
}
.pss-go {
  padding: 5px 10px; border-radius: var(--radius-sm); border: 1px solid var(--brand);
  background: var(--brand-surface); color: var(--brand); font-size: 12px; cursor: pointer; flex-shrink: 0;
}
.pss-go:hover:not(:disabled) { background: var(--brand); color: var(--fg-inverse); }
.pss-msg { font-size: 11.5px; color: var(--fg-muted); padding: 4px 2px; }
.pss-err { color: var(--danger); }
.pss-list { display: flex; flex-direction: column; gap: 6px; max-height: 220px; overflow-y: auto; }
.pss-item {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  padding: 6px 8px; border-radius: var(--radius-sm); background: var(--bg-surface); border: 1px solid var(--border-subtle);
}
.pss-item-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 3px; }
.pss-item-tags { display: flex; gap: 4px; flex-wrap: wrap; }
.pss-tag { font-size: 10px; padding: 1px 5px; border-radius: 4px; background: var(--bg-chip); color: var(--fg-muted); }
.pss-tag.exact { background: var(--success-surface); color: var(--success); }
.pss-item-name { font-size: 11.5px; color: var(--fg-default); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pss-mount {
  padding: 4px 9px; border-radius: var(--radius-sm); border: 1px solid var(--brand);
  background: var(--brand); color: var(--fg-inverse); font-size: 11.5px; font-weight: 600; cursor: pointer; flex-shrink: 0;
}
.pss-mount:disabled { opacity: 0.6; cursor: not-allowed; }
</style>

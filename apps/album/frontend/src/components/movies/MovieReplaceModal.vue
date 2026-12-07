<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { api } from '../../api/client';
import { movieApi } from '../../api/movieApi';
import { formatBytes } from '../../composables/useFormat';
import { useToast } from '../../composables/useToast';
import type { DownloadRaceItem, MovieItem } from '../../types';
import { pickBestTorrent } from './torrentSmartPick';

const props = defineProps<{
  visible: boolean;
  movie: MovieItem | null;
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'started', race: DownloadRaceItem): void;
}>();

const { showToast } = useToast();

const searchQuery = ref('');
const preferChinese = ref(true);
const resFilter = ref('');
const searching = ref(false);
const starting = ref(false);
const hasSearched = ref(false);
const results = ref<any[]>([]);
const selectedIndices = ref<Set<number>>(new Set());

// 多源竞速与低速切换策略
const concurrency = ref(2);
const minSpeedKbps = ref(150);
const stallTimeoutSec = ref(90);
const autoCancelOthers = ref(true);
const replaceMode = ref<'manual' | 'auto'>('manual');

watch(
  () => [props.visible, props.movie?.movie_id] as const,
  ([vis]) => {
    if (vis && props.movie) {
      const baseTitle = props.movie.original_title || props.movie.title || '';
      const yr = props.movie.year ? ` ${props.movie.year}` : '';
      searchQuery.value = `${baseTitle}${yr}`.trim();
      resFilter.value = '';
      results.value = [];
      selectedIndices.value = new Set();
      hasSearched.value = false;
    }
  },
  { immediate: true }
);

const currentSpecs = computed(() => {
  const m = props.movie;
  if (!m) return '';
  const parts: string[] = [];
  if (m.resolution_tier) parts.push(m.resolution_tier);
  if (m.dynamic_range) parts.push(m.dynamic_range);
  if (m.audio_spec) parts.push(m.audio_spec);
  if (m.file_size > 0) parts.push(formatBytes(m.file_size));
  return parts.join(' · ') || '未知规格';
});

function toggleSelect(idx: number) {
  const next = new Set(selectedIndices.value);
  if (next.has(idx)) next.delete(idx);
  else next.add(idx);
  selectedIndices.value = next;
}

async function handleSearch() {
  const q = searchQuery.value.trim();
  if (!q) return;
  searching.value = true;
  hasSearched.value = true;
  selectedIndices.value = new Set();
  try {
    const res = await api.hubSearch({
      query: q,
      type: !props.hideJav && props.movie?.category === 'jav' ? 'jav' : 'movie',
      chinese: preferChinese.value,
      res: resFilter.value || null,
      min_seeds: 1,
      sort: 'smart',
    });
    if (!res.success) throw new Error(res.error || '全网检索失败');
    results.value = res.results || [];
    // 自动预选前 concurrency 条健康种源，用户也可自由增删勾选
    const init = new Set<number>();
    for (let i = 0; i < Math.min(concurrency.value, results.value.length); i += 1) {
      init.add(i);
    }
    selectedIndices.value = init;
  } catch (err: any) {
    showToast('搜索替代片源失败: ' + err.message, 'error');
  } finally {
    searching.value = false;
  }
}

async function handleStartRace() {
  if (!props.movie) return;
  if (!results.value.length) {
    showToast('请先搜索并选择至少一条网络片源', 'warn');
    return;
  }
  const chosenIdx = Array.from(selectedIndices.value).sort((a, b) => a - b);
  let ordered: any[] = [];
  if (chosenIdx.length > 0) {
    // 勾选的片源优先竞速，未勾选的其余结果自动排入低速备用故障切换队列
    ordered = [
      ...chosenIdx.map((i) => results.value[i]).filter(Boolean),
      ...results.value.filter((_, i) => !selectedIndices.value.has(i)),
    ];
  } else {
    const best = pickBestTorrent(results.value, { preferChinese: preferChinese.value, preferRes: resFilter.value });
    ordered = best
      ? [best.item, ...results.value.filter((x) => x !== best.item)]
      : [...results.value];
  }

  starting.value = true;
  try {
    const res = await movieApi.startDownloadRace({
      title: props.movie.title,
      original_title: props.movie.original_title || '',
      poster_url: props.movie.poster_url || '',
      year: props.movie.year || '',
      media_type: props.movie.category === 'series' || props.movie.category === 'anime' ? 'tv' : 'movie',
      category: props.movie.category || 'movie',
      target_movie_id: props.movie.movie_id,
      replace_mode: replaceMode.value,
      concurrency: Math.min(concurrency.value, ordered.length),
      min_speed_kbps: minSpeedKbps.value,
      stall_timeout_sec: stallTimeoutSec.value,
      auto_cancel_others: autoCancelOthers.value,
      candidates: ordered.slice(0, 12),
    });
    showToast(
      `🏁 已为「${props.movie.title}」启动 ${Math.min(concurrency.value, ordered.length)} 源竞速洗版，低速将自动切换备用源`,
      'ok',
      4200
    );
    emit('started', res.race);
    emit('close');
  } catch (err: any) {
    showToast('启动换源洗版失败: ' + err.message, 'error');
  } finally {
    starting.value = false;
  }
}
</script>

<template>
  <div v-if="visible && movie" class="modal-backdrop" @click.self="emit('close')">
    <div
      class="modal-box"
      style="max-width: 900px; width: 95vw; max-height: 90vh; display: flex; flex-direction: column; gap: 12px;"
    >
      <div class="modal-header">
        <span>🔄 网络换源洗版 · {{ movie.title }}</span>
        <button class="modal-close" @click="emit('close')">✕</button>
      </div>

      <!-- 当前本地资源信息 -->
      <div
        style="background: rgba(15, 23, 42, 0.72); border: 1px solid var(--border); border-radius: 10px; padding: 10px 12px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap;"
      >
        <div style="display: flex; flex-direction: column; gap: 3px; min-width: 0;">
          <div style="font-size: 13px; color: var(--ui-text-bright);">
            当前本地文件：<strong>{{ movie.videos?.[0]?.name || movie.folder_path }}</strong>
          </div>
          <div style="font-size: 12px; color: var(--muted);">
            规格：{{ currentSpecs }} · 替换时原文件自动安全移入 <code>replaced_backup/</code>，保留海报、NFO、喜欢与观影记录
          </div>
        </div>
      </div>

      <!-- 搜索条 -->
      <div class="toolbar" style="margin: 0;">
        <input
          v-model="searchQuery"
          type="text"
          placeholder="输入片名或英文原名搜索高质量网络片源..."
          style="flex: 1; min-width: 220px;"
          @keyup.enter="handleSearch"
        />
        <select v-model="resFilter">
          <option value="">全分辨率</option>
          <option value="4k">仅 4K / 2160p</option>
          <option value="1080p">仅 1080p</option>
        </select>
        <label style="display: inline-flex; align-items: center; gap: 4px; font-size: 12px; cursor: pointer;">
          <input v-model="preferChinese" type="checkbox" /> 优先中字
        </label>
        <button class="primary btn-sm" :disabled="searching" @click="handleSearch">
          {{ searching ? '⏳ 检索中...' : '🔎 搜索网络片源' }}
        </button>
      </div>

      <!-- 多源竞速 & 低速自动切换配置条 -->
      <div
        style="display: flex; flex-wrap: wrap; gap: 10px; align-items: center; padding: 8px 10px; border-radius: 10px; background: rgba(30, 41, 59, 0.55); border: 1px solid rgba(96, 165, 250, 0.25); font-size: 12px;"
      >
        <label style="display: inline-flex; align-items: center; gap: 4px;">
          <span>🏁 同时竞速任务:</span>
          <select v-model.number="concurrency" style="padding: 3px 6px;">
            <option :value="1">1 源（单源 + 低速换源）</option>
            <option :value="2">2 源并发竞速（推荐）</option>
            <option :value="3">3 源并发竞速</option>
          </select>
        </label>
        <label style="display: inline-flex; align-items: center; gap: 4px;">
          <span>⚡ 低速自动切换阈值:</span>
          <select v-model.number="minSpeedKbps" style="padding: 3px 6px;">
            <option :value="80">&lt; 80 KB/s</option>
            <option :value="150">&lt; 150 KB/s (推荐)</option>
            <option :value="500">&lt; 500 KB/s</option>
            <option :value="1024">&lt; 1 MB/s</option>
          </select>
        </label>
        <label style="display: inline-flex; align-items: center; gap: 4px;">
          <span>🔄 替换时机:</span>
          <select v-model="replaceMode" style="padding: 3px 6px;">
            <option value="manual">完成后手动确认替换 (最安全)</option>
            <option value="auto">首源完成后自动备份旧片并替换</option>
          </select>
        </label>
        <label style="display: inline-flex; align-items: center; gap: 4px; cursor: pointer;">
          <input v-model="autoCancelOthers" type="checkbox" /> 首源完成后自动删除其余慢速任务
        </label>
      </div>

      <!-- 搜索结果列表 -->
      <div style="display: flex; flex-direction: column; gap: 8px; overflow-y: auto; max-height: 44vh; padding-right: 4px;">
        <div v-if="searching" style="text-align: center; padding: 32px; color: var(--muted);">
          ⏳ 正在通过 Media Hub 检索高质量磁力与种子片源...
        </div>
        <div
          v-else-if="!hasSearched"
          style="text-align: center; padding: 32px; color: var(--muted); border: 1px dashed var(--border); border-radius: 10px;"
        >
          点击上方 <strong>「🔎 搜索网络片源」</strong> 查找 4K / HDR / 高码率版本，勾选多个片源同时竞速下载，下载完成后一键安全替换当前本地文件。
        </div>
        <div v-else-if="!results.length" style="text-align: center; padding: 32px; color: var(--muted);">
          暂未搜到可用片源，可尝试缩短关键词、改用英文原名或取消分辨率限制后重试。
        </div>
        <div
          v-for="(item, idx) in results"
          :key="item.hash || item.magnet || idx"
          class="row-card"
          style="gap: 10px; cursor: pointer;"
          :style="selectedIndices.has(idx) ? 'border-color: rgba(56, 189, 248, 0.75); background: rgba(14, 165, 233, 0.12);' : ''"
          @click="toggleSelect(idx)"
        >
          <input
            type="checkbox"
            :checked="selectedIndices.has(idx)"
            @click.stop
            @change="toggleSelect(idx)"
          />
          <div style="flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 4px;">
            <div style="font-size: 13px; color: var(--ui-text-bright); font-weight: 600; word-break: break-all;">
              {{ item.title }}
            </div>
            <div style="display: flex; gap: 6px; flex-wrap: wrap; font-size: 11.5px; color: var(--muted);">
              <span v-if="item.resolution" class="tag art">{{ item.resolution }}</span>
              <span v-if="item.size" class="tag">💾 {{ item.size }}</span>
              <span v-if="item.seeders > 0" class="tag" style="color: #4ade80;">🌱 {{ item.seeders }} 做种</span>
              <span v-if="item.source" class="tag">{{ item.source }}</span>
              <span v-for="tg in (item.tags || []).slice(0, 4)" :key="tg" class="tag">{{ tg }}</span>
            </div>
          </div>
        </div>
      </div>

      <!-- 底部确认操作栏 -->
      <div style="display: flex; justify-content: space-between; align-items: center; gap: 10px; border-top: 1px solid var(--border); padding-top: 10px;">
        <span style="font-size: 12px; color: var(--muted);">
          已勾选 {{ selectedIndices.size }} 条优先源 · 其余 {{ Math.max(0, results.length - selectedIndices.size) }} 条自动作为低速备用切换队列
        </span>
        <div style="display: flex; gap: 8px;">
          <button class="btn-sm" @click="emit('close')">取消</button>
          <button
            class="primary btn-sm"
            :disabled="starting || !results.length"
            @click="handleStartRace"
          >
            {{ starting ? '⏳ 正在推入 Aria2...' : `🏁 启动多源竞速洗版 (${Math.min(concurrency, Math.max(1, selectedIndices.size || results.length))} 源并发)` }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

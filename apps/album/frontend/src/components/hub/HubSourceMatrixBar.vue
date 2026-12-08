<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { api } from '../../api/client';

interface PresetItem {
  key: string;
  label: string;
  description: string;
  default_sources: string[];
  adult?: boolean;
}
interface SourceItem {
  key: string;
  label: string;
  adult?: boolean;
}

const props = defineProps<{
  modelValue: string;
  selectedSources: string[];
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'update:modelValue', val: string): void;
  (e: 'update:selectedSources', val: string[]): void;
}>();

const presets = ref<PresetItem[]>([]);
const sources = ref<SourceItem[]>([]);

const FALLBACK_PRESETS: PresetItem[] = [
  { key: 'auto', label: '🤖 智能识别', description: '自动分流常规影视或番号', default_sources: ['solidtorrents', 'apibay', 'nyaa', 'acgnx', 'torznab'] },
  { key: 'anime_airing', label: '🌸 当季新番', description: 'Mikan + ACGNX + Nyaa', default_sources: ['mikan', 'acgnx', 'nyaa'] },
  { key: 'anime_archive', label: '📦 完结旧番 / BDRip', description: 'ACGNX + Nyaa 全年代番剧', default_sources: ['acgnx', 'nyaa', 'mikan'] },
  { key: 'anime_adult', label: '🔞 里番 / 无修动画', description: 'Sukebei + ACGNX', default_sources: ['sukebei', 'acgnx'], adult: true },
  { key: 'movie', label: '🎬 电影 / 美剧 / 4K', description: 'Solid + Apibay + Torznab', default_sources: ['solidtorrents', 'apibay', 'nyaa', 'torznab'] },
  { key: 'jav', label: '🔞 JAV 番号', description: 'Sukebei + Torznab', default_sources: ['sukebei', 'torznab'], adult: true },
  { key: 'audio_other', label: '🎵 音乐 / OST / 软件', description: 'Nyaa Audio + Solid + Apibay', default_sources: ['nyaa', 'solidtorrents', 'apibay'] },
];
const FALLBACK_SOURCES: SourceItem[] = [
  { key: 'acgnx', label: '末日动漫 ACGNX' },
  { key: 'mikan', label: '蜜柑 Mikan' },
  { key: 'nyaa', label: 'Nyaa' },
  { key: 'sukebei', label: 'Sukebei', adult: true },
  { key: 'apibay', label: 'Apibay' },
  { key: 'solidtorrents', label: 'SolidTorrents' },
  { key: 'torznab', label: 'Torznab' },
];

const visiblePresets = computed(() =>
  (presets.value.length ? presets.value : FALLBACK_PRESETS).filter((p) => !props.hideJav || !p.adult)
);
const visibleSources = computed(() =>
  (sources.value.length ? sources.value : FALLBACK_SOURCES).filter((s) => !props.hideJav || !s.adult)
);

function selectPreset(p: PresetItem) {
  emit('update:modelValue', p.key);
  emit('update:selectedSources', p.default_sources.filter((s) => !props.hideJav || s !== 'sukebei'));
}

function toggleSource(key: string) {
  const cur = [...props.selectedSources];
  const idx = cur.indexOf(key);
  if (idx >= 0) {
    if (cur.length <= 1) return;
    cur.splice(idx, 1);
  } else {
    cur.push(key);
  }
  emit('update:selectedSources', cur);
}

async function loadRouting() {
  try {
    const res = await api.hubRouting();
    if (res?.success) {
      presets.value = res.presets || [];
      sources.value = res.sources || [];
    }
  } catch {}
}

onMounted(() => {
  void loadRouting();
});

watch(
  () => props.hideJav,
  (hidden) => {
    void loadRouting();
    if (hidden && (props.modelValue === 'jav' || props.modelValue === 'anime_adult')) {
      selectPreset(FALLBACK_PRESETS[0]);
    }
  }
);
</script>

<template>
  <div class="hsm-wrap">
    <div class="hsm-row">
      <span class="hsm-lbl">🧭 资源类型:</span>
      <div class="hsm-chips">
        <button
          v-for="p in visiblePresets"
          :key="p.key"
          type="button"
          class="hsm-pill"
          :class="{ active: modelValue === p.key }"
          :title="p.description"
          @click="selectPreset(p)"
        >
          {{ p.label }}
        </button>
      </div>
    </div>
    <div v-if="modelValue !== 'jav'" class="hsm-row">
      <span class="hsm-lbl">📡 数据源:</span>
      <div class="hsm-chips">
        <button
          v-for="s in visibleSources"
          :key="s.key"
          type="button"
          class="hsm-src"
          :class="{ active: selectedSources.includes(s.key) }"
          @click="toggleSource(s.key)"
        >
          {{ selectedSources.includes(s.key) ? '✓' : '+' }} {{ s.label }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.hsm-wrap {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 6px 0 2px;
  border-top: 1px dashed var(--border-subtle);
}
.hsm-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.hsm-lbl {
  font-size: 11.5px;
  color: var(--fg-muted);
  min-width: 72px;
}
.hsm-chips {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
}
.hsm-pill,
.hsm-src {
  border-radius: 999px;
  border: 1px solid var(--border-default);
  background: var(--bg-sunken);
  color: var(--fg-default);
  padding: 2px 10px;
  font-size: 11.5px;
  cursor: pointer;
}
.hsm-pill.active,
.hsm-src.active {
  background: var(--brand-surface);
  border-color: var(--brand);
  color: var(--brand);
  font-weight: 600;
}
</style>

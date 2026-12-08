<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { bangumiApi } from '../../api/bangumiApi';

export interface BangumiPreviewShow {
  bangumi_id?: string;
  title: string;
  original_title?: string;
  poster_url?: string;
  air_date?: string;
  air_weekday?: number;
  rating?: number;
  summary?: string;
  subscribed?: boolean;
  rule_id?: string;
  in_library?: boolean;
  local_movie_id?: number | null;
}

const props = defineProps<{
  visible: boolean;
  show: BangumiPreviewShow | null;
  defaultSource?: 'acgnx' | 'mikan' | 'nyaa' | 'dmhy';
  subBusy?: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'watch-online', payload: { title: string; originalTitle: string; poster: string }): void;
  (e: 'watch-local', movieId: number): void;
  (e: 'subscribe', payload: { show: BangumiPreviewShow; source: 'acgnx' | 'mikan' | 'nyaa' | 'dmhy' }): void;
}>();

const loading = ref(false);
const errorMsg = ref('');
const detail = ref<any | null>(null);
const chosenSource = ref<'acgnx' | 'mikan' | 'nyaa' | 'dmhy'>('acgnx');

const WEEKDAYS: Record<number, string> = { 1: '周一', 2: '周二', 3: '周三', 4: '周四', 5: '周五', 6: '周六', 7: '周日' };

const merged = computed(() => {
  const s = props.show;
  const d = detail.value;
  if (!s && !d) return null;
  return {
    bangumi_id: d?.bangumi_id || s?.bangumi_id || '',
    title: d?.title || s?.title || '',
    original_title: d?.original_title || s?.original_title || '',
    poster_url: d?.poster_url || s?.poster_url || '',
    summary: d?.summary || s?.summary || '',
    air_date: d?.air_date || s?.air_date || '',
    air_weekday: s?.air_weekday || 0,
    platform: d?.platform || '',
    total_episodes: d?.total_episodes || d?.eps || 0,
    rating: d?.rating || s?.rating || 0,
    rating_total: d?.rating_total || 0,
    rank: d?.rank || 0,
    tags: (d?.tags || []) as string[],
    infobox: (d?.infobox || []) as Array<{ key: string; value: string }>,
    bgm_url: d?.bgm_url || (s?.bangumi_id ? `https://bgm.tv/subject/${s.bangumi_id}` : ''),
    subscribed: Boolean(s?.subscribed || d?.subscribed),
    in_library: Boolean(s?.in_library || d?.in_library),
    local_movie_id: s?.local_movie_id || d?.local_movie_id || null,
  };
});

async function fetchDetail(bid: string) {
  detail.value = null;
  errorMsg.value = '';
  if (!bid || !/^\d+$/.test(bid)) return;
  loading.value = true;
  try {
    const res = await bangumiApi.getSubjectDetail(bid);
    detail.value = res.subject || null;
  } catch (err: any) {
    errorMsg.value = err?.message || '暂未能从 Bangumi.tv 加载完整详情';
  } finally {
    loading.value = false;
  }
}

watch(
  () => [props.visible, props.show?.bangumi_id] as const,
  ([vis, bid]) => {
    if (!vis) return;
    chosenSource.value = props.defaultSource || 'acgnx';
    void fetchDetail(String(bid || ''));
  },
  { immediate: true }
);
</script>

<template>
  <div v-if="visible && merged" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box bgd-modal">
      <div class="modal-header">
        <span>🌸 番剧详情 · {{ merged.title }}</span>
        <button class="modal-close" @click="emit('close')">✕</button>
      </div>

      <div class="bgd-hero">
        <div class="bgd-poster">
          <img v-if="merged.poster_url" :src="merged.poster_url" :alt="merged.title" />
          <div v-else class="bgd-ph">🌸</div>
        </div>

        <div class="bgd-info">
          <h3 class="bgd-title">{{ merged.title }}</h3>
          <div v-if="merged.original_title && merged.original_title !== merged.title" class="bgd-orig">{{ merged.original_title }}</div>

          <div class="bgd-badges">
            <span v-if="merged.rating > 0" class="tag" style="background: rgba(245,158,11,0.2); color: #fbbf24;">★ {{ merged.rating }}<template v-if="merged.rating_total"> ({{ merged.rating_total }}人)</template></span>
            <span v-if="merged.rank > 0" class="tag art">Rank #{{ merged.rank }}</span>
            <span v-if="merged.platform" class="tag">{{ merged.platform }}</span>
            <span v-if="merged.total_episodes > 0" class="tag">共 {{ merged.total_episodes }} 集</span>
            <span v-if="merged.air_date" class="tag">📅 {{ merged.air_date }}</span>
            <span v-if="merged.air_weekday && WEEKDAYS[merged.air_weekday]" class="tag">{{ WEEKDAYS[merged.air_weekday] }}更新</span>
            <span v-if="merged.in_library" class="tag" style="color: var(--success); border-color: var(--success);">✓ 本地已入库</span>
            <span v-if="merged.subscribed" class="tag" style="color: var(--brand); border-color: var(--brand);">📡 已在追番</span>
          </div>

          <div v-if="merged.tags.length" class="bgd-tags">
            <span v-for="t in merged.tags" :key="t" class="tag" style="font-size: 11px;">#{{ t }}</span>
          </div>

          <div v-if="loading" class="meta" style="font-size: 12px;">⏳ 正在从 Bangumi.tv 拉取完整简介与制作阵容...</div>
          <div v-else-if="errorMsg" class="meta" style="font-size: 12px; color: var(--warning);">⚠️ {{ errorMsg }}</div>
          <p v-if="merged.summary" class="bgd-summary">{{ merged.summary }}</p>
          <p v-else-if="!loading" class="meta" style="font-size: 12.5px;">暂无剧情简介。</p>

          <div v-if="merged.infobox.length" class="bgd-infobox">
            <div v-for="row in merged.infobox" :key="row.key" class="bgd-ib-row">
              <span class="bgd-ib-k">{{ row.key }}</span>
              <span class="bgd-ib-v">{{ row.value }}</span>
            </div>
          </div>
        </div>
      </div>

      <div class="bgd-actions">
        <div style="display: flex; gap: 8px; flex-wrap: wrap; align-items: center;">
          <button
            v-if="merged.in_library && merged.local_movie_id"
            class="primary btn-sm"
            @click="emit('watch-local', merged.local_movie_id); emit('close')"
          >
            ▶ 播放本地库
          </button>
          <button
            class="primary btn-sm"
            @click="emit('watch-online', { title: merged.title, originalTitle: merged.original_title, poster: merged.poster_url }); emit('close')"
          >
            📺 在线观看（直链/磁力秒播）
          </button>
          <a v-if="merged.bgm_url" :href="merged.bgm_url" target="_blank" rel="noopener" class="btn-sm" style="text-decoration: none;">
            🔗 Bangumi 条目
          </a>
        </div>

        <div style="display: flex; gap: 6px; align-items: center; flex-wrap: wrap;">
          <select v-if="!merged.subscribed" v-model="chosenSource" style="padding: 4px 8px; font-size: 12px;">
            <option value="acgnx">🐉 ACGNX</option>
            <option value="mikan">🍊 Mikan</option>
            <option value="nyaa">🐱 Nyaa</option>
            <option value="dmhy">🍥 DMHY</option>
          </select>
          <button
            class="btn-sm"
            :class="merged.subscribed ? '' : 'primary'"
            :disabled="merged.subscribed || subBusy"
            @click="show && emit('subscribe', { show: { ...show, total_episodes: merged.total_episodes } as any, source: chosenSource })"
          >
            {{ merged.subscribed ? '✅ 已订阅追番' : subBusy ? '⏳ 订阅中...' : '🌸 订阅追番下载' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.bgd-modal { max-width: 820px; width: 95vw; max-height: 90vh; display: flex; flex-direction: column; gap: 14px; overflow-y: auto; }
.bgd-hero { display: flex; gap: 18px; align-items: flex-start; }
.bgd-poster { width: 175px; aspect-ratio: 2 / 3; border-radius: 10px; overflow: hidden; flex-shrink: 0; background: var(--surface2); border: 1px solid var(--border); }
.bgd-poster img { width: 100%; height: 100%; object-fit: cover; display: block; }
.bgd-ph { width: 100%; height: 100%; display: flex; align-items: center; justify-content: center; font-size: 40px; }
.bgd-info { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 8px; }
.bgd-title { margin: 0; font-size: 18px; font-weight: 700; color: var(--ui-text-bright); line-height: 1.3; }
.bgd-orig { font-size: 12.5px; color: var(--muted); }
.bgd-badges, .bgd-tags { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.bgd-summary { margin: 2px 0; font-size: 13px; line-height: 1.65; color: var(--fg-default); max-height: 180px; overflow-y: auto; white-space: pre-line; }
.bgd-infobox { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 5px 12px; padding: 8px 10px; border-radius: 8px; background: var(--surface2); border: 1px solid var(--border); font-size: 12px; }
.bgd-ib-row { display: flex; gap: 6px; min-width: 0; }
.bgd-ib-k { color: var(--muted); flex-shrink: 0; }
.bgd-ib-v { color: var(--ui-text-soft); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.bgd-actions { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; border-top: 1px solid var(--border); padding-top: 12px; }
@media (max-width: 640px) { .bgd-hero { flex-direction: column; } .bgd-poster { width: 130px; } }
</style>

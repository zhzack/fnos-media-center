<script setup lang="ts">
import { ref } from 'vue';
import { bangumiApi } from '../../api/bangumiApi';
import { useToast } from '../../composables/useToast';

defineProps<{
  visible: boolean;
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'subscribed'): void;
  (e: 'watch-online', payload: { title: string; originalTitle: string; poster: string }): void;
  (e: 'watch-local', movieId: number): void;
  (e: 'open-detail', show: any): void;
}>();

const { showToast } = useToast();
const query = ref('');
const searching = ref(false);
const items = ref<any[]>([]);
const source = ref<'acgnx' | 'mikan' | 'nyaa' | 'sukebei' | 'dmhy'>('acgnx');
const season = ref(1);
const downloader = ref('');
const busyId = ref('');

async function handleSearch() {
  const q = query.value.trim();
  if (!q) return showToast('请输入想要搜索的番剧名（支持历史旧番、剧场版）', 'warn');
  searching.value = true;
  try {
    const res = await bangumiApi.searchCatalog(q, 20);
    items.value = res.items || [];
    if (!items.value.length) showToast('Bangumi.tv 未匹配到相关条目，可尝试换日文/简称重试', 'info');
  } catch (err: any) {
    showToast('检索失败: ' + err.message, 'error');
  } finally {
    searching.value = false;
  }
}

async function handleSubscribe(show: any) {
  const key = show.bangumi_id || show.title;
  busyId.value = key;
  try {
    await bangumiApi.quickSubscribe({
      title: show.title,
      official_title: show.title,
      source: source.value,
      season: Math.max(1, Number(season.value) || 1),
      bangumi_id: show.bangumi_id || '',
      poster_url: show.poster_url || '',
      air_weekday: show.air_weekday || 0,
      downloader: downloader.value,
      poll_now: true,
    });
    show.subscribed = true;
    showToast(`🌸 已加入追番（${source.value.toUpperCase()}）并触发首次拉取`, 'ok');
    emit('subscribed');
  } catch (err: any) {
    showToast('订阅失败: ' + err.message, 'error');
  } finally {
    busyId.value = '';
  }
}
</script>

<template>
  <div v-if="visible" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box bae-box">
      <div class="modal-header">
        <span>🔎 搜索全年代番剧 / 完结旧番一键追更</span>
        <button class="modal-close" @click="emit('close')">✕</button>
      </div>

      <div class="bae-search-bar">
        <input
          v-model="query"
          type="text"
          placeholder="输入任意年代番名，例如：命运石之门、葬送的芙莉莲、Clannad..."
          style="flex: 1; min-width: 220px;"
          @keyup.enter="handleSearch"
        />
        <button class="primary btn-sm" :disabled="searching" @click="handleSearch">
          {{ searching ? '⏳ 检索中...' : '🔎 搜索番剧' }}
        </button>
      </div>

      <div class="bae-opts">
        <label>
          <span>首选订阅源:</span>
          <select v-model="source">
            <option value="acgnx">🐉 末日动漫 ACGNX（完结旧番/合集极全）</option>
            <option value="mikan">🍊 蜜柑计划 Mikan（连载新番优先）</option>
            <option value="nyaa">🐱 Nyaa Anime（全年代/BDRip）</option>
            <option v-if="!hideJav" value="sukebei">🔞 Sukebei（里番/无修）</option>
            <option value="dmhy">🍥 动漫花园 DMHY</option>
          </select>
        </label>
        <label>
          <span>季数 S:</span>
          <input v-model.number="season" type="number" min="1" max="20" style="width: 58px;" />
        </label>
        <label>
          <span>下载器:</span>
          <select v-model="downloader">
            <option value="">跟随全局默认</option>
            <option value="qb">🌀 qBittorrent (推荐)</option>
            <option value="aria2">⚡ Aria2</option>
          </select>
        </label>
      </div>

      <div class="bae-list">
        <div v-if="!items.length" class="sentinel" style="padding: 28px;">
          输入任意老番、完结番或剧场版名称并点击搜索，即可绑定 ACGNX / Nyaa / Mikan 自动追番与补齐缺失集。
        </div>
        <div v-for="show in items" :key="show.bangumi_id || show.title" class="bae-row">
          <img v-if="show.poster_url" :src="show.poster_url" class="bae-poster" style="cursor: pointer;" loading="lazy" @click="emit('open-detail', show)" />
          <div v-else class="bae-poster bae-ph" style="cursor: pointer;" @click="emit('open-detail', show)">🌸</div>
          <div class="bae-info" style="cursor: pointer;" @click="emit('open-detail', show)">
            <div class="bae-title">{{ show.title }}</div>
            <div class="bae-meta">
              <span v-if="show.year" class="tag">📅 {{ show.year }}</span>
              <span v-if="show.rating > 0" class="tag">★ {{ show.rating }}</span>
              <span v-if="show.in_library" class="tag" style="color: var(--success);">已在库</span>
              <span v-if="show.original_title && show.original_title !== show.title" class="meta">{{ show.original_title }}</span>
            </div>
            <p v-if="show.summary" class="bae-sum">{{ show.summary }}</p>
          </div>
          <div style="display: flex; flex-direction: column; gap: 5px; flex-shrink: 0;">
            <button
              v-if="show.in_library && show.local_movie_id"
              class="btn-sm primary"
              @click="emit('watch-local', show.local_movie_id)"
            >
              ▶ 本地看
            </button>
            <button
              class="btn-sm"
              title="在线直链或磁力秒播观看"
              @click="emit('watch-online', { title: show.title, originalTitle: show.original_title || '', poster: show.poster_url || '' })"
            >
              📺 在线看
            </button>
            <button
              class="btn-sm"
              :class="show.subscribed ? '' : 'primary'"
              :disabled="show.subscribed || busyId === (show.bangumi_id || show.title)"
              @click="handleSubscribe(show)"
            >
              {{
                show.subscribed
                  ? '✅ 已在追番'
                  : busyId === (show.bangumi_id || show.title)
                    ? '⏳ 订阅中...'
                    : '+ 订阅下载'
              }}
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.bae-box { max-width: 820px; width: 94vw; max-height: 86vh; display: flex; flex-direction: column; gap: 10px; }
.bae-search-bar, .bae-opts { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.bae-opts label { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: var(--fg-muted); }
.bae-list { display: flex; flex-direction: column; gap: 8px; overflow-y: auto; max-height: 54vh; padding-right: 4px; }
.bae-row {
  display: flex; align-items: center; gap: 12px; padding: 8px 10px; border-radius: var(--radius-md);
  background: var(--bg-sunken); border: 1px solid var(--border-subtle);
}
.bae-poster { width: 52px; height: 74px; object-fit: cover; border-radius: 6px; flex-shrink: 0; background: var(--bg-surface); }
.bae-ph { display: flex; align-items: center; justify-content: center; font-size: 22px; }
.bae-info { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 4px; }
.bae-title { font-size: 13.5px; font-weight: 700; color: var(--fg-default); }
.bae-meta { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; font-size: 11px; }
.bae-sum { margin: 0; font-size: 11.5px; color: var(--fg-muted); display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
</style>

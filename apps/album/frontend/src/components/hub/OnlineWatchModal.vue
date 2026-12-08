<script setup lang="ts">
import Hls from 'hls.js';
import { computed, nextTick, onUnmounted, ref, watch } from 'vue';
import { hubApi } from '../../api/hubApi';
import { useToast } from '../../composables/useToast';

const props = defineProps<{
  visible: boolean;
  initialQuery?: string;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
}>();

const { showToast } = useToast();

interface EpItem { index: number; title: string; url: string }
interface RoadItem { name: string; episodes: EpItem[] }

const query = ref('');
const rules = ref<any[]>([]);
const showRuleMgr = ref(false);
const syncIndexUrl = ref('');
const syncNamesText = ref('');
const jsonImportText = ref('');
const ruleBusy = ref(false);

const searching = ref(false);
const searchResults = ref<any[]>([]);
const ruleStats = ref<any[]>([]);
const selectedSource = ref<any | null>(null);
const chaptersLoading = ref(false);
const roads = ref<RoadItem[]>([]);
const activeRoadIdx = ref(0);
const activeEp = ref<EpItem | null>(null);

const resolving = ref(false);
const streamError = ref('');
const resolvedStream = ref<{ stream_url: string; stream_type: string; referer: string; user_agent: string; page_url: string } | null>(null);
const fallbackPageUrl = ref('');
const useRemux = ref(false);
const videoRef = ref<HTMLVideoElement | null>(null);
let hlsInstance: Hls | null = null;

const enabledRuleCount = computed(() => rules.value.filter((r) => r.enabled).length);
const currentEpisodes = computed(() => roads.value[activeRoadIdx.value]?.episodes || []);

function destroyHls() {
  if (hlsInstance) {
    hlsInstance.destroy();
    hlsInstance = null;
  }
}

async function loadRules() {
  try {
    const res = await hubApi.hubOnlineRules();
    rules.value = res.rules || [];
  } catch (err: any) {
    showToast('读取 Kazumi 规则失败: ' + err.message, 'error');
  }
}

async function handleImportJson() {
  const txt = jsonImportText.value.trim();
  if (!txt) return showToast('请先粘贴 Kazumi 规则 JSON 内容', 'warn');
  ruleBusy.value = true;
  try {
    const res = await hubApi.hubOnlineImportRules(txt);
    showToast(`✅ 已导入在线规则：新增 ${res.added} 条，更新 ${res.updated} 条`, 'ok');
    jsonImportText.value = '';
    await loadRules();
  } catch (err: any) {
    showToast('导入失败: ' + err.message, 'error');
  } finally {
    ruleBusy.value = false;
  }
}

async function handleSyncIndex() {
  const u = syncIndexUrl.value.trim();
  if (!u) return showToast('请先填入规则仓库 index.json 链接', 'warn');
  const names = syncNamesText.value
    .split(/[,，\s]+/)
    .map((s) => s.trim())
    .filter(Boolean);
  ruleBusy.value = true;
  try {
    const res = await hubApi.hubOnlineSyncRules({
      index_url: u,
      names: names.length ? names : undefined,
      limit: 8,
    });
    showToast(`✅ 已同步 ${res.synced_names?.length || 0} 条规则: ${(res.synced_names || []).join(', ')}`, 'ok', 4200);
    await loadRules();
    showRuleMgr.value = false;
    if (query.value.trim()) void handleSearch();
  } catch (err: any) {
    showToast('同步规则失败: ' + err.message, 'error');
  } finally {
    ruleBusy.value = false;
  }
}

async function handleToggleRule(r: any) {
  try {
    await hubApi.hubOnlineToggleRule(r.name, !r.enabled);
    await loadRules();
  } catch {}
}

async function handleDeleteRule(r: any) {
  try {
    await hubApi.hubOnlineDeleteRule(r.name);
    await loadRules();
  } catch {}
}

async function handleSearch() {
  const q = query.value.trim();
  if (!q) return showToast('请输入番剧名称', 'warn');
  if (!enabledRuleCount.value) {
    showRuleMgr.value = true;
    return showToast('暂无已启用的 Kazumi 在线规则，请先导入或同步规则', 'warn');
  }
  searching.value = true;
  searchResults.value = [];
  selectedSource.value = null;
  roads.value = [];
  activeEp.value = null;
  resolvedStream.value = null;
  destroyHls();
  try {
    const res = await hubApi.hubOnlineSearch(q);
    searchResults.value = res.items || [];
    ruleStats.value = res.rule_stats || [];
    if (!searchResults.value.length) showToast('未在当前在线规则站找到相关番剧', 'info');
  } catch (err: any) {
    showToast('在线检索失败: ' + err.message, 'error');
  } finally {
    searching.value = false;
  }
}

async function selectShow(item: any) {
  selectedSource.value = item;
  chaptersLoading.value = true;
  roads.value = [];
  activeRoadIdx.value = 0;
  activeEp.value = null;
  resolvedStream.value = null;
  streamError.value = '';
  destroyHls();
  try {
    const res = await hubApi.hubOnlineChapters(item.rule_name, item.source_url);
    roads.value = res.roads || [];
    if (roads.value.length && roads.value[0].episodes?.length) {
      await playEpisode(roads.value[0].episodes[0]);
    } else {
      streamError.value = '该条目未解析出分集列表，可尝试切换其他规则源';
    }
  } catch (err: any) {
    streamError.value = '获取分集目录失败: ' + err.message;
  } finally {
    chaptersLoading.value = false;
  }
}

async function attachMediaToVideo() {
  destroyHls();
  await nextTick();
  const video = videoRef.value;
  const info = resolvedStream.value;
  if (!video || !info) return;

  const proxiedUrl = hubApi.resolveOnlineProxyUrl({
    url: info.stream_url,
    referer: info.referer,
    ua: info.user_agent,
    remux: useRemux.value,
  });

  if (!useRemux.value && info.stream_type === 'hls' && Hls.isSupported()) {
    hlsInstance = new Hls({ enableWorker: true, lowLatencyMode: false });
    hlsInstance.loadSource(proxiedUrl);
    hlsInstance.attachMedia(video);
    hlsInstance.on(Hls.Events.MANIFEST_PARSED, () => {
      void video.play().catch(() => {});
    });
    hlsInstance.on(Hls.Events.ERROR, (_evt, data) => {
      if (data.fatal) {
        if (!useRemux.value) {
          useRemux.value = true;
          showToast('HLS 分片直连异常，已尝试切换 FFmpeg 兼容流', 'info', 3500);
          void attachMediaToVideo();
        } else {
          streamError.value = `流播放失败 (${data.details})`;
        }
      }
    });
  } else {
    video.src = proxiedUrl;
    void video.play().catch(() => {});
  }
}

async function playEpisode(ep: EpItem) {
  if (!selectedSource.value) return;
  activeEp.value = ep;
  resolving.value = true;
  streamError.value = '';
  resolvedStream.value = null;
  fallbackPageUrl.value = ep.url.startsWith('http') ? ep.url : '';
  useRemux.value = false;
  destroyHls();
  try {
    const res = await hubApi.hubOnlineResolve(selectedSource.value.rule_name, ep.url);
    if (res.page_url) fallbackPageUrl.value = res.page_url;
    if (!res.success || !res.stream_url) {
      streamError.value = res.error || '未能解析出可播放流地址';
      return;
    }
    resolvedStream.value = {
      stream_url: res.stream_url,
      stream_type: res.stream_type || 'hls',
      referer: res.referer || '',
      user_agent: res.user_agent || '',
      page_url: res.page_url || '',
    };
    await attachMediaToVideo();
  } catch (err: any) {
    streamError.value = '解析播放流失败: ' + err.message;
  } finally {
    resolving.value = false;
  }
}

function toggleRemux() {
  useRemux.value = !useRemux.value;
  if (resolvedStream.value) void attachMediaToVideo();
}

function closeModal() {
  destroyHls();
  emit('close');
}

watch(
  () => [props.visible, props.initialQuery] as const,
  async ([vis, initQ]) => {
    if (!vis) {
      destroyHls();
      return;
    }
    query.value = (initQ || '').trim();
    await loadRules();
    if (!rules.value.length) {
      showRuleMgr.value = true;
    } else if (query.value) {
      showRuleMgr.value = false;
      void handleSearch();
    }
  },
  { immediate: true }
);

onUnmounted(destroyHls);
</script>

<template>
  <div v-if="visible" class="modal-backdrop" @click.self="closeModal">
    <div class="modal-box ow-modal">
      <div class="modal-header">
        <span>📺 在线规则追番直看 (Kazumi M3U8)</span>
        <button class="modal-close" @click="closeModal">✕</button>
      </div>

      <div class="ow-searchbar">
        <input v-model="query" type="text" placeholder="输入番剧名搜索在线播放线路..." style="flex: 1; min-width: 200px;" @keyup.enter="handleSearch" />
        <button class="primary btn-sm" :disabled="searching" @click="handleSearch">{{ searching ? '⏳ 检索中...' : '🔍 在线搜番' }}</button>
        <button class="btn-sm" @click="showRuleMgr = !showRuleMgr">⚙️ 规则管理 ({{ enabledRuleCount }}/{{ rules.length }})</button>
      </div>

      <div v-if="showRuleMgr" class="ow-rule-box">
        <div class="meta">粘贴 Kazumi 规则仓库 <code>index.json</code> URL 同步多站规则，或直接粘贴单条/批量 Kazumi JSON：</div>
        <div style="display: flex; gap: 6px; flex-wrap: wrap;">
          <input v-model="syncIndexUrl" type="text" placeholder="规则仓库 index.json 地址 (https://.../index.json)" style="flex: 2; min-width: 240px;" />
          <input v-model="syncNamesText" type="text" placeholder="可选：仅同步指定规则名，逗号分隔" style="flex: 1; min-width: 160px;" />
          <button class="btn-sm primary" :disabled="ruleBusy" @click="handleSyncIndex">{{ ruleBusy ? '同步中...' : '🔄 从仓库同步' }}</button>
        </div>
        <div style="display: flex; gap: 6px; align-items: flex-start;">
          <textarea v-model="jsonImportText" rows="2" placeholder='粘贴 Kazumi 规则 JSON（支持单个 {...} 或列表 [{...}]）' style="flex: 1;" />
          <button class="btn-sm" :disabled="ruleBusy" @click="handleImportJson">📥 导入 JSON</button>
        </div>
        <div v-if="rules.length" style="display: flex; gap: 6px; flex-wrap: wrap;">
          <span v-for="r in rules" :key="r.name" class="tag" :style="r.enabled ? 'border-color: var(--brand); color: var(--brand);' : 'opacity: 0.55;'">
            <span style="cursor: pointer;" @click="handleToggleRule(r)">{{ r.enabled ? '✓' : '○' }} {{ r.name }}</span>
            <button style="background: none; border: none; color: inherit; cursor: pointer; padding: 0 0 0 4px;" @click="handleDeleteRule(r)">✕</button>
          </span>
        </div>
      </div>

      <div class="ow-body">
        <div class="ow-list-col">
          <div class="meta" style="font-size: 11.5px;">检索结果 ({{ searchResults.length }})</div>
          <div v-if="!searchResults.length" class="meta" style="padding: 12px 0;">{{ searching ? '⏳ 并发请求规则源...' : '输入番名检索或点规则源切换' }}</div>
          <div v-for="(it, idx) in searchResults" :key="`${it.rule_name}_${idx}`" class="ow-res-item" :class="{ active: selectedSource === it }" @click="selectShow(it)">
            <div style="font-size: 12.5px; font-weight: 600; color: var(--ui-text-bright);">{{ it.title }}</div>
            <div style="display: flex; gap: 4px; margin-top: 3px;">
              <span class="tag art" style="font-size: 10px;">{{ it.rule_name }}</span>
              <span class="tag" style="font-size: 10px;">{{ it.mode }}</span>
            </div>
          </div>
        </div>

        <div class="ow-player-col">
          <div class="ow-stage">
            <div v-if="resolving || chaptersLoading" class="meta">⏳ {{ chaptersLoading ? '正在提取在线线路与分集...' : '正在解析视频流地址...' }}</div>
            <div v-else-if="streamError" class="ow-err">
              <div style="color: var(--danger); font-weight: 600;">⚠️ {{ streamError }}</div>
              <a v-if="fallbackPageUrl" :href="fallbackPageUrl" target="_blank" rel="noopener" class="btn-sm primary" style="text-decoration: none;">🔗 打开原站播放页</a>
            </div>
            <video v-else-if="resolvedStream" ref="videoRef" class="ow-video" controls autoplay playsinline />
            <div v-else class="meta">👈 从左侧选择番剧条目即可直接在线选集播放</div>
          </div>

          <div v-if="resolvedStream" style="display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap;">
            <span class="meta" style="font-size: 11.5px;">当前：{{ activeEp?.title }} · {{ resolvedStream.stream_type.toUpperCase() }}</span>
            <div style="display: flex; gap: 6px;">
              <button class="btn-sm" :class="{ primary: useRemux }" @click="toggleRemux">🛡️ FFmpeg 兼容流</button>
              <a v-if="fallbackPageUrl" :href="fallbackPageUrl" target="_blank" rel="noopener" class="btn-sm" style="text-decoration: none;">🔗 原站</a>
            </div>
          </div>

          <div v-if="roads.length" style="display: flex; flex-direction: column; gap: 6px;">
            <div style="display: flex; gap: 6px; flex-wrap: wrap;">
              <button v-for="(rd, rIdx) in roads" :key="rIdx" class="btn-sm" :class="{ primary: activeRoadIdx === rIdx }" @click="activeRoadIdx = rIdx">
                {{ rd.name }} ({{ rd.episodes.length }})
              </button>
            </div>
            <div class="ow-ep-grid">
              <button v-for="ep in currentEpisodes" :key="ep.index" class="btn-sm" :class="{ primary: activeEp?.url === ep.url }" @click="playEpisode(ep)">
                {{ ep.title }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.ow-modal { max-width: 1060px; width: 96vw; max-height: 90vh; display: flex; flex-direction: column; gap: 10px; }
.ow-searchbar { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.ow-rule-box { background: var(--surface2); border: 1px solid var(--border); border-radius: 8px; padding: 10px; display: flex; flex-direction: column; gap: 8px; }
.ow-body { display: grid; grid-template-columns: 260px 1fr; gap: 12px; min-height: 360px; overflow: hidden; }
.ow-list-col { border-right: 1px solid var(--border); padding-right: 8px; overflow-y: auto; max-height: 62vh; display: flex; flex-direction: column; gap: 6px; }
.ow-res-item { padding: 7px 8px; border-radius: 7px; border: 1px solid var(--border); background: var(--surface2); cursor: pointer; }
.ow-res-item.active, .ow-res-item:hover { border-color: var(--brand); }
.ow-player-col { display: flex; flex-direction: column; gap: 8px; overflow-y: auto; max-height: 62vh; }
.ow-stage { width: 100%; aspect-ratio: 16 / 9; min-height: 220px; background: #000; border-radius: 8px; display: flex; align-items: center; justify-content: center; overflow: hidden; padding: 10px; }
.ow-video { width: 100%; height: 100%; outline: none; background: #000; }
.ow-err { display: flex; flex-direction: column; gap: 8px; align-items: center; text-align: center; }
.ow-ep-grid { display: flex; flex-wrap: wrap; gap: 6px; max-height: 150px; overflow-y: auto; }
@media (max-width: 760px) { .ow-body { grid-template-columns: 1fr; } .ow-list-col { border-right: none; border-bottom: 1px solid var(--border); padding-bottom: 8px; max-height: 180px; } }
</style>

<script setup lang="ts">
import { computed, onUnmounted, watch } from 'vue';
import { fmtWatchBytes, useOnlineWatch, type WatchMediaType } from './useOnlineWatch';

const props = defineProps<{
  visible: boolean;
  initialQuery?: string;
  originalTitle?: string;
  year?: string;
  mediaType?: WatchMediaType;
  poster?: string;
  saveDir?: string;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'saved-to-qb'): void;
}>();

const mediaTypeRef = computed<WatchMediaType>(() => props.mediaType || 'anime');
const origTitleRef = computed(() => props.originalTitle || '');
const yearRef = computed(() => props.year || '');
const posterRef = computed(() => props.poster || '');
const saveDirRef = computed(() => props.saveDir || '');

const ow = useOnlineWatch({
  mediaType: mediaTypeRef,
  originalTitle: origTitleRef,
  year: yearRef,
  poster: posterRef,
  saveDir: saveDirRef,
  onSavedToQb: () => emit('saved-to-qb'),
});

const {
  engine, query, rules, showRuleMgr, syncIndexUrl, syncNamesText, jsonImportText, ruleBusy, enabledRuleCount,
  kazumiSearching, kazumiResults, selectedShow, chaptersLoading, roads, activeRoadIdx, activeEp, currentEpisodes,
  resolving, kazumiError, resolvedStream, fallbackPageUrl, useRemux, kazumiVideoRef,
  torrSearching, torrResults, selectedTorrent, torrPreparing, torrError, torrHash, torrStat,
  torrActivePeers, torrTotalPeers, torrSpeed, torrLoaded, torrTotal, torrVideoFiles, torrFileIdx,
  torrMode, torrAutoDrop, pushingQb, torrStreamSrc,
} = ow;

const isSearching = computed(() => kazumiSearching.value || torrSearching.value);
const modalTitle = computed(() =>
  mediaTypeRef.value === 'anime' ? '📺 在线追番观看（直链 + 磁力秒播双引擎）' : '🎬 在线影院秒播（TorrServer 边下边播）'
);

function closeModal() {
  ow.cleanup();
  emit('close');
}

watch(
  () => [props.visible, props.initialQuery, props.mediaType] as const,
  async ([vis, initQ, mType]) => {
    if (!vis) {
      ow.cleanup();
      return;
    }
    query.value = (initQ || '').trim();
    engine.value = mType === 'movie' || mType === 'tv' ? 'torrent' : 'kazumi';
    if (mType !== 'movie' && mType !== 'tv') await ow.loadRules();
    showRuleMgr.value = false;
    if (query.value) void ow.handleUnifiedSearch(true);
  },
  { immediate: true }
);

onUnmounted(ow.cleanup);
</script>

<template>
  <div v-if="visible" class="modal-backdrop" @click.self="closeModal">
    <div class="modal-box ow-modal">
      <div class="modal-header">
        <span>{{ modalTitle }}</span>
        <button class="modal-close" @click="closeModal">✕</button>
      </div>

      <div class="ow-searchbar">
        <input v-model="query" type="text" placeholder="输入片名或番剧名搜索在线源..." style="flex: 1; min-width: 180px;" @keyup.enter="ow.handleUnifiedSearch(true)" />
        <button v-if="origTitleRef && origTitleRef !== query" class="btn-sm" title="使用原名重新搜索" @click="query = origTitleRef; ow.handleUnifiedSearch(true)">🔤 原名搜</button>
        <button class="primary btn-sm" :disabled="isSearching" @click="ow.handleUnifiedSearch(true)">{{ isSearching ? '⏳ 检索中...' : '🔍 搜在线源' }}</button>
        <button v-if="mediaTypeRef === 'anime'" class="btn-sm" @click="showRuleMgr = !showRuleMgr">⚙️ 直链规则 ({{ enabledRuleCount }})</button>
      </div>

      <!-- 双引擎切换栏 -->
      <div class="ow-tabs">
        <button class="btn-sm" :class="{ primary: engine === 'torrent' }" @click="ow.switchEngine('torrent')">
          ⚡ 磁力秒播 · TorrServer ({{ torrResults.length }})
        </button>
        <button v-if="mediaTypeRef === 'anime'" class="btn-sm" :class="{ primary: engine === 'kazumi' }" @click="ow.switchEngine('kazumi')">
          📺 番剧直链 · Kazumi ({{ kazumiResults.length }})
        </button>
        <span class="meta" style="font-size: 11.5px; margin-left: auto;">
          {{ engine === 'torrent' ? '全片库高清原画 · 边看边支持转存 qB 永久下载' : '免等待极速 MP4/M3U8 直链 · 失败可秒切磁力' }}
        </span>
      </div>

      <div v-if="showRuleMgr && mediaTypeRef === 'anime'" class="ow-rule-box">
        <div class="meta">同步 Kazumi 规则仓库 <code>index.json</code> 或粘贴规则 JSON（建议仅启用 API 直链规则）：</div>
        <div style="display: flex; gap: 6px; flex-wrap: wrap;">
          <input v-model="syncIndexUrl" type="text" placeholder="https://.../index.json" style="flex: 2; min-width: 220px;" />
          <input v-model="syncNamesText" type="text" placeholder="可选：规则名，逗号分隔" style="flex: 1; min-width: 140px;" />
          <button class="btn-sm primary" :disabled="ruleBusy" @click="ow.handleSyncIndex">{{ ruleBusy ? '同步中...' : '🔄 同步' }}</button>
        </div>
        <div style="display: flex; gap: 6px; align-items: flex-start;">
          <textarea v-model="jsonImportText" rows="2" placeholder='粘贴 Kazumi 规则 JSON' style="flex: 1;" />
          <button class="btn-sm" :disabled="ruleBusy" @click="ow.handleImportJson">📥 导入</button>
        </div>
        <div v-if="rules.length" style="display: flex; gap: 6px; flex-wrap: wrap;">
          <span v-for="r in rules" :key="r.name" class="tag" :style="r.enabled ? 'border-color: var(--brand); color: var(--brand);' : 'opacity: 0.55;'">
            <span style="cursor: pointer;" @click="ow.handleToggleRule(r)">{{ r.enabled ? '✓' : '○' }} {{ r.name }}</span>
            <button style="background: none; border: none; color: inherit; cursor: pointer; padding: 0 0 0 4px;" @click="ow.handleDeleteRule(r)">✕</button>
          </span>
        </div>
      </div>

      <!-- 引擎 A：TorrServer 磁力秒播 -->
      <div v-if="engine === 'torrent'" class="ow-body">
        <div class="ow-list-col">
          <div class="meta" style="font-size: 11.5px;">可用高清磁力源 ({{ torrResults.length }})</div>
          <div v-if="!torrResults.length" class="meta" style="padding: 12px 0;">
            {{ torrSearching ? '⏳ 正在跨站检索健康种源...' : '暂无匹配磁力源，可尝试去掉年份或用原名搜索' }}
          </div>
          <div
            v-for="(it, idx) in torrResults"
            :key="`${it.hash || it.title}-${idx}`"
            class="ow-res-item"
            :class="{ active: selectedTorrent === it }"
            @click="ow.selectTorrent(it)"
          >
            <div class="ow-item-title">
              <span v-if="idx === 0" class="tag" style="background: rgba(16,185,129,0.22); color: #34d399; font-size: 10px; margin-right: 4px;">推荐</span>
              {{ it.title }}
            </div>
            <div style="display: flex; gap: 4px; flex-wrap: wrap; margin-top: 4px;">
              <span v-if="it.resolution && it.resolution !== 'Unknown'" class="tag art" style="font-size: 10px;">{{ it.resolution }}</span>
              <span v-if="it.size" class="tag" style="font-size: 10px;">{{ it.size }}</span>
              <span class="tag" style="font-size: 10px; color: #34d399;">🌱 {{ it.seeders || 0 }}</span>
              <span v-if="it.source" class="tag" style="font-size: 10px;">{{ it.source }}</span>
            </div>
          </div>
        </div>

        <div class="ow-player-col">
          <div class="ow-stage">
            <div v-if="torrPreparing || (torrHash && !torrStreamSrc && !torrError)" class="meta">⏳ {{ torrStat || '正在连接 TorrServer 解析种子文件列表...' }} <template v-if="torrTotalPeers > 0">(Peers: {{ torrActivePeers }}/{{ torrTotalPeers }})</template></div>
            <div v-else-if="torrError" class="ow-err">
              <div style="color: var(--danger); font-weight: 600;">⚠️ {{ torrError }}</div>
              <button v-if="selectedTorrent" class="btn-sm primary" @click="ow.selectTorrent(selectedTorrent)">🔄 重试连接</button>
            </div>
            <video v-else-if="torrStreamSrc" :key="torrStreamSrc" class="ow-video" :src="torrStreamSrc" controls autoplay playsinline @error="ow.handleTorrVideoError" />
            <div v-else class="meta">👈 点击左侧任意磁力片源即可直接免下载在线观看</div>
          </div>

          <div v-if="torrHash" class="ow-torr-bar">
            <div class="ow-torr-stats">
              <span class="tag art">{{ torrStat || '流媒体就绪' }}</span>
              <span class="tag">Peers: {{ torrActivePeers }}/{{ torrTotalPeers }}</span>
              <span class="tag" style="color: #34d399;">⬇️ {{ fmtWatchBytes(torrSpeed) }}/s</span>
              <span v-if="torrTotal > 0" class="tag">缓存 {{ fmtWatchBytes(torrLoaded) }} / {{ fmtWatchBytes(torrTotal) }}</span>
            </div>
            <div style="display: flex; gap: 6px; align-items: center; flex-wrap: wrap;">
              <button class="btn-sm" :class="{ primary: torrMode === 'direct' }" @click="torrMode = 'direct'">直连原画</button>
              <button class="btn-sm" :class="{ primary: torrMode === 'remux' }" @click="torrMode = 'remux'">转封装</button>
              <button class="btn-sm" :class="{ primary: torrMode === 'transcode' }" @click="torrMode = 'transcode'">兼容转码</button>
              <button class="btn-sm primary" :disabled="pushingQb" @click="ow.saveTorrentToQb">
                {{ pushingQb ? '⏳ 转存中...' : '📥 转存 qB 永久下载' }}
              </button>
              <label class="chk-lbl" style="font-size: 11px;"><input v-model="torrAutoDrop" type="checkbox" /> 关窗清缓存</label>
            </div>
          </div>

          <div v-if="torrVideoFiles.length > 1" style="display: flex; flex-direction: column; gap: 5px;">
            <div class="meta" style="font-size: 11.5px;">📂 种子内剧集/视频文件（点击切换播放，共 {{ torrVideoFiles.length }} 个）：</div>
            <div class="ow-ep-grid">
              <button v-for="f in torrVideoFiles" :key="f.id" class="btn-sm" :class="{ primary: torrFileIdx === f.id }" @click="ow.handleSelectTorrFile(f.id)">
                {{ f.name }} ({{ fmtWatchBytes(f.length) }})
              </button>
            </div>
          </div>
        </div>
      </div>

      <!-- 引擎 B：Kazumi 番剧直链 -->
      <div v-else class="ow-body">
        <div class="ow-list-col">
          <div class="meta" style="font-size: 11.5px;">直链规则结果 ({{ kazumiResults.length }})</div>
          <div v-if="!kazumiResults.length" class="meta" style="padding: 12px 0;">
            {{ kazumiSearching ? '⏳ 检索直链规则中...' : '直链站暂未收录，请点击上方「⚡ 磁力秒播」观看' }}
          </div>
          <div v-for="(it, idx) in kazumiResults" :key="`${it.rule_name}_${idx}`" class="ow-res-item" :class="{ active: selectedShow === it }" @click="ow.selectShow(it)">
            <div class="ow-item-title">{{ it.title }}</div>
            <div style="display: flex; gap: 4px; margin-top: 3px;">
              <span class="tag art" style="font-size: 10px;">{{ it.rule_name }}</span>
              <span class="tag" style="font-size: 10px;">{{ it.mode }}</span>
            </div>
          </div>
        </div>

        <div class="ow-player-col">
          <div class="ow-stage">
            <div v-if="resolving || chaptersLoading" class="meta">⏳ {{ chaptersLoading ? '正在提取在线线路与分集...' : '正在解析视频流地址...' }}</div>
            <div v-else-if="kazumiError" class="ow-err">
              <div style="color: var(--danger); font-weight: 600;">⚠️ {{ kazumiError }}</div>
              <div style="display: flex; gap: 8px; flex-wrap: wrap; justify-content: center;">
                <button v-if="torrResults.length" class="btn-sm primary" @click="ow.switchEngine('torrent')">⚡ 切换磁力秒播 ({{ torrResults.length }})</button>
                <a v-if="fallbackPageUrl" :href="fallbackPageUrl" target="_blank" rel="noopener" class="btn-sm" style="text-decoration: none;">🔗 打开原站</a>
              </div>
            </div>
            <video v-else-if="resolvedStream" ref="kazumiVideoRef" class="ow-video" controls autoplay playsinline />
            <div v-else class="meta">👈 从左侧选择番剧条目即可直链播放</div>
          </div>

          <div v-if="resolvedStream" style="display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap;">
            <span class="meta" style="font-size: 11.5px;">当前：{{ activeEp?.title }} · {{ resolvedStream.stream_type.toUpperCase() }}</span>
            <div style="display: flex; gap: 6px;">
              <button class="btn-sm" :class="{ primary: useRemux }" @click="ow.toggleRemux">🛡️ FFmpeg 兼容流</button>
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
              <button v-for="ep in currentEpisodes" :key="ep.index" class="btn-sm" :class="{ primary: activeEp?.url === ep.url }" @click="ow.playEpisode(ep)">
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
.ow-modal { max-width: 1100px; width: 96vw; max-height: 92vh; display: flex; flex-direction: column; gap: 10px; }
.ow-searchbar, .ow-tabs { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.ow-rule-box { background: var(--surface2); border: 1px solid var(--border); border-radius: 8px; padding: 10px; display: flex; flex-direction: column; gap: 8px; }
.ow-body { display: grid; grid-template-columns: 280px 1fr; gap: 12px; min-height: 380px; overflow: hidden; }
.ow-list-col { border-right: 1px solid var(--border); padding-right: 8px; overflow-y: auto; max-height: 64vh; display: flex; flex-direction: column; gap: 6px; }
.ow-res-item { padding: 7px 8px; border-radius: 7px; border: 1px solid var(--border); background: var(--surface2); cursor: pointer; }
.ow-res-item.active, .ow-res-item:hover { border-color: var(--brand); }
.ow-item-title { font-size: 12px; font-weight: 600; color: var(--ui-text-bright); line-height: 1.35; word-break: break-word; }
.ow-player-col { display: flex; flex-direction: column; gap: 8px; overflow-y: auto; max-height: 64vh; }
.ow-stage { width: 100%; aspect-ratio: 16 / 9; min-height: 220px; background: #000; border-radius: 8px; display: flex; align-items: center; justify-content: center; overflow: hidden; padding: 10px; }
.ow-video { width: 100%; height: 100%; outline: none; background: #000; }
.ow-err { display: flex; flex-direction: column; gap: 10px; align-items: center; text-align: center; }
.ow-torr-bar { display: flex; flex-direction: column; gap: 6px; padding: 8px 10px; border-radius: 8px; background: var(--surface2); border: 1px solid var(--border); }
.ow-torr-stats { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; font-size: 11.5px; }
.ow-ep-grid { display: flex; flex-wrap: wrap; gap: 6px; max-height: 140px; overflow-y: auto; }
@media (max-width: 760px) { .ow-body { grid-template-columns: 1fr; } .ow-list-col { border-right: none; border-bottom: 1px solid var(--border); padding-bottom: 8px; max-height: 180px; } }
</style>

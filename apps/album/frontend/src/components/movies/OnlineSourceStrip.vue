<script setup lang="ts">
import { computed, ref } from 'vue';
import { hubApi } from '@/api/hubApi';
import { useToast } from '@/composables/useToast';
import { fmtOnlineBytes, useOnlineCinema } from '@/domains/cinema/composables/useOnlineCinema';
import type { MovieItem } from '@/types';

const props = defineProps<{
  movie: MovieItem;
}>();

const emit = defineEmits<{
  (e: 'switch-local', localMovie: MovieItem): void;
}>();

const { showToast } = useToast();
const online = useOnlineCinema();
const dl = online.dlBridge;

const isAnime = computed(() => props.movie.online_meta?.mediaType === 'anime');
const infobox = computed(() => props.movie.online_meta?.infobox || []);
const subSource = ref<'acgnx' | 'mikan' | 'nyaa' | 'dmhy'>('acgnx');

const showRuleMgr = ref(false);
const syncIndexUrl = ref('');
const syncNamesText = ref('');
const jsonImportText = ref('');
const ruleBusy = ref(false);

const enabledRuleCount = computed(() => online.rules.value.filter((r) => r.enabled).length);

async function handleSyncRules() {
  const u = syncIndexUrl.value.trim();
  if (!u) return showToast('请先填入 Kazumi 规则仓库 index.json 地址', 'warn');
  const names = syncNamesText.value.split(/[,，\s]+/).map((s) => s.trim()).filter(Boolean);
  ruleBusy.value = true;
  try {
    const res = await hubApi.hubOnlineSyncRules({ index_url: u, names: names.length ? names : undefined, limit: 8 });
    showToast(`已同步 ${res.synced_names?.length || 0} 条规则`, 'ok');
    await online.loadRules();
    showRuleMgr.value = false;
  } catch (err: any) {
    showToast('同步规则失败: ' + err.message, 'error');
  } finally {
    ruleBusy.value = false;
  }
}

async function handleImportJson() {
  const txt = jsonImportText.value.trim();
  if (!txt) return showToast('请先粘贴 Kazumi JSON 规则', 'warn');
  ruleBusy.value = true;
  try {
    const res = await hubApi.hubOnlineImportRules(txt);
    showToast(`已导入：新增 ${res.added} 条，更新 ${res.updated} 条`, 'ok');
    jsonImportText.value = '';
    await online.loadRules();
  } catch (err: any) {
    showToast('导入失败: ' + err.message, 'error');
  } finally {
    ruleBusy.value = false;
  }
}

async function toggleRule(r: any) {
  try { await hubApi.hubOnlineToggleRule(r.name, !r.enabled); await online.loadRules(); } catch {}
}
async function deleteRule(r: any) {
  try { await hubApi.hubOnlineDeleteRule(r.name); await online.loadRules(); } catch {}
}
</script>

<template>
  <section class="oss-panel">
    <!-- 制作信息 / Bangumi Infobox（仅番剧详情显示） -->
    <div v-if="infobox.length" class="oss-infobox">
      <div v-for="row in infobox" :key="row.key" class="oss-ib-item">
        <span class="oss-ib-k">{{ row.key }}</span>
        <span class="oss-ib-v">{{ row.value }}</span>
      </div>
    </div>

    <!-- 顶部栏：订阅/下载动作 + 双引擎切换 + 搜源框 -->
    <div class="oss-row">
      <div class="oss-tabs">
        <button class="btn-sm" :class="{ primary: online.engine.value === 'torrent' }" @click="online.switchEngine('torrent')">
          ⚡ 磁力秒播 ({{ online.torrResults.value.length }})
        </button>
        <button v-if="isAnime" class="btn-sm" :class="{ primary: online.engine.value === 'kazumi' }" @click="online.switchEngine('kazumi')">
          📺 番剧直链 ({{ online.kazumiResults.value.length }})
        </button>
        <button v-if="isAnime" class="btn-sm" @click="showRuleMgr = !showRuleMgr; online.loadRules()">
          ⚙️ 规则 ({{ enabledRuleCount }})
        </button>
      </div>

      <div class="oss-search">
        <input
          v-model="online.searchQuery.value"
          type="text"
          placeholder="换关键词重搜在线源..."
          @keyup.enter="online.searchSources()"
        />
        <button
          v-if="movie.original_title && movie.original_title !== online.searchQuery.value"
          class="btn-sm"
          title="使用原外文片名重新搜源"
          @click="online.searchSources(movie.original_title)"
        >
          🔤 原名搜
        </button>
        <button class="btn-sm primary" :disabled="online.loadingSources.value" @click="online.searchSources()">
          {{ online.loadingSources.value ? '⏳ 搜源中...' : '🔍 搜源' }}
        </button>
      </div>

      <div class="oss-dl-actions">
        <template v-if="isAnime">
          <select v-if="!movie.online_meta?.subscribed" v-model="subSource" style="padding: 4px 6px; font-size: 12px;">
            <option value="acgnx">🐉 ACGNX</option>
            <option value="mikan">🍊 Mikan</option>
            <option value="nyaa">🐱 Nyaa</option>
            <option value="dmhy">🍥 DMHY</option>
          </select>
          <button
            class="btn-sm"
            :class="movie.online_meta?.subscribed ? '' : 'primary'"
            :disabled="movie.online_meta?.subscribed || online.subscribing.value"
            @click="online.subscribeCurrentAnime(subSource)"
          >
            {{ movie.online_meta?.subscribed ? '✅ 已订阅追番' : online.subscribing.value ? '⏳ 订阅中...' : '🌸 订阅追番下载' }}
          </button>
        </template>
        <button
          v-if="online.torrResults.value.length"
          class="btn-sm"
          :class="{ primary: !isAnime }"
          :disabled="online.pushingQb.value"
          @click="online.saveCurrentToQb()"
        >
          {{ online.pushingQb.value ? '⏳ 推送中...' : '📥 推送 qB 下载' }}
        </button>
        <a v-if="movie.online_meta?.bgmUrl" :href="movie.online_meta.bgmUrl" target="_blank" rel="noopener" class="btn-sm" style="text-decoration: none;">
          🔗 Bangumi
        </a>
      </div>
    </div>

    <!-- 边下边看实时下载进度与自动切本地条 -->
    <div v-if="dl.dlActive.value" class="oss-dl-bar">
      <div class="oss-dl-head">
        <span v-if="dl.dlStatus.value === 'ready'" style="color: #34d399; font-weight: 600;">
          ✅ 本地已下载并归档入库！
        </span>
        <span v-else-if="dl.dlStatus.value === 'archiving'" style="color: var(--brand); font-weight: 600;">
          📦 下载完成，正在重命名归档入库...
        </span>
        <span v-else style="color: var(--ui-text-bright); font-weight: 600;">
          ⬇️ {{ dl.dlClient.value || 'qB' }} 下载中 {{ dl.dlProgress.value }}%
          <template v-if="dl.dlSpeedStr.value"> · {{ dl.dlSpeedStr.value }}</template>
          <template v-if="dl.dlEtaStr.value"> · 剩余 {{ dl.dlEtaStr.value }}</template>
        </span>
        <div style="display: flex; gap: 8px; align-items: center;">
          <label v-if="dl.dlStatus.value !== 'ready'" class="chk-lbl" style="font-size: 11.5px;">
            <input :checked="dl.autoSwitchToLocal.value" type="checkbox" @change="dl.setAutoSwitchToLocal(($event.target as HTMLInputElement).checked)" />
            <span>下完自动切本地</span>
          </label>
          <button
            v-if="dl.readyLocalMovie.value"
            class="btn-sm primary"
            @click="emit('switch-local', dl.readyLocalMovie.value!)"
          >
            🎬 立即切本地原画
          </button>
        </div>
      </div>
      <div class="oss-dl-track"><span :style="{ width: `${dl.dlProgress.value}%` }"></span></div>
    </div>

    <!-- 规则管理折叠区 -->
    <div v-if="showRuleMgr && isAnime" class="oss-rule-mgr">
      <div style="display: flex; gap: 6px; flex-wrap: wrap;">
        <input v-model="syncIndexUrl" type="text" placeholder="Kazumi index.json 地址" style="flex: 2; min-width: 200px;" />
        <input v-model="syncNamesText" type="text" placeholder="可选规则名，逗号分隔" style="flex: 1; min-width: 130px;" />
        <button class="btn-sm primary" :disabled="ruleBusy" @click="handleSyncRules">🔄 同步</button>
      </div>
      <div style="display: flex; gap: 6px;">
        <input v-model="jsonImportText" type="text" placeholder="或粘贴单条/批量 Kazumi JSON" style="flex: 1;" />
        <button class="btn-sm" :disabled="ruleBusy" @click="handleImportJson">📥 导入</button>
      </div>
      <div v-if="online.rules.value.length" style="display: flex; gap: 6px; flex-wrap: wrap;">
        <span v-for="r in online.rules.value" :key="r.name" class="tag" :style="r.enabled ? 'border-color: var(--brand); color: var(--brand);' : 'opacity: 0.5;'">
          <span style="cursor: pointer;" @click="toggleRule(r)">{{ r.enabled ? '✓' : '○' }} {{ r.name }}</span>
          <button style="background: none; border: none; color: inherit; cursor: pointer; padding: 0 0 0 4px;" @click="deleteRule(r)">✕</button>
        </span>
      </div>
    </div>

    <!-- 当前引擎的片源/线路选择条 -->
    <div v-if="online.loadingSources.value" class="oss-status">⏳ 正在检索可用在线片源与剧集列表...</div>

    <template v-else-if="online.engine.value === 'kazumi'">
      <div v-if="online.kazumiResults.value.length" class="oss-chip-row">
        <span class="oss-lbl">站源：</span>
        <button
          v-for="(it, i) in online.kazumiResults.value.slice(0, 8)"
          :key="`${it.rule_name}-${i}`"
          class="btn-sm"
          :class="{ primary: online.selectedShow.value === it }"
          @click="online.selectKazumiShow(it)"
        >
          {{ it.rule_name }} · {{ it.title }}
        </button>
      </div>
      <div v-if="online.roads.value.length > 1" class="oss-chip-row">
        <span class="oss-lbl">线路：</span>
        <button
          v-for="(rd, rIdx) in online.roads.value"
          :key="rIdx"
          class="btn-sm"
          :class="{ primary: online.activeRoadIdx.value === rIdx }"
          @click="online.applyKazumiRoadVideos(rIdx)"
        >
          {{ rd.name }} ({{ rd.episodes.length }}集)
        </button>
      </div>
      <div v-if="online.kazumiError.value" class="oss-status warn">⚠️ {{ online.kazumiError.value }}</div>
      <div v-else-if="!online.kazumiResults.value.length" class="oss-status">直链站暂未收录，可切换「⚡ 磁力秒播」观看高清源</div>
    </template>

    <template v-else>
      <div v-if="online.torrResults.value.length" class="oss-torr-list">
        <button
          v-for="(it, idx) in online.torrResults.value.slice(0, 8)"
          :key="`${it.hash || it.title}-${idx}`"
          class="oss-torr-chip"
          :class="{ active: online.selectedTorrent.value === it }"
          :title="it.title"
          @click="online.selectTorrent(it)"
        >
          <span v-if="idx === 0" class="oss-rec">推荐</span>
          <span class="oss-torr-name">{{ it.title }}</span>
          <span class="oss-torr-meta">
            {{ it.resolution && it.resolution !== 'Unknown' ? it.resolution + ' · ' : '' }}{{ it.size || '' }} · 🌱{{ it.seeders || 0 }}
          </span>
        </button>
      </div>
      <div v-if="online.torrPreparing.value || (online.torrHash.value && !movie.videos.length && !online.torrError.value)" class="oss-status">
        ⏳ {{ online.torrStat.value || '正在连接 NAS TorrServer 解析种子文件列表...' }}
        <template v-if="online.torrTotalPeers.value > 0"> · Peers {{ online.torrActivePeers.value }}/{{ online.torrTotalPeers.value }} · {{ fmtOnlineBytes(online.torrSpeed.value) }}/s</template>
      </div>
      <div v-else-if="online.torrError.value" class="oss-status warn">⚠️ {{ online.torrError.value }}</div>
      <div v-else-if="!online.torrResults.value.length" class="oss-status">暂未检索到磁力片源，可尝试改用原名或简化片名重搜</div>
      <div v-else-if="online.torrHash.value" class="oss-status ok">
        ✅ TorrServer 已就绪（Peers {{ online.torrActivePeers.value }}/{{ online.torrTotalPeers.value }} · {{ fmtOnlineBytes(online.torrSpeed.value) }}/s），下方选集可直接点击播放
      </div>
    </template>
  </section>
</template>

<style scoped>
.oss-panel {
  display: flex; flex-direction: column; gap: 10px; padding: 14px 16px;
  border-radius: var(--radius-lg); background: var(--bg-surface); border: 1px solid var(--border-subtle);
}
.oss-infobox {
  display: grid; grid-template-columns: repeat(auto-fill, minmax(190px, 1fr)); gap: 5px 14px;
  padding-bottom: 10px; border-bottom: 1px solid var(--border-subtle); font-size: 12px;
}
.oss-ib-item { display: flex; gap: 6px; min-width: 0; }
.oss-ib-k { color: var(--muted); flex-shrink: 0; }
.oss-ib-v { color: var(--ui-text-soft); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.oss-row { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; justify-content: space-between; }
.oss-tabs, .oss-search, .oss-dl-actions, .oss-chip-row { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.oss-search { flex: 1; min-width: 220px; }
.oss-search input { flex: 1; min-width: 140px; }
.oss-rule-mgr { display: flex; flex-direction: column; gap: 6px; padding: 8px 10px; border-radius: 8px; background: var(--bg-sunken); border: 1px solid var(--border-subtle); }
.oss-lbl { font-size: 12px; color: var(--muted); }
.oss-torr-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 6px; max-height: 150px; overflow-y: auto; }
.oss-torr-chip {
  text-align: left; padding: 7px 9px; border-radius: 8px; border: 1px solid var(--border-subtle);
  background: var(--bg-sunken); color: var(--fg-default); display: flex; flex-direction: column; gap: 3px; cursor: pointer;
}
.oss-torr-chip.active, .oss-torr-chip:hover { border-color: var(--brand); }
.oss-torr-name { font-size: 12px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.oss-torr-meta { font-size: 11px; color: var(--muted); }
.oss-rec { display: inline-block; width: fit-content; font-size: 10px; padding: 1px 5px; border-radius: 4px; background: rgba(16,185,129,0.2); color: #34d399; }
.oss-status { font-size: 12px; color: var(--muted); }
.oss-status.warn { color: #fca5a5; }
.oss-status.ok { color: #34d399; }
.oss-dl-bar {
  display: flex; flex-direction: column; gap: 6px; padding: 8px 10px;
  border-radius: 8px; background: rgba(14, 165, 233, 0.1); border: 1px solid rgba(56, 189, 248, 0.35);
}
.oss-dl-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; font-size: 12px; }
.oss-dl-track { height: 5px; border-radius: 999px; background: rgba(255,255,255,0.12); overflow: hidden; }
.oss-dl-track > span { display: block; height: 100%; background: linear-gradient(90deg, #38bdf8, #34d399); transition: width 0.4s ease; }
</style>

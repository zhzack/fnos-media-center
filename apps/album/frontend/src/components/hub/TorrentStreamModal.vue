<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue';
import { hubApi } from '../../api/hubApi';
import { useToast } from '../../composables/useToast';

const props = defineProps<{
  visible: boolean;
  magnet: string;
  torrentUrl?: string;
  title: string;
  poster?: string;
  saveDir?: string;
  qbCategory?: string;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'saved-to-qb'): void;
}>();

const { showToast } = useToast();

type StreamMode = 'direct' | 'remux' | 'transcode';

interface TorrFile {
  id: number;
  path: string;
  name: string;
  length: number;
  is_video: boolean;
  suggested_transcode: boolean;
}

const loading = ref(false);
const errorMsg = ref('');
const infoHash = ref('');
const statText = ref('');
const activePeers = ref(0);
const totalPeers = ref(0);
const dlSpeed = ref(0);
const loadedSize = ref(0);
const torrentSize = ref(0);
const files = ref<TorrFile[]>([]);
const selectedIndex = ref(1);
const streamMode = ref<StreamMode>('direct');
const autoDropOnClose = ref(true);
const pushingQb = ref(false);
const fallbackNotified = ref(false);

let pollTimer: number | null = null;

function stopPoll() {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
}

function fmtBytes(n: number): string {
  if (!n || n <= 0) return '0 B';
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 * 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  return `${(n / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

const videoFiles = computed(() => {
  const vids = files.value.filter((f) => f.is_video);
  return vids.length ? vids : files.value;
});

const activeFile = computed(() => files.value.find((f) => f.id === selectedIndex.value) || null);

const streamSrc = computed(() => {
  if (!props.visible || !infoHash.value || !files.value.length) return '';
  return hubApi.resolveTorrServerStreamUrl({
    hash: infoHash.value,
    index: selectedIndex.value,
    remux: streamMode.value === 'remux' || streamMode.value === 'transcode',
    transcode_video: streamMode.value === 'transcode',
  });
});

function applyTorrInfo(res: any, pickDefaultFile = false) {
  if (res.hash) infoHash.value = String(res.hash);
  statText.value = String(res.stat_string || '');
  activePeers.value = Number(res.active_peers || 0);
  totalPeers.value = Number(res.total_peers || 0);
  dlSpeed.value = Number(res.download_speed || 0);
  loadedSize.value = Number(res.loaded_size || 0);
  torrentSize.value = Number(res.torrent_size || 0);
  if (Array.isArray(res.files) && res.files.length) {
    const firstLoad = !files.value.length;
    files.value = res.files;
    if (pickDefaultFile || firstLoad) {
      const defId = Number(res.default_file_index || res.files[0].id || 1);
      selectedIndex.value = defId;
      const picked = res.files.find((f: TorrFile) => f.id === defId);
      streamMode.value = picked?.suggested_transcode ? 'transcode' : 'direct';
    }
  }
}

async function refreshStats() {
  if (!infoHash.value) return;
  try {
    const res = await hubApi.hubTorrServerInfo(infoHash.value);
    applyTorrInfo(res, false);
  } catch {}
}

async function initStream() {
  stopPoll();
  errorMsg.value = '';
  infoHash.value = '';
  files.value = [];
  statText.value = '正在连接 TorrServer 解析种子元数据...';
  fallbackNotified.value = false;
  loading.value = true;
  try {
    const res = await hubApi.hubTorrServerPrepare({
      magnet: props.magnet,
      torrent_url: props.torrentUrl,
      title: props.title,
      poster: props.poster,
    });
    applyTorrInfo(res, true);
    pollTimer = window.setInterval(refreshStats, 2000);
  } catch (err: any) {
    errorMsg.value = err?.message || '启动边下边播失败，请确认 NAS TorrServer 已启动';
  } finally {
    loading.value = false;
  }
}

function handleVideoError() {
  if (!streamSrc.value) return;
  if (streamMode.value === 'direct') {
    streamMode.value = 'transcode';
    if (!fallbackNotified.value) {
      fallbackNotified.value = true;
      showToast('检测到浏览器不原生支持当前封装/编码，已自动切换 H.264/AAC 兼容转码流', 'info', 4000);
    }
  } else if (streamMode.value === 'remux') {
    streamMode.value = 'transcode';
  }
}

function handleSelectFile(fid: number) {
  selectedIndex.value = fid;
  const f = files.value.find((x) => x.id === fid);
  if (f?.suggested_transcode && streamMode.value === 'direct') {
    streamMode.value = 'transcode';
  }
}

async function handleSaveToQb() {
  const link = props.magnet || props.torrentUrl || '';
  if (!link) return;
  pushingQb.value = true;
  try {
    const res = await hubApi.hubQbPush({
      magnets: [link],
      savepath: props.saveDir || undefined,
      category: props.qbCategory || 'Movie',
    });
    if (!res.success) throw new Error(res.error || '推送失败');
    autoDropOnClose.value = false;
    showToast('📥 已转存到 qBittorrent 永久下载队列', 'ok');
    emit('saved-to-qb');
  } catch (err: any) {
    showToast('转存 qBittorrent 失败: ' + err.message, 'error');
  } finally {
    pushingQb.value = false;
  }
}

function cleanupAndClose() {
  stopPoll();
  if (autoDropOnClose.value && infoHash.value) {
    void hubApi.hubTorrServerDrop(infoHash.value).catch(() => {});
  }
  emit('close');
}

watch(
  () => [props.visible, props.magnet, props.torrentUrl] as const,
  ([vis]) => {
    if (vis) {
      autoDropOnClose.value = true;
      void initStream();
    } else {
      stopPoll();
    }
  },
  { immediate: true }
);

onUnmounted(() => {
  stopPoll();
  if (props.visible && autoDropOnClose.value && infoHash.value) {
    void hubApi.hubTorrServerDrop(infoHash.value).catch(() => {});
  }
});
</script>

<template>
  <div v-if="visible" class="modal-backdrop" @click.self="cleanupAndClose">
    <div class="modal-box ts-modal">
      <div class="modal-header">
        <span style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
          ⚡ 种子边下边播 · {{ title }}
        </span>
        <button class="modal-close" @click="cleanupAndClose">✕</button>
      </div>

      <div class="ts-toolbar">
        <div v-if="videoFiles.length > 1" style="display: flex; align-items: center; gap: 6px; flex: 1; min-width: 200px;">
          <span class="meta">选集:</span>
          <select
            :value="selectedIndex"
            style="flex: 1; max-width: 360px;"
            @change="handleSelectFile(Number(($event.target as HTMLSelectElement).value))"
          >
            <option v-for="f in videoFiles" :key="f.id" :value="f.id">
              {{ f.name }} ({{ fmtBytes(f.length) }})
            </option>
          </select>
        </div>
        <div v-else-if="activeFile" class="meta" style="flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
          🎞 {{ activeFile.name }} ({{ fmtBytes(activeFile.length) }})
        </div>

        <div class="ts-mode-group">
          <button class="btn-sm" :class="{ primary: streamMode === 'direct' }" @click="streamMode = 'direct'">
            ⚡ 原画直通
          </button>
          <button class="btn-sm" :class="{ primary: streamMode === 'remux' }" @click="streamMode = 'remux'">
            🔄 音频转封装
          </button>
          <button class="btn-sm" :class="{ primary: streamMode === 'transcode' }" @click="streamMode = 'transcode'">
            🛡️ 兼容转码
          </button>
        </div>
      </div>

      <div class="ts-stage">
        <div v-if="errorMsg" class="ts-state-box">
          <div style="color: var(--danger); font-weight: 600;">❌ {{ errorMsg }}</div>
          <button class="btn-sm primary" @click="initStream">🔄 重试解析</button>
        </div>
        <div v-else-if="loading || !streamSrc" class="ts-state-box">
          <div class="meta">⏳ {{ statText || '正在连接节点获取视频文件列表...' }}</div>
          <div class="meta" style="font-size: 11px;">节点: {{ activePeers }} / {{ totalPeers }} · 下行 {{ fmtBytes(dlSpeed) }}/s</div>
        </div>
        <video
          v-else
          :key="streamSrc"
          class="ts-video"
          :src="streamSrc"
          controls
          autoplay
          playsinline
          @error="handleVideoError"
        />
      </div>

      <div class="ts-footer">
        <div class="meta" style="display: flex; gap: 10px; flex-wrap: wrap; align-items: center;">
          <span>{{ statText || '已就绪' }}</span>
          <span>🌐 节点 {{ activePeers }}/{{ totalPeers }}</span>
          <span>⬇️ {{ fmtBytes(dlSpeed) }}/s</span>
          <span v-if="torrentSize > 0">💾 已缓冲 {{ fmtBytes(loadedSize) }} / {{ fmtBytes(torrentSize) }}</span>
        </div>
        <div style="display: flex; gap: 10px; align-items: center; flex-wrap: wrap;">
          <label class="chk-lbl" style="font-size: 12px;">
            <input v-model="autoDropOnClose" type="checkbox" />
            <span>关闭自动清缓存</span>
          </label>
          <button class="btn-sm" :disabled="pushingQb || (!magnet && !torrentUrl)" @click="handleSaveToQb">
            {{ pushingQb ? '⏳ 转存中...' : '📥 转存 qB 永久下载' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.ts-modal { max-width: 960px; width: 95vw; display: flex; flex-direction: column; gap: 10px; }
.ts-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.ts-mode-group { display: flex; gap: 6px; flex-wrap: wrap; }
.ts-stage {
  position: relative; width: 100%; aspect-ratio: 16 / 9; min-height: 260px;
  background: #000; border-radius: 8px; overflow: hidden;
  display: flex; align-items: center; justify-content: center;
}
.ts-video { width: 100%; height: 100%; max-height: 68vh; outline: none; background: #000; }
.ts-state-box { display: flex; flex-direction: column; gap: 10px; align-items: center; padding: 24px; text-align: center; }
.ts-footer {
  display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap;
  border-top: 1px solid var(--border); padding-top: 8px;
}
</style>

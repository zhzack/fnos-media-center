<script setup lang="ts">
import type { Ref } from 'vue';

/** The online / corrupt-file state panels that cover the stage before (or
 *  instead of) a playable stream. Extracted so the player page can host the
 *  split view without growing past its line budget. */
const props = defineProps<{
  isOnline: boolean;
  streamSrc: string;
  corruptError: string;
  online: {
    isBusy: Ref<boolean>;
    engine: Ref<string>;
    kazumiError: Ref<string>;
    torrError: Ref<string>;
    torrHash: Ref<string>;
    torrStat: Ref<string>;
    torrActivePeers: Ref<number>;
    torrTotalPeers: Ref<number>;
    torrSpeed: Ref<number>;
    torrResults: Ref<unknown[]>;
    fallbackPageUrl: Ref<string>;
    switchEngine: (engine: string) => void;
  };
}>();

const emit = defineEmits<{
  (e: 'back-detail'): void;
  (e: 'online-fallback'): void;
}>();

function fmtSpeed(bytes: number): string {
  if (!bytes || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB'];
  const idx = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  return `${(bytes / 1024 ** idx).toFixed(idx === 0 ? 0 : 1)} ${units[idx]}`;
}
</script>

<template>
  <div v-if="!props.isOnline && props.corruptError" class="mpp-online-overlay">
    <div style="color: #fca5a5; font-weight: 600; max-width: 560px">⚠️ {{ props.corruptError }}</div>
    <div style="font-size: 12px; color: var(--muted)">
      可在详情页「更多操作」中删除残缺文件并重新下载，或直接改用在线播放：
    </div>
    <div style="display: flex; gap: 8px; flex-wrap: wrap; justify-content: center">
      <button class="btn-sm primary" @click="emit('online-fallback')">🌐 改用在线播放 / 重新寻源</button>
      <button class="btn-sm" @click="emit('back-detail')">← 返回详情页管理文件</button>
    </div>
  </div>
  <div v-else class="mpp-online-overlay">
    <template
      v-if="
        props.online.isBusy.value ||
        (props.online.engine.value === 'torrent' && props.online.torrHash.value && !props.online.torrError.value)
      "
    >
      <div>
        ⏳
        {{
          props.online.engine.value === 'kazumi'
            ? '正在解析在线直链视频流...'
            : props.online.torrStat.value || '正在连接 NAS TorrServer 解析种子文件列表...'
        }}
      </div>
      <div v-if="props.online.torrTotalPeers.value > 0" style="font-size: 12px; color: var(--muted)">
        Peers: {{ props.online.torrActivePeers.value }}/{{ props.online.torrTotalPeers.value }} ·
        {{ fmtSpeed(props.online.torrSpeed.value) }}/s
      </div>
    </template>
    <template v-else-if="props.online.kazumiError.value || props.online.torrError.value">
      <div style="color: #fca5a5">
        ⚠️ {{ props.online.engine.value === 'kazumi' ? props.online.kazumiError.value : props.online.torrError.value }}
      </div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap; justify-content: center">
        <button
          v-if="props.online.engine.value === 'kazumi' && props.online.torrResults.value.length"
          class="btn-sm primary"
          @click="props.online.switchEngine('torrent')"
        >
          ⚡ 切换磁力秒播 ({{ props.online.torrResults.value.length }})
        </button>
        <button class="btn-sm" @click="emit('back-detail')">← 返回详情页换源</button>
        <a
          v-if="props.online.fallbackPageUrl.value"
          :href="props.online.fallbackPageUrl.value"
          target="_blank"
          rel="noopener"
          class="btn-sm"
          style="text-decoration: none"
        >
          🔗 打开原站
        </a>
      </div>
    </template>
    <template v-else>
      <div>暂无可用在线片源</div>
      <button class="btn-sm primary" @click="emit('back-detail')">← 返回详情页搜源</button>
    </template>
  </div>
</template>

<style scoped>
.mpp-online-overlay {
  width: 100%;
  aspect-ratio: 16 / 9;
  background: #070b14;
  border-radius: 10px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 20px;
  text-align: center;
  color: var(--ui-text-soft);
  font-size: 13.5px;
}
</style>

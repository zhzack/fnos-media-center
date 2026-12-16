<script setup lang="ts">
import { computed, ref } from 'vue';
import type { OnlineSubtitleCandidate, SubtitleMeta, SubtitleTrack } from '../../types';
import PlayerSubtitleSearch from './PlayerSubtitleSearch.vue';
import { subtitleLabel } from './playerUtils';

export type PlayerSettingsTab = 'stream' | 'audio' | 'subtitle' | 'channel' | 'hdr' | 'image' | 'more';

const props = defineProps<{
  open: boolean;
  shifted: boolean;
  tab: PlayerSettingsTab;
  subtitles: SubtitleTrack[];
  selectedSubPath: string;
  subSize: 'sm' | 'md' | 'lg';
  subtitleOffset: number;
  audioTracks: { index: number; label: string; enabled: boolean }[];
  videoInfo: { width: number; height: number };
  bufferHealthy: boolean;
  volume: number;
  muted: boolean;
  titleText: string;
  hdrTags: string[];
  rotationDeg: number;
  mirrorH: boolean;
  aspectMode: 'default' | '16:9' | '4:3' | 'stretch';
  loopEnabled: boolean;
  autoHideFullscreenControls: boolean;
  subtitleMeta?: SubtitleMeta | null;
  onlineSubAutoMatching?: boolean;
  onlineSubSearching?: boolean;
  onlineSubDownloadingUrl?: string;
  onlineSubResults?: OnlineSubtitleCandidate[];
  onlineSubError?: string;
  onlineSubQuery?: string;
  markedHardsub?: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'update:tab', tab: PlayerSettingsTab): void;
  (e: 'update:selectedSubPath', path: string): void;
  (e: 'update:subSize', size: 'sm' | 'md' | 'lg'): void;
  (e: 'adjust-sub-offset', delta: number): void;
  (e: 'reset-sub-offset'): void;
  (e: 'pick-sub-file'): void;
  (e: 'update:onlineSubQuery', val: string): void;
  (e: 'search-online-sub', customQuery?: string): void;
  (e: 'mount-online-sub', cand: OnlineSubtitleCandidate): void;
  (e: 'toggle-hardsub'): void;
  (e: 'select-audio-track', idx: number): void;
  (e: 'volume-input', ev: Event): void;
  (e: 'toggle-mute'): void;
  (e: 'rotate'): void;
  (e: 'toggle-mirror'): void;
  (e: 'update:aspectMode', mode: 'default' | '16:9' | '4:3' | 'stretch'): void;
  (e: 'toggle-loop'): void;
  (e: 'toggle-auto-hide'): void;
  (e: 'capture-frame'): void;
  (e: 'show-shortcut-help'): void;
}>();

const subtitleAdjustOpen = ref(false);
const subtitleSearchOpen = ref(false);
const subtitleAddOpen = ref(false);
const subSizeOptions = ['sm', 'md', 'lg'] as const;
const aspectOptions = ['default', '16:9', '4:3', 'stretch'] as const;
const settingsTabs: { id: PlayerSettingsTab; label: string }[] = [
  { id: 'stream', label: '码流' }, { id: 'audio', label: '音轨' }, { id: 'subtitle', label: '字幕' },
  { id: 'channel', label: '声道' }, { id: 'hdr', label: 'HDR/杜比' }, { id: 'image', label: '图像' }, { id: 'more', label: '更多' },
];
const currentTabLabel = computed(() => settingsTabs.find((t) => t.id === props.tab)?.label || '设置');
function toggleOnlineSubSearch() {
  subtitleSearchOpen.value = !subtitleSearchOpen.value;
  if (subtitleSearchOpen.value && !(props.onlineSubResults?.length) && !props.onlineSubSearching) {
    emit('search-online-sub');
  }
}
</script>

<template>
  <div
    v-if="open"
    class="pvp-settings-panel"
    :class="{ 'pvp-settings-shifted': shifted }"
    @click.stop
    @mousedown.stop
  >
    <div class="pvp-settings-tabs">
      <button
        v-for="t in settingsTabs"
        :key="t.id"
        :class="{ active: tab === t.id }"
        @click="emit('update:tab', t.id)"
      >
        {{ t.label }}
      </button>
    </div>

    <div class="pvp-settings-main">
      <div class="pvp-settings-header">
        <strong>{{ currentTabLabel }}</strong>
        <button class="pvp-settings-x" @click="emit('close')">✕</button>
      </div>

      <div class="pvp-settings-content">
        <template v-if="tab === 'subtitle'">
          <div class="pvp-sub-actions">
            <button :class="{ active: subtitleAdjustOpen }" @click="subtitleAdjustOpen = !subtitleAdjustOpen">⚙ 调整字幕</button>
            <button :class="{ active: subtitleSearchOpen }" @click="toggleOnlineSubSearch">🔎 在线搜字幕</button>
            <button :class="{ active: subtitleAddOpen }" @click="subtitleAddOpen = !subtitleAddOpen">＋ 本地导入</button>
          </div>

          <div v-if="subtitleAdjustOpen" class="pvp-inline-box">
            <div class="pvp-inline-row">
              <span>字号</span>
              <button
                v-for="sz in subSizeOptions"
                :key="sz"
                :class="{ active: subSize === sz }"
                @click="emit('update:subSize', sz)"
              >
                {{ sz === 'sm' ? '小' : sz === 'lg' ? '大' : '中' }}
              </button>
            </div>
            <div class="pvp-inline-row">
              <span>时间偏移</span>
              <button @click="emit('adjust-sub-offset', -0.5)">-0.5s</button>
              <button @click="emit('adjust-sub-offset', 0.5)">+0.5s</button>
              <button v-if="subtitleOffset !== 0" @click="emit('reset-sub-offset')">归零 ({{ subtitleOffset }}s)</button>
              <span v-else style="color: var(--ui-faint);">{{ subtitleOffset }}s</span>
            </div>
          </div>

          <PlayerSubtitleSearch
            :meta="subtitleMeta ?? null" :auto-matching="Boolean(onlineSubAutoMatching)"
            :searching="Boolean(onlineSubSearching)" :downloading-url="onlineSubDownloadingUrl || ''"
            :results="onlineSubResults || []" :error="onlineSubError || ''"
            :query="onlineSubQuery || ''" :marked-hardsub="Boolean(markedHardsub)" :open="subtitleSearchOpen"
            @update:query="emit('update:onlineSubQuery', $event)" @search="emit('search-online-sub', $event)"
            @mount="emit('mount-online-sub', $event)" @toggle-hardsub="emit('toggle-hardsub')"
          />

          <div v-if="subtitleAddOpen" class="pvp-inline-box">
            <button class="pvp-upload-btn" @click="emit('pick-sub-file')">📂 选择本地 .vtt / .srt 字幕文件</button>
          </div>

          <div class="pvp-sub-list">
            <button class="pvp-sub-row" :class="{ selected: !selectedSubPath }" @click="emit('update:selectedSubPath', '')">
              <span class="pvp-radio" :class="{ on: !selectedSubPath }"></span>
              <span>关闭字幕</span>
            </button>
            <button v-for="s in subtitles" :key="s.path" class="pvp-sub-row" :class="{ selected: selectedSubPath === s.path }" @click="emit('update:selectedSubPath', s.path)">
              <span class="pvp-radio" :class="{ on: selectedSubPath === s.path }"></span>
              <span>{{ subtitleLabel(s) }}</span>
              <span class="pvp-sub-path">{{ s.name || s.path }}</span>
            </button>
            <div v-if="!subtitles.length" class="pvp-empty">当前未挂载本地字幕，点上方「🔎 在线搜字幕」自动匹配或「＋ 本地导入」</div>
          </div>
        </template>

        <template v-else-if="tab === 'audio'">
          <template v-if="audioTracks.length > 1">
            <div class="pvp-sub-hint">检测到 {{ audioTracks.length }} 条真实音轨，点击即可切换：</div>
            <button v-for="t in audioTracks" :key="t.index" class="pvp-sub-row" :class="{ selected: t.enabled }" @click="emit('select-audio-track', t.index)">
              <span class="pvp-radio" :class="{ on: t.enabled }"></span>
              <span>{{ t.label }}</span>
            </button>
          </template>
          <template v-else-if="audioTracks.length === 1">
            <div class="pvp-sub-row selected">
              <span class="pvp-radio on"></span>
              <span>{{ audioTracks[0].label }}</span>
              <span class="pvp-sub-path">单音轨</span>
            </div>
          </template>
          <div v-else class="pvp-empty">当前影片仅含默认单音轨（或音轨信息正在探测中）。</div>
        </template>

        <template v-else-if="tab === 'stream'">
          <div class="pvp-info-row"><span>直出原画</span><code>原始流直放 · 无二次压制</code></div>
          <div v-if="videoInfo.width" class="pvp-info-row"><span>分辨率</span><code>{{ videoInfo.width }} × {{ videoInfo.height }}</code></div>
          <div class="pvp-info-row"><span>缓冲状态</span><code>{{ bufferHealthy ? '就绪可拖拽' : '缓冲中' }}</code></div>
          <div class="pvp-info-row">
            <span>音量</span>
            <input
              type="range"
              min="0"
              max="100"
              :value="muted ? 0 : Math.round(volume * 100)"
              class="pvp-range"
              @input="emit('volume-input', $event)"
            />
            <code>{{ muted ? '静音' : Math.round(volume * 100) + '%' }}</code>
          </div>
          <div class="pvp-info-row"><span>文件名</span><code class="pvp-ellipsis">{{ titleText }}</code></div>
        </template>

        <template v-else-if="tab === 'channel'">
          <div class="pvp-info-row"><span>输出模式</span><code>立体声直通</code></div>
          <div class="pvp-info-row">
            <span>静音</span>
            <button :class="{ active: muted }" @click="emit('toggle-mute')">{{ muted ? '已静音' : '正常出声' }}</button>
          </div>
          <p class="pvp-hint">Web 播放器遵循系统默认多声道直通；如需源码透传 Atmos / DTS-HD，可配合外挂本地播放器。</p>
        </template>

        <template v-else-if="tab === 'hdr'">
          <div class="pvp-info-row">
            <span>片源标识</span>
            <code v-if="hdrTags.length">{{ hdrTags.join(' · ') }}</code>
            <code v-else>标准动态范围 (SDR)</code>
          </div>
          <p class="pvp-hint">直出原画不改写色域元数据，支持 HDR 的显示器 / 浏览器会自动直通色调映射。</p>
        </template>

        <template v-else-if="tab === 'image'">
          <div class="pvp-info-row"><span>旋转</span><button @click="emit('rotate')">↻ {{ rotationDeg }}°</button></div>
          <div class="pvp-info-row"><span>镜像</span><button :class="{ active: mirrorH }" @click="emit('toggle-mirror')">{{ mirrorH ? '已开启' : '已关闭' }}</button></div>
          <div class="pvp-info-row">
            <span>画面比例</span>
            <button
              v-for="mode in aspectOptions"
              :key="mode"
              :class="{ active: aspectMode === mode }"
              @click="emit('update:aspectMode', mode)"
            >
              {{ mode === 'default' ? '默认' : mode }}
            </button>
          </div>
        </template>

        <template v-else>
          <div class="pvp-info-row"><span>单文件循环</span><button :class="{ active: loopEnabled }" @click="emit('toggle-loop')">{{ loopEnabled ? '已开启' : '已关闭' }}</button></div>
          <div class="pvp-info-row">
            <span>全屏底栏</span>
            <button :class="{ active: autoHideFullscreenControls }" @click="emit('toggle-auto-hide')">
              {{ autoHideFullscreenControls ? '自动隐藏' : '常显' }}
            </button>
          </div>
          <div class="pvp-info-row"><span>截图</span><button @click="emit('capture-frame')">📸 截取当前帧</button></div>
          <div class="pvp-info-row"><span>快捷键</span><button @click="emit('show-shortcut-help')">⌨️ 查看说明</button></div>
          <div class="pvp-hint">字幕字号 T · 偏移 ,/. · 旋转 R · 截图 S · 上下集 PageUp/PageDown</div>
        </template>
      </div>
    </div>
  </div>
</template>

<style scoped>
.pvp-settings-panel {
  position: absolute;
  top: 12px;
  right: 12px;
  z-index: 35;
  width: min(460px, calc(100% - 24px));
  max-height: calc(100% - 88px);
  display: flex;
  background: rgba(12, 16, 24, 0.96);
  border: 1px solid var(--ui-border-strong);
  border-radius: 8px;
  box-shadow: 0 18px 45px rgba(0, 0, 0, 0.65);
  overflow: hidden;
  color: var(--ui-text);
  backdrop-filter: blur(8px);
  transition: right 0.16s ease;
}

.pvp-settings-panel.pvp-settings-shifted {
  right: calc(min(320px, 34vw) + 18px);
  max-width: calc(100% - min(320px, 34vw) - 30px);
}

.pvp-settings-tabs {
  width: 86px;
  flex-shrink: 0;
  background: rgba(0, 0, 0, 0.32);
  border-right: 1px solid var(--ui-border);
  display: flex;
  flex-direction: column;
  padding: 8px 0;
  overflow-y: auto;
}

.pvp-settings-tabs button {
  background: transparent;
  border: none;
  color: var(--ui-muted);
  text-align: center;
  padding: 9px 4px;
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
}

.pvp-settings-tabs button:hover {
  color: var(--ui-text);
}

.pvp-settings-tabs button.active {
  background: var(--ui-border);
  color: var(--ui-accent-soft);
  font-weight: 600;
}

.pvp-settings-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}

.pvp-settings-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 10px 14px;
  border-bottom: 1px solid var(--ui-border);
  font-size: 13px;
}

.pvp-settings-x {
  background: transparent;
  border: none;
  color: var(--ui-muted);
  cursor: pointer;
  font-size: 14px;
}

.pvp-settings-x:hover {
  color: var(--ui-text-bright);
}

.pvp-settings-content {
  padding: 10px 14px 14px;
  overflow-y: auto;
  font-size: 12px;
}

.pvp-sub-actions {
  display: flex;
  gap: 8px;
  margin-bottom: 8px;
}

.pvp-sub-actions button,
.pvp-inline-row button,
.pvp-info-row button,
.pvp-upload-btn {
  background: var(--ui-border);
  border: 1px solid var(--ui-border-strong);
  border-radius: 4px;
  color: var(--ui-text-soft);
  padding: 4px 9px;
  font-size: 12px;
  cursor: pointer;
}

.pvp-sub-actions button:hover,
.pvp-sub-actions button.active,
.pvp-inline-row button:hover,
.pvp-inline-row button.active,
.pvp-info-row button:hover,
.pvp-info-row button.active,
.pvp-upload-btn:hover {
  border-color: var(--ui-accent);
  color: var(--ui-accent-soft);
}

.pvp-inline-box {
  background: rgba(30, 41, 59, 0.5);
  border: 1px solid var(--ui-border);
  border-radius: 5px;
  padding: 8px;
  margin-bottom: 8px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.pvp-inline-row,
.pvp-info-row {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 28px;
}

.pvp-inline-row > span:first-child,
.pvp-info-row > span:first-child {
  width: 74px;
  flex-shrink: 0;
  color: var(--ui-muted);
}

.pvp-input {
  background: var(--ui-surface-deep);
  border: 1px solid var(--ui-border-strong);
  border-radius: 4px;
  color: var(--ui-text);
  padding: 5px 8px;
  font-size: 12px;
  width: 100%;
}

.pvp-range {
  flex: 1;
  accent-color: var(--ui-accent);
}

.pvp-sub-list {
  border-top: 1px solid var(--ui-border);
}

.pvp-sub-row {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  background: transparent;
  border: none;
  border-bottom: 1px solid var(--ui-border);
  color: var(--ui-text-soft);
  padding: 8px 6px;
  text-align: left;
  cursor: pointer;
  font-size: 12px;
}

.pvp-sub-row:hover {
  background: rgba(30, 41, 59, 0.55);
}

.pvp-sub-row.selected {
  color: var(--ui-accent-soft);
}

.pvp-radio {
  width: 13px;
  height: 13px;
  border-radius: 50%;
  border: 1px solid var(--ui-faint);
  flex-shrink: 0;
  position: relative;
}

.pvp-radio.on {
  border-color: var(--ui-accent);
}

.pvp-radio.on::after {
  content: '';
  position: absolute;
  inset: 3px;
  border-radius: 50%;
  background: var(--ui-accent);
}

.pvp-sub-path {
  margin-left: auto;
  color: var(--ui-faint);
  font-size: 10px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 45%;
}

.pvp-ellipsis {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 260px;
}

.pvp-hint,
.pvp-empty {
  color: var(--ui-muted);
  line-height: 1.6;
  margin-top: 8px;
}

.pvp-empty {
  padding: 18px 6px;
  text-align: center;
}

code {
  color: var(--ui-warn);
  font-size: 11px;
}
</style>

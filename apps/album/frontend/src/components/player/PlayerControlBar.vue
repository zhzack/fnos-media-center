<script setup lang="ts">
import { computed, ref } from 'vue';
import { formatSec } from './playerUtils';

const props = defineProps<{
  visible: boolean;
  floating: boolean;
  isPlaying: boolean;
  currentTime: number;
  duration: number;
  bufferedEnd: number;
  volume: number;
  muted: boolean;
  playbackRate: number;
  hasSelectedSub: boolean;
  audioTrackCount?: number;
  showNavButtons: boolean;
  showPlaylistButton: boolean;
  showTheaterButton?: boolean;
  theaterMode?: boolean;
  settingsOpen: boolean;
  isAnyFullscreen: boolean;
}>();

const emit = defineEmits<{
  (e: 'seek', sec: number): void;
  (e: 'seeking-change', seeking: boolean): void;
  (e: 'hover-change', hovered: boolean): void;
  (e: 'hold-controls', ms?: number): void;
  (e: 'toggle-play'): void;
  (e: 'prev'): void;
  (e: 'next'): void;
  (e: 'toggle-mute'): void;
  (e: 'volume-input', ev: Event): void;
  (e: 'select-speed', rate: number): void;
  (e: 'audio-click'): void;
  (e: 'subtitle-click'): void;
  (e: 'toggle-playlist'): void;
  (e: 'toggle-theater'): void;
  (e: 'toggle-settings'): void;
  (e: 'toggle-pip'): void;
  (e: 'toggle-fullscreen'): void;
}>();

const speedOptions = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 3.0];
const progressWrapRef = ref<HTMLDivElement | null>(null);
const isSeeking = ref(false);
const scrubRatio = ref(0);
const hoverRatio = ref<number | null>(null);
const speedPopoverOpen = ref(false);

const progressPct = computed(() => {
  if (isSeeking.value) return Math.max(0, Math.min(100, scrubRatio.value * 100));
  if (!props.duration || props.duration <= 0) return 0;
  return Math.max(0, Math.min(100, (props.currentTime / props.duration) * 100));
});

const bufferedPct = computed(() => {
  if (!props.duration || props.duration <= 0) return 0;
  return Math.max(0, Math.min(100, (props.bufferedEnd / props.duration) * 100));
});

const previewTimeText = computed(() => {
  const r = isSeeking.value ? scrubRatio.value : hoverRatio.value;
  if (r === null || !props.duration) return '';
  return formatSec(r * props.duration);
});

const previewLeftPct = computed(() => {
  const r = isSeeking.value ? scrubRatio.value : hoverRatio.value;
  if (r === null) return 0;
  return Math.max(3, Math.min(97, r * 100));
});

function ratioFromClientX(clientX: number): number {
  const el = progressWrapRef.value;
  if (!el) return 0;
  const rect = el.getBoundingClientRect();
  if (rect.width <= 0) return 0;
  return Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
}

function onProgressPointerDown(ev: PointerEvent) {
  if (ev.button !== 0) return;
  ev.preventDefault();
  ev.stopPropagation();
  const el = progressWrapRef.value;
  if (!el) return;
  try {
    el.setPointerCapture(ev.pointerId);
  } catch {}
  isSeeking.value = true;
  scrubRatio.value = ratioFromClientX(ev.clientX);
  emit('seeking-change', true);
  emit('hold-controls', 10 * 60 * 1000);
}

function onProgressPointerMove(ev: PointerEvent) {
  const r = ratioFromClientX(ev.clientX);
  hoverRatio.value = r;
  if (isSeeking.value) {
    scrubRatio.value = r;
  }
}

function finishSeek(commit: boolean) {
  if (!isSeeking.value) return;
  const r = scrubRatio.value;
  isSeeking.value = false;
  emit('seeking-change', false);
  if (commit && props.duration > 0) {
    emit('seek', r * props.duration);
  }
  emit('hold-controls');
}

function onProgressPointerUp(ev: PointerEvent) {
  const el = progressWrapRef.value;
  if (el?.hasPointerCapture?.(ev.pointerId)) {
    try {
      el.releasePointerCapture(ev.pointerId);
    } catch {}
  }
  finishSeek(true);
}

function onProgressPointerLeave() {
  if (!isSeeking.value) hoverRatio.value = null;
}

function closePopovers() {
  speedPopoverOpen.value = false;
}

defineExpose({ closePopovers });
</script>

<template>
  <!-- 独立两行底部控制栏：第一行纯进度条，第二行纯按钮，物理隔离零遮挡 -->
  <div
    class="pvp-controls"
    :class="{
      'pvp-controls-hidden': !visible,
      'pvp-controls-floating': floating,
    }"
    @click.stop
    @mousedown.stop
    @pointerenter="emit('hover-change', true); emit('hold-controls', 10 * 60 * 1000)"
    @pointerleave="emit('hover-change', false); emit('hold-controls')"
  >
    <div
      ref="progressWrapRef"
      class="pvp-progress-wrap"
      @pointerdown="onProgressPointerDown"
      @pointermove="onProgressPointerMove"
      @pointerup="onProgressPointerUp"
      @pointercancel="finishSeek(false)"
      @pointerleave="onProgressPointerLeave"
    >
      <div class="pvp-progress-track">
        <div class="pvp-progress-buf" :style="{ width: bufferedPct + '%' }"></div>
        <div class="pvp-progress-fill" :style="{ width: progressPct + '%' }"></div>
        <div class="pvp-progress-thumb" :style="{ left: progressPct + '%' }"></div>
      </div>
      <div
        v-if="previewTimeText"
        class="pvp-progress-tip"
        :style="{ left: previewLeftPct + '%' }"
      >
        {{ previewTimeText }}
      </div>
    </div>

    <div class="pvp-bar-row">
      <div class="pvp-bar-left">
        <button
          class="pvp-ctl-btn pvp-ctl-primary"
          :title="isPlaying ? '暂停 (Space)' : '播放 (Space)'"
          @click="emit('toggle-play')"
        >
          {{ isPlaying ? '⏸' : '▶' }}
        </button>
        <button
          v-if="showNavButtons"
          class="pvp-ctl-btn"
          title="上一个 (PageUp / B)"
          @click="emit('prev')"
        >
          ⏮
        </button>
        <button
          v-if="showNavButtons"
          class="pvp-ctl-btn"
          title="下一个 (PageDown / N)"
          @click="emit('next')"
        >
          ⏭
        </button>

        <span class="pvp-time">{{ formatSec(currentTime) }} / {{ formatSec(duration) }}</span>

        <div class="pvp-vol-dock">
          <button
            class="pvp-ctl-btn pvp-vol-btn"
            :title="muted ? '取消静音 (M)' : '静音 (M)'"
            @click="emit('toggle-mute')"
          >
            {{ muted || volume === 0 ? '🔇' : volume < 0.5 ? '🔉' : '🔊' }}
          </button>
          <input
            type="range"
            min="0"
            max="100"
            :value="muted ? 0 : Math.round(volume * 100)"
            class="pvp-vol-range"
            title="调节音量"
            @input="emit('volume-input', $event)"
          />
          <span class="pvp-vol-val">{{ muted ? '0%' : Math.round(volume * 100) + '%' }}</span>
        </div>
      </div>

      <div class="pvp-bar-right">
        <div class="pvp-speed-wrap">
          <button
            class="pvp-ctl-btn pvp-ctl-text"
            title="倍速播放"
            @click="speedPopoverOpen = !speedPopoverOpen"
          >
            {{ playbackRate }}x
          </button>
          <div v-if="speedPopoverOpen" class="pvp-speed-menu" @click.stop>
            <button
              v-for="r in speedOptions"
              :key="r"
              :class="{ active: playbackRate === r }"
              @click="emit('select-speed', r); speedPopoverOpen = false"
            >
              {{ r }}x
            </button>
          </div>
        </div>

        <button
          v-if="(audioTrackCount || 0) > 1"
          class="pvp-ctl-btn pvp-ctl-text"
          :title="`切换音轨（共 ${audioTrackCount} 条）`"
          @click="emit('audio-click')"
        >
          🎵 音轨 ({{ audioTrackCount }})
        </button>

        <button class="pvp-ctl-btn pvp-ctl-text" :class="{ active: hasSelectedSub }" title="切换字幕 (C)" @click="emit('subtitle-click')">💬 字幕</button>
        <button v-if="showPlaylistButton" class="pvp-ctl-btn pvp-ctl-text" title="播放列表 (P)" @click="emit('toggle-playlist')">📋 列表</button>

        <button
          class="pvp-ctl-btn"
          :class="{ active: settingsOpen }"
          title="播放器设置"
          @click="emit('toggle-settings')"
        >
          ⚙
        </button>

        <button
          class="pvp-ctl-btn pvp-ctl-text"
          title="画中画"
          @click="emit('toggle-pip')"
        >
          ⧉ 画中画
        </button>

        <button
          v-if="showTheaterButton && !isAnyFullscreen"
          class="pvp-ctl-btn pvp-ctl-text"
          :class="{ active: theaterMode }"
          :title="theaterMode ? '退出影院模式 (T)' : '影院模式：上方大图 + 下方列表 (T)'"
          @click="emit('toggle-theater')"
        >
          {{ theaterMode ? '▣ 退出影院' : '▬ 影院' }}
        </button>

        <button
          class="pvp-ctl-btn pvp-ctl-text"
          :class="{ active: isAnyFullscreen }"
          :title="isAnyFullscreen ? '退出全屏 (F / Esc)' : '全屏播放 (F)'"
          @click="emit('toggle-fullscreen')"
        >
          {{ isAnyFullscreen ? '✕ 退出全屏' : '⛶ 全屏' }}
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.pvp-controls {
  position: relative;
  z-index: 30;
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  background: rgba(10, 14, 22, 0.96);
  border-top: 1px solid rgba(148, 163, 184, 0.16);
  transform: translate3d(0, 0, 0);
  will-change: transform, opacity;
}

.pvp-controls.pvp-controls-floating {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  background: linear-gradient(180deg, rgba(10, 14, 22, 0.35) 0%, rgba(10, 14, 22, 0.92) 45%, rgba(10, 14, 22, 0.98) 100%);
  border-top: none;
}

.pvp-controls.pvp-controls-hidden {
  display: none;
}

.pvp-progress-wrap {
  position: relative;
  height: 22px;
  padding: 0 12px;
  display: flex;
  align-items: center;
  cursor: pointer;
  touch-action: none;
}

.pvp-progress-track {
  position: relative;
  width: 100%;
  height: 5px;
  border-radius: 999px;
  background: rgba(255, 255, 255, 0.22);
  transition: height 0.12s ease;
}

.pvp-progress-wrap:hover .pvp-progress-track {
  height: 7px;
}

.pvp-progress-buf {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  border-radius: inherit;
  background: rgba(255, 255, 255, 0.32);
  pointer-events: none;
}

.pvp-progress-fill {
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  border-radius: inherit;
  background: linear-gradient(90deg, var(--ui-accent), #7dd3fc);
  box-shadow: 0 0 8px rgba(56, 189, 248, 0.45);
  pointer-events: none;
}

.pvp-progress-thumb {
  position: absolute;
  top: 50%;
  width: 13px;
  height: 13px;
  border-radius: 50%;
  background: #fff;
  border: 2px solid var(--ui-accent);
  box-shadow: 0 0 8px rgba(56, 189, 248, 0.75);
  transform: translate(-50%, -50%) scale(0.85);
  transition: transform 0.12s ease;
  pointer-events: none;
}

.pvp-progress-wrap:hover .pvp-progress-thumb {
  transform: translate(-50%, -50%) scale(1.1);
}

.pvp-progress-tip {
  position: absolute;
  bottom: 24px;
  transform: translateX(-50%);
  padding: 3px 7px;
  border-radius: 5px;
  background: rgba(9, 13, 20, 0.92);
  border: 1px solid var(--ui-border-strong);
  color: #fff;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  pointer-events: none;
  white-space: nowrap;
}

.pvp-bar-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 2px 10px 8px;
  min-height: 36px;
}

.pvp-bar-left,
.pvp-bar-right {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
}

.pvp-ctl-btn {
  background: transparent;
  border: 1px solid transparent;
  color: #e2e8f0;
  border-radius: 6px;
  padding: 4px 8px;
  font-size: 14px;
  line-height: 1.2;
  cursor: pointer;
  white-space: nowrap;
}

.pvp-ctl-btn:hover {
  background: rgba(255, 255, 255, 0.1);
  border-color: rgba(148, 163, 184, 0.25);
  color: #fff;
}

.pvp-ctl-btn.active {
  color: var(--ui-accent-soft);
  background: rgba(56, 189, 248, 0.16);
  border-color: rgba(56, 189, 248, 0.4);
}

.pvp-ctl-primary {
  font-size: 15px;
  min-width: 34px;
}

.pvp-ctl-text {
  font-size: 12px;
  padding: 4px 8px;
}

.pvp-time {
  font-size: 12px;
  color: rgba(226, 232, 240, 0.85);
  padding: 0 6px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.pvp-vol-dock {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-left: 2px;
}

.pvp-vol-btn {
  padding: 4px 6px;
}

.pvp-vol-range {
  width: 82px;
  height: 4px;
  accent-color: var(--ui-accent);
  cursor: pointer;
}

.pvp-vol-val {
  font-size: 11px;
  color: rgba(255, 255, 255, 0.78);
  min-width: 32px;
  text-align: right;
  font-variant-numeric: tabular-nums;
}

.pvp-speed-wrap {
  position: relative;
}

.pvp-speed-menu {
  position: absolute;
  bottom: calc(100% + 6px);
  right: 0;
  z-index: 45;
  background: rgba(12, 16, 24, 0.97);
  border: 1px solid var(--ui-border-strong);
  border-radius: 6px;
  padding: 4px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  box-shadow: 0 12px 30px rgba(0, 0, 0, 0.65);
}

.pvp-speed-menu button {
  background: transparent;
  border: none;
  color: var(--ui-text-soft);
  padding: 4px 12px;
  border-radius: 4px;
  font-size: 12px;
  text-align: center;
  cursor: pointer;
}

.pvp-speed-menu button:hover,
.pvp-speed-menu button.active {
  background: rgba(56, 189, 248, 0.2);
  color: var(--ui-accent-soft);
}

@media (max-width: 720px) {
  .pvp-vol-range,
  .pvp-vol-val {
    display: none;
  }
}
</style>

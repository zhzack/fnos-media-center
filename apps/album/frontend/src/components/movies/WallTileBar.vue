<script setup lang="ts">
const props = defineProps<{
  playing: boolean;
  curSec: number;
  durSec: number;
  volume: number;
  muted: boolean;
  quality: 'auto' | 'smooth';
}>();

const emit = defineEmits<{
  (e: 'toggle-play'): void;
  (e: 'seek', ratio: number): void;
  (e: 'toggle-mute'): void;
  (e: 'volume', val: number): void;
  (e: 'toggle-quality'): void;
  (e: 'fullscreen'): void;
}>();

function fmtTime(sec: number): string {
  const s = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = s % 60;
  return h > 0
    ? `${h}:${String(m).padStart(2, '0')}:${String(ss).padStart(2, '0')}`
    : `${m}:${String(ss).padStart(2, '0')}`;
}

function num(ev: Event): number {
  return Number((ev.target as HTMLInputElement).value);
}
</script>

<template>
  <div class="tile-bar" @click.stop>
    <button type="button" class="tile-btn" :title="playing ? '暂停' : '播放'" @click="emit('toggle-play')">
      {{ playing ? '❚❚' : '▶' }}
    </button>
    <span class="tile-time">{{ fmtTime(curSec) }}</span>
    <input
      class="tile-seek"
      type="range"
      min="0"
      max="1000"
      :value="durSec ? Math.round((curSec / durSec) * 1000) : 0"
      aria-label="拖动进度"
      @input="emit('seek', num($event) / 1000)"
    />
    <span class="tile-time">{{ fmtTime(durSec) }}</span>
    <button type="button" class="tile-btn" :title="muted ? '取消静音' : '静音'" @click="emit('toggle-mute')">
      {{ muted ? '🔇' : '🔊' }}
    </button>
    <input
      class="tile-vol"
      type="range"
      min="0"
      max="100"
      :value="muted ? 0 : Math.round(volume * 100)"
      aria-label="音量"
      @input="emit('volume', num($event) / 100)"
    />
    <button
      type="button"
      class="tile-btn tile-quality"
      :title="quality === 'smooth' ? '当前：流畅（720p 转码）' : '当前：自动画质'"
      @click="emit('toggle-quality')"
    >
      {{ quality === 'smooth' ? '流畅' : '自动' }}
    </button>
    <button type="button" class="tile-btn" title="全屏这一格" @click="emit('fullscreen')">⛶</button>
  </div>
</template>

<style scoped>
.tile-bar {
  position: absolute;
  right: 0;
  bottom: 0;
  left: 0;
  display: flex;
  gap: 6px;
  align-items: center;
  padding: 4px 8px 6px;
  background: linear-gradient(0deg, rgba(0, 0, 0, 0.78), transparent);
}
.tile-btn {
  flex: none;
  padding: 2px 6px;
  font-size: 11px;
  color: #dbe3ee;
  cursor: pointer;
  background: rgba(255, 255, 255, 0.08);
  border: 0;
  border-radius: 6px;
}
.tile-btn:hover {
  background: rgba(255, 255, 255, 0.18);
}
.tile-quality {
  min-width: 34px;
}
.tile-time {
  flex: none;
  font-size: 11px;
  color: #b6c2d2;
  font-variant-numeric: tabular-nums;
}
.tile-seek {
  flex: 1;
  min-width: 40px;
  height: 3px;
  accent-color: #7c5cff;
}
.tile-vol {
  flex: none;
  width: 54px;
  height: 3px;
  accent-color: #7c5cff;
}
</style>

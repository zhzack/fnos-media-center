<script setup lang="ts">
import { ref } from 'vue';

defineProps<{
  visible: boolean;
  x: number;
  y: number;
  isPlaying: boolean;
  showPlaylistActions: boolean;
  hasSelectedSub: boolean;
  subSizeLabel: string;
  rotationDeg: number;
  mirrorH: boolean;
  isAnyFullscreen: boolean;
}>();

const emit = defineEmits<{
  (e: 'toggle-play'): void;
  (e: 'prev'): void;
  (e: 'next'): void;
  (e: 'toggle-playlist'): void;
  (e: 'capture-frame'): void;
  (e: 'toggle-subtitles'): void;
  (e: 'cycle-sub-size'): void;
  (e: 'sub-offset', delta: number): void;
  (e: 'rotate'): void;
  (e: 'toggle-mirror'): void;
  (e: 'open-settings'): void;
  (e: 'toggle-fullscreen'): void;
  (e: 'toggle-pip'): void;
}>();

const menuEl = ref<HTMLElement | null>(null);
defineExpose({
  contains: (target: Node | null) => Boolean(target && menuEl.value?.contains(target)),
});
</script>

<template>
  <div
    v-if="visible"
    ref="menuEl"
    class="pvp-context-menu"
    :style="{ left: x + 'px', top: y + 'px' }"
    @click.stop
    @mousedown.stop
  >
    <button @click="emit('toggle-play')">{{ isPlaying ? '⏸ 暂停' : '▶ 播放' }}</button>
    <button v-if="showPlaylistActions" @click="emit('prev')">⏮ 上一个</button>
    <button v-if="showPlaylistActions" @click="emit('next')">⏭ 下一个</button>
    <button v-if="showPlaylistActions" @click="emit('toggle-playlist')">📋 显示/隐藏列表</button>
    <div class="pvp-menu-sep"></div>
    <button @click="emit('capture-frame')">📸 截图</button>
    <button @click="emit('toggle-subtitles')">💬 {{ hasSelectedSub ? '关闭字幕' : '开启字幕' }}</button>
    <button @click="emit('cycle-sub-size')">🔠 字幕字号：{{ subSizeLabel }}</button>
    <button @click="emit('sub-offset', -0.5)">⏪ 字幕提前 0.5s</button>
    <button @click="emit('sub-offset', 0.5)">⏩ 字幕延后 0.5s</button>
    <div class="pvp-menu-sep"></div>
    <button @click="emit('rotate')">↻ 旋转画面 ({{ rotationDeg }}°)</button>
    <button @click="emit('toggle-mirror')">🪞 {{ mirrorH ? '关闭镜像' : '水平镜像' }}</button>
    <div class="pvp-menu-sep"></div>
    <button @click="emit('open-settings')">⚙ 播放器设置</button>
    <button @click="emit('toggle-fullscreen')">{{ isAnyFullscreen ? '⮌ 退出全屏' : '⛶ 全屏' }}</button>
    <button @click="emit('toggle-pip')">⧉ 画中画</button>
  </div>
</template>

<style scoped>
.pvp-context-menu {
  position: absolute;
  z-index: 40;
  width: 204px;
  max-height: calc(100% - 8px);
  overflow-y: auto;
  background: rgba(12, 16, 24, 0.97);
  border: 1px solid var(--ui-border-strong);
  border-radius: 6px;
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.7);
  padding: 4px;
  backdrop-filter: blur(8px);
}

.pvp-context-menu button {
  display: block;
  width: 100%;
  text-align: left;
  background: transparent;
  border: none;
  color: var(--ui-text-soft);
  border-radius: 4px;
  padding: 6px 9px;
  font-size: 12px;
  cursor: pointer;
}

.pvp-context-menu button:hover {
  background: var(--ui-border);
  color: var(--ui-accent-soft);
}

.pvp-menu-sep {
  height: 1px;
  background: var(--ui-border);
  margin: 4px;
}
</style>

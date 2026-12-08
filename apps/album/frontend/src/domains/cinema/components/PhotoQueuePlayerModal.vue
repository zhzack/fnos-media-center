<script setup lang="ts">
import { ref } from 'vue';
import ProVideoPlayer from '@/components/ProVideoPlayer.vue';
import type { PlaylistItem } from '@/types';

defineProps<{
  photo: PlaylistItem | null;
  playing: boolean;
  queuePositionLabel: string;
  repeatLabel: string;
  shuffleEnabled: boolean;
  autoPlayNext: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'ended', dur: number): void;
  (e: 'prev'): void;
  (e: 'next'): void;
  (e: 'cycle-repeat'): void;
  (e: 'toggle-shuffle'): void;
  (e: 'update:autoPlayNext', val: boolean): void;
}>();

const playerRef = ref<InstanceType<typeof ProVideoPlayer> | null>(null);
defineExpose({
  seekTo: (sec: number) => playerRef.value?.seekTo(sec),
  play: () => playerRef.value?.play(),
});
</script>

<template>
  <div v-if="photo && playing" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box" style="max-width: 980px; width: 95vw; padding: 0; background: #000;">
      <div style="position: relative;">
        <ProVideoPlayer
          ref="playerRef"
          :src="`/api/v1/photos/${photo.media_id}/video`"
          media-kind="photo"
          :media-id="photo.media_id"
          :title="photo.title"
          :autoplay="true"
          @ended="emit('ended', $event)"
          @prev="emit('prev')"
          @next="emit('next')"
        />
        <button
          class="modal-close"
          style="position: absolute; top: 10px; right: 12px; z-index: 6; background: rgba(0,0,0,0.7); border-radius: 999px; width: 34px; height: 34px;"
          @click="emit('close')"
        >✕</button>
      </div>
      <div class="player-nav">
        <button class="btn-sm" title="上一个 (PageUp / B)" @click="emit('prev')">⏮ 上一个</button>
        <button class="btn-sm" title="下一个 (PageDown / N)" @click="emit('next')">⏭ 下一个</button>
        <span class="pl-counter">{{ queuePositionLabel }}</span>
        <button class="btn-sm" :title="repeatLabel" @click="emit('cycle-repeat')">{{ repeatLabel }}</button>
        <button class="btn-sm" :class="{ primary: shuffleEnabled }" title="随机播放" @click="emit('toggle-shuffle')">
          🔀 {{ shuffleEnabled ? '随机' : '顺序' }}
        </button>
        <label class="chk-lbl">
          <input
            :checked="autoPlayNext"
            type="checkbox"
            @change="emit('update:autoPlayNext', ($event.target as HTMLInputElement).checked)"
          />
          连播
        </label>
      </div>
    </div>
  </div>
</template>

<style scoped>
.player-nav {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  padding: 6px 8px;
  background: var(--surface2);
  border: 1px solid var(--border);
  border-radius: 8px;
}
.pl-counter {
  font-size: 11px;
  color: var(--ui-accent-soft);
  padding: 0 4px;
  white-space: nowrap;
}
</style>

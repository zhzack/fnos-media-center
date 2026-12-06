<script setup lang="ts">
import type { PlaylistItem } from '../../types';

defineProps<{
  visible: boolean;
  playlist: PlaylistItem[];
  autoPlayNext: boolean;
  repeatLabel: string;
  shuffleEnabled: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'update:autoPlayNext', val: boolean): void;
  (e: 'cycle-repeat'): void;
  (e: 'toggle-shuffle'): void;
  (e: 'clear'): void;
  (e: 'move', idx: number, delta: number): void;
  (e: 'play', item: PlaylistItem): void;
  (e: 'remove', itemId: string): void;
}>();
</script>

<template>
  <div v-if="visible" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box" style="max-width: 680px;">
      <div class="modal-header">
        <span>📺 视频待播清单 ({{ playlist.length }})</span>
        <div style="display: flex; gap: 8px; align-items: center; flex-wrap: wrap;">
          <label class="chk-lbl">
            <input
              :checked="autoPlayNext"
              type="checkbox"
              @change="emit('update:autoPlayNext', ($event.target as HTMLInputElement).checked)"
            />
            <span>播完自动连播</span>
          </label>
          <button class="btn-sm" :title="repeatLabel" @click="emit('cycle-repeat')">{{ repeatLabel }}</button>
          <button
            class="btn-sm"
            :class="{ primary: shuffleEnabled }"
            title="随机播放"
            @click="emit('toggle-shuffle')"
          >
            🔀 {{ shuffleEnabled ? '随机' : '顺序' }}
          </button>
          <button v-if="playlist.length" class="btn-sm" @click="emit('clear')">清空</button>
          <button class="modal-close" @click="emit('close')">✕</button>
        </div>
      </div>

      <div style="display: flex; flex-direction: column; gap: 8px; max-height: 55vh; overflow-y: auto;">
        <div v-if="!playlist.length" style="text-align: center; padding: 30px; color: var(--muted);">
          待播清单为空。在影视卡片、剧集列表或空间相册视频上点击「➕」即可加入待播清单。
        </div>
        <div v-for="(item, idx) in playlist" :key="item.item_id" class="row-card">
          <div style="display: flex; align-items: center; gap: 10px; overflow: hidden;">
            <img v-if="item.thumb_url" :src="item.thumb_url" style="width: 44px; height: 44px; object-fit: cover; border-radius: 6px;" />
            <div style="overflow: hidden;">
              <strong style="color: var(--ui-text-bright);">{{ item.title }}</strong>
              <div style="font-size: 11px; color: var(--muted);">{{ item.subtitle }}</div>
            </div>
          </div>
          <div style="display: flex; gap: 6px; flex-shrink: 0;">
            <button class="btn-sm" title="上移" :disabled="idx === 0" @click="emit('move', idx, -1)">↑</button>
            <button class="btn-sm" title="下移" :disabled="idx === playlist.length - 1" @click="emit('move', idx, 1)">↓</button>
            <button class="primary btn-sm" @click="emit('play', item)">▶ 播放</button>
            <button class="btn-sm" title="仅从待播清单移除，不删文件" @click="emit('remove', item.item_id)">✕ 移除</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

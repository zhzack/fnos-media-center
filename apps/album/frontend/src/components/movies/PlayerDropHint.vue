<script setup lang="ts">
import { computed } from 'vue';
import type { LeafRect } from '../../domains/cinema/composables/useWallLayout';

/** Visual answer to "what happens if I let go here": a dashed frame around the
 *  whole wall for "add a pane", a filled frame on one pane for "replace it",
 *  and the same frame for trading places with another pane. */
const props = defineProps<{
  visible: boolean;
  mode: 'add' | 'replace' | 'swap';
  rect: LeafRect | null;
  /** Swapping a pane with itself: the drop is a no-op, say so. */
  samePane?: boolean;
}>();

const box = computed(() =>
  props.rect
    ? {
        left: `${props.rect.x * 100}%`,
        top: `${props.rect.y * 100}%`,
        width: `${props.rect.w * 100}%`,
        height: `${props.rect.h * 100}%`,
      }
    : null
);

/** The footnote has to follow the pointer, not the mode: holding Shift over a
 *  pane means "add", which is exactly the opposite of the default there. */
const note = computed(() => {
  if (props.mode === 'swap') return props.samePane ? '松手保持原位' : '松手互换位置，两边都不中断';
  if (props.mode === 'replace') return '按住 Shift 松手则新增一格';
  return props.rect ? '已在新增这一档：松手多开一格' : '拖到某一格上可替换它';
});
</script>

<template>
  <div v-if="visible" class="pdh-layer">
    <div v-if="mode === 'swap' && box" class="pdh-target swap" :style="box">
      <span class="pdh-tag">{{ samePane ? '· 原位' : '⇄ 交换到这一格' }}</span>
    </div>
    <div v-else-if="mode === 'replace' && box" class="pdh-target" :style="box">
      <span class="pdh-tag">⇄ 替换这一格</span>
    </div>
    <div v-else class="pdh-add">
      <span class="pdh-tag">＋ 新增一格</span>
    </div>
    <p class="pdh-key">{{ note }}</p>
  </div>
</template>

<style scoped>
.pdh-layer {
  position: absolute;
  inset: 0;
  z-index: 11;
  pointer-events: none;
}
.pdh-target,
.pdh-add {
  position: absolute;
  display: flex;
  align-items: center;
  justify-content: center;
  border-radius: 8px;
}
.pdh-target {
  background: rgba(251, 191, 36, 0.16);
  border: 2px solid rgba(251, 191, 36, 0.85);
}
.pdh-target.swap {
  background: rgba(56, 189, 248, 0.16);
  border-color: rgba(56, 189, 248, 0.9);
}
.pdh-add {
  inset: 6px;
  background: rgba(124, 92, 255, 0.14);
  border: 2px dashed rgba(124, 92, 255, 0.75);
}
.pdh-tag {
  padding: 4px 12px;
  font-size: 13px;
  color: #f4f0ff;
  background: rgba(8, 12, 20, 0.78);
  border-radius: 999px;
}
.pdh-key {
  position: absolute;
  left: 50%;
  bottom: 10px;
  margin: 0;
  padding: 3px 10px;
  font-size: 11px;
  color: #cbd5e1;
  white-space: nowrap;
  background: rgba(0, 0, 0, 0.62);
  border-radius: 6px;
  transform: translateX(-50%);
}
</style>

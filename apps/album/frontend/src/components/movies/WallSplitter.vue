<script setup lang="ts">
import { ref } from 'vue';

/** A draggable divider over the wall grid. The grid sets the row/column
 *  fractions; this only reports the pointer position as a 0..1 ratio. */
const props = defineProps<{ axis: 'col' | 'row'; ratio: number }>();
const emit = defineEmits<{ (e: 'drag', ratio: number): void; (e: 'reset'): void }>();

const MIN_RATIO = 0.2;
const MAX_RATIO = 0.8;
const el = ref<HTMLElement | null>(null);
const dragging = ref(false);

function ratioAt(ev: PointerEvent): number {
  const parent = el.value?.parentElement;
  if (!parent) return props.ratio;
  const box = parent.getBoundingClientRect();
  const raw =
    props.axis === 'col' ? (ev.clientX - box.left) / box.width : (ev.clientY - box.top) / box.height;
  return Math.min(MAX_RATIO, Math.max(MIN_RATIO, raw));
}

function onDown(ev: PointerEvent) {
  dragging.value = true;
  (ev.currentTarget as HTMLElement).setPointerCapture?.(ev.pointerId);
  ev.preventDefault();
}

function onMove(ev: PointerEvent) {
  if (!dragging.value) return;
  emit('drag', ratioAt(ev));
}

function onUp(ev: PointerEvent) {
  if (!dragging.value) return;
  dragging.value = false;
  (ev.currentTarget as HTMLElement).releasePointerCapture?.(ev.pointerId);
}
</script>

<template>
  <div
    ref="el"
    class="wall-splitter"
    :class="[axis, { dragging }]"
    :style="axis === 'col' ? { left: `${ratio * 100}%` } : { top: `${ratio * 100}%` }"
    role="separator"
    :aria-orientation="axis === 'col' ? 'vertical' : 'horizontal'"
    :title="axis === 'col' ? '拖动调整左右比例，双击恢复等分' : '拖动调整上下比例，双击恢复等分'"
    @pointerdown="onDown"
    @pointermove="onMove"
    @pointerup="onUp"
    @pointercancel="onUp"
    @dblclick="emit('reset')"
  ></div>
</template>

<style scoped>
.wall-splitter {
  position: absolute;
  z-index: 8;
  display: flex;
  align-items: center;
  justify-content: center;
  touch-action: none;
  background: transparent;
}
.wall-splitter.col {
  top: 0;
  bottom: 0;
  width: 14px;
  margin-left: -7px;
  cursor: col-resize;
}
.wall-splitter.row {
  left: 0;
  right: 0;
  height: 14px;
  margin-top: -7px;
  cursor: row-resize;
}
.wall-splitter::after {
  content: '';
  background: rgba(148, 163, 184, 0.3);
  border-radius: 999px;
  opacity: 0;
  transition: opacity 0.15s;
}
.wall-splitter.col::after {
  width: 2px;
  height: 46px;
}
.wall-splitter.row::after {
  width: 46px;
  height: 2px;
}
.wall-splitter:hover::after,
.wall-splitter.dragging::after {
  opacity: 1;
  background: var(--domain-cinema, #7c5cff);
}
</style>

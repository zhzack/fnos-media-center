<script setup lang="ts">
/**
 * 全项目统一滚动容器。
 * 已在 main.ts 全局注册为 <ScrollArea>，任意页面可直接使用，无需 import。
 *
 * direction: 滚动方向（x 横向 / y 纵向 / both 双向）
 * thin:      更细的滚动条
 * hideBar:   完全隐藏滚动条但保留滚动能力（适合海报条、缩略图条）
 * maxHeight: 可选的最大高度，如 '55vh' / '360px'
 */
withDefaults(
  defineProps<{
    direction?: 'x' | 'y' | 'both';
    thin?: boolean;
    hideBar?: boolean;
    maxHeight?: string;
  }>(),
  {
    direction: 'y',
    thin: false,
    hideBar: false,
    maxHeight: '',
  }
);
</script>

<template>
  <div
    class="sa-scroll"
    :class="[
      `sa-scroll--${direction}`,
      { 'sa-scroll--thin': thin, 'sa-scroll--hidden': hideBar },
    ]"
    :style="maxHeight ? { maxHeight } : undefined"
  >
    <slot />
  </div>
</template>

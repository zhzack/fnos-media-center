<script setup lang="ts">
defineEmits<{ (e: 'reset-split'): void; (e: 'exit'): void }>();
</script>

<template>
  <div class="wall-fs-hud">
    <button type="button" @click="$emit('reset-split')">恢复等分</button>
    <button type="button" @click="$emit('exit')">退出全屏</button>
  </div>
</template>

<style scoped>
.wall-fs-hud {
  position: fixed;
  top: 10px;
  right: 14px;
  z-index: 30;
  display: flex;
  gap: 6px;
  opacity: 0.3;
  transition: opacity 0.2s;
}
.wall-fs-hud:hover {
  opacity: 1;
}
.wall-fs-hud button {
  padding: 4px 10px;
  font-size: 12px;
  color: #e5eaf2;
  cursor: pointer;
  background: rgba(12, 16, 24, 0.82);
  border: 1px solid rgba(255, 255, 255, 0.16);
  border-radius: 6px;
}
.wall-fs-hud button:hover {
  background: rgba(124, 92, 255, 0.62);
}
</style>

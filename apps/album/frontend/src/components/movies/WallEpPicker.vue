<script setup lang="ts">
defineProps<{
  episodes: { name?: string; path?: string }[];
  current: number;
}>();

const emit = defineEmits<{
  (e: 'pick', idx: number, ep: { name?: string; path?: string }): void;
}>();
</script>

<template>
  <div class="wall-ep-pop">
    <button
      v-for="(ep, idx) in episodes"
      :key="idx"
      type="button"
      :class="{ on: idx === current }"
      @click="emit('pick', idx, ep)"
    >
      {{ ep.name || `第 ${idx + 1} 集` }}
    </button>
  </div>
</template>

<style scoped>
.wall-ep-pop {
  position: absolute;
  top: 58px;
  right: 8px;
  z-index: 5;
  display: flex;
  flex-direction: column;
  gap: 2px;
  max-height: 200px;
  padding: 6px;
  overflow: auto;
  background: #10151d;
  border: 1px solid var(--v2-border, #1e2633);
  border-radius: 8px;
}
.wall-ep-pop button {
  padding: 4px 10px;
  font-size: 11px;
  color: #dbe3ee;
  text-align: left;
  cursor: pointer;
  background: transparent;
  border: 0;
  border-radius: 5px;
}
.wall-ep-pop button:hover,
.wall-ep-pop button.on {
  background: rgba(124, 92, 255, 0.25);
}
</style>

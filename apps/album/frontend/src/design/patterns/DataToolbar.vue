<script setup lang="ts">
// Uniform container for filter/search/action bars across domains.
</script>

<template>
  <div class="ds-toolbar">
    <div v-if="$slots.left" class="ds-toolbar-side">
      <slot name="left" />
    </div>
    <div v-if="$slots.right" class="ds-toolbar-side ds-toolbar-right">
      <slot name="right" />
    </div>
    <slot />
  </div>
</template>

<style scoped>
.ds-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-2);
  flex-wrap: wrap;
  padding: var(--sp-2) 0 var(--sp-3);
  border-bottom: 1px solid var(--border-subtle);
}
.ds-toolbar-side {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-wrap: wrap;
}
.ds-toolbar-right {
  margin-left: auto;
}
</style>

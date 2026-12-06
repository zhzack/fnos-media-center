<script setup lang="ts">
import { useToast } from '../composables/useToast';

const { toasts, removeToast } = useToast();
</script>

<template>
  <div id="toastHost">
    <div
      v-for="t in toasts"
      :key="t.id"
      :class="['toast', t.kind]"
    >
      <span>{{ t.message }}</span>
      <button
        v-if="t.undoAction"
        class="btn-sm primary"
        @click="t.undoAction(); removeToast(t.id)"
      >
        ↩️ 撤销 (Ctrl+Z)
      </button>
    </div>
  </div>
</template>

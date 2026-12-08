<script setup lang="ts">
withDefaults(
  defineProps<{
    loading?: boolean;
    error?: string | null;
    empty?: boolean;
    loadingText?: string;
    emptyTitle?: string;
    emptyHint?: string;
  }>(),
  {
    loading: false,
    error: null,
    empty: false,
    loadingText: '正在加载...',
    emptyTitle: '暂无内容',
    emptyHint: '',
  },
);

const emit = defineEmits<{
  (e: 'retry'): void;
}>();
</script>

<template>
  <div v-if="error" class="ds-state-box is-error" role="alert">
    <div class="ds-state-title">⚠️ 加载失败</div>
    <p class="ds-state-hint">{{ error }}</p>
    <button type="button" class="ds-retry-btn" @click="emit('retry')">重试</button>
  </div>
  <div v-else-if="loading && empty" class="ds-state-box">
    <div class="ds-state-title">⏳ {{ loadingText }}</div>
  </div>
  <div v-else-if="empty" class="ds-state-box">
    <div class="ds-state-title">{{ emptyTitle }}</div>
    <p v-if="emptyHint" class="ds-state-hint">{{ emptyHint }}</p>
    <slot name="empty-action" />
  </div>
  <template v-else>
    <slot />
  </template>
</template>

<style scoped>
.ds-state-box {
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-2);
  padding: var(--sp-8) var(--sp-4);
  background: var(--bg-surface);
  border: 1px dashed var(--border-default);
  border-radius: var(--radius-md);
  text-align: center;
  color: var(--fg-muted);
}
.ds-state-box.is-error {
  border-color: var(--danger);
  background: var(--danger-surface);
  color: var(--danger);
}
.ds-state-title {
  font-size: var(--text-md);
  font-weight: 600;
  color: var(--fg-default);
}
.ds-state-box.is-error .ds-state-title {
  color: var(--danger);
}
.ds-state-hint {
  margin: 0;
  max-width: 480px;
  font-size: var(--text-xs);
  line-height: var(--lh-normal);
  color: var(--fg-muted);
}
.ds-retry-btn {
  margin-top: var(--sp-1);
  padding: var(--sp-1) var(--sp-3);
  border-radius: var(--radius-sm);
  border: 1px solid var(--border-default);
  background: var(--bg-raised);
  color: var(--fg-default);
  font-size: var(--text-xs);
  cursor: pointer;
}
.ds-retry-btn:hover {
  border-color: var(--brand);
}
</style>

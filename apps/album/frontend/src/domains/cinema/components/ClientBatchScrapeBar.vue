<script setup lang="ts">
defineProps<{
  state: {
    running: boolean;
    processed: number;
    total: number;
    ok: number;
    failed: number;
    currentTitle: string;
  };
}>();

const emit = defineEmits<{ (e: 'cancel'): void }>();
</script>

<template>
  <div
    v-if="state.running"
    class="row-card"
    style="margin: 8px 0; padding: 10px 14px; justify-content: space-between; align-items: center; gap: 12px; border-color: var(--brand); background: var(--brand-surface);"
  >
    <div style="display: flex; flex-direction: column; gap: 3px; min-width: 0; flex: 1;">
      <strong style="font-size: 13px; color: var(--ui-text-bright);">
        🌐 本机浏览器网络批量刮削中 ({{ state.processed }}/{{ state.total }}) · 成功 {{ state.ok }} · 未匹配 {{ state.failed }}
      </strong>
      <span style="font-size: 12px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
        正在处理：{{ state.currentTitle || '...' }}（请保持页面打开）
      </span>
    </div>
    <button class="btn-sm danger" @click="emit('cancel')">⏹ 停止</button>
  </div>
</template>

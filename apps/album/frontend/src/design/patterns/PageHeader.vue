<script setup lang="ts">
import { computed } from 'vue';

export type DomainName = 'photo' | 'cinema' | 'bangumi' | 'acquire' | 'recon' | 'platform';

const props = withDefaults(
  defineProps<{
    title: string;
    subtitle?: string;
    domain?: DomainName;
  }>(),
  {
    subtitle: '',
    domain: 'platform',
  },
);

const accentColor = computed(() => `var(--domain-${props.domain}, var(--brand))`);
</script>

<template>
  <header class="ds-page-header" :style="{ '--ph-domain': accentColor }">
    <div class="ds-page-header-main">
      <h1 class="ds-page-title">{{ title }}</h1>
      <p v-if="subtitle" class="ds-page-sub">{{ subtitle }}</p>
    </div>
    <div v-if="$slots.actions" class="ds-page-actions">
      <slot name="actions" />
    </div>
  </header>
</template>

<style scoped>
.ds-page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-4);
  flex-wrap: wrap;
  padding: var(--sp-3) var(--sp-4);
  background: var(--bg-surface);
  border: 1px solid var(--border-subtle);
  border-left: 2px solid var(--ph-domain, var(--brand));
  border-radius: var(--radius-md);
}
.ds-page-header-main {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  min-width: 0;
}
.ds-page-title {
  margin: 0;
  font-size: var(--text-lg);
  font-weight: 700;
  line-height: var(--lh-tight);
  color: var(--fg-default);
}
.ds-page-sub {
  margin: 0;
  font-size: var(--text-xs);
  line-height: var(--lh-normal);
  color: var(--fg-muted);
}
.ds-page-actions {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  flex-wrap: wrap;
}
</style>

<script setup lang="ts">
import type { DuplicateSummary, Stats } from '../types';

const props = defineProps<{
  activeTab: string;
  collapsed?: boolean;
  stats?: Stats | null;
  dupSummary?: DuplicateSummary | null;
  movieTotal?: number | null;
  runningTasks?: number;
}>();

const emit = defineEmits<{
  (e: 'navigate', tab: string): void;
  (e: 'open-tasks'): void;
}>();

function fmtCount(n?: number | null): string {
  if (n === null || n === undefined || n <= 0) return '';
  if (n >= 1000) return `${(n / 1000).toFixed(1)}k`;
  return String(n);
}

function artifactTotal(): number {
  if (!props.stats) return 0;
  return (props.stats.model_3d_count || 0) + (props.stats.video_export_count || 0);
}
</script>

<template>
  <nav class="v2-sidebar" :class="{ collapsed: props.collapsed }" aria-label="主导航">
    <div class="v2-nav-label">媒体</div>

    <button
      type="button"
      class="v2-nav-item"
      :class="{ active: props.activeTab === 'photos' }"
      style="--nav-tone: var(--domain-photo)"
      title="空间相册"
      @click="emit('navigate', 'photos')"
    >
      <span class="v2-ico">
        <svg viewBox="0 0 24 24">
          <rect x="3" y="4" width="18" height="16" rx="2.5" />
          <circle cx="9" cy="10" r="1.6" />
          <path d="M4 17l5-5 4 4 3-3 4 4" />
        </svg>
      </span>
      <span class="v2-lbl">照片</span>
      <span v-if="fmtCount(props.stats?.active_photos)" class="v2-cnt">{{ fmtCount(props.stats?.active_photos) }}</span>
    </button>

    <button
      type="button"
      class="v2-nav-item"
      :class="{ active: props.activeTab === 'videos' }"
      style="--nav-tone: var(--domain-photo)"
      title="自拍视频"
      @click="emit('navigate', 'videos')"
    >
      <span class="v2-ico">
        <svg viewBox="0 0 24 24">
          <rect x="3" y="5" width="18" height="14" rx="2.5" />
          <path d="M10 9l5 3-5 3V9z" />
        </svg>
      </span>
      <span class="v2-lbl">自拍视频</span>
      <span v-if="fmtCount(props.stats?.video_count)" class="v2-cnt">{{ fmtCount(props.stats?.video_count) }}</span>
    </button>

    <button
      type="button"
      class="v2-nav-item"
      :class="{ active: props.activeTab === 'movies' }"
      style="--nav-tone: var(--domain-cinema)"
      title="影视墙"
      @click="emit('navigate', 'movies')"
    >
      <span class="v2-ico">
        <svg viewBox="0 0 24 24">
          <rect x="3" y="5" width="18" height="14" rx="2.5" />
          <path d="M3 9h18M8 5v4M16 5v4" />
        </svg>
      </span>
      <span class="v2-lbl">影视墙</span>
      <span v-if="fmtCount(props.movieTotal)" class="v2-cnt">{{ fmtCount(props.movieTotal) }}</span>
    </button>

    <button
      type="button"
      class="v2-nav-item"
      :class="{ active: props.activeTab === 'wall' }"
      style="--nav-tone: var(--domain-cinema)"
      title="多屏播放"
      @click="emit('navigate', 'wall')"
    >
      <span class="v2-ico">
        <svg viewBox="0 0 24 24">
          <rect x="3" y="4" width="8" height="7" rx="1.6" />
          <rect x="13" y="4" width="8" height="7" rx="1.6" />
          <rect x="3" y="13" width="8" height="7" rx="1.6" />
          <rect x="13" y="13" width="8" height="7" rx="1.6" />
        </svg>
      </span>
      <span class="v2-lbl">多屏播放</span>
    </button>

    <button
      type="button"
      class="v2-nav-item"
      :class="{ active: props.activeTab === 'hub' }"
      style="--nav-tone: var(--domain-acquire)"
      title="搜片与追番"
      @click="emit('navigate', 'hub')"
    >
      <span class="v2-ico">
        <svg viewBox="0 0 24 24">
          <path d="M12 4v10M8 11l4 4 4-4" />
          <path d="M4 18h16" />
        </svg>
      </span>
      <span class="v2-lbl">搜片追番</span>
    </button>

    <button
      type="button"
      class="v2-nav-item"
      :class="{ active: props.activeTab === 'studio3d' }"
      style="--nav-tone: var(--domain-recon)"
      title="3D 重建与算力"
      @click="emit('navigate', 'studio3d')"
    >
      <span class="v2-ico">
        <svg viewBox="0 0 24 24">
          <path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z" />
          <path d="M12 12l8-4.5M12 12v9M12 12L4 7.5" />
        </svg>
      </span>
      <span class="v2-lbl">3D 重建</span>
      <span v-if="fmtCount(artifactTotal())" class="v2-cnt">{{ fmtCount(artifactTotal()) }}</span>
    </button>

    <div class="v2-nav-div" />
    <div class="v2-nav-label">整理与系统</div>

    <button
      type="button"
      class="v2-nav-item"
      :class="{ active: props.activeTab === 'duplicates' }"
      style="--nav-tone: var(--domain-bangumi)"
      title="重复照片查重"
      @click="emit('navigate', 'duplicates')"
    >
      <span class="v2-ico">
        <svg viewBox="0 0 24 24">
          <rect x="8" y="8" width="12" height="12" rx="2" />
          <path d="M16 8V6a2 2 0 00-2-2H6a2 2 0 00-2 2v8a2 2 0 002 2h2" />
        </svg>
      </span>
      <span class="v2-lbl">重复查重</span>
      <span v-if="fmtCount(props.dupSummary?.total_group_count)" class="v2-cnt warn">
        {{ fmtCount(props.dupSummary?.total_group_count) }}
      </span>
    </button>

    <button
      type="button"
      class="v2-nav-item"
      :class="{ active: props.activeTab === 'trash' }"
      style="--nav-tone: var(--domain-platform)"
      title="回收站"
      @click="emit('navigate', 'trash')"
    >
      <span class="v2-ico">
        <svg viewBox="0 0 24 24">
          <path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13" />
        </svg>
      </span>
      <span class="v2-lbl">回收站</span>
      <span v-if="fmtCount(props.stats?.trashed_photos)" class="v2-cnt">{{ fmtCount(props.stats?.trashed_photos) }}</span>
    </button>

    <button
      type="button"
      class="v2-nav-item"
      style="--nav-tone: var(--domain-acquire)"
      title="任务中心"
      @click="emit('open-tasks')"
    >
      <span class="v2-ico">
        <svg viewBox="0 0 24 24">
          <path d="M9 11l2 2 4-4" />
          <rect x="3" y="4" width="18" height="16" rx="2.5" />
        </svg>
      </span>
      <span class="v2-lbl">任务中心</span>
      <span v-if="(props.runningTasks || 0) > 0" class="v2-cnt run">{{ props.runningTasks }}</span>
    </button>

    <button
      type="button"
      class="v2-nav-item"
      :class="{ active: props.activeTab === 'settings' }"
      style="--nav-tone: var(--domain-platform)"
      title="系统设置"
      @click="emit('navigate', 'settings')"
    >
      <span class="v2-ico">
        <svg viewBox="0 0 24 24">
          <circle cx="12" cy="12" r="3" />
          <path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1" />
        </svg>
      </span>
      <span class="v2-lbl">系统设置</span>
    </button>
  </nav>
</template>

<style scoped>
.v2-sidebar {
  position: sticky;
  top: var(--topbar-h);
  height: calc(100vh - var(--topbar-h));
  background: var(--bg-surface);
  border-right: 1px solid var(--border-subtle);
  padding: var(--sp-3) var(--sp-2);
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
}
.v2-nav-label {
  font-size: 11px;
  color: var(--fg-subtle);
  padding: var(--sp-3) var(--sp-3) var(--sp-1);
  letter-spacing: 0.04em;
  text-transform: uppercase;
}
.v2-nav-label:first-child { padding-top: var(--sp-1); }
.v2-nav-div {
  height: 1px;
  background: var(--border-subtle);
  margin: var(--sp-2) var(--sp-3);
}
.v2-nav-item {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  height: 36px;
  padding: 0 var(--sp-3);
  border: none;
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--fg-muted);
  text-align: left;
  width: 100%;
  font-size: 13px;
  position: relative;
}
.v2-nav-item:hover {
  background: var(--bg-hover);
  color: var(--fg-default);
  border: none;
}
.v2-nav-item.active {
  background: var(--bg-selected);
  color: var(--fg-default);
  font-weight: 500;
}
.v2-nav-item.active::before {
  content: "";
  position: absolute;
  left: 0;
  top: 8px;
  bottom: 8px;
  width: 2px;
  border-radius: 2px;
  background: var(--nav-tone, var(--brand));
}
.v2-ico {
  color: var(--nav-tone, currentColor);
  display: grid;
  place-items: center;
  flex-shrink: 0;
}
.v2-ico svg {
  width: 17px;
  height: 17px;
  stroke: currentColor;
  fill: none;
  stroke-width: 1.7;
}
.v2-lbl {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.v2-cnt {
  margin-left: auto;
  font-size: 11px;
  color: var(--fg-subtle);
  background: var(--bg-chip);
  padding: 1px 6px;
  border-radius: var(--radius-full);
  font-variant-numeric: tabular-nums;
}
.v2-cnt.warn { background: var(--warning-surface); color: var(--warning); }
.v2-cnt.run { background: var(--brand-surface); color: var(--brand); }

.v2-sidebar.collapsed .v2-nav-label,
.v2-sidebar.collapsed .v2-lbl,
.v2-sidebar.collapsed .v2-cnt {
  display: none;
}
.v2-sidebar.collapsed .v2-nav-item {
  justify-content: center;
  padding: 0;
}

@media (max-width: 1023px) {
  .v2-nav-label,
  .v2-lbl,
  .v2-cnt {
    display: none;
  }
  .v2-nav-item {
    justify-content: center;
    padding: 0;
  }
}
@media (max-width: 767px) {
  .v2-sidebar {
    display: none;
  }
}
</style>

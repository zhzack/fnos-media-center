<script setup lang="ts">
import type { Stats, DuplicateSummary } from '../types';

defineProps<{
  activeTab: string;
  stats?: Stats | null;
  dupSummary?: DuplicateSummary | null;
  runningTasks?: number;
  theme?: 'dark' | 'light';
}>();

const emit = defineEmits<{
  (e: 'update:activeTab', tab: string): void;
  (e: 'open-tasks'): void;
  (e: 'toggle-theme'): void;
}>();
</script>

<template>
  <header class="app-header">
    <div class="header-left">
      <div class="brand">
        <span>🎞️ 飞牛媒体中心</span>
        <span v-if="stats" class="pill" title="已索引活跃媒体统计">
          {{ stats.active_photos }} 照片 · {{ stats.video_count || 0 }} 视频 · {{ (stats.model_3d_count || 0) + (stats.video_export_count || 0) }} 3D
        </span>
        <span v-else class="pill">加载中...</span>
      </div>
    </div>

    <nav class="header-nav" aria-label="主导航">
      <div class="nav-group">
        <button :class="{ active: activeTab === 'photos' }" @click="emit('update:activeTab', 'photos')">
          📷 空间相册
        </button>
        <button :class="{ active: activeTab === 'videos' }" @click="emit('update:activeTab', 'videos')">
          🎬 自拍视频
          <span v-if="stats && (stats.video_count || 0) > 0" class="nav-badge">{{ stats.video_count }}</span>
        </button>
        <button :class="{ active: activeTab === 'movies' }" @click="emit('update:activeTab', 'movies')">
          🍿 影视墙
        </button>
        <button :class="{ active: activeTab === 'hub' }" @click="emit('update:activeTab', 'hub')">
          🧲 搜片下载
        </button>
        <button :class="{ active: activeTab === 'studio3d' }" @click="emit('update:activeTab', 'studio3d')">
          🧊 3D与算力
        </button>
      </div>

      <span class="nav-divider" aria-hidden="true"></span>

      <div class="nav-group nav-group-util">
        <button :class="{ active: activeTab === 'duplicates' }" @click="emit('update:activeTab', 'duplicates')">
          📑 查重
          <span v-if="dupSummary && dupSummary.total_group_count > 0" class="nav-badge warn">{{ dupSummary.total_group_count }}</span>
        </button>
        <button :class="{ active: activeTab === 'trash' }" @click="emit('update:activeTab', 'trash')">
          🗑️ 回收站
          <span v-if="stats && stats.trashed_photos > 0" class="nav-badge">{{ stats.trashed_photos }}</span>
        </button>
        <button :class="{ active: activeTab === 'settings' }" @click="emit('update:activeTab', 'settings')">
          ⚙️ 设置
        </button>
        <button
          :class="{ active: (runningTasks || 0) > 0 }"
          title="查看扫描 / 刮削 / JAV整理 / 转移等后台任务进度"
          @click="emit('open-tasks')"
        >
          📋 任务
          <span v-if="(runningTasks || 0) > 0" class="nav-badge pulse">{{ runningTasks }}</span>
        </button>
        <button
          :title="theme === 'light' ? '切换暗色主题' : '切换浅色主题'"
          @click="emit('toggle-theme')"
        >
          {{ theme === 'light' ? '🌙' : '☀️' }}
        </button>
      </div>
    </nav>
  </header>
</template>

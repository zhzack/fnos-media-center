<script setup lang="ts">
import type { Stats, DuplicateSummary } from '../types';

defineProps<{
  activeTab: string;
  stats?: Stats | null;
  dupSummary?: DuplicateSummary | null;
}>();

const emit = defineEmits<{
  (e: 'update:activeTab', tab: string): void;
}>();
</script>

<template>
  <header>
    <div class="brand">
      <span>🎞️ 飞牛媒体中心</span>
      <span v-if="stats" class="pill">
        相片/自拍 {{ stats.active_photos }} · 自拍视频 {{ stats.video_count || 0 }} · 3D {{ (stats.model_3d_count || 0) + (stats.video_export_count || 0) }}
      </span>
      <span v-else class="pill">加载中...</span>
    </div>

    <nav>
      <button :class="{ active: activeTab === 'photos' }" @click="emit('update:activeTab', 'photos')">
        📷 空间相册
      </button>

      <button :class="{ active: activeTab === 'videos' }" @click="emit('update:activeTab', 'videos')">
        🎬 自拍视频{{ stats && (stats.video_count || 0) > 0 ? ` (${stats.video_count})` : '' }}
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

      <button :class="{ active: activeTab === 'duplicates' }" @click="emit('update:activeTab', 'duplicates')">
        📑 查重{{ dupSummary && dupSummary.total_group_count > 0 ? ` (${dupSummary.total_group_count})` : '' }}
      </button>

      <button :class="{ active: activeTab === 'trash' }" @click="emit('update:activeTab', 'trash')">
        🗑️ 回收站{{ stats && stats.trashed_photos > 0 ? ` (${stats.trashed_photos})` : '' }}
      </button>

      <button :class="{ active: activeTab === 'storage' }" @click="emit('update:activeTab', 'storage')">
        💾 存储挂载
      </button>
    </nav>
  </header>
</template>

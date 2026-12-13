<script setup lang="ts">
import { ref } from 'vue';
import { api } from '../../api/client';
import { useToast } from '../../composables/useToast';

const props = defineProps<{
  report: any | null;
  busy?: string;
}>();

const emit = defineEmits<{
  (e: 'refresh'): void;
  (e: 'quarantined'): void;
}>();

const { showToast } = useToast();
const actingId = ref<number>(0);

function fmtSize(bytes: number): string {
  const n = Number(bytes || 0);
  if (n >= 1073741824) return `${(n / 1073741824).toFixed(2)} GB`;
  if (n >= 1048576) return `${(n / 1048576).toFixed(0)} MB`;
  return `${Math.round(n / 1024)} KB`;
}

function fmtPos(sec: number): string {
  const s = Math.floor(Number(sec || 0));
  if (s <= 0) return '未看';
  const m = Math.floor(s / 60);
  return m >= 60 ? `已看 ${Math.floor(m / 60)}h${m % 60}m` : `已看 ${m}m${s % 60}s`;
}

function openMovieDetail(movieId: number) {
  window.location.hash = `#/movies?movieId=${movieId}`;
}

async function quarantineCard(item: any) {
  const ok = window.confirm(
    `确定将「${item.title}」的以下目录/文件移入隔离区吗？\n${item.folder_path}\n\n文件不会被永久删除，可随时在下方「隔离区」一键还原。`,
  );
  if (!ok) return;
  actingId.value = item.movie_id;
  try {
    await api.libraryQuarantineCard(item.movie_id);
    showToast(`已将「${item.title}」移入隔离区（可随时还原）`, 'ok');
    emit('quarantined');
    emit('refresh');
  } catch (err: any) {
    showToast('隔离失败: ' + err.message, 'error');
  } finally {
    actingId.value = 0;
  }
}
</script>

<template>
  <div v-if="props.report" class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
      <strong style="font-size: 13px; color: var(--ui-text-strong);">🩺 媒体库体检结果</strong>
      <span class="meta">
        已检查 <b>{{ props.report.total_checked }}</b> 条
        · NFO 疑似错配 <b>{{ props.report.mismatched_nfo?.length || 0 }}</b>
        · 重复卡片组 <b>{{ props.report.duplicate_groups?.length || 0 }}</b>
        · 缺海报 <b>{{ props.report.missing_poster_count || 0 }}</b>
      </span>
    </div>

    <div v-if="props.report.mismatched_nfo?.length" style="display: flex; flex-direction: column; gap: 6px;">
      <div class="meta" style="font-weight: 600; color: var(--ui-text-strong);">
        ⚠️ NFO 标题与目录名疑似错配（{{ props.report.mismatched_nfo.length }}）
      </div>
      <div style="max-height: 220px; overflow: auto; border: 1px solid var(--border-subtle); border-radius: 8px;">
        <table style="width: 100%; border-collapse: collapse; font-size: 11px;">
          <tbody>
            <tr
              v-for="item in props.report.mismatched_nfo"
              :key="item.movie_id"
              style="border-bottom: 1px solid var(--border-subtle);"
            >
              <td style="padding: 5px 8px; color: var(--fg-default);">{{ item.folder_name }}</td>
              <td style="padding: 5px 8px; color: var(--fg-muted);">
                当前 NFO：<b>{{ item.title }}</b>{{ item.year ? ` (${item.year})` : '' }}
              </td>
              <td style="padding: 5px 8px; text-align: right; white-space: nowrap;">
                <button class="btn-sm" @click="openMovieDetail(item.movie_id)">🔍 去详情重刮</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div v-if="props.report.duplicate_groups?.length" style="display: flex; flex-direction: column; gap: 8px;">
      <div class="meta" style="font-weight: 600; color: var(--ui-text-strong);">
        🧩 同片 / 同剧多版本重复卡片（{{ props.report.duplicate_groups.length }} 组）
      </div>
      <div
        v-for="grp in props.report.duplicate_groups"
        :key="grp.key"
        style="border: 1px solid var(--border-subtle); border-radius: 8px; padding: 8px; display: flex; flex-direction: column; gap: 6px;"
      >
        <div style="font-size: 12px; font-weight: 600; color: var(--ui-text-strong);">
          {{ grp.title }}（{{ grp.count }} 份）
        </div>
        <div
          v-for="item in grp.items"
          :key="item.movie_id"
          style="display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 11px; padding: 4px 6px; border-radius: 6px; background: var(--bg-subtle, rgba(128,128,128,0.08));"
        >
          <div style="display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1;">
            <span style="color: var(--fg-default); word-break: break-all;">{{ item.folder_path }}</span>
            <span class="meta">
              {{ item.ext || '目录' }} · {{ fmtSize(item.file_size) }} · {{ item.episode_count }} 集
              {{ item.resolution_tier ? `· ${item.resolution_tier}` : '' }}
              · {{ fmtPos(item.max_pos_sec) }}
              · {{ item.has_poster ? '有海报' : '缺海报' }}
            </span>
          </div>
          <div style="display: flex; gap: 6px; flex-shrink: 0;">
            <button class="btn-sm" @click="openMovieDetail(item.movie_id)">查看</button>
            <button
              class="btn-sm"
              :disabled="!!props.busy || actingId === item.movie_id"
              @click="quarantineCard(item)"
            >
              📦 隔离此份
            </button>
          </div>
        </div>
      </div>
    </div>

    <details v-if="props.report.missing_poster?.length">
      <summary class="meta">🖼️ 缺海报清单（共 {{ props.report.missing_poster_count }} 条，点击展开）</summary>
      <div style="margin-top: 6px; max-height: 180px; overflow: auto; font-size: 11px; display: flex; flex-direction: column; gap: 4px;">
        <div
          v-for="item in props.report.missing_poster"
          :key="item.movie_id"
          style="display: flex; justify-content: space-between; gap: 8px;"
        >
          <span>{{ item.title }} — <span class="meta">{{ item.folder_path }}</span></span>
          <a href="javascript:void(0)" @click="openMovieDetail(item.movie_id)">打开</a>
        </div>
      </div>
    </details>

    <div
      v-if="!props.report.mismatched_nfo?.length && !props.report.duplicate_groups?.length"
      class="meta"
    >
      ✅ 未发现 NFO 身份错配或重复卡片。
    </div>
  </div>
</template>

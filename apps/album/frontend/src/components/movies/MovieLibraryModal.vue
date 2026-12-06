<script setup lang="ts">
import { ref, watch } from 'vue';
import { movieApi } from '../../api/movieApi';
import { useToast } from '../../composables/useToast';
import type { MovieLibrary } from '../../types';
import FolderPickerModal from '../FolderPickerModal.vue';
import { categoryLabel } from './movieUtils';

const props = defineProps<{
  visible: boolean;
  libraries: MovieLibrary[];
  hideJav?: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'add-library', payload: { label: string; rootPath: string; category: string }): void;
  (e: 'update-library', libraryId: string, payload: { label: string; root_path: string; category: string }): void;
  (e: 'delete-library', libraryId: string): void;
  (e: 'restored-ignored'): void;
}>();

const { showToast } = useToast();
const showFolderPicker = ref(false);
const newLibLabel = ref('');
const newLibPath = ref('');
const newLibCat = ref('movie');
const editingMovieLibId = ref<string | null>(null);
const editMovieLibForm = ref({ label: '', root_path: '', category: 'movie' });
const ignoredPaths = ref<string[]>([]);

async function loadIgnored() {
  try {
    const res = await movieApi.getIgnoredMovies();
    ignoredPaths.value = res.paths || [];
  } catch {}
}

watch(
  () => props.visible,
  (v) => {
    if (v) void loadIgnored();
  }
);

async function handleRestoreIgnored(p: string) {
  try {
    const res = await movieApi.restoreIgnoredMovie(p);
    ignoredPaths.value = res.paths || [];
    emit('restored-ignored');
    showToast(p ? '已恢复该影片扫描资格，重新扫描即可回归影视墙' : '已清空忽略名单', 'ok');
  } catch (err: any) {
    showToast('恢复失败: ' + err.message, 'error');
  }
}

function submitAdd(pathOverride?: string) {
  const rootPath = (pathOverride ?? newLibPath.value).trim();
  if (!rootPath) return;
  const parts = rootPath.split('/').filter(Boolean);
  const label = newLibLabel.value.trim() || (parts.length ? parts[parts.length - 1] : '影视目录');
  emit('add-library', { label, rootPath, category: newLibCat.value });
  newLibLabel.value = '';
  newLibPath.value = '';
}

function startEdit(l: MovieLibrary) {
  editingMovieLibId.value = l.library_id;
  editMovieLibForm.value = { label: l.label, root_path: l.root_path, category: l.category || 'movie' };
}

function saveEdit(lid: string) {
  emit('update-library', lid, { ...editMovieLibForm.value });
  editingMovieLibId.value = null;
}
</script>

<template>
  <div v-if="visible" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box" style="max-width: 680px;">
      <div class="modal-header">
        <span>⚙️ 影视库目录管理</span>
        <button class="modal-close" @click="emit('close')">✕</button>
      </div>

      <div class="toolbar">
        <select v-model="newLibCat" title="影视分类">
          <option value="movie">🎥 电影</option>
          <option value="series">📺 剧集</option>
          <option value="anime">🌸 动漫</option>
          <option v-if="!hideJav" value="jav">🔞 JAV</option>
        </select>
        <input v-model="newLibLabel" type="text" placeholder="库名称 (如: 日漫 / 电影)" style="max-width: 140px;" />
        <input v-model="newLibPath" type="text" placeholder="NAS 影视目录路径" style="flex: 1;" />
        <button class="btn-sm" @click="showFolderPicker = true">📂 浏览</button>
        <button class="primary btn-sm" @click="submitAdd()">+ 添加</button>
      </div>

      <div style="display: flex; flex-direction: column; gap: 8px; max-height: 360px; overflow-y: auto;">
        <div v-for="l in libraries.filter(lib => !hideJav || lib.category !== 'jav')" :key="l.library_id" class="row-card" style="flex-direction: column; align-items: stretch; gap: 8px;">
          <div style="display: flex; align-items: center; justify-content: space-between; width: 100%; gap: 10px;">
            <div>
              <span class="tag" style="margin-right: 8px;">{{ categoryLabel(l.category) }}</span>
              <strong style="color: var(--ui-text-strong);">{{ l.label }}</strong>
              <span class="pill" style="margin-left: 8px;">{{ l.movie_count }} 部</span>
              <div style="font-size: 12px; color: var(--muted);">{{ l.root_path }}</div>
            </div>
            <div style="display: flex; gap: 6px;">
              <button class="btn-sm" @click="startEdit(l)">✏️ 修改</button>
              <button class="danger btn-sm" @click="emit('delete-library', l.library_id)">移除</button>
            </div>
          </div>
          <div v-if="editingMovieLibId === l.library_id" style="display: flex; flex-wrap: wrap; gap: 8px; padding-top: 8px; border-top: 1px solid var(--border); align-items: center;">
            <select v-model="editMovieLibForm.category">
              <option value="movie">🎥 电影</option>
              <option value="series">📺 剧集</option>
              <option value="anime">🌸 动漫</option>
              <option v-if="!hideJav" value="jav">🔞 JAV</option>
            </select>
            <input v-model="editMovieLibForm.label" type="text" placeholder="名称" style="max-width: 140px;" />
            <input v-model="editMovieLibForm.root_path" type="text" placeholder="目录路径" style="flex: 1;" />
            <button class="primary btn-sm" @click="saveEdit(l.library_id)">保存</button>
            <button class="btn-sm" @click="editingMovieLibId = null">取消</button>
          </div>
        </div>
      </div>

      <!-- 已移出影视墙（扫描忽略）列表 -->
      <div v-if="ignoredPaths.length" style="margin-top: 12px; padding-top: 12px; border-top: 1px solid var(--border); display: flex; flex-direction: column; gap: 6px;">
        <div style="display: flex; align-items: center; justify-content: space-between;">
          <strong style="font-size: 13px; color: var(--ui-text-strong);">🧹 已移出影视墙的路径 ({{ ignoredPaths.length }}，重扫不再自动恢复)</strong>
          <button class="btn-sm" @click="handleRestoreIgnored('')">全部恢复</button>
        </div>
        <div style="max-height: 150px; overflow-y: auto; display: flex; flex-direction: column; gap: 4px;">
          <div v-for="ip in ignoredPaths" :key="ip" class="row-card" style="padding: 6px 10px; background: var(--surface2); justify-content: space-between; gap: 8px;">
            <span style="font-size: 11px; color: var(--muted); word-break: break-all;">{{ ip }}</span>
            <button class="btn-sm" style="flex-shrink: 0;" @click="handleRestoreIgnored(ip)">↩ 恢复扫描</button>
          </div>
        </div>
      </div>
    </div>

    <FolderPickerModal
      :visible="showFolderPicker"
      @close="showFolderPicker = false"
      @select="newLibPath = $event"
      @select-and-add="submitAdd($event)"
    />
  </div>
</template>

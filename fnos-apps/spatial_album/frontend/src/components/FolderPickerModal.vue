<script setup lang="ts">
import { ref, watch } from 'vue';
import { api } from '../api/client';
import type { FolderItem } from '../types';

const props = defineProps<{
  visible: boolean;
  initialPath?: string;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'select', path: string): void;
  (e: 'select-and-add', path: string): void;
}>();

const currentPath = ref('');
const parentPath = ref('');
const folders = ref<FolderItem[]>([]);
const loading = ref(false);
const error = ref('');

async function loadDir(path: string = '') {
  loading.value = true;
  error.value = '';
  try {
    const res = await api.browseDirectory(path);
    currentPath.value = res.current_path;
    parentPath.value = res.parent_path;
    folders.value = res.folders || [];
  } catch (err: any) {
    error.value = err.message || '加载目录失败';
  } finally {
    loading.value = false;
  }
}

watch(
  () => props.visible,
  (val) => {
    if (val) {
      loadDir(props.initialPath || '');
    }
  }
);

function handleSelectCurrent(addNow = false) {
  if (currentPath.value) {
    if (addNow) {
      emit('select-and-add', currentPath.value);
    } else {
      emit('select', currentPath.value);
    }
    emit('close');
  }
}
</script>

<template>
  <div v-if="visible" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box" style="max-width: 620px;">
      <div class="modal-header">
        <span>📂 浏览并选择 NAS 目录</span>
        <button class="modal-close" @click="emit('close')">✕</button>
      </div>

      <div style="display: flex; gap: 8px; align-items: center; background: var(--surface2); padding: 8px 12px; border-radius: 8px; font-size: 13px;">
        <span style="color: var(--muted); white-space: nowrap;">当前路径:</span>
        <strong style="color: var(--accent); overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
          {{ currentPath || '根目录 (系统挂载磁盘列表)' }}
        </strong>
      </div>

      <div v-if="error" style="color: var(--err); font-size: 12px;">{{ error }}</div>

      <div style="min-height: 240px; max-height: 380px; overflow-y: auto; border: 1px solid var(--border); border-radius: 8px; background: var(--ui-surface-sunken); padding: 6px;">
        <div v-if="loading" style="padding: 24px; text-align: center; color: var(--muted);">正在读取目录...</div>
        <div v-else>
          <div
            v-if="parentPath"
            style="padding: 8px 12px; border-radius: 6px; cursor: pointer; display: flex; align-items: center; gap: 8px; color: var(--accent);"
            @click="loadDir(parentPath)"
          >
            <span>📁 .. (返回上一级)</span>
          </div>

          <div
            v-for="f in folders"
            :key="f.path"
            style="padding: 8px 12px; border-radius: 6px; cursor: pointer; display: flex; align-items: center; justify-content: space-between; gap: 8px; border-bottom: 1px solid rgba(255,255,255,0.03);"
            class="folder-row"
            @click="loadDir(f.path)"
          >
            <div style="display: flex; align-items: center; gap: 8px; overflow: hidden; text-overflow: ellipsis;">
              <span>{{ f.is_disk_root ? '💾' : '📁' }}</span>
              <span style="color: var(--ui-text-strong); font-weight: 500;">{{ f.name }}</span>
            </div>
            <span v-if="f.has_children" style="color: var(--muted); font-size: 11px;">下级目录 &gt;</span>
          </div>

          <div v-if="!folders.length && !loading" style="padding: 20px; text-align: center; color: var(--muted); font-size: 12px;">
            此目录下没有更多子文件夹
          </div>
        </div>
      </div>

      <div style="display: flex; justify-content: space-between; align-items: center;">
        <button class="btn-sm" @click="loadDir('')">🏠 回到磁盘根列表</button>
        <div style="display: flex; gap: 8px;">
          <button @click="emit('close')">取消</button>
          <button :disabled="!currentPath" @click="handleSelectCurrent(false)">
            仅填入路径
          </button>
          <button class="primary" :disabled="!currentPath" @click="handleSelectCurrent(true)">
            ✓ 选定并立即添加为图库
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.folder-row:hover {
  background: rgba(56, 189, 248, 0.12);
}
</style>

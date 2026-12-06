<script setup lang="ts">
import { onMounted, ref, watch } from 'vue';
import { api } from '../api/client';
import { useToast } from '../composables/useToast';
import { formatBytes } from '../composables/useFormat';
import type { DiskItem, LibraryItem, MountItem } from '../types';
import FolderPickerModal from './FolderPickerModal.vue';

const props = defineProps<{
  visible: boolean;
  photoIds: number[];
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'transferred'): void;
  (e: 'open-tasks'): void;
}>();

const { showToast } = useToast();

const disks = ref<DiskItem[]>([]);
const mounts = ref<MountItem[]>([]);
const libraries = ref<LibraryItem[]>([]);
const targetDir = ref('');
const mode = ref<'move' | 'copy'>('move');
const registerLib = ref(true);
const libLabel = ref('');
const libKind = ref<'album' | 'phone' | 'camera'>('album');
const submitting = ref(false);
const showPicker = ref(false);

async function loadTargets() {
  try {
    const [dRes, mRes, lRes] = await Promise.all([
      api.getSystemDisks(),
      api.getMounts(),
      api.getLibraries(),
    ]);
    disks.value = (dRes.disks || []).filter(d => d.writable);
    mounts.value = (mRes.mounts || []).filter(m => m.is_mounted);
    libraries.value = (lRes.libraries || []).filter(l => l.writable);
  } catch {}
}

watch(
  () => props.visible,
  (v) => {
    if (v) loadTargets();
  },
  { immediate: true }
);

onMounted(() => {
  if (props.visible) loadTargets();
});

function pickQuickDir(path: string, label: string = '') {
  targetDir.value = path;
  if (label && !libLabel.value) libLabel.value = label;
}

async function handleSubmit() {
  if (!props.photoIds.length) return;
  if (!targetDir.value.trim()) {
    showToast('请先选择或输入目标目录路径', 'warn');
    return;
  }
  submitting.value = true;
  try {
    const res = await api.transferPhotos({
      photo_ids: props.photoIds,
      target_dir: targetDir.value.trim(),
      mode: mode.value,
      register_target_library: registerLib.value,
      target_library_label: libLabel.value.trim(),
      target_source_kind: libKind.value,
      background: props.photoIds.length > 10,
    });
    if (res.queued) {
      showToast(`已创建后台传输任务 (${props.photoIds.length} 项)`, 'ok');
      emit('close');
      emit('open-tasks');
    } else {
      const done = res.result?.transferred ?? 0;
      showToast(`已${mode.value === 'move' ? '移动' : '复制'} ${done} / ${props.photoIds.length} 项 (含同名 RAW/Live)`, 'ok');
      emit('transferred');
      emit('close');
    }
  } catch (err: any) {
    showToast('转移失败: ' + err.message, 'error');
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <div v-if="visible" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box" style="max-width: 660px;">
      <div class="modal-header">
        <span>📦 转移 / 复制到其他硬盘目录 (已选 {{ photoIds.length }} 项)</span>
        <button class="modal-close" @click="emit('close')">✕</button>
      </div>

      <div style="font-size: 12px; color: var(--muted);">
        适合将混合盘中的照片/自拍视频快速归档转移到指定挂载硬盘（会自动连带同名 RAW 与 Live 动态视频一起迁移）。
      </div>

      <div style="display: flex; flex-direction: column; gap: 6px;">
        <span style="font-size: 12px; color: var(--ui-text-soft); font-weight: 600;">快捷选择已挂载硬盘 / 目标相册目录：</span>
        <div style="display: flex; flex-wrap: wrap; gap: 6px;">
          <button
            v-for="l in libraries"
            :key="l.library_id"
            class="btn-sm"
            :class="{ active: targetDir === l.root_path }"
            @click="pickQuickDir(l.root_path, l.label)"
          >
            📁 {{ l.label }}
          </button>
          <button
            v-for="m in mounts"
            :key="m.mount_id"
            class="btn-sm"
            :class="{ active: targetDir === m.mount_point }"
            @click="pickQuickDir(m.mount_point, m.label)"
          >
            🔌 {{ m.label }}
          </button>
          <button
            v-for="d in disks"
            :key="d.mount_point"
            class="btn-sm"
            :class="{ active: targetDir === d.mount_point }"
            @click="pickQuickDir(d.mount_point, d.label)"
          >
            💽 {{ d.label || d.mount_point }} (余 {{ formatBytes(d.free_bytes) }})
          </button>
        </div>
      </div>

      <div class="toolbar">
        <input v-model="targetDir" type="text" placeholder="目标硬盘绝对路径 (也可浏览具体子目录)" style="flex: 1; min-width: 240px;" />
        <button class="btn-sm" @click="showPicker = true">📂 浏览子目录</button>
      </div>

      <div style="display: flex; gap: 14px; flex-wrap: wrap; align-items: center;">
        <label class="chk-lbl">
          <input v-model="mode" type="radio" value="move" />
          <span>✂️ 移动 (转移后从原位置移除)</span>
        </label>
        <label class="chk-lbl">
          <input v-model="mode" type="radio" value="copy" />
          <span>📄 复制 (保留原文件)</span>
        </label>
      </div>

      <div style="display: flex; gap: 10px; flex-wrap: wrap; align-items: center;">
        <label class="chk-lbl">
          <input v-model="registerLib" type="checkbox" />
          <span>若目标目录尚未在相册中，自动注册为图库：</span>
        </label>
        <select v-if="registerLib" v-model="libKind">
          <option value="album">🖼️ 一般相册</option>
          <option value="phone">📱 手机备份</option>
          <option value="camera">📷 相机拍摄</option>
        </select>
        <input v-if="registerLib" v-model="libLabel" type="text" placeholder="图库名称 (可选)" style="max-width: 150px;" />
      </div>

      <div style="display: flex; justify-content: flex-end; gap: 10px; margin-top: 4px;">
        <button @click="emit('close')">取消</button>
        <button class="primary" :disabled="submitting || !targetDir.trim()" @click="handleSubmit">
          {{ submitting ? '处理中...' : (mode === 'move' ? '✂️ 立即转移' : '📄 立即复制') }}
        </button>
      </div>
    </div>

    <FolderPickerModal
      :visible="showPicker"
      @close="showPicker = false"
      @select="targetDir = $event"
      @select-and-add="targetDir = $event"
    />
  </div>
</template>

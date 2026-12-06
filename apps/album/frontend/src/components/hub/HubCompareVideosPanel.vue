<script setup lang="ts">
import { computed, ref } from 'vue';
import { api } from '../../api/client';
import { useToast } from '../../composables/useToast';

const props = defineProps<{
  paths: any[];
  hideJav?: boolean;
}>();

const { showToast } = useToast();

const selectedDirs = ref<string[]>([]);
const customDir = ref('');
const includeNonJav = ref(true);
const scanning = ref(false);
const deleting = ref(false);
const scanResult = ref<any | null>(null);
const checkedPaths = ref<Set<string>>(new Set());

const visiblePaths = computed(() =>
  (props.paths || []).filter((p) => !props.hideJav || !p.is_jav)
);

function toggleDir(pathStr: string) {
  if (selectedDirs.value.includes(pathStr)) {
    selectedDirs.value = selectedDirs.value.filter((d) => d !== pathStr);
  } else {
    selectedDirs.value = [...selectedDirs.value, pathStr];
  }
}

function addCustomDir() {
  const c = customDir.value.trim();
  if (!c) return;
  if (!selectedDirs.value.includes(c)) selectedDirs.value = [...selectedDirs.value, c];
  customDir.value = '';
}

async function handleScan() {
  if (!selectedDirs.value.length) return showToast('请至少选择一个要比对查重的目录', 'warn');
  scanning.value = true;
  checkedPaths.value = new Set();
  try {
    const res = await api.hubCompareScan(selectedDirs.value, includeNonJav.value);
    if (!res.success) throw new Error(res.error || '扫描失败');
    scanResult.value = res;
    showToast(
      res.group_count
        ? `发现 ${res.group_count} 组重复视频，可释放 ${res.total_reclaimable_str}`
        : '所选目录下未发现重复视频文件',
      res.group_count ? 'ok' : 'info'
    );
  } catch (err: any) {
    showToast('查重扫描失败: ' + err.message, 'error');
  } finally {
    scanning.value = false;
  }
}

function selectAllSmaller() {
  if (!scanResult.value?.duplicate_groups) return;
  const next = new Set<string>();
  for (const grp of scanResult.value.duplicate_groups) {
    for (const it of grp.items || []) {
      if (!it.recommended_keep) next.add(it.path);
    }
  }
  checkedPaths.value = next;
  showToast(`已智能勾选 ${next.size} 个较小冗余副本（体积最大者已自动保护）`, 'info');
}

function toggleChecked(p: string) {
  const next = new Set(checkedPaths.value);
  if (next.has(p)) next.delete(p);
  else next.add(p);
  checkedPaths.value = next;
}

async function handleDeleteSelected() {
  const list = Array.from(checkedPaths.value);
  if (!list.length) return showToast('请先勾选需要删除的冗余副本', 'warn');
  if (!confirm(`⚠️ 确认永久删除选中的 ${list.length} 个冗余视频文件，并同步清理其伴生字幕与空文件夹？`)) {
    return;
  }
  deleting.value = true;
  try {
    const res = await api.hubCompareDelete(list, scanResult.value?.roots || selectedDirs.value);
    if (!res.success) throw new Error(res.error || '清理失败');
    showToast(`清理完成：删除 ${res.deleted_count} 个副本，释放空间 ${res.freed_str}`, 'ok');
    await handleScan();
  } catch (err: any) {
    showToast('清理失败: ' + err.message, 'error');
  } finally {
    deleting.value = false;
  }
}
</script>

<template>
  <div style="display: flex; flex-direction: column; gap: 12px;">
    <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
      <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
        <div>
          <strong style="color: var(--ui-text-bright); font-size: 14px;">🆚 多盘 / 多目录视频智能比对查重与画质优选</strong>
          <div class="meta">支持单盘查重或跨多个硬盘/目录比对重复视频，按体积优劣排序，安全删除较小副本及其字幕和空目录</div>
        </div>
        <button class="primary btn-sm" :disabled="scanning || !selectedDirs.length" @click="handleScan">
          {{ scanning ? '⏳ 扫描中...' : '🔍 开始比对扫描' }}
        </button>
      </div>

      <div style="display: flex; flex-wrap: wrap; gap: 8px;">
        <label
          v-for="p in visiblePaths"
          :key="p.path"
          class="chk-lbl"
          style="padding: 6px 10px; border-radius: 8px; background: var(--surface2); border: 1px solid var(--border);"
        >
          <input :checked="selectedDirs.includes(p.path)" type="checkbox" @change="toggleDir(p.path)" />
          <span>{{ p.name }} <span class="meta">({{ p.path }})</span></span>
        </label>
      </div>

      <div class="toolbar" style="margin: 0;">
        <input
          v-model="customDir"
          type="text"
          placeholder="追加自定义磁盘或目录路径..."
          style="flex: 1; min-width: 220px;"
          @keyup.enter="addCustomDir"
        />
        <button class="btn-sm" @click="addCustomDir">+ 添加目录</button>
        <label class="chk-lbl">
          <input v-model="includeNonJav" type="checkbox" />
          <span>同时查重常规电影片名</span>
        </label>
      </div>
    </div>

    <div v-if="scanResult" style="display: flex; flex-direction: column; gap: 10px;">
      <div class="row-card" style="justify-content: space-between; flex-wrap: wrap; gap: 8px; background: var(--surface2);">
        <div class="meta">
          已扫描 <b>{{ scanResult.scanned_count }}</b> 个视频 · 发现 <b>{{ scanResult.group_count }}</b> 组重复 · 全部去重可释放
          <b style="color: #34d399;">{{ scanResult.total_reclaimable_str }}</b>
        </div>
        <div style="display: flex; gap: 8px; flex-wrap: wrap;">
          <button class="btn-sm" :disabled="!scanResult.group_count" @click="selectAllSmaller">⚡ 一键勾选所有较小副本</button>
          <button class="danger btn-sm" :disabled="deleting || !checkedPaths.size" @click="handleDeleteSelected">
            {{ deleting ? '清理中...' : `🗑️ 删除所选 (${checkedPaths.size})` }}
          </button>
        </div>
      </div>

      <div
        v-for="grp in scanResult.duplicate_groups"
        :key="grp.key"
        class="row-card"
        style="flex-direction: column; align-items: stretch; gap: 8px;"
      >
        <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
          <strong style="color: var(--ui-text-bright);">
            🎬 {{ grp.code }} <span class="tag">{{ grp.count }} 份副本</span>
          </strong>
          <span class="meta">可释放约 {{ grp.reclaimable_str }}</span>
        </div>

        <div
          v-for="it in grp.items"
          :key="it.path"
          class="row-card"
          style="padding: 8px 10px; background: var(--surface2); justify-content: space-between; flex-wrap: wrap; gap: 8px;"
          :style="it.recommended_keep ? 'border-color: rgba(16, 185, 129, 0.4);' : ''"
        >
          <label class="chk-lbl" style="flex: 1; min-width: 240px; align-items: flex-start;">
            <input :checked="checkedPaths.has(it.path)" type="checkbox" @change="toggleChecked(it.path)" />
            <div>
              <div style="font-size: 13px; color: var(--ui-text-strong);">
                <span v-if="it.recommended_keep" class="tag live" style="margin-right: 6px;">★ 体积最大(建议保留)</span>
                <span v-else class="tag" style="margin-right: 6px;">较小副本 (-{{ it.diff_str }})</span>
                {{ it.filename }}
              </div>
              <div class="meta">{{ it.path }} · {{ it.size_str }} · {{ it.mtime_str }}</div>
            </div>
          </label>
        </div>
      </div>
    </div>
  </div>
</template>

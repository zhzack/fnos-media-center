<script setup lang="ts">
import { ref, onMounted } from 'vue';
import { api } from '../api/client';
import { useToast } from '../composables/useToast';
import { formatBytes } from '../composables/useFormat';
import type { DiskItem, MountItem, LibraryItem } from '../types';
import FolderPickerModal from './FolderPickerModal.vue';
import AddMountModal from './AddMountModal.vue';

const { showToast } = useToast();
const emit = defineEmits<{
  (e: 'updated'): void;
  (e: 'open-tasks'): void;
}>();

const disks = ref<DiskItem[]>([]);
const mounts = ref<MountItem[]>([]);
const libraries = ref<LibraryItem[]>([]);
const loading = ref(false);

const showFolderPicker = ref(false);
const folderPickerInitialPath = ref('');
const showAddMountModal = ref(false);

const manualLibLabel = ref('');
const manualLibPath = ref('');
const manualLibKind = ref<'album' | 'phone' | 'camera'>('album');
const scanMsg = ref('');
const scanning = ref(false);

const editingMountId = ref<string | null>(null);
const editMountForm = ref({
  label: '',
  mount_type: 'smb',
  remote_target: '',
  username: '',
  password: '__KEEP__',
  auto_mount: true,
  remount: false,
});

const editingLibId = ref<string | null>(null);
const editLibForm = ref({ label: '', root_path: '', source_kind: 'album' });

async function refreshAll() {
  loading.value = true;
  try {
    const [disksRes, mountsRes, libsRes] = await Promise.all([
      api.getSystemDisks(),
      api.getMounts(),
      api.getLibraries(),
    ]);
    disks.value = disksRes.disks || [];
    mounts.value = mountsRes.mounts || [];
    libraries.value = libsRes.libraries || [];
  } catch (err: any) {
    showToast('加载存储与磁盘信息失败: ' + err.message, 'error');
  } finally {
    loading.value = false;
  }
}

onMounted(() => {
  refreshAll();
});

function openPickerForDisk(d: DiskItem) {
  folderPickerInitialPath.value = d.mount_point;
  showFolderPicker.value = true;
}

function handleFolderSelected(path: string) {
  manualLibPath.value = path;
  const parts = path.replace(/\\/g, '/').split('/').filter(Boolean);
  manualLibLabel.value = parts.length ? parts[parts.length - 1] : '新图库';
  showToast(`已选择目录: ${path}`, 'ok');
}

function isDiskRegistered(mountPoint: string): boolean {
  const norm = mountPoint.replace(/\/+$/, '') || '/';
  return libraries.value.some(l => (l.root_path.replace(/\/+$/, '') || '/') === norm);
}

async function handleQuickAddPath(path: string, customLabel?: string) {
  const cleanPath = path.trim();
  if (!cleanPath) return;
  const parts = cleanPath.replace(/\\/g, '/').split('/').filter(Boolean);
  const label = (customLabel || '').trim() || (parts.length ? parts[parts.length - 1] : '新图库');
  try {
    await api.addLibrary(label, cleanPath);
    showToast(`已添加图库「${label}」，正在扫描索引...`, 'ok');
    await refreshAll();
    await handleRescanIndex();
    emit('updated');
  } catch (err: any) {
    showToast('添加图库失败: ' + err.message, 'error');
  }
}

function sourceKindText(kind?: string): string {
  if (kind === 'phone') return '📱 手机备份';
  if (kind === 'camera') return '📷 相机拍摄';
  return '🖼️ 一般相册';
}

async function handleAddLibrary() {
  if (!manualLibPath.value.trim()) {
    showToast('请先选择或输入目录路径', 'warn');
    return;
  }
  try {
    await api.addLibrary(manualLibLabel.value.trim() || '新图库', manualLibPath.value.trim(), manualLibKind.value);
    showToast('已添加图库目录，正在自动扫描索引...', 'ok');
    manualLibLabel.value = '';
    manualLibPath.value = '';
    await refreshAll();
    await handleRescanIndex();
    emit('updated');
  } catch (err: any) {
    showToast('添加图库失败: ' + err.message, 'error');
  }
}

async function handleRemoveLibrary(libId: string) {
  if (!confirm('确定将该目录从相册索引中移除？（不会删除磁盘原照片）')) return;
  try {
    await api.deleteLibrary(libId);
    showToast('已移除图库索引', 'info');
    await refreshAll();
  } catch (err: any) {
    showToast('移除失败: ' + err.message, 'error');
  }
}

async function handleRescanIndex(background: boolean = false) {
  scanning.value = true;
  scanMsg.value = background ? '已提交后台扫描任务，请在任务中心查看进度...' : '正在全量扫描磁盘目录与识别图片、RAW、Live 实况照片，请稍候...';
  try {
    const res = await api.rescanIndex(true, false, background);
    if (res.queued) {
      showToast('已加入后台任务列表', 'ok');
      emit('open-tasks');
      return;
    }
    const r = res.result || {};
    scanMsg.value = `扫描完成：新增 ${r.added || 0}，更新 ${r.updated || 0}，清理 ${r.pruned || 0}，当前有效相片 ${r.total_active || 0} 张`;
    showToast('全量扫描完成！', 'ok');
    await refreshAll();
  } catch (err: any) {
    scanMsg.value = '扫描出错: ' + err.message;
    showToast('全量扫描失败: ' + err.message, 'error');
  } finally {
    scanning.value = false;
  }
}

function startEditMount(m: MountItem) {
  editingMountId.value = m.mount_id;
  editMountForm.value = {
    label: m.label,
    mount_type: m.mount_type,
    remote_target: m.remote_target,
    username: m.username || '',
    password: '__KEEP__',
    auto_mount: m.auto_mount,
    remount: m.is_mounted,
  };
}

async function saveEditMount(mountId: string) {
  try {
    await api.updateMount(mountId, editMountForm.value);
    editingMountId.value = null;
    showToast('挂载配置已更新', 'ok');
    await refreshAll();
  } catch (err: any) {
    showToast('更新挂载配置失败: ' + err.message, 'error');
  }
}

function startEditLib(l: LibraryItem) {
  editingLibId.value = l.library_id;
  editLibForm.value = {
    label: l.label,
    root_path: l.root_path,
    source_kind: l.source_kind || 'album',
  };
}

async function saveEditLib(libId: string) {
  try {
    await api.updateLibrary(libId, editLibForm.value);
    editingLibId.value = null;
    showToast('图库目录配置已更新', 'ok');
    await refreshAll();
    emit('updated');
  } catch (err: any) {
    showToast('更新图库失败: ' + err.message, 'error');
  }
}

async function handleMountTarget(m: MountItem) {
  try {
    await api.mountTarget(m.mount_id);
    showToast(`挂载 ${m.label} 成功`, 'ok');
    await refreshAll();
  } catch (err: any) {
    showToast(`挂载失败: ${err.message}`, 'error');
    await refreshAll();
  }
}

async function handleUnmountTarget(m: MountItem) {
  try {
    await api.unmountTarget(m.mount_id);
    showToast(`已卸载 ${m.label}`, 'info');
    await refreshAll();
  } catch (err: any) {
    showToast(`卸载失败: ${err.message}`, 'error');
    await refreshAll();
  }
}

async function handleDeleteMount(m: MountItem) {
  if (!confirm(`确定删除挂载配置「${m.label}」吗？`)) return;
  try {
    await api.deleteMount(m.mount_id);
    showToast(`已删除挂载配置`, 'info');
    await refreshAll();
  } catch (err: any) {
    showToast(`删除失败: ${err.message}`, 'error');
  }
}

async function handleAddMountAsLibrary(m: MountItem) {
  try {
    await api.addMountAsLibrary(m.mount_id, m.label);
    showToast(`已将「${m.label}」挂载点注册为相册图库！`, 'ok');
    await refreshAll();
  } catch (err: any) {
    showToast(`注册图库失败: ${err.message}`, 'error');
  }
}
</script>

<template>
  <div class="pane">
    <!-- Section 1: Disks Overview & Explorer -->
    <div style="display: flex; flex-direction: column; gap: 8px;">
      <div style="display: flex; align-items: center; justify-content: space-between;">
        <h3 style="font-size: 14px; font-weight: 700; color: var(--ui-text-strong); display: flex; align-items: center; gap: 8px;">
          <span>💾 宿主机物理硬盘与存储卷</span>
          <span class="meta">(共识别 {{ disks.length }} 个磁盘/存储分区)</span>
        </h3>
        <button class="btn-sm" @click="showFolderPicker = true; folderPickerInitialPath = ''">
          📂 全盘目录浏览器
        </button>
      </div>

      <div class="disk-grid">
        <div v-for="d in disks" :key="d.mount_point" class="disk-card">
          <div style="display: flex; align-items: center; justify-content: space-between; gap: 6px;">
            <strong style="font-size: 13px; color: var(--ui-text-strong); overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
              {{ d.label }}
            </strong>
            <span
              :class="['tag', d.writable ? 'art' : 'ro']"
              style="font-size: 9px;"
            >
              {{ d.writable ? '读写 (rw)' : '只读 (ro)' }}
            </span>
          </div>

          <div style="font-size: 11px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
            {{ d.mount_point }} · {{ d.fs_type }}
          </div>

          <div class="disk-bar-bg">
            <div
              :class="['disk-bar-fill', d.percent_used > 85 ? 'danger' : (d.percent_used > 70 ? 'warn' : '')]"
              :style="{ width: `${Math.min(100, d.percent_used)}%` }"
            ></div>
          </div>

          <div style="display: flex; align-items: center; justify-content: space-between; font-size: 11px; color: var(--muted);">
            <span>已用 {{ formatBytes(d.used_bytes) }} / {{ formatBytes(d.total_bytes) }}</span>
            <span style="font-weight: 600; color: var(--ui-text-soft);">{{ d.percent_used }}%</span>
          </div>

          <div style="display: flex; gap: 6px; margin-top: 4px;">
            <button class="btn-sm" style="flex: 1;" @click="openPickerForDisk(d)">
              📂 浏览目录
            </button>
            <button
              v-if="d.mount_point !== '/' && d.mount_point !== '/fs'"
              class="primary btn-sm"
              :disabled="scanning || isDiskRegistered(d.mount_point)"
              @click="handleQuickAddPath(d.mount_point, d.label)"
            >
              {{ isDiskRegistered(d.mount_point) ? '✓ 已在图库' : '+ 整盘设为图库' }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- Section 2: Remote Storage Mounts (SMB/NFS) -->
    <div style="display: flex; flex-direction: column; gap: 8px; margin-top: 14px;">
      <div style="display: flex; align-items: center; justify-content: space-between;">
        <h3 style="font-size: 14px; font-weight: 700; color: var(--ui-text-strong); display: flex; align-items: center; gap: 8px;">
          <span>🔗 远程网络存储与挂载管理 (SMB / CIFS / NFS)</span>
          <span class="meta">支持挂载局域网 Windows 共享、Mac 共享、群晖/外置 NAS</span>
        </h3>
        <button class="primary btn-sm" @click="showAddMountModal = true">
          + 添加网络共享挂载
        </button>
      </div>

      <div v-if="!mounts.length" style="padding: 24px; text-align: center; background: var(--surface); border: 1.5px dashed var(--border); border-radius: 10px; color: var(--muted); font-size: 13px;">
        暂未配置网络挂载。点击右上角「+ 添加网络共享挂载」可直连局域网 SMB / NFS 共享照片！
      </div>

      <div v-else style="display: flex; flex-direction: column; gap: 8px;">
        <div v-for="m in mounts" :key="m.mount_id" class="row-card" style="flex-direction: column; align-items: stretch; gap: 8px;">
          <div style="display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%;">
            <div style="display: flex; flex-direction: column; gap: 4px; overflow: hidden;">
              <div style="display: flex; align-items: center; gap: 8px;">
                <strong style="color: var(--ui-text-strong);">{{ m.label }}</strong>
                <span class="tag" style="background: rgba(56,189,248,0.15); border-color: var(--accent); color: var(--accent);">
                  {{ m.mount_type.toUpperCase() }}
                </span>
                <span v-if="m.is_mounted" class="tag art">🟢 已挂载</span>
                <span v-else-if="m.status === 'error'" class="tag" style="background: rgba(248,113,113,0.18); border-color: var(--err); color: var(--err);">
                  ⚠️ 挂载失败
                </span>
                <span v-else class="tag">⚪ 未挂载</span>
              </div>

              <div style="font-size: 12px; color: var(--muted); overflow: hidden; text-overflow: ellipsis;">
                源路径: <strong>{{ m.remote_target }}</strong> &rarr; 本地挂载点: {{ m.mount_point }}
              </div>

              <div v-if="m.error_msg" style="font-size: 11px; color: var(--err);">
                错误详情: {{ m.error_msg }}
              </div>

              <div v-if="m.is_mounted && m.disk_usage" style="font-size: 11px; color: var(--ui-ok-soft);">
                空间容量: 总计 {{ formatBytes(m.disk_usage.total_bytes) }} · 剩余 {{ formatBytes(m.disk_usage.free_bytes) }} (已用 {{ m.disk_usage.percent_used }}%)
              </div>
            </div>

            <div style="display: flex; gap: 6px; flex-shrink: 0;">
              <button
                v-if="!m.is_mounted"
                class="primary btn-sm"
                @click="handleMountTarget(m)"
              >
                ⚡ 执行挂载
              </button>
              <button
                v-else
                class="btn-sm"
                @click="handleUnmountTarget(m)"
              >
                ⏏ 卸载
              </button>

              <button
                v-if="m.is_mounted"
                class="btn-sm"
                title="将该挂载点添加到相册图库中扫描"
                @click="handleAddMountAsLibrary(m)"
              >
                ✨ 设为图库
              </button>

              <button class="btn-sm" @click="startEditMount(m)">✏️ 修改</button>

              <button
                class="danger btn-sm"
                @click="handleDeleteMount(m)"
              >
                删除
              </button>
            </div>
          </div>

          <!-- Inline Mount Editor -->
          <div v-if="editingMountId === m.mount_id" style="display: flex; flex-wrap: wrap; gap: 8px; padding-top: 8px; border-top: 1px solid var(--border); align-items: center;">
            <input v-model="editMountForm.label" type="text" placeholder="名称" style="max-width: 140px;" />
            <select v-model="editMountForm.mount_type">
              <option value="smb">SMB</option>
              <option value="nfs">NFS</option>
              <option value="local_bind">本地绑定</option>
            </select>
            <input v-model="editMountForm.remote_target" type="text" placeholder="源路径 (//ip/share 或 /vol00/...)" style="flex: 1; min-width: 200px;" />
            <input v-model="editMountForm.username" type="text" placeholder="用户名" style="max-width: 110px;" />
            <input v-model="editMountForm.password" type="password" placeholder="密码(留空保持原密码)" style="max-width: 130px;" />
            <label class="chk-lbl"><input v-model="editMountForm.auto_mount" type="checkbox" /><span>开机自挂</span></label>
            <label class="chk-lbl"><input v-model="editMountForm.remount" type="checkbox" /><span>保存后重挂载</span></label>
            <button class="primary btn-sm" @click="saveEditMount(m.mount_id)">💾 保存</button>
            <button class="btn-sm" @click="editingMountId = null">取消</button>
          </div>
        </div>
      </div>
    </div>

    <!-- Section 3: Active Photo Libraries -->
    <div style="display: flex; flex-direction: column; gap: 8px; margin-top: 14px;">
      <h3 style="font-size: 14px; font-weight: 700; color: var(--ui-text-strong); display: flex; align-items: center; gap: 8px;">
        <span>📁 当前相册已索引图库目录</span>
        <span class="meta">（所有相片、RAW 与 3D 关联均从以下目录检索）</span>
      </h3>

      <div class="toolbar" style="background: var(--surface); padding: 10px 14px; border-radius: 10px; border: 1px solid var(--border);">
        <select v-model="manualLibKind" title="相册目录来源类型 (将自动排除影视 NFO/海报目录)">
          <option value="album">🖼️ 一般相册</option>
          <option value="phone">📱 手机备份</option>
          <option value="camera">📷 相机拍摄</option>
        </select>
        <input v-model="manualLibLabel" type="text" placeholder="图库名称 (如: iPhone备份 / 索尼相机)" style="max-width: 190px;" />
        <input v-model="manualLibPath" type="text" placeholder="NAS 绝对路径 (可点击右侧浏览选择)" style="min-width: 300px; flex: 1;" />
        <button class="btn-sm" @click="showFolderPicker = true; folderPickerInitialPath = ''">
          📂 浏览目录选择
        </button>
        <button class="primary btn-sm" @click="handleAddLibrary">
          + 添加为图库
        </button>
        <button class="btn-sm" :disabled="scanning" @click="handleRescanIndex(true)">
          🔄 {{ scanning ? '正在扫描中...' : '后台扫描图库 (进任务列表)' }}
        </button>
      </div>

      <div v-if="scanMsg" class="meta" style="color: var(--accent); padding: 4px 8px;">
        {{ scanMsg }}
      </div>

      <div style="display: flex; flex-direction: column; gap: 8px;">
        <div v-for="l in libraries" :key="l.library_id" class="row-card" style="flex-direction: column; align-items: stretch; gap: 8px;">
          <div style="display: flex; align-items: center; justify-content: space-between; gap: 12px; width: 100%;">
            <div style="display: flex; flex-direction: column; gap: 4px;">
              <div style="display: flex; align-items: center; gap: 8px;">
                <strong style="color: var(--ui-text-strong);">{{ l.label }}</strong>
                <span class="tag">{{ sourceKindText(l.source_kind) }}</span>
                <span v-if="!l.exists" class="tag" style="color: var(--err); border-color: var(--err);">
                  🔴 路径不可用或未挂载
                </span>
                <span v-else-if="l.writable" class="tag art">🟢 可读写 (rw · 支持物理删除)</span>
                <span v-else class="tag ro">🟡 只读挂载 (ro · 仅逻辑回收站)</span>
              </div>
              <div style="font-size: 12px; color: var(--muted);">
                {{ l.root_path }}
                <span v-if="l.mount_note && !l.writable" style="color: var(--ui-warn-soft);">({{ l.mount_note }})</span>
              </div>
            </div>

            <div style="display: flex; gap: 6px;">
              <button class="btn-sm" @click="startEditLib(l)">✏️ 修改</button>
              <button class="danger btn-sm" @click="handleRemoveLibrary(l.library_id)">
                移除索引
              </button>
            </div>
          </div>

          <div v-if="editingLibId === l.library_id" style="display: flex; flex-wrap: wrap; gap: 8px; padding-top: 8px; border-top: 1px solid var(--border); align-items: center;">
            <select v-model="editLibForm.source_kind">
              <option value="album">🖼️ 一般相册</option>
              <option value="phone">📱 手机备份</option>
              <option value="camera">📷 相机拍摄</option>
            </select>
            <input v-model="editLibForm.label" type="text" placeholder="名称" style="max-width: 160px;" />
            <input v-model="editLibForm.root_path" type="text" placeholder="NAS 子目录路径" style="flex: 1; min-width: 240px;" />
            <button class="primary btn-sm" @click="saveEditLib(l.library_id)">💾 保存</button>
            <button class="btn-sm" @click="editingLibId = null">取消</button>
          </div>
        </div>
      </div>
    </div>

    <!-- Modals -->
    <FolderPickerModal
      :visible="showFolderPicker"
      :initial-path="folderPickerInitialPath"
      @close="showFolderPicker = false"
      @select="handleFolderSelected"
      @select-and-add="handleQuickAddPath($event)"
    />

    <AddMountModal
      :visible="showAddMountModal"
      @close="showAddMountModal = false"
      @created="refreshAll"
    />
  </div>
</template>

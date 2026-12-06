<script setup lang="ts">
import { ref, onMounted, onUnmounted } from 'vue';
import { api } from '../api/client';
import { useToast } from '../composables/useToast';
import ArtifactsView from './ArtifactsView.vue';
import type { ComputeNode, RemoteJob3D } from '../types';

const emit = defineEmits<{
  (e: 'updated'): void;
}>();

const { showToast } = useToast();

const nodes = ref<ComputeNode[]>([]);
const jobs = ref<RemoteJob3D[]>([]);
const selectedNodeId = ref('');

// Run 3D job form
const photoIdInput = ref('');
const uploadFile = ref<File | null>(null);
const jobTitle = ref('');
const submitting = ref(false);

// Add node modal
const showAddNode = ref(false);
const addMode = ref<'link' | 'ssh'>('link');

// Mode A: bootstrap link
const linkName = ref('Windows-GPU-PC');
const linkPlatform = ref('auto');
const linkWorkDir = ref('~/spatial-3d-lab');
const generatedCmds = ref<{ bash_cmd: string; ps1_cmd: string } | null>(null);

// Mode B: active SSH provisioning
const sshForm = ref({
  name: 'GPU-Worker',
  host: '',
  ssh_port: 22,
  username: '',
  password: '',
  platform: 'linux-cuda',
  work_dir: '~/spatial-3d-lab',
  auto_install_deps: true,
});
const provisioning = ref(false);
const provisionLog = ref('');

let pollTimer: number | null = null;

async function loadNodes() {
  try {
    const res = await api.getComputeNodes();
    nodes.value = res.nodes || [];
    jobs.value = res.jobs || [];
    if (!selectedNodeId.value && nodes.value.length) {
      selectedNodeId.value = nodes.value[0].node_id;
    }
  } catch {}
}

onMounted(() => {
  loadNodes();
  pollTimer = window.setInterval(loadNodes, 5000);
});
onUnmounted(() => {
  if (pollTimer !== null) clearInterval(pollTimer);
});

async function handleGenerateLink() {
  try {
    const res = await api.createBootstrapToken({
      node_name: linkName.value,
      platform: linkPlatform.value,
      work_dir: linkWorkDir.value,
    });
    generatedCmds.value = { bash_cmd: res.bash_cmd, ps1_cmd: res.ps1_cmd };
    showToast('已生成一键安装命令，在目标终端执行即可自动回连！', 'ok');
  } catch (err: any) {
    showToast('生成失败: ' + err.message, 'error');
  }
}

async function copyCmd(text: string) {
  await navigator.clipboard.writeText(text);
  showToast('已复制到剪贴板', 'ok', 1500);
}

async function handleProvisionSsh() {
  if (!sshForm.value.host || !sshForm.value.username || !sshForm.value.password) {
    return showToast('请填写完整的 SSH 地址、用户名和密码', 'warn');
  }
  provisioning.value = true;
  provisionLog.value = '正在连接目标机器并配置公钥与 3D 环境...';
  try {
    const res = await api.provisionNodeSsh(sshForm.value);
    provisionLog.value = res.logs || '配置成功！';
    showToast(`节点「${sshForm.value.name}」配置完成`, 'ok');
    await loadNodes();
  } catch (err: any) {
    provisionLog.value = '❌ 配置失败:\n' + err.message;
    showToast('SSH 配置失败: ' + err.message, 'error');
  } finally {
    provisioning.value = false;
  }
}

async function handleProbe(nid: string) {
  showToast('正在探测节点环境...', 'info');
  try {
    const res = await api.probeComputeNode(nid);
    showToast(`节点状态: ${res.node.status}`, res.node.status === 'ready' ? 'ok' : 'warn');
    await loadNodes();
  } catch (err: any) {
    showToast('探测失败: ' + err.message, 'error');
  }
}

async function handleDeleteNode(nid: string) {
  if (!confirm('确认移除此算力节点？')) return;
  await api.deleteComputeNode(nid);
  await loadNodes();
}

async function handleRun3D() {
  if (!selectedNodeId.value) return showToast('请先选择或配置一个外部算力节点', 'warn');
  submitting.value = true;
  try {
    if (uploadFile.value) {
      await api.run3dFromUpload(selectedNodeId.value, uploadFile.value, jobTitle.value);
      uploadFile.value = null;
    } else if (photoIdInput.value.trim()) {
      await api.run3dFromPhoto(selectedNodeId.value, Number(photoIdInput.value.trim()), jobTitle.value);
    } else {
      throw new Error('请上传图片或输入相册照片 ID');
    }
    showToast('已派发 3D 生成任务至远程算力节点！', 'ok');
    await loadNodes();
    emit('updated');
  } catch (err: any) {
    showToast('提交任务失败: ' + err.message, 'error');
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <div class="pane">
    <!-- Compute Nodes Section -->
    <div style="display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;">
      <div>
        <strong style="font-size: 15px; color: var(--ui-text-strong);">🖥️ 外部 3D 算力节点管理</strong>
        <span class="meta" style="margin-left: 8px;">支持 Mac Apple Silicon / NVIDIA CUDA / AMD ROCm 多设备接入</span>
      </div>
      <button class="primary" @click="showAddNode = true">+ 接入新算力设备</button>
    </div>

    <div class="disk-grid">
      <div v-for="n in nodes" :key="n.node_id" class="disk-card">
        <div style="display: flex; justify-content: space-between; align-items: center;">
          <strong style="color: var(--ui-text-strong);">{{ n.name }}</strong>
          <span :class="['tag', n.status === 'ready' ? 'art' : (n.status === 'offline' ? '' : 'ro')]">
            {{ n.status }}
          </span>
        </div>
        <div class="meta">{{ n.username }}@{{ n.host }}:{{ n.ssh_port }} · {{ n.platform }}</div>
        <div class="meta" style="font-size: 11px;">
          {{ n.capabilities?.gpu ? `GPU: ${n.capabilities.gpu}` : (n.capabilities?.torch ? `Torch ${n.capabilities.torch_ver}` : (n.capabilities?.error || '点击探测检查环境')) }}
        </div>
        <div style="display: flex; gap: 6px; margin-top: 4px;">
          <button class="btn-sm" @click="handleProbe(n.node_id)">🔍 探测</button>
          <button class="danger btn-sm" @click="handleDeleteNode(n.node_id)">移除</button>
        </div>
      </div>
    </div>

    <!-- Submit 3D Generation Task -->
    <div class="toolbar" style="background: var(--surface); padding: 12px 14px; border-radius: 10px; border: 1px solid var(--border);">
      <strong style="font-size: 13px;">✨ 提交 3D 高斯生成：</strong>
      <select v-model="selectedNodeId">
        <option v-for="n in nodes" :key="n.node_id" :value="n.node_id">
          调度至：{{ n.name }} ({{ n.host }})
        </option>
      </select>
      <input type="file" accept="image/*" @change="uploadFile = ($event.target as HTMLInputElement).files?.[0] || null" />
      <input v-model="photoIdInput" type="text" placeholder="或输入相册 Photo ID" style="max-width: 160px;" />
      <input v-model="jobTitle" type="text" placeholder="作品标题（可选）" style="max-width: 160px;" />
      <button class="primary" :disabled="submitting" @click="handleRun3D">
        {{ submitting ? '⏳ 提交中...' : '🚀 开始生成 3D' }}
      </button>
    </div>

    <!-- Active/Recent Jobs -->
    <div v-if="jobs.length" style="display: flex; flex-direction: column; gap: 6px;">
      <strong style="font-size: 14px;">⚙️ 远程 3D 推理任务队列</strong>
      <div v-for="j in jobs" :key="j.job_id" class="row-card">
        <div>
          <strong>{{ j.title }}</strong> <span class="tag">{{ j.node_name }}</span> <span :class="['tag', j.status === 'succeeded' ? 'art' : '']">{{ j.status }}</span>
          <div class="meta">{{ j.message }}</div>
        </div>
      </div>
    </div>

    <!-- Artifacts Gallery -->
    <div style="margin-top: 10px;">
      <strong style="font-size: 15px; color: var(--ui-text-strong); display: block; margin-bottom: 10px;">🧊 已生成 3D 与视频作品库</strong>
      <ArtifactsView @updated="emit('updated')" />
    </div>

    <!-- Add Compute Node Modal -->
    <div v-if="showAddNode" class="modal-backdrop" @click.self="showAddNode = false">
      <div class="modal-box" style="max-width: 720px;">
        <div class="modal-header">
          <span>➕ 接入外部 3D 算力设备</span>
          <button class="modal-close" @click="showAddNode = false">✕</button>
        </div>

        <div style="display: flex; gap: 8px;">
          <button :class="{ active: addMode === 'link' }" @click="addMode = 'link'">🔗 方式 1：生成终端安装链接（推荐）</button>
          <button :class="{ active: addMode === 'ssh' }" @click="addMode = 'ssh'">🔑 方式 2：SSH 账号密码主动配置</button>
        </div>

        <!-- Mode A: Bootstrap Link -->
        <div v-if="addMode === 'link'" style="display: flex; flex-direction: column; gap: 10px;">
          <div class="toolbar">
            <input v-model="linkName" type="text" placeholder="设备名称（如 Mac-M4 / RTX4090）" style="flex: 1;" />
            <select v-model="linkPlatform">
              <option value="auto">自动识别平台</option>
              <option value="macos-m4">macOS Apple Silicon</option>
              <option value="linux-cuda">Linux CUDA</option>
              <option value="windows-rocm">Windows GPU</option>
            </select>
            <input v-model="linkWorkDir" type="text" placeholder="工作目录" style="max-width: 180px;" />
            <button class="primary" @click="handleGenerateLink">生成安装命令</button>
          </div>

          <div v-if="generatedCmds" style="display: flex; flex-direction: column; gap: 10px;">
            <div>
              <div class="meta" style="margin-bottom: 4px;">macOS / Linux 终端运行（自动配公钥、建环境并回调注册到飞牛）：</div>
              <div style="display: flex; gap: 8px;">
                <code style="flex: 1; background: var(--ui-bg); padding: 8px 10px; border-radius: 8px; border: 1px solid var(--border); word-break: break-all;">{{ generatedCmds.bash_cmd }}</code>
                <button class="btn-sm" @click="copyCmd(generatedCmds.bash_cmd)">复制</button>
              </div>
            </div>
            <div>
              <div class="meta" style="margin-bottom: 4px;">Windows PowerShell 运行：</div>
              <div style="display: flex; gap: 8px;">
                <code style="flex: 1; background: var(--ui-bg); padding: 8px 10px; border-radius: 8px; border: 1px solid var(--border); word-break: break-all;">{{ generatedCmds.ps1_cmd }}</code>
                <button class="btn-sm" @click="copyCmd(generatedCmds.ps1_cmd)">复制</button>
              </div>
            </div>
          </div>
        </div>

        <!-- Mode B: Active SSH Provisioning -->
        <div v-else style="display: flex; flex-direction: column; gap: 10px;">
          <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px;">
            <input v-model="sshForm.name" type="text" placeholder="节点名称（如 台式机-GPU）" />
            <select v-model="sshForm.platform">
              <option value="linux-cuda">Linux (CUDA)</option>
              <option value="macos-m4">macOS (Apple Silicon MPS)</option>
              <option value="windows-rocm">Windows (OpenSSH + GPU)</option>
            </select>
            <input v-model="sshForm.host" type="text" placeholder="目标设备局域网 IP" />
            <input v-model.number="sshForm.ssh_port" type="number" placeholder="SSH 端口 (22)" />
            <input v-model="sshForm.username" type="text" placeholder="SSH 用户名" />
            <input v-model="sshForm.password" type="password" placeholder="SSH 密码（仅用于初始化写入公钥）" />
          </div>
          <input v-model="sshForm.work_dir" type="text" placeholder="远程工作目录（如 ~/spatial-3d-lab）" />
          <label class="chk-lbl">
            <input v-model="sshForm.auto_install_deps" type="checkbox" />
            <span>自动初始化 Python `.venv` 并安装基础依赖</span>
          </label>
          <button class="primary" :disabled="provisioning" @click="handleProvisionSsh">
            {{ provisioning ? '⏳ 正在连接并配置中...' : '🚀 立即连接并自动配置' }}
          </button>
          <pre v-if="provisionLog" style="background: var(--ui-bg-deep); padding: 10px; border-radius: 8px; font-size: 12px; max-height: 220px; overflow: auto; white-space: pre-wrap;">{{ provisionLog }}</pre>
        </div>
      </div>
    </div>
  </div>
</template>

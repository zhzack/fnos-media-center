<script setup lang="ts">
import { ref } from 'vue';
import { api } from '../api/client';
import { useToast } from '../composables/useToast';

const props = defineProps<{
  visible: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'created'): void;
}>();

const { showToast } = useToast();

const label = ref('');
const mountType = ref<'smb' | 'nfs' | 'local_bind'>('smb');
const remoteTarget = ref('');
const username = ref('');
const password = ref('');
const options = ref('');
const autoMount = ref(true);
const performMountNow = ref(true);
const loading = ref(false);
const error = ref('');

async function handleSubmit() {
  if (!label.value.trim()) {
    error.value = '请输入挂载名称';
    return;
  }
  if (!remoteTarget.value.trim()) {
    error.value = '请输入远程目标路径 (如 //192.168.1.100/share)';
    return;
  }

  loading.value = true;
  error.value = '';
  try {
    await api.createMount({
      label: label.value.trim(),
      mount_type: mountType.value,
      remote_target: remoteTarget.value.trim(),
      username: username.value.trim(),
      password: password.value,
      options: options.value.trim(),
      auto_mount: autoMount.value,
      perform_mount_now: performMountNow.value,
    });
    showToast(`已成功添加${mountType.value.toUpperCase()}挂载配置`, 'ok');
    emit('created');
    emit('close');
    label.value = '';
    remoteTarget.value = '';
    username.value = '';
    password.value = '';
  } catch (err: any) {
    error.value = err.message || '挂载失败';
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <div v-if="visible" class="modal-backdrop" @click.self="emit('close')">
    <div class="modal-box" style="max-width: 540px;">
      <div class="modal-header">
        <span>🔗 挂载网络共享存储 (SMB / NFS / 磁盘)</span>
        <button class="modal-close" @click="emit('close')">✕</button>
      </div>

      <div style="display: flex; flex-direction: column; gap: 12px; font-size: 13px;">
        <div>
          <label style="display: block; margin-bottom: 4px; color: var(--muted);">挂载协议类型</label>
          <select v-model="mountType" style="width: 100%;">
            <option value="smb">SMB / CIFS (Windows共享 / Mac / 路由器 / NAS)</option>
            <option value="nfs">NFS (Linux网络文件系统)</option>
            <option value="local_bind">本地磁盘 / 目录 Bind 挂载</option>
          </select>
        </div>

        <div>
          <label style="display: block; margin-bottom: 4px; color: var(--muted);">挂载显示名称</label>
          <input v-model="label" type="text" placeholder="如: 办公室PC相册、黑群晖照片库" style="width: 100%;" />
        </div>

        <div>
          <label style="display: block; margin-bottom: 4px; color: var(--muted);">
            {{ mountType === 'smb' ? '远程共享路径 (格式: //IP或主机名/共享名)' : (mountType === 'nfs' ? 'NFS 导出路径 (格式: IP:/导出路径)' : '源目录本地绝对路径') }}
          </label>
          <input
            v-model="remoteTarget"
            type="text"
            :placeholder="mountType === 'smb' ? '//192.168.1.100/photos' : (mountType === 'nfs' ? '192.168.1.100:/volume1/photos' : '/vol00/extra_disk/photos')"
            style="width: 100%;"
          />
        </div>

        <div v-if="mountType === 'smb'" style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px;">
          <div>
            <label style="display: block; margin-bottom: 4px; color: var(--muted);">用户名 (留空为访客)</label>
            <input v-model="username" type="text" placeholder="可留空" style="width: 100%;" />
          </div>
          <div>
            <label style="display: block; margin-bottom: 4px; color: var(--muted);">访问密码</label>
            <input v-model="password" type="password" placeholder="可留空" style="width: 100%;" />
          </div>
        </div>

        <div>
          <label style="display: block; margin-bottom: 4px; color: var(--muted);">高级挂载参数 (可选)</label>
          <input v-model="options" type="text" placeholder="如: vers=3.0 或 ro" style="width: 100%;" />
        </div>

        <div style="display: flex; gap: 16px; margin-top: 4px;">
          <label class="chk-lbl">
            <input v-model="performMountNow" type="checkbox" />
            <span>保存并立即执行挂载测试</span>
          </label>
          <label class="chk-lbl">
            <input v-model="autoMount" type="checkbox" />
            <span>服务启动时自动挂载</span>
          </label>
        </div>

        <div v-if="error" style="color: var(--err); background: rgba(248,113,113,0.1); border: 1px solid var(--err); padding: 8px 10px; border-radius: 6px;">
          ⚠️ {{ error }}
        </div>
      </div>

      <div style="display: flex; justify-content: flex-end; gap: 8px; margin-top: 8px;">
        <button @click="emit('close')">取消</button>
        <button class="primary" :disabled="loading" @click="handleSubmit">
          {{ loading ? '挂载中...' : '确认添加' }}
        </button>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue';
import { api } from '../api/client';
import { formatBytes } from '../composables/useFormat';
import { useToast } from '../composables/useToast';
import type { Artifact } from '../types';

const { showToast } = useToast();

const kind = ref('');
const query = ref('');
const artifacts = ref<Artifact[]>([]);
const loading = ref(false);

const selectedArtifact = ref<Artifact | null>(null);

async function loadData() {
  loading.value = true;
  try {
    const res = await api.getArtifacts(kind.value, query.value);
    artifacts.value = res.items || res.artifacts || [];
  } catch (err: any) {
    showToast('加载生成产物失败: ' + err.message, 'error');
  } finally {
    loading.value = false;
  }
}

onMounted(() => {
  loadData();
});

function openArtifact(a: Artifact) {
  selectedArtifact.value = a;
}

function closeArtifactModal() {
  selectedArtifact.value = null;
}

async function handleDeleteArtifact(artifactId: string) {
  if (!confirm('确定删除该产物及其关联文件吗？')) return;
  try {
    await api.deleteArtifact(artifactId);
    showToast('已删除产物', 'info');
    closeArtifactModal();
    await loadData();
  } catch (err: any) {
    showToast('删除失败: ' + err.message, 'error');
  }
}

function getPlyUrl(a: Artifact): string | null {
  const plyFile = (a.files || []).find(f => f.filename.endsWith('.ply'));
  return plyFile ? plyFile.url : null;
}

function getVideoUrl(a: Artifact): string | null {
  const vFile = (a.files || []).find(f => f.filename.endsWith('.mp4') || f.filename.endsWith('.gif'));
  return vFile ? vFile.url : null;
}
</script>

<template>
  <div class="pane">
    <div class="toolbar">
      <select v-model="kind" @change="loadData">
        <option value="">全部生成产物</option>
        <option value="model_3d">3D 高斯模型 (.ply)</option>
        <option value="video_export">剪辑视频 / GIF 导出</option>
      </select>

      <input
        v-model="query"
        type="text"
        placeholder="搜索标题 / 原图 / 算法..."
        @keyup.enter="loadData"
      />

      <button @click="loadData">🔄 刷新</button>
    </div>

    <div v-if="loading" class="sentinel">加载中...</div>
    <div v-else-if="!artifacts.length" class="sentinel">暂无关联的 3D 模型或视频成品</div>

    <div v-else class="grid">
      <div
        v-for="a in artifacts"
        :key="a.artifact_id"
        class="card"
        @click="openArtifact(a)"
      >
        <div class="badges-tl">
          <span class="tag art">{{ a.artifact_kind === 'model_3d' ? '3D PLY' : '视频' }}</span>
          <span class="tag">{{ a.method }}</span>
        </div>

        <div class="card-thumb-wrap">
          <img v-if="a.thumb_url" :src="a.thumb_url" loading="lazy" />
          <div v-else style="display: flex; align-items: center; justify-content: center; height: 100%; font-size: 36px;">
            🧊
          </div>
        </div>

        <div class="card-cap">{{ a.title || a.artifact_id }}</div>
      </div>
    </div>

    <!-- Artifact Modal -->
    <div v-if="selectedArtifact" class="modal-backdrop" @click.self="closeArtifactModal">
      <div class="modal-box">
        <div class="modal-header">
          <span>🧊 {{ selectedArtifact.title }}</span>
          <button class="modal-close" @click="closeArtifactModal">✕</button>
        </div>

        <div style="display: flex; gap: 8px; flex-wrap: wrap;">
          <span class="tag art">{{ selectedArtifact.artifact_kind }}</span>
          <span class="tag">{{ selectedArtifact.method }}</span>
          <span class="meta">{{ selectedArtifact.created_at }}</span>
        </div>

        <!-- Video Player if video export -->
        <div v-if="getVideoUrl(selectedArtifact)" style="text-align: center; margin: 8px 0;">
          <video
            :src="getVideoUrl(selectedArtifact)!"
            controls
            autoplay
            loop
            style="max-width: 100%; max-height: 320px; border-radius: 8px; border: 1px solid var(--border);"
          ></video>
        </div>

        <!-- 3D Viewer Launch Button -->
        <div v-if="getPlyUrl(selectedArtifact)" style="background: rgba(56, 189, 248, 0.1); border: 1px solid var(--accent); padding: 12px; border-radius: 8px; display: flex; align-items: center; justify-content: space-between;">
          <div>
            <strong>👓 网页版 Vision Pro 3DGS 视差播放器</strong>
            <div style="font-size: 11px; color: var(--muted);">支持真 3D 深度光流视差呼吸晃动与第一视角运镜</div>
          </div>
          <a
            :href="`/splat-viewer?ply_url=${encodeURIComponent(getPlyUrl(selectedArtifact) || '')}`"
            target="_blank"
            class="primary"
            style="text-decoration: none; padding: 6px 14px; border-radius: 8px; font-weight: 600; font-size: 13px;"
          >
            立即全屏播放
          </a>
        </div>

        <!-- Download Files -->
        <div>
          <h4 style="font-size: 13px; margin-bottom: 6px; color: var(--ui-text-strong);">产物文件列表：</h4>
          <div style="display: flex; flex-direction: column; gap: 6px;">
            <div
              v-for="f in selectedArtifact.files"
              :key="f.rel_path"
              style="display: flex; align-items: center; justify-content: space-between; background: var(--ui-surface-sunken); padding: 8px 12px; border-radius: 6px; border: 1px solid var(--border);"
            >
              <span style="font-size: 12px; font-family: monospace;">{{ f.filename }} ({{ formatBytes(f.size_bytes) }})</span>
              <a :href="`${f.url}?download=1`" :download="f.filename" style="color: var(--accent); font-size: 12px; text-decoration: none;">
                ⬇ 下载
              </a>
            </div>
          </div>
        </div>

        <div style="display: flex; justify-content: space-between; align-items: center; border-top: 1px solid var(--border); padding-top: 10px;">
          <button class="danger btn-sm" @click="handleDeleteArtifact(selectedArtifact.artifact_id)">
            🗑️ 彻底删除此产物
          </button>
          <button @click="closeArtifactModal">关闭</button>
        </div>
      </div>
    </div>
  </div>
</template>

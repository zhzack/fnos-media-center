<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted } from 'vue';
import type { Photo } from '../types';
import { formatBytes, formatDuration } from '../composables/useFormat';
import { api } from '../api/client';
import { useToast } from '../composables/useToast';
import { useSettings } from '../composables/useSettings';
import ProVideoPlayer from './ProVideoPlayer.vue';
import PhotoTransferModal from './PhotoTransferModal.vue';

const props = defineProps<{
  visible: boolean;
  photos: Photo[];
  currentIndex: number;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'update:currentIndex', idx: number): void;
  (e: 'deleted', photoId: number): void;
  (e: 'starred', photoId: number, starred: boolean): void;
}>();

const { showToast } = useToast();
const { appSettings } = useSettings();

const scale = ref(1);
const tx = ref(0);
const ty = ref(1);
const rot = ref(0);
const fit1to1 = ref(false);
const wheelMode = ref<'nav' | 'zoom'>('nav');
const autoLive = ref(appSettings.value.auto_play_live_photo);
watch(() => appSettings.value.auto_play_live_photo, (v) => { autoLive.value = v; });
const exifHudOpen = ref(true);
const showTransferModal = ref(false);

async function addVideoToPlaylist() {
  if (!currentPhoto.value) return;
  try {
    await api.addToPlaylist({
      media_kind: 'photo',
      media_id: currentPhoto.value.photo_id,
      episode_index: 0,
      title: currentPhoto.value.file_name,
      subtitle: '空间相册视频',
      video_path: currentPhoto.value.file_path,
      thumb_url: currentPhoto.value.thumb_url,
    });
    showToast(`已将「${currentPhoto.value.file_name}」加入待播清单`, 'ok');
  } catch (err: any) {
    showToast('加入待播清单失败: ' + err.message, 'error');
  }
}

const currentPhoto = computed(() => {
  if (props.currentIndex >= 0 && props.currentIndex < props.photos.length) {
    return props.photos[props.currentIndex];
  }
  return null;
});

const isLivePlaying = ref(false);
const liveVideoRef = ref<HTMLVideoElement | null>(null);

const photo3dPlyUrl = ref<string | null>(null);
const photoVideoUrl = ref<string | null>(null);
const show3dBridgeModal = ref(false);
const defaultWorkbenchUrl = `${window.location.protocol}//${window.location.hostname}:8765`;
const labWorkbenchUrl = ref(localStorage.getItem('spatial_lab_workbench_url') || defaultWorkbenchUrl);

const workbenchPhotoUrl = computed(() => {
  const base = (labWorkbenchUrl.value || defaultWorkbenchUrl).replace(/\/+$/, '');
  if (!currentPhoto.value) return `${base}/`;
  return `${base}/?tab=nas&pick=${encodeURIComponent(`album:${currentPhoto.value.photo_id}`)}&open=1`;
});

function saveLabWorkbenchUrl() {
  localStorage.setItem('spatial_lab_workbench_url', labWorkbenchUrl.value);
  showToast('已保存工作台地址', 'info', 1500);
}

async function fetchPhoto3D() {
  photo3dPlyUrl.value = null;
  photoVideoUrl.value = null;
  if (!currentPhoto.value) return;
  if (currentPhoto.value.artifact_count && currentPhoto.value.artifact_count > 0) {
    try {
      const res = await api.getArtifacts('', '', currentPhoto.value.photo_id);
      const items = res.items || res.artifacts || [];
      for (const item of items) {
        const ply = (item.files || []).find(f => f.filename.endsWith('.ply'));
        if (ply && !photo3dPlyUrl.value) photo3dPlyUrl.value = ply.url;
        const vid = (item.files || []).find(f => f.filename.endsWith('.mp4') || f.filename.endsWith('.gif'));
        if (vid && !photoVideoUrl.value) photoVideoUrl.value = vid.url;
      }
    } catch {}
  }
}

let isDragging = false;
let startX = 0;
let startY = 0;
let origTx = 0;
let origTy = 0;

function resetTransform() {
  scale.value = 1;
  tx.value = 0;
  ty.value = 0;
  rot.value = 0;
  fit1to1.value = false;
  isLivePlaying.value = false;
}

watch(
  () => props.currentIndex,
  () => {
    resetTransform();
    fetchPhoto3D();
    if (autoLive.value && currentPhoto.value?.has_live_photo) {
      setTimeout(() => {
        playLive();
      }, 300);
    }
  }
);

function prevPhoto() {
  if (props.currentIndex > 0) {
    emit('update:currentIndex', props.currentIndex - 1);
  }
}

function nextPhoto() {
  if (props.currentIndex < props.photos.length - 1) {
    emit('update:currentIndex', props.currentIndex + 1);
  }
}

function toggleFit1to1() {
  fit1to1.value = !fit1to1.value;
  scale.value = fit1to1.value ? 1.0 : 1.0;
  tx.value = 0;
  ty.value = 0;
}

function rotateLeft() {
  rot.value = (rot.value - 90) % 360;
}

function rotateRight() {
  rot.value = (rot.value + 90) % 360;
}

function playLive() {
  if (!currentPhoto.value?.has_live_photo) return;
  isLivePlaying.value = true;
  if (liveVideoRef.value) {
    liveVideoRef.value.currentTime = 0;
    liveVideoRef.value.play().catch(() => {});
  }
}

function stopLive() {
  isLivePlaying.value = false;
  if (liveVideoRef.value) {
    liveVideoRef.value.pause();
  }
}

function toggleStar() {
  if (!currentPhoto.value) return;
  const nextVal = !currentPhoto.value.starred;
  currentPhoto.value.starred = nextVal;
  api.starPhotos([currentPhoto.value.photo_id], nextVal).catch(() => {});
  showToast(nextVal ? '已收藏' : '已取消收藏', 'info', 1500);
  emit('starred', currentPhoto.value.photo_id, nextVal);
}

async function handleDelete() {
  if (!currentPhoto.value) return;
  const p = currentPhoto.value;
  try {
    await api.batchDeletePhotos([p.photo_id]);
    showToast(`已将 ${p.file_name} 移入回收站`, 'info', 3000);
    emit('deleted', p.photo_id);
    if (props.photos.length > 1) {
      nextPhoto();
    } else {
      emit('close');
    }
  } catch (err: any) {
    showToast(`删除失败: ${err.message}`, 'error');
  }
}

function handleWheel(e: WheelEvent) {
  e.preventDefault();
  if (e.ctrlKey || wheelMode.value === 'zoom') {
    const factor = e.deltaY < 0 ? 1.15 : 0.87;
    scale.value = Math.max(0.4, Math.min(6.0, scale.value * factor));
  } else {
    if (e.deltaY > 0) nextPhoto();
    else prevPhoto();
  }
}

function handleMouseDown(e: MouseEvent) {
  if (e.button !== 0) return;
  isDragging = true;
  startX = e.clientX;
  startY = e.clientY;
  origTx = tx.value;
  origTy = ty.value;
}

function handleMouseMove(e: MouseEvent) {
  if (!isDragging) return;
  tx.value = origTx + (e.clientX - startX);
  ty.value = origTy + (e.clientY - startY);
}

function handleMouseUp() {
  isDragging = false;
}

function handleKeyDown(e: KeyboardEvent) {
  if (!props.visible) return;
  if (e.key === 'Escape') {
    e.preventDefault();
    emit('close');
  } else if (e.key === 'ArrowLeft') {
    e.preventDefault();
    prevPhoto();
  } else if (e.key === 'ArrowRight') {
    e.preventDefault();
    nextPhoto();
  } else if (e.key.toLowerCase() === 'q') {
    e.preventDefault();
    rotateLeft();
  } else if (e.key.toLowerCase() === 'e') {
    e.preventDefault();
    rotateRight();
  } else if (e.key.toLowerCase() === 'i') {
    e.preventDefault();
    exifHudOpen.value = !exifHudOpen.value;
  } else if (e.key.toLowerCase() === 's') {
    e.preventDefault();
    toggleStar();
  } else if (e.key === 'Delete' || e.key === 'Backspace') {
    e.preventDefault();
    handleDelete();
  }
}

onMounted(() => {
  fetchPhoto3D();
  window.addEventListener('keydown', handleKeyDown);
  window.addEventListener('mousemove', handleMouseMove);
  window.addEventListener('mouseup', handleMouseUp);
});

onUnmounted(() => {
  window.removeEventListener('keydown', handleKeyDown);
  window.removeEventListener('mousemove', handleMouseMove);
  window.removeEventListener('mouseup', handleMouseUp);
});
</script>

<template>
  <div v-if="visible && currentPhoto" class="hv-viewer-wrap" @wheel="handleWheel">
    <!-- Topbar -->
    <div class="hv-topbar">
      <div style="display: flex; align-items: center; gap: 10px; overflow: hidden;">
        <span style="font-weight: 700; font-size: 14px; color: var(--ui-text-strong); overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
          {{ currentPhoto.file_name }}
        </span>
        <span class="pill">{{ currentIndex + 1 }} / {{ photos.length }}</span>
      </div>

      <div style="display: flex; align-items: center; gap: 8px;">
        <label v-if="currentPhoto.has_live_photo" class="chk-lbl" style="font-size: 11px;">
          <input v-model="autoLive" type="checkbox" />
          <span>实况自动播</span>
        </label>

        <button class="btn-sm" @click="wheelMode = (wheelMode === 'nav' ? 'zoom' : 'nav')">
          🖱 滚轮: {{ wheelMode === 'nav' ? '翻页' : '缩放' }}
        </button>

        <button class="btn-sm" @click="toggleFit1to1">
          {{ fit1to1 ? '适应窗口' : '1:1' }}
        </button>

        <button class="btn-sm" @click="rotateLeft">↺</button>
        <button class="btn-sm" @click="rotateRight">↻</button>
        <button class="btn-sm" @click="exifHudOpen = !exifHudOpen">ℹ️ EXIF</button>
        <button class="btn-sm" @click="toggleStar">
          {{ currentPhoto.starred ? '★ 已收藏' : '⭐ 收藏' }}
        </button>

        <!-- 3D Viewing & Generation Bridge -->
        <a
          v-if="photo3dPlyUrl"
          :href="`/splat-viewer?ply_url=${encodeURIComponent(photo3dPlyUrl)}`"
          target="_blank"
          class="btn-sm"
          style="background: rgba(56, 189, 248, 0.2); border-color: var(--accent); color: var(--ui-accent); text-decoration: none; display: inline-flex; align-items: center; gap: 4px; font-weight: 600;"
          title="打开 Vision Pro WebGL 3DGS 视差呼吸播放器"
        >
          👓 3D 模型
        </a>

        <button
          class="btn-sm"
          style="border-color: var(--ui-accent); color: var(--ui-accent); display: inline-flex; align-items: center; gap: 4px;"
          title="在 Spatial 3D Lab 工作台根据此图片生成 3D 模型或运镜"
          @click="show3dBridgeModal = true"
        >
          ✨ 生成 3D
        </button>

        <button
          v-if="currentPhoto.media_kind === 'video'"
          class="btn-sm"
          title="加入视频待播清单"
          @click="addVideoToPlaylist"
        >
          ➕ 待播
        </button>

        <button
          class="btn-sm"
          title="移动或复制到其他挂载硬盘目录"
          @click="showTransferModal = true"
        >
          📦 转移
        </button>

        <button class="danger btn-sm" @click="handleDelete">🗑️ 删除</button>
        <button class="modal-close" style="font-size: 22px; margin-left: 8px;" @click="emit('close')">✕</button>
      </div>
    </div>

    <PhotoTransferModal
      v-if="currentPhoto"
      :visible="showTransferModal"
      :photo-ids="[currentPhoto.photo_id]"
      @close="showTransferModal = false"
      @transferred="emit('deleted', currentPhoto.photo_id)"
    />

    <!-- Main Stage -->
    <div
      class="hv-stage"
      @mousedown="handleMouseDown"
      @dblclick="toggleFit1to1"
    >
      <div
        v-if="currentPhoto.media_kind === 'video' && currentPhoto.video_url"
        style="display: flex; align-items: center; justify-content: center; width: min(92vw, 1140px); max-height: 82vh;"
        @mousedown.stop
        @dblclick.stop
        @wheel.stop
      >
        <ProVideoPlayer
          :src="currentPhoto.video_url"
          media-kind="photo"
          :media-id="currentPhoto.photo_id"
          :title="currentPhoto.file_name" :autoplay="true"
          :aspect-hint="currentPhoto.width && currentPhoto.height ? currentPhoto.width / currentPhoto.height : 0"
        />
      </div>

      <div
        v-else
        class="hv-transform"
        :style="{
          transform: `translate(${tx}px, ${ty}px) scale(${scale}) rotate(${rot}deg)`,
          cursor: isDragging ? 'grabbing' : 'grab'
        }"
      >
        <img
          v-show="!isLivePlaying"
          :src="currentPhoto.view_url"
          style="max-width: 90vw; max-height: 80vh; object-fit: contain; pointer-events: none; border-radius: 4px; box-shadow: 0 16px 40px rgba(0,0,0,0.8);"
        />

        <video
          v-if="currentPhoto.has_live_photo && currentPhoto.live_video_url"
          ref="liveVideoRef"
          v-show="isLivePlaying"
          :src="currentPhoto.live_video_url"
          style="max-width: 90vw; max-height: 80vh; object-fit: contain; border-radius: 4px;"
          loop
          playsinline
        ></video>
      </div>

      <!-- Edge Navs -->
      <button
        v-if="currentIndex > 0"
        class="hv-edge-nav prev"
        @click.stop="prevPhoto"
      >
        ‹
      </button>

      <button
        v-if="currentIndex < photos.length - 1"
        class="hv-edge-nav next"
        @click.stop="nextPhoto"
      >
        ›
      </button>

      <!-- Live Photo Pill Trigger -->
      <button
        v-if="currentPhoto.has_live_photo"
        class="hv-live-trigger"
        @click.stop="isLivePlaying ? stopLive() : playLive()"
      >
        {{ isLivePlaying ? '⏹ 停止实况' : '◉ 播放实况短片' }}
      </button>

      <!-- 3D Splat Trigger -->
      <a
        v-if="photo3dPlyUrl"
        :href="`/splat-viewer?ply_url=${encodeURIComponent(photo3dPlyUrl)}`"
        target="_blank"
        class="hv-3d-trigger"
        title="全屏进入 WebGL2 3D 高斯视差播放器"
      >
        👓 视差播放 3D 高斯
      </a>
    </div>

    <!-- Floating EXIF HUD -->
    <div v-if="exifHudOpen" class="hv-hud-exif">
      <div style="font-weight: 700; border-bottom: 1px solid rgba(255,255,255,0.1); padding-bottom: 4px; display: flex; justify-content: space-between;">
        <span>📸 照片参数</span>
        <span style="font-size: 11px; color: var(--muted);">{{ currentPhoto.photo_day }}</span>
      </div>

      <div style="display: flex; flex-direction: column; gap: 4px; font-size: 11px; color: var(--ui-text-soft);">
        <div v-if="currentPhoto.camera_model">
          相机: <strong>{{ currentPhoto.camera_make ? `${currentPhoto.camera_make} ` : '' }}{{ currentPhoto.camera_model }}</strong>
        </div>
        <div v-if="currentPhoto.lens_model">镜头: {{ currentPhoto.lens_model }}</div>
        <div v-if="currentPhoto.focal_length || currentPhoto.f_number">
          曝光: {{ currentPhoto.focal_length }} · {{ currentPhoto.f_number }} · {{ currentPhoto.exposure_time }} · ISO {{ currentPhoto.iso }}
        </div>
        <div>
          规格: {{ currentPhoto.width ? `${currentPhoto.width} × ${currentPhoto.height} · ` : '' }}{{ currentPhoto.duration_sec ? `时长 ${formatDuration(currentPhoto.duration_sec)} · ` : '' }}{{ formatBytes(currentPhoto.file_size) }}
        </div>
        <div v-if="currentPhoto.city || currentPhoto.geo_text">
          📍 地点: {{ currentPhoto.city }} {{ currentPhoto.geo_text }}
        </div>
        <div v-if="photo3dPlyUrl" style="color: var(--ui-accent); font-weight: 600;">
          🧊 关联 3D 高斯模型: 已就绪
        </div>
        <div style="color: var(--muted); font-size: 10px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;">
          {{ currentPhoto.file_path }}
        </div>
      </div>
    </div>

    <!-- Spatial 3D Lab Bridge Modal -->
    <div v-if="show3dBridgeModal" class="modal-backdrop" @click.self="show3dBridgeModal = false">
      <div class="modal-box" style="max-width: 620px;">
        <div class="modal-header">
          <span>✨ 3D 高斯生成与工作台协同 (Spatial 3D Lab)</span>
          <button class="modal-close" @click="show3dBridgeModal = false">✕</button>
        </div>

        <div style="display: flex; flex-direction: column; gap: 12px; font-size: 13px; line-height: 1.6; color: var(--ui-text-soft);">
          <div style="background: rgba(56, 189, 248, 0.08); border: 1px solid rgba(56, 189, 248, 0.25); border-radius: 8px; padding: 12px;">
            <div style="font-weight: 600; color: var(--ui-accent); margin-bottom: 4px;">📸 当前选中照片</div>
            <div style="font-size: 12px; color: var(--ui-text-strong); font-family: monospace; word-break: break-all;">
              {{ currentPhoto.file_name }}
            </div>
            <div style="font-size: 11px; color: var(--muted); word-break: break-all; margin-top: 4px;">
              路径: {{ currentPhoto.file_path }}
            </div>
          </div>

          <div>
            <div style="font-weight: 600; color: var(--ui-text-strong); margin-bottom: 6px;">
              🖥️ Spatial 3D Lab 算力工作台地址
            </div>
            <div style="display: flex; gap: 8px;">
              <input
                v-model="labWorkbenchUrl"
                type="text"
                placeholder="http://127.0.0.1:8765"
                style="flex: 1;"
              />
              <button class="btn-sm" @click="saveLabWorkbenchUrl">保存</button>
            </div>
            <div style="font-size: 11px; color: var(--muted); margin-top: 4px;">
              工作台运行在您的 PC / Mac M4 算力机上（通过 <code>python -m spatial_lab.api_app</code> 启动，提供单图预裁剪、SHARP、Apple Object Capture、贝塞尔曲线运镜等专业算法）。
            </div>
          </div>

          <div style="background: rgba(255, 255, 255, 0.04); border-radius: 8px; padding: 10px 12px; font-size: 12px;">
            <div style="font-weight: 600; color: var(--ui-text-strong); margin-bottom: 4px;">💡 空间相册与工作台分工</div>
            <ol style="padding-left: 18px; margin: 0; display: flex; flex-direction: column; gap: 4px;">
              <li>飞牛相册（当前）负责海量照片存储、管理与 3D 成品集中呈现。</li>
              <li>点击下方按钮在工作台中打开，在「飞牛相册」或「上传生成」标签中进行<strong>预裁剪与 3D 高斯模型重建</strong>。</li>
              <li>生成完成后，工作台将<strong>自动通过 HTTP API 回传归档至飞牛相册</strong>，永久保留在「3D 与视频成品」中。</li>
            </ol>
          </div>
        </div>

        <div style="display: flex; justify-content: flex-end; gap: 10px; margin-top: 16px; border-top: 1px solid var(--border); padding-top: 12px;">
          <button @click="show3dBridgeModal = false">关闭</button>
          <a
            :href="workbenchPhotoUrl"
            target="_blank"
            class="primary"
            style="text-decoration: none; padding: 8px 18px; border-radius: 8px; font-weight: 600; font-size: 13px; display: inline-flex; align-items: center; gap: 6px;"
          >
            🚀 直达 Spatial 3D Lab 工作台
          </a>
        </div>
      </div>
    </div>

    <!-- Filmstrip Bottom -->
    <div class="hv-filmstrip sa-scroll--thin">
      <div
        v-for="(p, idx) in photos"
        :key="p.photo_id"
        :class="['hv-strip-thumb', { active: idx === currentIndex }]"
        @click="emit('update:currentIndex', idx)"
      >
        <img :src="p.thumb_url" loading="lazy" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.hv-viewer-wrap {
  position: fixed; inset: 0; z-index: 100;
  background: rgba(5, 8, 14, 0.96); backdrop-filter: blur(12px);
  display: flex; flex-direction: column;
}
.hv-topbar {
  display: flex; align-items: center; justify-content: space-between;
  padding: 10px 18px; border-bottom: 1px solid var(--border);
  background: rgba(9, 13, 20, 0.85); z-index: 10;
}
.hv-stage {
  flex: 1; position: relative; overflow: hidden;
  display: flex; align-items: center; justify-content: center;
}
.hv-transform {
  transition: transform 0.05s ease-out;
  display: flex; align-items: center; justify-content: center;
}
.hv-edge-nav {
  position: absolute; top: 50%; transform: translateY(-50%);
  width: 48px; height: 72px; border-radius: 8px;
  background: rgba(16, 23, 36, 0.6); border: 1px solid var(--border);
  color: #fff; font-size: 28px; cursor: pointer; display: flex; align-items: center; justify-content: center;
  transition: background 0.15s;
}
.hv-edge-nav:hover { background: rgba(56, 189, 248, 0.35); border-color: var(--accent); }
.hv-edge-nav.prev { left: 16px; }
.hv-edge-nav.next { right: 16px; }

.hv-live-trigger {
  position: absolute; bottom: 84px; left: calc(50% - 75px); transform: translateX(-50%);
  background: rgba(255, 255, 255, 0.95); color: var(--ui-bg); border: none;
  font-weight: 700; font-size: 12px; padding: 6px 14px; border-radius: 999px;
  box-shadow: 0 4px 16px rgba(0,0,0,0.5); cursor: pointer;
}

.hv-3d-trigger {
  position: absolute; bottom: 84px; left: calc(50% + 75px); transform: translateX(-50%);
  background: rgba(56, 189, 248, 0.95); color: var(--ui-bg); border: none;
  font-weight: 700; font-size: 12px; padding: 6px 14px; border-radius: 999px;
  box-shadow: 0 4px 16px rgba(56, 189, 248, 0.4); cursor: pointer; text-decoration: none;
  display: inline-flex; align-items: center; gap: 4px; z-index: 15;
}
.hv-3d-trigger:hover { background: var(--ui-accent); color: #000; }

.hv-hud-exif {
  position: absolute; top: 64px; right: 18px;
  background: rgba(16, 23, 36, 0.92); border: 1px solid var(--border);
  border-radius: 10px; padding: 12px 14px; max-width: 320px;
  display: flex; flex-direction: column; gap: 8px; backdrop-filter: blur(8px);
}

.hv-filmstrip {
  height: 68px; background: rgba(9, 13, 20, 0.9); border-top: 1px solid var(--border);
  display: flex; gap: 6px; overflow-x: auto; padding: 6px 14px; align-items: center;
}
.hv-strip-thumb {
  width: 52px; height: 52px; border-radius: 6px; overflow: hidden;
  border: 1.5px solid transparent; flex-shrink: 0; cursor: pointer; opacity: 0.6;
  transition: all 0.1s;
}
.hv-strip-thumb:hover { opacity: 0.9; }
.hv-strip-thumb.active { border-color: var(--accent); opacity: 1; transform: scale(1.05); }
.hv-strip-thumb img { width: 100%; height: 100%; object-fit: cover; }
</style>

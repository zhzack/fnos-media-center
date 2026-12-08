<script setup lang="ts">
import { ref, computed, watch, onMounted, onUnmounted, nextTick } from 'vue';
import { api, apiRequest } from '../api/client';
import { useToast } from '../composables/useToast';
import { useInfiniteScroll } from '../composables/useInfiniteScroll';
import { formatDateLabel, formatDuration } from '../composables/useFormat';
import type {
  Album,
  CameraFacet,
  FocalFacet,
  LibraryItem,
  LocationItem,
  OnThisDayData,
  Photo,
  TimelineYear,
} from '../types';
import PhotoMapModal from './PhotoMapModal.vue';
import PhotoTransferModal from './PhotoTransferModal.vue';

const props = defineProps<{
  mediaTypePreset?: 'all' | 'photo' | 'video';
}>();

const emit = defineEmits<{
  (e: 'open-photo', photo: Photo, allPhotos: Photo[], index: number): void;
  (e: 'show-help'): void;
  (e: 'updated'): void;
  (e: 'open-tasks'): void;
}>();

const showTransferModal = ref(false);
const showMapModal = ref(false);
const onThisDay = ref<OnThisDayData | null>(null);
const onThisDayCollapsed = ref(false);

const { showToast } = useToast();

const albumId = ref('all');
const libraryId = ref('');
const libraries = ref<LibraryItem[]>([]);
const albums = ref<Album[]>([]);
const yearMonth = ref('');
const location = ref('');
const cameraModel = ref('');
const focalLength = ref('');
const query = ref('');
const mediaType = ref<'all' | 'photo' | 'video'>(props.mediaTypePreset || 'all');
const hideRaw = ref(true);
const onlyLive = ref(false);
const only3d = ref(false);
const selectMode = ref(false);
const boxMode = ref(false);
const directPermanentDelete = ref(false);
const cardSize = ref(178);

const timelineYears = ref<TimelineYear[]>([]);
const locations = ref<LocationItem[]>([]);
const cameras = ref<CameraFacet[]>([]);
const focalLengths = ref<FocalFacet[]>([]);

const photos = ref<Photo[]>([]);
const offset = ref(0);
const limit = ref(60);
const hasMore = ref(false);
const loading = ref(false);
const sentinelRef = ref<HTMLElement | null>(null);

useInfiniteScroll(sentinelRef, () => !loading.value && hasMore.value, () => loadBatch(false));

const selectedIds = ref<Set<number>>(new Set());

// Group photos by day for sticky day headers
interface DayGroup {
  day: string;
  label: string;
  photos: Photo[];
}

const dayGroups = computed(() => {
  const groups: DayGroup[] = [];
  let curGroup: DayGroup | null = null;
  for (const p of photos.value) {
    const day = p.photo_day || 'unknown';
    if (!curGroup || curGroup.day !== day) {
      curGroup = {
        day,
        label: p.date_label || formatDateLabel(day),
        photos: [],
      };
      groups.push(curGroup);
    }
    curGroup.photos.push(p);
  }
  return groups;
});

async function refreshFilters() {
  try {
    const tlParams: Record<string, string> = {
      album_id: albumId.value,
      query: query.value,
      hide_paired_raw: String(hideRaw.value),
      only_with_3d: String(only3d.value),
      only_live: String(onlyLive.value),
      media_type: mediaType.value,
      location: location.value,
    };
    if (libraryId.value) tlParams.library_id = libraryId.value;
    const [albRes, locRes, tlRes, libRes, camRes] = await Promise.all([
      api.getAlbums(hideRaw.value),
      api.getLocations(albumId.value, hideRaw.value, mediaType.value, libraryId.value),
      api.getTimeline(tlParams),
      api.getLibraries(),
      api.getCameras(albumId.value, hideRaw.value, mediaType.value, libraryId.value),
    ]);
    albums.value = albRes.albums || [];
    locations.value = locRes.locations || [];
    timelineYears.value = tlRes.years || [];
    libraries.value = libRes.libraries || [];
    cameras.value = camRes.cameras || [];
    focalLengths.value = camRes.focal_lengths || [];
  } catch {}
}

async function loadOnThisDay() {
  try {
    const res = await api.getOnThisDay(hideRaw.value);
    onThisDay.value = res && res.total > 0 ? res : null;
  } catch {
    onThisDay.value = null;
  }
}

function selectCityFromMap(city: string) {
  location.value = city;
  showMapModal.value = false;
  void loadBatch(true);
}

const hasActivePhotoFilters = computed(() =>
  Boolean(
    albumId.value !== 'all' ||
      libraryId.value ||
      location.value ||
      cameraModel.value ||
      focalLength.value ||
      yearMonth.value ||
      query.value.trim() ||
      onlyLive.value ||
      only3d.value
  )
);

function resetPhotoFilters() {
  albumId.value = 'all';
  libraryId.value = '';
  location.value = '';
  cameraModel.value = '';
  focalLength.value = '';
  yearMonth.value = '';
  query.value = '';
  onlyLive.value = false;
  only3d.value = false;
  void refreshFilters();
  void loadBatch(true);
}

function sourceKindIcon(kind?: string): string {
  if (kind === 'phone') return '📱';
  if (kind === 'camera') return '📷';
  return '🖼️';
}

async function loadBatch(reset = false, initialLimit?: number) {
  if (reset) {
    offset.value = 0;
    hasMore.value = false;
    photos.value = [];
  } else if (loading.value || !hasMore.value) {
    return;
  }

  loading.value = true;
  try {
    const reqLimit = reset && initialLimit ? Math.min(600, Math.max(limit.value, initialLimit)) : limit.value;
    const params: Record<string, string> = {
      offset: String(offset.value),
      limit: String(reqLimit),
      hide_paired_raw: String(hideRaw.value),
      only_live: String(onlyLive.value),
      only_with_3d: String(only3d.value),
      media_type: mediaType.value,
      query: query.value,
    };
    if (yearMonth.value) params.year_month = yearMonth.value;
    if (location.value) params.location = location.value;
    if (cameraModel.value) params.camera_model = cameraModel.value;
    if (focalLength.value) params.focal_length = focalLength.value;
    if (libraryId.value) params.library_id = libraryId.value;

    const res = await api.getPhotos(albumId.value, params);
    hasMore.value = res.has_more;
    offset.value = res.next_offset;

    if (reset) {
      photos.value = res.photos || [];
    } else {
      photos.value.push(...(res.photos || []));
    }
    savePhotoBrowseState();
  } catch (err: any) {
    showToast('加载照片失败: ' + err.message, 'error');
  } finally {
    loading.value = false;
  }
}

function photoStateStorageKey(): string {
  return `spatial_album_photo_browse_${props.mediaTypePreset || 'all'}`;
}

function savePhotoBrowseState() {
  try {
    sessionStorage.setItem(
      photoStateStorageKey(),
      JSON.stringify({
        albumId: albumId.value,
        libraryId: libraryId.value,
        yearMonth: yearMonth.value,
        location: location.value,
        cameraModel: cameraModel.value,
        focalLength: focalLength.value,
        query: query.value,
        hideRaw: hideRaw.value,
        onlyLive: onlyLive.value,
        only3d: only3d.value,
        cardSize: cardSize.value,
        loadedCount: Math.max(limit.value, photos.value.length),
        scrollY: Math.round(window.scrollY || 0),
      })
    );
  } catch {}
}

let scrollSaveTimer: number | null = null;
function onWindowScroll() {
  if (scrollSaveTimer !== null) return;
  scrollSaveTimer = window.setTimeout(() => {
    scrollSaveTimer = null;
    savePhotoBrowseState();
  }, 180);
}

function readHashPhotoId(): number | null {
  const hash = window.location.hash || '';
  const qIdx = hash.indexOf('?');
  if (qIdx < 0) return null;
  const params = new URLSearchParams(hash.slice(qIdx + 1));
  const raw = params.get('photoId');
  const num = raw ? Number(raw) : NaN;
  return Number.isFinite(num) && num > 0 ? num : null;
}

async function restoreFromStorageAndHash() {
  let savedScrollY = 0;
  let savedCount = limit.value;
  try {
    const raw = sessionStorage.getItem(photoStateStorageKey());
    if (raw) {
      const st = JSON.parse(raw);
      if (st && typeof st === 'object') {
        if (typeof st.albumId === 'string') albumId.value = st.albumId;
        if (typeof st.libraryId === 'string') libraryId.value = st.libraryId;
        if (typeof st.yearMonth === 'string') yearMonth.value = st.yearMonth;
        if (typeof st.location === 'string') location.value = st.location;
        if (typeof st.cameraModel === 'string') cameraModel.value = st.cameraModel;
        if (typeof st.focalLength === 'string') focalLength.value = st.focalLength;
        if (typeof st.query === 'string') query.value = st.query;
        if (typeof st.hideRaw === 'boolean') hideRaw.value = st.hideRaw;
        if (typeof st.onlyLive === 'boolean') onlyLive.value = st.onlyLive;
        if (typeof st.only3d === 'boolean') only3d.value = st.only3d;
        if (typeof st.cardSize === 'number' && st.cardSize >= 130 && st.cardSize <= 260) cardSize.value = st.cardSize;
        if (typeof st.loadedCount === 'number' && st.loadedCount > limit.value) savedCount = st.loadedCount;
        if (typeof st.scrollY === 'number' && st.scrollY > 0) savedScrollY = st.scrollY;
      }
    }
  } catch {}

  await Promise.all([refreshFilters(), loadOnThisDay()]);
  await loadBatch(true, savedCount);
  while (photos.value.length < savedCount && hasMore.value && photos.value.length < 2400) {
    const prevLen = photos.value.length;
    await loadBatch(false);
    if (photos.value.length <= prevLen) break;
  }

  if (savedScrollY > 0) {
    await nextTick();
    window.scrollTo({ top: savedScrollY, behavior: 'instant' as ScrollBehavior });
    window.setTimeout(() => {
      window.scrollTo({ top: savedScrollY, behavior: 'instant' as ScrollBehavior });
    }, 120);
  }

  const targetPhotoId = readHashPhotoId();
  if (targetPhotoId) {
    const idx = photos.value.findIndex((p) => p.photo_id === targetPhotoId);
    if (idx >= 0) {
      emit('open-photo', photos.value[idx], photos.value, idx);
    } else {
      try {
        const res = await apiRequest<{ photo: Photo }>(`/api/v1/photos/${targetPhotoId}/detail`);
        if (res?.photo) {
          emit('open-photo', res.photo, [res.photo, ...photos.value], 0);
        }
      } catch {}
    }
  }
}

onMounted(async () => {
  window.addEventListener('scroll', onWindowScroll, { passive: true });
  window.addEventListener('beforeunload', savePhotoBrowseState);
  await restoreFromStorageAndHash();
});

onUnmounted(() => {
  savePhotoBrowseState();
  window.removeEventListener('scroll', onWindowScroll);
  window.removeEventListener('beforeunload', savePhotoBrowseState);
  if (scrollSaveTimer !== null) {
    clearTimeout(scrollSaveTimer);
    scrollSaveTimer = null;
  }
});

watch(
  () => props.mediaTypePreset,
  async (val) => {
    mediaType.value = val || 'all';
    await restoreFromStorageAndHash();
  }
);

function handleCardClick(p: Photo, idx: number) {
  if (selectMode.value) {
    toggleSelect(p.photo_id);
  } else {
    emit('open-photo', p, photos.value, idx);
  }
}

function toggleSelect(pid: number) {
  if (selectedIds.value.has(pid)) {
    selectedIds.value.delete(pid);
  } else {
    selectedIds.value.add(pid);
  }
}

function selectAllVisible() {
  photos.value.forEach(p => selectedIds.value.add(p.photo_id));
}

function clearSelection() {
  selectedIds.value.clear();
}

async function handleStarSelected() {
  const ids = Array.from(selectedIds.value);
  if (!ids.length) return;
  try {
    await api.starPhotos(ids, true);
    photos.value.forEach(p => {
      if (selectedIds.value.has(p.photo_id)) p.starred = true;
    });
    showToast(`已收藏 ${ids.length} 张照片`, 'ok', 2000);
    clearSelection();
  } catch (err: any) {
    showToast('收藏失败: ' + err.message, 'error');
  }
}

async function handleDeleteSelected() {
  const ids = Array.from(selectedIds.value);
  if (!ids.length) return;
  const perm = directPermanentDelete.value;
  if (perm && !confirm(`⚠️ 危险操作：确认永久彻底删除选中的 ${ids.length} 张照片？该操作直接销毁源文件！`)) {
    return;
  }

  try {
    const res = await api.batchDeletePhotos(ids, true, perm);
    const moved = res.result?.physical_moved ?? ids.length;
    showToast(perm ? `已永久彻底删除 ${moved} 张照片` : `已移入回收站 ${moved} 张照片`, 'ok', 3000);
    clearSelection();
    await loadBatch(true);
    emit('updated');
  } catch (err: any) {
    showToast('删除失败: ' + err.message, 'error');
  }
}

async function handleCreateAlbum() {
  const name = prompt('请输入新建相册名称：');
  if (!name || !name.trim()) return;
  try {
    await api.createAlbum(name.trim());
    showToast('已创建新相册', 'ok');
    await refreshFilters();
  } catch (err: any) {
    showToast('创建相册失败: ' + err.message, 'error');
  }
}

async function handleAddToAlbum() {
  const ids = Array.from(selectedIds.value);
  if (!ids.length) return;
  const targetAlb = albums.value.find(a => a.album_id !== 'all');
  if (!targetAlb) {
    showToast('请先新建一个相册', 'warn');
    return;
  }
  const albName = prompt(`请输入要加入的相册名称 (默认: ${targetAlb.name})`, targetAlb.name);
  if (!albName) return;
  const matched = albums.value.find(a => a.name === albName.trim());
  if (!matched || matched.album_id === 'all') {
    showToast('未找到该名称相册', 'warn');
    return;
  }
  try {
    await api.updateAlbumItems(Number(matched.album_id), ids, 'add');
    showToast(`已将 ${ids.length} 张照片加入相册「${matched.name}」`, 'ok');
    clearSelection();
  } catch (err: any) {
    showToast('加入相册失败: ' + err.message, 'error');
  }
}

async function open3dViewerForPhoto(p: Photo) {
  try {
    const res = await api.getArtifacts('', '', p.photo_id);
    const items = res.items || res.artifacts || [];
    for (const item of items) {
      const ply = (item.files || []).find(f => f.filename.endsWith('.ply'));
      if (ply) {
        window.open(`/splat-viewer?ply_url=${encodeURIComponent(ply.url)}`, '_blank');
        return;
      }
    }
    showToast('该照片已有关联产物，但暂无 .ply 3D模型', 'warn');
  } catch (err: any) {
    showToast('获取 3D 模型失败: ' + err.message, 'error');
  }
}
</script>

<template>
  <div class="pane">
    <!-- Toolbar -->
    <div class="toolbar">
      <select v-model="libraryId" @change="refreshFilters(); loadBatch(true)" title="按图库来源筛选 (手机备份 / 相机拍摄)">
        <option value="">🗂️ 全部图库来源</option>
        <option v-for="lib in libraries" :key="lib.library_id" :value="lib.library_id">
          {{ sourceKindIcon(lib.source_kind) }} {{ lib.label }}
        </option>
      </select>

      <select v-model="albumId" @change="loadBatch(true)">
        <option v-for="a in albums" :key="a.album_id" :value="a.album_id">
          {{ a.name }} ({{ a.photo_count }})
        </option>
      </select>

      <button @click="handleCreateAlbum">+ 新建相册</button>

      <select v-model="location" @change="loadBatch(true)">
        <option value="">📍 全部地点</option>
        <option v-for="l in locations" :key="l.city" :value="l.city">
          {{ l.city }} ({{ l.count }})
        </option>
      </select>

      <button v-if="locations.length" title="打开交互式城市足迹地图" @click="showMapModal = true">
        🗺️ 足迹地图
      </button>

      <select v-if="cameras.length" v-model="cameraModel" title="按相机型号筛选 EXIF 照片" @change="loadBatch(true)">
        <option value="">📷 全部相机</option>
        <option v-for="c in cameras" :key="c.model" :value="c.model">
          {{ c.model }} ({{ c.count }})
        </option>
      </select>

      <select v-if="focalLengths.length" v-model="focalLength" title="按镜头焦段筛选 EXIF 照片" @change="loadBatch(true)">
        <option value="">🔭 全部焦段</option>
        <option v-for="f in focalLengths" :key="f.focal_length" :value="f.focal_length">
          {{ f.focal_length }} ({{ f.count }})
        </option>
      </select>

      <button
        v-if="hasActivePhotoFilters"
        class="btn-sm"
        title="一键清空地点、相机、焦段、时间与搜索条件"
        @click="resetPhotoFilters"
      >
        ↺ 重置筛选
      </button>

      <input
        v-model="query"
        type="text"
        placeholder="搜索文件名 / 地点 / 相机 / 路径..."
        @keyup.enter="loadBatch(true)"
      />
      <button @click="loadBatch(true)">搜索</button>

      <select v-model="mediaType" @change="refreshFilters(); loadBatch(true)" title="筛选媒体类型">
        <option value="all">全部媒体</option>
        <option value="photo">📷 仅照片</option>
        <option value="video">🎬 仅视频</option>
      </select>

      <label class="chk-lbl" title="同一目录下已有 JPG/HEIC/PNG 时，自动隐藏同名 RAW 文件">
        <input v-model="hideRaw" type="checkbox" @change="loadBatch(true)" />
        <span>隐藏同名 RAW</span>
      </label>

      <button
        :class="{ active: onlyLive }"
        title="筛选苹果 iPhone Live 实况照片"
        @click="onlyLive = !onlyLive; loadBatch(true)"
      >
        ◉ 只看 Live 图
      </button>

      <button
        :class="{ active: only3d }"
        title="仅显示已关联 3D 模型或视频的作品"
        @click="only3d = !only3d; loadBatch(true)"
      >
        🧊 只看 3D
      </button>

      <button
        :class="{ active: selectMode }"
        @click="selectMode = !selectMode"
      >
        ☑️ 多选
      </button>

      <label
        class="chk-lbl"
        style="border: 1px solid rgba(248,113,113,0.35); padding: 4px 8px; border-radius: 8px; color: var(--ui-err-soft);"
        :style="{ background: directPermanentDelete ? 'rgba(248,113,113,0.22)' : '' }"
      >
        <input v-model="directPermanentDelete" type="checkbox" />
        <span>🔥 直接彻底删除</span>
      </label>

      <button title="查看快捷键与使用技巧" @click="emit('show-help')">
        ⌨️ 快捷键
      </button>

      <div class="size-wrap" title="调整网格缩略图大小">
        <span>🔍</span>
        <input v-model.number="cardSize" type="range" min="130" max="260" step="10" />
      </div>
    </div>

    <!-- 那年今日回忆条 -->
    <div
      v-if="onThisDay && onThisDay.photos.length && !query && !location && !cameraModel && !focalLength && !yearMonth"
      class="otd-box"
    >
      <div class="otd-head">
        <div class="otd-title">
          <strong>📅 {{ onThisDay.is_nearby ? `往年此时 (${onThisDay.label} 前后)` : `那年今日 · ${onThisDay.label}` }}</strong>
          <span class="otd-meta">跨越 {{ onThisDay.years.join(' / ') }} 年 · {{ onThisDay.total }} 张回忆</span>
        </div>
        <button class="btn-sm" @click="onThisDayCollapsed = !onThisDayCollapsed">
          {{ onThisDayCollapsed ? '展开 ⌄' : '收起 ⌃' }}
        </button>
      </div>
      <div v-if="!onThisDayCollapsed" class="otd-strip">
        <button
          v-for="(op, oIdx) in onThisDay.photos.slice(0, 18)"
          :key="op.photo_id"
          class="otd-card"
          :title="`${op.photo_day} · ${op.file_name}`"
          @click="emit('open-photo', op, onThisDay.photos, oIdx)"
        >
          <img :src="op.thumb_url" loading="lazy" :alt="op.file_name" />
          <span class="otd-yr">{{ (op.photo_day || '').slice(0, 4) }}年</span>
        </button>
      </div>
    </div>

    <!-- Timeline Year Chips -->
    <div class="chips">
      <button
        :class="['chip', { active: yearMonth === '' }]"
        @click="yearMonth = ''; loadBatch(true)"
      >
        全部时间
      </button>
      <button
        v-for="y in timelineYears"
        :key="y.year"
        :class="['chip', { active: yearMonth === y.year }]"
        @click="yearMonth = y.year; loadBatch(true)"
      >
        {{ y.label }} ({{ y.count }})
      </button>
    </div>

    <!-- Photo Grid -->
    <div
      class="grid"
      :style="{ '--card-size': `${cardSize}px` }"
    >
      <template v-for="grp in dayGroups" :key="grp.day">
        <div class="day-header">{{ grp.label }} ({{ grp.photos.length }})</div>

        <div
          v-for="(p, pIdx) in grp.photos"
          :key="p.photo_id"
          :class="['card', { selected: selectedIds.has(p.photo_id) }]"
          @click="handleCardClick(p, photos.indexOf(p))"
        >
          <div class="badges-tl">
            <span v-if="p.media_kind === 'video'" class="tag" style="background: rgba(14, 165, 233, 0.88); color: #fff; border-color: var(--ui-accent);">
              🎬 {{ formatDuration(p.duration_sec) || '视频' }}
            </span>
            <span v-if="p.has_live_photo" class="tag live">◉ LIVE</span>
            <span v-if="p.media_kind === 'raw'" class="tag raw">RAW</span>
            <span v-if="p.paired_raw_count > 0" class="tag raw">+RAW</span>
            <span
              v-if="p.artifact_count && p.artifact_count > 0"
              class="tag art"
              style="cursor: pointer;"
              title="点击直接全屏打开 Vision Pro 3DGS 视差查看器"
              @click.stop="open3dViewerForPhoto(p)"
            >
              👓 3D 成品
            </span>
          </div>

          <div class="badges-tr">
            <div
              v-if="selectMode || selectedIds.has(p.photo_id)"
              class="sel-box"
              @click.stop="toggleSelect(p.photo_id)"
            >
              {{ selectedIds.has(p.photo_id) ? '✓' : '' }}
            </div>
            <span v-if="p.starred" style="font-size: 14px; text-shadow: 0 1px 3px rgba(0,0,0,0.8);">⭐</span>
          </div>

          <div class="card-thumb-wrap">
            <img :src="p.thumb_url" loading="lazy" />
          </div>

          <div class="card-cap">{{ p.file_name }}</div>
        </div>
      </template>
    </div>

    <!-- Infinite scroll sentinel -->
    <div ref="sentinelRef" class="sentinel" style="text-align: center; padding: 20px; color: var(--muted); font-size: 13px;">
      <span v-if="loading">⏳ 正在自动加载更多...</span>
      <span v-else-if="hasMore">向下滚动自动加载更多</span>
      <span v-else-if="photos.length > 0">已展示全部 {{ photos.length }} 项</span>
    </div>

    <!-- Floating Batch Selection Bar -->
    <div v-if="selectedIds.size > 0" class="batch-bar">
      <span style="font-weight: 600; font-size: 13px;">已选 {{ selectedIds.size }} 张</span>
      <button class="btn-sm" @click="selectAllVisible">全选已加载 (Ctrl+A)</button>
      <button class="btn-sm" @click="clearSelection">取消 (Esc)</button>
      <button class="btn-sm" @click="handleStarSelected">⭐ 收藏</button>
      <button class="btn-sm" @click="handleAddToAlbum">📂 加入相册</button>
      <button class="primary btn-sm" @click="showTransferModal = true">📦 转移到其他盘</button>
      <button class="danger btn-sm" @click="handleDeleteSelected">
        {{ directPermanentDelete ? '🔥 彻底物理删除' : '🗑️ 移入回收站 (Del)' }}
      </button>
    </div>

    <PhotoMapModal
      :visible="showMapModal"
      :locations="locations"
      :active-city="location"
      @close="showMapModal = false"
      @select-city="selectCityFromMap"
    />

    <PhotoTransferModal
      :visible="showTransferModal"
      :photo-ids="Array.from(selectedIds)"
      @close="showTransferModal = false"
      @transferred="clearSelection(); refreshFilters(); loadBatch(true); emit('updated')"
      @open-tasks="showTransferModal = false; clearSelection(); emit('open-tasks')"
    />
  </div>
</template>

<style scoped>
.otd-box {
  margin-bottom: 12px;
  padding: 10px 14px;
  border-radius: 12px;
  background: linear-gradient(135deg, rgba(37, 99, 235, 0.14), rgba(124, 58, 237, 0.12));
  border: 1px solid rgba(96, 165, 250, 0.25);
}

.otd-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.otd-title {
  display: flex;
  align-items: baseline;
  gap: 10px;
  flex-wrap: wrap;
}

.otd-meta {
  font-size: 12px;
  color: var(--muted);
}

.otd-strip {
  display: flex;
  gap: 8px;
  overflow-x: auto;
  margin-top: 10px;
  padding-bottom: 4px;
}

.otd-card {
  position: relative;
  width: 96px;
  height: 96px;
  flex-shrink: 0;
  padding: 0;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid var(--border-subtle);
  background: var(--bg-sunken);
}

.otd-card img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.otd-yr {
  position: absolute;
  left: 4px;
  bottom: 4px;
  padding: 1px 5px;
  border-radius: 5px;
  background: rgba(0, 0, 0, 0.68);
  color: #ffffff;
  font-size: 10.5px;
  font-weight: 600;
}
</style>

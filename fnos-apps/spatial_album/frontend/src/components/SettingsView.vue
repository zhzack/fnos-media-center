<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { api } from '../api/client';
import { useToast } from '../composables/useToast';
import type { AppSettings, LibraryItem, MovieLibrary } from '../types';
import FolderPickerModal from './FolderPickerModal.vue';

const emit = defineEmits<{
  (e: 'open-tasks'): void;
  (e: 'updated'): void;
}>();

const { showToast } = useToast();

const settings = ref<AppSettings>({
  http_proxy: 'http://127.0.0.1:7897',
  tmdb_api_key: '',
  media_hub_url: 'http://127.0.0.1:8090',
  default_hide_raw: true,
  auto_skip_movie_libs: true,
  album_exclude_globs: '',
  jav_organize_inplace: true,
  scraper_sources: ['tmdb', 'bangumi', 'tvmaze', 'jikan', 'itunes', 'douban', 'jav'],
});

const photoLibs = ref<LibraryItem[]>([]);
const movieLibs = ref<MovieLibrary[]>([]);
const saving = ref(false);

// Quick inline edit buffers
const editingPhotoLib = ref<string | null>(null);
const editPhotoForm = ref({ label: '', root_path: '', source_kind: 'album' });

const editingMovieLib = ref<string | null>(null);
const editMovieForm = ref({ label: '', root_path: '', category: 'movie' });

// Subfolder quick assign modal
const showPicker = ref(false);
const pickerMode = ref<'photo' | 'movie'>('movie');
const pickerCategory = ref('movie');
const pickerSourceKind = ref('camera');

async function loadAll() {
  try {
    const [setRes, pRes, mRes] = await Promise.all([
      api.getSettings(),
      api.getLibraries(),
      api.getMovieLibraries(),
    ]);
    if (setRes.settings) settings.value = { ...settings.value, ...setRes.settings };
    photoLibs.value = pRes.libraries || [];
    movieLibs.value = mRes.libraries || [];
  } catch (err: any) {
    showToast('加载配置失败: ' + err.message, 'error');
  }
}

onMounted(loadAll);

async function saveSettings() {
  saving.value = true;
  try {
    const res = await api.updateSettings(settings.value);
    if (res.settings) settings.value = res.settings;
    showToast('全局系统配置已保存并立即生效', 'ok');
    emit('updated');
  } catch (err: any) {
    showToast('保存配置失败: ' + err.message, 'error');
  } finally {
    saving.value = false;
  }
}

function startEditPhotoLib(lib: LibraryItem) {
  editingPhotoLib.value = lib.library_id;
  editPhotoForm.value = {
    label: lib.label,
    root_path: lib.root_path,
    source_kind: lib.source_kind || 'album',
  };
}

async function savePhotoLib(libId: string) {
  try {
    await api.updateLibrary(libId, editPhotoForm.value);
    editingPhotoLib.value = null;
    showToast('相册目录配置已更新', 'ok');
    await loadAll();
    emit('updated');
  } catch (err: any) {
    showToast('更新失败: ' + err.message, 'error');
  }
}

function startEditMovieLib(lib: MovieLibrary) {
  editingMovieLib.value = lib.library_id;
  editMovieForm.value = {
    label: lib.label,
    root_path: lib.root_path,
    category: lib.category || 'movie',
  };
}

async function saveMovieLib(libId: string) {
  try {
    await api.updateMovieLibrary(libId, editMovieForm.value);
    editingMovieLib.value = null;
    showToast('影视库配置已更新', 'ok');
    await loadAll();
    emit('updated');
  } catch (err: any) {
    showToast('更新失败: ' + err.message, 'error');
  }
}

function openSubfolderAssign(mode: 'photo' | 'movie') {
  pickerMode.value = mode;
  showPicker.value = true;
}

async function handlePickedSubfolder(path: string) {
  const clean = path.trim();
  if (!clean) return;
  const parts = clean.replace(/\\/g, '/').split('/').filter(Boolean);
  const label = parts[parts.length - 1] || clean;
  try {
    if (pickerMode.value === 'photo') {
      await api.addLibrary(label, clean, pickerSourceKind.value);
      showToast(`已将子目录「${label}」加入相册图库`, 'ok');
    } else {
      await api.addMovieLibrary(label, clean, pickerCategory.value);
      showToast(`已将子目录「${label}」加入影视分类`, 'ok');
    }
    await loadAll();
    emit('updated');
  } catch (err: any) {
    showToast('挂载子目录失败: ' + err.message, 'error');
  }
}

async function triggerAlbumScanTask() {
  try {
    await api.rescanIndex(true, false, true);
    showToast('已创建「相册全量扫描」后台任务', 'ok');
    emit('open-tasks');
  } catch (err: any) {
    showToast('启动失败: ' + err.message, 'error');
  }
}

async function triggerMovieScanTask() {
  try {
    await api.rescanMovies(undefined, true);
    showToast('已创建「影视库扫描」后台任务', 'ok');
    emit('open-tasks');
  } catch (err: any) {
    showToast('启动失败: ' + err.message, 'error');
  }
}

async function triggerBatchScrapeTask() {
  try {
    await api.scrapeBatch({ only_unscraped: true });
    showToast('已创建「未刮削影片联网批量刮削」后台任务', 'ok');
    emit('open-tasks');
  } catch (err: any) {
    showToast('启动失败: ' + err.message, 'error');
  }
}

async function triggerBatchJavOrganize() {
  try {
    await api.organizeJavBatch({ only_unscraped: false });
    showToast('已创建「JAV 影片批量整理」后台任务', 'ok');
    emit('open-tasks');
  } catch (err: any) {
    showToast('启动失败: ' + err.message, 'error');
  }
}
</script>

<template>
  <div class="pane">
    <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px;">
      <div>
        <h2 style="margin: 0; font-size: 18px; color: #f8fafc;">⚙️ 系统全局配置与目录规则中心</h2>
        <div style="font-size: 12px; color: var(--muted); margin-top: 2px;">
          统一管理网络代理、刮削密钥、相册隔离过滤、子目录挂载归类及后台任务快捷触发
        </div>
      </div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap;">
        <button @click="emit('open-tasks')">📋 查看任务进度</button>
        <button class="primary" :disabled="saving" @click="saveSettings">
          {{ saving ? '保存中...' : '💾 保存全局配置' }}
        </button>
      </div>
    </div>

    <!-- Section 1: Scraper, Network Proxy & Hub -->
    <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 12px;">
      <strong style="color: #f1f5f9;">🌐 网络代理、刮削与 JAV 整理策略</strong>
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px;">
        <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
          <span>Clash / HTTP 代理地址 (用于 TMDB / R18.dev / Jikan / DMM)</span>
          <input v-model="settings.http_proxy" type="text" placeholder="http://127.0.0.1:7897 (留空则直连)" />
        </label>
        <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
          <span>TMDB API Key (可选自定义)</span>
          <input v-model="settings.tmdb_api_key" type="text" placeholder="TMDB v3 API Key" />
        </label>
        <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
          <span>Media Hub 搜片下载服务地址</span>
          <input v-model="settings.media_hub_url" type="text" placeholder="http://127.0.0.1:8090" />
        </label>
      </div>

      <div style="display: flex; flex-wrap: wrap; gap: 16px;">
        <label class="chk-lbl">
          <input v-model="settings.auto_skip_movie_libs" type="checkbox" />
          <span>相册扫描自动跳过影视目录与含 .nfo 目录</span>
        </label>
        <label class="chk-lbl">
          <input v-model="settings.default_hide_raw" type="checkbox" />
          <span>默认隐藏同名 RAW 原片</span>
        </label>
        <label class="chk-lbl">
          <input v-model="settings.jav_organize_inplace" type="checkbox" />
          <span>JAV 整理时自动按「前缀/番号/」规整子文件夹并裁切双封面</span>
        </label>
      </div>

      <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
        <span>相册自定义排除目录关键词 / 通配符 (逗号分隔，例如：*Temp*,*缩略图*,Cache)</span>
        <input v-model="settings.album_exclude_globs" type="text" placeholder="例如：*Temp*,*Screenshots*,下载暂存" />
      </label>
    </div>

    <!-- Section 2: Quick Task Actions -->
    <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
      <strong style="color: #f1f5f9;">🚀 后台批量任务与快捷整理</strong>
      <div style="display: flex; gap: 10px; flex-wrap: wrap;">
        <button class="btn-sm" @click="triggerAlbumScanTask">📷 后台扫描相册图库</button>
        <button class="btn-sm" @click="triggerMovieScanTask">🎬 后台扫描影视库</button>
        <button class="primary btn-sm" @click="triggerBatchScrapeTask">✨ 后台批量刮削未匹配影视</button>
        <button class="btn-sm" @click="triggerBatchJavOrganize">📦 后台批量整理归档 JAV 影片</button>
      </div>
    </div>

    <!-- Section 3: Editable Photo Libraries & Subfolder Mapping -->
    <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
      <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;">
        <strong style="color: #f1f5f9;">📷 相册大类下挂载的目录/子文件夹 ({{ photoLibs.length }})</strong>
        <div style="display: flex; gap: 8px; align-items: center;">
          <select v-model="pickerSourceKind">
            <option value="phone">📱 手机备份</option>
            <option value="camera">📷 相机拍摄</option>
            <option value="album">🖼️ 一般相册</option>
          </select>
          <button class="primary btn-sm" @click="openSubfolderAssign('photo')">+ 选子文件夹加入相册</button>
        </div>
      </div>

      <div v-for="l in photoLibs" :key="l.library_id" class="row-card" style="background: var(--surface2);">
        <template v-if="editingPhotoLib === l.library_id">
          <div style="display: flex; flex: 1; gap: 8px; flex-wrap: wrap; align-items: center;">
            <select v-model="editPhotoForm.source_kind">
              <option value="album">🖼️ 一般相册</option>
              <option value="phone">📱 手机备份</option>
              <option value="camera">📷 相机拍摄</option>
            </select>
            <input v-model="editPhotoForm.label" type="text" placeholder="名称" style="max-width: 160px;" />
            <input v-model="editPhotoForm.root_path" type="text" placeholder="NAS 目录路径" style="flex: 1; min-width: 240px;" />
            <button class="primary btn-sm" @click="savePhotoLib(l.library_id)">保存</button>
            <button class="btn-sm" @click="editingPhotoLib = null">取消</button>
          </div>
        </template>
        <template v-else>
          <div>
            <span class="tag" style="margin-right: 8px;">
              {{ l.source_kind === 'phone' ? '📱 手机备份' : (l.source_kind === 'camera' ? '📷 相机拍摄' : '🖼️ 一般相册') }}
            </span>
            <strong style="color: #f1f5f9;">{{ l.label }}</strong>
            <div style="font-size: 12px; color: var(--muted);">{{ l.root_path }}</div>
          </div>
          <button class="btn-sm" @click="startEditPhotoLib(l)">✏️ 修改配置</button>
        </template>
      </div>
    </div>

    <!-- Section 4: Editable Movie Libraries & Subfolder Mapping -->
    <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
      <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;">
        <strong style="color: #f1f5f9;">🍿 影视大类下挂载的目录/子文件夹 ({{ movieLibs.length }})</strong>
        <div style="display: flex; gap: 8px; align-items: center;">
          <select v-model="pickerCategory">
            <option value="movie">🎥 电影</option>
            <option value="series">📺 剧集</option>
            <option value="anime">🌸 动漫</option>
            <option value="jav">🔞 JAV</option>
          </select>
          <button class="primary btn-sm" @click="openSubfolderAssign('movie')">+ 选子文件夹加入影视</button>
        </div>
      </div>

      <div v-for="m in movieLibs" :key="m.library_id" class="row-card" style="background: var(--surface2);">
        <template v-if="editingMovieLib === m.library_id">
          <div style="display: flex; flex: 1; gap: 8px; flex-wrap: wrap; align-items: center;">
            <select v-model="editMovieForm.category">
              <option value="movie">🎥 电影</option>
              <option value="series">📺 剧集</option>
              <option value="anime">🌸 动漫</option>
              <option value="jav">🔞 JAV</option>
            </select>
            <input v-model="editMovieForm.label" type="text" placeholder="名称" style="max-width: 160px;" />
            <input v-model="editMovieForm.root_path" type="text" placeholder="NAS 目录路径" style="flex: 1; min-width: 240px;" />
            <button class="primary btn-sm" @click="saveMovieLib(m.library_id)">保存</button>
            <button class="btn-sm" @click="editingMovieLib = null">取消</button>
          </div>
        </template>
        <template v-else>
          <div>
            <span class="tag" style="margin-right: 8px;">
              {{ m.category === 'series' ? '📺 剧集' : (m.category === 'anime' ? '🌸 动漫' : (m.category === 'jav' ? '🔞 JAV' : '🎥 电影')) }}
            </span>
            <strong style="color: #f1f5f9;">{{ m.label }}</strong>
            <span class="pill" style="margin-left: 8px;">{{ m.movie_count }} 部</span>
            <div style="font-size: 12px; color: var(--muted);">{{ m.root_path }}</div>
          </div>
          <button class="btn-sm" @click="startEditMovieLib(m)">✏️ 修改配置</button>
        </template>
      </div>
    </div>

    <FolderPickerModal
      :visible="showPicker"
      @close="showPicker = false"
      @select="handlePickedSubfolder"
      @select-and-add="handlePickedSubfolder"
    />
  </div>
</template>

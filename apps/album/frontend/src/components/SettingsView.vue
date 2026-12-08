<script setup lang="ts">
import { onMounted, ref } from 'vue';
import { api } from '../api/client';
import { useToast } from '../composables/useToast';
import { DEFAULT_SHORTCUTS, useSettings } from '../composables/useSettings';
import type { LibraryItem, MovieLibrary } from '../types';
import FolderPickerModal from './FolderPickerModal.vue';
import MountsAndDisksView from './MountsAndDisksView.vue';

const emit = defineEmits<{
  (e: 'open-tasks'): void;
  (e: 'updated'): void;
}>();

const { showToast } = useToast();
const { appSettings, loadAppSettings, saveAppSettings } = useSettings();

const subTab = ref<'playback' | 'scraper' | 'storage' | 'tasks'>('playback');
const photoLibs = ref<LibraryItem[]>([]);
const movieLibs = ref<MovieLibrary[]>([]);
const saving = ref(false);

const editingPhotoLib = ref<string | null>(null);
const editPhotoForm = ref({ label: '', root_path: '', source_kind: 'album' });

const editingMovieLib = ref<string | null>(null);
const editMovieForm = ref({ label: '', root_path: '', category: 'movie' });

const showPicker = ref(false);
const pickerMode = ref<'photo' | 'movie'>('movie');
const pickerCategory = ref('movie');
const pickerSourceKind = ref('camera');

const shortcutLabels: Record<string, string> = {
  play_pause: '播放 / 暂停',
  seek_back: '快退',
  seek_fwd: '快进',
  vol_up: '音量加 10%',
  vol_down: '音量减 10%',
  mute: '静音开关',
  fullscreen: '切换全屏',
  speed_down: '降低倍速',
  speed_up: '提高倍速',
  toggle_sub: '开关外挂字幕',
  sub_earlier: '字幕提前 0.5s',
  sub_later: '字幕延后 0.5s',
  rotate: '画面顺时针旋转 90°',
  screenshot: '截取当前帧 PNG',
};

const capturingKeyFor = ref<string | null>(null);

async function loadAll() {
  try {
    await loadAppSettings(true);
    const [pRes, mRes] = await Promise.all([
      api.getLibraries(),
      api.getMovieLibraries(),
    ]);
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
    await saveAppSettings(appSettings.value);
    api.hubConfigSave({ patch: { hide_jav: Boolean(appSettings.value.hide_jav) } }).catch(() => {});
    showToast('全局系统配置与播放偏好已保存并立即生效', 'ok');
    emit('updated');
  } catch (err: any) {
    showToast('保存配置失败: ' + err.message, 'error');
  } finally {
    saving.value = false;
  }
}

async function toggleHideJavNow(checked: boolean) {
  appSettings.value.hide_jav = checked;
  if (checked && pickerCategory.value === 'jav') {
    pickerCategory.value = 'movie';
  }
  saving.value = true;
  try {
    await saveAppSettings({ hide_jav: checked });
    api.hubConfigSave({ patch: { hide_jav: checked } }).catch(() => {});
    await loadAll();
    emit('updated');
    showToast(
      checked ? '🔒 已一键隐藏全部 JAV 相关内容与入口' : '🔓 已恢复显示 JAV 相关内容',
      checked ? 'info' : 'ok'
    );
  } catch (err: any) {
    showToast('切换失败: ' + err.message, 'error');
  } finally {
    saving.value = false;
  }
}

function handleShortcutKeyCapture(actionKey: string, ev: KeyboardEvent) {
  ev.preventDefault();
  ev.stopPropagation();
  const keyVal = ev.key === ' ' ? 'Space' : ev.key;
  appSettings.value.player_shortcuts[actionKey] = keyVal;
  capturingKeyFor.value = null;
}

function resetShortcuts() {
  appSettings.value.player_shortcuts = { ...DEFAULT_SHORTCUTS };
  showToast('已重置为默认播放器快捷键（点击保存生效）', 'info');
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
        <h2 style="margin: 0; font-size: 18px; color: var(--ui-text-bright);">⚙️ 系统设置 · 播放偏好 · 存储挂载与规则</h2>
        <div style="font-size: 12px; color: var(--muted); margin-top: 2px;">
          所有播放习惯、快捷键、Live 图行为、网络代理、刮削规则与磁盘挂载统一在此配置
        </div>
      </div>
      <div style="display: flex; gap: 8px; flex-wrap: wrap;">
        <button @click="emit('open-tasks')">📋 查看任务进度</button>
        <button class="primary" :disabled="saving" @click="saveSettings">
          {{ saving ? '保存中...' : '💾 保存全部设置' }}
        </button>
      </div>
    </div>

    <!-- One-Click Privacy Toggle: Hide All JAV Content -->
    <div
      class="row-card"
      style="justify-content: space-between; gap: 12px; flex-wrap: wrap;"
      :style="appSettings.hide_jav ? 'border-color: rgba(56, 189, 248, 0.45); background: rgba(14, 165, 233, 0.08);' : ''"
    >
      <div style="display: flex; flex-direction: column; gap: 3px;">
        <strong style="color: var(--ui-text-bright); font-size: 14px;">
          🔒 一键隐藏所有 JAV 相关内容（隐私纯净模式）
        </strong>
        <span style="font-size: 12px; color: var(--muted);">
          开启后自动隐藏影视墙、继续观看、分类标签、目录列表、搜片下载源（Sukebei / 番号嗅探）、历史记录及后台刮削整理任务中的全部 JAV 内容（不删除本地文件，关闭即恢复）。
        </span>
      </div>
      <label class="chk-lbl" style="font-weight: 600; color: var(--ui-text-bright);">
        <input
          :checked="appSettings.hide_jav"
          type="checkbox"
          :disabled="saving"
          @change="toggleHideJavNow(($event.target as HTMLInputElement).checked)"
        />
        <span>{{ appSettings.hide_jav ? '✅ 已隐藏' : '隐藏 JAV 内容' }}</span>
      </label>
    </div>

    <!-- Settings Sub-Navigation -->
    <div style="display: flex; gap: 8px; flex-wrap: wrap; border-bottom: 1px solid var(--border); padding-bottom: 10px;">
      <button class="btn-sm" :class="{ active: subTab === 'playback' }" @click="subTab = 'playback'">
        🎛️ 播放与相册偏好 / 快捷键
      </button>
      <button class="btn-sm" :class="{ active: subTab === 'scraper' }" @click="subTab = 'scraper'">
        🌐 网络代理与刮削隔离规则
      </button>
      <button class="btn-sm" :class="{ active: subTab === 'storage' }" @click="subTab = 'storage'">
        💾 存储磁盘 · 共享挂载 · 子目录分类
      </button>
      <button class="btn-sm" :class="{ active: subTab === 'tasks' }" @click="subTab = 'tasks'">
        🚀 后台批量任务与整理
      </button>
    </div>

    <!-- SubTab 1: Playback, Live Photo & Shortcut Preferences -->
    <div v-if="subTab === 'playback'" style="display: flex; flex-direction: column; gap: 12px;">
      <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 12px;">
        <strong style="color: var(--ui-text-strong);">🎞️ 看图器与视频播放默认行为</strong>

        <div style="display: flex; flex-wrap: wrap; gap: 18px;">
          <label class="chk-lbl">
            <input v-model="appSettings.auto_play_live_photo" type="checkbox" />
            <span>◉ 打开 Live 实况照片时自动播放动态画面</span>
          </label>
          <label class="chk-lbl">
            <input v-model="appSettings.video_default_fullscreen" type="checkbox" />
            <span>⛶ 打开视频时默认自动进入全屏播放</span>
          </label>
          <label class="chk-lbl">
            <input v-model="appSettings.video_auto_play_next" type="checkbox" />
            <span>⏭️ 视频播完后默认自动连播下一集 / 待播清单下一项</span>
          </label>
          <label class="chk-lbl">
            <input v-model="appSettings.default_hide_raw" type="checkbox" />
            <span>隐藏同名 RAW 原片（仅在有 JPG/HEIC 时隐藏）</span>
          </label>
        </div>

        <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px;">
          <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
            <span>默认播放倍速</span>
            <select v-model.number="appSettings.video_default_speed">
              <option :value="0.5">0.5x</option>
              <option :value="0.75">0.75x</option>
              <option :value="1">1.0x (正常)</option>
              <option :value="1.25">1.25x</option>
              <option :value="1.5">1.5x</option>
              <option :value="2">2.0x</option>
              <option :value="3">3.0x</option>
            </select>
          </label>

          <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
            <span>快捷键快进 / 快退单次步长</span>
            <select v-model.number="appSettings.video_seek_step_sec">
              <option :value="5">5 秒</option>
              <option :value="10">10 秒</option>
              <option :value="15">15 秒</option>
              <option :value="30">30 秒</option>
            </select>
          </label>

          <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
            <span>默认外挂字幕字号</span>
            <select v-model="appSettings.video_subtitle_font_size">
              <option value="sm">小号 (16px)</option>
              <option value="md">中号 (22px)</option>
              <option value="lg">大号 (30px)</option>
            </select>
          </label>
        </div>
      </div>

      <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 12px;">
        <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;">
          <div style="display: flex; align-items: center; gap: 12px;">
            <strong style="color: var(--ui-text-strong);">⌨️ 视频播放全局快捷键配置</strong>
            <label class="chk-lbl">
              <input v-model="appSettings.enable_video_shortcuts" type="checkbox" />
              <span>启用播放器键盘快捷键</span>
            </label>
          </div>
          <button class="btn-sm" @click="resetShortcuts">🔄 恢复默认快捷键</button>
        </div>

        <div style="display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: 10px;">
          <div
            v-for="(labelText, actionKey) in shortcutLabels"
            :key="actionKey"
            class="row-card"
            style="padding: 8px 10px; background: var(--surface2);"
          >
            <span style="font-size: 12px; color: var(--ui-text-soft);">{{ labelText }}</span>
            <button
              class="btn-sm"
              style="min-width: 76px; font-family: monospace;"
              :class="{ active: capturingKeyFor === actionKey }"
              title="点击后直接按下键盘按键即可重新绑定"
              @click="capturingKeyFor = actionKey"
              @keydown="capturingKeyFor === actionKey && handleShortcutKeyCapture(String(actionKey), $event)"
            >
              {{ capturingKeyFor === actionKey ? '请按键...' : (appSettings.player_shortcuts[actionKey] || '-') }}
            </button>
          </div>
        </div>
      </div>
    </div>

    <!-- SubTab 2: Scraper & Proxy & Isolation Rules -->
    <div v-if="subTab === 'scraper'" class="row-card" style="flex-direction: column; align-items: stretch; gap: 12px;">
      <strong style="color: var(--ui-text-strong);">🌐 网络代理、刮削数据源与目录隔离规则</strong>
      <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 12px;">
        <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
          <span>Clash / HTTP 代理地址 (用于 TMDB / R18.dev / Jikan / DMM)</span>
          <input v-model="appSettings.http_proxy" type="text" placeholder="http://127.0.0.1:7897 (留空则直连)" />
        </label>
        <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
          <span>TMDB API Key</span>
          <input v-model="appSettings.tmdb_api_key" type="text" placeholder="TMDB v3 API Key" />
        </label>
        <label
          v-if="!appSettings.hide_jav"
          style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);"
        >
          <span>javinfo.dev API Key（JAV 番号刮削，优先于 R18/DMM）</span>
          <input v-model="appSettings.javinfo_api_key" type="text" placeholder="x-javinfo-key，留空则跳过该源" />
          <span style="font-size: 11px; color: var(--muted);">
            在
            <a href="https://javinfo.dev" target="_blank" rel="noreferrer" style="color: var(--ui-accent-soft);">javinfo.dev</a>
            注册后到
            <a href="https://app.javinfo.dev" target="_blank" rel="noreferrer" style="color: var(--ui-accent-soft);">app.javinfo.dev</a>
            取 Key（按次计费，约 $0.0008/次，未命中不收费）
          </span>
        </label>
        <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
          <span>Media Hub 搜片下载服务地址</span>
          <input v-model="appSettings.media_hub_url" type="text" placeholder="留空默认内置 /api/v1/acquire（外置可填 http://...）" />
        </label>
      </div>

      <div style="display: flex; flex-wrap: wrap; gap: 16px;">
        <label class="chk-lbl">
          <input v-model="appSettings.auto_skip_movie_libs" type="checkbox" />
          <span>相册扫描自动跳过影视目录与含 .nfo 目录</span>
        </label>
        <label v-if="!appSettings.hide_jav" class="chk-lbl">
          <input v-model="appSettings.jav_organize_inplace" type="checkbox" />
          <span>JAV 整理时自动按「前缀/番号/」规整子文件夹并裁切双封面</span>
        </label>
      </div>

      <label style="display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted);">
        <span>相册自定义排除目录关键词 / 通配符 (逗号分隔，例如：*Temp*,*缩略图*,Cache)</span>
        <input v-model="appSettings.album_exclude_globs" type="text" placeholder="例如：*Temp*,*Screenshots*,下载暂存" />
      </label>
    </div>

    <!-- SubTab 3: Unified Storage, Mounts & Subfolder Category Assignment -->
    <div v-if="subTab === 'storage'" style="display: flex; flex-direction: column; gap: 14px;">
      <MountsAndDisksView @updated="loadAll(); emit('updated')" @open-tasks="emit('open-tasks')" />

      <!-- Quick Subfolder Category Assignment for Photo & Movie -->
      <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
        <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;">
          <strong style="color: var(--ui-text-strong);">📷 相册大类子目录归档管理 ({{ photoLibs.length }})</strong>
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
              <strong style="color: var(--ui-text-strong);">{{ l.label }}</strong>
              <div style="font-size: 12px; color: var(--muted);">{{ l.root_path }}</div>
            </div>
            <button class="btn-sm" @click="startEditPhotoLib(l)">✏️ 修改配置</button>
          </template>
        </div>
      </div>

      <div class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
        <div style="display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px;">
          <strong style="color: var(--ui-text-strong);">🍿 影视大类子目录归档管理 ({{ movieLibs.length }})</strong>
          <div style="display: flex; gap: 8px; align-items: center;">
            <select v-model="pickerCategory">
              <option value="movie">🎥 电影</option>
              <option value="series">📺 剧集</option>
              <option value="anime">🌸 动漫</option>
              <option v-if="!appSettings.hide_jav" value="jav">🔞 JAV</option>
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
                <option v-if="!appSettings.hide_jav" value="jav">🔞 JAV</option>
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
              <strong style="color: var(--ui-text-strong);">{{ m.label }}</strong>
              <span class="pill" style="margin-left: 8px;">{{ m.movie_count }} 部</span>
              <div style="font-size: 12px; color: var(--muted);">{{ m.root_path }}</div>
            </div>
            <button class="btn-sm" @click="startEditMovieLib(m)">✏️ 修改配置</button>
          </template>
        </div>
      </div>
    </div>

    <!-- SubTab 4: Quick Batch Background Tasks -->
    <div v-if="subTab === 'tasks'" class="row-card" style="flex-direction: column; align-items: stretch; gap: 10px;">
      <strong style="color: var(--ui-text-strong);">🚀 后台批量任务与整理</strong>
      <div style="display: flex; gap: 10px; flex-wrap: wrap;">
        <button class="btn-sm" @click="triggerAlbumScanTask">📷 后台扫描相册图库</button>
        <button class="btn-sm" @click="triggerMovieScanTask">🎬 后台扫描影视库</button>
        <button class="primary btn-sm" @click="triggerBatchScrapeTask">✨ 后台批量刮削未匹配影视</button>
        <button v-if="!appSettings.hide_jav" class="btn-sm" @click="triggerBatchJavOrganize">📦 后台批量整理归档 JAV 影片</button>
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

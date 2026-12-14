import { ref } from 'vue';
import { api, setMediaHubBase } from '../api/client';
import type { AppSettings } from '../types';

export const DEFAULT_SHORTCUTS: Record<string, string> = {
  play_pause: 'Space',
  seek_back: 'ArrowLeft',
  seek_fwd: 'ArrowRight',
  vol_up: 'ArrowUp',
  vol_down: 'ArrowDown',
  mute: 'm',
  fullscreen: 'f',
  speed_down: '[',
  speed_up: ']',
  toggle_sub: 'c',
  sub_earlier: ',',
  sub_later: '.',
  rotate: 'r',
  screenshot: 's',
};

const appSettings = ref<AppSettings>({
  http_proxy: 'http://127.0.0.1:7897',
  tmdb_api_key: '',
  javinfo_api_key: '',
  media_hub_url: '',
  default_hide_raw: true,
  hide_jav: false,
  auto_skip_movie_libs: true,
  album_exclude_globs: '',
  jav_organize_inplace: true,
  client_scrape_enabled: false,
  scraper_sources: ['tmdb', 'bangumi', 'tvmaze', 'jikan', 'itunes', 'douban', 'jav'],
  auto_play_live_photo: true,
  video_default_fullscreen: false,
  video_auto_play_next: true,
  video_default_speed: 1.0,
  video_seek_step_sec: 5,
  video_subtitle_font_size: 'md',
  enable_video_shortcuts: true,
  player_shortcuts: { ...DEFAULT_SHORTCUTS },
});

let loadedOnce = false;

export async function loadAppSettings(force = false) {
  if (loadedOnce && !force) return appSettings.value;
  try {
    const res = await api.getSettings();
    if (res.settings) {
      appSettings.value = {
        ...appSettings.value,
        ...res.settings,
        player_shortcuts: {
          ...DEFAULT_SHORTCUTS,
          ...(res.settings.player_shortcuts || {}),
        },
      };
      setMediaHubBase(appSettings.value.media_hub_url);
      loadedOnce = true;
    }
  } catch {}
  return appSettings.value;
}

export async function saveAppSettings(patch: Partial<AppSettings>) {
  const res = await api.updateSettings(patch);
  if (res.settings) {
    appSettings.value = {
      ...appSettings.value,
      ...res.settings,
      player_shortcuts: {
        ...DEFAULT_SHORTCUTS,
        ...(res.settings.player_shortcuts || {}),
      },
    };
    setMediaHubBase(appSettings.value.media_hub_url);
    loadedOnce = true;
  }
  return appSettings.value;
}

export function useSettings() {
  if (!loadedOnce) {
    loadAppSettings();
  }
  return {
    appSettings,
    loadAppSettings,
    saveAppSettings,
  };
}

import { ref } from 'vue';

export type ThemeMode = 'dark' | 'light';

const THEME_STORAGE_KEY = 'spatial_album_theme';
const theme = ref<ThemeMode>('dark');

function applyTheme(mode: ThemeMode): void {
  if (typeof document !== 'undefined') {
    document.documentElement.dataset.theme = mode;
  }
}

export function initTheme(): ThemeMode {
  let saved: ThemeMode = 'dark';
  try {
    const raw = localStorage.getItem(THEME_STORAGE_KEY);
    if (raw === 'light' || raw === 'dark') saved = raw;
  } catch {}
  theme.value = saved;
  applyTheme(saved);
  return saved;
}

export function useTheme() {
  function setTheme(mode: ThemeMode): void {
    theme.value = mode;
    applyTheme(mode);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, mode);
    } catch {}
  }

  function toggleTheme(): ThemeMode {
    const next: ThemeMode = theme.value === 'dark' ? 'light' : 'dark';
    setTheme(next);
    return next;
  }

  return { theme, setTheme, toggleTheme };
}

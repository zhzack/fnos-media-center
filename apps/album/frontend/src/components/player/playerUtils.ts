import type { SubtitleTrack } from '../../types';

export function formatSec(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return '00:00';
  const s = Math.floor(sec);
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
  return `${String(m).padStart(2, '0')}:${String(rem).padStart(2, '0')}`;
}

export function subtitleLabel(s: SubtitleTrack): string {
  const raw = s.label || s.name || s.path.split('/').pop() || s.path;
  if (/chs|simplified|简体/i.test(raw) && /cht|traditional|繁体|eng|english/i.test(raw)) return '中文-CHS&ENG';
  if (/chs|simplified|简体/i.test(raw)) return '中文-CHS';
  if (/cht|traditional|繁体/i.test(raw)) return '中文-CHT';
  if (/eng|english/i.test(raw)) return '英语-ENG';
  return raw;
}

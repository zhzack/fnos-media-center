export interface ProbedAudioTrack {
  index?: number;
  title?: string;
  language?: string;
  codec?: string;
  channels?: number;
  channel_layout?: string;
  needs_remux?: boolean;
}

export interface PlayerAudioTrackOption {
  index: number;
  label: string;
  enabled: boolean;
}

const LANG_LABELS: Record<string, string> = {
  zh: '中文',
  chi: '中文',
  zho: '中文',
  cmn: '国语',
  yue: '粤语',
  en: '英语',
  eng: '英语',
  ja: '日语',
  jpn: '日语',
  ko: '韩语',
  kor: '韩语',
  fr: '法语',
  fre: '法语',
  fra: '法语',
  de: '德语',
  ger: '德语',
  deu: '德语',
  es: '西班牙语',
  spa: '西班牙语',
  ru: '俄语',
  rus: '俄语',
  it: '意大利语',
  ita: '意大利语',
};

function formatLanguage(lang?: string): string {
  const clean = String(lang || '').trim();
  if (!clean || clean.toLowerCase() === 'und' || clean.toLowerCase() === 'unknown') return '';
  return LANG_LABELS[clean.toLowerCase()] || clean.toUpperCase();
}

function formatChannels(channels?: number, layout?: string): string {
  const lay = String(layout || '').trim();
  if (/7\.1/.test(lay) || channels === 8) return '7.1';
  if (/5\.1/.test(lay) || channels === 6) return '5.1';
  if (/2\.0|stereo/i.test(lay) || channels === 2) return '2.0';
  if (/mono/i.test(lay) || channels === 1) return '1.0';
  return channels ? `${channels}ch` : '';
}

export function formatAudioTrackLabel(track: ProbedAudioTrack, idx: number): string {
  const rawTitle = String(track.title || '').trim();
  const langLabel = formatLanguage(track.language);
  let name = '';
  if (rawTitle && langLabel && rawTitle.toLowerCase() !== String(track.language || '').trim().toLowerCase() && !rawTitle.includes(langLabel)) {
    name = `${rawTitle} (${langLabel})`;
  } else {
    name = langLabel || rawTitle || `音轨 ${idx + 1}`;
  }
  const codec = String(track.codec || '').trim().toUpperCase();
  const ch = formatChannels(track.channels, track.channel_layout);
  return [name, codec, ch].filter(Boolean).join(' · ');
}

export function buildAudioTrackOptions(
  tracks: readonly ProbedAudioTrack[] | null | undefined,
  selectedIdx: number,
): PlayerAudioTrackOption[] {
  if (!Array.isArray(tracks) || !tracks.length) return [];
  const active = selectedIdx >= 0 && selectedIdx < tracks.length ? selectedIdx : 0;
  return tracks.map((t, idx) => ({
    index: idx,
    label: formatAudioTrackLabel(t, idx),
    enabled: idx === active,
  }));
}

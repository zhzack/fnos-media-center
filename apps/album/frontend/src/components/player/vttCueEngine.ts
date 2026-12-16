export interface VttCue {
  start: number;
  end: number;
  lines: string[];
}

const TS_LINE_RE =
  /^\s*((?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{1,3})\s*-->\s*((?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{1,3})/;

function parseTimestampSec(raw: string): number {
  const norm = raw.trim().replace(',', '.');
  const parts = norm.split(':');
  if (parts.length === 3) {
    return Number(parts[0]) * 3600 + Number(parts[1]) * 60 + parseFloat(parts[2]);
  }
  if (parts.length === 2) {
    return Number(parts[0]) * 60 + parseFloat(parts[1]);
  }
  return NaN;
}

function cleanCueLine(raw: string): string {
  return raw
    .replace(/\{\\[^}]*\}/g, '')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&amp;/gi, '&')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .trim();
}

/**
 * Parse WebVTT (or SRT) text into sorted cues so the player can render
 * subtitles directly against logical `displayCurrentTime` regardless of
 * remux `-ss` offsets, HLS re-attachments, or browser `<track>` quirks.
 */
export function parseVttCues(text: string): VttCue[] {
  const normalized = String(text || '')
    .replace(/^\uFEFF/, '')
    .replace(/\r\n?/g, '\n');
  const blocks = normalized.split(/\n{2,}/);
  const cues: VttCue[] = [];

  for (const block of blocks) {
    const rawLines = block.split('\n').map((l) => l.trimEnd());
    const nonEmpty = rawLines.filter((l) => l.trim().length > 0);
    if (!nonEmpty.length) continue;
    const head = nonEmpty[0].trim().toUpperCase();
    if (head.startsWith('WEBVTT') || head.startsWith('NOTE') || head.startsWith('STYLE') || head.startsWith('REGION')) {
      continue;
    }
    const tsIdx = rawLines.findIndex((ln) => TS_LINE_RE.test(ln));
    if (tsIdx < 0) continue;
    const match = rawLines[tsIdx].match(TS_LINE_RE);
    if (!match) continue;
    const start = parseTimestampSec(match[1]);
    const end = parseTimestampSec(match[2]);
    if (!Number.isFinite(start) || !Number.isFinite(end) || end <= start) continue;

    const lines = rawLines
      .slice(tsIdx + 1)
      .map(cleanCueLine)
      .filter(Boolean);
    if (!lines.length) continue;
    cues.push({ start, end, lines });
  }

  cues.sort((a, b) => a.start - b.start || a.end - b.end);
  return cues;
}

/**
 * Return subtitle lines active at `mediaTimeSec` with user `offsetSec`.
 * Positive `offsetSec` delays subtitles (a cue at 10s displays at 10 + offsetSec).
 */
export function getActiveVttCues(cues: readonly VttCue[], mediaTimeSec: number, offsetSec = 0): string[] {
  if (!cues.length || !Number.isFinite(mediaTimeSec)) return [];
  const t = mediaTimeSec - (Number.isFinite(offsetSec) ? offsetSec : 0);
  if (t < 0) return [];
  const out: string[] = [];
  for (let i = 0; i < cues.length; i += 1) {
    const c = cues[i];
    if (c.start > t) break;
    if (t <= c.end) {
      for (const ln of c.lines) out.push(ln);
    }
  }
  return out;
}

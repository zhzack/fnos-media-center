/** Smart multi-factor torrent scoring & auto-pick helper shared across Discover, Watchlist, Actor, and Media Hub. */

export interface SmartPickOptions {
  preferChinese?: boolean;
  preferRes?: string;
}

export interface ScoredTorrent<T = any> {
  item: T;
  score: number;
  reasons: string[];
}

const JUNK_RE = /\b(?:cam|hdcam|ts|hdts|tc|hdtc|telesync|telecine|screener|dvdscr|r5|workprint)\b|枪版|抢先版|预告/i;
const ZH_RE = /中字|双语|简繁|简体|繁体|国语|国粤|国配|chs|cht|zh-?cn|chinese|mandarin/i;
const HDR_RE = /\b(?:dv|dovi|dolby\.?vision|hdr10\+?|hdr)\b/i;
const QUALITY_SRC_RE = /\b(?:remux|bluray|blu-ray|bdrip|web-dl|webrip)\b/i;

function parseSizeGb(sizeStr?: string): number {
  const s = String(sizeStr || '').trim().toUpperCase();
  const m = s.match(/([\d.]+)\s*(TB|GB|MB|KB)/);
  if (!m) return 0;
  const val = parseFloat(m[1]);
  if (!Number.isFinite(val)) return 0;
  if (m[2] === 'TB') return val * 1024;
  if (m[2] === 'GB') return val;
  if (m[2] === 'MB') return val / 1024;
  return val / (1024 * 1024);
}

export function scoreTorrentCandidate<T extends Record<string, any>>(
  item: T,
  opts: SmartPickOptions = {}
): ScoredTorrent<T> {
  const title = String(item?.title || '');
  const res = String(item?.resolution || '').toUpperCase();
  const tags = Array.isArray(item?.tags) ? item.tags.join(' ') : '';
  const hay = `${title} ${res} ${tags}`;
  const seeds = Number(item?.seeders || 0);
  const sizeGb = parseSizeGb(item?.size);

  let score = 0;
  const reasons: string[] = [];

  if (JUNK_RE.test(hay)) {
    score -= 80;
    reasons.push('枪版/低质');
  }

  const is4k = /2160P|4K|UHD/i.test(hay);
  const is1080 = /1080P/i.test(hay);
  const is720 = /720P/i.test(hay);

  if (opts.preferRes && hay.toUpperCase().includes(opts.preferRes.toUpperCase())) {
    score += 20;
  }

  if (is4k) {
    score += 34;
    reasons.push('4K');
  } else if (is1080) {
    score += 26;
    reasons.push('1080P');
  } else if (is720) {
    score += 10;
    reasons.push('720P');
  }

  if (ZH_RE.test(hay)) {
    score += opts.preferChinese !== false ? 30 : 12;
    reasons.push('含中字/国语');
  }

  if (HDR_RE.test(hay)) {
    score += 8;
    reasons.push('HDR/杜比');
  }

  if (QUALITY_SRC_RE.test(hay)) {
    score += 8;
  }

  if (seeds >= 50) {
    score += 32;
    reasons.push(`${seeds}做种`);
  } else if (seeds >= 15) {
    score += 22;
    reasons.push(`${seeds}做种`);
  } else if (seeds >= 3) {
    score += 12;
    reasons.push(`${seeds}做种`);
  } else if (seeds <= 0) {
    score -= 18;
  }

  // Prefer sane movie/season sizes (1.2GB - 35GB), penalize suspiciously tiny <200MB files or 120GB+ raw dumps
  if (sizeGb > 0) {
    if (sizeGb < 0.2) score -= 25;
    else if (sizeGb >= 1.2 && sizeGb <= 35) score += 10;
    else if (sizeGb > 90) score -= 12;
  }

  if (item?.torrent_url) {
    score += 6;
  }

  return { item, score, reasons };
}

export function rankTorrentResults<T extends Record<string, any>>(
  items: T[],
  opts: SmartPickOptions = {}
): ScoredTorrent<T>[] {
  return (items || [])
    .map((it) => scoreTorrentCandidate(it, opts))
    .sort((a, b) => b.score - a.score);
}

export function pickBestTorrent<T extends Record<string, any>>(
  items: T[],
  opts: SmartPickOptions = {}
): ScoredTorrent<T> | null {
  const ranked = rankTorrentResults(items, opts);
  return ranked.length ? ranked[0] : null;
}

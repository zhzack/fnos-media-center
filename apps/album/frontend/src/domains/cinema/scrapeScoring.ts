/**
 * Pure scrape candidate scoring & auto-acceptance guard.
 *
 * Mirrors backend ``spatial_album/scrape_scoring.py`` and is verified against the
 * shared cross-language fixture ``tests/fixtures/scrape_scoring_cases.json``.
 */

import type { MovieCandidate } from '@/types';

export const AUTO_SCRAPE_MIN_SCORE = 62;

const YEAR_RE = /\b(?:19|20)\d{2}\b/g;
const TECH_NOISE_RE =
  /\b(?:2160p|1080p|720p|480p|4k|x264|x265|h\.?264|h\.?265|hevc|10bit|ma10p|60fps|ddp?5\.?1|dts|aac|flac)\b/gi;
const ROMAN_MAP: Record<string, string> = {
  II: '2',
  III: '3',
  IV: '4',
  V: '5',
  VI: '6',
  VII: '7',
  VIII: '8',
  IX: '9',
};
const CN_SEQ_MAP: Record<string, string> = {
  二: '2',
  三: '3',
  四: '4',
  五: '5',
  六: '6',
  七: '7',
  八: '8',
  九: '9',
};
const SEQ_EXPLICIT_RE = /(?:chapter|part|vol\.?|episode|season|第)\s*(\d{1,2}|[二三四五六七八九])\s*[部季集]?/i;
const SEQ_ROMAN_RE = /(?:[\s:：\-–—]+)(II|III|IV|VI|VII|VIII|IX)(?:$|[\s:：\-–—(\[])/;
const SEQ_DIGIT_RE = /(?:[\u4e00-\u9fffA-Za-z]{2,}[\s:：\-–—]*)([2-9])(?:$|[\s:：\-–—(\[（【])/;
const JAV_SOURCES = new Set(['r18.dev', 'javinfo.dev', 'dmm']);

export function normCompare(text: string): string {
  return String(text || '')
    .toLowerCase()
    .replace(/[\W_]+/g, '');
}

function diceSimilarity(a: string, b: string): number {
  if (!a || !b) return 0;
  if (a === b) return 1;
  if (a.length < 2 || b.length < 2) return a === b ? 1 : 0;
  const bigrams = new Map<string, number>();
  for (let i = 0; i < a.length - 1; i += 1) {
    const bg = a.slice(i, i + 2);
    bigrams.set(bg, (bigrams.get(bg) || 0) + 1);
  }
  let overlap = 0;
  for (let i = 0; i < b.length - 1; i += 1) {
    const bg = b.slice(i, i + 2);
    const cnt = bigrams.get(bg) || 0;
    if (cnt > 0) {
      overlap += 1;
      bigrams.set(bg, cnt - 1);
    }
  }
  return (2 * overlap) / (a.length - 1 + (b.length - 1));
}

/** 提取续集编号（2..9），忽略 4 位年份与画质/音轨参数；原片/第 1 部返回 null。 */
export function extractSequelNumber(text: string): string | null {
  let s = String(text || '').trim();
  if (!s) return null;
  s = s.replace(YEAR_RE, ' ');
  s = s.replace(TECH_NOISE_RE, ' ');
  s = s.replace(/[(\[（【][^\]\)）】]{0,40}[\]\)）】]/g, ' ').trim();

  const mExp = s.match(SEQ_EXPLICIT_RE);
  if (mExp) {
    const raw = mExp[1];
    const val = CN_SEQ_MAP[raw] || raw;
    return val === '1' ? null : val;
  }
  const mRom = s.match(SEQ_ROMAN_RE);
  if (mRom) {
    return ROMAN_MAP[mRom[1]] || null;
  }
  const head = s.split(/[:：\-–—]/, 1)[0].trim();
  const mDig = head.match(SEQ_DIGIT_RE) || s.match(SEQ_DIGIT_RE);
  if (mDig) {
    return mDig[1];
  }
  return null;
}

export function scoreCandidate(
  cand: MovieCandidate,
  variants: string[],
  targetYear = '',
  mediaHint = '',
  episodeCount = 1,
): number {
  const cTitle = String(cand.title || '').trim();
  const cOrig = String(cand.original_title || '').trim();
  const normCands = [cTitle, cOrig].map(normCompare).filter(Boolean);

  let bestTitle = 0;
  for (const q of variants) {
    const nq = normCompare(q);
    if (!nq) continue;
    for (const nc of normCands) {
      if (nq === nc) {
        bestTitle = Math.max(bestTitle, 65);
        continue;
      }
      const minLen = Math.min(nq.length, nc.length);
      const maxLen = Math.max(nq.length, nc.length);
      const ratio = maxLen ? minLen / maxLen : 0;
      if (minLen >= 2 && (nq.includes(nc) || nc.includes(nq))) {
        if (ratio >= 0.45 && !(nc.length <= 2 && nq.length >= 4)) {
          bestTitle = Math.max(bestTitle, 28 + 28 * ratio);
        } else {
          bestTitle = Math.max(bestTitle, 26 * diceSimilarity(nq, nc));
        }
      } else {
        bestTitle = Math.max(bestTitle, 34 * diceSimilarity(nq, nc));
      }
    }
  }

  let score = bestTitle;

  const qSeqs = new Set(variants.map(extractSequelNumber).filter((v): v is string => Boolean(v)));
  const cSeqs = new Set([cTitle, cOrig].map(extractSequelNumber).filter((v): v is string => Boolean(v)));
  if (qSeqs.size > 0) {
    const hasOverlap = [...qSeqs].some((s) => cSeqs.has(s));
    if (hasOverlap) score += 12;
    else if (cSeqs.size > 0) score -= 35;
    else score -= 28;
  } else if (cSeqs.size > 0) {
    score -= 18;
  }

  const hint = mediaHint.trim().toLowerCase();
  const mtype = String(cand.media_type || '').trim().toLowerCase();
  const src = String(cand.source || '').trim().toLowerCase();
  const wantTv = hint === 'series' || hint === 'tv' || episodeCount > 1;
  const wantMovie = hint === 'movie' && episodeCount <= 1;

  if (wantTv) {
    if (mtype === 'tv' || mtype === 'series' || mtype === 'anime') score += 22;
    else if (mtype === 'movie') score -= 26;
  } else if (wantMovie) {
    if (mtype === 'movie') score += 20;
    else if (mtype === 'tv') score -= 30;
  }

  if (hint === 'anime') {
    if (mtype === 'anime' || mtype === 'tv') score += 10;
    if (src === 'bangumi' || src === 'jikan') score += 12;
  }

  const cy = String(cand.year || '').trim().slice(0, 4);
  const ty = String(targetYear || '').trim().slice(0, 4);
  if (/^\d{4}$/.test(cy) && /^\d{4}$/.test(ty)) {
    const diff = Math.abs(Number(cy) - Number(ty));
    if (diff === 0) score += 20;
    else if (diff === 1) score += 10;
    else if (diff === 2) score -= 6;
    else if (diff <= 4) score -= 24;
    else score -= 48;
  }

  const sourceBonus: Record<string, number> = {
    'javinfo.dev': 16,
    'r18.dev': 15,
    dmm: 13,
    tmdb: 12,
    bangumi: 10,
    douban: 7,
    tvmaze: 6,
    jikan: 5,
    itunes: 4,
  };
  score += sourceBonus[src] || 0;
  if (cand.poster_url) score += 5;
  if (cand.fanart_url) score += 3;
  if (cand.overview) score += 3;
  if (Number(cand.rating || 0) > 0) score += 2;
  if (cand.actors && cand.actors.length) score += 2;

  if (bestTitle < 28) {
    score = Math.min(score, bestTitle + 25);
  }
  return Math.round(score * 100) / 100;
}

export function isAcceptableAutoCandidate(
  cand: MovieCandidate | null | undefined,
  opts: {
    targetYear?: string;
    mediaHint?: string;
    episodeCount?: number;
    minScore?: number;
  } = {},
): { ok: boolean; reason: string } {
  if (!cand) return { ok: false, reason: '无候选结果' };
  const src = String(cand.source || '').trim().toLowerCase();
  const mtype = String(cand.media_type || '').trim().toLowerCase();
  if (JAV_SOURCES.has(src) || mtype === 'jav') {
    return { ok: true, reason: '' };
  }

  const hint = (opts.mediaHint || '').trim().toLowerCase();
  const epCount = opts.episodeCount ?? 1;
  if (hint === 'movie' && epCount <= 1 && mtype === 'tv') {
    return { ok: false, reason: `类型冲突（电影库拒绝自动采纳剧集候选「${cand.title || ''}」）` };
  }

  const cy = String(cand.year || '').trim().slice(0, 4);
  const ty = String(opts.targetYear || '').trim().slice(0, 4);
  if (/^\d{4}$/.test(cy) && /^\d{4}$/.test(ty) && Math.abs(Number(cy) - Number(ty)) >= 3) {
    return { ok: false, reason: `年份严重冲突（目标 ${ty}，候选「${cand.title || ''}」为 ${cy}）` };
  }

  const minScore = opts.minScore ?? AUTO_SCRAPE_MIN_SCORE;
  const sc = Number(cand.match_score || 0);
  if (sc < minScore) {
    return { ok: false, reason: `匹配置信度过低（候选「${cand.title || ''}」仅 ${Math.round(sc)} 分 < ${minScore} 分）` };
  }
  return { ok: true, reason: '' };
}

export function pickAutoCandidate(
  cands: MovieCandidate[],
  opts: {
    targetYear?: string;
    mediaHint?: string;
    episodeCount?: number;
    minScore?: number;
  } = {},
): { candidate: MovieCandidate | null; reason: string } {
  if (!cands.length) return { candidate: null, reason: '无候选结果' };
  let firstReason = '';
  for (const cand of cands) {
    const { ok, reason } = isAcceptableAutoCandidate(cand, opts);
    if (ok) return { candidate: cand, reason: '' };
    if (!firstReason) firstReason = reason;
  }
  return { candidate: null, reason: firstReason || '无高置信度候选' };
}

/**
 * Browser-side metadata & artwork scraper using the user's own network/proxy.
 *
 * Directly queries CORS-enabled providers (TMDB, Bangumi, TVMaze, Jikan) and
 * downloads artwork blobs in the browser, converting them to Base64 so the NAS
 * server only needs to write NFO/images/DB without touching external proxies.
 */

import type { ClientScrapeAssets, MovieCandidate } from '@/types';

const TMDB_API_BASE = 'https://api.themoviedb.org/3';
const TMDB_IMAGE_POSTER = 'https://image.tmdb.org/t/p/w500';
const TMDB_IMAGE_ORIGINAL = 'https://image.tmdb.org/t/p/original';

export const BROWSER_SUPPORTED_SOURCES = new Set(['auto', 'tmdb', 'bangumi', 'tvmaze', 'jikan']);

const COUNTRY_ZH_MAP: Record<string, string> = {
  CN: '中国大陆',
  HK: '中国香港',
  TW: '中国台湾',
  MO: '中国澳门',
  US: '美国',
  GB: '英国',
  UK: '英国',
  JP: '日本',
  KR: '韩国',
  FR: '法国',
  DE: '德国',
  CA: '加拿大',
  AU: '澳大利亚',
  NZ: '新西兰',
  IT: '意大利',
  ES: '西班牙',
  PT: '葡萄牙',
  IN: '印度',
  TH: '泰国',
  RU: '俄罗斯',
  NL: '荷兰',
  FI: '芬兰',
  CZ: '捷克',
  PL: '波兰',
  HU: '匈牙利',
  SE: '瑞典',
  NO: '挪威',
  DK: '丹麦',
  BE: '比利时',
  CH: '瑞士',
  AT: '奥地利',
  IE: '爱尔兰',
  MX: '墨西哥',
  BR: '巴西',
  AR: '阿根廷',
  SG: '新加坡',
  MY: '马来西亚',
  VN: '越南',
  TR: '土耳其',
  IL: '以色列',
  IR: '伊朗',
  ZA: '南非',
};

const AD_PREFIX_RE = /^(?:(?:www\.)?[A-Za-z0-9][A-Za-z0-9-]*\.(?:com|net|org|cc|cn|tv|me|io|xyz|top|vip)[_\-\s@]+|\[[^\]]*(?:com|net|org|tv|cc|cn|字幕|压制|发布|高清)[^\]]*\]\s*)/i;
const SEASON_RE = /\b(?:S\d{1,2}(?:E\d{1,3})?|Season\s*\d{1,2})\b|第\s*[0-9一二三四五六七八九十]+\s*[季部]/i;
const NOISE_RE = /\b(?:2160p|1080p|720p|480p|4k|uhd|hdr10\+?|hdr|dv|dolby\s*vision|remux|bluray|blu-ray|bdrip|web-?dl|webrip|hdrip|dvdrip|hdtv|x264|x265|h\.?264|h\.?265|hevc|av1|10bit|8bit|aac|ac3|dts(?:-hd)?|truehd|atmos|flac|ddp?\d\.?\d?|proper|repack|uncut|extended|directors?\s*cut|complete|chs|cht|gb|big5|sub|subs|dual|multi|nf|amzn|dsnp|atvp|hmax)\b.*$/i;
const JAV_CODE_RE = /\b([A-Z]{2,6})-(\d{2,5})\b/i;

export interface BrowserScrapeOptions {
  tmdbApiKey?: string;
  year?: string;
  source?: string;
  mediaHint?: string;
  yearHint?: string;
  episodeCount?: number;
  signal?: AbortSignal;
}

export interface BrowserSearchResult {
  items: MovieCandidate[];
  usedProviders: string[];
  warnings: string[];
  fallbackRecommended: boolean;
}

function normalizeCountry(isoOrName: string): string {
  const raw = String(isoOrName || '').trim();
  if (!raw) return '';
  const up = raw.toUpperCase();
  if (COUNTRY_ZH_MAP[up]) return COUNTRY_ZH_MAP[up];
  return raw;
}

export function isSourceBrowserSupported(source: string): boolean {
  return BROWSER_SUPPORTED_SOURCES.has((source || 'auto').trim().toLowerCase());
}

export function cleanSearchQuery(raw: string): { clean: string; year: string; kind: string } {
  let text = String(raw || '').trim();
  for (let i = 0; i < 3; i += 1) {
    const next = text.replace(AD_PREFIX_RE, '').trim();
    if (next === text) break;
    text = next;
  }
  const hasSeason = SEASON_RE.test(text);
  let year = '';
  const ym = text.match(/(?:^|[\s.(_\[（【-])((?:19|20)\d{2})(?:$|[\s.)_\]）】-])/);
  if (ym) year = ym[1];

  let cleaned = text
    .replace(SEASON_RE, ' ')
    .replace(NOISE_RE, ' ')
    .replace(/[【】\[\]()（）]/g, ' ')
    .replace(/[._]+/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();

  if (year) {
    cleaned = cleaned.replace(new RegExp(`\\b${year}\\b`, 'g'), ' ').replace(/\s+/g, ' ').trim();
  }
  return {
    clean: cleaned || text,
    year,
    kind: hasSeason ? 'tv' : '',
  };
}

function splitQueryVariants(clean: string, raw: string): string[] {
  const out: string[] = [];
  const push = (val: string) => {
    const v = val.trim();
    if (v && !out.includes(v)) out.push(v);
  };
  push(clean);
  const cjk = clean.match(/[\u4e00-\u9fff\u3040-\u30ff0-9:：·\- ]+/g)?.join(' ').trim() || '';
  const latin = clean.match(/[A-Za-z0-9'&:\- ]+/g)?.join(' ').trim() || '';
  if (cjk.length >= 2 && /[\u4e00-\u9fff\u3040-\u30ff]/.test(cjk)) push(cjk);
  if (latin.length >= 2 && /[A-Za-z]{2,}/.test(latin)) push(latin);
  if (raw.trim() && raw.trim() !== clean) push(raw.trim());
  return out.slice(0, 3);
}

async function fetchJsonWithTimeout(url: string, timeoutMs = 8000, signal?: AbortSignal): Promise<any | null> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  const onAbort = () => controller.abort();
  if (signal) {
    if (signal.aborted) {
      clearTimeout(timer);
      return null;
    }
    signal.addEventListener('abort', onAbort, { once: true });
  }
  try {
    const resp = await fetch(url, {
      method: 'GET',
      mode: 'cors',
      headers: { Accept: 'application/json' },
      signal: controller.signal,
    });
    if (!resp.ok) return null;
    return await resp.json();
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onAbort);
  }
}

async function searchTmdb(
  query: string,
  apiKey: string,
  year: string,
  endpoint: 'multi' | 'movie' | 'tv',
  signal?: AbortSignal,
): Promise<MovieCandidate[]> {
  if (!apiKey.trim() || !query.trim()) return [];
  const out: MovieCandidate[] = [];
  for (const lang of ['zh-CN', 'en-US']) {
    let url = `${TMDB_API_BASE}/search/${endpoint}?api_key=${encodeURIComponent(apiKey)}&query=${encodeURIComponent(query)}&language=${lang}`;
    if (year && (endpoint === 'movie' || endpoint === 'tv')) {
      url += `&${endpoint === 'movie' ? 'year' : 'first_air_date_year'}=${encodeURIComponent(year)}`;
    }
    const data = await fetchJsonWithTimeout(url, 8000, signal);
    const results = Array.isArray(data?.results) ? data.results : [];
    if (!results.length) continue;
    for (const item of results) {
      const mtype = String(item.media_type || endpoint);
      if (mtype !== 'movie' && mtype !== 'tv') continue;
      const rdate = String(item.release_date || item.first_air_date || '');
      const iyr = rdate.length >= 4 ? rdate.slice(0, 4) : '';
      if (year && iyr && iyr !== year) continue;
      const pp = item.poster_path ? `${TMDB_IMAGE_POSTER}${item.poster_path}` : '';
      const bp = item.backdrop_path ? `${TMDB_IMAGE_ORIGINAL}${item.backdrop_path}` : '';
      out.push({
        source: 'tmdb',
        source_id: item.id,
        media_type: mtype,
        title: String(item.title || item.name || '').trim(),
        original_title: String(item.original_title || item.original_name || '').trim(),
        year: iyr,
        rating: Math.round(Number(item.vote_average || 0) * 10) / 10,
        overview: String(item.overview || '').trim(),
        poster_url: pp,
        fanart_url: bp,
      });
      if (out.length >= 8) return out;
    }
    if (out.length) return out;
  }
  return out;
}

async function searchBangumi(query: string, year: string, signal?: AbortSignal): Promise<MovieCandidate[]> {
  const out: MovieCandidate[] = [];
  for (const subjType of [2, 6]) {
    const url = `https://api.bgm.tv/search/subject/${encodeURIComponent(query)}?type=${subjType}&responseGroup=medium&max_results=6`;
    const data = await fetchJsonWithTimeout(url, 7000, signal);
    const items = Array.isArray(data?.list) ? data.list : [];
    if (!items.length) continue;
    for (const item of items) {
      const rdate = String(item.air_date || '');
      const iyr = rdate.length >= 4 ? rdate.slice(0, 4) : '';
      if (year && iyr && iyr !== year) continue;
      const imgs = item.images || {};
      const cover = String(imgs.large || imgs.common || imgs.medium || '');
      const score = Number(item.rating?.score || 0);
      out.push({
        source: 'bangumi',
        source_id: item.id,
        media_type: subjType === 2 ? 'anime' : 'tv',
        title: String(item.name_cn || item.name || '').trim(),
        original_title: String(item.name || '').trim(),
        year: iyr,
        rating: Math.round(score * 10) / 10,
        overview: String(item.summary || '').trim(),
        poster_url: cover,
        fanart_url: cover,
      });
    }
    if (out.length) break;
  }
  return out.slice(0, 6);
}

async function searchTvmaze(query: string, year: string, signal?: AbortSignal): Promise<MovieCandidate[]> {
  const url = `https://api.tvmaze.com/search/shows?q=${encodeURIComponent(query)}`;
  const data = await fetchJsonWithTimeout(url, 7000, signal);
  if (!Array.isArray(data)) return [];
  const out: MovieCandidate[] = [];
  for (const row of data.slice(0, 6)) {
    const show = row?.show || {};
    const premiered = String(show.premiered || '');
    const iyr = premiered.length >= 4 ? premiered.slice(0, 4) : '';
    if (year && iyr && iyr !== year) continue;
    const poster = String(show.image?.original || show.image?.medium || '');
    const summary = String(show.summary || '').replace(/<[^>]+>/g, '').trim();
    out.push({
      source: 'tvmaze',
      source_id: show.id,
      media_type: 'tv',
      title: String(show.name || '').trim(),
      original_title: String(show.name || '').trim(),
      year: iyr,
      rating: Math.round(Number(show.rating?.average || 0) * 10) / 10,
      runtime_min: Number(show.averageRuntime || show.runtime || 0),
      genres: Array.isArray(show.genres) ? show.genres : [],
      overview: summary,
      poster_url: poster,
      fanart_url: poster,
    });
  }
  return out;
}

async function searchJikan(query: string, year: string, signal?: AbortSignal): Promise<MovieCandidate[]> {
  const url = `https://api.jikan.moe/v4/anime?q=${encodeURIComponent(query)}&limit=5`;
  const data = await fetchJsonWithTimeout(url, 7000, signal);
  const items = Array.isArray(data?.data) ? data.data : [];
  const out: MovieCandidate[] = [];
  for (const item of items) {
    const iyr = String(item.year || String(item.aired?.from || '').slice(0, 4));
    if (year && iyr && iyr !== year) continue;
    const poster = String(item.images?.jpg?.large_image_url || item.images?.jpg?.image_url || '');
    out.push({
      source: 'jikan',
      source_id: item.mal_id,
      media_type: 'anime',
      title: String(item.title_japanese || item.title || '').trim(),
      original_title: String(item.title || '').trim(),
      year: iyr,
      rating: Math.round(Number(item.score || 0) * 10) / 10,
      genres: Array.isArray(item.genres) ? item.genres.map((g: any) => String(g?.name || '')).filter(Boolean) : [],
      overview: String(item.synopsis || '').trim(),
      poster_url: poster,
      fanart_url: poster,
    });
  }
  return out;
}

function normCompare(text: string): string {
  return String(text || '').toLowerCase().replace(/[\W_]+/g, '');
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

function scoreCandidate(
  cand: MovieCandidate,
  variants: string[],
  targetYear: string,
  mediaHint: string,
  episodeCount: number,
): number {
  const normCands = [cand.title, cand.original_title].map(normCompare).filter(Boolean);
  let bestTitle = 0;
  for (const q of variants) {
    const nq = normCompare(q);
    if (!nq) continue;
    for (const nc of normCands) {
      if (nq === nc) {
        bestTitle = Math.max(bestTitle, 65);
      } else if (nq.length >= 2 && (nq.includes(nc) || nc.includes(nq))) {
        const ratio = Math.min(nq.length, nc.length) / Math.max(nq.length, nc.length);
        bestTitle = Math.max(bestTitle, 32 + 24 * ratio);
      } else {
        bestTitle = Math.max(bestTitle, 36 * diceSimilarity(nq, nc));
      }
    }
  }

  let score = bestTitle;
  const hint = mediaHint.trim().toLowerCase();
  const mtype = String(cand.media_type || '').trim().toLowerCase();
  const src = String(cand.source || '').trim().toLowerCase();
  const wantTv = hint === 'series' || hint === 'tv' || episodeCount > 1;
  const wantMovie = hint === 'movie' && episodeCount <= 1;

  if (wantTv) {
    if (mtype === 'tv' || mtype === 'series' || mtype === 'anime') score += 22;
    else if (mtype === 'movie') score -= 22;
  } else if (wantMovie) {
    if (mtype === 'movie') score += 20;
    else if (mtype === 'tv') score -= 20;
  }

  if (hint === 'anime') {
    if (mtype === 'anime' || mtype === 'tv') score += 10;
    if (src === 'bangumi' || src === 'jikan') score += 12;
  }

  const cy = String(cand.year || '').slice(0, 4);
  const ty = String(targetYear || '').slice(0, 4);
  if (/^\d{4}$/.test(cy) && /^\d{4}$/.test(ty)) {
    const diff = Math.abs(Number(cy) - Number(ty));
    if (diff === 0) score += 20;
    else if (diff === 1) score += 10;
    else if (diff >= 3) score -= 12;
  }

  const sourceBonus: Record<string, number> = {
    tmdb: 12,
    bangumi: 10,
    tvmaze: 6,
    jikan: 5,
  };
  score += sourceBonus[src] || 0;
  if (cand.poster_url) score += 5;
  if (cand.fanart_url) score += 3;
  if (cand.overview) score += 3;
  if (Number(cand.rating || 0) > 0) score += 2;
  if (cand.actors && cand.actors.length) score += 2;
  return Math.round(score * 100) / 100;
}

export async function searchCandidatesInBrowser(
  rawQuery: string,
  opts: BrowserScrapeOptions = {},
): Promise<BrowserSearchResult> {
  const source = (opts.source || 'auto').trim().toLowerCase();
  const tmdbKey = (opts.tmdbApiKey || '').trim();
  const warnings: string[] = [];

  if (!isSourceBrowserSupported(source)) {
    return {
      items: [],
      usedProviders: [],
      warnings: [`数据源 ${source.toUpperCase()} 受浏览器跨域限制，已自动回退服务端查询`],
      fallbackRecommended: true,
    };
  }

  const rawQ = rawQuery.trim();
  if (!rawQ) {
    return { items: [], usedProviders: [], warnings: [], fallbackRecommended: false };
  }

  if (source === 'auto' && JAV_CODE_RE.test(rawQ) && (opts.mediaHint || '').toLowerCase() === 'jav') {
    return {
      items: [],
      usedProviders: [],
      warnings: ['JAV 番号源受浏览器跨域限制，自动回退服务端查询'],
      fallbackRecommended: true,
    };
  }

  const { clean, year: detectedYear, kind: inferredKind } = cleanSearchQuery(rawQ);
  const explicitYear = (opts.year || '').trim();
  const targetYear = explicitYear || detectedYear || (opts.yearHint || '').trim();
  const hint = (opts.mediaHint || '').trim().toLowerCase() || inferredKind;
  const epCount = Number(opts.episodeCount || 1);
  const variants = splitQueryVariants(clean, rawQ);
  const primaryQ = variants[0] || rawQ;
  const altQ = variants[1] || '';

  const jobs: Array<{ name: string; run: () => Promise<MovieCandidate[]> }> = [];
  const tmdbEp: 'multi' | 'movie' | 'tv' =
    source === 'tmdb' && (hint === 'series' || hint === 'tv')
      ? 'tv'
      : source === 'tmdb' && hint === 'movie'
        ? 'movie'
        : 'multi';

  if (source === 'tmdb') {
    if (!tmdbKey) {
      warnings.push('尚未在系统设置中配置 TMDB API Key');
    } else {
      jobs.push({ name: 'tmdb', run: () => searchTmdb(primaryQ, tmdbKey, explicitYear, tmdbEp, opts.signal) });
      if (altQ) jobs.push({ name: 'tmdb_alt', run: () => searchTmdb(altQ, tmdbKey, explicitYear, 'multi', opts.signal) });
    }
  } else if (source === 'bangumi') {
    jobs.push({ name: 'bangumi', run: () => searchBangumi(primaryQ, explicitYear, opts.signal) });
    if (altQ) jobs.push({ name: 'bangumi_alt', run: () => searchBangumi(altQ, explicitYear, opts.signal) });
  } else if (source === 'tvmaze') {
    jobs.push({ name: 'tvmaze', run: () => searchTvmaze(primaryQ, explicitYear, opts.signal) });
  } else if (source === 'jikan') {
    jobs.push({ name: 'jikan', run: () => searchJikan(primaryQ, explicitYear, opts.signal) });
  } else {
    const wantMovieOnly = hint === 'movie' && epCount <= 1;
    const autoTmdbEp: 'multi' | 'movie' = wantMovieOnly ? 'movie' : 'multi';
    if (tmdbKey) {
      jobs.push({ name: 'tmdb', run: () => searchTmdb(primaryQ, tmdbKey, explicitYear, autoTmdbEp, opts.signal) });
      if (altQ && altQ !== primaryQ) {
        jobs.push({ name: 'tmdb_alt', run: () => searchTmdb(altQ, tmdbKey, explicitYear, autoTmdbEp, opts.signal) });
      }
    } else {
      warnings.push('未配置 TMDB API Key，本次仅通过 Bangumi / TVMaze / Jikan 检索');
    }
    if (!wantMovieOnly) {
      jobs.push({ name: 'bangumi', run: () => searchBangumi(primaryQ, explicitYear, opts.signal) });
      if (altQ && altQ !== primaryQ) {
        jobs.push({ name: 'bangumi_alt', run: () => searchBangumi(altQ, explicitYear, opts.signal) });
      }
      jobs.push({ name: 'tvmaze', run: () => searchTvmaze(primaryQ, explicitYear, opts.signal) });
    }
    if (hint === 'anime' || hint === 'series' || hint === 'tv' || epCount > 1) {
      jobs.push({ name: 'jikan', run: () => searchJikan(altQ || primaryQ, explicitYear, opts.signal) });
    }
  }

  const settled = await Promise.allSettled(jobs.map((j) => j.run()));
  const rawCands: MovieCandidate[] = [];
  const usedProviders: string[] = [];
  settled.forEach((res, idx) => {
    if (res.status === 'fulfilled' && res.value.length) {
      usedProviders.push(jobs[idx].name);
      rawCands.push(...res.value);
    }
  });

  const seen = new Set<string>();
  const unique: MovieCandidate[] = [];
  for (const c of rawCands) {
    const key = `${c.source}|${c.source_id}|${c.media_type}`;
    if (seen.has(key)) continue;
    seen.add(key);
    const sc = scoreCandidate(c, variants, targetYear, hint, epCount);
    const conf = sc >= 72 ? 'high' : sc >= 42 ? 'medium' : 'low';
    unique.push({ ...c, match_score: sc, match_confidence: conf });
  }
  unique.sort((a, b) => Number(b.match_score || 0) - Number(a.match_score || 0));

  return {
    items: unique.slice(0, 24),
    usedProviders,
    warnings,
    fallbackRecommended: false,
  };
}

export async function enrichCandidateInBrowser(
  cand: MovieCandidate,
  tmdbApiKey: string,
  signal?: AbortSignal,
): Promise<{ candidate: MovieCandidate; enriched: boolean }> {
  const src = String(cand.source || '').toLowerCase();
  const sid = cand.source_id;

  if (src === 'bangumi' && sid) {
    const det = await fetchJsonWithTimeout(`https://api.bgm.tv/v0/subjects/${encodeURIComponent(String(sid))}`, 7000, signal);
    if (det && typeof det === 'object') {
      const tags = Array.isArray(det.tags)
        ? det.tags.slice(0, 8).map((t: any) => String(t?.name || '').trim()).filter(Boolean)
        : [];
      const imgs = det.images || {};
      const cover = String(imgs.large || imgs.common || cand.poster_url || '');
      return {
        enriched: true,
        candidate: {
          ...cand,
          title: String(det.name_cn || det.name || cand.title || '').trim(),
          original_title: String(det.name || cand.original_title || '').trim(),
          overview: String(det.summary || cand.overview || '').trim(),
          genres: (cand.genres && cand.genres.length) ? cand.genres : tags,
          poster_url: cover,
          fanart_url: cover,
        },
      };
    }
    return { candidate: cand, enriched: false };
  }

  if (src !== 'tmdb' || !sid || !tmdbApiKey.trim()) {
    return { candidate: cand, enriched: src === 'tvmaze' || src === 'jikan' };
  }

  const mtype = cand.media_type === 'tv' ? 'tv' : 'movie';
  const url = `${TMDB_API_BASE}/${mtype}/${encodeURIComponent(String(sid))}?api_key=${encodeURIComponent(tmdbApiKey)}&append_to_response=credits&language=zh-CN`;
  const det = await fetchJsonWithTimeout(url, 8000, signal);
  if (!det || typeof det !== 'object') {
    return { candidate: cand, enriched: false };
  }

  const credits = det.credits || {};
  let directors: string[] = Array.isArray(credits.crew)
    ? credits.crew.filter((c: any) => c?.job === 'Director' && c?.name).map((c: any) => String(c.name))
    : [];
  if (!directors.length && Array.isArray(det.created_by)) {
    directors = det.created_by.map((c: any) => String(c?.name || '')).filter(Boolean);
  }
  const actors: string[] = Array.isArray(credits.cast)
    ? credits.cast.slice(0, 10).map((c: any) => String(c?.name || '')).filter(Boolean)
    : [];
  const genres: string[] = Array.isArray(det.genres)
    ? det.genres.map((g: any) => String(g?.name || '')).filter(Boolean)
    : [];
  const epRt = Array.isArray(det.episode_run_time) && det.episode_run_time.length ? det.episode_run_time[0] : 0;
  const runtimeMin = Number(det.runtime || epRt || 0);
  const rdate = String(det.release_date || det.first_air_date || '');

  const countries: string[] = [];
  if (Array.isArray(det.production_countries)) {
    for (const pc of det.production_countries) {
      const c = normalizeCountry(pc?.iso_3166_1 || pc?.name || '');
      if (c && !countries.includes(c)) countries.push(c);
    }
  }
  if (!countries.length && Array.isArray(det.origin_country)) {
    for (const oc of det.origin_country) {
      const c = normalizeCountry(String(oc || ''));
      if (c && !countries.includes(c)) countries.push(c);
    }
  }

  const tmdbSeasons: Array<{ season: number; title: string; year: string; poster_url: string }> = [];
  if (mtype === 'tv' && Array.isArray(det.seasons)) {
    for (const s of det.seasons) {
      if (s?.season_number === undefined || s?.season_number === null) continue;
      tmdbSeasons.push({
        season: Number(s.season_number),
        title: String(s.name || '').trim(),
        year: String(s.air_date || '').slice(0, 4),
        poster_url: s.poster_path ? `${TMDB_IMAGE_POSTER}${s.poster_path}` : '',
      });
    }
  }

  const collectionName = det.belongs_to_collection?.name ? String(det.belongs_to_collection.name).trim() : '';

  return {
    enriched: true,
    candidate: {
      ...cand,
      title: String(det.title || det.name || cand.title || '').trim(),
      original_title: String(det.original_title || det.original_name || cand.original_title || '').trim(),
      year: rdate.length >= 4 ? rdate.slice(0, 4) : cand.year,
      rating: Math.round(Number(det.vote_average ?? cand.rating ?? 0) * 10) / 10,
      runtime_min: runtimeMin,
      overview: String(det.overview || cand.overview || '').trim(),
      genres,
      directors,
      actors,
      country: countries.join(', '),
      collection_name: collectionName,
      tmdb_seasons: tmdbSeasons,
      poster_url: det.poster_path ? `${TMDB_IMAGE_POSTER}${det.poster_path}` : cand.poster_url,
      fanart_url: det.backdrop_path ? `${TMDB_IMAGE_ORIGINAL}${det.backdrop_path}` : cand.fanart_url,
    },
  };
}

function blobToBase64(blob: Blob): Promise<string> {
  return new Promise((resolve) => {
    const reader = new FileReader();
    reader.onloadend = () => {
      const res = typeof reader.result === 'string' ? reader.result : '';
      const idx = res.indexOf(',');
      resolve(idx >= 0 ? res.slice(idx + 1) : res);
    };
    reader.onerror = () => resolve('');
    reader.readAsDataURL(blob);
  });
}

export async function fetchImageAsBase64(url: string, timeoutMs = 12000, signal?: AbortSignal): Promise<string> {
  if (!url || !/^https?:\/\//i.test(url)) return '';
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  const onAbort = () => controller.abort();
  if (signal) {
    if (signal.aborted) {
      clearTimeout(timer);
      return '';
    }
    signal.addEventListener('abort', onAbort, { once: true });
  }
  try {
    const resp = await fetch(url, { method: 'GET', mode: 'cors', signal: controller.signal });
    if (!resp.ok) return '';
    const blob = await resp.blob();
    if (blob.size < 64 || blob.size > 15 * 1024 * 1024) return '';
    return await blobToBase64(blob);
  } catch {
    return '';
  } finally {
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onAbort);
  }
}

export async function fetchCandidateAssetsInBrowser(
  cand: MovieCandidate,
  opts: { includeSeasons?: boolean; signal?: AbortSignal } = {},
): Promise<ClientScrapeAssets> {
  const posterUrl = String(cand.poster_url || '').trim();
  const fanartUrl = String(cand.fanart_url || '').trim();

  const posterPromise = posterUrl ? fetchImageAsBase64(posterUrl, 12000, opts.signal) : Promise.resolve('');
  const fanartPromise =
    fanartUrl && fanartUrl !== posterUrl
      ? fetchImageAsBase64(fanartUrl, 15000, opts.signal)
      : Promise.resolve('');

  const [posterB64, rawFanartB64] = await Promise.all([posterPromise, fanartPromise]);
  const fanartB64 = fanartUrl && fanartUrl === posterUrl ? posterB64 : rawFanartB64;

  const seasonPosters: Record<string, string> = {};
  if (opts.includeSeasons && Array.isArray(cand.tmdb_seasons) && cand.tmdb_seasons.length) {
    const seasons = cand.tmdb_seasons.slice(0, 12).filter((s) => s.poster_url);
    // Limit season poster downloads to small batches of 3 to avoid saturating browser connections
    for (let i = 0; i < seasons.length; i += 3) {
      if (opts.signal?.aborted) break;
      const chunk = seasons.slice(i, i + 3);
      const imgs = await Promise.all(
        chunk.map((s) => fetchImageAsBase64(s.poster_url, 10000, opts.signal)),
      );
      chunk.forEach((s, idx) => {
        if (imgs[idx]) seasonPosters[String(s.season)] = imgs[idx];
      });
    }
  }

  return {
    poster_b64: posterB64,
    fanart_b64: fanartB64,
    season_posters_b64: seasonPosters,
    fallback_server_download: false,
  };
}

import { readFileSync } from 'node:fs';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { MovieCandidate } from '@/types';
import {
  cleanSearchQuery,
  extractSequelNumber,
  pickAutoCandidate,
  scoreCandidate,
  searchCandidatesInBrowser,
} from '../clientScraper';

interface SharedFixture {
  sequel_cases: Array<{ text: string; expected: string | null }>;
  pick_cases: Array<{
    id: string;
    queries: string[];
    target_year: string;
    media_hint: string;
    episode_count: number;
    candidates: MovieCandidate[];
    expected_title: string | null;
  }>;
  ranking_cases: Array<{
    id: string;
    queries: string[];
    target_year: string;
    media_hint: string;
    episode_count: number;
    winner: MovieCandidate;
    loser: MovieCandidate;
    min_margin: number;
  }>;
}

const FIXTURE_URL = new URL('../../../../../../../tests/fixtures/scrape_scoring_cases.json', import.meta.url);
const sharedFixture: SharedFixture = JSON.parse(readFileSync(FIXTURE_URL, 'utf-8'));

describe('clientScraper & scrapeScoring (shared cross-language fixture)', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('extracts sequel numbers identically to backend fixture', () => {
    for (const item of sharedFixture.sequel_cases) {
      expect(extractSequelNumber(item.text), item.text).toBe(item.expected);
    }
  });

  it('matches all shared auto-accept pick_cases identically to backend', () => {
    for (const c of sharedFixture.pick_cases) {
      const scored = c.candidates
        .map((cand) => ({
          ...cand,
          match_score: scoreCandidate(cand, c.queries, c.target_year, c.media_hint, c.episode_count),
        }))
        .sort((a, b) => Number(b.match_score || 0) - Number(a.match_score || 0));

      const { candidate } = pickAutoCandidate(scored, {
        targetYear: c.target_year,
        mediaHint: c.media_hint,
        episodeCount: c.episode_count,
      });

      if (c.expected_title === null) {
        expect(candidate, `Case ${c.id} should reject`).toBeNull();
      } else {
        expect(candidate?.title, `Case ${c.id}`).toBe(c.expected_title);
      }
    }
  });

  it('satisfies all shared ranking_cases margins', () => {
    for (const c of sharedFixture.ranking_cases) {
      const w = scoreCandidate(c.winner, c.queries, c.target_year, c.media_hint, c.episode_count);
      const l = scoreCandidate(c.loser, c.queries, c.target_year, c.media_hint, c.episode_count);
      expect(w, c.id).toBeGreaterThanOrEqual(l + c.min_margin);
    }
  });

  it('cleans release noise, ad prefixes, years, and season markers', () => {
    expect(cleanSearchQuery('Oppenheimer.2023.2160p.BluRay.x265-WiKi')).toEqual({
      clean: 'Oppenheimer',
      year: '2023',
      kind: '',
    });
    expect(cleanSearchQuery('www.example.com_葬送的芙莉莲 S01 1080p')).toEqual({
      clean: '葬送的芙莉莲',
      year: '',
      kind: 'tv',
    });
  });

  it('skips TVMaze/Bangumi when auto-searching a single movie, but queries them for anime', async () => {
    const requestedUrls: string[] = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      requestedUrls.push(String(input));
      return new Response(JSON.stringify({ results: [], list: [], data: [] }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      });
    });

    await searchCandidatesInBrowser('Oppenheimer (2023)', {
      source: 'auto',
      mediaHint: 'movie',
      tmdbApiKey: 'demo-key',
      episodeCount: 1,
    });
    expect(requestedUrls.some((u) => u.includes('themoviedb.org/3/search/movie'))).toBe(true);
    expect(requestedUrls.some((u) => u.includes('tvmaze.com'))).toBe(false);
    expect(requestedUrls.some((u) => u.includes('api.bgm.tv'))).toBe(false);

    requestedUrls.length = 0;
    await searchCandidatesInBrowser('Frieren', {
      source: 'auto',
      mediaHint: 'anime',
      tmdbApiKey: 'demo-key',
      episodeCount: 12,
    });
    expect(requestedUrls.some((u) => u.includes('api.bgm.tv'))).toBe(true);
    expect(requestedUrls.some((u) => u.includes('tvmaze.com'))).toBe(true);
    expect(requestedUrls.some((u) => u.includes('api.jikan.moe'))).toBe(true);
  });

  it('recommends server fallback for JAV codes in browser auto mode', async () => {
    const res = await searchCandidatesInBrowser('SONE-760', {
      source: 'auto',
      mediaHint: 'jav',
    });
    expect(res.fallbackRecommended).toBe(true);
    expect(res.items).toEqual([]);
  });
});

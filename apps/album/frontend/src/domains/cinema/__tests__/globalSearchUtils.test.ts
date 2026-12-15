import { describe, expect, it } from 'vitest';
import { extractMatchingActors, filterDestinations, QUICK_DESTINATIONS } from '@/app/globalSearchUtils';

describe('globalSearchUtils (unified topbar search)', () => {
  it('returns all quick destinations for blank query and matches by Chinese/English keywords', () => {
    expect(filterDestinations('').length).toBe(QUICK_DESTINATIONS.length);
    expect(filterDestinations('追番').map((d) => d.tab)).toEqual(['hub']);
    expect(filterDestinations('cinema').map((d) => d.tab)).toEqual(['movies']);
    expect(filterDestinations('nonexistent_xyz')).toEqual([]);
  });

  it('extracts unique matching actors and directors from local movie hits with cap', () => {
    const movies = [
      { actors: ['基利安·墨菲', '小罗伯特·唐尼'], director: '克里斯托弗·诺兰' },
      { actors: ['克里斯托弗·诺兰', '艾米莉·布朗特', '基利安·墨菲'], director: '诺兰 / 合作导演' },
      { actors: ['诺兰·A', '诺兰·B', '诺兰·C', '诺兰·D'], director: '' },
    ];
    expect(extractMatchingActors(movies, '墨菲')).toEqual(['基利安·墨菲']);
    expect(extractMatchingActors(movies, '诺兰', 4)).toEqual([
      '克里斯托弗·诺兰',
      '诺兰',
      '诺兰·A',
      '诺兰·B',
    ]);
    expect(extractMatchingActors(movies, '')).toEqual([]);
  });
});

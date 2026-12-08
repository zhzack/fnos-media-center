import type {
  BangumiCalendarDay,
  BangumiConfig,
  BangumiFeed,
  BangumiItem,
  BangumiOverview,
  BangumiRule,
} from '../types';
import { apiRequest, postJson } from './http';

/** Native AutoBangumi RSS subscription, rules, calendar, download & standard rename archive API. */
export const bangumiApi = {
  getOverview: () => apiRequest<BangumiOverview>('/api/v1/bangumi/overview'),

  updateConfig: (patch: Partial<BangumiConfig> & { apply_downloader_to_rules?: boolean }) =>
    apiRequest<{ ok: boolean; config: BangumiConfig }>('/api/v1/bangumi/config', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }),

  getFeeds: () => apiRequest<{ items: BangumiFeed[] }>('/api/v1/bangumi/feeds'),

  addFeed: (payload: {
    name?: string;
    url: string;
    feed_type?: string;
    aggregate?: boolean;
    enabled?: boolean;
    poll_now?: boolean;
  }) => postJson<{ ok: boolean; feed: BangumiFeed; poll?: any }>('/api/v1/bangumi/feeds', payload),

  updateFeed: (feedId: string, patch: Partial<BangumiFeed>) =>
    apiRequest<{ ok: boolean; feed: BangumiFeed }>(`/api/v1/bangumi/feeds/${encodeURIComponent(feedId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }),

  deleteFeed: (feedId: string) =>
    apiRequest<{ ok: boolean; feed_id: string }>(`/api/v1/bangumi/feeds/${encodeURIComponent(feedId)}`, {
      method: 'DELETE',
    }),

  previewRss: (url: string) =>
    postJson<{
      url: string;
      feed_type: string;
      item_count: number;
      detected_shows: any[];
      items: any[];
    }>('/api/v1/bangumi/feeds/preview', { url }),

  getCalendar: (refresh: boolean = false) =>
    apiRequest<{ from_cache: boolean; days: BangumiCalendarDay[] }>(
      `/api/v1/bangumi/calendar?refresh=${refresh}`
    ),

  searchCatalog: (q: string, limit: number = 20) =>
    apiRequest<{ items: any[] }>(`/api/v1/bangumi/search?q=${encodeURIComponent(q)}&limit=${limit}`),

  getSubjectDetail: (bangumiId: string) =>
    apiRequest<{ ok: boolean; subject: any }>(`/api/v1/bangumi/subject/${encodeURIComponent(bangumiId)}`),

  getRules: (enabledOnly: boolean = false) =>
    apiRequest<{ items: BangumiRule[] }>(`/api/v1/bangumi/rules?enabled_only=${enabledOnly}`),

  createRule: (payload: Partial<BangumiRule> & { raw_title: string }) =>
    postJson<{ ok: boolean; rule: BangumiRule }>('/api/v1/bangumi/rules', payload),

  updateRule: (ruleId: string, patch: Partial<BangumiRule>) =>
    apiRequest<{ ok: boolean; rule: BangumiRule }>(`/api/v1/bangumi/rules/${encodeURIComponent(ruleId)}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(patch),
    }),

  deleteRule: (ruleId: string, deleteItems: boolean = false) =>
    apiRequest<{ ok: boolean; rule_id: string }>(
      `/api/v1/bangumi/rules/${encodeURIComponent(ruleId)}?delete_items=${deleteItems}`,
      { method: 'DELETE' }
    ),

  quickSubscribe: (payload: {
    title: string;
    official_title?: string;
    source?: 'mikan' | 'acgnx' | 'nyaa' | 'sukebei' | 'dmhy';
    season?: number;
    group_name?: string;
    resolution?: string;
    bangumi_id?: string;
    poster_url?: string;
    air_weekday?: number;
    total_episodes?: number;
    downloader?: string;
    save_root?: string;
    poll_now?: boolean;
  }) => postJson<{ ok: boolean; feed: BangumiFeed; rule: BangumiRule; poll?: any }>('/api/v1/bangumi/quick-subscribe', payload),

  pollFeeds: (payload?: { feed_id?: string; rule_id?: string; dry_run?: boolean }) =>
    postJson<{ ok: boolean; result: any }>('/api/v1/bangumi/poll', payload || {}),

  syncDownloads: () =>
    postJson<{ ok: boolean; result: { checked: number; archived: number; errors: string[] } }>('/api/v1/bangumi/sync', {}),

  backfillMissing: (payload?: { rule_id?: string; dry_run?: boolean }) =>
    postJson<{
      ok: boolean;
      dry_run: boolean;
      rules_checked: number;
      orphans_cleaned: number;
      missing_found: number;
      pushed_count: number;
      unresolved: Array<{ rule_id: string; title: string; episode: number; reason: string }>;
      details: any[];
    }>('/api/v1/bangumi/backfill', payload || {}),

  switchRulesDownloader: (downloader: 'aria2' | 'qb') =>
    postJson<{ ok: boolean; downloader: string; updated_rules: number }>('/api/v1/bangumi/rules/switch-downloader', {
      downloader,
    }),

  getItems: (params?: { rule_id?: string; status?: string; limit?: number }) => {
    const qs = new URLSearchParams();
    if (params?.rule_id) qs.set('rule_id', params.rule_id);
    if (params?.status) qs.set('status', params.status);
    if (params?.limit) qs.set('limit', String(params.limit));
    return apiRequest<{ items: BangumiItem[] }>(`/api/v1/bangumi/items${qs.toString() ? `?${qs}` : ''}`);
  },

  retryItem: (itemId: string, switchSource: boolean = false) =>
    postJson<{ ok: boolean; item_id: string; gid: string; source?: string; raw_title?: string }>(
      `/api/v1/bangumi/items/${encodeURIComponent(itemId)}/retry${switchSource ? '?switch_source=true' : ''}`,
      {}
    ),

  archiveItem: (itemId: string) =>
    postJson<{ ok: boolean; item_id: string; target_path: string; subtitles_moved: number; scraped_title: string }>(
      `/api/v1/bangumi/items/${encodeURIComponent(itemId)}/archive`,
      {}
    ),

  deleteItem: (itemId: string) =>
    apiRequest<{ ok: boolean; item_id: string }>(`/api/v1/bangumi/items/${encodeURIComponent(itemId)}`, {
      method: 'DELETE',
    }),
};

import { apiRequest, postJson, resolveMediaHubUrl } from './http';

/** Direct client for Media Hub (8090) via Portal `/p/media/api/*` or CORS direct URL. */
export const hubApi = {
  hubPaths: () => apiRequest<any>(resolveMediaHubUrl('paths')),
  hubRouting: () => apiRequest<any>(resolveMediaHubUrl('routing')),
  hubTasks: () => apiRequest<any>(resolveMediaHubUrl('tasks')),
  hubQbTasks: () => apiRequest<any>(resolveMediaHubUrl('qb_tasks')),
  hubQbAction: (action: string, hash: string, deleteFiles: boolean = false) =>
    postJson<any>(resolveMediaHubUrl('qb_action'), { action, hash, delete_files: deleteFiles }),
  hubSearch: (payload: {
    query: string;
    type?: string;
    sources?: string[];
    chinese?: boolean;
    uncensored?: boolean;
    res?: string | null;
    min_seeds?: number;
    sort?: string;
    verify_trackers?: boolean;
  }) => postJson<any>(resolveMediaHubUrl('search'), payload),
  hubVerifyTrackers: (hashes: string[]) =>
    postJson<any>(resolveMediaHubUrl('verify_trackers'), { hashes }),
  hubDownload: (payload: {
    magnet: string;
    title: string;
    dir: string;
    torrent_url?: string;
    code?: string;
    type?: string;
    size?: string;
    seeders?: number;
    resolution?: string;
    source?: string;
    hash?: string;
    tags?: string[];
    record_history?: boolean;
    client?: 'aria2' | 'qb';
  }) => postJson<any>(resolveMediaHubUrl('download'), payload),
  hubQbPush: (payload: {
    magnets?: string[];
    magnet?: string;
    host?: string;
    username?: string;
    password?: string;
    category?: string;
    savepath?: string;
  }) => postJson<any>(resolveMediaHubUrl('qb_push'), payload),
  hubTaskAction: (action: string, gid: string) =>
    postJson<any>(resolveMediaHubUrl('task_action'), { action, gid }),
  hubRefreshFeiniu: () => postJson<any>(resolveMediaHubUrl('refresh_feiniu'), {}),
  hubOrganizeScrape: (dir: string, category: string = 'movie', action: string = 'all', dryRun: boolean = false) =>
    postJson<any>(resolveMediaHubUrl('organize_and_scrape'), { dir, category, action, dry_run: dryRun }),
  hubCronOrganize: (mode: 'all' | 'movie' | 'jav' = 'all') =>
    postJson<any>(resolveMediaHubUrl('cron_organize'), { mode }),
  hubOrganizeTasks: () => apiRequest<any>(resolveMediaHubUrl('organize_tasks')),
  hubOrganizeTaskLogs: (taskId: string) =>
    apiRequest<any>(resolveMediaHubUrl(`organize_tasks/logs?task_id=${encodeURIComponent(taskId)}`)),
  hubCleanJunk: (dir: string, dryRun: boolean = true) =>
    postJson<any>(resolveMediaHubUrl('clean_junk'), { dir, dry_run: dryRun }),
  hubCompareScan: (dirs: string[], includeNonJav: boolean = true) =>
    postJson<any>(resolveMediaHubUrl('compare_videos/scan'), { dirs, include_non_jav: includeNonJav }),
  hubCompareDelete: (paths: string[], roots: string[]) =>
    postJson<any>(resolveMediaHubUrl('compare_videos/delete'), { paths, roots }),
  hubHistory: () => apiRequest<any>(resolveMediaHubUrl('history')),
  hubHistoryArchive: (payload: { type: string; items: any[] }) =>
    postJson<any>(resolveMediaHubUrl('history/archive'), payload),
  hubHistoryMagnets: () => apiRequest<any>(resolveMediaHubUrl('history/magnets')),
  hubConfigGet: () => apiRequest<any>(resolveMediaHubUrl('config')),
  hubConfigSave: (payload: { config?: any; patch?: any }) =>
    postJson<any>(resolveMediaHubUrl('config'), payload),
  hubConfigTest: (payload: {
    indexer: string;
    url: string;
    proxy?: string;
    api_key?: string;
    username?: string;
    password?: string;
  }) => postJson<any>(resolveMediaHubUrl('config/test'), payload),
  hubParseCodes: (payload: { text?: string; url?: string }) =>
    postJson<any>(resolveMediaHubUrl('parse_codes'), payload),
  hubTorrServerStatus: () => apiRequest<any>(resolveMediaHubUrl('torrserver/status')),
  hubTorrServerPrepare: (payload: {
    magnet?: string;
    torrent_url?: string;
    title?: string;
    poster?: string;
    type?: string;
  }) => postJson<any>(resolveMediaHubUrl('torrserver/prepare'), payload),
  hubTorrServerInfo: (hash: string) =>
    apiRequest<any>(resolveMediaHubUrl(`torrserver/info?hash=${encodeURIComponent(hash)}`)),
  hubTorrServerDrop: (hash: string) =>
    postJson<any>(resolveMediaHubUrl('torrserver/drop'), { hash }),
  resolveTorrServerStreamUrl: (params: {
    hash: string;
    index: number;
    remux?: boolean;
    transcode_video?: boolean;
    audio?: number;
    start?: number;
  }) => {
    const qs = new URLSearchParams({ hash: params.hash, index: String(params.index) });
    if (params.remux) qs.set('remux', '1');
    if (params.transcode_video) qs.set('transcode_video', '1');
    if (params.audio) qs.set('audio', String(params.audio));
    if (params.start && params.start > 0.5) qs.set('start', String(params.start));
    return resolveMediaHubUrl(`torrserver/stream?${qs.toString()}`);
  },
  hubOnlineRules: () => apiRequest<{ success: boolean; rules: any[] }>(resolveMediaHubUrl('online/rules')),
  hubOnlineImportRules: (rules: any) => postJson<any>(resolveMediaHubUrl('online/rules/import'), { rules }),
  hubOnlineSyncRules: (payload: { index_url: string; names?: string[]; limit?: number }) =>
    postJson<any>(resolveMediaHubUrl('online/rules/sync'), payload),
  hubOnlineToggleRule: (name: string, enabled: boolean) =>
    apiRequest<any>(resolveMediaHubUrl(`online/rules/${encodeURIComponent(name)}`), {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled }),
    }),
  hubOnlineDeleteRule: (name: string) =>
    apiRequest<any>(resolveMediaHubUrl(`online/rules/${encodeURIComponent(name)}`), { method: 'DELETE' }),
  hubOnlineSearch: (query: string, rules?: string[]) =>
    postJson<{ success: boolean; query: string; items: any[]; rule_stats: any[] }>(
      resolveMediaHubUrl('online/search'),
      { query, rules }
    ),
  hubOnlineChapters: (rule_name: string, source_url: string) =>
    postJson<{ success: boolean; rule_name: string; roads: Array<{ name: string; episodes: Array<{ index: number; title: string; url: string }> }> }>(
      resolveMediaHubUrl('online/chapters'),
      { rule_name, source_url }
    ),
  hubOnlineResolve: (rule_name: string, episode_url: string) =>
    postJson<{ success: boolean; stream_url?: string; stream_type?: string; referer?: string; user_agent?: string; page_url?: string; error?: string }>(
      resolveMediaHubUrl('online/resolve'),
      { rule_name, episode_url }
    ),
  resolveOnlineProxyUrl: (params: { url: string; referer?: string; ua?: string; remux?: boolean }) => {
    const qs = new URLSearchParams({ url: params.url });
    if (params.referer) qs.set('referer', params.referer);
    if (params.ua) qs.set('ua', params.ua);
    if (params.remux) qs.set('remux', '1');
    return resolveMediaHubUrl(`online/proxy?${qs.toString()}`);
  },
};

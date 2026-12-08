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
};

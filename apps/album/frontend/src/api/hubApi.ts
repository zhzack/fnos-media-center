import { apiRequest, postJson, resolveMediaHubUrl } from './http';

/** Direct client for Media Hub (8090) via Portal `/p/media/api/*` or CORS direct URL. */
export const hubApi = {
  hubPaths: () => apiRequest<any>(resolveMediaHubUrl('paths')),
  hubTasks: () => apiRequest<any>(resolveMediaHubUrl('tasks')),
  hubSearch: (payload: { query: string; type?: string; chinese?: boolean }) =>
    postJson<any>(resolveMediaHubUrl('search'), payload),
  hubDownload: (payload: { magnet: string; title: string; dir: string }) =>
    postJson<any>(resolveMediaHubUrl('download'), payload),
  hubTaskAction: (action: string, gid: string) =>
    postJson<any>(resolveMediaHubUrl('task_action'), { action, gid }),
  hubOrganizeScrape: (dir: string, category: string = 'movie', action: string = 'all') =>
    postJson<any>(resolveMediaHubUrl('organize_and_scrape'), { dir, category, action }),
  hubOrganizeTasks: () => apiRequest<any>(resolveMediaHubUrl('organize_tasks')),
};

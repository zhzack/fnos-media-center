import { apiRequest, postJson } from './http';

/** 媒体库目录整理：审计 / 计划 / 执行 / 校验 / 刮削 / 配置。 */
export const libraryApi = {
  libraryStatus: () => apiRequest<any>('/api/v1/library/status'),

  librarySaveConfig: (payload: Record<string, any>) =>
    apiRequest<any>('/api/v1/library/config', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  libraryAudit: (libraryId: string) => postJson<any>('/api/v1/library/audit', { library_id: libraryId }),

  libraryPlan: (mode: 'reconcile' | 'inbox', libraryId: string) =>
    postJson<any>('/api/v1/library/plan', { mode, library_id: libraryId }),

  libraryApply: (planId: string, asyncMode = false) =>
    postJson<any>('/api/v1/library/apply', { plan_id: planId, async_mode: asyncMode }),

  libraryVerify: (libraryId: string) => postJson<any>('/api/v1/library/verify', { library_id: libraryId }),

  libraryScrape: (libraryId: string, limit = 40, asyncMode = false) =>
    postJson<any>('/api/v1/library/scrape', { library_id: libraryId, limit, async_mode: asyncMode }),

  libraryHealth: (libraryId = '') =>
    postJson<any>('/api/v1/library/health', { library_id: libraryId }),

  libraryBackup: () => postJson<any>('/api/v1/library/backup', {}),

  libraryRollback: (planId: string) => postJson<any>('/api/v1/library/rollback', { plan_id: planId }),

  libraryQuarantineList: () => apiRequest<any>('/api/v1/library/quarantine'),

  libraryQuarantineRestore: (relPath: string, targetPath = '') =>
    postJson<any>('/api/v1/library/quarantine/restore', { rel_path: relPath, target_path: targetPath }),

  libraryQuarantinePurge: (relPaths: string[] = [], purgeAll = false) =>
    postJson<any>('/api/v1/library/quarantine/purge', { rel_paths: relPaths, purge_all: purgeAll }),

  libraryQuarantineCard: (movieId: number) =>
    postJson<any>('/api/v1/library/quarantine-card', { movie_id: movieId }),
};

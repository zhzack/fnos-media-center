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

  libraryApply: (planId: string) => postJson<any>('/api/v1/library/apply', { plan_id: planId }),

  libraryVerify: (libraryId: string) => postJson<any>('/api/v1/library/verify', { library_id: libraryId }),

  libraryScrape: (libraryId: string, limit = 40) =>
    postJson<any>('/api/v1/library/scrape', { library_id: libraryId, limit }),
};

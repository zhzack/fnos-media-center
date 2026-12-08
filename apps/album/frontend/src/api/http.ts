/** Core HTTP helpers and Media Hub endpoint resolver. */

export async function apiRequest<T = any>(url: string, options: RequestInit = {}): Promise<T> {
  const resp = await fetch(url, options);
  if (!resp.ok) {
    let msg = `HTTP ${resp.status} ${resp.statusText}`;
    try {
      const err = await resp.json();
      if (err.detail) msg = typeof err.detail === 'string' ? err.detail : JSON.stringify(err.detail);
      else if (err.error) msg = typeof err.error === 'string' ? err.error : JSON.stringify(err.error);
    } catch {}
    throw new Error(msg);
  }
  return resp.json();
}

export function postJson<T = any>(url: string, payload?: unknown): Promise<T> {
  return apiRequest<T>(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
}

let _configuredMediaHubUrl = '';

export function setMediaHubBase(url: string | undefined | null): void {
  _configuredMediaHubUrl = (url || '').trim().replace(/\/+$/, '');
}

const INPROC_HUB_SENTINELS = new Set(['', 'internal', 'inproc', 'http://127.0.0.1:8090', 'http://localhost:8090']);

export function resolveMediaHubUrl(subpath: string): string {
  const cleanSub = subpath.replace(/^\/+/, '');
  const normBase = _configuredMediaHubUrl.toLowerCase();
  if (INPROC_HUB_SENTINELS.has(normBase)) {
    return `/api/v1/acquire/${cleanSub}`;
  }
  const host = typeof window !== 'undefined' ? window.location.hostname : '127.0.0.1';
  let base = _configuredMediaHubUrl;
  if (host && host !== '127.0.0.1' && host !== 'localhost') {
    try {
      const u = new URL(base);
      if (u.hostname === '127.0.0.1' || u.hostname === 'localhost') {
        u.hostname = host;
        base = u.toString().replace(/\/+$/, '');
      }
    } catch {}
  }
  return `${base}/api/${cleanSub}`;
}

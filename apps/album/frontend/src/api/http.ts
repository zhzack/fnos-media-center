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

export function resolveMediaHubUrl(subpath: string): string {
  const cleanSub = subpath.replace(/^\/+/, '');
  if (typeof window !== 'undefined' && window.location.pathname.startsWith('/p/album')) {
    return `/p/media/api/${cleanSub}`;
  }
  const host = typeof window !== 'undefined' ? window.location.hostname : '127.0.0.1';
  const proto = typeof window !== 'undefined' ? window.location.protocol : 'http:';
  let base = _configuredMediaHubUrl;
  if (!base) {
    base = `${proto}//${host}:8090`;
  } else if (host && host !== '127.0.0.1' && host !== 'localhost') {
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

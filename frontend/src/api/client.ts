import { blockerLabels, v3ErrorLabels } from '../features/policy/labels/v3Labels';

export async function request<Response>(path: string, options?: RequestInit): Promise<Response> {
  const response = await fetch('/api' + path, options);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    if (typeof body?.code === 'string') {
      const label = v3ErrorLabels[body.code] ?? body.message;
      const blockers = Array.isArray(body?.detail?.blockers) ? body.detail.blockers : [];
      const blockerText = blockers
        .map((item: unknown) => {
          if (typeof item === 'string') return blockerLabels[item] ?? item;
          if (!item || typeof item !== 'object') return String(item);
          const value = item as { code?: string; message?: string; detail?: string };
          const code = value.code ?? '';
          return `${blockerLabels[code] ?? code}${value.message || value.detail ? ` — ${value.message ?? value.detail}` : ''}`;
        })
        .join('; ');
      throw new Error(`${label || `Permintaan ditolak (${body.code})`}${blockerText ? `: ${blockerText}` : ''}`);
    }
    const message = body?.detail?.error ?? body?.detail;
    throw new Error(typeof message === 'string' ? message : `Permintaan gagal (HTTP ${response.status}).`);
  }
  return response.json() as Promise<Response>;
}

export const send = <T>(method: string, path: string, body?: unknown) =>
  request<T>(path, {
    method,
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });

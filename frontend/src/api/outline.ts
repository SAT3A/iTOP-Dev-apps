import { request } from './client';
import type { ImportResult, OutlineDocument, OutlineStatus } from './types';

export const searchOutline = (query: string, signal?: AbortSignal) =>
  request<OutlineDocument[]>(`/outline/documents?query=${encodeURIComponent(query)}`, { signal });

export const importOutlineDocument = (documentId: string, title: string) =>
  request<ImportResult>('/policies/import-outline', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ document_id: documentId, title }),
  });

export const getOutlineStatus = (signal?: AbortSignal) => request<OutlineStatus>('/outline/status', { signal });

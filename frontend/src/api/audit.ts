import { request } from './client';
import type { Result, Run, TicketStatus } from './types';

export const getRuns = (signal?: AbortSignal) => request<Run[]>('/audit-runs', { signal });
export const historyPageSize = 20;
export const getRunHistory = (offset: number, signal: AbortSignal) =>
  request<Run[]>(`/audit-runs?include_history=true&limit=${historyPageSize + 1}&offset=${offset}`, { signal });

export async function getResults(runId: number, signal?: AbortSignal) {
  const results: Result[] = [];
  const limit = 500;
  for (let offset = 0; ; offset += limit) {
    const page = await request<Result[]>(`/audit-results?run_id=${runId}&limit=${limit}&offset=${offset}`, { signal });
    results.push(...page);
    if (page.length < limit) return results;
  }
}

export const getRun = (runId: number) => request<Run>(`/audit-runs/${runId}`);

export const startAudit = (ticketRef: string, statuses: TicketStatus[]) =>
  request<Run>('/audit-runs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ statuses, ...(ticketRef && { ticket_ref: ticketRef }) }),
  });

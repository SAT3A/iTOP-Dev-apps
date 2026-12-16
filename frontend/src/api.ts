export type Outcome = 'pass' | 'finding';
export const ticketStatuses = ['new', 'assigned', 'pending', 'resolved', 'closed'] as const;
export type TicketStatus = typeof ticketStatuses[number];

export function statusLabel(status: TicketStatus) {
  return status[0].toUpperCase() + status.slice(1);
}

export interface Run {
  id: number;
  started_at: string;
  finished_at: string | null;
  results_reset_at: string | null;
  status: 'running' | 'completed' | 'failed';
  error_summary: string | null;
  tickets_scanned: number;
  tickets_checked: number;
  scope: { ticket_ref?: string | null; ticket_status?: TicketStatus; statuses?: TicketStatus[] | null };
}

export interface Result {
  id: number;
  ticket_ref: string;
  ticket_status: string;
  ticket_title: string;
  outcome: Outcome;
  reason: string;
  evidence: { followup_date_as_written?: string; followup_time_as_written?: string; journal_available?: boolean };
  severity: string;
  rule_code: string;
  policy_version_id: number;
  policy_title: string;
  policy_section_title: string;
  pass_criteria: string;
}

interface PolicyVersion {
  version: { version_no: number };
  sections: { ticket_status: TicketStatus; section_ref: string; title: string; guidance: string }[];
  rules: { rule_code: string; ticket_status: TicketStatus; section_ref: string; pass_criteria: string }[];
}

export interface PolicySummary {
  id: number;
  title: string;
  active_version_id: number | null;
  archived_at: string | null;
}

export async function request<Response>(path: string, options?: RequestInit): Promise<Response> {
  const response = await fetch('/api' + path, options);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const message = body?.detail?.error ?? body?.detail;
    throw new Error(typeof message === 'string' ? message : `Permintaan gagal (HTTP ${response.status}).`);
  }
  return response.json() as Promise<Response>;
}

export const getRuns = (signal?: AbortSignal) => request<Run[]>('/audit-runs', { signal });
export const historyPageSize = 20;
export const getRunHistory = (offset: number, signal: AbortSignal) =>
  request<Run[]>(`/audit-runs?include_history=true&limit=${historyPageSize + 1}&offset=${offset}`, { signal });
export const getPolicies = (signal: AbortSignal) => request<PolicySummary[]>('/policies', { signal });

export async function getResults(runId: number, signal?: AbortSignal) {
  const results: Result[] = [];
  const limit = 500;
  for (let offset = 0; ; offset += limit) {
    const page = await request<Result[]>(`/audit-results?run_id=${runId}&limit=${limit}&offset=${offset}`, { signal });
    results.push(...page);
    if (page.length < limit) return results;
  }
}

export const getPolicy = (versionId: number, status: string | undefined, signal: AbortSignal) =>
  request<PolicyVersion>(`/policy-versions/${versionId}${status ? `?status=${encodeURIComponent(status)}` : ''}`, { signal });

export const getRun = (runId: number) => request<Run>(`/audit-runs/${runId}`);

export const startAudit = (ticketRef: string, statuses: TicketStatus[]) => request<Run>('/audit-runs', {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify({ statuses, ...(ticketRef && { ticket_ref: ticketRef }) }),
});

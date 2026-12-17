import { blockerLabels, v3ErrorLabels } from './v3Labels';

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

export const lifecycleSteps = ['DRAFT', 'COMPILING', 'IN_REVIEW', 'ACTIVE', 'DEACTIVATED', 'DISCARDED'] as const;
export type Lifecycle = typeof lifecycleSteps[number];
export const lifecycleLabels: Record<Lifecycle, string> = {
  DRAFT: 'DRAFT', COMPILING: 'COMPILING', IN_REVIEW: 'IN REVIEW', ACTIVE: 'ACTIVE',
  DEACTIVATED: 'DEACTIVATED', DISCARDED: 'DISCARDED',
};

export interface PolicySummary {
  id: number;
  title: string;
  active_version_id: number | null;
  archived_at: string | null;
  source_document_id: string | null;
  latest_version_id: number | null;
  latest_version_no: number | null;
  latest_lifecycle_status: Lifecycle | null;
}

export interface PolicyVersionSummary {
  id: number;
  policy_id: number;
  version_no: number;
  lifecycle_status: Lifecycle;
  created_at: string;
  published_at: string | null;
  retired_at: string | null;
}

export interface CompileRunSummary {
  id: number;
  status: 'QUEUED' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED';
  stage: string | null;
  extractor: string;
  model_id: string | null;
  prompt_version: string | null;
  requested_by: string | null;
  error_summary: string | null;
  compiler_strategy: 'LEGACY' | 'FULL_DOCUMENT_V3' | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface PolicySource extends PolicyVersionSummary {
  source_type: 'OUTLINE' | null;
  source_hash: string | null;
  source_meta: {
    document_id?: string; title?: string; url?: string | null;
    outline_updated_at?: string | null; fetched_at?: string; image_refs?: string[];
  };
  preview: string;
  preview_truncated: boolean;
  line_count: number;
  char_count: number;
}

export interface OutlineStatus {
  connected: boolean;
  user?: string | null;
  workspace?: string | null;
  message?: string;
}

export interface OutlineDocument {
  id: string;
  title: string;
  updated_at: string | null;
  url: string | null;
  policy_id: number | null;
}

export interface ImportResult {
  created: boolean;
  policy: { id: number; title: string };
  version: PolicyVersionSummary;
}

export async function request<Response>(path: string, options?: RequestInit): Promise<Response> {
  const response = await fetch('/api' + path, options);
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    if (typeof body?.code === 'string') {
      const label = v3ErrorLabels[body.code] ?? body.message;
      const blockers = Array.isArray(body?.detail?.blockers) ? body.detail.blockers : [];
      const blockerText = blockers.map((item: unknown) => {
        if (typeof item === 'string') return blockerLabels[item] ?? item;
        if (!item || typeof item !== 'object') return String(item);
        const value = item as { code?: string; message?: string; detail?: string };
        const code = value.code ?? '';
        return `${blockerLabels[code] ?? code}${value.message || value.detail ? ` — ${value.message ?? value.detail}` : ''}`;
      }).join('; ');
      throw new Error(`${label || `Permintaan ditolak (${body.code})`}${blockerText ? `: ${blockerText}` : ''}`);
    }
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

export const searchOutline = (query: string, signal?: AbortSignal) =>
  request<OutlineDocument[]>(`/outline/documents?query=${encodeURIComponent(query)}`, { signal });

export const importOutlineDocument = (documentId: string, title: string) =>
  request<ImportResult>('/policies/import-outline', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ document_id: documentId, title }),
  });

export const getOutlineStatus = (signal?: AbortSignal) => request<OutlineStatus>('/outline/status', { signal });

export const getPolicyVersions = (policyId: number, signal?: AbortSignal) =>
  request<PolicyVersionSummary[]>(`/policies/${policyId}/versions`, { signal });

export const getPolicySource = (versionId: number, signal?: AbortSignal) =>
  request<PolicySource>(`/policy-versions/${versionId}/source`, { signal });

// ---------------------------------------------------------------- policy compiler

export type ReviewStatus = 'PROPOSED' | 'APPROVED' | 'EDITED' | 'REJECTED';
export const severities = ['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'] as const;
export const obligations = ['MUST', 'MUST_NOT', 'SHOULD', 'MAY'] as const;
export const subjects = ['TICKET_STATE', 'JOURNAL_ENTRY', 'STATUS_TRANSITION'] as const;
export const evaluationTypes = ['DETERMINISTIC', 'SEMANTIC', 'HYBRID'] as const;
export const notRequirementReasons = ['INTRODUCTION', 'EXAMPLE', 'DEFINITION', 'NOT_AUDITABLE', 'OTHER'] as const;

export type BasisRole = 'PRIMARY' | 'INHERITED' | 'SUPPORT';
/** Where a rule's obligation is written: its own unit (PRIMARY), what it inherits (heading, list intro, ...), or support. Source text is data. */
export interface BasisEntry {
  role: BasisRole; unit: string; relation: string | null; distance: number | null; cited: boolean | null;
  section_id: string | null; line_start: number | null; line_end: number | null;
  text: string | null; text_truncated: boolean; anchor: string | null;
}

export interface RuleRow {
  id: number;
  rule_id: string;
  section_id: string;
  line_start: number;
  line_end: number;
  source_quote: string;
  requirement: string;
  obligation: string;
  subject: string;
  evaluation_type: string;
  validator_name: string | null;
  validator_params: Record<string, unknown>;
  needs_validator: boolean;
  applicability: { conditions?: { field?: string; op?: string; values?: string[]; description?: string }[]; unmapped_scope?: string[] };
  evidence_sources: string[];
  criteria: { pass_when: string[]; fail_when: string[]; unknown_when: string[] };
  ambiguities: string[];
  created_by_admin: boolean;
  review_status: ReviewStatus;
  severity: string | null;
  mandatory: boolean | null;
  weight: number;
  reviewed_by: string | null;
  additional_source_count: number;
  example_count: number;
  /** Only for rules made by a V2 compile; empty otherwise. */
  basis?: BasisEntry[];
  basis_status?: 'ok' | 'none' | 'source_changed';
}

export interface FlagRow { flag_type: string; label: string; blocks_activation: boolean; raised_at: string }
export interface NotRequirementRow {
  id: number; section_id: string; reason: string; quote: string; line_start: number; review_status: ReviewStatus;
}
export interface UnresolvedRow {
  id: number; origin: string; kind: string; description: string; section_id: string | null; quote: string | null;
  resolved_at: string | null; resolution_note: string | null;
}
export interface UncoveredRow { section_id: string; line: number; kind: string; text: string }
export interface RunInfo {
  id: number; status: 'QUEUED' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED'; stage: string | null;
  extractor: string; model_id: string | null; error_summary: string | null; created_at: string;
  finished_at: string | null; counts: { sections: number; rules: number; not_requirements: number; unresolved: number } | null;
  llm_totals: { calls: number; input_tokens: number; output_tokens: number } | null;
  progress: {
    role: string; model: string; attempt: number; batch: number[] | string | null; calls: number; input_tokens: number; output_tokens: number;
     last_problems?: string[]; v2_stage?: string; v3_stage?: string;
  } | null;
  normalization: { code: string; rule: string; message: string }[];
}
export interface ReviewData {
  version: PolicyVersionSummary & { effective_from: string | null; deactivation_reason: string | null; source_type: string | null };
  run: RunInfo | null;
  flags: FlagRow[];
  blocking: string[];
  rules: RuleRow[];
  not_requirements: NotRequirementRow[];
  unresolved: UnresolvedRow[];
  sections: { section_id: string; heading: string | null; start_line: number }[];
  uncovered: UncoveredRow[];
}
export interface ValidatorInfo { name: string; description: string; subjects: string[] }
export interface PolicyCatalog { validators: ValidatorInfo[]; condition_fields: Record<string, string>; evidence_sources: Record<string, string> }

const send = <T>(method: string, path: string, body?: unknown) => request<T>(path, {
  method,
  headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
  body: body === undefined ? undefined : JSON.stringify(body),
});

export const getReview = (versionId: number, signal?: AbortSignal) =>
  request<ReviewData>(`/policy-versions/${versionId}/review`, { signal });
export const getCatalog = () => request<PolicyCatalog>('/policy-catalog');
export const cancelRun = (runId: number) => send<unknown>('POST', `/compile-runs/${runId}/cancel`);
export const patchRule = (ruleId: number, body: Record<string, unknown>) => send<unknown>('PATCH', `/policy-rules/${ruleId}`, body);
export const decideRule = (ruleId: number, decision: ReviewStatus) =>
  send<unknown>('POST', `/policy-rules/${ruleId}/review`, { decision });
export const bulkReview = (versionId: number, body: Record<string, unknown>) =>
  send<{ updated: number }>('POST', `/policy-versions/${versionId}/rules/bulk-review`, body);
export const addManualRule = (versionId: number, body: Record<string, unknown>) =>
  send<{ rule_id: string }>('POST', `/policy-versions/${versionId}/rules`, body);
export const addNotRequirement = (versionId: number, body: Record<string, unknown>) =>
  send<unknown>('POST', `/policy-versions/${versionId}/not-requirements`, body);
export const decideNotRequirement = (itemId: number, decision: ReviewStatus) =>
  send<unknown>('POST', `/policy-not-requirements/${itemId}/review`, { decision });
export const resolveUnresolved = (itemId: number, note: string) =>
  send<unknown>('POST', `/policy-unresolved/${itemId}/resolve`, { note });
export const activateVersion = (id: number) => send<unknown>('POST', `/policy-versions/${id}/activate`, {});
export const discardVersion = (id: number) => send<unknown>('POST', `/policy-versions/${id}/discard`, {});
export const deactivateVersion = (id: number) => send<unknown>('POST', `/policy-versions/${id}/deactivate`, {});
export const checkSource = (id: number) => send<{ changed: boolean }>('POST', `/policy-versions/${id}/check-source`);

// ------------------------------------------------------- FULL_DOCUMENT_V3 review

export type CompilerStrategy = 'LEGACY' | 'FULL_DOCUMENT_V3';
export interface V3SourceRef {
  role: string; section_id: string; line_start: number; line_end: number;
  exact_quote: string; [key: string]: unknown;
}
export interface V3Rule {
  id: number; rule_id: string; local_key: string; section_id: string; line_start: number; line_end: number;
  source_quote: string; source_refs: V3SourceRef[]; requirement: string; obligation: string; subject: string;
  evaluation_type: string; validator_name: string | null; validator_params: Record<string, unknown>;
  needs_validator: boolean; applicability: Record<string, unknown>; evidence_sources: string[];
  criteria: { pass_when?: string[]; fail_when?: string[]; unknown_when?: string[]; [key: string]: unknown };
  ambiguities: string[]; depends_on: string[]; llm_proposal: Record<string, unknown>;
  review_status: ReviewStatus; severity: string | null; mandatory: boolean | null; weight: number;
  created_by_admin: boolean; reviewed_by: string | null; reviewed_at?: string | null;
}
export interface V3Issue {
  id: number; issue_code: string; candidate_key: string | null; kind: string; origin: string;
  description: string; section_id: string | null; quote: string | null; resolved_at: string | null;
  resolved_by: string | null; resolution_note: string | null;
}
export interface V3Blocker { code: string; [key: string]: unknown }
export interface V3Readiness {
  ready?: boolean; blockers: V3Blocker[]; [key: string]: unknown;
}
export interface V3Event {
  id: number; event_type: string; actor: string; created_at: string; policy_rule_id: number | null;
  unresolved_item_id: number | null; before_state: Record<string, unknown>; after_state: Record<string, unknown>;
  [key: string]: unknown;
}
export interface V3Run {
  id: number; status: 'QUEUED' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED'; stage: string | null;
  model_id: string | null; error_summary: string | null; progress: Record<string, unknown> | null;
  usage: Record<string, unknown>; scan: Record<string, unknown>; created_at?: string; finished_at?: string | null;
}
export interface ReviewV3Data {
  version: PolicyVersionSummary & { effective_from: string | null; deactivation_reason: string | null; source_type: string | null };
  strategy: 'FULL_DOCUMENT_V3'; run: V3Run | null; rules: V3Rule[]; issues: V3Issue[];
  sections: { id: number; section_id: string; heading: string | null; start_line: number; end_line: number; text: string }[];
  readiness: V3Readiness;
  attestation: { exists: boolean; stale: boolean; actor: string | null; created_at: string | null };
  events: V3Event[];
}
export interface BulkApproveV3Result {
  approved: { rule?: V3Rule; event?: V3Event }[];
  rejected: { rule_id: string; code: string; message: string; detail?: Record<string, unknown> }[];
}
export interface ManualRuleV3Body {
  section_id: string; anchor_hint: string; requirement: string; obligation: string; subject: string;
  evaluation_type: string; evidence_sources: string[]; criteria: Record<string, unknown>;
  severity: string; mandatory: boolean; weight?: number; validator_name?: string | null;
  validator_params?: Record<string, unknown>; applicability?: Record<string, unknown>;
  ambiguities?: string[]; depends_on?: string[];
}

export const getCompileRuns = (versionId: number, signal?: AbortSignal) =>
  request<CompileRunSummary[]>(`/policy-versions/${versionId}/compile-runs`, { signal });
export const compileVersion = (id: number, strategy?: CompilerStrategy) => send<V3Run & { id: number }>(
  'POST', `/policy-versions/${id}/compile`, strategy ? { strategy } : undefined);
export const recompileVersion = (id: number) => send<V3Run & { new_version_id?: number }>('POST', `/policy-versions/${id}/recompile`);
export const getReviewV3 = (versionId: number, signal?: AbortSignal) =>
  request<ReviewV3Data>(`/policy-versions/${versionId}/v3/review`, { signal });
export const approveRuleV3 = (versionId: number, ruleId: string, body: {
  severity: string; mandatory: boolean; weight?: number; note?: string;
}) => send<unknown>('POST', `/policy-versions/${versionId}/v3/rules/${encodeURIComponent(ruleId)}/approve`, body);
export const rejectRuleV3 = (versionId: number, ruleId: string, note: string) =>
  send<unknown>('POST', `/policy-versions/${versionId}/v3/rules/${encodeURIComponent(ruleId)}/reject`, { note });
export const patchRuleV3 = (versionId: number, ruleId: string, changes: Record<string, unknown>) =>
  send<unknown>('PATCH', `/policy-versions/${versionId}/v3/rules/${encodeURIComponent(ruleId)}`, { changes });
export const bulkApproveV3 = (versionId: number, items: {
  rule_id: string; severity: string; mandatory: boolean; weight?: number; note?: string;
}[], note?: string) => send<BulkApproveV3Result>('POST', `/policy-versions/${versionId}/v3/rules/bulk-approve`, { items, ...(note ? { note } : {}) });
export const addManualRuleV3 = (versionId: number, body: ManualRuleV3Body) =>
  send<unknown>('POST', `/policy-versions/${versionId}/v3/rules`, body);
export const resolveIssueV3 = (versionId: number, issueId: number, resolution_kind: string, note: string) =>
  send<unknown>('POST', `/policy-versions/${versionId}/v3/issues/${issueId}/resolve`, { resolution_kind, note });
export const attestV3 = (versionId: number) => send<unknown>('POST', `/policy-versions/${versionId}/v3/attest`);
export const revokeAttestV3 = (versionId: number, note: string) =>
  send<unknown>('POST', `/policy-versions/${versionId}/v3/attest/revoke`, { note });
export const getReadinessV3 = (versionId: number, signal?: AbortSignal) =>
  request<V3Readiness>(`/policy-versions/${versionId}/v3/readiness`, { signal });
export const getEventsV3 = (versionId: number, signal?: AbortSignal) =>
  request<V3Event[]>(`/policy-versions/${versionId}/v3/events`, { signal });


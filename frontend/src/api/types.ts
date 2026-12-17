// Shared API types and enum-like constants. No network code here.

export type Outcome = 'pass' | 'finding';
export const ticketStatuses = ['new', 'assigned', 'pending', 'resolved', 'closed'] as const;
export type TicketStatus = (typeof ticketStatuses)[number];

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

export const lifecycleSteps = ['DRAFT', 'COMPILING', 'IN_REVIEW', 'ACTIVE', 'DEACTIVATED', 'DISCARDED'] as const;
export type Lifecycle = (typeof lifecycleSteps)[number];
export const lifecycleLabels: Record<Lifecycle, string> = {
  DRAFT: 'DRAFT',
  COMPILING: 'COMPILING',
  IN_REVIEW: 'IN REVIEW',
  ACTIVE: 'ACTIVE',
  DEACTIVATED: 'DEACTIVATED',
  DISCARDED: 'DISCARDED',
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
    document_id?: string;
    title?: string;
    url?: string | null;
    outline_updated_at?: string | null;
    fetched_at?: string;
    image_refs?: string[];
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

import type { PolicyVersionSummary } from './types';
import type { ReviewStatus } from './reviewTypes';

export type CompilerStrategy = 'LEGACY' | 'FULL_DOCUMENT_V3';
export interface V3SourceRef {
  role: string;
  section_id: string;
  line_start: number;
  line_end: number;
  exact_quote: string;
  [key: string]: unknown;
}
export interface V3Rule {
  id: number;
  rule_id: string;
  local_key: string;
  section_id: string;
  line_start: number;
  line_end: number;
  source_quote: string;
  source_refs: V3SourceRef[];
  requirement: string;
  obligation: string;
  subject: string;
  evaluation_type: string;
  validator_name: string | null;
  validator_params: Record<string, unknown>;
  needs_validator: boolean;
  applicability: Record<string, unknown>;
  evidence_sources: string[];
  criteria: { pass_when?: string[]; fail_when?: string[]; unknown_when?: string[]; [key: string]: unknown };
  ambiguities: string[];
  depends_on: string[];
  llm_proposal: Record<string, unknown>;
  review_status: ReviewStatus;
  severity: string | null;
  mandatory: boolean | null;
  weight: number;
  created_by_admin: boolean;
  reviewed_by: string | null;
  reviewed_at?: string | null;
}
export interface V3Issue {
  id: number;
  issue_code: string;
  candidate_key: string | null;
  kind: string;
  origin: string;
  description: string;
  section_id: string | null;
  quote: string | null;
  resolved_at: string | null;
  resolved_by: string | null;
  resolution_note: string | null;
}
export interface V3Blocker {
  code: string;
  [key: string]: unknown;
}
export interface V3Readiness {
  ready?: boolean;
  blockers: V3Blocker[];
  [key: string]: unknown;
}
export interface V3Event {
  id: number;
  event_type: string;
  actor: string;
  created_at: string;
  policy_rule_id: number | null;
  unresolved_item_id: number | null;
  before_state: Record<string, unknown>;
  after_state: Record<string, unknown>;
  [key: string]: unknown;
}
export interface V3Run {
  id: number;
  status: 'QUEUED' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED';
  stage: string | null;
  model_id: string | null;
  error_summary: string | null;
  progress: Record<string, unknown> | null;
  usage: Record<string, unknown>;
  scan: Record<string, unknown>;
  created_at?: string;
  finished_at?: string | null;
}
export interface ReviewV3Data {
  version: PolicyVersionSummary & {
    effective_from: string | null;
    deactivation_reason: string | null;
    source_type: string | null;
  };
  strategy: 'FULL_DOCUMENT_V3';
  run: V3Run | null;
  rules: V3Rule[];
  issues: V3Issue[];
  sections: {
    id: number;
    section_id: string;
    heading: string | null;
    start_line: number;
    end_line: number;
    text: string;
  }[];
  readiness: V3Readiness;
  attestation: { exists: boolean; stale: boolean; actor: string | null; created_at: string | null };
  events: V3Event[];
}
export interface BulkApproveV3Result {
  approved: { rule?: V3Rule; event?: V3Event }[];
  rejected: { rule_id: string; code: string; message: string; detail?: Record<string, unknown> }[];
}
export interface ManualRuleV3Body {
  section_id: string;
  anchor_hint: string;
  requirement: string;
  obligation: string;
  subject: string;
  evaluation_type: string;
  evidence_sources: string[];
  criteria: Record<string, unknown>;
  severity: string;
  mandatory: boolean;
  weight?: number;
  validator_name?: string | null;
  validator_params?: Record<string, unknown>;
  applicability?: Record<string, unknown>;
  ambiguities?: string[];
  depends_on?: string[];
}

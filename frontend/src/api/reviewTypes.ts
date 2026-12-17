import type { PolicyVersionSummary } from './types';

export type ReviewStatus = 'PROPOSED' | 'APPROVED' | 'EDITED' | 'REJECTED';
export const severities = ['LOW', 'MEDIUM', 'HIGH', 'CRITICAL'] as const;
export const obligations = ['MUST', 'MUST_NOT', 'SHOULD', 'MAY'] as const;
export const subjects = ['TICKET_STATE', 'JOURNAL_ENTRY', 'STATUS_TRANSITION'] as const;
export const evaluationTypes = ['DETERMINISTIC', 'SEMANTIC', 'HYBRID'] as const;
export const notRequirementReasons = ['INTRODUCTION', 'EXAMPLE', 'DEFINITION', 'NOT_AUDITABLE', 'OTHER'] as const;

export type BasisRole = 'PRIMARY' | 'INHERITED' | 'SUPPORT';
/** Where a rule's obligation is written: its own unit (PRIMARY), what it inherits (heading, list intro, ...), or support. Source text is data. */
export interface BasisEntry {
  role: BasisRole;
  unit: string;
  relation: string | null;
  distance: number | null;
  cited: boolean | null;
  section_id: string | null;
  line_start: number | null;
  line_end: number | null;
  text: string | null;
  text_truncated: boolean;
  anchor: string | null;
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
  applicability: {
    conditions?: { field?: string; op?: string; values?: string[]; description?: string }[];
    unmapped_scope?: string[];
  };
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

export interface FlagRow {
  flag_type: string;
  label: string;
  blocks_activation: boolean;
  raised_at: string;
}
export interface NotRequirementRow {
  id: number;
  section_id: string;
  reason: string;
  quote: string;
  line_start: number;
  review_status: ReviewStatus;
}
export interface UnresolvedRow {
  id: number;
  origin: string;
  kind: string;
  description: string;
  section_id: string | null;
  quote: string | null;
  resolved_at: string | null;
  resolution_note: string | null;
}
export interface UncoveredRow {
  section_id: string;
  line: number;
  kind: string;
  text: string;
}
export interface RunInfo {
  id: number;
  status: 'QUEUED' | 'RUNNING' | 'SUCCEEDED' | 'FAILED' | 'CANCELLED';
  stage: string | null;
  extractor: string;
  model_id: string | null;
  error_summary: string | null;
  created_at: string;
  finished_at: string | null;
  counts: { sections: number; rules: number; not_requirements: number; unresolved: number } | null;
  llm_totals: { calls: number; input_tokens: number; output_tokens: number } | null;
  progress: {
    role: string;
    model: string;
    attempt: number;
    batch: number[] | string | null;
    calls: number;
    input_tokens: number;
    output_tokens: number;
    last_problems?: string[];
    v2_stage?: string;
    v3_stage?: string;
  } | null;
  normalization: { code: string; rule: string; message: string }[];
}
export interface ReviewData {
  version: PolicyVersionSummary & {
    effective_from: string | null;
    deactivation_reason: string | null;
    source_type: string | null;
  };
  run: RunInfo | null;
  flags: FlagRow[];
  blocking: string[];
  rules: RuleRow[];
  not_requirements: NotRequirementRow[];
  unresolved: UnresolvedRow[];
  sections: { section_id: string; heading: string | null; start_line: number }[];
  uncovered: UncoveredRow[];
}
export interface ValidatorInfo {
  name: string;
  description: string;
  subjects: string[];
}
export interface PolicyCatalog {
  validators: ValidatorInfo[];
  condition_fields: Record<string, string>;
  evidence_sources: Record<string, string>;
}

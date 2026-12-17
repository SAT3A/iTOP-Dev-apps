import { request, send } from './client';
import type { CompileRunSummary, PolicySource, PolicySummary, PolicyVersionSummary, TicketStatus } from './types';
import type { PolicyCatalog, ReviewData, ReviewStatus } from './reviewTypes';
import type {
  BulkApproveV3Result,
  CompilerStrategy,
  ManualRuleV3Body,
  ReviewV3Data,
  V3Event,
  V3Readiness,
  V3Run,
} from './v3Types';

interface PolicyVersion {
  version: { version_no: number };
  sections: { ticket_status: TicketStatus; section_ref: string; title: string; guidance: string }[];
  rules: { rule_code: string; ticket_status: TicketStatus; section_ref: string; pass_criteria: string }[];
}

export const getPolicies = (signal: AbortSignal) => request<PolicySummary[]>('/policies', { signal });

export const getPolicy = (versionId: number, status: string | undefined, signal: AbortSignal) =>
  request<PolicyVersion>(`/policy-versions/${versionId}${status ? `?status=${encodeURIComponent(status)}` : ''}`, {
    signal,
  });

export const getPolicyVersions = (policyId: number, signal?: AbortSignal) =>
  request<PolicyVersionSummary[]>(`/policies/${policyId}/versions`, { signal });

export const getPolicySource = (versionId: number, signal?: AbortSignal) =>
  request<PolicySource>(`/policy-versions/${versionId}/source`, { signal });

// ---------------------------------------------------------------- policy compiler (legacy review)

export const getReview = (versionId: number, signal?: AbortSignal) =>
  request<ReviewData>(`/policy-versions/${versionId}/review`, { signal });
export const getCatalog = () => request<PolicyCatalog>('/policy-catalog');
export const cancelRun = (runId: number) => send<unknown>('POST', `/compile-runs/${runId}/cancel`);
export const patchRule = (ruleId: number, body: Record<string, unknown>) =>
  send<unknown>('PATCH', `/policy-rules/${ruleId}`, body);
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

export const getCompileRuns = (versionId: number, signal?: AbortSignal) =>
  request<CompileRunSummary[]>(`/policy-versions/${versionId}/compile-runs`, { signal });
export const compileVersion = (id: number, strategy?: CompilerStrategy) =>
  send<V3Run & { id: number }>('POST', `/policy-versions/${id}/compile`, strategy ? { strategy } : undefined);
export const recompileVersion = (id: number) =>
  send<V3Run & { new_version_id?: number }>('POST', `/policy-versions/${id}/recompile`);
export const getReviewV3 = (versionId: number, signal?: AbortSignal) =>
  request<ReviewV3Data>(`/policy-versions/${versionId}/v3/review`, { signal });
export const approveRuleV3 = (
  versionId: number,
  ruleId: string,
  body: {
    severity: string;
    mandatory: boolean;
    weight?: number;
    note?: string;
  },
) => send<unknown>('POST', `/policy-versions/${versionId}/v3/rules/${encodeURIComponent(ruleId)}/approve`, body);
export const rejectRuleV3 = (versionId: number, ruleId: string, note: string) =>
  send<unknown>('POST', `/policy-versions/${versionId}/v3/rules/${encodeURIComponent(ruleId)}/reject`, { note });
export const patchRuleV3 = (versionId: number, ruleId: string, changes: Record<string, unknown>) =>
  send<unknown>('PATCH', `/policy-versions/${versionId}/v3/rules/${encodeURIComponent(ruleId)}`, { changes });
export const bulkApproveV3 = (
  versionId: number,
  items: {
    rule_id: string;
    severity: string;
    mandatory: boolean;
    weight?: number;
    note?: string;
  }[],
  note?: string,
) =>
  send<BulkApproveV3Result>('POST', `/policy-versions/${versionId}/v3/rules/bulk-approve`, {
    items,
    ...(note ? { note } : {}),
  });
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

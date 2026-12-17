export type Tab = 'summary' | 'rules' | 'issues' | 'source' | 'history';
export const resolutionKinds = [
  'RULE_EDITED',
  'RULE_REJECTED',
  'SOURCE_CORRECTED',
  'RULE_ADDED',
  'ACCEPTED_AS_IS_WITH_REASON',
] as const;
export const ruleStatuses = ['PROPOSED', 'APPROVED', 'EDITED', 'REJECTED'] as const;
export const stages: Record<string, string> = {
  SPLIT: 'Memecah dokumen',
  MAP: 'Membuat peta dokumen',
  EXTRACT: 'Mengusulkan rule',
  VALIDATE: 'Memvalidasi sumber dan kriteria',
  OMISSION_CHECK: 'Memeriksa kelengkapan',
};
export const statusLabels: Record<string, string> = {
  PROPOSED: 'Usulan',
  APPROVED: 'Disetujui',
  EDITED: 'Diedit',
  REJECTED: 'Ditolak',
};
export const elapsed = (since?: string | null) =>
  since ? Math.max(0, Math.floor((Date.now() - new Date(since).getTime()) / 1000)) : null;
export const durationLabel = (seconds: number | null) =>
  seconds === null ? 'Belum tersedia' : `${Math.floor(seconds / 60)} m ${seconds % 60} dtk`;
export const text = (value: unknown) =>
  typeof value === 'string' ? value : value == null ? '' : JSON.stringify(value, null, 2);
export const num = (value: unknown) => (typeof value === 'number' ? value : 0);

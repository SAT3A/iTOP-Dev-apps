import type { ReviewStatus } from '../../../api';

export const statusText: Record<ReviewStatus, string> = {
  PROPOSED: 'Usulan',
  APPROVED: 'Disetujui',
  EDITED: 'Diedit',
  REJECTED: 'Ditolak',
};

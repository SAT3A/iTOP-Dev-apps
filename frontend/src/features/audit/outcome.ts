import type { Outcome } from '../../api';

export const outcomeLabel: Record<Outcome, string> = {
  finding: 'Tidak sesuai',
  pass: 'Sesuai',
};

export const filters: ('all' | Outcome)[] = ['finding', 'pass', 'all'];

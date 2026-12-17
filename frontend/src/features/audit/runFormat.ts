import { statusLabel, ticketStatuses } from '../../api';
import type { Run } from '../../api';

const clock = new Intl.DateTimeFormat('id-ID', {
  dateStyle: 'medium',
  timeStyle: 'short',
  timeZone: 'Asia/Jakarta',
});

export function formatRunTime(value: string) {
  return `${clock.format(new Date(value))} WIB`;
}

export function formatScope(run: Run) {
  const statuses = run.scope.statuses ?? (run.scope.ticket_status ? [run.scope.ticket_status] : undefined);
  const labels =
    ticketStatuses
      .filter((status) => statuses?.includes(status))
      .map(statusLabel)
      .join(', ') || 'Semua status';
  return run.scope.ticket_ref ? `${run.scope.ticket_ref} · ${labels}` : labels;
}

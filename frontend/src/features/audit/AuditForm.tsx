import type { Dispatch, FormEvent, SetStateAction } from 'react';
import { statusLabel, ticketStatuses } from '../../api';
import type { TicketStatus } from '../../api';

export function AuditForm({
  statuses,
  setStatuses,
  ticketRef,
  setTicketRef,
  running,
  loadingRuns,
  onSubmit,
}: {
  statuses: TicketStatus[];
  setStatuses: Dispatch<SetStateAction<TicketStatus[]>>;
  ticketRef: string;
  setTicketRef: Dispatch<SetStateAction<string>>;
  running: boolean;
  loadingRuns: boolean;
  onSubmit: (event: FormEvent<HTMLFormElement>) => void;
}) {
  return (
    <form className="audit-form" onSubmit={onSubmit}>
      <fieldset disabled={running}>
        <legend>Status tiket</legend>
        <div className="status-options">
          {ticketStatuses.map((status) => (
            <label key={status}>
              <input
                type="checkbox"
                checked={statuses.includes(status)}
                onChange={(event) => {
                  const checked = event.target.checked;
                  setStatuses((current) =>
                    checked ? [...current, status] : current.filter((item) => item !== status),
                  );
                }}
              />
              {statusLabel(status)}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="audit-form-footer">
        <div>
          <label htmlFor="ticket-ref">
            Nomor tiket <span>(opsional)</span>
          </label>
          <input
            id="ticket-ref"
            placeholder="Contoh: R-038100"
            pattern="[A-Za-z]{1,12}-[0-9]{1,20}"
            value={ticketRef}
            onChange={(event) => setTicketRef(event.target.value)}
            disabled={running}
          />
        </div>
        <button type="submit" className="primary" disabled={running || loadingRuns || !statuses.length}>
          {running ? 'Menjalankan…' : 'Run AI Audit'}
        </button>
      </div>
      <p className="mode-note">
        {statuses.length ? 'Mode demo: pemeriksaan berbasis rule.' : 'Pilih minimal satu status.'}
      </p>
    </form>
  );
}

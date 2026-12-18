import { useEffect, useState } from 'react';
import { getPolicies, getPolicy, getRunHistory, historyPageSize, statusLabel, ticketStatuses } from './api';
import type { PolicySummary, Run } from './api';

export const workspaceViews = [
  { id: 'overview', label: 'Overview', symbol: '◫' },
  { id: 'findings', label: 'Audit Findings', symbol: '≡' },
  { id: 'policies', label: 'Policy Management', symbol: '¶' },
  { id: 'attachments', label: 'Tiket & lampiran', symbol: '\u21B3' },
  { id: 'history', label: 'Audit History', symbol: '◷' },
] as const;

export type View = typeof workspaceViews[number]['id'];

export function readView(): View {
  return workspaceViews.find((view) => view.id === window.location.hash.slice(1))?.id ?? 'overview';
}

export function Sidebar({ view }: { view: View }) {
  const [open, setOpen] = useState(() => !window.matchMedia('(max-width: 820px)').matches);
  return <aside className={`sidebar ${open ? 'expanded' : 'collapsed'}`} aria-label="Workspace">
    <div className="sidebar-head">
      <a className="wordmark" href="#overview">
        <strong>OPS AUDIT</strong>
        <span>iTop Intelligence</span>
      </a>
      <button type="button" className="sidebar-toggle" aria-expanded={open}
        aria-controls="workspace-nav" aria-label={open ? 'Tutup sidebar' : 'Buka sidebar'}
        onClick={() => setOpen(!open)}>
        <span aria-hidden="true">{open ? '«' : '☰'}</span>
      </button>
    </div>
    <nav id="workspace-nav" aria-label="Menu Workspace">
      <h2>Workspace</h2>
      {workspaceViews.map((item) => <a key={item.id} href={`#${item.id}`}
        aria-current={view === item.id ? 'page' : undefined} aria-label={item.label} title={item.label}
        onClick={() => {
          if (window.matchMedia('(max-width: 820px)').matches) setOpen(false);
        }}>
        <span aria-hidden="true">{item.symbol}</span><span className="nav-label">{item.label}</span>
      </a>)}
    </nav>
  </aside>;
}

const clock = new Intl.DateTimeFormat('id-ID', {
  dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Jakarta',
});

export function formatRunTime(value: string) {
  return `${clock.format(new Date(value))} WIB`;
}

export function formatScope(run: Run) {
  const statuses = run.scope.statuses ?? (run.scope.ticket_status ? [run.scope.ticket_status] : undefined);
  const labels = ticketStatuses.filter((status) => statuses?.includes(status)).map(statusLabel).join(', ') || 'Semua status';
  return run.scope.ticket_ref ? `${run.scope.ticket_ref} · ${labels}` : labels;
}

export function AuditHistory({ onOpenRun }: { onOpenRun: (run: Run) => void }) {
  const [offset, setOffset] = useState(0);
  const [runs, setRuns] = useState<Run[]>();
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    getRunHistory(offset, controller.signal).then((page) => {
      if (!controller.signal.aborted) setRuns(page);
    }).catch(() => {
      if (!controller.signal.aborted) setError('Riwayat audit tidak bisa dimuat.');
    });
    return () => controller.abort();
  }, [offset, revision]);

  function changePage(nextOffset: number) {
    setRuns(undefined);
    setError('');
    setOffset(nextOffset);
  }

  const statusLabels = { running: 'Berjalan', completed: 'Selesai', failed: 'Gagal' };
  return <section aria-labelledby="history-title">
    <header className="view-heading">
      <h1 id="history-title">Audit History</h1>
      <button type="button" className="quiet-button" onClick={() => {
        setRuns(undefined);
        setError('');
        setRevision((value) => value + 1);
      }}>Muat ulang</button>
    </header>
    {error ? <p role="alert" className="notice error">{error}</p>
      : !runs ? <p role="status" className="empty">Memuat riwayat…</p>
      : runs.length === 0 ? <p className="empty">Belum ada audit yang dijalankan.</p>
      : <div className="history-scroll" tabIndex={0} aria-label="Tabel riwayat audit">
        <table className="history-table">
          <thead><tr><th>Run</th><th>Mulai</th><th>Selesai</th><th>Filter</th><th>Dipindai / diperiksa</th><th>Status</th></tr></thead>
          <tbody>{runs.slice(0, historyPageSize).map((run) => <tr key={run.id}>
            <td><strong>#{run.id}</strong></td>
            <td>{formatRunTime(run.started_at)}</td>
            <td>{run.finished_at ? formatRunTime(run.finished_at) : '–'}</td>
            <td>{formatScope(run)}</td>
            <td>{run.tickets_scanned.toLocaleString('id-ID')} / {run.tickets_checked.toLocaleString('id-ID')}</td>
            <td>{run.results_reset_at ? 'Hasil direset' : statusLabels[run.status]}
              {run.error_summary && <small className="history-note">{run.error_summary}</small>}
              {run.status === 'completed' && !run.results_reset_at &&
                <button type="button" className="text-button" onClick={() => onOpenRun(run)}>Lihat hasil</button>}
            </td>
          </tr>)}</tbody>
        </table>
      </div>}
    <div className="history-pagination">
      <button className="quiet-button" disabled={offset === 0 || !runs} onClick={() => changePage(offset - historyPageSize)}>Sebelumnya</button>
      <button className="quiet-button" disabled={!runs || runs.length <= historyPageSize} onClick={() => changePage(offset + historyPageSize)}>Berikutnya</button>
    </div>
  </section>;
}

function ActivePolicy({ versionId }: { versionId: number }) {
  const [policy, setPolicy] = useState<Awaited<ReturnType<typeof getPolicy>>>();
  const [error, setError] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    getPolicy(versionId, undefined, controller.signal).then((version) => {
      if (!controller.signal.aborted) setPolicy(version);
    }).catch(() => {
      if (!controller.signal.aborted) setError(true);
    });
    return () => controller.abort();
  }, [versionId]);

  if (error) return <p role="alert">Versi SOP tidak bisa dimuat.</p>;
  if (!policy) return <p role="status">Memuat versi SOP…</p>;
  return <div className="policy-detail">
    <p>Versi {policy.version.version_no} · {policy.rules.length} rule aktif</p>
    {policy.sections.map((section) => <details key={section.ticket_status}>
      <summary>{section.title}</summary>
      {policy.rules.filter((rule) => rule.ticket_status === section.ticket_status).map((rule) =>
        <p key={rule.rule_code}><strong>{rule.rule_code}</strong> · {rule.pass_criteria}</p>,
      )}
      <pre>{section.guidance}</pre>
    </details>)}
  </div>;
}

export function PolicyManagement() {
  const [policies, setPolicies] = useState<PolicySummary[]>();
  const [error, setError] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    getPolicies(controller.signal).then((items) => {
      if (!controller.signal.aborted) setPolicies(items);
    }).catch(() => {
      if (!controller.signal.aborted) setError(true);
    });
    return () => controller.abort();
  }, []);

  return <section aria-labelledby="policy-title">
    <header className="view-heading"><h1 id="policy-title">Policy Management</h1></header>
    {error ? <p role="alert" className="notice error">Daftar SOP tidak bisa dimuat.</p>
      : !policies ? <p role="status" className="empty">Memuat SOP…</p>
      : policies.length === 0 ? <p className="empty">Belum ada SOP.</p>
      : policies.map((policy) => <article key={policy.id} className="policy-record">
        <h2>{policy.title}</h2>
        {policy.archived_at ? <p>Diarsipkan</p>
          : policy.active_version_id ? <ActivePolicy key={policy.active_version_id} versionId={policy.active_version_id} />
          : <p>Belum ada versi terbit.</p>}
      </article>)}
  </section>;
}

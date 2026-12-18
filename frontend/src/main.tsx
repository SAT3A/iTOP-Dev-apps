import { Attachments } from './Attachments';
import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { createRoot } from 'react-dom/client';
import { getPolicy, getResults, getRun, getRuns, startAudit, statusLabel, ticketStatuses } from './api';
import type { Outcome, Result, Run, TicketStatus } from './api';
import { DemoReset } from './DemoReset';
import { AuditHistory, formatRunTime, formatScope, PolicyManagement, readView, Sidebar } from './Workspace';
import './styles.css';

const outcomeLabel: Record<Outcome, string> = {
  finding: 'Tidak sesuai',
  pass: 'Sesuai',
};

const filters: ('all' | Outcome)[] = ['finding', 'pass', 'all'];
function resultReason(result: Result) {
  if (result.outcome === 'pass' && result.evidence.followup_date_as_written) {
    return `Alasan tiket mencantumkan follow-up pada ${result.evidence.followup_date_as_written}.`;
  }
  if (result.outcome === 'pass' && result.evidence.followup_time_as_written) {
    return `Alasan tiket mencantumkan follow-up pukul ${result.evidence.followup_time_as_written}.`;
  }
  return result.reason;
}

function TicketDetail({ result }: { result: Result }) {
  const [policy, setPolicy] = useState<Awaited<ReturnType<typeof getPolicy>>>();
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    getPolicy(result.policy_version_id, result.ticket_status, controller.signal)
      .then(setPolicy)
      .catch(() => {
        if (!controller.signal.aborted) setError('Bagian SOP tidak bisa dimuat.');
      });
    return () => controller.abort();
  }, [result.policy_version_id, result.ticket_status]);

  return <>
    <div className="detail-heading">
      <span className="ticket-ref">{result.ticket_ref}</span>
      <span className={`badge ${result.outcome}`}>{outcomeLabel[result.outcome]}</span>
    </div>
    <h3>{result.ticket_title}</h3>
    <p className="reason">{resultReason(result)}</p>
    <dl className="detail-meta">
      <div><dt>Rule</dt><dd>{result.rule_code}</dd></div>
      <div><dt>Severity rule</dt><dd>{result.severity}</dd></div>
      <div><dt>Bagian SOP</dt><dd>{result.policy_section_title}{policy && ` · v${policy.version.version_no}`}</dd></div>
      <div><dt>Policy</dt><dd>{result.policy_title}</dd></div>
    </dl>
    {result.outcome === 'finding' && <p className="evidence-note">Kriteria rule: {result.pass_criteria}</p>}
    {result.outcome === 'finding' && result.evidence.journal_available === false &&
      <p className="muted evidence-note">Cakupan bukti: alasan tiket dari MCP. Journal tidak tersedia.</p>}
    {error && <p role="status" className="muted">{error}</p>}
    {policy?.sections[0] && <details>
      <summary>Baca pasal SOP</summary>
      <pre>{policy.sections[0].guidance}</pre>
    </details>}
  </>;
}

function App() {
  const [view, setView] = useState(readView);
  const [runs, setRuns] = useState<Run[]>([]);
  const [runId, setRunId] = useState<number>();
  const [report, setReport] = useState<{ runId: number; results: Result[] }>();
  const [filter, setFilter] = useState<'all' | Outcome>('finding');
  const [query, setQuery] = useState('');
  const [ticketRef, setTicketRef] = useState('');
  const [statuses, setStatuses] = useState<TicketStatus[]>(['pending']);
  const [selectedId, setSelectedId] = useState<number>();
  const [loadingRuns, setLoadingRuns] = useState(true);
  const [running, setRunning] = useState(false);
  const [scanCount, setScanCount] = useState(0);
  const [resetNotice, setResetNotice] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [submitError, setSubmitError] = useState('');
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    const update = () => setView(readView());
    window.addEventListener('hashchange', update);
    return () => window.removeEventListener('hashchange', update);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    getRuns(controller.signal).then((history) => {
      if (controller.signal.aborted) return;
      setRuns(history);
      setRunId(history[0]?.id);
      setLoadingRuns(false);
    }).catch(() => {
      if (controller.signal.aborted) return;
      setLoadError('Riwayat audit tidak bisa dimuat. Cek koneksi ke FastAPI.');
      setLoadingRuns(false);
    });
    return () => controller.abort();
  }, [retry]);

  useEffect(() => {
    if (runId === undefined) return;
    const controller = new AbortController();
    getResults(runId, controller.signal).then((results) => {
      if (!controller.signal.aborted) setReport({ runId, results });
    }).catch(() => {
      if (!controller.signal.aborted) setLoadError('Hasil audit tidak bisa dimuat.');
    });
    return () => controller.abort();
  }, [runId]);

  function selectRun(id: number) {
    setFilter('finding');
    setQuery('');
    setSelectedId(undefined);
    setLoadError('');
    setRunId(id);
  }

  async function submitAudit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!statuses.length || running) return;
    setSubmitError('');
    setResetNotice(false);
    setScanCount(0);
    setRunning(true);
    try {
      let run = await startAudit(ticketRef.trim().toUpperCase(), ticketStatuses.filter((status) => statuses.includes(status)));
      while (run.status === 'running') {
        await new Promise((resolve) => window.setTimeout(resolve, 1500));
        run = await getRun(run.id);
        setScanCount(run.tickets_scanned);
      }
      if (run.status === 'failed') throw new Error(run.error_summary ?? 'Audit gagal dijalankan.');
      setRuns((history) => [run, ...history.filter((item) => item.id !== run.id)]);
      selectRun(run.id);
    } catch (error) {
      setSubmitError(error instanceof Error ? error.message : 'Audit gagal dijalankan.');
    } finally {
      setRunning(false);
    }
  }

  function openHistoryResult(run: Run) {
    setRuns((history) => history.some((item) => item.id === run.id) ? history : [...history, run]);
    selectRun(run.id);
    window.location.hash = 'findings';
  }

  function clearResults() {
    setRuns([]);
    setRunId(undefined);
    setReport(undefined);
    setFilter('finding');
    setQuery('');
    setSelectedId(undefined);
    setLoadError('');
    setSubmitError('');
    setResetNotice(true);
  }

  const run = runs.find((item) => item.id === runId);
  const results = report && report.runId === runId ? report.results : null;
  const count = { pass: 0, finding: 0 };
  const policiesWithFindings = new Map<string, { result: Result; total: number }>();
  for (const result of results ?? []) {
    count[result.outcome]++;
    if (result.outcome === 'finding') {
      const key = `${result.policy_version_id}:${result.rule_code}`;
      const policy = policiesWithFindings.get(key);
      policiesWithFindings.set(key, { result, total: (policy?.total ?? 0) + 1 });
    }
  }
  const decidedTickets = new Set(results?.map((result) => result.ticket_ref)).size;
  const legacyTickets = results && run ? Math.max(0, run.tickets_checked - decidedTickets) : 0;
  const search = query.trim().toLowerCase();
  const visible = (results ?? []).filter((result) =>
    (filter === 'all' || result.outcome === filter)
    && `${result.ticket_ref} ${result.ticket_title}`.toLowerCase().includes(search),
  );
  const selected = visible.find((result) => result.id === selectedId) ?? visible[0];
  const stats: { label: string; amount: number | undefined; tone: string }[] = [
    { label: 'Dipindai', amount: run?.tickets_scanned ?? 0, tone: 'total' },
    { label: 'Diperiksa', amount: run?.tickets_checked ?? 0, tone: 'checked' },
    { label: 'Belum ada rule', amount: run ? run.tickets_scanned - run.tickets_checked : 0, tone: 'uncovered' },
    { label: 'Tidak sesuai', amount: results || !run ? count.finding : undefined, tone: 'finding' },
    { label: 'Sesuai', amount: results || !run ? count.pass : undefined, tone: 'pass' },
  ];

  return <div className="app-layout">
    <Sidebar view={view} />
    <main>
      {view === 'attachments' ? <Attachments />
      : view === 'history' ? <AuditHistory onOpenRun={openHistoryResult} />
      : view === 'policies' ? <PolicyManagement />
      : <>
      {view === 'overview' ? <section className="overview" aria-labelledby="page-title">
        <div className="intro">
          <span className="environment">iTop DEV</span>
          <h1 id="page-title">IT Operation Audit</h1>
          <p>AI-powered compliance monitoring across iTop tickets, changes and CMDB</p>
        </div>
        <form className="audit-form" onSubmit={submitAudit}>
          <fieldset disabled={running}>
            <legend>Status tiket</legend>
            <div className="status-options">
              {ticketStatuses.map((status) => <label key={status}>
                <input type="checkbox" checked={statuses.includes(status)} onChange={(event) => {
                  const checked = event.target.checked;
                  setStatuses((current) => checked ? [...current, status] : current.filter((item) => item !== status));
                }} />
                {statusLabel(status)}
              </label>)}
            </div>
          </fieldset>
          <div className="audit-form-footer">
            <div>
              <label htmlFor="ticket-ref">Nomor tiket <span>(opsional)</span></label>
              <input id="ticket-ref" placeholder="Contoh: R-038100" pattern="[A-Za-z]{1,12}-[0-9]{1,20}"
                value={ticketRef} onChange={(event) => setTicketRef(event.target.value)} disabled={running} />
            </div>
            <button type="submit" className="primary" disabled={running || loadingRuns || !statuses.length}>
              {running ? 'Menjalankan…' : 'Run AI Audit'}
            </button>
          </div>
          <p className="mode-note">{statuses.length ? 'Mode demo: pemeriksaan berbasis rule.' : 'Pilih minimal satu status.'}</p>
        </form>
      </section> : <header className="view-heading"><h1>Audit Findings</h1></header>}
      {running && <p role="status" className="notice">Sedang memindai tiket iTop DEV. {scanCount.toLocaleString('id-ID')} tiket terbaca.</p>}
      {resetNotice && <p role="status" className="notice">Hasil audit sudah dikosongkan.</p>}
      {submitError && <p role="alert" className="notice error">{submitError}</p>}
      {loadError && <p role="alert" className="notice error">{loadError}{' '}
        <button onClick={() => {
          setLoadError('');
          setLoadingRuns(true);
          setRunId(undefined);
          setReport(undefined);
          setRetry((value) => value + 1);
        }}>Coba lagi</button>
      </p>}
      <section className="run-summary" aria-label="Ringkasan audit">
        <div className="run-meta">
          <div><strong>{run ? `Audit #${run.id}` : 'Riwayat audit'}</strong>
            {run?.finished_at && <p>{formatScope(run)} · {formatRunTime(run.finished_at)}</p>}
          </div>
          <div className="run-actions">
            {runs.length > 0 && <select aria-label="Pilih audit" value={runId ?? ''} onChange={(event) => selectRun(Number(event.target.value))}>
              {runs.map((item) => <option key={item.id} value={item.id}>#{item.id} · {item.scope.ticket_ref ?? 'Batch'}</option>)}
            </select>}
            <DemoReset disabled={running || loadingRuns} onReset={clearResults} />
          </div>
        </div>
        {view === 'overview' && <dl className="stats">
          {stats.map((stat) => <div key={stat.label} className={stat.tone}>
            <dt>{stat.label}</dt><dd>{stat.amount?.toLocaleString('id-ID') ?? '–'}</dd>
          </div>)}
        </dl>}
      </section>
      {legacyTickets > 0 && <p className="notice">{legacyTickets.toLocaleString('id-ID')} tiket dari audit lama belum punya keputusan. Jalankan audit baru untuk memperbarui hasil.</p>}
      {view === 'overview' ? <section className="policy-summary" aria-labelledby="policy-summary-title">
        <header className="panel-heading">
          <h2 id="policy-summary-title">Temuan per policy</h2>
          {run && <a className="findings-link" href="#findings" onClick={() => setFilter('finding')}>Buka Audit Findings</a>}
        </header>
        {policiesWithFindings.size > 0 ? <table className="policy-summary-table">
          <thead><tr><th scope="col">Policy</th><th scope="col">Rule</th><th scope="col">Temuan</th></tr></thead>
          <tbody>{Array.from(policiesWithFindings, ([key, { result, total }]) => <tr key={key}>
            <td><strong>{result.policy_section_title}</strong><small>{result.policy_title}</small></td>
            <td>{result.rule_code}</td>
            <td>{total.toLocaleString('id-ID')}</td>
          </tr>)}</tbody>
        </table> : <p className="empty">
          {loadingRuns || (run && !results) ? 'Memuat ringkasan…'
            : run ? 'Belum ada temuan yang tercatat untuk audit ini.' : 'Jalankan audit untuk melihat ringkasan temuan.'}
        </p>}
      </section> : <div className="workspace">
        <section className="results-panel" aria-labelledby="results-title" aria-busy={loadingRuns || (runId !== undefined && !results && !loadError)}>
          <div className="panel-heading">
            <h2 id="results-title">Hasil audit</h2>
            <input type="search" aria-label="Cari tiket" placeholder="Cari nomor atau judul"
              value={query} onChange={(event) => setQuery(event.target.value)} />
          </div>
          <div className="filters" role="group" aria-label="Filter hasil">
            {filters.map((item) => <button key={item} aria-pressed={filter === item} onClick={() => setFilter(item)}>
              {item === 'all' ? 'Semua' : outcomeLabel[item]}
            </button>)}
          </div>
          {visible.length > 0 ? <table>
            <thead><tr><th scope="col">Tiket</th><th scope="col">Hasil</th></tr></thead>
            <tbody>{visible.map((result) => <tr key={result.id} className={selected?.id === result.id ? 'selected' : ''}>
              <td><button className="ticket-button" aria-pressed={selected?.id === result.id} onClick={() => {
                setSelectedId(result.id);
                if (window.matchMedia('(max-width: 820px)').matches) {
                  document.getElementById('ticket-detail')?.focus();
                }
              }}>
                <span className="ticket-ref">{result.ticket_ref}</span><span>{result.ticket_title}</span>
                {result.outcome === 'finding' && <small className="result-policy">{result.policy_section_title} · {result.rule_code}</small>}
              </button></td>
              <td><span className={`badge ${result.outcome}`}>{outcomeLabel[result.outcome]}</span></td>
            </tr>)}</tbody>
          </table> : <p role="status" className="empty">
            {loadError ? 'Hasil belum tersedia.' : loadingRuns || (run && !results) ? 'Memuat hasil…'
              : results && run?.tickets_scanned && !run.tickets_checked ? 'Belum ada rule aktif yang berlaku untuk tiket di audit ini.'
              : results ? 'Tidak ada hasil yang cocok.' : 'Jalankan audit untuk melihat hasil pertama.'}
          </p>}
        </section>
        <aside id="ticket-detail" tabIndex={-1} aria-label="Detail hasil" className="detail-panel">
          <h2>Detail tiket</h2>
          {selected ? <TicketDetail key={selected.id} result={selected} /> : <p className="muted">Pilih tiket dari hasil pengecekan.</p>}
        </aside>
      </div>}
      </>}
    </main>
  </div>;
}

createRoot(document.getElementById('root')!).render(<App />);

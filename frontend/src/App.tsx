import { Attachments } from './Attachments';
import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { getResults, getRun, getRuns, startAudit, ticketStatuses } from './api';
import type { Outcome, Result, Run, TicketStatus } from './api';
import { AuditForm } from './features/audit/AuditForm';
import { AuditHistory } from './features/audit/AuditHistory';
import { PolicyFindingsSummary } from './features/audit/PolicyFindingsSummary';
import { ResultsWorkspace } from './features/audit/ResultsWorkspace';
import { formatRunTime, formatScope } from './features/audit/runFormat';
import { DemoReset } from './features/demo/DemoReset';
import { PolicyManagement } from './features/policy/PolicyManagement';
import { readView } from './lib/views';
import { Sidebar } from './Workspace';

export function App() {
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
    getRuns(controller.signal)
      .then((history) => {
        if (controller.signal.aborted) return;
        setRuns(history);
        setRunId(history[0]?.id);
        setLoadingRuns(false);
      })
      .catch(() => {
        if (controller.signal.aborted) return;
        setLoadError('Riwayat audit tidak bisa dimuat. Cek koneksi ke FastAPI.');
        setLoadingRuns(false);
      });
    return () => controller.abort();
  }, [retry]);

  useEffect(() => {
    if (runId === undefined) return;
    const controller = new AbortController();
    getResults(runId, controller.signal)
      .then((results) => {
        if (!controller.signal.aborted) setReport({ runId, results });
      })
      .catch(() => {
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
      let run = await startAudit(
        ticketRef.trim().toUpperCase(),
        ticketStatuses.filter((status) => statuses.includes(status)),
      );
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
    setRuns((history) => (history.some((item) => item.id === run.id) ? history : [...history, run]));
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
  const visible = (results ?? []).filter(
    (result) =>
      (filter === 'all' || result.outcome === filter) &&
      `${result.ticket_ref} ${result.ticket_title}`.toLowerCase().includes(search),
  );
  const selected = visible.find((result) => result.id === selectedId) ?? visible[0];
  const stats: { label: string; amount: number | undefined; tone: string }[] = [
    { label: 'Dipindai', amount: run?.tickets_scanned ?? 0, tone: 'total' },
    { label: 'Diperiksa', amount: run?.tickets_checked ?? 0, tone: 'checked' },
    { label: 'Belum ada rule', amount: run ? run.tickets_scanned - run.tickets_checked : 0, tone: 'uncovered' },
    { label: 'Tidak sesuai', amount: results || !run ? count.finding : undefined, tone: 'finding' },
    { label: 'Sesuai', amount: results || !run ? count.pass : undefined, tone: 'pass' },
  ];

  return (
    <div className="app-layout">
      <Sidebar view={view} />
      <main>
        {view === 'attachments' ? (
          <Attachments />
        ) : view === 'history' ? (
          <AuditHistory onOpenRun={openHistoryResult} />
        ) : view === 'policies' ? (
          <PolicyManagement />
        ) : (
          <>
            {view === 'overview' ? (
              <section className="overview" aria-labelledby="page-title">
                <div className="intro">
                  <span className="environment">iTop DEV</span>
                  <h1 id="page-title">IT Operation Audit</h1>
                  <p>AI-powered compliance monitoring across iTop tickets, changes and CMDB</p>
                </div>
                <AuditForm
                  statuses={statuses}
                  setStatuses={setStatuses}
                  ticketRef={ticketRef}
                  setTicketRef={setTicketRef}
                  running={running}
                  loadingRuns={loadingRuns}
                  onSubmit={submitAudit}
                />
              </section>
            ) : (
              <header className="view-heading">
                <h1>Audit Findings</h1>
              </header>
            )}
            {running && (
              <p role="status" className="notice">
                Sedang memindai tiket iTop DEV. {scanCount.toLocaleString('id-ID')} tiket terbaca.
              </p>
            )}
            {resetNotice && (
              <p role="status" className="notice">
                Hasil audit sudah dikosongkan.
              </p>
            )}
            {submitError && (
              <p role="alert" className="notice error">
                {submitError}
              </p>
            )}
            {loadError && (
              <p role="alert" className="notice error">
                {loadError}{' '}
                <button
                  onClick={() => {
                    setLoadError('');
                    setLoadingRuns(true);
                    setRunId(undefined);
                    setReport(undefined);
                    setRetry((value) => value + 1);
                  }}
                >
                  Coba lagi
                </button>
              </p>
            )}
            <section className="run-summary" aria-label="Ringkasan audit">
              <div className="run-meta">
                <div>
                  <strong>{run ? `Audit #${run.id}` : 'Riwayat audit'}</strong>
                  {run?.finished_at && (
                    <p>
                      {formatScope(run)} · {formatRunTime(run.finished_at)}
                    </p>
                  )}
                </div>
                <div className="run-actions">
                  {runs.length > 0 && (
                    <select
                      aria-label="Pilih audit"
                      value={runId ?? ''}
                      onChange={(event) => selectRun(Number(event.target.value))}
                    >
                      {runs.map((item) => (
                        <option key={item.id} value={item.id}>
                          #{item.id} · {item.scope.ticket_ref ?? 'Batch'}
                        </option>
                      ))}
                    </select>
                  )}
                  <DemoReset disabled={running || loadingRuns} onReset={clearResults} />
                </div>
              </div>
              {view === 'overview' && (
                <dl className="stats">
                  {stats.map((stat) => (
                    <div key={stat.label} className={stat.tone}>
                      <dt>{stat.label}</dt>
                      <dd>{stat.amount?.toLocaleString('id-ID') ?? '–'}</dd>
                    </div>
                  ))}
                </dl>
              )}
            </section>
            {legacyTickets > 0 && (
              <p className="notice">
                {legacyTickets.toLocaleString('id-ID')} tiket dari audit lama belum punya keputusan. Jalankan audit baru
                untuk memperbarui hasil.
              </p>
            )}
            {view === 'overview' ? (
              <PolicyFindingsSummary
                policiesWithFindings={policiesWithFindings}
                run={run}
                results={results}
                loadingRuns={loadingRuns}
                onOpenFindings={() => setFilter('finding')}
              />
            ) : (
              <ResultsWorkspace
                visible={visible}
                selected={selected}
                filter={filter}
                setFilter={setFilter}
                query={query}
                setQuery={setQuery}
                setSelectedId={setSelectedId}
                loadingRuns={loadingRuns}
                runId={runId}
                results={results}
                loadError={loadError}
                run={run}
              />
            )}
          </>
        )}
      </main>
    </div>
  );
}

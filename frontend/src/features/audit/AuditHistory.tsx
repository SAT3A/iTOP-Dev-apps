import { useEffect, useState } from 'react';
import { getRunHistory, historyPageSize } from '../../api';
import type { Run } from '../../api';
import { formatRunTime, formatScope } from './runFormat';

export function AuditHistory({ onOpenRun }: { onOpenRun: (run: Run) => void }) {
  const [offset, setOffset] = useState(0);
  const [runs, setRuns] = useState<Run[]>();
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    getRunHistory(offset, controller.signal)
      .then((page) => {
        if (!controller.signal.aborted) setRuns(page);
      })
      .catch(() => {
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
  return (
    <section aria-labelledby="history-title">
      <header className="view-heading">
        <h1 id="history-title">Audit History</h1>
        <button
          type="button"
          className="quiet-button"
          onClick={() => {
            setRuns(undefined);
            setError('');
            setRevision((value) => value + 1);
          }}
        >
          Muat ulang
        </button>
      </header>
      {error ? (
        <p role="alert" className="notice error">
          {error}
        </p>
      ) : !runs ? (
        <p role="status" className="empty">
          Memuat riwayat…
        </p>
      ) : runs.length === 0 ? (
        <p className="empty">Belum ada audit yang dijalankan.</p>
      ) : (
        <div className="history-scroll" tabIndex={0} aria-label="Tabel riwayat audit">
          <table className="history-table">
            <thead>
              <tr>
                <th>Run</th>
                <th>Mulai</th>
                <th>Selesai</th>
                <th>Filter</th>
                <th>Dipindai / diperiksa</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {runs.slice(0, historyPageSize).map((run) => (
                <tr key={run.id}>
                  <td>
                    <strong>#{run.id}</strong>
                  </td>
                  <td>{formatRunTime(run.started_at)}</td>
                  <td>{run.finished_at ? formatRunTime(run.finished_at) : '–'}</td>
                  <td>{formatScope(run)}</td>
                  <td>
                    {run.tickets_scanned.toLocaleString('id-ID')} / {run.tickets_checked.toLocaleString('id-ID')}
                  </td>
                  <td>
                    {run.results_reset_at ? 'Hasil direset' : statusLabels[run.status]}
                    {run.error_summary && <small className="history-note">{run.error_summary}</small>}
                    {run.status === 'completed' && !run.results_reset_at && (
                      <button type="button" className="text-button" onClick={() => onOpenRun(run)}>
                        Lihat hasil
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="history-pagination">
        <button
          className="quiet-button"
          disabled={offset === 0 || !runs}
          onClick={() => changePage(offset - historyPageSize)}
        >
          Sebelumnya
        </button>
        <button
          className="quiet-button"
          disabled={!runs || runs.length <= historyPageSize}
          onClick={() => changePage(offset + historyPageSize)}
        >
          Berikutnya
        </button>
      </div>
    </section>
  );
}

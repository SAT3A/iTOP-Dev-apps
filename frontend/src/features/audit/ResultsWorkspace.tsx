import type { Outcome, Result, Run } from '../../api';
import { filters, outcomeLabel } from './outcome';
import { TicketDetail } from './TicketDetail';

export function ResultsWorkspace({
  visible,
  selected,
  filter,
  setFilter,
  query,
  setQuery,
  setSelectedId,
  loadingRuns,
  runId,
  results,
  loadError,
  run,
}: {
  visible: Result[];
  selected?: Result;
  filter: 'all' | Outcome;
  setFilter: (filter: 'all' | Outcome) => void;
  query: string;
  setQuery: (query: string) => void;
  setSelectedId: (id: number) => void;
  loadingRuns: boolean;
  runId?: number;
  results: Result[] | null;
  loadError: string;
  run?: Run;
}) {
  return (
    <div className="workspace">
      <section
        className="results-panel"
        aria-labelledby="results-title"
        aria-busy={loadingRuns || (runId !== undefined && !results && !loadError)}
      >
        <div className="panel-heading">
          <h2 id="results-title">Hasil audit</h2>
          <input
            type="search"
            aria-label="Cari tiket"
            placeholder="Cari nomor atau judul"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </div>
        <div className="filters" role="group" aria-label="Filter hasil">
          {filters.map((item) => (
            <button key={item} aria-pressed={filter === item} onClick={() => setFilter(item)}>
              {item === 'all' ? 'Semua' : outcomeLabel[item]}
            </button>
          ))}
        </div>
        {visible.length > 0 ? (
          <table>
            <thead>
              <tr>
                <th scope="col">Tiket</th>
                <th scope="col">Hasil</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((result) => (
                <tr key={result.id} className={selected?.id === result.id ? 'selected' : ''}>
                  <td>
                    <button
                      className="ticket-button"
                      aria-pressed={selected?.id === result.id}
                      onClick={() => {
                        setSelectedId(result.id);
                        if (window.matchMedia('(max-width: 820px)').matches) {
                          document.getElementById('ticket-detail')?.focus();
                        }
                      }}
                    >
                      <span className="ticket-ref">{result.ticket_ref}</span>
                      <span>{result.ticket_title}</span>
                      {result.outcome === 'finding' && (
                        <small className="result-policy">
                          {result.policy_section_title} · {result.rule_code}
                        </small>
                      )}
                    </button>
                  </td>
                  <td>
                    <span className={`badge ${result.outcome}`}>{outcomeLabel[result.outcome]}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <p role="status" className="empty">
            {loadError
              ? 'Hasil belum tersedia.'
              : loadingRuns || (run && !results)
                ? 'Memuat hasil…'
                : results && run?.tickets_scanned && !run.tickets_checked
                  ? 'Belum ada rule aktif yang berlaku untuk tiket di audit ini.'
                  : results
                    ? 'Tidak ada hasil yang cocok.'
                    : 'Jalankan audit untuk melihat hasil pertama.'}
          </p>
        )}
      </section>
      <aside id="ticket-detail" tabIndex={-1} aria-label="Detail hasil" className="detail-panel">
        <h2>Detail tiket</h2>
        {selected ? (
          <TicketDetail key={selected.id} result={selected} />
        ) : (
          <p className="muted">Pilih tiket dari hasil pengecekan.</p>
        )}
      </aside>
    </div>
  );
}

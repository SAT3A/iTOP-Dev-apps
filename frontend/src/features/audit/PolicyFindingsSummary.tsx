import type { Result, Run } from '../../api';

export function PolicyFindingsSummary({
  policiesWithFindings,
  run,
  results,
  loadingRuns,
  onOpenFindings,
}: {
  policiesWithFindings: Map<string, { result: Result; total: number }>;
  run?: Run;
  results: Result[] | null;
  loadingRuns: boolean;
  onOpenFindings: () => void;
}) {
  return (
    <section className="policy-summary" aria-labelledby="policy-summary-title">
      <header className="panel-heading">
        <h2 id="policy-summary-title">Temuan per policy</h2>
        {run && (
          <a className="findings-link" href="#findings" onClick={onOpenFindings}>
            Buka Audit Findings
          </a>
        )}
      </header>
      {policiesWithFindings.size > 0 ? (
        <table className="policy-summary-table">
          <thead>
            <tr>
              <th scope="col">Policy</th>
              <th scope="col">Rule</th>
              <th scope="col">Temuan</th>
            </tr>
          </thead>
          <tbody>
            {Array.from(policiesWithFindings, ([key, { result, total }]) => (
              <tr key={key}>
                <td>
                  <strong>{result.policy_section_title}</strong>
                  <small>{result.policy_title}</small>
                </td>
                <td>{result.rule_code}</td>
                <td>{total.toLocaleString('id-ID')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <p className="empty">
          {loadingRuns || (run && !results)
            ? 'Memuat ringkasan…'
            : run
              ? 'Belum ada temuan yang tercatat untuk audit ini.'
              : 'Jalankan audit untuk melihat ringkasan temuan.'}
        </p>
      )}
    </section>
  );
}

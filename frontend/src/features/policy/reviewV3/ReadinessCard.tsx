import type { ReviewV3Data } from '../../../api';
import { blockerLabels } from '../labels/v3Labels';
import { ruleStatuses, statusLabels, text } from './shared';
import type { Tab } from './shared';

export function ReadinessCard({ data, onTab }: { data: ReviewV3Data; onTab: (tab: Tab) => void }) {
  const counts = ruleStatuses.map((status) => ({
    status,
    count: data.rules.filter((rule) => rule.review_status === status).length,
  }));
  const blockers = data.readiness.blockers ?? [];
  const openIssues = data.issues.filter((issue) => !issue.resolved_at).length;
  const proposed = data.rules.filter((rule) => rule.review_status === 'PROPOSED').length;
  return (
    <section className="v3-card">
      <h3>Review dan readiness</h3>
      <ul className="v3-counts">
        {counts.map(({ status, count }) => (
          <li key={status}>
            <span>{statusLabels[status]}</span>
            <strong>{count}</strong>
          </li>
        ))}
      </ul>
      <p>
        {openIssues} issue terbuka dari {data.issues.length} total. {proposed} rule PROPOSED.
      </p>
      <h4>Blocker dari readiness server ({blockers.length})</h4>
      {!blockers.length ? (
        <p className="notice">Tidak ada blocker yang dikembalikan readiness.</p>
      ) : (
        <ul className="outline-results">
          {blockers.map((item, index) => {
            const code = typeof item === 'string' ? item : (item.code ?? 'BLOCKER_TIDAK_DIKETAHUI');
            const label = blockerLabels[code] ?? code;
            const target: Tab = code.includes('ISSUE')
              ? 'issues'
              : code.includes('SOURCE') ||
                  code.includes('CRITERIA') ||
                  code.includes('VALIDATOR') ||
                  code.includes('RULE')
                ? 'rules'
                : 'summary';
            return (
              <li key={`${code}-${index}`}>
                <div>
                  <strong>{label}</strong>
                  <small>
                    Kode: {code}
                    {typeof item === 'object' && item.message ? ` · ${text(item.message)}` : ''}
                  </small>
                </div>
                {target !== 'summary' && (
                  <button type="button" className="text-button" onClick={() => onTab(target)}>
                    Ke tab {target === 'issues' ? 'Perlu keputusan' : 'Rules'}
                  </button>
                )}
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}

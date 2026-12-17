import { useEffect, useState } from 'react';
import { getPolicy } from '../../api';
import type { Result } from '../../api';
import { outcomeLabel } from './outcome';

function resultReason(result: Result) {
  if (result.outcome === 'pass' && result.evidence.followup_date_as_written) {
    return `Alasan tiket mencantumkan follow-up pada ${result.evidence.followup_date_as_written}.`;
  }
  if (result.outcome === 'pass' && result.evidence.followup_time_as_written) {
    return `Alasan tiket mencantumkan follow-up pukul ${result.evidence.followup_time_as_written}.`;
  }
  return result.reason;
}

export function TicketDetail({ result }: { result: Result }) {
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

  return (
    <>
      <div className="detail-heading">
        <span className="ticket-ref">{result.ticket_ref}</span>
        <span className={`badge ${result.outcome}`}>{outcomeLabel[result.outcome]}</span>
      </div>
      <h3>{result.ticket_title}</h3>
      <p className="reason">{resultReason(result)}</p>
      <dl className="detail-meta">
        <div>
          <dt>Rule</dt>
          <dd>{result.rule_code}</dd>
        </div>
        <div>
          <dt>Severity rule</dt>
          <dd>{result.severity}</dd>
        </div>
        <div>
          <dt>Bagian SOP</dt>
          <dd>
            {result.policy_section_title}
            {policy && ` · v${policy.version.version_no}`}
          </dd>
        </div>
        <div>
          <dt>Policy</dt>
          <dd>{result.policy_title}</dd>
        </div>
      </dl>
      {result.outcome === 'finding' && <p className="evidence-note">Kriteria rule: {result.pass_criteria}</p>}
      {result.outcome === 'finding' && result.evidence.journal_available === false && (
        <p className="muted evidence-note">Cakupan bukti: alasan tiket dari MCP. Journal tidak tersedia.</p>
      )}
      {error && (
        <p role="status" className="muted">
          {error}
        </p>
      )}
      {policy?.sections[0] && (
        <details>
          <summary>Baca pasal SOP</summary>
          <pre>{policy.sections[0].guidance}</pre>
        </details>
      )}
    </>
  );
}

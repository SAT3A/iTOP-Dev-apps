import { useState } from 'react';
import type { ReviewV3Data, V3Issue } from '../../../api';
import { formatTime } from '../../../lib/format';
import { attentionLabels, issueLabels } from '../labels/v3Labels';
import { IssueResolution } from './IssueResolution';
import { ManualRule } from './ManualRule';
import { Quote } from './Quote';

export function IssuesTab({
  data,
  busy,
  act,
  onSource,
}: {
  data: ReviewV3Data;
  busy: boolean;
  act: (task: () => Promise<unknown>, message: string) => void;
  onSource: (section: string, quote?: string | null) => void;
}) {
  const [showResolved, setShowResolved] = useState(false);
  const [resolving, setResolving] = useState<V3Issue>();
  const [manual, setManual] = useState<V3Issue>();
  const issues = data.issues.filter((item) => (showResolved ? !!item.resolved_at : !item.resolved_at));
  const grouped = issues.reduce<Record<string, V3Issue[]>>((map, item) => {
    (map[item.issue_code || item.kind] ??= []).push(item);
    return map;
  }, {});
  return (
    <div className="v3-issues">
      <div className="rule-toolbar">
        <button
          type="button"
          className="quiet-button"
          aria-pressed={showResolved}
          onClick={() => setShowResolved(!showResolved)}
        >
          {showResolved ? 'Tampilkan issue terbuka' : 'Tampilkan issue selesai'}
        </button>
      </div>
      {Object.entries(grouped).map(([code, items]) => (
        <section className="v3-issue-group" key={code}>
          <h3>
            {issueLabels[code] ?? code} <small>({items.length})</small>
          </h3>
          <p className="badge finding">{attentionLabels[code] ?? 'Perhatian: tingkat belum dipetakan'}</p>
          <ul className="outline-results">
            {items.map((issue) => (
              <li className="stacked" key={issue.id}>
                <div className="item-row">
                  <div>
                    <strong>
                      {issue.kind} · {issue.origin} · issue #{issue.id}
                    </strong>
                    <small>{issue.description}</small>
                    {issue.section_id && (
                      <button
                        type="button"
                        className="text-button"
                        onClick={() => onSource(issue.section_id!, issue.quote)}
                      >
                        Sumber terkait · {issue.section_id}
                        {issue.quote ? ' · buka kutipan' : ''}
                      </button>
                    )}
                    {issue.quote && <Quote value={issue.quote} />}
                    {issue.resolved_at && (
                      <small className="history-note">
                        Selesai oleh {issue.resolved_by ?? 'tidak diketahui'} · {formatTime(issue.resolved_at)} ·{' '}
                        {issue.resolution_note ?? 'Catatan tidak tersedia'}
                      </small>
                    )}
                  </div>
                  {!issue.resolved_at && (
                    <div className="item-actions">
                      <button
                        type="button"
                        className="quiet-button"
                        disabled={busy}
                        onClick={() => setResolving(issue)}
                      >
                        Selesaikan
                      </button>
                      {issue.section_id && (
                        <button type="button" className="quiet-button" disabled={busy} onClick={() => setManual(issue)}>
                          Tambah rule manual dari kutipan
                        </button>
                      )}
                    </div>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </section>
      ))}
      {!issues.length && (
        <p className="empty">{showResolved ? 'Belum ada issue selesai.' : 'Tidak ada issue terbuka.'}</p>
      )}
      {resolving && (
        <IssueResolution
          issue={resolving}
          versionId={data.version.id}
          busy={busy}
          act={act}
          onClose={() => setResolving(undefined)}
        />
      )}
      {manual && (
        <ManualRule
          data={data}
          issue={manual}
          versionId={data.version.id}
          busy={busy}
          act={act}
          onClose={() => setManual(undefined)}
        />
      )}
    </div>
  );
}

import { Fragment, useMemo, useState } from 'react';
import type { ReviewV3Data, V3Rule } from '../../../api';
import { blockerLabels } from '../labels/v3Labels';
import { BulkDialog } from './BulkDialog';
import { RuleDecision } from './RuleDecision';
import { RuleDetail } from './RuleDetail';
import { RuleEditorV3 } from './RuleEditorV3';
import { ruleStatuses, statusLabels } from './shared';

export function RulesTab({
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
  const [statusFilter, setStatusFilter] = useState('ALL');
  const [emptySeverity, setEmptySeverity] = useState(false);
  const [hasIssue, setHasIssue] = useState(false);
  const [needsValidator, setNeedsValidator] = useState(false);
  const [opened, setOpened] = useState<string>();
  const [chosen, setChosen] = useState<string[]>([]);
  const [dialog, setDialog] = useState<{ kind: 'approve' | 'reject' | 'edit'; rule: V3Rule }>();
  const [bulk, setBulk] = useState(false);
  const issueKeys = useMemo(
    () =>
      new Set(data.issues.filter((item) => !item.resolved_at && item.candidate_key).map((item) => item.candidate_key)),
    [data.issues],
  );
  const filtered = data.rules.filter(
    (rule) =>
      (statusFilter === 'ALL' || rule.review_status === statusFilter) &&
      (!emptySeverity || !rule.severity) &&
      (!hasIssue || issueKeys.has(rule.local_key) || issueKeys.has(rule.rule_id)) &&
      (!needsValidator || rule.needs_validator),
  );
  const proposed = filtered.filter((rule) => rule.review_status === 'PROPOSED');
  const toggle = (ruleId: string) =>
    setChosen((current) =>
      current.includes(ruleId) ? current.filter((item) => item !== ruleId) : [...current, ruleId],
    );
  return (
    <div>
      <div className="rule-toolbar">
        <label>
          Status
          <select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}>
            <option value="ALL">Semua</option>
            {ruleStatuses.map((item) => (
              <option key={item} value={item}>
                {statusLabels[item]}
              </option>
            ))}
          </select>
        </label>
        <label className="v3-check">
          <input type="checkbox" checked={emptySeverity} onChange={(event) => setEmptySeverity(event.target.checked)} />
          Severity belum diisi
        </label>
        <label className="v3-check">
          <input type="checkbox" checked={hasIssue} onChange={(event) => setHasIssue(event.target.checked)} />
          Punya issue terbuka
        </label>
        <label className="v3-check">
          <input
            type="checkbox"
            checked={needsValidator}
            onChange={(event) => setNeedsValidator(event.target.checked)}
          />
          Needs validator
        </label>
        <button
          type="button"
          className="quiet-button"
          disabled={!proposed.length}
          onClick={() => setChosen(proposed.map((rule) => rule.rule_id))}
        >
          Pilih PROPOSED yang tampil
        </button>
        <button type="button" className="quiet-button" disabled={!chosen.length} onClick={() => setChosen([])}>
          Kosongkan pilihan
        </button>
        <button type="button" className="quiet-button" disabled={!chosen.length || busy} onClick={() => setBulk(true)}>
          Setujui massal ({chosen.length})
        </button>
      </div>
      {!filtered.length ? (
        <p className="empty">Tidak ada rule yang cocok dengan filter.</p>
      ) : (
        <div className="history-scroll">
          <table className="history-table rules-table v3-rules-table">
            <thead>
              <tr>
                <th>Pilih</th>
                <th>Rule / requirement</th>
                <th>Obligation</th>
                <th>Subject</th>
                <th>Evaluation</th>
                <th>Severity</th>
                <th>Mandatory</th>
                <th>Status</th>
                <th>Issue</th>
                <th>Aksi</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((rule) => {
                const linkedIssues = data.issues.filter(
                  (item) => item.candidate_key && [rule.local_key, rule.rule_id].includes(item.candidate_key),
                );
                const openIssues = linkedIssues.filter((item) => !item.resolved_at).length;
                const blockers = [
                  rule.needs_validator && 'NEEDS_VALIDATOR',
                  !(rule.criteria?.pass_when?.length && rule.criteria?.fail_when?.length) && 'CRITERIA_INCOMPLETE',
                  !rule.source_refs?.length && 'SOURCE_REFS_MISSING',
                ].filter(Boolean) as string[];
                return (
                  <Fragment key={rule.rule_id}>
                    <tr className={rule.review_status === 'REJECTED' ? 'rejected' : undefined}>
                      <td>
                        <input
                          aria-label={`Pilih ${rule.rule_id}`}
                          type="checkbox"
                          disabled={rule.review_status !== 'PROPOSED'}
                          checked={chosen.includes(rule.rule_id)}
                          onChange={() => toggle(rule.rule_id)}
                        />
                      </td>
                      <td>
                        <strong>{rule.rule_id}</strong>
                        <small className="history-note">{rule.requirement}</small>
                        <button
                          type="button"
                          className="text-button"
                          onClick={() => onSource(rule.section_id, rule.source_quote)}
                        >
                          Ke kutipan PRIMARY: {rule.section_id} · baris {rule.line_start}–{rule.line_end}
                        </button>
                        {blockers.length > 0 && (
                          <span
                            className="badge finding"
                            title={blockers.map((item) => blockerLabels[item] ?? item).join(' · ')}
                          >
                            Blocker: {blockers.map((item) => blockerLabels[item] ?? item).join(' · ')}
                          </span>
                        )}
                      </td>
                      <td>{rule.obligation}</td>
                      <td>{rule.subject}</td>
                      <td>
                        {rule.evaluation_type}
                        {rule.needs_validator ? ' · validator diperlukan' : ''}
                      </td>
                      <td>{rule.severity ?? '–'}</td>
                      <td>{rule.mandatory == null ? '–' : rule.mandatory ? 'Ya' : 'Tidak'}</td>
                      <td>
                        <span className={`badge ${rule.review_status === 'PROPOSED' ? 'finding' : ''}`}>
                          {statusLabels[rule.review_status] ?? rule.review_status}
                        </span>
                      </td>
                      <td>
                        {openIssues} terbuka / {linkedIssues.length} total
                      </td>
                      <td>
                        <button
                          type="button"
                          className="text-button"
                          onClick={() => setOpened(opened === rule.rule_id ? undefined : rule.rule_id)}
                        >
                          {opened === rule.rule_id ? 'Tutup' : 'Detail'}
                        </button>
                        <button
                          type="button"
                          className="text-button"
                          disabled={busy}
                          onClick={() => setDialog({ kind: 'edit', rule })}
                        >
                          Edit
                        </button>
                        {rule.review_status === 'PROPOSED' && (
                          <>
                            <button
                              type="button"
                              className="text-button"
                              disabled={busy}
                              onClick={() => setDialog({ kind: 'approve', rule })}
                            >
                              Setujui
                            </button>
                            <button
                              type="button"
                              className="text-button"
                              disabled={busy}
                              onClick={() => setDialog({ kind: 'reject', rule })}
                            >
                              Tolak
                            </button>
                          </>
                        )}
                      </td>
                    </tr>
                    {opened === rule.rule_id && (
                      <tr>
                        <td colSpan={10}>
                          <RuleDetail rule={rule} onSource={onSource} />
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {dialog?.kind === 'approve' && (
        <RuleDecision
          rule={dialog.rule}
          versionId={data.version.id}
          busy={busy}
          act={act}
          onClose={() => setDialog(undefined)}
        />
      )}
      {dialog?.kind === 'reject' && (
        <RuleDecision
          rule={dialog.rule}
          versionId={data.version.id}
          busy={busy}
          initiallyReject
          act={act}
          onClose={() => setDialog(undefined)}
        />
      )}
      {dialog?.kind === 'edit' && (
        <RuleEditorV3
          rule={dialog.rule}
          versionId={data.version.id}
          busy={busy}
          act={act}
          onClose={() => setDialog(undefined)}
        />
      )}
      {bulk && (
        <BulkDialog
          rules={data.rules.filter((rule) => chosen.includes(rule.rule_id) && rule.review_status === 'PROPOSED')}
          versionId={data.version.id}
          busy={busy}
          act={(task, message) =>
            act(async () => {
              const result = (await task()) as { notice?: string };
              return result;
            }, message)
          }
          onClose={() => {
            setBulk(false);
            setChosen([]);
          }}
        />
      )}
    </div>
  );
}

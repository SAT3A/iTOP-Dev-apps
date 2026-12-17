import { Fragment, useMemo, useState } from 'react';
import { bulkReview, decideRule, patchRule, severities } from '../../../api';
import type { PolicyCatalog, ReviewData, ReviewStatus } from '../../../api';
import { BasisPanel } from './BasisPanel';
import { statusText } from './constants';
import { RuleEditor } from './RuleEditor';

export function RulesTable({
  data,
  catalog,
  editable,
  act,
}: {
  data: ReviewData;
  catalog?: PolicyCatalog;
  editable: boolean;
  act: (task: () => Promise<unknown>, message: string) => void;
}) {
  const [selected, setSelected] = useState<number[]>([]);
  const [open, setOpen] = useState<number>();
  const [filter, setFilter] = useState<'ALL' | ReviewStatus>('ALL');
  const [bulkSeverity, setBulkSeverity] = useState('');
  const [bulkMandatory, setBulkMandatory] = useState('');
  const versionId = data.version.id;
  const rules = useMemo(
    () => data.rules.filter((rule) => filter === 'ALL' || rule.review_status === filter),
    [data.rules, filter],
  );
  const toggle = (id: number) =>
    setSelected((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current, id]));

  function bulk(body: Record<string, unknown>, message: string) {
    act(() => bulkReview(versionId, { rule_ids: selected, ...body }), message);
    setSelected([]);
  }

  return (
    <div>
      <div className="rule-toolbar">
        <label>
          Tampilkan
          <select value={filter} onChange={(e) => setFilter(e.target.value as 'ALL' | ReviewStatus)}>
            <option value="ALL">Semua ({data.rules.length})</option>
            {(Object.keys(statusText) as ReviewStatus[]).map((status) => (
              <option key={status} value={status}>
                {statusText[status]} ({data.rules.filter((r) => r.review_status === status).length})
              </option>
            ))}
          </select>
        </label>
        {editable && (
          <>
            <button type="button" className="quiet-button" onClick={() => setSelected(rules.map((rule) => rule.id))}>
              Pilih yang tampil
            </button>
            <button
              type="button"
              className="quiet-button"
              disabled={selected.length === 0}
              onClick={() => setSelected([])}
            >
              Kosongkan
            </button>
          </>
        )}
      </div>
      {editable && selected.length > 0 && (
        <div className="bulk-bar" role="group" aria-label="Aksi massal">
          <strong>{selected.length} rule dipilih</strong>
          <button
            type="button"
            className="quiet-button"
            onClick={() => bulk({ decision: 'APPROVED' }, 'Rule disetujui.')}
          >
            Setujui
          </button>
          <button
            type="button"
            className="quiet-button"
            onClick={() => bulk({ decision: 'REJECTED' }, 'Rule ditolak.')}
          >
            Tolak
          </button>
          <select aria-label="Severity massal" value={bulkSeverity} onChange={(e) => setBulkSeverity(e.target.value)}>
            <option value="">Severity…</option>
            {severities.map((item) => (
              <option key={item}>{item}</option>
            ))}
          </select>
          <select
            aria-label="Mandatory massal"
            value={bulkMandatory}
            onChange={(e) => setBulkMandatory(e.target.value)}
          >
            <option value="">Mandatory…</option>
            <option value="true">Ya</option>
            <option value="false">Tidak</option>
          </select>
          <button
            type="button"
            className="quiet-button"
            disabled={!bulkSeverity && !bulkMandatory}
            onClick={() =>
              bulk(
                {
                  ...(bulkSeverity ? { severity: bulkSeverity } : {}),
                  ...(bulkMandatory ? { mandatory: bulkMandatory === 'true' } : {}),
                },
                'Severity dan mandatory diisi.',
              )
            }
          >
            Terapkan
          </button>
        </div>
      )}
      {rules.length === 0 ? (
        <p className="empty">Tidak ada rule.</p>
      ) : (
        <div className="history-scroll" tabIndex={0} aria-label="Daftar rule">
          <table className="history-table rules-table">
            <thead>
              <tr>
                {editable && <th aria-label="Pilih" />}
                <th>Rule</th>
                <th>Requirement</th>
                <th>Tipe</th>
                <th>Kewajiban</th>
                <th>Severity</th>
                <th>Mandatory</th>
                <th>Status</th>
                <th>Aksi</th>
              </tr>
            </thead>
            <tbody>
              {rules.map((rule) => (
                <Fragment key={rule.id}>
                  <tr className={rule.review_status === 'REJECTED' ? 'rejected' : undefined}>
                    {editable && (
                      <td>
                        <input
                          type="checkbox"
                          aria-label={`Pilih ${rule.rule_id}`}
                          checked={selected.includes(rule.id)}
                          onChange={() => toggle(rule.id)}
                        />
                      </td>
                    )}
                    <td>
                      <strong>{rule.rule_id}</strong>
                      <small className="history-note">
                        {rule.section_id} · baris {rule.line_start}
                        {rule.created_by_admin ? ' · manual' : ''}
                      </small>
                    </td>
                    <td>
                      {rule.requirement}
                      {rule.additional_source_count > 0 && (
                        <small className="history-note">+{rule.additional_source_count} sumber duplikat</small>
                      )}
                    </td>
                    <td>
                      {rule.evaluation_type}
                      {rule.needs_validator && <small className="history-note">butuh validator</small>}
                      {rule.validator_name && <small className="history-note">{rule.validator_name}</small>}
                    </td>
                    <td>{rule.obligation}</td>
                    <td>{rule.severity ?? '–'}</td>
                    <td>{rule.mandatory === null ? '–' : rule.mandatory ? 'Ya' : 'Tidak'}</td>
                    <td>
                      <span className={`badge ${rule.review_status === 'PROPOSED' ? 'finding' : ''}`}>
                        {statusText[rule.review_status]}
                      </span>
                    </td>
                    <td>
                      <button
                        type="button"
                        className="text-button"
                        onClick={() => setOpen(open === rule.id ? undefined : rule.id)}
                      >
                        {open === rule.id ? 'Tutup' : editable ? 'Edit' : 'Lihat'}
                      </button>
                      {editable && rule.review_status === 'PROPOSED' && (
                        <button
                          type="button"
                          className="text-button"
                          onClick={() => act(() => decideRule(rule.id, 'APPROVED'), `${rule.rule_id} disetujui.`)}
                        >
                          Setujui
                        </button>
                      )}
                      {editable && rule.review_status !== 'REJECTED' && (
                        <button
                          type="button"
                          className="text-button"
                          onClick={() => act(() => decideRule(rule.id, 'REJECTED'), `${rule.rule_id} ditolak.`)}
                        >
                          Tolak
                        </button>
                      )}
                      {editable && rule.review_status !== 'PROPOSED' && (
                        <button
                          type="button"
                          className="text-button"
                          onClick={() =>
                            act(() => decideRule(rule.id, 'PROPOSED'), `${rule.rule_id} dikembalikan ke usulan.`)
                          }
                        >
                          Buka kembali
                        </button>
                      )}
                    </td>
                  </tr>
                  {open === rule.id && (
                    <tr>
                      <td colSpan={editable ? 9 : 8}>
                        {editable ? (
                          <RuleEditor
                            rule={rule}
                            catalog={catalog}
                            onClose={() => setOpen(undefined)}
                            onSave={(changes) => {
                              act(() => patchRule(rule.id, changes), `${rule.rule_id} disimpan.`);
                              setOpen(undefined);
                            }}
                          />
                        ) : (
                          <p className="muted">
                            Kutipan: <q>{rule.source_quote}</q>
                          </p>
                        )}
                        <BasisPanel rule={rule} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

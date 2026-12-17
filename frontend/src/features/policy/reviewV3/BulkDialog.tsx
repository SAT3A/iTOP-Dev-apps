import { useState } from 'react';
import type { FormEvent } from 'react';
import { bulkApproveV3, severities } from '../../../api';
import type { V3Rule } from '../../../api';
import { Modal } from './Modal';

export function BulkDialog({
  rules,
  versionId,
  busy,
  act,
  onClose,
}: {
  rules: V3Rule[];
  versionId: number;
  busy: boolean;
  act: (task: () => Promise<unknown>, message: string) => void;
  onClose: () => void;
}) {
  const [decisions, setDecisions] = useState<Record<string, { severity: string; mandatory: string }>>(() =>
    Object.fromEntries(rules.map((rule) => [rule.rule_id, { severity: '', mandatory: '' }])),
  );
  const [common, setCommon] = useState(false);
  const [commonSeverity, setCommonSeverity] = useState('');
  const [commonMandatory, setCommonMandatory] = useState('');
  const [note, setNote] = useState('');
  const valid = rules.every((rule) => {
    const item = decisions[rule.rule_id];
    return common ? !!commonSeverity && commonMandatory !== '' : !!item?.severity && item.mandatory !== '';
  });
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!valid) return;
    const items = rules.map((rule) => ({
      rule_id: rule.rule_id,
      severity: common ? commonSeverity : decisions[rule.rule_id].severity,
      mandatory: (common ? commonMandatory : decisions[rule.rule_id].mandatory) === 'true',
    }));
    act(async () => {
      const result = await bulkApproveV3(versionId, items, note.trim() || undefined);
      const failed = result.rejected.map((item) => `${item.rule_id}: ${item.message || item.code}`).join(' · ');
      const passed = result.approved.map((item) => item.rule?.rule_id ?? 'Rule disetujui').join(' · ');
      return {
        ...result,
        notice: `Berhasil (${result.approved.length}): ${passed || '—'}. Gagal (${result.rejected.length}): ${failed || '—'}`,
      };
    }, 'Hasil persetujuan massal dimuat.');
    onClose();
  }
  return (
    <Modal title={`Setujui massal (${rules.length} rule)`} onClose={onClose}>
      <form className="rule-editor" onSubmit={submit}>
        <p className="notice">
          Semua pilihan wajib eksplisit. Pilih keputusan terpisah per rule atau tandai bahwa satu nilai diterapkan ke
          semua.
        </p>
        <label className="v3-check">
          <input type="checkbox" checked={common} onChange={(event) => setCommon(event.target.checked)} />
          Terapkan satu severity dan mandatory secara eksplisit ke semua rule
        </label>
        {common ? (
          <div className="rule-grid">
            <label>
              Severity untuk semua
              <select value={commonSeverity} onChange={(event) => setCommonSeverity(event.target.value)}>
                <option value="">Pilih…</option>
                {severities.map((item) => (
                  <option key={item}>{item}</option>
                ))}
              </select>
            </label>
            <label>
              Mandatory untuk semua
              <select value={commonMandatory} onChange={(event) => setCommonMandatory(event.target.value)}>
                <option value="">Pilih…</option>
                <option value="true">Ya</option>
                <option value="false">Tidak</option>
              </select>
            </label>
          </div>
        ) : (
          <div className="history-scroll">
            <table className="history-table">
              <thead>
                <tr>
                  <th>Rule</th>
                  <th>Severity wajib</th>
                  <th>Mandatory wajib</th>
                </tr>
              </thead>
              <tbody>
                {rules.map((rule) => (
                  <tr key={rule.rule_id}>
                    <td>
                      {rule.rule_id} · {rule.requirement}
                    </td>
                    <td>
                      <select
                        aria-label={`Severity ${rule.rule_id}`}
                        value={decisions[rule.rule_id].severity}
                        onChange={(event) =>
                          setDecisions((prev) => ({
                            ...prev,
                            [rule.rule_id]: { ...prev[rule.rule_id], severity: event.target.value },
                          }))
                        }
                      >
                        <option value="">Pilih…</option>
                        {severities.map((item) => (
                          <option key={item}>{item}</option>
                        ))}
                      </select>
                    </td>
                    <td>
                      <select
                        aria-label={`Mandatory ${rule.rule_id}`}
                        value={decisions[rule.rule_id].mandatory}
                        onChange={(event) =>
                          setDecisions((prev) => ({
                            ...prev,
                            [rule.rule_id]: { ...prev[rule.rule_id], mandatory: event.target.value },
                          }))
                        }
                      >
                        <option value="">Pilih…</option>
                        <option value="true">Ya</option>
                        <option value="false">Tidak</option>
                      </select>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <label>
          Catatan bersama (opsional)
          <textarea maxLength={1000} rows={2} value={note} onChange={(event) => setNote(event.target.value)} />
        </label>
        <button className="primary" type="submit" disabled={busy || !valid}>
          Setujui rule terpilih
        </button>
      </form>
    </Modal>
  );
}

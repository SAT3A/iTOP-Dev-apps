import { useState } from 'react';
import type { FormEvent } from 'react';
import { approveRuleV3, rejectRuleV3, severities } from '../../../api';
import type { V3Rule } from '../../../api';
import { Modal } from './Modal';
import { text } from './shared';

export function RuleDecision({
  rule,
  versionId,
  busy,
  initiallyReject = false,
  act,
  onClose,
}: {
  rule: V3Rule;
  versionId: number;
  busy: boolean;
  initiallyReject?: boolean;
  act: (task: () => Promise<unknown>, message: string) => void;
  onClose: () => void;
}) {
  const [severity, setSeverity] = useState('');
  const [mandatory, setMandatory] = useState('');
  const [weight, setWeight] = useState('');
  const [note, setNote] = useState('');
  const [reject, setReject] = useState(initiallyReject);
  function submit(event: FormEvent) {
    event.preventDefault();
    if (reject) {
      if (note.trim().length < 5) return;
      act(() => rejectRuleV3(versionId, rule.rule_id, note.trim()), `${rule.rule_id} ditolak.`);
    } else {
      if (!severity || mandatory === '') return;
      act(
        () =>
          approveRuleV3(versionId, rule.rule_id, {
            severity,
            mandatory: mandatory === 'true',
            ...(weight ? { weight: Number(weight) } : {}),
            ...(note.trim() ? { note: note.trim() } : {}),
          }),
        `${rule.rule_id} disetujui.`,
      );
    }
    onClose();
  }
  return (
    <Modal title={`${reject ? 'Tolak' : 'Setujui'} ${rule.rule_id}`} onClose={onClose}>
      <form className="rule-editor" onSubmit={submit}>
        <p className="notice">
          Usulan model hanya petunjuk. Pilih severity dan mandatory sendiri; keduanya tidak dipilih otomatis.
        </p>
        {reject ? (
          <label>
            Catatan penolakan (minimal 5 karakter)
            <textarea value={note} maxLength={1000} rows={3} onChange={(event) => setNote(event.target.value)} />
          </label>
        ) : (
          <>
            <div className="rule-grid">
              <label>
                Severity (wajib)
                <select required value={severity} onChange={(event) => setSeverity(event.target.value)}>
                  <option value="">Pilih severity…</option>
                  {severities.map((item) => (
                    <option key={item}>{item}</option>
                  ))}
                </select>
              </label>
              <label>
                Mandatory (wajib)
                <select required value={mandatory} onChange={(event) => setMandatory(event.target.value)}>
                  <option value="">Pilih Ya/Tidak…</option>
                  <option value="true">Ya</option>
                  <option value="false">Tidak</option>
                </select>
              </label>
              <label>
                Weight (opsional)
                <input
                  type="number"
                  min={1}
                  max={1000}
                  value={weight}
                  onChange={(event) => setWeight(event.target.value)}
                />
              </label>
            </div>
            <details>
              <summary>Petunjuk model (bukan keputusan)</summary>
              <pre>{text(rule.llm_proposal)}</pre>
            </details>
            <label>
              Catatan (opsional)
              <textarea value={note} maxLength={1000} rows={2} onChange={(event) => setNote(event.target.value)} />
            </label>
          </>
        )}
        <div className="rule-actions">
          <button
            className="primary"
            type="submit"
            disabled={busy || (reject ? note.trim().length < 5 : !severity || mandatory === '')}
          >
            {reject ? 'Tolak rule' : 'Setujui rule'}
          </button>
          {!reject && (
            <button className="quiet-button" type="button" onClick={() => setReject(true)}>
              Pindah ke penolakan
            </button>
          )}
        </div>
      </form>
    </Modal>
  );
}

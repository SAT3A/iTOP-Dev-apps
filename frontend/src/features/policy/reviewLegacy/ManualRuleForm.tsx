import { useState } from 'react';
import { addManualRule, obligations, severities } from '../../../api';
import type { UncoveredRow } from '../../../api';

export function ManualRuleForm({
  passage,
  versionId,
  act,
  onClose,
}: {
  passage: UncoveredRow;
  versionId: number;
  act: (task: () => Promise<unknown>, message: string) => void;
  onClose: () => void;
}) {
  const [requirement, setRequirement] = useState(passage.text.slice(0, 500));
  const [obligation, setObligation] = useState('MUST');
  const [severity, setSeverity] = useState('');
  return (
    <div className="rule-editor">
      <label>
        Requirement
        <textarea rows={2} value={requirement} onChange={(e) => setRequirement(e.target.value)} />
      </label>
      <div className="rule-grid">
        <label>
          Kewajiban
          <select value={obligation} onChange={(e) => setObligation(e.target.value)}>
            {obligations.map((o) => (
              <option key={o}>{o}</option>
            ))}
          </select>
        </label>
        <label>
          Severity
          <select value={severity} onChange={(e) => setSeverity(e.target.value)}>
            <option value="">(kosong)</option>
            {severities.map((o) => (
              <option key={o}>{o}</option>
            ))}
          </select>
        </label>
      </div>
      <p className="muted">Tipe SEMANTIC dengan kriteria dasar. Bisa diedit setelah dibuat.</p>
      <div className="rule-actions">
        <button
          type="button"
          className="primary"
          onClick={() => {
            act(
              () =>
                addManualRule(versionId, {
                  section_id: passage.section_id,
                  quote: passage.text.slice(0, 2000),
                  requirement,
                  obligation,
                  ...(severity ? { severity } : {}),
                  criteria: {
                    pass_when: [`Ticket memenuhi: ${requirement.slice(0, 200)}`],
                    fail_when: [`Ticket tidak memenuhi: ${requirement.slice(0, 200)}`],
                    unknown_when: [],
                  },
                }),
              'Rule manual ditambahkan.',
            );
            onClose();
          }}
        >
          Buat rule
        </button>
        <button type="button" className="quiet-button" onClick={onClose}>
          Batal
        </button>
      </div>
    </div>
  );
}

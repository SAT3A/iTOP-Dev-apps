import { useState } from 'react';
import type { FormEvent } from 'react';
import { evaluationTypes, obligations, patchRuleV3, severities, subjects } from '../../../api';
import type { V3Rule } from '../../../api';
import { Modal } from './Modal';

const editableFields = [
  'requirement',
  'obligation',
  'subject',
  'evaluation_type',
  'validator_name',
  'validator_params',
  'needs_validator',
  'applicability',
  'evidence_sources',
  'criteria',
  'severity',
  'mandatory',
  'weight',
  'ambiguities',
  'depends_on',
] as const;
const jsonFields = new Set(['validator_params', 'applicability', 'criteria']);
const listFields = new Set(['evidence_sources', 'ambiguities', 'depends_on']);

export function RuleEditorV3({
  rule,
  versionId,
  busy,
  act,
  onClose,
}: {
  rule: V3Rule;
  versionId: number;
  busy: boolean;
  act: (task: () => Promise<unknown>, message: string) => void;
  onClose: () => void;
}) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      editableFields.map((key) => {
        const value = rule[key];
        return [
          key,
          value == null
            ? ''
            : listFields.has(key) && Array.isArray(value)
              ? value.join('\n')
              : typeof value === 'object'
                ? JSON.stringify(value, null, 2)
                : String(value),
        ];
      }),
    ),
  );
  const [error, setError] = useState('');
  function save(event: FormEvent) {
    event.preventDefault();
    const changes: Record<string, unknown> = {};
    try {
      for (const key of editableFields) {
        const current = rule[key];
        const raw = values[key];
        let next: unknown = raw;
        if (jsonFields.has(key)) next = JSON.parse(raw || '{}');
        else if (listFields.has(key))
          next = raw
            .split('\n')
            .map((item) => item.trim())
            .filter(Boolean);
        else if (key === 'weight') next = Number(raw);
        else if (key === 'mandatory' || key === 'needs_validator') next = raw === '' ? null : raw === 'true';
        else if (key === 'validator_name' || key === 'severity') next = raw || null;
        const old = listFields.has(key) ? current : current;
        if (JSON.stringify(next) !== JSON.stringify(old)) changes[key] = next;
      }
    } catch {
      setError('Field JSON harus berisi JSON yang valid.');
      return;
    }
    if (!Object.keys(changes).length) {
      setError('Tidak ada perubahan.');
      return;
    }
    act(() => patchRuleV3(versionId, rule.rule_id, changes), `${rule.rule_id} disimpan.`);
    onClose();
  }
  const input = (field: (typeof editableFields)[number]) => {
    const value = values[field] ?? '';
    const update = (next: string) => setValues((previous) => ({ ...previous, [field]: next }));
    if (field === 'obligation' || field === 'subject' || field === 'evaluation_type' || field === 'severity') {
      const options =
        field === 'obligation'
          ? obligations
          : field === 'subject'
            ? subjects
            : field === 'evaluation_type'
              ? evaluationTypes
              : severities;
      return (
        <select value={value} onChange={(event) => update(event.target.value)}>
          <option value="">(kosong)</option>
          {options.map((item) => (
            <option key={item}>{item}</option>
          ))}
        </select>
      );
    }
    if (field === 'mandatory' || field === 'needs_validator')
      return (
        <select value={value} onChange={(event) => update(event.target.value)}>
          <option value="">(kosong)</option>
          <option value="true">Ya</option>
          <option value="false">Tidak</option>
        </select>
      );
    return (
      <textarea
        rows={jsonFields.has(field) ? 4 : listFields.has(field) || field === 'requirement' ? 3 : 1}
        value={value}
        onChange={(event) => update(event.target.value)}
      />
    );
  };
  return (
    <Modal title={`Edit ${rule.rule_id}`} onClose={onClose}>
      <form className="rule-editor" onSubmit={save}>
        <p className="muted">
          Field sumber, kutipan, nomor baris, hash, rule_id, dan status review tidak dapat diedit.
        </p>
        <div className="rule-grid">
          {editableFields.map((field) => (
            <label key={field}>
              {field}
              {input(field)}
            </label>
          ))}
        </div>
        {error && (
          <p role="alert" className="notice error">
            {error}
          </p>
        )}
        <button className="primary" type="submit" disabled={busy}>
          Simpan perubahan
        </button>
      </form>
    </Modal>
  );
}

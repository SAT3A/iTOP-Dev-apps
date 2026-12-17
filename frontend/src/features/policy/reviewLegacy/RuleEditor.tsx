import { useState } from 'react';
import type { FormEvent } from 'react';
import { evaluationTypes, obligations, severities, subjects } from '../../../api';
import type { PolicyCatalog, RuleRow } from '../../../api';

const lines = (text: string) =>
  text
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);

export function RuleEditor({
  rule,
  catalog,
  onSave,
  onClose,
}: {
  rule: RuleRow;
  catalog?: PolicyCatalog;
  onSave: (changes: Record<string, unknown>) => void;
  onClose: () => void;
}) {
  const [form, setForm] = useState({
    requirement: rule.requirement,
    obligation: rule.obligation,
    subject: rule.subject,
    evaluation_type: rule.evaluation_type,
    validator_name: rule.validator_name ?? '',
    validator_params: JSON.stringify(rule.validator_params ?? {}),
    severity: rule.severity ?? '',
    mandatory: rule.mandatory === null ? '' : String(rule.mandatory),
    weight: String(rule.weight),
    pass: rule.criteria.pass_when.join('\n'),
    fail: rule.criteria.fail_when.join('\n'),
    unknown: rule.criteria.unknown_when.join('\n'),
    evidence: rule.evidence_sources.join(', '),
  });
  const [error, setError] = useState('');
  const set = (key: keyof typeof form, value: string) => setForm((current) => ({ ...current, [key]: value }));

  function submit(event: FormEvent) {
    event.preventDefault();
    const changes: Record<string, unknown> = {};
    if (form.requirement.trim() !== rule.requirement) changes.requirement = form.requirement.trim();
    if (form.obligation !== rule.obligation) changes.obligation = form.obligation;
    if (form.subject !== rule.subject) changes.subject = form.subject;
    let params: Record<string, unknown> = {};
    try {
      params = JSON.parse(form.validator_params || '{}');
    } catch {
      setError('Parameter validator harus berupa JSON yang valid.');
      return;
    }
    const validator = form.evaluation_type === 'SEMANTIC' ? '' : form.validator_name;
    if (
      form.evaluation_type !== rule.evaluation_type ||
      validator !== (rule.validator_name ?? '') ||
      JSON.stringify(params) !== JSON.stringify(rule.validator_params ?? {})
    ) {
      changes.evaluation_type = form.evaluation_type;
      changes.validator_name = validator || null;
      changes.validator_params = validator ? params : {};
    }
    if (form.severity !== (rule.severity ?? '')) changes.severity = form.severity || null;
    if (form.mandatory !== (rule.mandatory === null ? '' : String(rule.mandatory))) {
      changes.mandatory = form.mandatory === '' ? null : form.mandatory === 'true';
    }
    if (Number(form.weight) !== rule.weight) changes.weight = Number(form.weight);
    const criteria = { pass_when: lines(form.pass), fail_when: lines(form.fail), unknown_when: lines(form.unknown) };
    if (JSON.stringify(criteria) !== JSON.stringify(rule.criteria)) changes.criteria = criteria;
    const evidence = form.evidence
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean);
    if (JSON.stringify(evidence) !== JSON.stringify(rule.evidence_sources)) changes.evidence_sources = evidence;
    if (Object.keys(changes).length === 0) {
      setError('Tidak ada yang berubah.');
      return;
    }
    onSave(changes);
  }

  const options = (values: readonly string[]) =>
    values.map((value) => (
      <option key={value} value={value}>
        {value}
      </option>
    ));
  return (
    <form className="rule-editor" onSubmit={submit}>
      <p className="muted">
        Kutipan sumber (baris {rule.line_start}–{rule.line_end}): <q>{rule.source_quote}</q>
      </p>
      <label>
        Requirement
        <textarea value={form.requirement} rows={2} onChange={(e) => set('requirement', e.target.value)} />
      </label>
      <div className="rule-grid">
        <label>
          Kewajiban
          <select value={form.obligation} onChange={(e) => set('obligation', e.target.value)}>
            {options(obligations)}
          </select>
        </label>
        <label>
          Objek yang dinilai
          <select value={form.subject} onChange={(e) => set('subject', e.target.value)}>
            {options(subjects)}
          </select>
        </label>
        <label>
          Tipe evaluasi
          <select value={form.evaluation_type} onChange={(e) => set('evaluation_type', e.target.value)}>
            {options(evaluationTypes)}
          </select>
        </label>
        <label>
          Validator
          <select
            value={form.validator_name}
            disabled={form.evaluation_type === 'SEMANTIC'}
            onChange={(e) => set('validator_name', e.target.value)}
          >
            <option value="">(belum ada: NEEDS_VALIDATOR)</option>
            {(catalog?.validators ?? []).map((item) => (
              <option key={item.name} value={item.name}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Severity
          <select value={form.severity} onChange={(e) => set('severity', e.target.value)}>
            <option value="">(kosong)</option>
            {options(severities)}
          </select>
        </label>
        <label>
          Mandatory
          <select value={form.mandatory} onChange={(e) => set('mandatory', e.target.value)}>
            <option value="">(kosong)</option>
            <option value="true">Ya</option>
            <option value="false">Tidak</option>
          </select>
        </label>
        <label>
          Weight
          <input type="number" min={1} value={form.weight} onChange={(e) => set('weight', e.target.value)} />
        </label>
      </div>
      {form.evaluation_type !== 'SEMANTIC' && form.validator_name && (
        <label>
          Parameter validator (JSON)
          <input value={form.validator_params} onChange={(e) => set('validator_params', e.target.value)} />
        </label>
      )}
      <label>
        Evidence yang dipakai (pisahkan koma)
        <input value={form.evidence} onChange={(e) => set('evidence', e.target.value)} />
      </label>
      <div className="rule-grid">
        <label>
          PASS jika (satu per baris)
          <textarea rows={3} value={form.pass} onChange={(e) => set('pass', e.target.value)} />
        </label>
        <label>
          FAIL jika
          <textarea rows={3} value={form.fail} onChange={(e) => set('fail', e.target.value)} />
        </label>
        <label>
          UNKNOWN jika
          <textarea rows={3} value={form.unknown} onChange={(e) => set('unknown', e.target.value)} />
        </label>
      </div>
      {rule.applicability.unmapped_scope && rule.applicability.unmapped_scope.length > 0 && (
        <p className="notice">Syarat berlaku belum terpetakan: {rule.applicability.unmapped_scope.join('; ')}</p>
      )}
      {rule.ambiguities.length > 0 && <p className="muted">Catatan: {rule.ambiguities.join(' · ')}</p>}
      {error && (
        <p role="alert" className="notice error">
          {error}
        </p>
      )}
      <div className="rule-actions">
        <button type="submit" className="primary">
          Simpan perubahan
        </button>
        <button type="button" className="quiet-button" onClick={onClose}>
          Tutup
        </button>
      </div>
    </form>
  );
}

import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import {
  activateVersion, addManualRuleV3, approveRuleV3, attestV3, bulkApproveV3, cancelRun,
  compileVersion, evaluationTypes, getCompileRuns, getReviewV3, lifecycleLabels, lifecycleSteps,
  obligations, patchRuleV3, rejectRuleV3, recompileVersion, resolveIssueV3, revokeAttestV3, severities, subjects,
} from './api';
import type {
  CompileRunSummary, CompilerStrategy, PolicyVersionSummary, ReviewV3Data, V3Event, V3Issue, V3Rule,
} from './api';
import { formatTime, messageOf } from './PolicyReview';
import { attentionLabels, blockerLabels, eventLabels, issueLabels, resolutionLabels } from './v3Labels';

type Tab = 'summary' | 'rules' | 'issues' | 'source' | 'history';
const resolutionKinds = ['RULE_EDITED', 'RULE_REJECTED', 'SOURCE_CORRECTED', 'RULE_ADDED', 'ACCEPTED_AS_IS_WITH_REASON'] as const;
const ruleStatuses = ['PROPOSED', 'APPROVED', 'EDITED', 'REJECTED'] as const;
const stages: Record<string, string> = {
  SPLIT: 'Memecah dokumen', MAP: 'Membuat peta dokumen', EXTRACT: 'Mengusulkan rule',
  VALIDATE: 'Memvalidasi sumber dan kriteria', OMISSION_CHECK: 'Memeriksa kelengkapan',
};
const statusLabels: Record<string, string> = { PROPOSED: 'Usulan', APPROVED: 'Disetujui', EDITED: 'Diedit', REJECTED: 'Ditolak' };
const elapsed = (since?: string | null) => since ? Math.max(0, Math.floor((Date.now() - new Date(since).getTime()) / 1000)) : null;
const durationLabel = (seconds: number | null) => seconds === null ? 'Belum tersedia' : `${Math.floor(seconds / 60)} m ${seconds % 60} dtk`;
const text = (value: unknown) => typeof value === 'string' ? value : value == null ? '' : JSON.stringify(value, null, 2);
const num = (value: unknown) => typeof value === 'number' ? value : 0;

function Stepper({ status }: { status: PolicyVersionSummary['lifecycle_status'] }) {
  const current = lifecycleSteps.indexOf(status);
  return <ol className="lifecycle" aria-label={`Siklus versi, saat ini ${lifecycleLabels[status]}`}>
    {lifecycleSteps.map((step, index) => <li key={step} className={index < current ? 'done' : index === current ? 'current' : undefined}
      aria-current={index === current ? 'step' : undefined}>{lifecycleLabels[step]}</li>)}
  </ol>;
}

function Modal({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  return <div className="v3-modal-backdrop" role="presentation" onMouseDown={(event) => {
    if (event.target === event.currentTarget) onClose();
  }}><section className="v3-modal" role="dialog" aria-modal="true" aria-label={title}>
    <div className="policy-head"><h3>{title}</h3><button type="button" className="quiet-button" onClick={onClose}>Tutup</button></div>
    {children}
  </section></div>;
}

function Quote({ value, expanded = false }: { value: string; expanded?: boolean }) {
  return expanded ? <q className="v3-quote">{value}</q> : <details className="v3-quote-fold"><summary>Kutipan sumber</summary><q className="v3-quote">{value}</q></details>;
}

function V3Source({ data, target, onTargetSeen }: {
  data: ReviewV3Data; target?: { section_id: string; quote?: string | null };
  onTargetSeen: () => void;
}) {
  const refs = useRef<Record<string, HTMLElement | null>>({});
  useEffect(() => {
    if (!target) return;
    refs.current[target.section_id]?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    onTargetSeen();
  }, [target, onTargetSeen]);
  return <div className="v3-source" aria-label="Dokumen sumber">
    {data.sections.map((section) => <section className="v3-source-section" key={section.section_id} id={`v3-section-${section.section_id}`}
      ref={(node) => { refs.current[section.section_id] = node; }}>
      <h3>{section.heading || section.section_id}</h3>
      <p className="muted">{section.section_id} · baris {section.start_line}–{section.end_line}</p>
      <pre className="v3-source-text">{section.text.split('\n').map((line, index) => {
        const lineNumber = section.start_line + index;
        const isTargetLine = target?.section_id === section.section_id && target.quote && line.includes(target.quote);
        return <Fragment key={lineNumber}><span className="v3-line-number" aria-hidden="true">{lineNumber}</span>
          {isTargetLine ? <mark>{line}</mark> : line}{index < section.text.split('\n').length - 1 ? '\n' : ''}</Fragment>;
      })}</pre>
      {target?.section_id === section.section_id && target.quote && !section.text.includes(target.quote) &&
        <p className="notice">Kutipan terkait (teks biasa): <q>{target.quote}</q></p>}
    </section>)}
    {data.sections.length === 0 && <p className="empty">Section sumber tidak tersedia pada response ini.</p>}
  </div>;
}

function RuleDecision({ rule, versionId, busy, initiallyReject = false, act, onClose }: {
  rule: V3Rule; versionId: number; busy: boolean; initiallyReject?: boolean;
  act: (task: () => Promise<unknown>, message: string) => void; onClose: () => void;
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
      act(() => approveRuleV3(versionId, rule.rule_id, {
        severity, mandatory: mandatory === 'true', ...(weight ? { weight: Number(weight) } : {}), ...(note.trim() ? { note: note.trim() } : {}),
      }), `${rule.rule_id} disetujui.`);
    }
    onClose();
  }
  return <Modal title={`${reject ? 'Tolak' : 'Setujui'} ${rule.rule_id}`} onClose={onClose}>
    <form className="rule-editor" onSubmit={submit}>
      <p className="notice">Usulan model hanya petunjuk. Pilih severity dan mandatory sendiri; keduanya tidak dipilih otomatis.</p>
      {reject ? <label>Catatan penolakan (minimal 5 karakter)<textarea value={note} maxLength={1000} rows={3} onChange={(event) => setNote(event.target.value)} /></label> : <>
        <div className="rule-grid">
          <label>Severity (wajib)<select required value={severity} onChange={(event) => setSeverity(event.target.value)}>
            <option value="">Pilih severity…</option>{severities.map((item) => <option key={item}>{item}</option>)}</select></label>
          <label>Mandatory (wajib)<select required value={mandatory} onChange={(event) => setMandatory(event.target.value)}>
            <option value="">Pilih Ya/Tidak…</option><option value="true">Ya</option><option value="false">Tidak</option></select></label>
          <label>Weight (opsional)<input type="number" min={1} max={1000} value={weight} onChange={(event) => setWeight(event.target.value)} /></label>
        </div>
        <details><summary>Petunjuk model (bukan keputusan)</summary><pre>{text(rule.llm_proposal)}</pre></details>
        <label>Catatan (opsional)<textarea value={note} maxLength={1000} rows={2} onChange={(event) => setNote(event.target.value)} /></label>
      </>}
      <div className="rule-actions"><button className="primary" type="submit" disabled={busy || (reject ? note.trim().length < 5 : !severity || mandatory === '')}>{reject ? 'Tolak rule' : 'Setujui rule'}</button>
        {!reject && <button className="quiet-button" type="button" onClick={() => setReject(true)}>Pindah ke penolakan</button>}</div>
    </form>
  </Modal>;
}

const editableFields = [
  'requirement', 'obligation', 'subject', 'evaluation_type', 'validator_name', 'validator_params', 'needs_validator',
  'applicability', 'evidence_sources', 'criteria', 'severity', 'mandatory', 'weight', 'ambiguities', 'depends_on',
] as const;
const jsonFields = new Set(['validator_params', 'applicability', 'criteria']);
const listFields = new Set(['evidence_sources', 'ambiguities', 'depends_on']);

function RuleEditorV3({ rule, versionId, busy, act, onClose }: {
  rule: V3Rule; versionId: number; busy: boolean; act: (task: () => Promise<unknown>, message: string) => void; onClose: () => void;
}) {
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(editableFields.map((key) => {
    const value = rule[key];
    return [key, value == null ? '' : listFields.has(key) && Array.isArray(value) ? value.join('\n') : typeof value === 'object' ? JSON.stringify(value, null, 2) : String(value)];
  })));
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
        else if (listFields.has(key)) next = raw.split('\n').map((item) => item.trim()).filter(Boolean);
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
    if (!Object.keys(changes).length) { setError('Tidak ada perubahan.'); return; }
    act(() => patchRuleV3(versionId, rule.rule_id, changes), `${rule.rule_id} disimpan.`);
    onClose();
  }
  const input = (field: typeof editableFields[number]) => {
    const value = values[field] ?? '';
    const update = (next: string) => setValues((previous) => ({ ...previous, [field]: next }));
    if (field === 'obligation' || field === 'subject' || field === 'evaluation_type' || field === 'severity') {
      const options = field === 'obligation' ? obligations : field === 'subject' ? subjects : field === 'evaluation_type' ? evaluationTypes : severities;
      return <select value={value} onChange={(event) => update(event.target.value)}><option value="">(kosong)</option>{options.map((item) => <option key={item}>{item}</option>)}</select>;
    }
    if (field === 'mandatory' || field === 'needs_validator') return <select value={value} onChange={(event) => update(event.target.value)}>
      <option value="">(kosong)</option><option value="true">Ya</option><option value="false">Tidak</option></select>;
    return <textarea rows={jsonFields.has(field) ? 4 : listFields.has(field) || field === 'requirement' ? 3 : 1} value={value} onChange={(event) => update(event.target.value)} />;
  };
  return <Modal title={`Edit ${rule.rule_id}`} onClose={onClose}><form className="rule-editor" onSubmit={save}>
    <p className="muted">Field sumber, kutipan, nomor baris, hash, rule_id, dan status review tidak dapat diedit.</p>
    <div className="rule-grid">{editableFields.map((field) => <label key={field}>{field}{input(field)}</label>)}</div>
    {error && <p role="alert" className="notice error">{error}</p>}
    <button className="primary" type="submit" disabled={busy}>Simpan perubahan</button>
  </form></Modal>;
}

function BulkDialog({ rules, versionId, busy, act, onClose }: {
  rules: V3Rule[]; versionId: number; busy: boolean; act: (task: () => Promise<unknown>, message: string) => void; onClose: () => void;
}) {
  const [decisions, setDecisions] = useState<Record<string, { severity: string; mandatory: string }>>(() =>
    Object.fromEntries(rules.map((rule) => [rule.rule_id, { severity: '', mandatory: '' }])));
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
    const items = rules.map((rule) => ({ rule_id: rule.rule_id,
      severity: common ? commonSeverity : decisions[rule.rule_id].severity,
      mandatory: (common ? commonMandatory : decisions[rule.rule_id].mandatory) === 'true' }));
    act(async () => {
      const result = await bulkApproveV3(versionId, items, note.trim() || undefined);
      const failed = result.rejected.map((item) => `${item.rule_id}: ${item.message || item.code}`).join(' · ');
      const passed = result.approved.map((item) => item.rule?.rule_id ?? 'Rule disetujui').join(' · ');
      return { ...result, notice: `Berhasil (${result.approved.length}): ${passed || '—'}. Gagal (${result.rejected.length}): ${failed || '—'}` };
    }, 'Hasil persetujuan massal dimuat.');
    onClose();
  }
  return <Modal title={`Setujui massal (${rules.length} rule)`} onClose={onClose}><form className="rule-editor" onSubmit={submit}>
    <p className="notice">Semua pilihan wajib eksplisit. Pilih keputusan terpisah per rule atau tandai bahwa satu nilai diterapkan ke semua.</p>
    <label className="v3-check"><input type="checkbox" checked={common} onChange={(event) => setCommon(event.target.checked)} />Terapkan satu severity dan mandatory secara eksplisit ke semua rule</label>
    {common ? <div className="rule-grid">
      <label>Severity untuk semua<select value={commonSeverity} onChange={(event) => setCommonSeverity(event.target.value)}><option value="">Pilih…</option>{severities.map((item) => <option key={item}>{item}</option>)}</select></label>
      <label>Mandatory untuk semua<select value={commonMandatory} onChange={(event) => setCommonMandatory(event.target.value)}><option value="">Pilih…</option><option value="true">Ya</option><option value="false">Tidak</option></select></label>
    </div> : <div className="history-scroll"><table className="history-table"><thead><tr><th>Rule</th><th>Severity wajib</th><th>Mandatory wajib</th></tr></thead><tbody>
      {rules.map((rule) => <tr key={rule.rule_id}><td>{rule.rule_id} · {rule.requirement}</td><td><select aria-label={`Severity ${rule.rule_id}`} value={decisions[rule.rule_id].severity}
        onChange={(event) => setDecisions((prev) => ({ ...prev, [rule.rule_id]: { ...prev[rule.rule_id], severity: event.target.value } }))}>
        <option value="">Pilih…</option>{severities.map((item) => <option key={item}>{item}</option>)}</select></td><td><select aria-label={`Mandatory ${rule.rule_id}`} value={decisions[rule.rule_id].mandatory}
          onChange={(event) => setDecisions((prev) => ({ ...prev, [rule.rule_id]: { ...prev[rule.rule_id], mandatory: event.target.value } }))}>
          <option value="">Pilih…</option><option value="true">Ya</option><option value="false">Tidak</option></select></td></tr>)}
    </tbody></table></div>}
    <label>Catatan bersama (opsional)<textarea maxLength={1000} rows={2} value={note} onChange={(event) => setNote(event.target.value)} /></label>
    <button className="primary" type="submit" disabled={busy || !valid}>Setujui rule terpilih</button>
  </form></Modal>;
}

function IssueResolution({ issue, versionId, busy, act, onClose }: {
  issue: V3Issue; versionId: number; busy: boolean; act: (task: () => Promise<unknown>, message: string) => void; onClose: () => void;
}) {
  const [kind, setKind] = useState('');
  const [note, setNote] = useState('');
  const min = kind === 'ACCEPTED_AS_IS_WITH_REASON' ? 20 : 10;
  return <Modal title={`Selesaikan issue #${issue.id}`} onClose={onClose}><form className="rule-editor" onSubmit={(event) => {
    event.preventDefault(); if (!kind || note.trim().length < min) return;
    act(() => resolveIssueV3(versionId, issue.id, kind, note.trim()), `Issue #${issue.id} diselesaikan.`); onClose();
  }}>
    <label>Jenis resolusi (wajib)<select required value={kind} onChange={(event) => setKind(event.target.value)}><option value="">Pilih…</option>
      {resolutionKinds.map((item) => <option key={item} value={item}>{resolutionLabels[item]}</option>)}</select></label>
    <label>Catatan wajib (minimal {min} karakter)<textarea required minLength={min} maxLength={1000} rows={3} value={note} onChange={(event) => setNote(event.target.value)} /></label>
    <button className="primary" type="submit" disabled={busy || !kind || note.trim().length < min}>Selesaikan issue</button>
  </form></Modal>;
}

function ManualRule({ data, issue, versionId, busy, act, onClose }: {
  data: ReviewV3Data; issue: V3Issue; versionId: number; busy: boolean; act: (task: () => Promise<unknown>, message: string) => void; onClose: () => void;
}) {
  const [section, setSection] = useState(issue.section_id ?? '');
  const [anchor, setAnchor] = useState('');
  const [requirement, setRequirement] = useState('');
  const [obligation, setObligation] = useState('MUST');
  const [subject, setSubject] = useState('TICKET_STATE');
  const [evaluation, setEvaluation] = useState('SEMANTIC');
  const [evidence, setEvidence] = useState('public_log\nprivate_log');
  const [pass, setPass] = useState(''); const [fail, setFail] = useState('');
  const [severity, setSeverity] = useState(''); const [mandatory, setMandatory] = useState('');
  const [error, setError] = useState('');
  function submit(event: FormEvent) {
    event.preventDefault();
    if (!section || anchor.trim().length < 3 || !requirement.trim() || !severity || mandatory === '' || !pass.trim() || !fail.trim()) return;
    act(() => addManualRuleV3(versionId, {
      section_id: section, anchor_hint: anchor.trim(), requirement: requirement.trim(), obligation, subject,
      evaluation_type: evaluation, evidence_sources: evidence.split('\n').map((item) => item.trim()).filter(Boolean),
      criteria: { pass_when: pass.split('\n').map((item) => item.trim()).filter(Boolean), fail_when: fail.split('\n').map((item) => item.trim()).filter(Boolean), unknown_when: [] },
      severity, mandatory: mandatory === 'true',
    }), 'Rule manual ditambahkan; ID dan kutipan sumber ditetapkan server.');
    onClose();
  }
  return <Modal title="Tambah rule manual dari issue" onClose={onClose}><form className="rule-editor" onSubmit={submit}>
    <p className="notice">Teks kutipan yang ditampilkan tidak dikirim ulang. Masukkan anchor_hint pencarian secara manual; Python memverifikasi kutipan unik dan menetapkan rule_id, kutipan, serta baris aktual.</p>
    {issue.quote && <p>Kutipan issue (hanya tampilan): <Quote value={issue.quote} expanded /></p>}
    {error && <p role="alert" className="notice error">{error}</p>}
    <label>Section sumber<select value={section} onChange={(event) => setSection(event.target.value)}><option value="">Pilih section…</option>
      {data.sections.map((item) => <option key={item.section_id} value={item.section_id}>{item.heading || item.section_id}</option>)}</select></label>
    <label>Anchor hint (locator, bukan kutipan yang disalin)<textarea required minLength={3} maxLength={2000} rows={2} value={anchor} onChange={(event) => setAnchor(event.target.value)} /></label>
    <label>Requirement<textarea required minLength={3} maxLength={500} rows={2} value={requirement} onChange={(event) => setRequirement(event.target.value)} /></label>
    <div className="rule-grid"><label>Obligation<select value={obligation} onChange={(event) => setObligation(event.target.value)}>{obligations.map((item) => <option key={item}>{item}</option>)}</select></label>
      <label>Subject<select value={subject} onChange={(event) => setSubject(event.target.value)}>{subjects.map((item) => <option key={item}>{item}</option>)}</select></label>
      <label>Evaluation type<select value={evaluation} onChange={(event) => setEvaluation(event.target.value)}>{evaluationTypes.map((item) => <option key={item}>{item}</option>)}</select></label>
      <label>Severity (wajib)<select required value={severity} onChange={(event) => setSeverity(event.target.value)}><option value="">Pilih…</option>{severities.map((item) => <option key={item}>{item}</option>)}</select></label>
      <label>Mandatory (wajib)<select required value={mandatory} onChange={(event) => setMandatory(event.target.value)}><option value="">Pilih…</option><option value="true">Ya</option><option value="false">Tidak</option></select></label></div>
    <label>Evidence sources (satu per baris)<textarea required value={evidence} onChange={(event) => setEvidence(event.target.value)} /></label>
    <div className="rule-grid"><label>PASS criteria (satu per baris)<textarea required value={pass} onChange={(event) => setPass(event.target.value)} /></label>
      <label>FAIL criteria (satu per baris)<textarea required value={fail} onChange={(event) => setFail(event.target.value)} /></label></div>
    <button className="primary" type="submit" disabled={busy || !section || anchor.trim().length < 3 || !requirement.trim() || !severity || mandatory === '' || !pass.trim() || !fail.trim()}>Tambah rule</button>
  </form></Modal>;
}

function RulesTab({ data, busy, act, onSource }: {
  data: ReviewV3Data; busy: boolean; act: (task: () => Promise<unknown>, message: string) => void;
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
  const issueKeys = useMemo(() => new Set(data.issues.filter((item) => !item.resolved_at && item.candidate_key).map((item) => item.candidate_key)), [data.issues]);
  const filtered = data.rules.filter((rule) => (statusFilter === 'ALL' || rule.review_status === statusFilter)
    && (!emptySeverity || !rule.severity) && (!hasIssue || issueKeys.has(rule.local_key) || issueKeys.has(rule.rule_id))
    && (!needsValidator || rule.needs_validator));
  const proposed = filtered.filter((rule) => rule.review_status === 'PROPOSED');
  const toggle = (ruleId: string) => setChosen((current) => current.includes(ruleId) ? current.filter((item) => item !== ruleId) : [...current, ruleId]);
  return <div>
    <div className="rule-toolbar">
      <label>Status<select value={statusFilter} onChange={(event) => setStatusFilter(event.target.value)}><option value="ALL">Semua</option>{ruleStatuses.map((item) => <option key={item} value={item}>{statusLabels[item]}</option>)}</select></label>
      <label className="v3-check"><input type="checkbox" checked={emptySeverity} onChange={(event) => setEmptySeverity(event.target.checked)} />Severity belum diisi</label>
      <label className="v3-check"><input type="checkbox" checked={hasIssue} onChange={(event) => setHasIssue(event.target.checked)} />Punya issue terbuka</label>
      <label className="v3-check"><input type="checkbox" checked={needsValidator} onChange={(event) => setNeedsValidator(event.target.checked)} />Needs validator</label>
      <button type="button" className="quiet-button" disabled={!proposed.length} onClick={() => setChosen(proposed.map((rule) => rule.rule_id))}>Pilih PROPOSED yang tampil</button>
      <button type="button" className="quiet-button" disabled={!chosen.length} onClick={() => setChosen([])}>Kosongkan pilihan</button>
      <button type="button" className="quiet-button" disabled={!chosen.length || busy} onClick={() => setBulk(true)}>Setujui massal ({chosen.length})</button>
    </div>
    {!filtered.length ? <p className="empty">Tidak ada rule yang cocok dengan filter.</p> : <div className="history-scroll"><table className="history-table rules-table v3-rules-table">
      <thead><tr><th>Pilih</th><th>Rule / requirement</th><th>Obligation</th><th>Subject</th><th>Evaluation</th><th>Severity</th><th>Mandatory</th><th>Status</th><th>Issue</th><th>Aksi</th></tr></thead>
      <tbody>{filtered.map((rule) => {
        const linkedIssues = data.issues.filter((item) => item.candidate_key && [rule.local_key, rule.rule_id].includes(item.candidate_key));
        const openIssues = linkedIssues.filter((item) => !item.resolved_at).length;
        const blockers = [rule.needs_validator && 'NEEDS_VALIDATOR',
          !(rule.criteria?.pass_when?.length && rule.criteria?.fail_when?.length) && 'CRITERIA_INCOMPLETE',
          !rule.source_refs?.length && 'SOURCE_REFS_MISSING'].filter(Boolean) as string[];
        return <Fragment key={rule.rule_id}><tr className={rule.review_status === 'REJECTED' ? 'rejected' : undefined}>
          <td><input aria-label={`Pilih ${rule.rule_id}`} type="checkbox" disabled={rule.review_status !== 'PROPOSED'} checked={chosen.includes(rule.rule_id)} onChange={() => toggle(rule.rule_id)} /></td>
          <td><strong>{rule.rule_id}</strong><small className="history-note">{rule.requirement}</small>
            <button type="button" className="text-button" onClick={() => onSource(rule.section_id, rule.source_quote)}>Ke kutipan PRIMARY: {rule.section_id} · baris {rule.line_start}–{rule.line_end}</button>
            {blockers.length > 0 && <span className="badge finding" title={blockers.map((item) => blockerLabels[item] ?? item).join(' · ')}>Blocker: {blockers.map((item) => blockerLabels[item] ?? item).join(' · ')}</span>}</td>
          <td>{rule.obligation}</td><td>{rule.subject}</td><td>{rule.evaluation_type}{rule.needs_validator ? ' · validator diperlukan' : ''}</td>
          <td>{rule.severity ?? '–'}</td><td>{rule.mandatory == null ? '–' : rule.mandatory ? 'Ya' : 'Tidak'}</td>
          <td><span className={`badge ${rule.review_status === 'PROPOSED' ? 'finding' : ''}`}>{statusLabels[rule.review_status] ?? rule.review_status}</span></td>
          <td>{openIssues} terbuka / {linkedIssues.length} total</td>
          <td><button type="button" className="text-button" onClick={() => setOpened(opened === rule.rule_id ? undefined : rule.rule_id)}>{opened === rule.rule_id ? 'Tutup' : 'Detail'}</button>
            <button type="button" className="text-button" disabled={busy} onClick={() => setDialog({ kind: 'edit', rule })}>Edit</button>
            {rule.review_status === 'PROPOSED' && <><button type="button" className="text-button" disabled={busy} onClick={() => setDialog({ kind: 'approve', rule })}>Setujui</button>
              <button type="button" className="text-button" disabled={busy} onClick={() => setDialog({ kind: 'reject', rule })}>Tolak</button></>}</td>
        </tr>{opened === rule.rule_id && <tr><td colSpan={10}><div className="v3-rule-detail">
          <section><h4>Sumber PRIMARY</h4><p>{rule.section_id} · baris {rule.line_start}–{rule.line_end}</p><Quote value={rule.source_quote} expanded /></section>
          {rule.source_refs.map((ref, index) => <section key={`${ref.role}-${ref.section_id}-${index}`}><h4>source_refs · {ref.role}</h4>
            <button type="button" className="text-button" onClick={() => onSource(ref.section_id, ref.exact_quote)}>{ref.section_id} · baris {ref.line_start}–{ref.line_end} · lompat ke sumber</button><Quote value={ref.exact_quote} /></section>)}
          <section><h4>Criteria</h4><pre>{text(rule.criteria)}</pre></section><section><h4>Evidence sources</h4><pre>{text(rule.evidence_sources)}</pre></section>
          <section><h4>Ambiguities</h4><pre>{text(rule.ambiguities)}</pre></section><section><h4>Usulan model (petunjuk saja)</h4><pre>{text(rule.llm_proposal)}</pre></section>
        </div></td></tr>}</Fragment>;
      })}</tbody></table></div>}
    {dialog?.kind === 'approve' && <RuleDecision rule={dialog.rule} versionId={data.version.id} busy={busy} act={act} onClose={() => setDialog(undefined)} />}
    {dialog?.kind === 'reject' && <RuleDecision rule={dialog.rule} versionId={data.version.id} busy={busy} initiallyReject act={act} onClose={() => setDialog(undefined)} />}
    {dialog?.kind === 'edit' && <RuleEditorV3 rule={dialog.rule} versionId={data.version.id} busy={busy} act={act} onClose={() => setDialog(undefined)} />}
    {bulk && <BulkDialog rules={data.rules.filter((rule) => chosen.includes(rule.rule_id) && rule.review_status === 'PROPOSED')} versionId={data.version.id} busy={busy}
      act={(task, message) => act(async () => { const result = await task() as { notice?: string }; return result; }, message)} onClose={() => { setBulk(false); setChosen([]); }} />}
  </div>;
}

function IssuesTab({ data, busy, act, onSource }: {
  data: ReviewV3Data; busy: boolean; act: (task: () => Promise<unknown>, message: string) => void; onSource: (section: string, quote?: string | null) => void;
}) {
  const [showResolved, setShowResolved] = useState(false);
  const [resolving, setResolving] = useState<V3Issue>();
  const [manual, setManual] = useState<V3Issue>();
  const issues = data.issues.filter((item) => showResolved ? !!item.resolved_at : !item.resolved_at);
  const grouped = issues.reduce<Record<string, V3Issue[]>>((map, item) => { (map[item.issue_code || item.kind] ??= []).push(item); return map; }, {});
  return <div className="v3-issues"><div className="rule-toolbar"><button type="button" className="quiet-button" aria-pressed={showResolved} onClick={() => setShowResolved(!showResolved)}>{showResolved ? 'Tampilkan issue terbuka' : 'Tampilkan issue selesai'}</button></div>
    {Object.entries(grouped).map(([code, items]) => <section className="v3-issue-group" key={code}><h3>{issueLabels[code] ?? code} <small>({items.length})</small></h3>
      <p className="badge finding">{attentionLabels[code] ?? 'Perhatian: tingkat belum dipetakan'}</p>
      <ul className="outline-results">{items.map((issue) => <li className="stacked" key={issue.id}><div className="item-row"><div>
        <strong>{issue.kind} · {issue.origin} · issue #{issue.id}</strong><small>{issue.description}</small>
        {issue.section_id && <button type="button" className="text-button" onClick={() => onSource(issue.section_id!, issue.quote)}>Sumber terkait · {issue.section_id}{issue.quote ? ' · buka kutipan' : ''}</button>}
        {issue.quote && <Quote value={issue.quote} />}
        {issue.resolved_at && <small className="history-note">Selesai oleh {issue.resolved_by ?? 'tidak diketahui'} · {formatTime(issue.resolved_at)} · {issue.resolution_note ?? 'Catatan tidak tersedia'}</small>}
      </div>{!issue.resolved_at && <div className="item-actions"><button type="button" className="quiet-button" disabled={busy} onClick={() => setResolving(issue)}>Selesaikan</button>
        {issue.section_id && <button type="button" className="quiet-button" disabled={busy} onClick={() => setManual(issue)}>Tambah rule manual dari kutipan</button>}</div>}</div></li>)}</ul>
    </section>)}
    {!issues.length && <p className="empty">{showResolved ? 'Belum ada issue selesai.' : 'Tidak ada issue terbuka.'}</p>}
    {resolving && <IssueResolution issue={resolving} versionId={data.version.id} busy={busy} act={act} onClose={() => setResolving(undefined)} />}
    {manual && <ManualRule data={data} issue={manual} versionId={data.version.id} busy={busy} act={act} onClose={() => setManual(undefined)} />}
  </div>;
}

function SummaryTab({ data, lastRun, busy, act, onTab }: {
  data: ReviewV3Data; lastRun?: CompileRunSummary; busy: boolean;
  act: (task: () => Promise<unknown>, message: string) => void; onTab: (tab: Tab) => void;
}) {
  const [confirmed, setConfirmed] = useState(false);
  const [revokeNote, setRevokeNote] = useState('');
  const [activateOpen, setActivateOpen] = useState(false);
  const [activationError, setActivationError] = useState('');
  const counts = ruleStatuses.map((status) => ({ status, count: data.rules.filter((rule) => rule.review_status === status).length }));
  useEffect(() => { if (!data.attestation.exists || data.attestation.stale) setConfirmed(false); }, [data.attestation.exists, data.attestation.stale]);
  const blockers = data.readiness.blockers ?? [];
  const activeRules = data.rules.filter((rule) => rule.review_status !== 'REJECTED');
  const severityCounts = severities.map((severity) => ({ severity, count: activeRules.filter((rule) => rule.severity === severity).length }));
  const openIssues = data.issues.filter((issue) => !issue.resolved_at).length;
  const proposed = data.rules.filter((rule) => rule.review_status === 'PROPOSED').length;
  const stale = data.attestation.exists && data.attestation.stale;
  const attested = data.attestation.exists && !data.attestation.stale;
  const progress = data.run?.progress ?? {};
  const scan = data.run?.scan ?? {};
  const usage = data.run?.usage ?? {};
  const calls = num(usage.calls ?? progress.calls);
  const started = lastRun?.started_at ?? lastRun?.created_at;
  const elapsedSeconds = elapsed(started);
  const runDuration = lastRun?.finished_at && started ? Math.max(0, Math.floor((new Date(lastRun.finished_at).getTime() - new Date(started).getTime()) / 1000)) : elapsedSeconds;
  return <div className="v3-summary">
    <section className="v3-card"><h3>Status versi dan compiler</h3><Stepper status={data.version.lifecycle_status} />
      <p>Strategi: <strong>FULL_DOCUMENT_V3</strong>{lastRun?.compiler_strategy && ` · run #${lastRun.id}`}</p>
      {data.run && <dl className="source-meta">
        <div><dt>Status run</dt><dd>{data.run.status}</dd></div><div><dt>Tahap</dt><dd>{data.run.progress?.v3_stage ? text(data.run.progress.v3_stage) : data.run.stage ? stages[data.run.stage] ?? data.run.stage : '—'}</dd></div>
        <div><dt>Model</dt><dd>{data.run.model_id ?? (text(scan.model) || '—')}</dd></div><div><dt>Jumlah call</dt><dd>{calls}</dd></div><div><dt>Durasi</dt><dd>{durationLabel(runDuration)}</dd></div>
        <div><dt>Scan complete</dt><dd>{scan.complete == null ? '—' : scan.complete ? 'Ya' : 'Tidak'}</dd></div>
        <div><dt>Scan truncated</dt><dd>{scan.truncated == null ? '—' : scan.truncated ? 'Ya' : 'Tidak'}</dd></div>
        <div><dt>Scan salvaged</dt><dd>{scan.salvaged == null ? '—' : text(scan.salvaged)}</dd></div>
        <div><dt>Read timeout</dt><dd>{scan.read_timeout_seconds == null ? '—' : `${text(scan.read_timeout_seconds)} detik`}</dd></div>
      </dl>}
      {!data.run && <p className="muted">Run V3 belum tersedia.</p>}
      {data.run?.status === 'FAILED' && <p role="alert" className="notice error">{data.run.error_summary ?? 'Compile gagal.'} Versi kembali ke DRAFT; tidak ada rule tersimpan.</p>}
    </section>
    <section className="v3-card"><h3>Review dan readiness</h3><ul className="v3-counts">{counts.map(({ status, count }) => <li key={status}><span>{statusLabels[status]}</span><strong>{count}</strong></li>)}</ul>
      <p>{openIssues} issue terbuka dari {data.issues.length} total. {proposed} rule PROPOSED.</p>
      <h4>Blocker dari readiness server ({blockers.length})</h4>
      {!blockers.length ? <p className="notice">Tidak ada blocker yang dikembalikan readiness.</p> : <ul className="outline-results">{blockers.map((item, index) => {
        const code = typeof item === 'string' ? item : item.code ?? 'BLOCKER_TIDAK_DIKETAHUI';
        const label = blockerLabels[code] ?? code;
        const target: Tab = code.includes('ISSUE') ? 'issues' : code.includes('SOURCE') || code.includes('CRITERIA') || code.includes('VALIDATOR') || code.includes('RULE') ? 'rules' : 'summary';
        return <li key={`${code}-${index}`}><div><strong>{label}</strong><small>Kode: {code}{typeof item === 'object' && item.message ? ` · ${text(item.message)}` : ''}</small></div>
          {target !== 'summary' && <button type="button" className="text-button" onClick={() => onTab(target)}>Ke tab {target === 'issues' ? 'Perlu keputusan' : 'Rules'}</button>}</li>;
      })}</ul>}
    </section>
    <section className="v3-card"><h3>Attestation dokumen</h3>
      <p>Syarat: tidak ada issue terbuka dan tidak ada rule PROPOSED; readiness server tetap menjadi pemeriksaan otoritatif.</p>
      {stale ? <p className="notice error">Review berubah setelah attestation; lakukan attest ulang.</p> : attested ? <p className="notice">SAH · oleh {data.attestation.actor ?? '—'} · {formatTime(data.attestation.created_at)}</p> : <p className="muted">BELUM ada attestation aktif.</p>}
      {!attested && <label className="v3-check"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />Saya telah membaca dokumen sumber secara lengkap dan meninjau seluruh rule</label>}
      <div className="action-row">{!attested && <button type="button" className="primary" disabled={busy || !confirmed || blockers.length > 0}
        onClick={() => act(() => attestV3(data.version.id), 'Attestation tercatat.')}>{stale ? 'Attest ulang' : 'Attest'}</button>}
        {attested && <><input aria-label="Catatan pencabutan attestation" placeholder="Catatan pencabutan (min. 5 karakter)" value={revokeNote} maxLength={1000} onChange={(event) => setRevokeNote(event.target.value)} />
          <button type="button" className="quiet-button" disabled={busy || revokeNote.trim().length < 5} onClick={() => act(() => revokeAttestV3(data.version.id, revokeNote.trim()), 'Attestation dicabut.')}>Cabut attestation</button>
          <label className="v3-check"><input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />Saya telah membaca dokumen sumber secara lengkap dan meninjau seluruh rule</label>
          <button type="button" className="quiet-button" disabled={busy || !confirmed || blockers.length > 0} onClick={() => act(() => attestV3(data.version.id), 'Attestation diperbarui.')}>Attest ulang</button></>}
      </div>
      <p className="muted">Tombol mengikuti blocker yang dikembalikan server; server tetap memvalidasi semua guard.</p>
    </section>
    <section className="v3-card"><h3>Aktivasi</h3><p>{activeRules.length} rule non-REJECTED akan terikat pada versi aktif.</p>
      <ul className="v3-counts">{severityCounts.map((item) => <li key={item.severity}><span>{item.severity}</span><strong>{item.count}</strong></li>)}</ul>
      <button type="button" className="primary" disabled={busy || blockers.length > 0 || data.version.lifecycle_status !== 'IN_REVIEW'} onClick={() => { setActivationError(''); setActivateOpen(true); }}>Aktivasi</button>
      {activationError && <p role="alert" className="notice error">{activationError}</p>}
      {activateOpen && <Modal title="Konfirmasi aktivasi" onClose={() => setActivateOpen(false)}>
        <p>Versi ini akan diaktifkan dengan {activeRules.length} rule yang tidak ditolak. Aktivasi tidak berjalan otomatis. Jika ada versi ACTIVE sebelumnya, server menggantinya dengan status DEACTIVATED (SUPERSEDED).</p>
        <ul className="v3-counts">{severityCounts.map((item) => <li key={item.severity}><span>{item.severity}</span><strong>{item.count}</strong></li>)}</ul>
        <h4>Rule yang akan berlaku</h4>
        {activeRules.length ? <ul className="outline-results">{activeRules.map((rule) => <li key={rule.rule_id}><div><strong>{rule.rule_id}</strong><small>{rule.requirement}</small></div>
          <span>{rule.severity ?? 'Severity kosong'} · Mandatory {rule.mandatory == null ? 'belum diisi' : rule.mandatory ? 'Ya' : 'Tidak'}</span></li>)}</ul>
          : <p className="muted">Tidak ada rule non-REJECTED.</p>}
        <p>Server tetap memeriksa readiness dan blocker pada saat aktivasi.</p>
        <button type="button" className="primary" disabled={busy} onClick={() => {
          setActivateOpen(false);
          act(() => activateVersion(data.version.id).catch((error: unknown) => { setActivationError(messageOf(error)); throw error; }), 'Versi diaktifkan.');
        }}>Konfirmasi aktivasi</button>
      </Modal>}
    </section>
  </div>;
}

function HistoryTab({ data }: { data: ReviewV3Data }) {
  const ruleMap = new Map(data.rules.map((rule) => [rule.id, rule.rule_id]));
  const events = [...data.events].sort((a, b) => new Date(a.created_at).getTime() - new Date(b.created_at).getTime() || a.id - b.id);
  return <div><h3>Riwayat event review</h3>{!events.length ? <p className="empty">Belum ada event review.</p> : <ol className="v3-timeline">{events.map((event) => {
    const after = event.after_state ?? {};
    const changes = Object.keys(after).filter((key) => key !== 'note' && key !== 'event_type').map((key) => `${key}: ${text(after[key])}`).join(' · ');
    const ruleId = event.policy_rule_id == null ? undefined : ruleMap.get(event.policy_rule_id);
    return <li key={event.id}><strong>{eventLabels[event.event_type] ?? event.event_type}</strong>
      <small>{event.actor} · {formatTime(event.created_at)}{ruleId ? ` · ${ruleId}` : ''}{event.unresolved_item_id ? ` · issue #${event.unresolved_item_id}` : ''}</small>
      {changes && <p>{changes}</p>}{typeof after.note === 'string' && <p>Catatan: {after.note}</p>}
      {typeof after.resolution_kind === 'string' && <p>Resolusi: {resolutionLabels[after.resolution_kind] ?? after.resolution_kind}</p>}
    </li>;
  })}</ol>}</div>;
}

export function PolicyReviewV3({ version, onChanged, onNavigateVersion }: {
  version: PolicyVersionSummary; onChanged: () => void; onNavigateVersion: (versionId: number) => void;
}) {
  const versionId = version.id;
  const [data, setData] = useState<ReviewV3Data>();
  const [lastRun, setLastRun] = useState<CompileRunSummary>();
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<Tab>('summary');
  const [strategyChoice, setStrategyChoice] = useState<CompilerStrategy | ''>('');
  const [sourceTarget, setSourceTarget] = useState<{ section_id: string; quote?: string | null }>();
  const [sourceJump, setSourceJump] = useState(0);
  const [recompileDialog, setRecompileDialog] = useState(false);
  const loading = useRef(false);
  const live = useRef(false);
  const busyLock = useRef(false);
  const requestController = useRef<AbortController | undefined>(undefined);
  const load = useCallback(async (force = false) => {
    if (!live.current) return;
    if (loading.current && !force) return;
    if (force && requestController.current) requestController.current.abort();
    if (force) loading.current = false;
    loading.current = true;
    const controller = new AbortController();
    requestController.current = controller;
    try {
      const [review, runs] = await Promise.all([getReviewV3(versionId, controller.signal), getCompileRuns(versionId, controller.signal)]);
      if (!controller.signal.aborted && live.current) { setData(review); setLastRun(runs[0]); setError(''); }
    } catch (failure) {
      if (!controller.signal.aborted && live.current) setError(messageOf(failure));
    } finally {
      if (requestController.current === controller) { requestController.current = undefined; loading.current = false; }
    }
  }, [versionId]);
  useEffect(() => {
    setData(undefined); setLastRun(undefined); setError(''); setNotice('');
    live.current = true; void load();
    return () => { live.current = false; requestController.current?.abort(); requestController.current = undefined; loading.current = false; };
  }, [load]);
  const compiling = data?.version.lifecycle_status === 'COMPILING';
  useEffect(() => {
    if (!compiling) return;
    const timer = window.setInterval(() => { void load(); }, 3000);
    return () => window.clearInterval(timer);
  }, [compiling, load]);
  useEffect(() => { if (tab !== 'source' || !sourceTarget) return; setSourceJump((n) => n + 1); }, [tab, sourceTarget]);

  function act(task: () => Promise<unknown>, message: string) {
    if (busyLock.current) return;
    busyLock.current = true;
    setBusy(true); setError(''); setNotice('');
    task().then(async (result) => {
      const extra = result && typeof result === 'object' && 'notice' in result ? String((result as { notice: unknown }).notice) : '';
      if (message && live.current) setNotice(extra || message);
      if (result && typeof result === 'object' && 'new_version_id' in result && typeof (result as { new_version_id?: unknown }).new_version_id === 'number') {
        const newId = (result as { new_version_id: number }).new_version_id;
        setNotice(`Versi baru ${newId} dibuat; versi lama tidak berubah.`);
        onChanged(); onNavigateVersion(newId); return;
      }
      await load(true); onChanged();
    }).catch((failure) => { if (live.current) setError(messageOf(failure)); }).finally(() => {
      busyLock.current = false;
      if (live.current) setBusy(false);
    });
  }
  async function startCompile() {
    if (busyLock.current) return;
    busyLock.current = true; setBusy(true); setError(''); setNotice('');
    try {
      await compileVersion(versionId, strategyChoice || undefined);
      if (live.current) setNotice('Compile dimulai.');
      await load(true);
      onChanged();
    } catch (failure) { if (live.current) setError(messageOf(failure)); }
    finally { busyLock.current = false; if (live.current) setBusy(false); }
  }
  const showSource = useCallback((section: string, quote?: string | null) => {
    setSourceTarget({ section_id: section, quote }); setTab('source');
  }, []);

  if (!data) return error ? <p role="alert" className="notice error">{error}<button type="button" className="quiet-button" onClick={() => void load(true)}>Coba lagi</button></p>
    : <p role="status" className="empty">Memuat review FULL_DOCUMENT_V3…</p>;
  const tabs: [Tab, string][] = [['summary', 'Ringkasan'], ['rules', `Rules (${data.rules.length})`],
    ['issues', `Perlu keputusan (${data.issues.filter((item) => !item.resolved_at).length})`], ['source', 'Dokumen sumber'], ['history', 'Riwayat']];
  const runProgress = data.run?.progress ?? {};
  const seconds = elapsed(lastRun?.started_at ?? lastRun?.created_at);
  return <div className="workbench v3-workbench">
    <div className="v3-header"><div><h2>Review FULL_DOCUMENT_V3</h2><p>Versi v{data.version.version_no} · strategi FULL_DOCUMENT_V3</p></div>
      {data.attestation.exists && <span className={`badge ${data.attestation.stale ? 'finding' : ''}`}>{data.attestation.stale ? 'Attestation USANG' : 'Attestation SAH'}</span>}
      {data.version.lifecycle_status === 'IN_REVIEW' && <button type="button" className="quiet-button" disabled={busy} onClick={() => setTab('summary')}>Ringkasan / Attest / Aktivasi</button>}
    </div>
    {error && <p role="alert" className="notice error">{error}</p>}{notice && <p role="status" className="notice">{notice}</p>}
    {data.version.lifecycle_status === 'DRAFT' && <div className="action-row">
      <label>Strategi compile<select value={strategyChoice} onChange={(event) => setStrategyChoice(event.target.value as CompilerStrategy | '')}>
        <option value="">Ikuti pengaturan server</option><option value="LEGACY">Lama (LEGACY)</option><option value="FULL_DOCUMENT_V3">Dokumen utuh (FULL_DOCUMENT_V3)</option>
      </select></label>
      <button type="button" className="primary" disabled={busy} onClick={startCompile}>Compile</button>
      {data.run?.status === 'FAILED' && <span className="notice error">Compile gagal: {data.run.error_summary ?? 'Tidak ada ringkasan error.'} Versi kembali ke DRAFT; tidak ada rule tersimpan. Periksa sumber lalu compile lagi.</span>}
    </div>}
    {compiling && data.run && <div className="notice" role="status">Run #{data.run.id}: {runProgress.v3_stage ? text(runProgress.v3_stage) : data.run.stage ? stages[data.run.stage] ?? data.run.stage : 'menunggu giliran'} · berjalan {durationLabel(seconds)}.
      <button type="button" className="quiet-button" disabled={busy} onClick={() => act(() => cancelRun(data.run!.id), 'Permintaan pembatalan dikirim.')}>Batalkan</button>
    </div>}
    {data.version.lifecycle_status === 'IN_REVIEW' && <div className="action-row">
      <button type="button" className="quiet-button" disabled={busy} onClick={() => setRecompileDialog(true)}>Compile ulang (membuat versi baru)</button>
      {recompileDialog && <Modal title="Compile ulang pada versi baru" onClose={() => setRecompileDialog(false)}>
        <p>Server membuat versi DRAFT baru dengan snapshot yang sama. Versi review ini tidak berubah dan tetap menyimpan seluruh rule, issue, serta event.</p>
        <button type="button" className="primary" disabled={busy} onClick={() => {
          setRecompileDialog(false);
          act(() => recompileVersion(versionId), 'Compile ulang dimulai pada versi baru.');
        }}>Buat versi baru dan compile</button>
      </Modal>}
    </div>}
    {lastRun?.status === 'FAILED' && data.version.lifecycle_status === 'DRAFT' && data.run?.error_summary && <p className="notice error">{data.run.error_summary} Saran: versi kembali ke DRAFT, tidak ada rule tersimpan. Tinjau sumber dan mulai compile lagi.</p>}
    {data.version.lifecycle_status === 'ACTIVE' && <p className="notice">Versi aktif sejak {formatTime(data.version.effective_from)}.</p>}
    <div className="tab-row" role="tablist" aria-label="Tab review FULL_DOCUMENT_V3">{tabs.map(([id, label]) => <button key={id} type="button" role="tab" aria-selected={tab === id}
      className={`quiet-button${tab === id ? ' active' : ''}`} onClick={() => setTab(id)}>{label}</button>)}</div>
    {tab === 'summary' && <SummaryTab data={data} lastRun={lastRun} busy={busy} act={act} onTab={setTab} />}
    {tab === 'rules' && <RulesTab data={data} busy={busy} act={act} onSource={showSource} />}
    {tab === 'issues' && <IssuesTab data={data} busy={busy} act={act} onSource={showSource} />}
    {tab === 'source' && <V3Source key={`${sourceJump}`} data={data} target={sourceTarget} onTargetSeen={() => setSourceTarget(undefined)} />}
    {tab === 'history' && <HistoryTab data={data} />}
  </div>;
}

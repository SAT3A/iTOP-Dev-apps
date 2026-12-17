import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import {
  activateVersion, addManualRule, addNotRequirement, bulkReview, cancelRun, checkSource, compileVersion,
  deactivateVersion, decideNotRequirement, decideRule, discardVersion, evaluationTypes, getCatalog, getPolicySource,
  getCompileRuns, getPolicyVersions, getReview, lifecycleLabels, lifecycleSteps, notRequirementReasons, obligations, patchRule,
  recompileVersion, resolveUnresolved, severities, subjects,
} from './api';
import type {
  CompilerStrategy, Lifecycle, PolicyCatalog, PolicySource, PolicySummary, PolicyVersionSummary, ReviewData, ReviewStatus, RuleRow,
  UncoveredRow,
} from './api';
import type { BasisEntry } from './api';
import { PolicyReviewV3 } from './PolicyReviewV3';

const clock = new Intl.DateTimeFormat('id-ID', { dateStyle: 'medium', timeStyle: 'short', timeZone: 'Asia/Jakarta' });

export function formatTime(value?: string | null) {
  const date = value ? new Date(value) : null;
  return date && !Number.isNaN(date.getTime()) ? `${clock.format(date)} WIB` : '–';
}

export const messageOf = (error: unknown) => error instanceof Error ? error.message : 'Terjadi kesalahan.';

const statusText: Record<ReviewStatus, string> = {
  PROPOSED: 'Usulan', APPROVED: 'Disetujui', EDITED: 'Diedit', REJECTED: 'Ditolak',
};
const stageText: Record<string, string> = {
  SPLIT: 'Memecah section', MAP: 'Membuat peta dokumen', EXTRACT: 'Mengusulkan rule',
  VALIDATE: 'Memvalidasi kutipan dan coverage', OMISSION_CHECK: 'Mencari requirement yang terlewat',
};

function Stepper({ status }: { status: Lifecycle }) {
  const current = lifecycleSteps.indexOf(status);
  return <ol className="lifecycle" aria-label={`Siklus versi, saat ini ${lifecycleLabels[status]}`}>
    {lifecycleSteps.map((step, index) => <li key={step}
      className={index < current ? 'done' : index === current ? 'current' : undefined}
      aria-current={index === current ? 'step' : undefined}>{lifecycleLabels[step]}</li>)}
  </ol>;
}

// ---------------------------------------------------------------- source preview

function SourcePreview({ versionId }: { versionId: number }) {
  const [source, setSource] = useState<PolicySource>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    setSource(undefined);
    setError('');
    getPolicySource(versionId, controller.signal).then((item) => {
      if (!controller.signal.aborted) setSource(item);
    }).catch(() => {
      if (!controller.signal.aborted) setError('Sumber policy tidak bisa dimuat.');
    });
    return () => controller.abort();
  }, [versionId]);
  if (error) return <p role="alert" className="notice error">{error}</p>;
  if (!source) return <p role="status" className="empty">Memuat sumber…</p>;
  const meta = source.source_meta;
  return <div className="source-view">
    <dl className="source-meta">
      <div><dt>Sumber</dt><dd>Outline{meta.url ? ` · ${meta.url}` : ''}</dd></div>
      <div><dt>ID dokumen</dt><dd>{meta.document_id}</dd></div>
      <div><dt>Diperbarui di Outline</dt><dd>{formatTime(meta.outline_updated_at)}</dd></div>
      <div><dt>Diambil</dt><dd>{formatTime(meta.fetched_at)}</dd></div>
      <div><dt>Ukuran</dt><dd>{source.line_count.toLocaleString('id-ID')} baris · {source.char_count.toLocaleString('id-ID')} karakter</dd></div>
      <div><dt>Hash sumber</dt><dd><code>{source.source_hash?.slice(0, 16)}…</code></dd></div>
    </dl>
    {(meta.image_refs?.length ?? 0) > 0 && <p className="notice">{meta.image_refs?.length} gambar di dokumen ini belum diproses.</p>}
    <pre className="md-preview" tabIndex={0} aria-label="Preview Markdown">{source.preview}</pre>
    {source.preview_truncated && <p className="muted">… (dipotong; Markdown lengkap tersimpan di Auditor)</p>}
  </div>;
}

// ------------------------------------------------------------------ rule editor

const lines = (text: string) => text.split('\n').map((line) => line.trim()).filter(Boolean);

const relationText: Record<string, string> = {
  heading: 'Heading', parent_list_intro: 'Pengantar daftar', parent_item: 'Butir induk', table_header: 'Header tabel',
  section_intro: 'Pengantar section', context: 'Konteks',
};
const roleText = { PRIMARY: 'Utama', INHERITED: 'Diwariskan', SUPPORT: 'Pendukung' } as const;

function basisLabel(entry: BasisEntry) {
  const parts: string[] = [roleText[entry.role] ?? entry.role];
  if (entry.relation) parts.push(relationText[entry.relation] ?? entry.relation);
  if (entry.distance !== null) parts.push(`jarak ${entry.distance}`);
  return parts.join(' · ');
}

function basisPlace(entry: BasisEntry) {
  const lines = entry.line_start === null ? '' : entry.line_end !== null && entry.line_end !== entry.line_start
    ? ` · baris ${entry.line_start}–${entry.line_end}` : ` · baris ${entry.line_start}`;
  const note = entry.role === 'INHERITED' && entry.cited === false ? ' · tidak dikutip model, memuat kata kewajiban' : '';
  return `${entry.unit}${lines}${note}`;
}

/** "Dasar kewajiban": the rule's own unit, then what it inherits (nearest first). All text is plain text: it is policy source, not trusted markup. */
function BasisPanel({ rule }: { rule: RuleRow }) {
  const basis = rule.basis ?? [];
  if (basis.length === 0) return null;
  return <section className="basis" aria-label={`Dasar kewajiban ${rule.rule_id}`}>
    <h4>Dasar kewajiban</h4>
    {rule.basis_status === 'source_changed' && <p className="notice">Sumber berubah sejak kompilasi, jadi teks unit tidak ditampilkan.</p>}
    <ol className="basis-list">{basis.map((entry) => <li key={`${entry.role}-${entry.unit}`}>
      <strong>{basisLabel(entry)}</strong>
      <small className="history-note">{basisPlace(entry)}</small>
      {entry.text !== null ? <q>{entry.text}{entry.text_truncated ? '…' : ''}</q> : <span className="muted"> (teks tidak tersedia)</span>}
      {entry.anchor && <small className="history-note">Anchor: <q>{entry.anchor}</q></small>}
    </li>)}</ol>
  </section>;
}

function RuleEditor({ rule, catalog, onSave, onClose }: {
  rule: RuleRow; catalog?: PolicyCatalog; onSave: (changes: Record<string, unknown>) => void; onClose: () => void;
}) {
  const [form, setForm] = useState({
    requirement: rule.requirement, obligation: rule.obligation, subject: rule.subject,
    evaluation_type: rule.evaluation_type, validator_name: rule.validator_name ?? '',
    validator_params: JSON.stringify(rule.validator_params ?? {}),
    severity: rule.severity ?? '', mandatory: rule.mandatory === null ? '' : String(rule.mandatory),
    weight: String(rule.weight), pass: rule.criteria.pass_when.join('\n'), fail: rule.criteria.fail_when.join('\n'),
    unknown: rule.criteria.unknown_when.join('\n'), evidence: rule.evidence_sources.join(', '),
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
    if (form.evaluation_type !== rule.evaluation_type || validator !== (rule.validator_name ?? '')
      || JSON.stringify(params) !== JSON.stringify(rule.validator_params ?? {})) {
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
    const evidence = form.evidence.split(',').map((item) => item.trim()).filter(Boolean);
    if (JSON.stringify(evidence) !== JSON.stringify(rule.evidence_sources)) changes.evidence_sources = evidence;
    if (Object.keys(changes).length === 0) {
      setError('Tidak ada yang berubah.');
      return;
    }
    onSave(changes);
  }

  const options = (values: readonly string[]) => values.map((value) => <option key={value} value={value}>{value}</option>);
  return <form className="rule-editor" onSubmit={submit}>
    <p className="muted">Kutipan sumber (baris {rule.line_start}–{rule.line_end}): <q>{rule.source_quote}</q></p>
    <label>Requirement<textarea value={form.requirement} rows={2} onChange={(e) => set('requirement', e.target.value)} /></label>
    <div className="rule-grid">
      <label>Kewajiban<select value={form.obligation} onChange={(e) => set('obligation', e.target.value)}>{options(obligations)}</select></label>
      <label>Objek yang dinilai<select value={form.subject} onChange={(e) => set('subject', e.target.value)}>{options(subjects)}</select></label>
      <label>Tipe evaluasi<select value={form.evaluation_type} onChange={(e) => set('evaluation_type', e.target.value)}>{options(evaluationTypes)}</select></label>
      <label>Validator
        <select value={form.validator_name} disabled={form.evaluation_type === 'SEMANTIC'} onChange={(e) => set('validator_name', e.target.value)}>
          <option value="">(belum ada: NEEDS_VALIDATOR)</option>
          {(catalog?.validators ?? []).map((item) => <option key={item.name} value={item.name}>{item.name}</option>)}
        </select>
      </label>
      <label>Severity<select value={form.severity} onChange={(e) => set('severity', e.target.value)}><option value="">(kosong)</option>{options(severities)}</select></label>
      <label>Mandatory<select value={form.mandatory} onChange={(e) => set('mandatory', e.target.value)}>
        <option value="">(kosong)</option><option value="true">Ya</option><option value="false">Tidak</option></select></label>
      <label>Weight<input type="number" min={1} value={form.weight} onChange={(e) => set('weight', e.target.value)} /></label>
    </div>
    {form.evaluation_type !== 'SEMANTIC' && form.validator_name && <label>Parameter validator (JSON)
      <input value={form.validator_params} onChange={(e) => set('validator_params', e.target.value)} /></label>}
    <label>Evidence yang dipakai (pisahkan koma)<input value={form.evidence} onChange={(e) => set('evidence', e.target.value)} /></label>
    <div className="rule-grid">
      <label>PASS jika (satu per baris)<textarea rows={3} value={form.pass} onChange={(e) => set('pass', e.target.value)} /></label>
      <label>FAIL jika<textarea rows={3} value={form.fail} onChange={(e) => set('fail', e.target.value)} /></label>
      <label>UNKNOWN jika<textarea rows={3} value={form.unknown} onChange={(e) => set('unknown', e.target.value)} /></label>
    </div>
    {rule.applicability.unmapped_scope && rule.applicability.unmapped_scope.length > 0 &&
      <p className="notice">Syarat berlaku belum terpetakan: {rule.applicability.unmapped_scope.join('; ')}</p>}
    {rule.ambiguities.length > 0 && <p className="muted">Catatan: {rule.ambiguities.join(' · ')}</p>}
    {error && <p role="alert" className="notice error">{error}</p>}
    <div className="rule-actions">
      <button type="submit" className="primary">Simpan perubahan</button>
      <button type="button" className="quiet-button" onClick={onClose}>Tutup</button>
    </div>
  </form>;
}

// ---------------------------------------------------------------------- tables

function RulesTable({ data, catalog, editable, act }: {
  data: ReviewData; catalog?: PolicyCatalog; editable: boolean; act: (task: () => Promise<unknown>, message: string) => void;
}) {
  const [selected, setSelected] = useState<number[]>([]);
  const [open, setOpen] = useState<number>();
  const [filter, setFilter] = useState<'ALL' | ReviewStatus>('ALL');
  const [bulkSeverity, setBulkSeverity] = useState('');
  const [bulkMandatory, setBulkMandatory] = useState('');
  const versionId = data.version.id;
  const rules = useMemo(() => data.rules.filter((rule) => filter === 'ALL' || rule.review_status === filter), [data.rules, filter]);
  const toggle = (id: number) => setSelected((current) => current.includes(id) ? current.filter((item) => item !== id) : [...current, id]);

  function bulk(body: Record<string, unknown>, message: string) {
    act(() => bulkReview(versionId, { rule_ids: selected, ...body }), message);
    setSelected([]);
  }

  return <div>
    <div className="rule-toolbar">
      <label>Tampilkan
        <select value={filter} onChange={(e) => setFilter(e.target.value as 'ALL' | ReviewStatus)}>
          <option value="ALL">Semua ({data.rules.length})</option>
          {(Object.keys(statusText) as ReviewStatus[]).map((status) =>
            <option key={status} value={status}>{statusText[status]} ({data.rules.filter((r) => r.review_status === status).length})</option>)}
        </select>
      </label>
      {editable && <>
        <button type="button" className="quiet-button" onClick={() => setSelected(rules.map((rule) => rule.id))}>Pilih yang tampil</button>
        <button type="button" className="quiet-button" disabled={selected.length === 0} onClick={() => setSelected([])}>Kosongkan</button>
      </>}
    </div>
    {editable && selected.length > 0 && <div className="bulk-bar" role="group" aria-label="Aksi massal">
      <strong>{selected.length} rule dipilih</strong>
      <button type="button" className="quiet-button" onClick={() => bulk({ decision: 'APPROVED' }, 'Rule disetujui.')}>Setujui</button>
      <button type="button" className="quiet-button" onClick={() => bulk({ decision: 'REJECTED' }, 'Rule ditolak.')}>Tolak</button>
      <select aria-label="Severity massal" value={bulkSeverity} onChange={(e) => setBulkSeverity(e.target.value)}>
        <option value="">Severity…</option>{severities.map((item) => <option key={item}>{item}</option>)}</select>
      <select aria-label="Mandatory massal" value={bulkMandatory} onChange={(e) => setBulkMandatory(e.target.value)}>
        <option value="">Mandatory…</option><option value="true">Ya</option><option value="false">Tidak</option></select>
      <button type="button" className="quiet-button" disabled={!bulkSeverity && !bulkMandatory}
        onClick={() => bulk({ ...(bulkSeverity ? { severity: bulkSeverity } : {}), ...(bulkMandatory ? { mandatory: bulkMandatory === 'true' } : {}) }, 'Severity dan mandatory diisi.')}>Terapkan</button>
    </div>}
    {rules.length === 0 ? <p className="empty">Tidak ada rule.</p> : <div className="history-scroll" tabIndex={0} aria-label="Daftar rule">
      <table className="history-table rules-table">
        <thead><tr>{editable && <th aria-label="Pilih" />}<th>Rule</th><th>Requirement</th><th>Tipe</th><th>Kewajiban</th><th>Severity</th><th>Mandatory</th><th>Status</th><th>Aksi</th></tr></thead>
        <tbody>{rules.map((rule) => <Fragment key={rule.id}>
          <tr className={rule.review_status === 'REJECTED' ? 'rejected' : undefined}>
            {editable && <td><input type="checkbox" aria-label={`Pilih ${rule.rule_id}`} checked={selected.includes(rule.id)} onChange={() => toggle(rule.id)} /></td>}
            <td><strong>{rule.rule_id}</strong><small className="history-note">{rule.section_id} · baris {rule.line_start}{rule.created_by_admin ? ' · manual' : ''}</small></td>
            <td>{rule.requirement}{rule.additional_source_count > 0 && <small className="history-note">+{rule.additional_source_count} sumber duplikat</small>}</td>
            <td>{rule.evaluation_type}{rule.needs_validator && <small className="history-note">butuh validator</small>}{rule.validator_name && <small className="history-note">{rule.validator_name}</small>}</td>
            <td>{rule.obligation}</td><td>{rule.severity ?? '–'}</td>
            <td>{rule.mandatory === null ? '–' : rule.mandatory ? 'Ya' : 'Tidak'}</td>
            <td><span className={`badge ${rule.review_status === 'PROPOSED' ? 'finding' : ''}`}>{statusText[rule.review_status]}</span></td>
            <td>
              <button type="button" className="text-button" onClick={() => setOpen(open === rule.id ? undefined : rule.id)}>{open === rule.id ? 'Tutup' : editable ? 'Edit' : 'Lihat'}</button>
              {editable && rule.review_status === 'PROPOSED' && <button type="button" className="text-button" onClick={() => act(() => decideRule(rule.id, 'APPROVED'), `${rule.rule_id} disetujui.`)}>Setujui</button>}
              {editable && rule.review_status !== 'REJECTED' && <button type="button" className="text-button" onClick={() => act(() => decideRule(rule.id, 'REJECTED'), `${rule.rule_id} ditolak.`)}>Tolak</button>}
              {editable && rule.review_status !== 'PROPOSED' && <button type="button" className="text-button" onClick={() => act(() => decideRule(rule.id, 'PROPOSED'), `${rule.rule_id} dikembalikan ke usulan.`)}>Buka kembali</button>}
            </td>
          </tr>
          {open === rule.id && <tr><td colSpan={editable ? 9 : 8}>
            {editable ? <RuleEditor rule={rule} catalog={catalog} onClose={() => setOpen(undefined)}
              onSave={(changes) => { act(() => patchRule(rule.id, changes), `${rule.rule_id} disimpan.`); setOpen(undefined); }} />
              : <p className="muted">Kutipan: <q>{rule.source_quote}</q></p>}
            <BasisPanel rule={rule} />
          </td></tr>}
        </Fragment>)}</tbody>
      </table>
    </div>}
  </div>;
}

function ManualRuleForm({ passage, versionId, act, onClose }: {
  passage: UncoveredRow; versionId: number; act: (task: () => Promise<unknown>, message: string) => void; onClose: () => void;
}) {
  const [requirement, setRequirement] = useState(passage.text.slice(0, 500));
  const [obligation, setObligation] = useState('MUST');
  const [severity, setSeverity] = useState('');
  return <div className="rule-editor">
    <label>Requirement<textarea rows={2} value={requirement} onChange={(e) => setRequirement(e.target.value)} /></label>
    <div className="rule-grid">
      <label>Kewajiban<select value={obligation} onChange={(e) => setObligation(e.target.value)}>{obligations.map((o) => <option key={o}>{o}</option>)}</select></label>
      <label>Severity<select value={severity} onChange={(e) => setSeverity(e.target.value)}><option value="">(kosong)</option>{severities.map((o) => <option key={o}>{o}</option>)}</select></label>
    </div>
    <p className="muted">Tipe SEMANTIC dengan kriteria dasar. Bisa diedit setelah dibuat.</p>
    <div className="rule-actions">
      <button type="button" className="primary" onClick={() => {
        act(() => addManualRule(versionId, {
          section_id: passage.section_id, quote: passage.text.slice(0, 2000), requirement, obligation,
          ...(severity ? { severity } : {}),
          criteria: { pass_when: [`Ticket memenuhi: ${requirement.slice(0, 200)}`], fail_when: [`Ticket tidak memenuhi: ${requirement.slice(0, 200)}`], unknown_when: [] },
        }), 'Rule manual ditambahkan.');
        onClose();
      }}>Buat rule</button>
      <button type="button" className="quiet-button" onClick={onClose}>Batal</button>
    </div>
  </div>;
}

function Uncovered({ data, act }: { data: ReviewData; act: (task: () => Promise<unknown>, message: string) => void }) {
  const [open, setOpen] = useState<number>();
  const [reason, setReason] = useState<string>('OTHER');
  if (data.uncovered.length === 0) return <p className="empty">Semua teks sumber sudah tercakup.</p>;
  return <ul className="outline-results" aria-label="Teks yang belum tercakup">
    {data.uncovered.slice(0, 100).map((item, index) => <li key={`${item.section_id}-${item.line}-${index}`} className="stacked">
      <div className="item-row">
        <div><strong>{item.section_id} · baris {item.line}</strong><small>{item.text}</small></div>
        <div className="item-actions">
          <select aria-label="Alasan" value={reason} onChange={(e) => setReason(e.target.value)}>{notRequirementReasons.map((r) => <option key={r}>{r}</option>)}</select>
          <button type="button" className="quiet-button" onClick={() => act(() => addNotRequirement(data.version.id, { section_id: item.section_id, quote: item.text.slice(0, 2000), reason }), 'Ditandai bukan requirement.')}>Bukan requirement</button>
          <button type="button" className="quiet-button" onClick={() => setOpen(open === index ? undefined : index)}>Jadikan rule</button>
        </div>
      </div>
      {open === index && <ManualRuleForm passage={item} versionId={data.version.id} act={act} onClose={() => setOpen(undefined)} />}
    </li>)}
    {data.uncovered.length > 100 && <li><small>… dan {data.uncovered.length - 100} lagi. Selesaikan yang ini dulu.</small></li>}
  </ul>;
}

function NotRequirements({ data, editable, act }: { data: ReviewData; editable: boolean; act: (task: () => Promise<unknown>, message: string) => void }) {
  const [reasonFilter, setReasonFilter] = useState('NOT_AUDITABLE');
  const items = data.not_requirements.filter((item) => reasonFilter === 'ALL' || item.reason === reasonFilter);
  return <div>
    <label>Alasan<select value={reasonFilter} onChange={(e) => setReasonFilter(e.target.value)}>
      <option value="ALL">Semua ({data.not_requirements.length})</option>
      {['NOT_AUDITABLE', 'OTHER', 'DUPLICATE', 'EXAMPLE', 'DEFINITION', 'INTRODUCTION'].map((reason) =>
        <option key={reason} value={reason}>{reason} ({data.not_requirements.filter((item) => item.reason === reason).length})</option>)}
    </select></label>
    <p className="muted">Teks yang dinyatakan bukan requirement. Periksa terutama OTHER dan NOT_AUDITABLE; yang ditolak kembali muncul sebagai teks belum tercakup.</p>
    {items.length === 0 ? <p className="empty">Tidak ada.</p> : <ul className="outline-results">
      {items.slice(0, 100).map((item) => <li key={item.id}>
        <div><strong>{item.reason} · {item.section_id} · baris {item.line_start}</strong><small>{item.quote.slice(0, 240)}</small></div>
        {editable && <div className="item-actions">
          <span className="badge">{statusText[item.review_status]}</span>
          {item.review_status !== 'REJECTED' && <button type="button" className="quiet-button" onClick={() => act(() => decideNotRequirement(item.id, 'REJECTED'), 'Dikembalikan ke teks belum tercakup.')}>Ini requirement</button>}
          {item.review_status === 'PROPOSED' && <button type="button" className="quiet-button" onClick={() => act(() => decideNotRequirement(item.id, 'APPROVED'), 'Disetujui.')}>Setujui</button>}
        </div>}
      </li>)}
    </ul>}
  </div>;
}

function Unresolved({ data, editable, act }: { data: ReviewData; editable: boolean; act: (task: () => Promise<unknown>, message: string) => void }) {
  const [notes, setNotes] = useState<Record<number, string>>({});
  const open = data.unresolved.filter((item) => !item.resolved_at);
  if (data.unresolved.length === 0) return <p className="empty">Tidak ada item yang perlu diputuskan.</p>;
  return <ul className="outline-results" aria-label="Item unresolved">
    {data.unresolved.map((item) => <li key={item.id} className="stacked">
      <div className="item-row">
        <div>
          <strong>{item.kind} · {item.origin}{item.section_id ? ` · ${item.section_id}` : ''}</strong>
          <small>{item.description}</small>{item.quote && <small><q>{item.quote.slice(0, 240)}</q></small>}
          {item.resolved_at && <small>Diputuskan: {item.resolution_note}</small>}
        </div>
        {editable && !item.resolved_at && <div className="item-actions">
          <input aria-label="Catatan keputusan" placeholder="Catatan keputusan" value={notes[item.id] ?? ''} onChange={(e) => setNotes({ ...notes, [item.id]: e.target.value })} />
          <button type="button" className="quiet-button" disabled={(notes[item.id] ?? '').trim().length < 3}
            onClick={() => act(() => resolveUnresolved(item.id, notes[item.id].trim()), 'Item diputuskan.')}>Putuskan</button>
        </div>}
      </div>
    </li>)}
    {open.length === 0 && <li><small>Semua item sudah diputuskan.</small></li>}
  </ul>;
}

// ------------------------------------------------------------------- workbench

type Tab = 'rules' | 'uncovered' | 'not' | 'unresolved' | 'source';

function Workbench({ version, onChanged }: { version: PolicyVersionSummary; onChanged: () => void }) {
  const versionId = version.id;
  const [data, setData] = useState<ReviewData>();
  const [catalog, setCatalog] = useState<PolicyCatalog>();
  const [tab, setTab] = useState<Tab>('rules');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [compileStrategy, setCompileStrategy] = useState<CompilerStrategy | ''>('');

  const load = useCallback(async () => {
    try {
      setData(await getReview(versionId));
      setError('');
    } catch (failure) {
      setError(messageOf(failure));
    }
  }, [versionId]);

  useEffect(() => { setData(undefined); void load(); }, [load]);
  useEffect(() => { getCatalog().then(setCatalog).catch(() => undefined); }, []);
  const status = data?.version.lifecycle_status;
  useEffect(() => {
    if (status !== 'COMPILING') return;
    const timer = window.setInterval(() => { void load(); }, 2000);
    return () => window.clearInterval(timer);
  }, [status, load]);
  const lastStatus = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (status && lastStatus.current && lastStatus.current !== status) onChanged();
    lastStatus.current = status;
  }, [status, onChanged]);

  function act(task: () => Promise<unknown>, message: string) {
    setBusy(true);
    setNotice('');
    setError('');
    task().then(async () => { if (message) setNotice(message); await load(); onChanged(); })
      .catch((failure) => setError(messageOf(failure))).finally(() => setBusy(false));
  }
  async function startCompile() {
    if (busy) return;
    setBusy(true); setError(''); setNotice('');
    try {
      await compileVersion(versionId, compileStrategy || undefined);
      setNotice('Kompilasi dimulai.');
      await load();
      onChanged();
    } catch (failure) { setError(messageOf(failure)); }
    finally { setBusy(false); }
  }
  const confirmAct = (question: string, task: () => Promise<unknown>, message: string) => {
    if (window.confirm(question)) act(task, message);
  };

  if (!data) return error ? <p role="alert" className="notice error">{error}</p> : <p role="status" className="empty">Memuat versi…</p>;
  const editable = data.version.lifecycle_status === 'IN_REVIEW';
  const hasResults = data.rules.length > 0 || data.not_requirements.length > 0;
  const run = data.run;
  const pending = data.rules.filter((rule) => rule.review_status === 'PROPOSED').length;
  const openItems = data.unresolved.filter((item) => !item.resolved_at).length;

  return <div className="workbench">
    <Stepper status={data.version.lifecycle_status} />
    <div className="flag-row" aria-label="Flag versi">
      {data.flags.length === 0 ? <span className="muted">Tidak ada flag.</span> : data.flags.map((flag) =>
        <span key={flag.flag_type} className={`badge ${flag.blocks_activation ? 'finding' : ''}`} title={flag.blocks_activation ? 'Menghalangi aktivasi' : 'Informasi'}>{flag.label}</span>)}
    </div>
    {error && <p role="alert" className="notice error">{error}</p>}
    {notice && <p role="status" className="notice">{notice}</p>}

    {data.version.lifecycle_status === 'DRAFT' && <div className="action-row">
      <label>Strategi compile<select value={compileStrategy} onChange={(event) => setCompileStrategy(event.target.value as CompilerStrategy | '')}>
        <option value="">Ikuti pengaturan server</option><option value="LEGACY">Lama (LEGACY)</option><option value="FULL_DOCUMENT_V3">Dokumen utuh (FULL_DOCUMENT_V3)</option>
      </select></label>
      <button type="button" className="primary" disabled={busy} onClick={startCompile}>Compile</button>
      <button type="button" className="quiet-button" disabled={busy} onClick={() => confirmAct('Buang versi ini?', () => discardVersion(versionId), 'Versi dibuang.')}>Buang versi</button>
      {run?.status === 'FAILED' && <span className="notice error">Kompilasi terakhir gagal: {run.error_summary}</span>}
      {run?.status === 'CANCELLED' && <span className="muted">Kompilasi terakhir dibatalkan.</span>}
    </div>}
    {data.version.lifecycle_status === 'COMPILING' && run && <div className="notice" role="status">
      Kompilasi #{run.id} berjalan: {run.stage ? stageText[run.stage] ?? run.stage : 'menunggu giliran'}…
      {run.progress && <span className="muted"> {Array.isArray(run.progress.batch) ? `batch ${run.progress.batch[0]} dari ${run.progress.batch[1]} · ` : run.progress.batch ? `batch ${run.progress.batch} · ` : ''}{run.progress.v2_stage ? `${run.progress.v2_stage} · ` : ''}{run.progress.model} · percobaan {run.progress.attempt} · {run.progress.calls} panggilan · {run.progress.input_tokens.toLocaleString('id-ID')} token masuk, {run.progress.output_tokens.toLocaleString('id-ID')} keluar</span>}
      {run.progress && (run.progress.last_problems?.length ?? 0) > 0 && <small className="history-note">Penolakan terakhir: {run.progress.last_problems?.[0]}</small>}
      <button type="button" className="quiet-button" disabled={busy} onClick={() => act(() => cancelRun(run.id), 'Kompilasi dibatalkan.')}>Batalkan</button>
    </div>}
    {data.version.lifecycle_status === 'IN_REVIEW' && <div className="action-row">
      <button type="button" className="primary" disabled={busy || data.blocking.length > 0}
        title={data.blocking.length > 0 ? 'Masih ada flag yang menghalangi' : undefined}
        onClick={() => confirmAct('Aktifkan versi ini? Versi aktif sebelumnya akan dinonaktifkan.', () => activateVersion(versionId), 'Versi diaktifkan.')}>Setujui dan aktifkan</button>
      <button type="button" className="quiet-button" disabled={busy} onClick={() => confirmAct('Compile ulang? Semua hasil review versi ini diganti.', () => recompileVersion(versionId), 'Kompilasi ulang dimulai.')}>Compile ulang</button>
      <button type="button" className="quiet-button" disabled={busy} onClick={() => confirmAct('Buang versi ini?', () => discardVersion(versionId), 'Versi dibuang.')}>Buang versi</button>
      <span className="muted">{pending} rule belum direview · {data.uncovered.length} teks belum tercakup · {openItems} item belum diputuskan</span>
    </div>}
    {data.version.lifecycle_status === 'ACTIVE' && <div className="action-row">
      <span>Aktif sejak {formatTime(data.version.effective_from)}</span>
      <button type="button" className="quiet-button" disabled={busy} onClick={() => confirmAct('Nonaktifkan versi ini? Tidak bisa diaktifkan lagi.', () => deactivateVersion(versionId), 'Versi dinonaktifkan.')}>Nonaktifkan</button>
    </div>}
    {data.version.source_type === 'OUTLINE' && <div className="action-row">
      <button type="button" className="quiet-button" disabled={busy} onClick={() => act(async () => {
        const result = await checkSource(versionId);
        setNotice(result.changed ? 'Dokumen di Outline sudah berubah. Tarik ulang untuk membuat versi baru.' : 'Dokumen di Outline tidak berubah.');
      }, '')}>Cek perubahan di Outline</button>
    </div>}

    {run?.status === 'SUCCEEDED' && run.counts && <p className="muted">
      Hasil kompilasi #{run.id} ({run.extractor}{run.model_id ? ` · ${run.model_id}` : ''}): {run.counts.rules} rule, {run.counts.not_requirements} bagian bukan-requirement, {run.counts.unresolved} item perlu diputuskan.
      {run.extractor === 'heuristic-mock' && ' Extractor ini bukan LLM: ia memakai aturan kata kunci, jadi hasilnya perlu ditinjau teliti.'}
      {run.llm_totals && ` Pemakaian model: ${run.llm_totals.calls} panggilan, ${run.llm_totals.input_tokens.toLocaleString('id-ID')} token masuk, ${run.llm_totals.output_tokens.toLocaleString('id-ID')} token keluar.`}
    </p>}
    {run && run.normalization.length > 0 && <p className="notice">{run.normalization.length} catatan normalisasi (validator atau field di luar katalog diganti).</p>}

    {hasResults || data.version.source_type ? <>
      <div className="tab-row" role="tablist">
        {([['rules', `Rule (${data.rules.length})`], ['uncovered', `Belum tercakup (${data.uncovered.length})`],
          ['not', `Bukan requirement (${data.not_requirements.length})`], ['unresolved', `Perlu diputuskan (${openItems})`],
          ['source', 'Sumber']] as [Tab, string][]).map(([id, label]) =>
          <button key={id} type="button" role="tab" aria-selected={tab === id} className={`quiet-button${tab === id ? ' active' : ''}`} onClick={() => setTab(id)}>{label}</button>)}
      </div>
      {tab === 'rules' && <RulesTable data={data} catalog={catalog} editable={editable} act={act} />}
      {tab === 'uncovered' && <Uncovered data={data} act={act} />}
      {tab === 'not' && <NotRequirements data={data} editable={editable} act={act} />}
      {tab === 'unresolved' && <Unresolved data={data} editable={editable} act={act} />}
      {tab === 'source' && <SourcePreview versionId={versionId} />}
    </> : null}
  </div>;
}

export function PolicyVersionPanel({ policy, onChanged }: { policy: PolicySummary; onChanged: () => void }) {
  const [versions, setVersions] = useState<PolicyVersionSummary[]>();
  const [selected, setSelected] = useState<number | undefined>(policy.latest_version_id ?? undefined);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [strategyByVersion, setStrategyByVersion] = useState<{ versionId: number; strategy?: CompilerStrategy }>();

  useEffect(() => {
    const controller = new AbortController();
    getPolicyVersions(policy.id, controller.signal).then((items) => {
      if (controller.signal.aborted) return;
      setVersions(items);
      setSelected((current) => current !== undefined && items.some((item) => item.id === current) ? current : items[0]?.id);
    }).catch(() => {
      if (!controller.signal.aborted) setError('Versi policy tidak bisa dimuat.');
    });
    return () => controller.abort();
  }, [policy.id, policy.latest_version_id, revision]);

  const refresh = useCallback(() => { setRevision((value) => value + 1); onChanged(); }, [onChanged]);
  useEffect(() => {
    if (selected === undefined) return;
    const controller = new AbortController();
    setStrategyByVersion(undefined);
    getCompileRuns(selected, controller.signal).then((runs) => {
      if (!controller.signal.aborted) setStrategyByVersion({ versionId: selected, strategy: runs[0]?.compiler_strategy ?? undefined });
    }).catch(() => {
      if (!controller.signal.aborted) setStrategyByVersion({ versionId: selected });
    });
    return () => controller.abort();
  }, [selected, revision]);
  if (error) return <p role="alert" className="notice error">{error}</p>;
  if (!versions) return <p role="status" className="empty">Memuat versi…</p>;
  const version = versions.find((item) => item.id === selected);
  return <div className="policy-version">
    <label className="version-picker">Versi
      <select value={selected} onChange={(event) => setSelected(Number(event.target.value))}>
        {versions.map((item) => <option key={item.id} value={item.id}>v{item.version_no} · {lifecycleLabels[item.lifecycle_status]}</option>)}
      </select>
    </label>
    {version && (strategyByVersion?.versionId !== version.id
      ? <p role="status" className="empty">Memeriksa strategi versi…</p>
      : strategyByVersion.strategy === 'FULL_DOCUMENT_V3'
        ? <PolicyReviewV3 key={version.id} version={version} onChanged={refresh} onNavigateVersion={(id) => { setSelected(id); setRevision((value) => value + 1); }} />
        : <Workbench key={version.id} version={version} onChanged={refresh} />)}
  </div>;
}

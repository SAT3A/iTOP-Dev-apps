import { useState } from 'react';
import type { FormEvent } from 'react';
import { addManualRuleV3, evaluationTypes, obligations, severities, subjects } from '../../../api';
import type { ReviewV3Data, V3Issue } from '../../../api';
import { Modal } from './Modal';
import { Quote } from './Quote';

export function ManualRule({
  data,
  issue,
  versionId,
  busy,
  act,
  onClose,
}: {
  data: ReviewV3Data;
  issue: V3Issue;
  versionId: number;
  busy: boolean;
  act: (task: () => Promise<unknown>, message: string) => void;
  onClose: () => void;
}) {
  const [section, setSection] = useState(issue.section_id ?? '');
  const [anchor, setAnchor] = useState('');
  const [requirement, setRequirement] = useState('');
  const [obligation, setObligation] = useState('MUST');
  const [subject, setSubject] = useState('TICKET_STATE');
  const [evaluation, setEvaluation] = useState('SEMANTIC');
  const [evidence, setEvidence] = useState('public_log\nprivate_log');
  const [pass, setPass] = useState('');
  const [fail, setFail] = useState('');
  const [severity, setSeverity] = useState('');
  const [mandatory, setMandatory] = useState('');
  const [error] = useState('');
  function submit(event: FormEvent) {
    event.preventDefault();
    if (
      !section ||
      anchor.trim().length < 3 ||
      !requirement.trim() ||
      !severity ||
      mandatory === '' ||
      !pass.trim() ||
      !fail.trim()
    )
      return;
    act(
      () =>
        addManualRuleV3(versionId, {
          section_id: section,
          anchor_hint: anchor.trim(),
          requirement: requirement.trim(),
          obligation,
          subject,
          evaluation_type: evaluation,
          evidence_sources: evidence
            .split('\n')
            .map((item) => item.trim())
            .filter(Boolean),
          criteria: {
            pass_when: pass
              .split('\n')
              .map((item) => item.trim())
              .filter(Boolean),
            fail_when: fail
              .split('\n')
              .map((item) => item.trim())
              .filter(Boolean),
            unknown_when: [],
          },
          severity,
          mandatory: mandatory === 'true',
        }),
      'Rule manual ditambahkan; ID dan kutipan sumber ditetapkan server.',
    );
    onClose();
  }
  return (
    <Modal title="Tambah rule manual dari issue" onClose={onClose}>
      <form className="rule-editor" onSubmit={submit}>
        <p className="notice">
          Teks kutipan yang ditampilkan tidak dikirim ulang. Masukkan anchor_hint pencarian secara manual; Python
          memverifikasi kutipan unik dan menetapkan rule_id, kutipan, serta baris aktual.
        </p>
        {issue.quote && (
          <p>
            Kutipan issue (hanya tampilan): <Quote value={issue.quote} expanded />
          </p>
        )}
        {error && (
          <p role="alert" className="notice error">
            {error}
          </p>
        )}
        <label>
          Section sumber
          <select value={section} onChange={(event) => setSection(event.target.value)}>
            <option value="">Pilih section…</option>
            {data.sections.map((item) => (
              <option key={item.section_id} value={item.section_id}>
                {item.heading || item.section_id}
              </option>
            ))}
          </select>
        </label>
        <label>
          Anchor hint (locator, bukan kutipan yang disalin)
          <textarea
            required
            minLength={3}
            maxLength={2000}
            rows={2}
            value={anchor}
            onChange={(event) => setAnchor(event.target.value)}
          />
        </label>
        <label>
          Requirement
          <textarea
            required
            minLength={3}
            maxLength={500}
            rows={2}
            value={requirement}
            onChange={(event) => setRequirement(event.target.value)}
          />
        </label>
        <div className="rule-grid">
          <label>
            Obligation
            <select value={obligation} onChange={(event) => setObligation(event.target.value)}>
              {obligations.map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
          <label>
            Subject
            <select value={subject} onChange={(event) => setSubject(event.target.value)}>
              {subjects.map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
          <label>
            Evaluation type
            <select value={evaluation} onChange={(event) => setEvaluation(event.target.value)}>
              {evaluationTypes.map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
          <label>
            Severity (wajib)
            <select required value={severity} onChange={(event) => setSeverity(event.target.value)}>
              <option value="">Pilih…</option>
              {severities.map((item) => (
                <option key={item}>{item}</option>
              ))}
            </select>
          </label>
          <label>
            Mandatory (wajib)
            <select required value={mandatory} onChange={(event) => setMandatory(event.target.value)}>
              <option value="">Pilih…</option>
              <option value="true">Ya</option>
              <option value="false">Tidak</option>
            </select>
          </label>
        </div>
        <label>
          Evidence sources (satu per baris)
          <textarea required value={evidence} onChange={(event) => setEvidence(event.target.value)} />
        </label>
        <div className="rule-grid">
          <label>
            PASS criteria (satu per baris)
            <textarea required value={pass} onChange={(event) => setPass(event.target.value)} />
          </label>
          <label>
            FAIL criteria (satu per baris)
            <textarea required value={fail} onChange={(event) => setFail(event.target.value)} />
          </label>
        </div>
        <button
          className="primary"
          type="submit"
          disabled={
            busy ||
            !section ||
            anchor.trim().length < 3 ||
            !requirement.trim() ||
            !severity ||
            mandatory === '' ||
            !pass.trim() ||
            !fail.trim()
          }
        >
          Tambah rule
        </button>
      </form>
    </Modal>
  );
}

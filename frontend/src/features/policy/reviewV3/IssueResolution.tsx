import { useState } from 'react';
import { resolveIssueV3 } from '../../../api';
import type { V3Issue } from '../../../api';
import { resolutionLabels } from '../labels/v3Labels';
import { Modal } from './Modal';
import { resolutionKinds } from './shared';

export function IssueResolution({
  issue,
  versionId,
  busy,
  act,
  onClose,
}: {
  issue: V3Issue;
  versionId: number;
  busy: boolean;
  act: (task: () => Promise<unknown>, message: string) => void;
  onClose: () => void;
}) {
  const [kind, setKind] = useState('');
  const [note, setNote] = useState('');
  const min = kind === 'ACCEPTED_AS_IS_WITH_REASON' ? 20 : 10;
  return (
    <Modal title={`Selesaikan issue #${issue.id}`} onClose={onClose}>
      <form
        className="rule-editor"
        onSubmit={(event) => {
          event.preventDefault();
          if (!kind || note.trim().length < min) return;
          act(() => resolveIssueV3(versionId, issue.id, kind, note.trim()), `Issue #${issue.id} diselesaikan.`);
          onClose();
        }}
      >
        <label>
          Jenis resolusi (wajib)
          <select required value={kind} onChange={(event) => setKind(event.target.value)}>
            <option value="">Pilih…</option>
            {resolutionKinds.map((item) => (
              <option key={item} value={item}>
                {resolutionLabels[item]}
              </option>
            ))}
          </select>
        </label>
        <label>
          Catatan wajib (minimal {min} karakter)
          <textarea
            required
            minLength={min}
            maxLength={1000}
            rows={3}
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
        </label>
        <button className="primary" type="submit" disabled={busy || !kind || note.trim().length < min}>
          Selesaikan issue
        </button>
      </form>
    </Modal>
  );
}

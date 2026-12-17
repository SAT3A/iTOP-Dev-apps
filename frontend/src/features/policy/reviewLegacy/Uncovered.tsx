import { useState } from 'react';
import { addNotRequirement, notRequirementReasons } from '../../../api';
import type { ReviewData } from '../../../api';
import { ManualRuleForm } from './ManualRuleForm';

export function Uncovered({
  data,
  act,
}: {
  data: ReviewData;
  act: (task: () => Promise<unknown>, message: string) => void;
}) {
  const [open, setOpen] = useState<number>();
  const [reason, setReason] = useState<string>('OTHER');
  if (data.uncovered.length === 0) return <p className="empty">Semua teks sumber sudah tercakup.</p>;
  return (
    <ul className="outline-results" aria-label="Teks yang belum tercakup">
      {data.uncovered.slice(0, 100).map((item, index) => (
        <li key={`${item.section_id}-${item.line}-${index}`} className="stacked">
          <div className="item-row">
            <div>
              <strong>
                {item.section_id} · baris {item.line}
              </strong>
              <small>{item.text}</small>
            </div>
            <div className="item-actions">
              <select aria-label="Alasan" value={reason} onChange={(e) => setReason(e.target.value)}>
                {notRequirementReasons.map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </select>
              <button
                type="button"
                className="quiet-button"
                onClick={() =>
                  act(
                    () =>
                      addNotRequirement(data.version.id, {
                        section_id: item.section_id,
                        quote: item.text.slice(0, 2000),
                        reason,
                      }),
                    'Ditandai bukan requirement.',
                  )
                }
              >
                Bukan requirement
              </button>
              <button
                type="button"
                className="quiet-button"
                onClick={() => setOpen(open === index ? undefined : index)}
              >
                Jadikan rule
              </button>
            </div>
          </div>
          {open === index && (
            <ManualRuleForm passage={item} versionId={data.version.id} act={act} onClose={() => setOpen(undefined)} />
          )}
        </li>
      ))}
      {data.uncovered.length > 100 && (
        <li>
          <small>… dan {data.uncovered.length - 100} lagi. Selesaikan yang ini dulu.</small>
        </li>
      )}
    </ul>
  );
}

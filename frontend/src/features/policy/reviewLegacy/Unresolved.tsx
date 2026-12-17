import { useState } from 'react';
import { resolveUnresolved } from '../../../api';
import type { ReviewData } from '../../../api';

export function Unresolved({
  data,
  editable,
  act,
}: {
  data: ReviewData;
  editable: boolean;
  act: (task: () => Promise<unknown>, message: string) => void;
}) {
  const [notes, setNotes] = useState<Record<number, string>>({});
  const open = data.unresolved.filter((item) => !item.resolved_at);
  if (data.unresolved.length === 0) return <p className="empty">Tidak ada item yang perlu diputuskan.</p>;
  return (
    <ul className="outline-results" aria-label="Item unresolved">
      {data.unresolved.map((item) => (
        <li key={item.id} className="stacked">
          <div className="item-row">
            <div>
              <strong>
                {item.kind} · {item.origin}
                {item.section_id ? ` · ${item.section_id}` : ''}
              </strong>
              <small>{item.description}</small>
              {item.quote && (
                <small>
                  <q>{item.quote.slice(0, 240)}</q>
                </small>
              )}
              {item.resolved_at && <small>Diputuskan: {item.resolution_note}</small>}
            </div>
            {editable && !item.resolved_at && (
              <div className="item-actions">
                <input
                  aria-label="Catatan keputusan"
                  placeholder="Catatan keputusan"
                  value={notes[item.id] ?? ''}
                  onChange={(e) => setNotes({ ...notes, [item.id]: e.target.value })}
                />
                <button
                  type="button"
                  className="quiet-button"
                  disabled={(notes[item.id] ?? '').trim().length < 3}
                  onClick={() => act(() => resolveUnresolved(item.id, notes[item.id].trim()), 'Item diputuskan.')}
                >
                  Putuskan
                </button>
              </div>
            )}
          </div>
        </li>
      ))}
      {open.length === 0 && (
        <li>
          <small>Semua item sudah diputuskan.</small>
        </li>
      )}
    </ul>
  );
}

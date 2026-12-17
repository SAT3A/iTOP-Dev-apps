import { useState } from 'react';
import { decideNotRequirement } from '../../../api';
import type { ReviewData } from '../../../api';
import { statusText } from './constants';

export function NotRequirements({
  data,
  editable,
  act,
}: {
  data: ReviewData;
  editable: boolean;
  act: (task: () => Promise<unknown>, message: string) => void;
}) {
  const [reasonFilter, setReasonFilter] = useState('NOT_AUDITABLE');
  const items = data.not_requirements.filter((item) => reasonFilter === 'ALL' || item.reason === reasonFilter);
  return (
    <div>
      <label>
        Alasan
        <select value={reasonFilter} onChange={(e) => setReasonFilter(e.target.value)}>
          <option value="ALL">Semua ({data.not_requirements.length})</option>
          {['NOT_AUDITABLE', 'OTHER', 'DUPLICATE', 'EXAMPLE', 'DEFINITION', 'INTRODUCTION'].map((reason) => (
            <option key={reason} value={reason}>
              {reason} ({data.not_requirements.filter((item) => item.reason === reason).length})
            </option>
          ))}
        </select>
      </label>
      <p className="muted">
        Teks yang dinyatakan bukan requirement. Periksa terutama OTHER dan NOT_AUDITABLE; yang ditolak kembali muncul
        sebagai teks belum tercakup.
      </p>
      {items.length === 0 ? (
        <p className="empty">Tidak ada.</p>
      ) : (
        <ul className="outline-results">
          {items.slice(0, 100).map((item) => (
            <li key={item.id}>
              <div>
                <strong>
                  {item.reason} · {item.section_id} · baris {item.line_start}
                </strong>
                <small>{item.quote.slice(0, 240)}</small>
              </div>
              {editable && (
                <div className="item-actions">
                  <span className="badge">{statusText[item.review_status]}</span>
                  {item.review_status !== 'REJECTED' && (
                    <button
                      type="button"
                      className="quiet-button"
                      onClick={() =>
                        act(() => decideNotRequirement(item.id, 'REJECTED'), 'Dikembalikan ke teks belum tercakup.')
                      }
                    >
                      Ini requirement
                    </button>
                  )}
                  {item.review_status === 'PROPOSED' && (
                    <button
                      type="button"
                      className="quiet-button"
                      onClick={() => act(() => decideNotRequirement(item.id, 'APPROVED'), 'Disetujui.')}
                    >
                      Setujui
                    </button>
                  )}
                </div>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

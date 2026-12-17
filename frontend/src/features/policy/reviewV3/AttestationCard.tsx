import { useEffect, useState } from 'react';
import { attestV3, revokeAttestV3 } from '../../../api';
import type { ReviewV3Data } from '../../../api';
import { formatTime } from '../../../lib/format';

export function AttestationCard({
  data,
  busy,
  act,
}: {
  data: ReviewV3Data;
  busy: boolean;
  act: (task: () => Promise<unknown>, message: string) => void;
}) {
  const [confirmed, setConfirmed] = useState(false);
  const [revokeNote, setRevokeNote] = useState('');
  useEffect(() => {
    if (!data.attestation.exists || data.attestation.stale) setConfirmed(false);
  }, [data.attestation.exists, data.attestation.stale]);
  const blockers = data.readiness.blockers ?? [];
  const stale = data.attestation.exists && data.attestation.stale;
  const attested = data.attestation.exists && !data.attestation.stale;
  return (
    <section className="v3-card">
      <h3>Attestation dokumen</h3>
      <p>
        Syarat: tidak ada issue terbuka dan tidak ada rule PROPOSED; readiness server tetap menjadi pemeriksaan
        otoritatif.
      </p>
      {stale ? (
        <p className="notice error">Review berubah setelah attestation; lakukan attest ulang.</p>
      ) : attested ? (
        <p className="notice">
          SAH · oleh {data.attestation.actor ?? '—'} · {formatTime(data.attestation.created_at)}
        </p>
      ) : (
        <p className="muted">BELUM ada attestation aktif.</p>
      )}
      {!attested && (
        <label className="v3-check">
          <input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
          Saya telah membaca dokumen sumber secara lengkap dan meninjau seluruh rule
        </label>
      )}
      <div className="action-row">
        {!attested && (
          <button
            type="button"
            className="primary"
            disabled={busy || !confirmed || blockers.length > 0}
            onClick={() => act(() => attestV3(data.version.id), 'Attestation tercatat.')}
          >
            {stale ? 'Attest ulang' : 'Attest'}
          </button>
        )}
        {attested && (
          <>
            <input
              aria-label="Catatan pencabutan attestation"
              placeholder="Catatan pencabutan (min. 5 karakter)"
              value={revokeNote}
              maxLength={1000}
              onChange={(event) => setRevokeNote(event.target.value)}
            />
            <button
              type="button"
              className="quiet-button"
              disabled={busy || revokeNote.trim().length < 5}
              onClick={() => act(() => revokeAttestV3(data.version.id, revokeNote.trim()), 'Attestation dicabut.')}
            >
              Cabut attestation
            </button>
            <label className="v3-check">
              <input type="checkbox" checked={confirmed} onChange={(event) => setConfirmed(event.target.checked)} />
              Saya telah membaca dokumen sumber secara lengkap dan meninjau seluruh rule
            </label>
            <button
              type="button"
              className="quiet-button"
              disabled={busy || !confirmed || blockers.length > 0}
              onClick={() => act(() => attestV3(data.version.id), 'Attestation diperbarui.')}
            >
              Attest ulang
            </button>
          </>
        )}
      </div>
      <p className="muted">Tombol mengikuti blocker yang dikembalikan server; server tetap memvalidasi semua guard.</p>
    </section>
  );
}

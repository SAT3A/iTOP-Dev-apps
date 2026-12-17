import { useState } from 'react';
import { activateVersion, severities } from '../../../api';
import type { ReviewV3Data } from '../../../api';
import { messageOf } from '../../../lib/format';
import { Modal } from './Modal';

export function ActivationCard({
  data,
  busy,
  act,
}: {
  data: ReviewV3Data;
  busy: boolean;
  act: (task: () => Promise<unknown>, message: string) => void;
}) {
  const [activateOpen, setActivateOpen] = useState(false);
  const [activationError, setActivationError] = useState('');
  const blockers = data.readiness.blockers ?? [];
  const activeRules = data.rules.filter((rule) => rule.review_status !== 'REJECTED');
  const severityCounts = severities.map((severity) => ({
    severity,
    count: activeRules.filter((rule) => rule.severity === severity).length,
  }));
  return (
    <section className="v3-card">
      <h3>Aktivasi</h3>
      <p>{activeRules.length} rule non-REJECTED akan terikat pada versi aktif.</p>
      <ul className="v3-counts">
        {severityCounts.map((item) => (
          <li key={item.severity}>
            <span>{item.severity}</span>
            <strong>{item.count}</strong>
          </li>
        ))}
      </ul>
      <button
        type="button"
        className="primary"
        disabled={busy || blockers.length > 0 || data.version.lifecycle_status !== 'IN_REVIEW'}
        onClick={() => {
          setActivationError('');
          setActivateOpen(true);
        }}
      >
        Aktivasi
      </button>
      {activationError && (
        <p role="alert" className="notice error">
          {activationError}
        </p>
      )}
      {activateOpen && (
        <Modal title="Konfirmasi aktivasi" onClose={() => setActivateOpen(false)}>
          <p>
            Versi ini akan diaktifkan dengan {activeRules.length} rule yang tidak ditolak. Aktivasi tidak berjalan
            otomatis. Jika ada versi ACTIVE sebelumnya, server menggantinya dengan status DEACTIVATED (SUPERSEDED).
          </p>
          <ul className="v3-counts">
            {severityCounts.map((item) => (
              <li key={item.severity}>
                <span>{item.severity}</span>
                <strong>{item.count}</strong>
              </li>
            ))}
          </ul>
          <h4>Rule yang akan berlaku</h4>
          {activeRules.length ? (
            <ul className="outline-results">
              {activeRules.map((rule) => (
                <li key={rule.rule_id}>
                  <div>
                    <strong>{rule.rule_id}</strong>
                    <small>{rule.requirement}</small>
                  </div>
                  <span>
                    {rule.severity ?? 'Severity kosong'} · Mandatory{' '}
                    {rule.mandatory == null ? 'belum diisi' : rule.mandatory ? 'Ya' : 'Tidak'}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="muted">Tidak ada rule non-REJECTED.</p>
          )}
          <p>Server tetap memeriksa readiness dan blocker pada saat aktivasi.</p>
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => {
              setActivateOpen(false);
              act(
                () =>
                  activateVersion(data.version.id).catch((error: unknown) => {
                    setActivationError(messageOf(error));
                    throw error;
                  }),
                'Versi diaktifkan.',
              );
            }}
          >
            Konfirmasi aktivasi
          </button>
        </Modal>
      )}
    </section>
  );
}

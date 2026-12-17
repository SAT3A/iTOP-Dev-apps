import { useCallback, useEffect, useState } from 'react';
import { getPolicies, lifecycleLabels } from '../../api';
import type { PolicySummary } from '../../api';
import { OutlineImport } from './OutlineImport';
import { PolicyVersionPanel } from './PolicyVersionPanel';

export function PolicyManagement() {
  const [policies, setPolicies] = useState<PolicySummary[]>();
  const [error, setError] = useState(false);
  const [revision, setRevision] = useState(0);
  const [open, setOpen] = useState<number>();
  const refresh = useCallback(() => setRevision((value) => value + 1), []);

  useEffect(() => {
    const controller = new AbortController();
    getPolicies(controller.signal)
      .then((items) => {
        if (!controller.signal.aborted) setPolicies(items);
      })
      .catch(() => {
        if (!controller.signal.aborted) setError(true);
      });
    return () => controller.abort();
  }, [revision]);

  return (
    <section aria-labelledby="policy-title">
      <header className="view-heading">
        <h1 id="policy-title">Policy Management</h1>
      </header>
      <OutlineImport
        onImported={(result) => {
          setOpen(result.policy.id);
          refresh();
        }}
      />
      <h2 className="list-heading">Policy di Auditor</h2>
      {error ? (
        <p role="alert" className="notice error">
          Daftar SOP tidak bisa dimuat.
        </p>
      ) : !policies ? (
        <p role="status" className="empty">
          Memuat SOP…
        </p>
      ) : policies.length === 0 ? (
        <p className="empty">Belum ada policy. Ambil dokumen dari Outline di atas.</p>
      ) : (
        policies.map((policy) => (
          <article key={policy.id} className="policy-record">
            <div className="policy-head">
              <div>
                <h3>{policy.title}</h3>
                <small className="muted">
                  {policy.source_document_id ? 'Sumber: Outline' : 'Sumber: file lokal'}
                  {policy.latest_version_no ? ` · v${policy.latest_version_no} terbaru` : ''}
                  {policy.active_version_id ? ' · ada versi aktif' : ' · belum ada versi aktif'}
                  {policy.archived_at ? ' · diarsipkan' : ''}
                </small>
              </div>
              {policy.latest_lifecycle_status && (
                <span className="badge">{lifecycleLabels[policy.latest_lifecycle_status]}</span>
              )}
              {policy.latest_version_id && (
                <button
                  type="button"
                  className="quiet-button"
                  aria-expanded={open === policy.id}
                  onClick={() => setOpen(open === policy.id ? undefined : policy.id)}
                >
                  {open === policy.id ? 'Tutup' : 'Buka'}
                </button>
              )}
            </div>
            {open === policy.id && policy.latest_version_id && (
              <PolicyVersionPanel key={policy.id} policy={policy} onChanged={refresh} />
            )}
          </article>
        ))
      )}
    </section>
  );
}

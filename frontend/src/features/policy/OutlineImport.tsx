import { useEffect, useState } from 'react';
import type { FormEvent } from 'react';
import { getOutlineStatus, importOutlineDocument, searchOutline } from '../../api';
import type { ImportResult, OutlineDocument, OutlineStatus } from '../../api';
import { formatTime, messageOf } from '../../lib/format';

export function OutlineImport({ onImported }: { onImported: (result: ImportResult) => void }) {
  const [status, setStatus] = useState<OutlineStatus>();
  const [query, setQuery] = useState('');
  const [documents, setDocuments] = useState<OutlineDocument[]>();
  const [busy, setBusy] = useState<string>();
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    getOutlineStatus(controller.signal)
      .then(setStatus)
      .catch(() => {
        if (!controller.signal.aborted) setStatus({ connected: false, message: 'Backend tidak bisa dihubungi.' });
      });
    return () => controller.abort();
  }, []);

  async function search(event: FormEvent) {
    event.preventDefault();
    const text = query.trim();
    if (text.length < 2) {
      setError('Masukkan minimal 2 karakter judul.');
      return;
    }
    setBusy('search');
    setError('');
    setNotice('');
    try {
      setDocuments(await searchOutline(text));
    } catch (failure) {
      setDocuments(undefined);
      setError(messageOf(failure));
    } finally {
      setBusy(undefined);
    }
  }

  async function importDocument(document: OutlineDocument) {
    setBusy(document.id);
    setError('');
    setNotice('');
    try {
      const result = await importOutlineDocument(document.id, document.title);
      setNotice(
        result.created
          ? `Markdown "${document.title}" berhasil diambil dan disimpan sebagai draft v${result.version.version_no}. Lanjut dengan Compile di daftar bawah.`
          : `"${document.title}" tidak berubah sejak v${result.version.version_no}, jadi tidak ada versi baru.`,
      );
      setDocuments((items) =>
        items?.map((item) => (item.id === document.id ? { ...item, policy_id: result.policy.id } : item)),
      );
      onImported(result);
    } catch (failure) {
      setError(messageOf(failure));
    } finally {
      setBusy(undefined);
    }
  }

  return (
    <section className="outline-import" aria-labelledby="outline-title">
      <div className="policy-head">
        <h2 id="outline-title">Import dari Outline</h2>
        <span className={`badge ${status?.connected ? '' : 'finding'}`} role="status">
          {!status
            ? 'Memeriksa koneksi…'
            : status.connected
              ? `Terhubung${status.workspace ? ` · ${status.workspace}` : ''}`
              : 'Tidak terhubung'}
        </span>
      </div>
      {status && !status.connected && (
        <p role="alert" className="notice error">
          {status.message}
        </p>
      )}
      <p className="muted">Cari policy berdasarkan judul, pilih dokumennya, lalu Markdown-nya diambil.</p>
      <form className="outline-search" onSubmit={search}>
        <label htmlFor="outline-query">Judul dokumen</label>
        <input
          id="outline-query"
          value={query}
          maxLength={200}
          autoComplete="off"
          onChange={(event) => setQuery(event.target.value)}
          placeholder="mis. IT Operations Ticket Documentation & Handover Policy"
        />
        <button type="submit" className="primary" disabled={busy === 'search' || status?.connected === false}>
          {busy === 'search' ? 'Mencari…' : 'Cari'}
        </button>
      </form>
      {error && (
        <p role="alert" className="notice error">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="notice">
          {notice}
        </p>
      )}
      {documents &&
        (documents.length === 0 ? (
          <p className="empty">Tidak ada dokumen dengan judul itu.</p>
        ) : (
          <ul className="outline-results" aria-label="Hasil pencarian Outline">
            {documents.map((document) => (
              <li key={document.id}>
                <div>
                  <strong>{document.title}</strong>
                  <small>
                    Diperbarui {formatTime(document.updated_at)}
                    {document.policy_id ? ' · sudah ada di Auditor' : ''}
                  </small>
                </div>
                <button
                  type="button"
                  className="quiet-button"
                  disabled={busy !== undefined}
                  onClick={() => importDocument(document)}
                >
                  {busy === document.id ? 'Mengambil…' : document.policy_id ? 'Ambil ulang' : 'Ambil .md'}
                </button>
              </li>
            ))}
          </ul>
        ))}
    </section>
  );
}

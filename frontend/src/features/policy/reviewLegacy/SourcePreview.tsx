import { useEffect, useState } from 'react';
import { getPolicySource } from '../../../api';
import type { PolicySource } from '../../../api';
import { formatTime } from '../../../lib/format';

export function SourcePreview({ versionId }: { versionId: number }) {
  const [source, setSource] = useState<PolicySource>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    setSource(undefined);
    setError('');
    getPolicySource(versionId, controller.signal)
      .then((item) => {
        if (!controller.signal.aborted) setSource(item);
      })
      .catch(() => {
        if (!controller.signal.aborted) setError('Sumber policy tidak bisa dimuat.');
      });
    return () => controller.abort();
  }, [versionId]);
  if (error)
    return (
      <p role="alert" className="notice error">
        {error}
      </p>
    );
  if (!source)
    return (
      <p role="status" className="empty">
        Memuat sumber…
      </p>
    );
  const meta = source.source_meta;
  return (
    <div className="source-view">
      <dl className="source-meta">
        <div>
          <dt>Sumber</dt>
          <dd>Outline{meta.url ? ` · ${meta.url}` : ''}</dd>
        </div>
        <div>
          <dt>ID dokumen</dt>
          <dd>{meta.document_id}</dd>
        </div>
        <div>
          <dt>Diperbarui di Outline</dt>
          <dd>{formatTime(meta.outline_updated_at)}</dd>
        </div>
        <div>
          <dt>Diambil</dt>
          <dd>{formatTime(meta.fetched_at)}</dd>
        </div>
        <div>
          <dt>Ukuran</dt>
          <dd>
            {source.line_count.toLocaleString('id-ID')} baris · {source.char_count.toLocaleString('id-ID')} karakter
          </dd>
        </div>
        <div>
          <dt>Hash sumber</dt>
          <dd>
            <code>{source.source_hash?.slice(0, 16)}…</code>
          </dd>
        </div>
      </dl>
      {(meta.image_refs?.length ?? 0) > 0 && (
        <p className="notice">{meta.image_refs?.length} gambar di dokumen ini belum diproses.</p>
      )}
      <pre className="md-preview" tabIndex={0} aria-label="Preview Markdown">
        {source.preview}
      </pre>
      {source.preview_truncated && <p className="muted">… (dipotong; Markdown lengkap tersimpan di Auditor)</p>}
    </div>
  );
}

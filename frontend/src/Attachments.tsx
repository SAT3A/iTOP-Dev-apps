import { useEffect, useState } from 'react';
import { request } from './api';

type Sync = {
  id: number;
  status: string;
  period: string;
  ticket_count: number;
  attachment_count: number;
  error_summary: string | null;
};
type Stats = { latest: Sync | null; tickets: number; counts: Record<string, number>; blocked: FileRow | null };
type Ticket = {
  id: number;
  ticket_ref: string;
  title: string;
  start_date: string;
  attachment_count: number;
  completed: number;
  issues: number;
};
type FileRow = {
  id: string;
  itop_attachment_id: number;
  file_name: string | null;
  extraction_status: string;
  extraction_method: string | null;
  error_message: string | null;
  extracted_text?: string;
};
const periods: Record<string, string> = {
  all: 'Semua waktu',
  today: 'Hari ini',
  '7d': '7 hari terakhir',
  '30d': '30 hari terakhir',
};
const labels: Record<string, string> = {
  pending: 'Menunggu',
  downloading: 'Mengunduh',
  processing: 'Ekstraksi',
  completed: 'Selesai',
  failed: 'Gagal',
  unsupported: 'Tidak didukung',
  blocked: 'Terhenti',
  queued: 'Menunggu worker',
  running: 'Berjalan',
};

export function Attachments() {
  const [period, setPeriod] = useState('all');
  const [only, setOnly] = useState(false);
  const [offset, setOffset] = useState(0);
  const [stats, setStats] = useState<Stats>();
  const [rows, setRows] = useState<Ticket[]>([]);
  const [selected, setSelected] = useState<Ticket>();
  const [files, setFiles] = useState<FileRow[]>([]);
  const [preview, setPreview] = useState<FileRow>();
  const [revision, refresh] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [loadError, setLoadError] = useState('');
  const job = stats?.latest;
  const active = job?.status === 'running' || job?.status === 'queued';
  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal };
    let timer: number;
    async function load() {
      try {
        const [summary, page, attachments] = await Promise.all([
          request<Stats>('/attachments/statistics', options),
          request<Ticket[]>(
            '/tickets?period=' + period + '&limit=21&offset=' + offset + (only ? '&has_attachment=true' : ''),
            options,
          ),
          selected ? request<FileRow[]>('/tickets/' + selected.id + '/attachments', options) : [],
        ]);
        if (!options.signal.aborted) {
          setStats(summary);
          setRows(page);
          setFiles(attachments);
          setLoadError('');
        }
      } catch {
        if (!options.signal.aborted) setLoadError('Data tiket tidak bisa dimuat. Periksa API dan migrasi database.');
      } finally {
        if (!options.signal.aborted) timer = window.setTimeout(load, 5000);
      }
    }
    load();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [period, only, offset, selected, revision]);

  async function action(path: string, read = false) {
    setBusy(true);
    setError('');
    try {
      if (read) setPreview(await request<FileRow>(path));
      else {
        await request(path, { method: 'POST' });
        refresh((n) => n + 1);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function changePage(next = 0) {
    setOffset(next);
    setRows([]);
    setSelected(undefined);
    setFiles([]);
    setPreview(undefined);
  }
  const retry = (file: FileRow) => (
    <button className="quiet-button" disabled={busy} onClick={() => action('/attachments/' + file.id + '/retry')}>
      Coba lagi
    </button>
  );
  return (
    <section className="attachment-view">
      <header className="view-heading">
        <h1>Tiket &amp; lampiran</h1>
        <button
          className="quiet-button sync-trigger"
          disabled={busy || active || !stats}
          onClick={() => action('/ticket-sync?period=' + period)}
        >
          Sinkronkan tiket
        </button>
      </header>
      <div className="file-tools">
        <label>
          Tiket dibuka{' '}
          <select
            value={period}
            onChange={(e) => {
              setPeriod(e.target.value);
              changePage();
            }}
          >
            {Object.entries(periods).map(([key, label]) => (
              <option value={key} key={key}>
                {label}
              </option>
            ))}
          </select>{' '}
          WIB
        </label>
        <label>
          <input
            type="checkbox"
            checked={only}
            onChange={(e) => {
              setOnly(e.target.checked);
              changePage();
            }}
          />{' '}
          Hanya dengan lampiran
        </label>
      </div>
      <p className="sync-line" role="status">
        {job ? (
          <>
            Sinkronisasi #{job.id} · {periods[job.period]} · {labels[job.status]} · {job.ticket_count} tiket ·{' '}
            {job.attachment_count} lampiran {job.error_summary}
          </>
        ) : stats ? (
          'Pilih periode lalu sinkronkan tiket dari iTop DEV.'
        ) : (
          'Memuat tiket…'
        )}
      </p>
      {stats && (
        <p className="file-totals">
          Seluruh data lokal · {stats.tickets} tiket
          {Object.entries(stats.counts).map(([k, n]) => (
            <span key={k}>
              {labels[k]} {n}
            </span>
          ))}
        </p>
      )}
      {stats?.blocked && (
        <div role="alert" className="notice error">
          Antrean terhenti di lampiran #{stats.blocked.itop_attachment_id}. {stats.blocked.error_message}{' '}
          {retry(stats.blocked)}
        </div>
      )}
      {(error || loadError) && (
        <p role="alert" className="notice error">
          {error || loadError}
        </p>
      )}
      {selected && (
        <section className="file-detail">
          <div className="file-tools">
            <h2>{selected.ticket_ref}</h2>
            <button
              className="quiet-button"
              disabled={busy}
              onClick={() => {
                setSelected(undefined);
                setPreview(undefined);
              }}
            >
              Tutup
            </button>
          </div>
          {files.map((f) => (
            <div key={f.id} className="file-tools">
              <strong>{f.file_name || 'Lampiran #' + f.itop_attachment_id}</strong>
              <span>
                {labels[f.extraction_status]} {f.extraction_method} {f.error_message}
              </span>
              {f.extraction_status === 'completed' ? (
                <button disabled={busy} className="quiet-button" onClick={() => action('/attachments/' + f.id, true)}>
                  Lihat teks
                </button>
              ) : (
                ['failed', 'unsupported', 'blocked'].includes(f.extraction_status) && retry(f)
              )}
            </div>
          ))}
          {preview && (
            <>
              <h3>{preview.file_name}</h3>
              <pre>{preview.extracted_text}</pre>
            </>
          )}
        </section>
      )}
      <div className="history-scroll" tabIndex={0} aria-label="Daftar tiket">
        <table className="history-table">
          <thead>
            <tr>
              <th>Tiket</th>
              <th>Dibuka (WIB)</th>
              <th>Judul</th>
              <th>Ekstraksi</th>
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, 20).map((t) => (
              <tr key={t.id}>
                <td>{t.ticket_ref}</td>
                <td>{t.start_date?.slice(0, 10)}</td>
                <td>{t.title}</td>
                <td>
                  {t.attachment_count ? (
                    <button
                      disabled={busy}
                      className="quiet-button"
                      onClick={() => {
                        setSelected(t);
                        setFiles([]);
                        setPreview(undefined);
                        window.scrollTo(0, 0);
                      }}
                    >
                      {t.completed}/{t.attachment_count} selesai{t.issues ? ' · ' + t.issues + ' bermasalah' : ''}
                    </button>
                  ) : (
                    'Tanpa lampiran'
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {!rows.length && stats && <p className="empty">Belum ada tiket lokal untuk filter ini.</p>}
      <div className="history-pagination">
        <button className="quiet-button" disabled={!offset} onClick={() => changePage(offset - 20)}>
          Sebelumnya
        </button>
        <button className="quiet-button" disabled={rows.length <= 20} onClick={() => changePage(offset + 20)}>
          Berikutnya
        </button>
      </div>
    </section>
  );
}

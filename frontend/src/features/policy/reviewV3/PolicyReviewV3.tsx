import { useCallback, useEffect, useState } from 'react';
import { cancelRun, recompileVersion } from '../../../api';
import type { CompilerStrategy, PolicyVersionSummary } from '../../../api';
import { formatTime } from '../../../lib/format';
import { StrategySelect } from '../StrategySelect';
import { HistoryTab } from './HistoryTab';
import { IssuesTab } from './IssuesTab';
import { Modal } from './Modal';
import { RulesTab } from './RulesTab';
import { durationLabel, elapsed, stages, text } from './shared';
import type { Tab } from './shared';
import { V3Source } from './SourceTab';
import { SummaryTab } from './SummaryTab';
import { useV3Review } from './useV3Review';

export function PolicyReviewV3({
  version,
  onChanged,
  onNavigateVersion,
}: {
  version: PolicyVersionSummary;
  onChanged: () => void;
  onNavigateVersion: (versionId: number) => void;
}) {
  const versionId = version.id;
  const { data, lastRun, error, notice, busy, compiling, act, startCompile, reload } = useV3Review({
    versionId,
    onChanged,
    onNavigateVersion,
  });
  const [tab, setTab] = useState<Tab>('summary');
  const [strategyChoice, setStrategyChoice] = useState<CompilerStrategy | ''>('');
  const [sourceTarget, setSourceTarget] = useState<{ section_id: string; quote?: string | null }>();
  const [sourceJump, setSourceJump] = useState(0);
  const [recompileDialog, setRecompileDialog] = useState(false);
  useEffect(() => {
    if (tab !== 'source' || !sourceTarget) return;
    setSourceJump((n) => n + 1);
  }, [tab, sourceTarget]);
  const showSource = useCallback((section: string, quote?: string | null) => {
    setSourceTarget({ section_id: section, quote });
    setTab('source');
  }, []);

  if (!data)
    return error ? (
      <p role="alert" className="notice error">
        {error}
        <button type="button" className="quiet-button" onClick={() => void reload(true)}>
          Coba lagi
        </button>
      </p>
    ) : (
      <p role="status" className="empty">
        Memuat review FULL_DOCUMENT_V3…
      </p>
    );
  const tabs: [Tab, string][] = [
    ['summary', 'Ringkasan'],
    ['rules', `Rules (${data.rules.length})`],
    ['issues', `Perlu keputusan (${data.issues.filter((item) => !item.resolved_at).length})`],
    ['source', 'Dokumen sumber'],
    ['history', 'Riwayat'],
  ];
  const runProgress = data.run?.progress ?? {};
  const seconds = elapsed(lastRun?.started_at ?? lastRun?.created_at);
  return (
    <div className="workbench v3-workbench">
      <div className="v3-header">
        <div>
          <h2>Review FULL_DOCUMENT_V3</h2>
          <p>Versi v{data.version.version_no} · strategi FULL_DOCUMENT_V3</p>
        </div>
        {data.attestation.exists && (
          <span className={`badge ${data.attestation.stale ? 'finding' : ''}`}>
            {data.attestation.stale ? 'Attestation USANG' : 'Attestation SAH'}
          </span>
        )}
        {data.version.lifecycle_status === 'IN_REVIEW' && (
          <button type="button" className="quiet-button" disabled={busy} onClick={() => setTab('summary')}>
            Ringkasan / Attest / Aktivasi
          </button>
        )}
      </div>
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
      {data.version.lifecycle_status === 'DRAFT' && (
        <div className="action-row">
          <StrategySelect value={strategyChoice} onChange={setStrategyChoice} />
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => startCompile(strategyChoice || undefined)}
          >
            Compile
          </button>
          {data.run?.status === 'FAILED' && (
            <span className="notice error">
              Compile gagal: {data.run.error_summary ?? 'Tidak ada ringkasan error.'} Versi kembali ke DRAFT; tidak ada
              rule tersimpan. Periksa sumber lalu compile lagi.
            </span>
          )}
        </div>
      )}
      {compiling && data.run && (
        <div className="notice" role="status">
          Run #{data.run.id}:{' '}
          {runProgress.v3_stage
            ? text(runProgress.v3_stage)
            : data.run.stage
              ? (stages[data.run.stage] ?? data.run.stage)
              : 'menunggu giliran'}{' '}
          · berjalan {durationLabel(seconds)}.
          <button
            type="button"
            className="quiet-button"
            disabled={busy}
            onClick={() => act(() => cancelRun(data.run!.id), 'Permintaan pembatalan dikirim.')}
          >
            Batalkan
          </button>
        </div>
      )}
      {data.version.lifecycle_status === 'IN_REVIEW' && (
        <div className="action-row">
          <button type="button" className="quiet-button" disabled={busy} onClick={() => setRecompileDialog(true)}>
            Compile ulang (membuat versi baru)
          </button>
          {recompileDialog && (
            <Modal title="Compile ulang pada versi baru" onClose={() => setRecompileDialog(false)}>
              <p>
                Server membuat versi DRAFT baru dengan snapshot yang sama. Versi review ini tidak berubah dan tetap
                menyimpan seluruh rule, issue, serta event.
              </p>
              <button
                type="button"
                className="primary"
                disabled={busy}
                onClick={() => {
                  setRecompileDialog(false);
                  act(() => recompileVersion(versionId), 'Compile ulang dimulai pada versi baru.');
                }}
              >
                Buat versi baru dan compile
              </button>
            </Modal>
          )}
        </div>
      )}
      {lastRun?.status === 'FAILED' && data.version.lifecycle_status === 'DRAFT' && data.run?.error_summary && (
        <p className="notice error">
          {data.run.error_summary} Saran: versi kembali ke DRAFT, tidak ada rule tersimpan. Tinjau sumber dan mulai
          compile lagi.
        </p>
      )}
      {data.version.lifecycle_status === 'ACTIVE' && (
        <p className="notice">Versi aktif sejak {formatTime(data.version.effective_from)}.</p>
      )}
      <div className="tab-row" role="tablist" aria-label="Tab review FULL_DOCUMENT_V3">
        {tabs.map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            className={`quiet-button${tab === id ? ' active' : ''}`}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </div>
      {tab === 'summary' && <SummaryTab data={data} lastRun={lastRun} busy={busy} act={act} onTab={setTab} />}
      {tab === 'rules' && <RulesTab data={data} busy={busy} act={act} onSource={showSource} />}
      {tab === 'issues' && <IssuesTab data={data} busy={busy} act={act} onSource={showSource} />}
      {tab === 'source' && (
        <V3Source
          key={`${sourceJump}`}
          data={data}
          target={sourceTarget}
          onTargetSeen={() => setSourceTarget(undefined)}
        />
      )}
      {tab === 'history' && <HistoryTab data={data} />}
    </div>
  );
}

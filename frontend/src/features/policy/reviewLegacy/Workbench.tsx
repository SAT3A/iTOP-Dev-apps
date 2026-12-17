import { useState } from 'react';
import {
  activateVersion,
  cancelRun,
  checkSource,
  deactivateVersion,
  discardVersion,
  recompileVersion,
} from '../../../api';
import type { CompilerStrategy, PolicyVersionSummary } from '../../../api';
import { formatTime } from '../../../lib/format';
import { Stepper } from '../Stepper';
import { StrategySelect } from '../StrategySelect';
import { NotRequirements } from './NotRequirements';
import { RulesTable } from './RulesTable';
import { SourcePreview } from './SourcePreview';
import { Uncovered } from './Uncovered';
import { Unresolved } from './Unresolved';
import { useLegacyReview } from './useLegacyReview';

const stageText: Record<string, string> = {
  SPLIT: 'Memecah section',
  MAP: 'Membuat peta dokumen',
  EXTRACT: 'Mengusulkan rule',
  VALIDATE: 'Memvalidasi kutipan dan coverage',
  OMISSION_CHECK: 'Mencari requirement yang terlewat',
};

type Tab = 'rules' | 'uncovered' | 'not' | 'unresolved' | 'source';

export function Workbench({ version, onChanged }: { version: PolicyVersionSummary; onChanged: () => void }) {
  const versionId = version.id;
  const { data, catalog, error, notice, setNotice, busy, act, startCompile, confirmAct } = useLegacyReview({
    versionId,
    onChanged,
  });
  const [tab, setTab] = useState<Tab>('rules');
  const [compileStrategy, setCompileStrategy] = useState<CompilerStrategy | ''>('');

  if (!data)
    return error ? (
      <p role="alert" className="notice error">
        {error}
      </p>
    ) : (
      <p role="status" className="empty">
        Memuat versi…
      </p>
    );
  const editable = data.version.lifecycle_status === 'IN_REVIEW';
  const hasResults = data.rules.length > 0 || data.not_requirements.length > 0;
  const run = data.run;
  const pending = data.rules.filter((rule) => rule.review_status === 'PROPOSED').length;
  const openItems = data.unresolved.filter((item) => !item.resolved_at).length;

  return (
    <div className="workbench">
      <Stepper status={data.version.lifecycle_status} />
      <div className="flag-row" aria-label="Flag versi">
        {data.flags.length === 0 ? (
          <span className="muted">Tidak ada flag.</span>
        ) : (
          data.flags.map((flag) => (
            <span
              key={flag.flag_type}
              className={`badge ${flag.blocks_activation ? 'finding' : ''}`}
              title={flag.blocks_activation ? 'Menghalangi aktivasi' : 'Informasi'}
            >
              {flag.label}
            </span>
          ))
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
          <StrategySelect value={compileStrategy} onChange={setCompileStrategy} />
          <button
            type="button"
            className="primary"
            disabled={busy}
            onClick={() => startCompile(compileStrategy || undefined)}
          >
            Compile
          </button>
          <button
            type="button"
            className="quiet-button"
            disabled={busy}
            onClick={() => confirmAct('Buang versi ini?', () => discardVersion(versionId), 'Versi dibuang.')}
          >
            Buang versi
          </button>
          {run?.status === 'FAILED' && (
            <span className="notice error">Kompilasi terakhir gagal: {run.error_summary}</span>
          )}
          {run?.status === 'CANCELLED' && <span className="muted">Kompilasi terakhir dibatalkan.</span>}
        </div>
      )}
      {data.version.lifecycle_status === 'COMPILING' && run && (
        <div className="notice" role="status">
          Kompilasi #{run.id} berjalan: {run.stage ? (stageText[run.stage] ?? run.stage) : 'menunggu giliran'}…
          {run.progress && (
            <span className="muted">
              {' '}
              {Array.isArray(run.progress.batch)
                ? `batch ${run.progress.batch[0]} dari ${run.progress.batch[1]} · `
                : run.progress.batch
                  ? `batch ${run.progress.batch} · `
                  : ''}
              {run.progress.v2_stage ? `${run.progress.v2_stage} · ` : ''}
              {run.progress.model} · percobaan {run.progress.attempt} · {run.progress.calls} panggilan ·{' '}
              {run.progress.input_tokens.toLocaleString('id-ID')} token masuk,{' '}
              {run.progress.output_tokens.toLocaleString('id-ID')} keluar
            </span>
          )}
          {run.progress && (run.progress.last_problems?.length ?? 0) > 0 && (
            <small className="history-note">Penolakan terakhir: {run.progress.last_problems?.[0]}</small>
          )}
          <button
            type="button"
            className="quiet-button"
            disabled={busy}
            onClick={() => act(() => cancelRun(run.id), 'Kompilasi dibatalkan.')}
          >
            Batalkan
          </button>
        </div>
      )}
      {data.version.lifecycle_status === 'IN_REVIEW' && (
        <div className="action-row">
          <button
            type="button"
            className="primary"
            disabled={busy || data.blocking.length > 0}
            title={data.blocking.length > 0 ? 'Masih ada flag yang menghalangi' : undefined}
            onClick={() =>
              confirmAct(
                'Aktifkan versi ini? Versi aktif sebelumnya akan dinonaktifkan.',
                () => activateVersion(versionId),
                'Versi diaktifkan.',
              )
            }
          >
            Setujui dan aktifkan
          </button>
          <button
            type="button"
            className="quiet-button"
            disabled={busy}
            onClick={() =>
              confirmAct(
                'Compile ulang? Semua hasil review versi ini diganti.',
                () => recompileVersion(versionId),
                'Kompilasi ulang dimulai.',
              )
            }
          >
            Compile ulang
          </button>
          <button
            type="button"
            className="quiet-button"
            disabled={busy}
            onClick={() => confirmAct('Buang versi ini?', () => discardVersion(versionId), 'Versi dibuang.')}
          >
            Buang versi
          </button>
          <span className="muted">
            {pending} rule belum direview · {data.uncovered.length} teks belum tercakup · {openItems} item belum
            diputuskan
          </span>
        </div>
      )}
      {data.version.lifecycle_status === 'ACTIVE' && (
        <div className="action-row">
          <span>Aktif sejak {formatTime(data.version.effective_from)}</span>
          <button
            type="button"
            className="quiet-button"
            disabled={busy}
            onClick={() =>
              confirmAct(
                'Nonaktifkan versi ini? Tidak bisa diaktifkan lagi.',
                () => deactivateVersion(versionId),
                'Versi dinonaktifkan.',
              )
            }
          >
            Nonaktifkan
          </button>
        </div>
      )}
      {data.version.source_type === 'OUTLINE' && (
        <div className="action-row">
          <button
            type="button"
            className="quiet-button"
            disabled={busy}
            onClick={() =>
              act(async () => {
                const result = await checkSource(versionId);
                setNotice(
                  result.changed
                    ? 'Dokumen di Outline sudah berubah. Tarik ulang untuk membuat versi baru.'
                    : 'Dokumen di Outline tidak berubah.',
                );
              }, '')
            }
          >
            Cek perubahan di Outline
          </button>
        </div>
      )}

      {run?.status === 'SUCCEEDED' && run.counts && (
        <p className="muted">
          Hasil kompilasi #{run.id} ({run.extractor}
          {run.model_id ? ` · ${run.model_id}` : ''}): {run.counts.rules} rule, {run.counts.not_requirements} bagian
          bukan-requirement, {run.counts.unresolved} item perlu diputuskan.
          {run.extractor === 'heuristic-mock' &&
            ' Extractor ini bukan LLM: ia memakai aturan kata kunci, jadi hasilnya perlu ditinjau teliti.'}
          {run.llm_totals &&
            ` Pemakaian model: ${run.llm_totals.calls} panggilan, ${run.llm_totals.input_tokens.toLocaleString('id-ID')} token masuk, ${run.llm_totals.output_tokens.toLocaleString('id-ID')} token keluar.`}
        </p>
      )}
      {run && run.normalization.length > 0 && (
        <p className="notice">
          {run.normalization.length} catatan normalisasi (validator atau field di luar katalog diganti).
        </p>
      )}

      {hasResults || data.version.source_type ? (
        <>
          <div className="tab-row" role="tablist">
            {(
              [
                ['rules', `Rule (${data.rules.length})`],
                ['uncovered', `Belum tercakup (${data.uncovered.length})`],
                ['not', `Bukan requirement (${data.not_requirements.length})`],
                ['unresolved', `Perlu diputuskan (${openItems})`],
                ['source', 'Sumber'],
              ] as [Tab, string][]
            ).map(([id, label]) => (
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
          {tab === 'rules' && <RulesTable data={data} catalog={catalog} editable={editable} act={act} />}
          {tab === 'uncovered' && <Uncovered data={data} act={act} />}
          {tab === 'not' && <NotRequirements data={data} editable={editable} act={act} />}
          {tab === 'unresolved' && <Unresolved data={data} editable={editable} act={act} />}
          {tab === 'source' && <SourcePreview versionId={versionId} />}
        </>
      ) : null}
    </div>
  );
}

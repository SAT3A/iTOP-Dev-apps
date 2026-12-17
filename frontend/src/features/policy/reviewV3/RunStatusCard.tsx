import type { CompileRunSummary, ReviewV3Data } from '../../../api';
import { Stepper } from '../Stepper';
import { durationLabel, elapsed, num, stages, text } from './shared';

export function RunStatusCard({ data, lastRun }: { data: ReviewV3Data; lastRun?: CompileRunSummary }) {
  const progress = data.run?.progress ?? {};
  const scan = data.run?.scan ?? {};
  const usage = data.run?.usage ?? {};
  const calls = num(usage.calls ?? progress.calls);
  const started = lastRun?.started_at ?? lastRun?.created_at;
  const elapsedSeconds = elapsed(started);
  const runDuration =
    lastRun?.finished_at && started
      ? Math.max(0, Math.floor((new Date(lastRun.finished_at).getTime() - new Date(started).getTime()) / 1000))
      : elapsedSeconds;
  return (
    <section className="v3-card">
      <h3>Status versi dan compiler</h3>
      <Stepper status={data.version.lifecycle_status} />
      <p>
        Strategi: <strong>FULL_DOCUMENT_V3</strong>
        {lastRun?.compiler_strategy && ` · run #${lastRun.id}`}
      </p>
      {data.run && (
        <dl className="source-meta">
          <div>
            <dt>Status run</dt>
            <dd>{data.run.status}</dd>
          </div>
          <div>
            <dt>Tahap</dt>
            <dd>
              {data.run.progress?.v3_stage
                ? text(data.run.progress.v3_stage)
                : data.run.stage
                  ? (stages[data.run.stage] ?? data.run.stage)
                  : '—'}
            </dd>
          </div>
          <div>
            <dt>Model</dt>
            <dd>{data.run.model_id ?? (text(scan.model) || '—')}</dd>
          </div>
          <div>
            <dt>Jumlah call</dt>
            <dd>{calls}</dd>
          </div>
          <div>
            <dt>Durasi</dt>
            <dd>{durationLabel(runDuration)}</dd>
          </div>
          <div>
            <dt>Scan complete</dt>
            <dd>{scan.complete == null ? '—' : scan.complete ? 'Ya' : 'Tidak'}</dd>
          </div>
          <div>
            <dt>Scan truncated</dt>
            <dd>{scan.truncated == null ? '—' : scan.truncated ? 'Ya' : 'Tidak'}</dd>
          </div>
          <div>
            <dt>Scan salvaged</dt>
            <dd>{scan.salvaged == null ? '—' : text(scan.salvaged)}</dd>
          </div>
          <div>
            <dt>Read timeout</dt>
            <dd>{scan.read_timeout_seconds == null ? '—' : `${text(scan.read_timeout_seconds)} detik`}</dd>
          </div>
        </dl>
      )}
      {!data.run && <p className="muted">Run V3 belum tersedia.</p>}
      {data.run?.status === 'FAILED' && (
        <p role="alert" className="notice error">
          {data.run.error_summary ?? 'Compile gagal.'} Versi kembali ke DRAFT; tidak ada rule tersimpan.
        </p>
      )}
    </section>
  );
}

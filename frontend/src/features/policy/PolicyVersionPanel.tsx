import { useCallback, useEffect, useState } from 'react';
import { getCompileRuns, getPolicyVersions, lifecycleLabels } from '../../api';
import type { CompilerStrategy, PolicySummary, PolicyVersionSummary } from '../../api';
import { Workbench } from './reviewLegacy/Workbench';
import { PolicyReviewV3 } from './reviewV3/PolicyReviewV3';

export function PolicyVersionPanel({ policy, onChanged }: { policy: PolicySummary; onChanged: () => void }) {
  const [versions, setVersions] = useState<PolicyVersionSummary[]>();
  const [selected, setSelected] = useState<number | undefined>(policy.latest_version_id ?? undefined);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [strategyByVersion, setStrategyByVersion] = useState<{ versionId: number; strategy?: CompilerStrategy }>();

  useEffect(() => {
    const controller = new AbortController();
    getPolicyVersions(policy.id, controller.signal)
      .then((items) => {
        if (controller.signal.aborted) return;
        setVersions(items);
        setSelected((current) =>
          current !== undefined && items.some((item) => item.id === current) ? current : items[0]?.id,
        );
      })
      .catch(() => {
        if (!controller.signal.aborted) setError('Versi policy tidak bisa dimuat.');
      });
    return () => controller.abort();
  }, [policy.id, policy.latest_version_id, revision]);

  const refresh = useCallback(() => {
    setRevision((value) => value + 1);
    onChanged();
  }, [onChanged]);
  useEffect(() => {
    if (selected === undefined) return;
    const controller = new AbortController();
    setStrategyByVersion(undefined);
    getCompileRuns(selected, controller.signal)
      .then((runs) => {
        if (!controller.signal.aborted)
          setStrategyByVersion({ versionId: selected, strategy: runs[0]?.compiler_strategy ?? undefined });
      })
      .catch(() => {
        if (!controller.signal.aborted) setStrategyByVersion({ versionId: selected });
      });
    return () => controller.abort();
  }, [selected, revision]);
  if (error)
    return (
      <p role="alert" className="notice error">
        {error}
      </p>
    );
  if (!versions)
    return (
      <p role="status" className="empty">
        Memuat versi…
      </p>
    );
  const version = versions.find((item) => item.id === selected);
  return (
    <div className="policy-version">
      <label className="version-picker">
        Versi
        <select value={selected} onChange={(event) => setSelected(Number(event.target.value))}>
          {versions.map((item) => (
            <option key={item.id} value={item.id}>
              v{item.version_no} · {lifecycleLabels[item.lifecycle_status]}
            </option>
          ))}
        </select>
      </label>
      {version &&
        (strategyByVersion?.versionId !== version.id ? (
          <p role="status" className="empty">
            Memeriksa strategi versi…
          </p>
        ) : strategyByVersion.strategy === 'FULL_DOCUMENT_V3' ? (
          <PolicyReviewV3
            key={version.id}
            version={version}
            onChanged={refresh}
            onNavigateVersion={(id) => {
              setSelected(id);
              setRevision((value) => value + 1);
            }}
          />
        ) : (
          <Workbench key={version.id} version={version} onChanged={refresh} />
        ))}
    </div>
  );
}

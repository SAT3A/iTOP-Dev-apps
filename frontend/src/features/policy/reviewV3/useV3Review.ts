import { useCallback, useEffect, useRef, useState } from 'react';
import { compileVersion, getCompileRuns, getReviewV3 } from '../../../api';
import type { CompileRunSummary, CompilerStrategy, ReviewV3Data } from '../../../api';
import { messageOf } from '../../../lib/format';

/** Loads the FULL_DOCUMENT_V3 review of one version, polls every 3000 ms while COMPILING, and runs guarded mutations. */
export function useV3Review({
  versionId,
  onChanged,
  onNavigateVersion,
}: {
  versionId: number;
  onChanged: () => void;
  onNavigateVersion: (versionId: number) => void;
}) {
  const [data, setData] = useState<ReviewV3Data>();
  const [lastRun, setLastRun] = useState<CompileRunSummary>();
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const loading = useRef(false);
  const live = useRef(false);
  const busyLock = useRef(false);
  const requestController = useRef<AbortController | undefined>(undefined);
  const load = useCallback(
    async (force = false) => {
      if (!live.current) return;
      if (loading.current && !force) return;
      if (force && requestController.current) requestController.current.abort();
      if (force) loading.current = false;
      loading.current = true;
      const controller = new AbortController();
      requestController.current = controller;
      try {
        const [review, runs] = await Promise.all([
          getReviewV3(versionId, controller.signal),
          getCompileRuns(versionId, controller.signal),
        ]);
        if (!controller.signal.aborted && live.current) {
          setData(review);
          setLastRun(runs[0]);
          setError('');
        }
      } catch (failure) {
        if (!controller.signal.aborted && live.current) setError(messageOf(failure));
      } finally {
        if (requestController.current === controller) {
          requestController.current = undefined;
          loading.current = false;
        }
      }
    },
    [versionId],
  );
  useEffect(() => {
    setData(undefined);
    setLastRun(undefined);
    setError('');
    setNotice('');
    live.current = true;
    void load();
    return () => {
      live.current = false;
      requestController.current?.abort();
      requestController.current = undefined;
      loading.current = false;
    };
  }, [load]);
  const compiling = data?.version.lifecycle_status === 'COMPILING';
  useEffect(() => {
    if (!compiling) return;
    const timer = window.setInterval(() => {
      void load();
    }, 3000);
    return () => window.clearInterval(timer);
  }, [compiling, load]);

  function act(task: () => Promise<unknown>, message: string) {
    if (busyLock.current) return;
    busyLock.current = true;
    setBusy(true);
    setError('');
    setNotice('');
    task()
      .then(async (result) => {
        const extra =
          result && typeof result === 'object' && 'notice' in result
            ? String((result as { notice: unknown }).notice)
            : '';
        if (message && live.current) setNotice(extra || message);
        if (
          result &&
          typeof result === 'object' &&
          'new_version_id' in result &&
          typeof (result as { new_version_id?: unknown }).new_version_id === 'number'
        ) {
          const newId = (result as { new_version_id: number }).new_version_id;
          setNotice(`Versi baru ${newId} dibuat; versi lama tidak berubah.`);
          onChanged();
          onNavigateVersion(newId);
          return;
        }
        await load(true);
        onChanged();
      })
      .catch((failure) => {
        if (live.current) setError(messageOf(failure));
      })
      .finally(() => {
        busyLock.current = false;
        if (live.current) setBusy(false);
      });
  }
  async function startCompile(strategy?: CompilerStrategy) {
    if (busyLock.current) return;
    busyLock.current = true;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await compileVersion(versionId, strategy);
      if (live.current) setNotice('Compile dimulai.');
      await load(true);
      onChanged();
    } catch (failure) {
      if (live.current) setError(messageOf(failure));
    } finally {
      busyLock.current = false;
      if (live.current) setBusy(false);
    }
  }
  return { data, lastRun, error, notice, busy, compiling, act, startCompile, reload: load };
}

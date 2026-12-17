import { useCallback, useEffect, useRef, useState } from 'react';
import { compileVersion, getCatalog, getReview } from '../../../api';
import type { CompilerStrategy, PolicyCatalog, ReviewData } from '../../../api';
import { messageOf } from '../../../lib/format';

/** Loads the legacy review of one version, polls every 2000 ms while COMPILING, and runs mutations. */
export function useLegacyReview({ versionId, onChanged }: { versionId: number; onChanged: () => void }) {
  const [data, setData] = useState<ReviewData>();
  const [catalog, setCatalog] = useState<PolicyCatalog>();
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setData(await getReview(versionId));
      setError('');
    } catch (failure) {
      setError(messageOf(failure));
    }
  }, [versionId]);

  useEffect(() => {
    setData(undefined);
    void load();
  }, [load]);
  useEffect(() => {
    getCatalog()
      .then(setCatalog)
      .catch(() => undefined);
  }, []);
  const status = data?.version.lifecycle_status;
  useEffect(() => {
    if (status !== 'COMPILING') return;
    const timer = window.setInterval(() => {
      void load();
    }, 2000);
    return () => window.clearInterval(timer);
  }, [status, load]);
  const lastStatus = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (status && lastStatus.current && lastStatus.current !== status) onChanged();
    lastStatus.current = status;
  }, [status, onChanged]);

  function act(task: () => Promise<unknown>, message: string) {
    setBusy(true);
    setNotice('');
    setError('');
    task()
      .then(async () => {
        if (message) setNotice(message);
        await load();
        onChanged();
      })
      .catch((failure) => setError(messageOf(failure)))
      .finally(() => setBusy(false));
  }
  async function startCompile(strategy?: CompilerStrategy) {
    if (busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await compileVersion(versionId, strategy);
      setNotice('Kompilasi dimulai.');
      await load();
      onChanged();
    } catch (failure) {
      setError(messageOf(failure));
    } finally {
      setBusy(false);
    }
  }
  const confirmAct = (question: string, task: () => Promise<unknown>, message: string) => {
    if (window.confirm(question)) act(task, message);
  };
  return { data, catalog, error, notice, setNotice, busy, act, startCompile, confirmAct };
}

import { useEffect, useState } from 'react';
import { request } from '../../api';

const path = '/demo/audit-results-reset';

export function DemoReset({ disabled, onReset }: { disabled: boolean; onReset: () => void }) {
  const [enabled, setEnabled] = useState(false);
  const [resetting, setResetting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    request<{ enabled: boolean }>(path, { signal: controller.signal })
      .then((config) => {
        if (!controller.signal.aborted) setEnabled(config.enabled);
      })
      .catch(() => {});
    return () => controller.abort();
  }, []);

  async function reset() {
    if (!window.confirm('Hapus semua hasil audit? SOP dan rules tetap tersimpan.')) return;
    setResetting(true);
    setError('');
    try {
      await request(path, { method: 'DELETE' });
      onReset();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Reset gagal.');
    } finally {
      setResetting(false);
    }
  }

  if (!enabled) return null;
  return (
    <div className="demo-reset">
      <button type="button" disabled={disabled || resetting} onClick={reset}>
        {resetting ? 'Mereset…' : 'Reset hasil'}
      </button>
      {error && <span role="alert">{error}</span>}
    </div>
  );
}

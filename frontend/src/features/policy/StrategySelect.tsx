import type { CompilerStrategy } from '../../api';

export function StrategySelect({
  value,
  onChange,
}: {
  value: CompilerStrategy | '';
  onChange: (value: CompilerStrategy | '') => void;
}) {
  return (
    <label>
      Strategi compile
      <select value={value} onChange={(event) => onChange(event.target.value as CompilerStrategy | '')}>
        <option value="">Ikuti pengaturan server</option>
        <option value="LEGACY">Lama (LEGACY)</option>
        <option value="FULL_DOCUMENT_V3">Dokumen utuh (FULL_DOCUMENT_V3)</option>
      </select>
    </label>
  );
}

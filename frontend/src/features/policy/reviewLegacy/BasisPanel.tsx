import type { BasisEntry, RuleRow } from '../../../api';

const relationText: Record<string, string> = {
  heading: 'Heading',
  parent_list_intro: 'Pengantar daftar',
  parent_item: 'Butir induk',
  table_header: 'Header tabel',
  section_intro: 'Pengantar section',
  context: 'Konteks',
};
const roleText = { PRIMARY: 'Utama', INHERITED: 'Diwariskan', SUPPORT: 'Pendukung' } as const;

function basisLabel(entry: BasisEntry) {
  const parts: string[] = [roleText[entry.role] ?? entry.role];
  if (entry.relation) parts.push(relationText[entry.relation] ?? entry.relation);
  if (entry.distance !== null) parts.push(`jarak ${entry.distance}`);
  return parts.join(' · ');
}

function basisPlace(entry: BasisEntry) {
  const lines =
    entry.line_start === null
      ? ''
      : entry.line_end !== null && entry.line_end !== entry.line_start
        ? ` · baris ${entry.line_start}–${entry.line_end}`
        : ` · baris ${entry.line_start}`;
  const note =
    entry.role === 'INHERITED' && entry.cited === false ? ' · tidak dikutip model, memuat kata kewajiban' : '';
  return `${entry.unit}${lines}${note}`;
}

/** "Dasar kewajiban": the rule's own unit, then what it inherits (nearest first). All text is plain text: it is policy source, not trusted markup. */
export function BasisPanel({ rule }: { rule: RuleRow }) {
  const basis = rule.basis ?? [];
  if (basis.length === 0) return null;
  return (
    <section className="basis" aria-label={`Dasar kewajiban ${rule.rule_id}`}>
      <h4>Dasar kewajiban</h4>
      {rule.basis_status === 'source_changed' && (
        <p className="notice">Sumber berubah sejak kompilasi, jadi teks unit tidak ditampilkan.</p>
      )}
      <ol className="basis-list">
        {basis.map((entry) => (
          <li key={`${entry.role}-${entry.unit}`}>
            <strong>{basisLabel(entry)}</strong>
            <small className="history-note">{basisPlace(entry)}</small>
            {entry.text !== null ? (
              <q>
                {entry.text}
                {entry.text_truncated ? '…' : ''}
              </q>
            ) : (
              <span className="muted"> (teks tidak tersedia)</span>
            )}
            {entry.anchor && (
              <small className="history-note">
                Anchor: <q>{entry.anchor}</q>
              </small>
            )}
          </li>
        ))}
      </ol>
    </section>
  );
}

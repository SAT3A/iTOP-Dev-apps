export function Quote({ value, expanded = false }: { value: string; expanded?: boolean }) {
  return expanded ? (
    <q className="v3-quote">{value}</q>
  ) : (
    <details className="v3-quote-fold">
      <summary>Kutipan sumber</summary>
      <q className="v3-quote">{value}</q>
    </details>
  );
}

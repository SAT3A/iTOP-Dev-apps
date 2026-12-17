import type { V3Rule } from '../../../api';
import { Quote } from './Quote';
import { text } from './shared';

export function RuleDetail({
  rule,
  onSource,
}: {
  rule: V3Rule;
  onSource: (section: string, quote?: string | null) => void;
}) {
  return (
    <div className="v3-rule-detail">
      <section>
        <h4>Sumber PRIMARY</h4>
        <p>
          {rule.section_id} · baris {rule.line_start}–{rule.line_end}
        </p>
        <Quote value={rule.source_quote} expanded />
      </section>
      {rule.source_refs.map((ref, index) => (
        <section key={`${ref.role}-${ref.section_id}-${index}`}>
          <h4>source_refs · {ref.role}</h4>
          <button type="button" className="text-button" onClick={() => onSource(ref.section_id, ref.exact_quote)}>
            {ref.section_id} · baris {ref.line_start}–{ref.line_end} · lompat ke sumber
          </button>
          <Quote value={ref.exact_quote} />
        </section>
      ))}
      <section>
        <h4>Criteria</h4>
        <pre>{text(rule.criteria)}</pre>
      </section>
      <section>
        <h4>Evidence sources</h4>
        <pre>{text(rule.evidence_sources)}</pre>
      </section>
      <section>
        <h4>Ambiguities</h4>
        <pre>{text(rule.ambiguities)}</pre>
      </section>
      <section>
        <h4>Usulan model (petunjuk saja)</h4>
        <pre>{text(rule.llm_proposal)}</pre>
      </section>
    </div>
  );
}

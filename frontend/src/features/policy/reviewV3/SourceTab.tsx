import { Fragment, useEffect, useRef } from 'react';
import type { ReviewV3Data } from '../../../api';

export function V3Source({
  data,
  target,
  onTargetSeen,
}: {
  data: ReviewV3Data;
  target?: { section_id: string; quote?: string | null };
  onTargetSeen: () => void;
}) {
  const refs = useRef<Record<string, HTMLElement | null>>({});
  useEffect(() => {
    if (!target) return;
    refs.current[target.section_id]?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    onTargetSeen();
  }, [target, onTargetSeen]);
  return (
    <div className="v3-source" aria-label="Dokumen sumber">
      {data.sections.map((section) => (
        <section
          className="v3-source-section"
          key={section.section_id}
          id={`v3-section-${section.section_id}`}
          ref={(node) => {
            refs.current[section.section_id] = node;
          }}
        >
          <h3>{section.heading || section.section_id}</h3>
          <p className="muted">
            {section.section_id} · baris {section.start_line}–{section.end_line}
          </p>
          <pre className="v3-source-text">
            {section.text.split('\n').map((line, index) => {
              const lineNumber = section.start_line + index;
              const isTargetLine =
                target?.section_id === section.section_id && target.quote && line.includes(target.quote);
              return (
                <Fragment key={lineNumber}>
                  <span className="v3-line-number" aria-hidden="true">
                    {lineNumber}
                  </span>
                  {isTargetLine ? <mark>{line}</mark> : line}
                  {index < section.text.split('\n').length - 1 ? '\n' : ''}
                </Fragment>
              );
            })}
          </pre>
          {target?.section_id === section.section_id && target.quote && !section.text.includes(target.quote) && (
            <p className="notice">
              Kutipan terkait (teks biasa): <q>{target.quote}</q>
            </p>
          )}
        </section>
      ))}
      {data.sections.length === 0 && <p className="empty">Section sumber tidak tersedia pada response ini.</p>}
    </div>
  );
}

import type { ReactNode } from 'react';

export function Modal({ title, children, onClose }: { title: string; children: ReactNode; onClose: () => void }) {
  return (
    <div
      className="v3-modal-backdrop"
      role="presentation"
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <section className="v3-modal" role="dialog" aria-modal="true" aria-label={title}>
        <div className="policy-head">
          <h3>{title}</h3>
          <button type="button" className="quiet-button" onClick={onClose}>
            Tutup
          </button>
        </div>
        {children}
      </section>
    </div>
  );
}

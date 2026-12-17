import { useState } from 'react';
import { workspaceViews } from './lib/views';
import type { View } from './lib/views';

export function Sidebar({ view }: { view: View }) {
  const [open, setOpen] = useState(() => !window.matchMedia('(max-width: 820px)').matches);
  return (
    <aside className={`sidebar ${open ? 'expanded' : 'collapsed'}`} aria-label="Workspace">
      <div className="sidebar-head">
        <a className="wordmark" href="#overview">
          <strong>OPS AUDIT</strong>
          <span>iTop Intelligence</span>
        </a>
        <button
          type="button"
          className="sidebar-toggle"
          aria-expanded={open}
          aria-controls="workspace-nav"
          aria-label={open ? 'Tutup sidebar' : 'Buka sidebar'}
          onClick={() => setOpen(!open)}
        >
          <span aria-hidden="true">{open ? '«' : '☰'}</span>
        </button>
      </div>
      <nav id="workspace-nav" aria-label="Menu Workspace">
        <h2>Workspace</h2>
        {workspaceViews.map((item) => (
          <a
            key={item.id}
            href={`#${item.id}`}
            aria-current={view === item.id ? 'page' : undefined}
            aria-label={item.label}
            title={item.label}
            onClick={() => {
              if (window.matchMedia('(max-width: 820px)').matches) setOpen(false);
            }}
          >
            <span aria-hidden="true">{item.symbol}</span>
            <span className="nav-label">{item.label}</span>
          </a>
        ))}
      </nav>
    </aside>
  );
}

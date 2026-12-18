export const workspaceViews = [
  { id: 'overview', label: 'Overview', symbol: '◫' },
  { id: 'findings', label: 'Audit Findings', symbol: '≡' },
  { id: 'policies', label: 'Policy Management', symbol: '¶' },
  { id: 'attachments', label: 'Tiket & lampiran', symbol: '\u21B3' },
  { id: 'history', label: 'Audit History', symbol: '◷' },
] as const;

export type View = (typeof workspaceViews)[number]['id'];

export function readView(): View {
  return workspaceViews.find((view) => view.id === window.location.hash.slice(1))?.id ?? 'overview';
}

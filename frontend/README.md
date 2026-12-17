# iTop Audit Frontend

React 19, TypeScript, and Vite. No UI or state library. Start FastAPI on port 8000 first (see the backend README).

## Commands

Run from `frontend`.

```
npm ci              # install exact dependencies
npm run dev         # dev server on http://localhost:5173
npm run build       # tsc --noEmit, then vite build into dist/
npm run typecheck   # tsc --noEmit
npm run lint        # ESLint (flat config, React Hooks rules are errors)
npm run lint:fix    # ESLint with --fix
npm run format      # Prettier --write
npm run format:check
npm run preview     # serve the built dist/
```

The dev server forwards `/api/*` to FastAPI at `http://127.0.0.1:8000` and strips the `/api` prefix
(`vite.config.ts`). For a hosted build, route `/api` to FastAPI and strip the prefix.

## Folder structure

```
src/
  main.tsx                 entry point: renders <App />, imports styles
  App.tsx                  dashboard state: Overview and Audit Findings views, hash routing
  Workspace.tsx            Sidebar (navigation)
  api/                     all HTTP calls; import from the folder (`../api`), not from its files
    client.ts              request() and error handling; send() for JSON bodies
    audit.ts               audit runs and results
    outline.ts             Outline search and import
    policy.ts              policies, versions, legacy review, FULL_DOCUMENT_V3 review
    types.ts               shared types and constants; reviewTypes.ts (legacy review), v3Types.ts (V3)
    index.ts               re-exports the public surface
  lib/                     format.ts (formatTime, messageOf), views.ts (workspace views, readView)
  features/
    audit/                 AuditForm, ResultsWorkspace, PolicyFindingsSummary, TicketDetail, AuditHistory
    policy/                PolicyManagement, OutlineImport, PolicyVersionPanel, Stepper, StrategySelect
      reviewLegacy/        Workbench (+ useLegacyReview), RulesTable, RuleEditor, BasisPanel, ...
      reviewV3/            PolicyReviewV3 (+ useV3Review), tabs (Summary, Rules, Issues, Source, History), dialogs
      labels/v3Labels.ts   Indonesian labels for V3 issue, blocker, error, and event codes
    demo/                  DemoReset (temporary reset button)
  styles/styles.css        all styles in one file
```

Policy versions pick their screen from the `compiler_strategy` of the latest compile run:
`FULL_DOCUMENT_V3` opens `reviewV3/`, everything else opens `reviewLegacy/`.
The V3 tab map is in `docs/full-document-v3-ui.md`.

## Rules for changes

- The V3 review never sends source quotes, line numbers, or hashes taken from a response. Rule IDs, quotes, and lines are decided by the server.
  A manual V3 rule sends only an `anchor_hint` typed by the admin. (The legacy workbench still sends a passage `quote` when
  turning uncovered text into a rule or a not-requirement; that is existing behavior.)
- Severity and mandatory must be chosen explicitly. Dialogs start empty and model proposals are shown as hints only.
- Text from the server (policy source, quotes, error messages) is rendered as plain text. Do not use `dangerouslySetInnerHTML`,
  `innerHTML`, `localStorage`, or `sessionStorage`.
- Polling (`useV3Review` every 3000 ms, `useLegacyReview` every 2000 ms) and `AbortController` cleanups must stay in their hooks.

## Using the dashboard

Select one or more statuses before starting an audit. The dashboard defaults to Pending.
Add a ticket number to narrow the selection further. Overview summarizes findings per policy.
Audit Findings shows ticket details and the policy for each result. Policy Management shows published versions, and Audit History
lists runs with their scope and start and finish times. The temporary reset button appears
only when the backend runs with `AUDIT_DEMO_RESET=1`.

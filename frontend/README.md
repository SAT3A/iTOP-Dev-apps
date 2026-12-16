# iTop Audit Frontend

React, TypeScript, and Vite. Start FastAPI on port 8000 using the backend README.
From `frontend`, run `npm ci` and `npm run dev`, then open `http://localhost:5173`.
Vite forwards local `/api` calls to FastAPI.

Select one or more statuses before starting an audit. The dashboard defaults to Pending.
Add a ticket number to narrow the selection further. Overview summarizes findings per policy.
Audit Findings shows ticket details and the policy for each result. Policy Management shows published versions, and Audit History
lists runs with their scope and start and finish times. The temporary reset button appears
only when the backend runs with `AUDIT_DEMO_RESET=1`.

`npm run build` type-checks and builds static files into `dist`.
For a hosted build, route `/api` to FastAPI and strip the prefix.

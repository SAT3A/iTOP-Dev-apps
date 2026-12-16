# iTop Audit Backend

FastAPI, PostgreSQL, and Alembic. Run these commands from `backend` with Python 3.13 active.

```powershell
python -m pip install -r requirements.txt
docker compose up -d --wait
python -m alembic upgrade head
python import_policy.py ../it-operations-ticket-documentation-handover-policy.md
python -m uvicorn main:app
```

Open Swagger UI at `http://127.0.0.1:8000/docs`. The bundled database is for local development. Set `DATABASE_URL` to a PostgreSQL connection URL to use a different database.

PostgreSQL is published on `127.0.0.1:15432`. If Windows reserves that port, set `AUDIT_DB_PORT` to a free port in the PowerShell session before starting Compose, running Alembic, and starting FastAPI.

Set `ITOP_MCP_URL` to the configured HTTPS MCP endpoint for **DEV**. Provide the existing token as `ITOP_PAT_TOKEN` in the process environment through your normal secret setup. The app uses MCP read-only to fetch the ticket live and stores a result, a ticket reference and title, and limited evidence.

1. Review the imported draft with `GET /policy-versions/{version_id}`. Add `?status=pending` to retrieve just that status and its rules.
2. Publish it with `POST /policy-versions/{version_id}/publish`.
3. Call `POST /audit-runs` with `{"statuses":["pending","assigned"]}` to filter the inventory before scanning. The five SOP statuses are accepted. Optionally add `"ticket_ref":"R-038100"` to narrow that scope. Omitting both fields scans all visible iTop tickets. The endpoint returns HTTP 202 and a run ID.
4. Poll `GET /audit-runs/{run_id}` for progress and read completed results with `GET /audit-results?run_id=...`. Tickets outside active rule coverage are counted as scanned but not checked. `GET /audit-runs?include_history=true` includes running, failed, and reset runs.

The import reads sections 6–10 of the original SOP into `policy_status_sections`, one row per status and version. The original full document stays in the source file. Draft requests accept a `sections` array with `ticket_status`, `section_ref`, `title`, and `guidance`. Each rule references a status row in the same version.

The pilot checks for a valid follow-up date or time in the pending reason returned by MCP. It records a finding scoped to that field if the schedule is missing or unrecognized. MCP does not provide journal evidence. The check covers schedule documentation, with no overdue assessment. The rule form configures the rule code, SOP section, and severity. The other four status sections are reference guidance until their evaluators are added. Historical inconclusive outcomes remain in the database and are excluded from the findings API.

Publish and draft edits are serialized per policy. A background run records the versions selected at its start, scans the ticket inventory, and reads details for tickets with an applicable rule. An operation interrupted by process shutdown can leave a run marked `running`. Run the demo with one FastAPI process.

Set `AUDIT_DEMO_RESET=1` for the local demo to enable the temporary reset endpoint and dashboard button. Reset clears results and hides their summaries from the dashboard. It retains run metadata, SOPs, and rules. Leave the variable unset to disable reset.

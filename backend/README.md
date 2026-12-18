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

For local iTop credentials, copy `.env.example` to `.env` once and fill in both values. Start the API with `python -m uvicorn main:app --env-file .env --reload` to load the file. Keep credentials out of `.env.example`.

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

## Ticket inventory and attachment extraction (DEV)

The API queues jobs in PostgreSQL. A single worker reads the MCP inventory and extracts attachments.
Use only on a trusted local machine. The dashboard API has no user authentication and exposes extracted
ticket text. Keep both servers on loopback. The demo audit reset does not clear this inventory.

The worker uses ITOP_PAT_TOKEN for MCP only. For downloads, set ITOP_REST_TOKEN in backend/.env
to a token approved for REST/JSON and read access to Attachment.contents in DEV. Only reuse the
MCP PAT if it is also authorized for REST. With no REST token, metadata sync can still run and
the first download pauses the queue. The worker uses POST /webservices/rest.php?version=1.3
with Auth-Token and core/get for a single Attachment ID. It does not use UI sessions.

From the backend directory with PostgreSQL running, run the following in PowerShell.

    .\.venv313\Scripts\python.exe -m alembic upgrade head
    docker compose build worker
    docker compose run --rm --no-deps worker --probe 14466
    docker compose up -d worker

The build tests PNG, JPEG and mixed PDFs. The probe prints only extraction metrics on success.
After changing .env recreate the worker with docker compose up -d --force-recreate worker and
retry the blocked file in the dashboard. If REST is unavailable, request a supported read-only
attachment download tool from the iTop administrator.

Open http://localhost:5173/#attachments and select **Semua waktu** for the initial sync.
Use **Sinkronkan tiket** again to read changes since the last successful sync for that period or
all periods, with a five-minute overlap. Today, 7 days and 30 days include today from midnight WIB.
The worker interprets iTop timestamps as WIB. The attachment-only checkbox filters local results.
The worker checks attachment metadata across the selected period on every sync because adding files
may not update the ticket timestamp. It assumes immutable attachment IDs and creation dates.
A new ID or changed creation date queues extraction. Matching SHA-256 hashes reuse completed text.
The inventory is historical. Records disappearing upstream remain locally until separately purged.
No automatic schedule is configured. Extraction starts automatically after sync.

- POST /ticket-sync?period=all accepts all, today, 7d or 30d. Add &full_refresh=true to reread ticket metadata.
- GET /ticket-sync/{id} shows progress. GET /tickets accepts period, has_attachment, limit and offset.
- GET /tickets/{local_ticket_id}/attachments lists files. GET /attachments/{uuid} includes plain text.
- GET /attachments/statistics includes the latest job, global counts and any blocked download.
- POST /attachments/{uuid}/retry queues a failed, unsupported or blocked item again.

The worker uses the bundled Compose database. Temporary files live in container tmpfs.
Default limits are 25 MiB per file and 250 PDF pages. PDF pages below 50 non-whitespace
characters use OCR and keep the longer result. DOCX reads body and table paragraphs.
No LLM is called. Extracted text is available for review independently of the existing audit rules.

Run `.\.venv313\Scripts\python.exe -m unittest -v test_attachments` after migration.
The database test uses session-local temporary tables and simulated MCP and download responses.

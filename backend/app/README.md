# Backend package map

Run backend commands from `backend/`.

- `app.main` — FastAPI application and pilot routes.
- `app.db`, `app.envfile` — database connection and `backend/.env` loading.
- `app.integrations` — iTop, Outline, and source-text adapters.
- `app.policy.shared` — common contracts, splitting, assembly, anchors, obligations, units, batching, and registry.
- `app.policy.bedrock` — Bedrock configuration, extraction, and wire schemas.
- `app.policy.v2`, `app.policy.legacy`, `app.policy.v3` — compiler pipelines and supporting logic.
- `app.policy.service`, `app.policy.api`, `app.policy.source_import` — policy services and HTTP route modules.
- `app.cli` — backend command-line modules (`check_bedrock`, `compare_sme`, `diagnose_compile`, `export_schema`, `import_policy`, `status_sections`).
- `tests/fixtures` — policy fixtures used by the test suite.

## Import direction

- `app.policy.shared` must not import `v2`, `legacy`, or `v3`.
- `app.policy.v2`, `app.policy.legacy`, and `app.policy.v3` may import `shared` and `bedrock`.
- `app.integrations` must not import `app.policy`.
- `app.db` must not import `app.policy`.
- The existing `app.policy.service` ↔ `app.policy.v3.*` cycle is intentionally retained; do not repair it as part of file relocation.

## Commands

From `backend/`:

```powershell
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload
.\venv\Scripts\python.exe -m app.cli.check_bedrock
.\venv\Scripts\python.exe -m app.cli.diagnose_compile
.\venv\Scripts\python.exe -m app.cli.import_policy ..\it-operations-ticket-documentation-handover-policy.md
.\venv\Scripts\python.exe -m app.cli.compare_sme
.\venv\Scripts\python.exe -m app.cli.export_schema
```
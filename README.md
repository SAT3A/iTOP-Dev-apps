# Auditor Lab

A local Windows development repo for the iTop AI Policy Auditor: a FastAPI backend,
PostgreSQL database, and React/Vite frontend. The backend contains the pilot audit
engine and policy-ingestion/compiler workflows (legacy, V2, and FULL_DOCUMENT_V3).

## Prerequisites

- Windows, PowerShell, and Docker Desktop with Docker Compose v2.
- Python available to create/use `backend\venv` (the checked-in project scripts use
  that existing environment).
- Node.js and npm for the frontend.
- Bedrock and iTop DEV credentials only for workflows that need those external
  services. Keep credentials in local environment configuration; never commit them.

## Start the local stack

From the repository root, start PostgreSQL:

```powershell
docker compose up -d db
```

The root `compose.yaml` publishes PostgreSQL on `127.0.0.1:15432` by default and
stores its data under the ignored `data\postgres\` directory. From `backend`,
install dependencies and apply migrations:

```powershell
Set-Location backend
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m alembic upgrade head
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Swagger is at <http://127.0.0.1:8000/docs>. Backend CLI tools are run from `backend` via `python -m app.cli.<tool>`. The ASGI module
is `app.main:app` when the current directory is `backend`.

For a locked environment, install `backend\requirements.lock.txt` instead of the
range-based `requirements.txt`. The lock was generated from the existing backend
virtual environment; refresh it only after an intentional dependency change, and
exclude editable/local packages.

In a second terminal, start the frontend:

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run dev -- --host 127.0.0.1
```

Open <http://127.0.0.1:5173/>.

## Tests

From `backend`, run the isolated backend tests with:

```powershell
.\scripts\test_env.ps1
```

The runner uses a disposable `audit_t_*` database and removes it afterward. It
requires the local PostgreSQL service and refuses unsafe base database settings.

## Data, backup, and restore

`data\` is local runtime state and ignored by Git except for `data\README.md` and
`.gitkeep`. It contains the PostgreSQL bind mount, backups, diagnosis outputs, and
temporary scripts. Read [`data/README.md`](data/README.md) for safe custom-format
backup/restore guidance. Never use `docker compose down -v` or remove the database
volume as part of routine cleanup. Keep separate backup copies off this machine.

## Repository map

- `backend\` — FastAPI, database access, Alembic migrations, policy compiler, tests.
- `backend\app\` — ASGI app, database/environment helpers, integrations, policy packages, and CLI modules.
- `backend\tests\fixtures\` — policy documents and expected compiler output used by tests.
- `frontend\` — React/Vite application.
- `docs\` — active V3/API/database references and archived historical documents;
  see [`docs/README.md`](docs/README.md).
- `data\` — ignored database, backup, and diagnosis runtime data.
- `compose.yaml` — root-level PostgreSQL service.

## Git and safety

Work on the agreed project branch (`david`). Review `git status --short` before
hand-off. Do not commit, push, or merge without the maintainer's explicit direction.
Never commit secrets, database dumps, local data, virtual environments, or generated
diagnosis output. Do not delete legacy database containers or volumes casually.

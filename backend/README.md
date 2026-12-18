# iTop Audit Backend

FastAPI, PostgreSQL, and Alembic. Commands use the existing `backend\venv` virtual environment.

```powershell
# From repository root:
docker compose up -d db

# From backend:
.\venv\Scripts\python.exe -m pip install -r requirements.txt
# For an exact snapshot instead, use: pip install -r requirements.lock.txt
.\venv\Scripts\python.exe -m alembic upgrade head
.\venv\Scripts\python.exe -m app.cli.import_policy ..\it-operations-ticket-documentation-handover-policy.md
.\venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Open Swagger UI at `http://127.0.0.1:8000/docs`. The bundled database is for local development. Set `DATABASE_URL` to a PostgreSQL connection URL to use a different database.

PostgreSQL is published on `127.0.0.1:15432`. If Windows reserves that port, set `AUDIT_DB_PORT` to a free port in the PowerShell session before starting Compose, running Alembic, and starting FastAPI.

Set `ITOP_MCP_URL` to the configured HTTPS MCP endpoint for **DEV**. Provide the existing token as `ITOP_PAT_TOKEN` in the process environment through your normal secret setup. The app uses MCP read-only to fetch the ticket live and stores a result, a ticket reference and title, and limited evidence.

### Import policy dari Outline

Isi `OUTLINE_URL` (HTTPS, mis. `https://wiki.mov.co.id`) dan `OUTLINE_API_KEY` di `backend/.env` (salin dari `.env.example`; `.env` sudah di-gitignore). Backend dan Alembic membaca file ini otomatis saat start, dan Docker Compose memakainya untuk `AUDIT_DB_PORT`. Variabel yang sudah di-set di terminal tetap menang atas isi `.env`. Jangan taruh key di source, log, atau screenshot. Jalankan `python -m alembic upgrade head` (revisi `0004_policy_source`) lebih dulu.

Tiga API Outline yang dipakai, semuanya `POST /api/<method>` dengan `Authorization: Bearer <key>`:

1. `auth.info` untuk cek koneksi, lewat `GET /outline/status`.
2. `documents.search_titles` untuk cari judul, lewat `GET /outline/documents?query=<judul>`. Hasilnya berisi ID dokumen.
3. `documents.export` (`Accept: text/markdown`, body `{"id": ...}`) untuk mengambil Markdown, lewat `POST /policies/import-outline` dengan `{"document_id": "...", "title": "..."}`. Backend mencari ulang judul itu dan hanya melanjutkan jika ID-nya ada di hasil. Judul dan metadata disimpan dari hasil search Outline.

Markdown disimpan sebagai versi **draft** (`source_markdown`, `source_hash`, `source_meta`). Dokumen yang sama diambil ulang menjadi versi baru hanya jika hash isinya berubah. `GET /policy-versions/{id}/source` mengembalikan metadata dan preview singkat, bukan seluruh Markdown. Versi dari Outline belum bisa di-publish (HTTP 409) sampai Policy Compiler dan review tersedia. Gambar hanya dicatat di `source_meta.image_refs`. Tes: `python -m unittest discover -s tests`.

1. Review the imported draft with `GET /policy-versions/{version_id}`. Add `?status=pending` to retrieve just that status and its rules.
2. Publish it with `POST /policy-versions/{version_id}/publish`.
3. Call `POST /audit-runs` with `{"statuses":["pending","assigned"]}` to filter the inventory before scanning. The five SOP statuses are accepted. Optionally add `"ticket_ref":"R-038100"` to narrow that scope. Omitting both fields scans all visible iTop tickets. The endpoint returns HTTP 202 and a run ID.
4. Poll `GET /audit-runs/{run_id}` for progress and read completed results with `GET /audit-results?run_id=...`. Tickets outside active rule coverage are counted as scanned but not checked. `GET /audit-runs?include_history=true` includes running, failed, and reset runs.

The import reads sections 6–10 of the original SOP into `policy_status_sections`, one row per status and version. The original full document stays in the source file. Draft requests accept a `sections` array with `ticket_status`, `section_ref`, `title`, and `guidance`. Each rule references a status row in the same version.

The pilot checks for a valid follow-up date or time in the pending reason returned by MCP. It records a finding scoped to that field if the schedule is missing or unrecognized. MCP does not provide journal evidence. The check covers schedule documentation, with no overdue assessment. The rule form configures the rule code, SOP section, and severity. The other four status sections are reference guidance until their evaluators are added. Historical inconclusive outcomes remain in the database and are excluded from the findings API.

Publish and draft edits are serialized per policy. A background run records the versions selected at its start, scans the ticket inventory, and reads details for tickets with an applicable rule. An operation interrupted by process shutdown can leave a run marked `running`. Run the demo with one FastAPI process.

Set `AUDIT_DEMO_RESET=1` for the local demo to enable the temporary reset endpoint and dashboard button. Reset clears results and hides their summaries from the dashboard. It retains run metadata, SOPs, and rules. Leave the variable unset to disable reset.

### Policy compiler (end to end)

Alur: Outline -> versi `DRAFT` -> `POST /policy-versions/{id}/compile` -> `COMPILING` (SPLIT, MAP, EXTRACT, VALIDATE, OMISSION_CHECK) -> `IN_REVIEW` -> `POST /policy-versions/{id}/activate` -> `ACTIVE`.

- Compile berjalan sebagai background task dan bisa dipantau lewat `GET /policy-versions/{id}/review` (`run.stage`). `POST /compile-runs/{id}/cancel` membatalkan. Run yang terhenti saat proses mati ditandai FAILED pada start berikutnya.
- Extractor dipilih lewat `COMPILER_EXTRACTOR`; default-nya `bedrock` (LLM), sedangkan `heuristic-mock` adalah implementasi deterministik untuk tes. Interface ada di `app/policy/bedrock/extractors.py`. Bedrock memerlukan konfigurasi model, region, dan kredensial lokal yang disediakan lewat environment.
- Review: `PATCH /policy-rules/{id}`, `POST /policy-rules/{id}/review`, `POST /policy-versions/{id}/rules/bulk-review`, `POST /policy-versions/{id}/rules` (rule manual), `POST /policy-versions/{id}/not-requirements`, `POST /policy-unresolved/{id}/resolve`.
- Aktivasi ditolak (HTTP 409) selama ada flag penghalang. Aktivasi menonaktifkan versi aktif sebelumnya (SUPERSEDED).
- Identitas admin sementara: header `X-Actor`, atau `AUDIT_DEV_ACTOR`. Belum ada auth.
- Rule hasil compile BELUM dipakai oleh `POST /audit-runs`. Audit masih memakai tabel `audit_rules` dari pilot.
- Tes: `scripts\test_env.ps1` menjalankan suite pada database disposable terpisah. Tes yang membutuhkan schema terkini perlu migrasi sampai head (`0006_full_document_v3`). `test_policy_e2e.py` meninggalkan policy berjudul `E2E TEST` hanya pada database yang dipakai langsung.

### Extractor Bedrock

`COMPILER_EXTRACTOR=bedrock` (bawaan). `heuristic-mock` hanya untuk tes.

1. `python -m pip install -r requirements.txt` (boto3 1.39.0 atau lebih baru untuk API key).
2. Isi di `backend/.env`: `AWS_BEARER_TOKEN_BEDROCK` (atau `AWS_PROFILE`), `BEDROCK_REGION`, `BEDROCK_MODEL_IDS` (pisahkan koma). Opsional: `BEDROCK_MODEL_MAP`, `BEDROCK_MODEL_EXTRACT`, `BEDROCK_MODEL_OMISSION` (peran kosong = model pertama; model lain jadi cadangan berurutan), `BEDROCK_MAX_TOKENS` (bawaan 8000), `BEDROCK_TEMPERATURE` (tidak dikirim bila kosong).
3. `python -m app.cli.check_bedrock` mengetes setiap model di daftar dengan satu permintaan kecil.
4. Restart uvicorn, lalu Compile dari UI.

Cara kerja: tiga tahap model (MAP, EXTRACT per batch section, OMISSION_CHECK). Jawaban diminta mengikuti schema "wire" (`app/policy/bedrock/schema.py`, terjemahan dari kontrak sesuai batas Bedrock), lalu divalidasi penuh dengan kontrak dan pemeriksa kutipan. Jawaban yang gagal dikirim ulang ke model yang sama dengan pesan kesalahannya (maksimal 2 kali), lalu model cadangan, lalu run gagal. Throttling dicoba ulang dengan jeda; error autentikasi menghentikan run. Pemakaian token dan model per panggilan disimpan di `compile_runs.validation_report.llm`. Panggilan pertama dengan schema baru bisa sekitar 90 detik (kompilasi grammar), read timeout klien 180 detik.

Belum pernah dijalankan terhadap Bedrock. Tes `test_policy_bedrock*.py` memakai klien palsu.

### FULL_DOCUMENT_V3

Strategi compiler dipilih dengan `COMPILER_STRATEGY`: `LEGACY` adalah default dan
mempertahankan pipeline yang sudah ada; `FULL_DOCUMENT_V3` mengaktifkan pipeline
full-document V3. Aktifkan hanya setelah pengujian end-to-end dan persetujuan
operasional. V3 memindai dokumen penuh, meng-enrich kandidat, memeriksa kelengkapan,
dan memakai kontrak serta persistensi V3 yang didokumentasikan di `docs/`.

Kontrol opsional V3 di `.env.example` mencakup `COMPILER_COMPLETENESS`, batas token
`COMPILER_*_MAX_TOKENS`, dan `COMPILER_CONTEXT_WINDOW_TOKENS`. Jalur V3 memakai
pengaman anggaran/deadline bersama yang tersedia di konfigurasi. Jangan menaruh
kredensial di file contoh atau dokumentasi.

### Policy compiler V2 (tahap 1, di balik flag)
`COMPILER_PIPELINE=v2` memakai inventaris unit ber-ID: model hanya merujuk `unit_id`, backend menyalin kutipan dari teks unit. Bawaan tetap `v1`. Tanpa migrasi baru; ledger dan metrik ada di `compile_runs.validation_report.v2`. Replay offline (tanpa Bedrock): `venv\Scripts\python.exe -m app.cli.diagnose_compile`; replay live hanya dengan `--live` oleh pemilik. Catatan V2 historis ada di `../docs/archive/compiler-v2-stage1.md`. Tes terisolasi: `scripts\test_env.ps1`.

### Database lokal dan tes terisolasi

Database lokal `audit` memakai root `compose.yaml` (service `db`) dan bind mount `../data/postgres` ke `/var/lib/postgresql/data`. Jalankan `docker compose up -d db` dari root repo. Data tetap ada saat container dihentikan; jangan menjalankan `docker compose down -v` atau menghapus direktori data.

Jalankan suite tes terisolasi dengan PowerShell dari folder `backend`: `./scripts/test_env.ps1`. Skrip menyalakan service bila perlu, membuat database sementara `audit_t_<id>`, menerapkan migrasi dan menjalankan tes, lalu menghapus database itu. `DATABASE_URL` dibatasi ke database sementara pada proses tes.

Backup/restore dan verifikasi hash dijelaskan di [`../data/README.md`](../data/README.md). Simpan dump hanya di `data\backups\`; jangan menyalurkan dump biner melalui stdout PowerShell.

### Ticket inventory and attachment extraction (DEV)

The API queues sync and extraction jobs in PostgreSQL. A single worker reads the iTop
inventory and extracts attachments. Use only on a trusted local machine: the dashboard API
has no user authentication and exposes extracted ticket text. Keep both servers on loopback.
The demo audit reset does not clear this inventory.

The worker uses `ITOP_PAT_TOKEN` for MCP only. For downloads, set `ITOP_REST_TOKEN` in
the Compose env file (`backend/.env`, supplied with `--env-file backend/.env`) to a token
approved for REST/JSON and read access to `Attachment.contents` in DEV. Reuse the MCP PAT
only if it is also authorized for REST. Without a REST token, metadata sync can still run;
the first download pauses the queue. Downloads use `POST /webservices/rest.php?version=1.3`
with `Auth-Token` and `core/get` for one Attachment ID. UI sessions are not used.

From the repository root, with PostgreSQL running:

First apply the backend migration from the `backend` directory with `./venv/Scripts/python.exe -m alembic upgrade head`.

    docker compose --env-file backend/.env -f compose.yaml --profile extraction build worker
    docker compose --env-file backend/.env -f compose.yaml --profile extraction run --rm --no-deps worker --probe 14466
    docker compose --env-file backend/.env -f compose.yaml --profile extraction up -d worker

The image check exercises PNG, JPEG, and mixed PDFs. The probe prints extraction metrics on
success. After changing `.env`, recreate the worker with
`docker compose --env-file backend/.env -f compose.yaml --profile extraction up -d
--force-recreate worker` and retry the blocked file in the dashboard. If REST is unavailable,
request a supported read-only attachment download tool from the iTop administrator.

Open `http://localhost:5173/#attachments` and select **Semua waktu** for initial sync.
Select **Sinkronkan tiket** again to read changes since the last successful sync for the
selected period or all periods, with a five-minute overlap. Today, 7 days, and 30 days
include today from midnight WIB. The worker interprets iTop timestamps as WIB. The
attachment-only checkbox filters local results. Attachment metadata is reconciled across
the selected period every sync because adding files may not update a ticket timestamp. The
worker assumes immutable attachment IDs and creation dates. A new ID or changed creation
date queues extraction; matching SHA-256 hashes reuse completed text. Inventory is
historical: records disappearing upstream remain locally until separately purged. No
automatic schedule is configured. Extraction starts automatically after sync.

- `POST /ticket-sync?period=all` accepts `all`, `today`, `7d`, or `30d`; add `&full_refresh=true` to reread ticket metadata.
- `GET /ticket-sync/{id}` shows progress. `GET /tickets` accepts `period`, `has_attachment`, `limit`, and `offset`.
- `GET /tickets/{local_ticket_id}/attachments` lists files. `GET /attachments/{uuid}` includes plain text.
- `GET /attachments/statistics` includes the latest job, global counts, and any blocked download.
- `POST /attachments/{uuid}/retry` queues a failed, unsupported, or blocked item again.

The worker uses the root Compose database. Temporary files live in container tmpfs.
Defaults are 25 MiB per file and 250 PDF pages. PDF pages below 50 non-whitespace
characters use OCR and keep the longer result. DOCX reads body and table paragraphs. No LLM
is called. Extracted text is available for review independently of existing audit rules.

Run the attachment tests through the disposable-database wrapper from `backend`:

    ./venv/Scripts/python.exe scripts/test_env.py -- tests.test_attachments

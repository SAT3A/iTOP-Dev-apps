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
- Extractor dipilih lewat `COMPILER_EXTRACTOR`. Yang tersedia hanya `heuristic-mock`: aturan kata kunci, BUKAN LLM. Interface ada di `policy/extractors.py`; implementasi Bedrock menunggu model ID, region, dan persetujuan keamanan.
- Review: `PATCH /policy-rules/{id}`, `POST /policy-rules/{id}/review`, `POST /policy-versions/{id}/rules/bulk-review`, `POST /policy-versions/{id}/rules` (rule manual), `POST /policy-versions/{id}/not-requirements`, `POST /policy-unresolved/{id}/resolve`.
- Aktivasi ditolak (HTTP 409) selama ada flag penghalang. Aktivasi menonaktifkan versi aktif sebelumnya (SUPERSEDED).
- Identitas admin sementara: header `X-Actor`, atau `AUDIT_DEV_ACTOR`. Belum ada auth.
- Rule hasil compile BELUM dipakai oleh `POST /audit-runs`. Audit masih memakai tabel `audit_rules` dari pilot.
- Tes: `python -m unittest discover -s tests`. Tes yang butuh database (`test_policy_schema.py`, `test_policy_e2e.py`) otomatis di-skip jika database atau migrasi 0005 belum ada. `test_policy_e2e.py` meninggalkan policy berjudul `E2E TEST`.

### Extractor Bedrock

`COMPILER_EXTRACTOR=bedrock` (bawaan). `heuristic-mock` hanya untuk tes.

1. `python -m pip install -r requirements.txt` (boto3 1.39.0 atau lebih baru untuk API key).
2. Isi di `backend/.env`: `AWS_BEARER_TOKEN_BEDROCK` (atau `AWS_PROFILE`), `BEDROCK_REGION`, `BEDROCK_MODEL_IDS` (pisahkan koma). Opsional: `BEDROCK_MODEL_MAP`, `BEDROCK_MODEL_EXTRACT`, `BEDROCK_MODEL_OMISSION` (peran kosong = model pertama; model lain jadi cadangan berurutan), `BEDROCK_MAX_TOKENS` (bawaan 8000), `BEDROCK_TEMPERATURE` (tidak dikirim bila kosong).
3. `python check_bedrock.py` mengetes setiap model di daftar dengan satu permintaan kecil.
4. Restart uvicorn, lalu Compile dari UI.

Cara kerja: tiga tahap model (MAP, EXTRACT per batch section, OMISSION_CHECK). Jawaban diminta mengikuti schema "wire" (`policy/bedrock_schema.py`, terjemahan dari kontrak sesuai batas Bedrock), lalu divalidasi penuh dengan kontrak dan pemeriksa kutipan. Jawaban yang gagal dikirim ulang ke model yang sama dengan pesan kesalahannya (maksimal 2 kali), lalu model cadangan, lalu run gagal. Throttling dicoba ulang dengan jeda; error autentikasi menghentikan run. Pemakaian token dan model per panggilan disimpan di `compile_runs.validation_report.llm`. Panggilan pertama dengan schema baru bisa sekitar 90 detik (kompilasi grammar), read timeout klien 180 detik.

Belum pernah dijalankan terhadap Bedrock. Tes `test_policy_bedrock*.py` memakai klien palsu.

### Policy compiler V2 (tahap 1, di balik flag)
`COMPILER_PIPELINE=v2` memakai inventaris unit ber-ID: model hanya merujuk `unit_id`, backend menyalin kutipan dari teks unit. Bawaan tetap `v1`. Tanpa migrasi baru; ledger dan metrik ada di `compile_runs.validation_report.v2`. Replay offline (tanpa Bedrock): `python diagnose_compile.py`; replay live hanya dengan `--live` oleh pemilik. Runbook, kontrak DTO, variabel `V2_*` dan batasan: `docs/compiler-v2-stage1.md`. Tes: `python -m unittest discover -s tests` (butuh `markdown-it-py`, lihat `requirements.txt`).

### Database lokal dan tes terisolasi

Database lokal `audit` disimpan pada named Docker volume `backend_audit_data` (service `db`, path data PostgreSQL `/var/lib/postgresql/data`). Data bertahan saat container dihentikan/dihapus biasa; jangan menjalankan `docker compose down -v`, karena opsi `-v` menghapus volume Compose beserta database.

Jalankan migrasi dan suite tes hanya terhadap database terpisah dengan PowerShell dari folder `backend`: `./scripts/test_env.ps1`. Skrip menyalakan service bila perlu, membuat `audit_test` bila belum ada, lalu mengatur `DATABASE_URL` hanya di proses skrip dan proses anaknya. Skrip menolak menjalankan Alembic/tes jika target bukan `audit_test`.

Backup database `audit` dari PowerShell di folder `backend` (gunakan nama file bertimestamp):

```powershell
New-Item -ItemType Directory -Force .\backups | Out-Null
docker exec backend-db-1 pg_dump -U audit -d audit -Fc -f /tmp/audit.dump
docker cp backend-db-1:/tmp/audit.dump .\backups\audit-YYYYMMDD-HHMMSS.dump
docker exec backend-db-1 rm -f /tmp/audit.dump
```

Folder `backups/` diabaikan Git karena dump memuat data SOP. Untuk restore, pulihkan lebih dulu ke database kosong terpisah (jangan timpa `audit` tanpa persetujuan pemilik): `docker cp .\backups\<dump> backend-db-1:/tmp/audit.dump`, `docker exec backend-db-1 psql -U audit -d postgres -c "CREATE DATABASE audit_restore"`, lalu `docker exec backend-db-1 pg_restore -U audit -d audit_restore --no-owner /tmp/audit.dump`. Simpan dump di lokasi aman dan hapus salinan sementara di container setelah selesai.

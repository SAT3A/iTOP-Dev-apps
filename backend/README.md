# Backend inventaris dan fakta tiket

FastAPI menyinkronkan tiket iTop, menyajikan inventaris lokal dan menyiapkan fakta deterministik untuk audit. Fitur yang tersedia mencakup snapshot konsisten, normalisasi, deteksi dan masking data sensitif, fakta statis dan temporal, reuse berdasarkan SHA-256 dan versi, observasi historis, diagnostik jurnal serta preview input ringkas dengan deduplikasi teks identik. Evaluasi kebijakan, rule engine, integrasi LLM dan dashboard belum diimplementasikan.

```mermaid
flowchart LR
  I[iTop DEV] --> S[Sync Engine]
  S -->|commit atomik| P[(PostgreSQL inventory)]
  S -->|opsional| Q[(Antrean preprocessing)]
  Q --> W[Worker]
  W --> A[Authorized Ticket Snapshot Service]
  J[Permintaan manual dengan JWT] --> A
  P --> A
  A --> K[Fingerprint dan kompatibilitas]
  K -->|miss| F[Ekstraksi fakta dan masking]
  F --> R[(Penyimpanan fakta reusable)]
  K -->|hit| R
  R -->|akses berizin sesuai permintaan| C[Compact LLM Input Builder]
```

## Instalasi Windows

Gunakan Python 3.13 dan PostgreSQL lokal (diuji di versi 19). Siapkan database kosong dengan role pemilik skema. Migrasi tidak meminta ekstensi tambahan. Dari root repo di PowerShell jalankan

```powershell
Set-Location backend
py -3.13 -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r requirements.txt
if (!(Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
```

Sesuaikan `backend/.env` secara lokal sebelum menjalankan aplikasi. Jangan commit nilai rahasia. Environment proses menang atas file. Restart proses setelah perubahan kecuali untuk izin privat interaktif yang dibaca ulang.

- Isi DATABASE_URL untuk database tujuan dengan karakter khusus pada nama pengguna dan password di-URL-encode. Tanpa URL, app/db.py menggunakan koneksi lokal pengembangan dengan AUDIT_DB_PORT (default 15432). Jangan gunakan fallback ini di produksi.
- Isi ITOP_BASE_URL HTTPS secara eksplisit dan ITOP_REST_TOKEN dari konfigurasi layanan yang disetujui. Jangan mengandalkan fallback DEV. ITOP_SOURCE_TIMEZONE default Asia/Jakarta untuk fakta. Watermark incremental memakai Asia/Jakarta.
- Gunakan AUTH_JWT_SECRET acak unik minimal 32 karakter. AUTH_TOKEN_EXPIRE_MINUTES default 480 dan harus positif. Login POST /auth/login memeriksa kredensial ke iTop. Gunakan Bearer JWT aplikasi untuk /auth/me, inventaris, sync dan jurnal publik.
- TICKET_PRIVATE_LOG_USERS berisi username yang diizinkan dipisah koma. Nilai kosong menolak akses privat. Perubahan file dibaca pada pemeriksaan berikutnya kecuali ada override environment proses. Izin worker terpisah.

## Inisialisasi dan API

Dengan utilitas PostgreSQL pada PATH, contoh berikut membuat database baru bila belum ada. Sesuaikan role dan port dengan DATABASE_URL. Periksa target dan backup sebelum upgrade. Riwayat aktif dimulai pada 0007. Database lebih lama membutuhkan source lama untuk mencapai 0007. Jangan melewati migrasi dengan stamp. Revisi 0009 membuang inventaris legacy dan 0010 menghapus tabel lama secara permanen. Pemulihan memerlukan backup.

```powershell
createdb -h 127.0.0.1 -p 5432 -U USER audit
& $py -m alembic heads
& $py -m alembic current
& $py -m alembic upgrade head
& $py -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Head yang diharapkan `0012_preprocessing`. Cek GET /health dan Swagger di http://127.0.0.1:8000/docs. POST /v2/tickets/sync memulai sync pertama penuh untuk UserRequest, Incident, Problem, NormalChange, EmergencyChange dan RoutineChange. Berikutnya incremental dengan overlap lima menit. Gunakan GET /v2/tickets/sync/latest untuk progres dan GET /v2/tickets/inventory untuk daftar. Parameter full_refresh=true memindai ulang sumber. Perubahan lama yang tidak dikirim pada incremental baru terdeteksi jika masuk staging. Sync tidak menghapus tiket yang hilang dari respons. Indikator lampiran tidak mengunduh berkas.

## Worker dan antrean

Fitur default mati. Aktifkan AUDIT_AUTO_PREPROCESS_ENABLED=true pada proses sync dan worker setelah migrasi, lalu restart. Gunakan terminal terpisah di backend. Contoh organisasi 501 dan ID lokal 30144 hanya untuk data sintetis. Ganti sesuai izin. Worker membutuhkan AUDIT_WORKER_ORG_IDS berupa daftar angka positif tanpa spasi. AUDIT_WORKER_PRIVATE default false. Gunakan true hanya dengan izin eksplisit. Hentikan dan restart worker untuk mencabut grant. Semua worker harus berbagi konteks otorisasi yang sama.

```powershell
$py = '.\.venv\Scripts\python.exe'
$env:AUDIT_AUTO_PREPROCESS_ENABLED = 'true'
$env:AUDIT_WORKER_ORG_IDS = '501'
$env:AUDIT_WORKER_PRIVATE = 'false'
& $py scripts/enqueue_preprocessing.py --limit 10 --dry-run
& $py scripts/enqueue_preprocessing.py --ticket-id 30144
& $py scripts/run_preprocessing_worker.py --once
& $py scripts/run_preprocessing_worker.py --max-jobs 10
& $py scripts/run_preprocessing_worker.py
```

Ctrl+C menghentikan pengambilan job setelah pekerjaan aktif. Default batch 10, concurrency 1, polling 5 detik, maksimal 3 percobaan dan lease 300 detik. Backfill --limit tanpa --dry-run memasukkan tiket tanpa job. Tidak ada backfill otomatis. Menonaktifkan fitur menyisakan antrean lama. Setelah penyebab kegagalan diperbaiki gunakan --failed dengan --ticket-id atau --limit. Pantau via psql

```sql
SELECT status, outcome, error_code, count(*) AS jobs,
       count(*) FILTER (WHERE lease_until < now()) AS expired
FROM audit_preprocessing_jobs GROUP BY status, outcome, error_code;
```

Jika antrean tidak bergerak, cek head, flag pada kedua proses, izin organisasi, koneksi dan lease. Job bisa diproses ulang setelah lease berakhir. Detail ada di [panduan worker](../docs/task-05-1-automatic-background-preprocessing.md).

## Inspector dan preview

Masukkan token JWT aplikasi tanpa prefiks Bearer saat prompt tersembunyi. Gunakan ID lokal. Inspector dapat menyimpan fakta dan observasi. Hasil masking, diagnostik dan compact tetap dapat memuat data privat. Jangan mengunggah atau mengarsipkan output ke Git.

```powershell
& $py scripts/inspect_ticket_facts.py --ticket-id 30144 --view summary
& $py scripts/inspect_ticket_facts.py --ticket-id 30144 --view diagnostics
& $py scripts/inspect_ticket_facts.py --ticket-id 30144 --view compact-stats
& $py scripts/inspect_ticket_facts.py --ticket-id 30144 --view compact
```

## Validasi lokal

Gunakan klaster PostgreSQL uji terpisah dengan DATABASE_URL bernama dasar audit dan role uji yang sudah dapat membuat database. Runner menghubungi database postgres lalu membuat dan menghapus database acak audit_t_*. Jangan gunakan database aplikasi atau opsi shared. Jika izin tidak cukup, pilih klaster uji yang sesuai.

```powershell
& $py -m pip install -r requirements-dev.txt
& $py -m pip check
& $py -m ruff check .
& $py scripts/test_env.py
& $py scripts/test_env.py -p benchmark_preprocessing.py
```

Jika login gagal, periksa URL, token layanan dan secret JWT tanpa mencetak nilainya. Untuk masalah koneksi cek host, port dan database tujuan. Tabel antrean yang hilang menandakan migrasi belum mencapai 0012.

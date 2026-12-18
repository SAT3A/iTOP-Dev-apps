# OPS AUDIT — Handover proyek

## Tujuan dan kondisi sekarang

OPS AUDIT adalah aplikasi demo untuk memeriksa dokumentasi tiket iTop DEV terhadap SOP operasional. User memilih status tiket, menjalankan audit, lalu membuka ringkasan atau melihat tiket yang melanggar rule. Aplikasi membaca iTop lewat MCP. PostgreSQL menyimpan versi SOP, rules, riwayat audit, dan bukti ringkas untuk tiap keputusan.

**Audit tiket saat ini memakai evaluator rule Python; hasil compiler policy tidak otomatis dipakai oleh audit run.** Nama tombol **Run AI Audit** mengikuti desain produk. Pipeline policy dapat memakai Bedrock untuk menyusun kandidat melalui extractor yang dikonfigurasi; itu bukan evaluator LLM untuk tiket. Scheduler, audit CMDB, dan pemeriksaan lengkap untuk semua status belum tersedia.

## Jalankan di Windows

Prasyarat: Docker Desktop, PowerShell, Python untuk `backend\venv`, dan Node.js untuk frontend. Akses iTop MCP DEV atau AWS Bedrock hanya diperlukan untuk alur yang memanggil layanan tersebut. Jalankan backend dan frontend di terminal terpisah. PostgreSQL memakai bind mount lokal `data\postgres` dari root `compose.yaml`.

### Backend dan PostgreSQL

Jalankan PostgreSQL dari root repo, lalu backend dari direktori `backend`:

```powershell
docker compose up -d db
Set-Location backend
& .\venv\Scripts\python.exe -m alembic upgrade head
```

Dependency rentang ada di `backend\requirements.txt`; snapshot versi venv tersedia di `backend\requirements.lock.txt`. Jalankan Alembic dari `backend` agar modul database bisa diimpor. Tunggu Docker Desktop siap sebelum menjalankan Compose.

Siapkan environment variable di terminal backend:

| Variable | Nilai dan fungsi |
|---|---|
| `ITOP_MCP_URL` | URL HTTPS MCP iTop **DEV** yang sudah dikonfigurasi untuk proyek ini. |
| `ITOP_PAT_TOKEN` | PAT dari pengaturan secret yang sudah ada. Hindari memasukkannya ke source, dokumentasi, screenshot, atau log. |
| `DATABASE_URL` | Opsional. Default mengarah ke PostgreSQL lokal, database `audit` di `127.0.0.1:15432`. Jangan menyalin kredensial ke dokumentasi atau laporan. |
| `AUDIT_DB_PORT` | Opsional. Jika port default direservasi Windows, pilih port yang bebas dan pakai nilai yang sama untuk Compose, Alembic, dan backend. |
| `AUDIT_DEMO_RESET` | Opsional. Isi `1` untuk mengaktifkan tombol **Reset hasil** pada demo lokal. |

Jalankan API dari `backend`:

```powershell
& .\venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Swagger tersedia di <http://127.0.0.1:8000/docs>. `GET /health` memeriksa proses API, sedangkan `GET /policies` sekaligus menguji koneksi database.

### Frontend

Dari terminal kedua, mulai di root repo:

```powershell
Set-Location frontend
npm.cmd ci
npm.cmd run dev -- --host 127.0.0.1
```

Buka <http://127.0.0.1:5173/>. Vite meneruskan request `/api/*` ke FastAPI di port `8000` dan melepas prefiks `/api`. Untuk build statis jalankan `npm.cmd run build`. Jika nanti build disajikan di server lain, reverse proxy perlu aturan yang sama.

### Isi SOP di database baru

Lewati langkah ini jika `GET /policies` sudah menunjukkan policy yang dibutuhkan. Import memakai slug unik dan membuat **draft**.

```powershell
# Dari direktori backend
& .\venv\Scripts\python.exe app/cli/import_policy.py ../it-operations-ticket-documentation-handover-policy.md
```

Cek draft melalui `GET /policy-versions/{version_id}`, lalu publish lewat `POST /policy-versions/{version_id}/publish`. Pakai ID yang dicetak oleh import. File [SOP asli](it-operations-ticket-documentation-handover-policy.md) tetap menjadi rujukan lengkap. Import hanya mengambil bagian status §6 sampai §10 dan menyimpannya sebagai lima row per versi.

## Cara demo dan verifikasi

1. Di **Overview**, pilih satu atau beberapa status. Default-nya `Pending`. Isi nomor tiket kalau mau mempersempit scope, lalu klik **Run AI Audit**.
2. Tunggu scan selesai. **Dipindai** adalah jumlah tiket dalam scope. **Diperiksa** adalah jumlah tiket yang punya rule aktif yang berlaku. **Belum ada rule** adalah selisihnya.
3. Buka **Audit Findings** untuk melihat tiket, alasan keputusan, rule, nama SOP, dan nama bagian SOP. Filter default menampilkan **Tidak sesuai**. Gunakan **Sesuai** atau **Semua** untuk hasil lain.
4. Buka **Policy Management** untuk melihat versi terbit, atau **Audit History** untuk melihat jam mulai, jam selesai, scope, dan status eksekusi.

Jalur yang sama via Swagger:

```json
{
  "statuses": ["pending", "assigned"],
  "ticket_ref": "R-038100"
}
```

Kirim body itu ke `POST /audit-runs`. Respons HTTP `202` memuat `id`. Poll `GET /audit-runs/{id}` sampai statusnya `completed` atau `failed`, lalu panggil `GET /audit-results?run_id={id}`. Nomor tiket adalah contoh dari demo sebelumnya. Verifikasi statusnya di DEV sebelum mengandalkannya. Mengirim `{}` lewat API memindai seluruh tiket yang dapat diakses. Untuk smoke test, selalu kirim filter eksplisit.

**Hasil tes yang sudah pernah diverifikasi**

- Build TypeScript/Vite lolos. Alur sidebar, pencarian, filter, tampilan mobile, tampilan nama SOP, dan pemisahan Overview dari detail tiket diuji di browser.
- Audit live multi-status #10 memindai satu tiket sesuai filter. Audit Pending #16 memindai 13 tiket dan menyimpan 12 temuan serta 1 hasil sesuai. Itu contoh hasil historis. Data live bisa berubah.
- Scan seluruh tiket pernah memindai 31.592 tiket. Hanya 13 yang cocok dengan rule aktif waktu itu. Karena itu, demo sekarang memulai dari filter `Pending`.
- Tombol reset pernah diuji di browser. Hasil hilang dan ringkasan kembali nol setelah refresh. SOP, rules, dan metadata run tetap ada.

## Peta kode

| Lokasi | Tanggung jawab |
|---|---|
| [`backend/app/main.py`](backend/app/main.py) | API policy, lifecycle audit, evaluator follow-up, dan query hasil. |
| [`backend/itop.py`](backend/itop.py) | Client MCP, sesi dan autentikasi, OQL, pagination, serta pembacaan alasan tiket. |
| [`backend/app/db.py`](backend/app/db.py) | Koneksi PostgreSQL dan advisory lock untuk start/reset audit. |
| [`backend/app/demo_reset.py`](backend/app/demo_reset.py) | Reset sementara dengan feature flag. |
| [`backend/app/cli/import_policy.py`](backend/app/cli/import_policy.py), [`backend/app/cli/status_sections.py`](backend/app/cli/status_sections.py) | Ekstraksi lima bagian status dari Markdown dan import sebagai draft. |
| [`backend/migrations/versions/`](backend/migrations/versions/) | Migrasi Alembic berurutan; head saat ini `0006_full_document_v3`. |
| [`backend/policy/`](backend/policy/) | Kontrak, pipeline legacy/V2, modul FULL_DOCUMENT_V3, grounding, quality, review, dan persistensi. |
| [`data/`](data/) | Data Postgres lokal, dump backup, keluaran diagnosis, dan skrip sementara; runtime di-ignore Git. |
| [`docs/`](docs/README.md) | Indeks dokumen aktif V3 dan arsip historis V2-era. |
| [`frontend/src/main.tsx`](frontend/src/main.tsx), [`frontend/src/App.tsx`](frontend/src/App.tsx) | Titik masuk dan komponen utama: polling audit dan routing antar layar. |
| [`frontend/src/features/audit/`](frontend/src/features/audit/) | Form scope, ringkasan, tabel temuan, detail tiket, dan riwayat audit. |
| [`frontend/src/Workspace.tsx`](frontend/src/Workspace.tsx), [`frontend/src/lib/`](frontend/src/lib/) | Sidebar, routing berbasis hash, dan helper bersama. |
| [`frontend/src/features/policy/`](frontend/src/features/policy/) | Policy Management, impor Outline, review LEGACY (`reviewLegacy/`), review FULL_DOCUMENT_V3 (`reviewV3/`), dan peta label (`labels/v3Labels.ts`). |
| [`frontend/src/api/`](frontend/src/api/), [`frontend/src/features/demo/DemoReset.tsx`](frontend/src/features/demo/DemoReset.tsx) | Kontrak API (diekspor lewat `api/index.ts`), pagination hasil, dan tombol reset yang terisolasi. |
| [`frontend/src/styles/styles.css`](frontend/src/styles/styles.css) | Palet desain `#ED7D27`, `#F7F7F7`, `#141414` dan layout responsif. |

## Database dan kontrak audit

Strategi compiler default adalah `COMPILER_STRATEGY=LEGACY`; `FULL_DOCUMENT_V3` adalah jalur compiler full-document yang lebih baru dan dipilih secara eksplisit. `COMPILER_PIPELINE=v2` mengaktifkan jalur unit ber-ID V2 untuk alur yang mendukungnya. Dokumentasi aktif V3 ada di `docs/full-document-v3-*.md`; dokumen V2-era telah diarsipkan di `docs/archive/`.

| Tabel | Isi |
|---|---|
| `policies` | Identitas SOP, slug, judul, dan status arsip. |
| `policy_versions` | Nomor versi dan waktu terbit/pensiun. Versi terbit tidak bisa diedit. |
| `policy_status_sections` | Bagian SOP per status dan versi. Kunci gabungan `policy_version_id` dan `ticket_status`. |
| `audit_rules` | Rule per versi/status, rujukan bagian SOP, severity, evaluator, dan kriteria lulus. |
| `audit_runs` | Scope, waktu mulai/selesai, status, jumlah tiket dipindai/diperiksa, dan penanda reset. |
| `audit_run_policy_versions` | Versi policy yang dipakai saat sebuah run dimulai. |
| `audit_results` | Referensi dan judul tiket, ID rule, keputusan, alasan, serta bukti terbatas. |

Backend memfilter inventaris di MCP berdasarkan kelas dan status, lalu hanya mengambil detail untuk tiket yang cocok dengan evaluator aktif. Skema lima status yang didukung berasal dari data model DEV. Kelas dan status bisa berbeda di environment lain. Tiket asli tetap di iTop.

Rule aktif pilot adalah `PENDING-03` untuk `UserRequest` berstatus `Pending`. Rule mengecek apakah alasan tiket dari MCP mencantumkan tanggal atau jam follow-up yang dikenali. Hasil API berupa `pass` atau `finding`. Temuan berlaku pada bukti yang terbaca, karena isi journal belum tersedia lewat tool MCP yang dipakai. Rule ini tidak mengecek apakah follow-up sudah lewat atau apakah seluruh tiket memenuhi SOP. Hasil lama yang belum punya keputusan tetap tersimpan, tetapi tidak muncul sebagai temuan.

Reset demo menghapus row `audit_results` dan menyembunyikan ringkasan run yang direset. **Audit History** tetap menampilkan metadata run. Reset ditolak selama audit berjalan dan tidak mereset nomor run.

## Cara tiket dibandingkan dengan policy

Ada tiga bagian yang bekerja bareng. `policy_status_sections` menyimpan panduan SOP untuk dibaca manusia, `audit_rules` menentukan rule yang aktif dan cakupannya, lalu evaluator Python memutuskan hasil berdasarkan bukti yang dibaca dari tiket.

```mermaid
flowchart TD
    UI["Overview: pilih status dan nomor tiket opsional"] --> RUN["FastAPI: buat audit run dan catat versi SOP aktif"]
    RUN --> SCAN["MCP: cari tiket dalam scope lewat OQL"]
    SCAN --> MATCH{"Tiket cocok dengan rule aktif?"}
    MATCH -->|Tidak| UNCOVERED["Masuk hitungan Dipindai dan Belum ada rule"]
    MATCH -->|Ya| DETAIL["MCP: ambil detail UserRequest dan baca pending_reason"]
    DETAIL --> CHECK{"Waktu follow-up bisa dikenali?"}
    CHECK -->|Ya| PASS["Sesuai: simpan tanggal atau jam yang terbaca"]
    CHECK -->|Tidak| FIND["Tidak sesuai: simpan alasan dan sumber bukti"]
    PASS --> DB["PostgreSQL: hasil ditautkan ke rule dan versi SOP"]
    FIND --> DB
    DB --> REPORT["Overview: ringkasan per policy; Audit Findings: detail tiket"]
    SCAN -.->|Query atau parsing gagal| FAILED["Audit run failed"]
    DETAIL -.->|Field tidak bisa dibaca| FAILED
```

1. **Pilih rule saat run dimulai.** `POST /audit-runs` mengambil rule dari SOP yang terbit, aktif, dan belum diarsipkan. Versi SOP yang dipilih dicatat di `audit_run_policy_versions`. Rule pilot saat ini adalah `PENDING-03`, evaluator `pending_followup`, untuk kelas `UserRequest` dengan status `pending`. Kriteria di database menyebut tanggal atau jam follow-up yang eksplisit.
2. **Cocokkan tipe tiket dan statusnya.** MCP `iTop-search-any-object-by-oql` membaca inventaris sesuai filter user. Jumlah tiket unik masuk hitungan **Dipindai**. Backend kemudian mencari `UserRequest` yang masih `Pending` dalam scope dan hanya mengambil detail untuk tiket itu. Contohnya, tiket `Assigned` atau `Incident` berstatus `Pending` bisa ikut dipindai, tetapi belum dinilai oleh `PENDING-03`.
3. **Uji bukti dari tiket.** Backend memanggil `iTop-get-object-details-from-id`, lalu mengambil isi field `pending_reason`. Fungsi `evaluate_followup` mencari tanggal atau jam yang terkait langsung dengan kata `follow-up` atau `tindak lanjut`, menggunakan pola yang tertulis di Python. Tanggal dicek valid secara kalender. Kalau ada waktu yang dikenali, hasilnya `pass`. Kalau field terbaca tetapi tidak ada waktu yang dikenali, hasilnya `finding`. Kalau MCP gagal atau field tidak bisa diekstrak, run berstatus `failed`.
4. **Simpan dan tampilkan keputusan.** `audit_results` menyimpan referensi tiket, ID rule, hasil, alasan, dan bukti ringkas seperti tanggal yang ditemukan. Overview mengelompokkan temuan per policy. Audit Findings menampilkan keputusan tiket dan nama bagian SOP yang terkait.

### Contoh langsung dari evaluator

| Contoh isi `pending_reason` | Hasil saat ini | Kenapa |
|---|---|---|
| `Next Follow-up: 06/11/2026` | Sesuai | Tanggal valid setelah label follow-up. |
| `Follow-up pada 6 November 2026` | Sesuai | Format dengan nama bulan dikenali. |
| `Follow-up: pukul 14.00 WIB` | Sesuai | Jam follow-up dikenali. |
| `Maintenance sampai 30/11/2026` | Tidak sesuai | Tanggal muncul sebagai akhir maintenance, tanpa kaitan eksplisit dengan follow-up. |
| `Pending - will check later.` | Tidak sesuai | Waktu follow-up tidak disebutkan. |
| `Next Follow-up: 28-Aug-2026 13:00 WIB` | Tidak sesuai | Format tanggal ini belum dikenali evaluator, meskipun dipakai di contoh SOP. Ini bisa menghasilkan temuan keliru. |

**Cakupan keputusan.** SOP Status Pending juga menanyakan apa dan siapa yang ditunggu serta apa yang dibutuhkan. `PENDING-03` baru menguji bagian “kapan follow-up” dari field alasan tiket. Isi journal dan tanggal kedaluwarsa follow-up belum diperiksa. Mengubah Markdown atau `pass_criteria` di database mengubah teks acuan, sementara aturan yang benar-benar dieksekusi tetap berasal dari fungsi Python. Perubahan perilaku perlu evaluator baru atau perubahan evaluator yang ada.

## Catatan untuk coding agent berikutnya

- Baca [`AGENTS.md`](AGENTS.md) dan instruksi nested sebelum mengubah file. Untuk verifikasi iTop, pakai MCP DEV dan cek schema live. Vault Obsidian menjadi rujukan SOP dan eksplorasi, sesuai instruksi repo.
- Pertahankan versi SOP terbit dan tautan hasil lama ke rule yang dipakai. Tambahkan migrasi Alembic baru saat mengubah schema. Revisi `0002_status_sections` tidak bisa mengembalikan isi Markdown utuh dari database. Dokumen sumber tetap ada di repo.
- Penambahan rule audit perlu evaluator yang jelas, sumber bukti, dan kontrak UI. Mengganti judul SOP atau teks kriteria belum otomatis mengubah logika Python. Untuk status atau kelas baru, cek kembali OQL dan cakupan rule sebelum menambahkannya ke filter.
- Audit berjalan di background process FastAPI lokal. Kalau proses mati saat run berjalan, status `running` bisa tertinggal dan menghalangi start/reset berikutnya. Verifikasi dulu apakah proses yang memegang run masih aktif. Recovery otomatis dan antrean persisten belum tersedia.
- Prioritas pengembangan berikutnya bergantung pada kebutuhan demo. Titik tambah yang sudah jelas adalah akses journal, evaluator status selain Pending, editor SOP di UI, integrasi model AI, serta job terjadwal. Aplikasi lokal ini belum punya auth pengguna. Tombol reset bergantung pada feature flag demo.
- Saat serah terima, cek `git status --short` dan jangan memasukkan secret, dump, keluaran diagnosis, atau virtual environment. Jangan push tanpa arahan maintainer.

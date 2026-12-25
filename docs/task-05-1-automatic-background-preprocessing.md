# Task 05.1 — Preprocessing otomatis setelah sinkronisasi

Laporan implementasi, hasil pengujian sintetis, dan panduan operator.

## 1. Ringkasan eksekutif

Sync yang diaktifkan mencatat perubahan lokal dalam antrean PostgreSQL. Worker terpisah mengambil snapshot berizin dan menjalankan layanan deterministik Task 05. Fitur mati secara default. Tidak ada migrasi DEV, backfill inventaris nyata, API baru, evaluasi, pembuatan input LLM otomatis, atau panggilan iTop live. Angka di bawah hanya untuk PostgreSQL sementara.

## 2. Penilaian arsitektur sebelumnya

`reserve()` menggunakan koneksi autocommit dan advisory lock sesi (473812,4), menandai sync terputus sebagai gagal dan membuat baris ticket_syncs. Full refresh mengambil semua kelas lalu memvalidasi jumlah. Incremental memakai waktu mulai sync sukses terakhir dalam zona Asia/Jakarta dengan overlap lima menit. Keduanya mengambil daftar attachment penuh. `collect()` menulis lewat COPY ke tabel sementara attached dan incoming per koneksi, dengan progres terpisah dari publikasi.

`publish()` menghitung transisi status, upsert tiket menurut itop_ticket_id, menambahkan riwayat, upsert detail, mengganti jurnal publik dan privat tiket masuk, memperbarui indikator attachment seluruh inventaris, lalu menandai sukses. Tidak ada penghapusan tiket yang absen dari hasil full. Commit transaksi ini adalah titik visibilitas. Jika gagal, execute mencatat kegagalan setelah rollback. Penutupan sesi melepas lock dan staging.

Task 03 membaca satu snapshot REPEATABLE READ READ ONLY. Task 05 menghitung fingerprint input berizin, memeriksa kompatibilitas dan menyimpan hasil dengan advisory lock per tiket. Sebelumnya setiap pembacaan snapshot dan setiap tahap publish fakta membuka koneksi tersendiri.

## 3. Keputusan arsitektur

```mermaid
flowchart LR
  S[Sync full atau incremental] --> T[Staging lokal]
  T --> P[Transaksi publish]
  P --> I[(Inventaris)]
  P --> Q[(Antrean PostgreSQL)]
  Q -->|claim dan commit| W[Worker internal]
  I --> R[Snapshot Task 03]
  W --> R
  U[Permintaan dengan JWT] --> R
  R --> F[Fingerprint dan lookup Task 05]
  F -->|miss| D[Normalisasi dan masking]
  D --> A[(Artefak dan observasi)]
  F -->|hit| A
  W -->|finalisasi bersyarat| Q
```

Satu konteks layanan untuk seluruh deployment. Semua worker harus memakai izin dan versi yang sama. Pemrosesan dapat berulang dengan persistensi idempoten. Tidak ada jaminan eksekusi tepat sekali.

## 4. File baru

- `backend/migrations/versions/0012_preprocessing.py`
- `backend/app/audit/jobs.py` dan `backend/app/audit/worker.py`
- `backend/scripts/run_preprocessing_worker.py` dan `backend/scripts/enqueue_preprocessing.py`
- `backend/tests/test_preprocessing.py` dan `backend/tests/benchmark_preprocessing.py`
- `docs/task-05-1-automatic-background-preprocessing.md` (dokumen ini)

## 5. File yang diubah dari kondisi awal workspace

- `backend/.env.example` menambahkan contoh konfigurasi.
- `backend/app/fetch_tickets/sync.py` mendeteksi kandidat dan memasukkan permintaan.
- `backend/app/audit/snapshot.py` mendukung transaksi internal dan pembatasan organisasi.
- `backend/app/audit/reuse.py` membagi alur pemrosesan internal antara worker dan pemanggil JWT.

## 6. ERD dan skema antrean

```mermaid
erDiagram
  tickets ||--o| ticket_details : detail
  tickets ||--o{ ticket_logs : jurnal
  tickets ||--o{ ticket_status_history : perubahan
  tickets |o..o| audit_preprocessing_jobs : "ID lokal logis"
  tickets |o--o{ audit_ticket_facts : sumber
  audit_ticket_facts ||--o{ audit_ticket_observations : pengamatan
  audit_ticket_facts |o--o| audit_preprocessing_jobs : hasil
  audit_preprocessing_jobs {
    bigint ticket_id PK
    text status
    bigint generation
    bigint claimed
    int attempts
    int max_attempts
    timestamptz requested_at
    timestamptz available_at
    timestamptz started_at
    timestamptz completed_at
    timestamptz lease_until
    uuid worker_id
    uuid claim_token
    text error_code
    text outcome
    uuid artifact_id FK
  }
```

ERD berfokus pada jalur data. ticket_syncs melacak eksekusi terpisah. ticket_ai_results tidak digunakan. ID lokal stabil menjadi kunci satu baris per tiket. Tanpa FK ke tickets, job masih dapat melaporkan REMOVED setelah penghapusan. Jangan mendaur ulang ID lokal. Referensi hasil memakai ON DELETE SET NULL. CHECK membatasi status, kode, outcome, percobaan dan pemilik. Indeks parsial melayani jadwal siap dan lease aktif. Baris terakhir dipertahankan sampai ada permintaan berikutnya, termasuk baris gagal. Tidak ada pembersihan otomatis atau riwayat setiap percobaan di antrean.

## 7. Strategi migrasi

Head awal terverifikasi `0011_ticket_facts`, head baru `0012_preprocessing`. Upgrade hanya membuat antrean kosong dan indeks. Uji siklus turun ke 0011 dan naik lagi membandingkan tiket serta jumlah artefak. Downgrade membuang seluruh status antrean. Matikan fitur, hentikan worker dan selesaikan atau catat pekerjaan tertunda sebelum rollback. Jangan turun melewati 0011 untuk rollback fitur ini.

## 8. Integrasi sync

Saat aktif, sebelum upsert, tabel sementara dirty mencatat ID remote yang berbeda melalui ROW IS DISTINCT FROM atas semua COLUMNS, keberadaan detail, nilai detail, change_data dan dua jurnal. Perbandingan representasi teks JSONB konservatif. synced_at diabaikan. Perubahan status ikut mencakup penambahan riwayat. UPDATE indikator attachment mengembalikan ID berubah termasuk di luar incoming. Setelah semua perubahan, satu INSERT SELECT DISTINCT terurut memetakan ID lokal dan menggabungkan permintaan sebelum ticket_syncs selesai. Kegagalan enqueue membatalkan publikasi. Ketika mati, tidak ada referensi SQL ke antrean. Sync tidak menunggu worker dan tidak menjalankan normalisasi.

Batas cakupan penting untuk incremental. Deskripsi dengan timestamp lama hanya terdeteksi jika tiket dikirim sumber, misalnya karena overlap atau full refresh. Perubahan remote yang tidak pernah masuk staging tidak dapat dideteksi dari database lokal. Perubahan langsung lewat SQL di luar sync juga tidak dipantau.

## 9. Implementasi worker dan konfigurasi

| Variabel | Default | Validasi dan fungsi |
|---|---|---|
| AUDIT_AUTO_PREPROCESS_ENABLED | false | true atau false pada sync dan worker |
| AUDIT_WORKER_BATCH_SIZE | 10 | 1–500 per putaran |
| AUDIT_WORKER_CONCURRENCY | 1 | 1–8 thread per proses |
| AUDIT_WORKER_POLL_SECONDS | 5 | 1–300 detik saat kosong atau koneksi gagal |
| AUDIT_WORKER_MAX_ATTEMPTS | 3 | 1–10, disalin saat enqueue |
| AUDIT_WORKER_LEASE_SECONDS | 300 | 10–3600, juga batas waktu tiap statement worker |
| AUDIT_WORKER_ORG_IDS | kosong | daftar ID organisasi iTop positif dipisah koma tanpa spasi, wajib untuk worker dan CLI |
| AUDIT_WORKER_PRIVATE | false | true atau false, khusus izin layanan |

Konfigurasi mengikuti app.envfile dan environment proses. Worker memvalidasi pengaturan sebelum claim. Sync memvalidasi fitur dan parameter antrean saat aktif. Gunakan nilai konsisten di seluruh proses. Jika dimatikan dan proses dimulai ulang, antrean lama tetap ada. Tidak ada replay otomatis atas perubahan saat mati. Untuk tiket yang sudah punya baris antrean gunakan permintaan eksplisit per ID bila diperlukan.

## 10. Siklus hidup

| Dari | Pemicu | Ke |
|---|---|---|
| belum ada atau nonaktif | enqueue | PENDING |
| PENDING atau RETRY jatuh tempo | claim | PROCESSING |
| PROCESSING | sukses dan generasi sama | COMPLETED |
| PROCESSING | kegagalan sementara dengan sisa percobaan | RETRY |
| PROCESSING | permanen atau batas habis | FAILED |
| PROCESSING | permintaan lebih baru saat finalisasi | PENDING |
| PROCESSING kedaluwarsa | claim baru atau batas habis | PROCESSING dengan token baru atau FAILED |

Enqueue menaikkan generation dan mengatur ulang anggaran percobaan. Claim aktif tetap hidup dengan claimed lama. Finalisasi memeriksa token acak, status dan waktu PostgreSQL, lalu membandingkan generasi dalam UPDATE yang sama. Permintaan yang tiba setelah finalisasi juga mengembalikan status ke PENDING. Beberapa revisi antara dua pembacaan bisa bergabung.

## 11. Matriks otorisasi

| Identitas | Organisasi | Jurnal privat | Reuse |
|---|---|---|---|
| JWT tidak sah | ditolak | tidak dibaca | tidak |
| JWT biasa | aturan aplikasi yang ada | ACCESS_DENIED | hanya cakupan ditolak |
| JWT dengan izin privat | aturan aplikasi yang ada | sesuai sumber | hanya cakupan cocok |
| Worker tanpa grant atau fitur mati | gagal sebelum claim | tidak dibaca | tidak |
| Worker di luar daftar atau org kosong | AUTH | tidak dibaca | tidak |
| Worker diizinkan, private=false | daftar eksplisit | ACCESS_DENIED | hanya cakupan ditolak |
| Worker diizinkan, private=true | daftar eksplisit | sesuai sumber | hanya cakupan cocok |

Jalur snapshot interaktif yang diperiksa tidak memiliki filter organisasi tambahan. Hak pengguna tidak berubah. Worker memeriksa organisasi setelah membaca header dan sebelum query jurnal, lalu memeriksa ulang grant serta organisasi terkini di awal dan akhir transaksi publish fakta. Jika berubah, transaksi dibatalkan. Filter SQL Task 05, fingerprint dan validasi coverage memisahkan hasil serta observasi privat. Tidak ada flag izin pada API publik.

Identitas layanan adalah proses server tepercaya dengan konfigurasi lokal. Batasi akses executable, environment, file konfigurasi dan role DB ke operator. Beri worker SELECT inventaris, SELECT/UPDATE antrean, akses fakta dan observasi sesuai Task 05 serta sequence terkait. Operator enqueue membutuhkan INSERT juga. Tidak ada akun admin tiruan atau JWT layanan. Cabut izin dengan menghentikan worker, mengubah environment atau file, lalu mulai ulang. File .env dimuat saat startup. Jangan mengandalkan perubahan file saja untuk mencabut izin proses berjalan.

## 12. Konkurensi dan transaksi

Satu lane memegang satu koneksi per batch. Claim memakai FOR UPDATE SKIP LOCKED dan commit sebelum snapshot. Snapshot selesai sebelum perakitan model dan normalisasi. Lookup dan publish ulang memakai transaksi terpisah dengan lock Task 05 dan pemeriksaan ulang setelah miss. Worker tidak memegang lock antrean saat membaca inventaris atau menulis fakta. Finalisasi berjalan setelah commit fakta. Jika proses berhenti di antaranya, claim berikutnya dapat menggunakan artefak yang sudah tersimpan.

## 13. Retry dan pemulihan

DATABASE untuk error operasional termasuk konflik transaksi serta RESOURCE untuk timeout atau kehabisan memori dapat dijadwalkan kembali setelah min(300, 5 × 2^(attempts−1)) detik. Koneksi yang putus sebelum commit finalisasi meninggalkan lease untuk pemulihan. Setiap claim juga menutup maksimal satu lease yang kehabisan percobaan dengan LEASE. Tidak ada heartbeat atau perpanjangan lease. Pilih lease di atas durasi terburuk yang diukur.

REMOVED berarti tiket hilang, AUTH berarti izin tidak cukup, STRUCTURE menandai kelas atau jurnal tidak dikenal, STORAGE mencakup validasi artefak atau model dan error DB nonoperasional, INVALID untuk kesalahan nilai atau tipe dan INTERNAL untuk kegagalan lain. Semuanya terminal untuk generasi itu. Periksa penyebab dengan operator berwenang, perbaiki sumber atau konfigurasi dan requeue. Jangan mengedit artefak historis yang rusak. Revisi sync baru juga mengaktifkan kembali job gagal. CLI startup yang menolak konfigurasi tidak mengubah job.

## 14. Kompatibilitas on-demand

`get_or_process_ticket_facts(ticket_id, access_token=..., evaluation_time=...)` tetap memerlukan JWT dan waktu berzona. Worker masuk ke fungsi internal bersama setelah snapshot layanan. Kompatibilitas ditentukan oleh fingerprint SHA-256 dan versi Task 05. Nilai temporal dihitung pada saat penggunaan dan tidak ditambahkan ke fakta statis. Tidak ada ketergantungan pada worker untuk permintaan manual.

## 15. Integritas historis

Versi atau input berbeda menghasilkan artefak baru saat diproses. Trigger imutabilitas, kunci unik dan kompresi observasi menurut waktu capture tetap berlaku. Snapshot lama yang benar-benar diproses bisa memiliki artefak walaupun job sudah meminta generasi baru. Tidak ada janji bahwa semua transisi iTop menjadi artefak. Sync yang tidak menghasilkan kandidat tidak menambah observasi.

## 16. Hasil tes otomatis

| Eksekusi | Lulus | Gagal | Dilewati | Tidak dijalankan |
|---|---:|---:|---:|---:|
| Suite akhir termasuk regresi | 178 | 0 | 0 | 0 |
| Subset Task 05.1 terpisah | 19 | 0 | 0 | 0 |
| Demo dan benchmark opt-in | 1 | 0 | 0 | 0 |

Subset tidak dijumlahkan ulang. Empat tes unit memeriksa default, grant sebelum I/O, klasifikasi error dan penolakan override. Lima belas tes PostgreSQL meliputi rollback, field sumber, attachment di luar batch, deduplikasi, claim terkunci, generasi baru, recovery, retry, requeue, penghapusan, pembatasan organisasi, privasi, race manual, penghentian, migrasi, versi dan batas konkurensi. Dua error awal pada helper simulasi waktu diperbaiki dengan mengubah lease hanya pada PROCESSING. Constraint tetap aktif. Ruff lulus. Peringatan deprecasi Starlette TestClient dan Alembic path_separator masih ada.

## 17. Regresi

159/159 lulus sebelum perubahan (95,385 detik) dan setelah integrasi (138,872 detik), tanpa gagal atau skip. Tidak ada perubahan pada asersi lama. Suite gabungan akhir berlangsung 93,083 detik. Semua database uji dibuat dan dihapus oleh scripts/test_env.py pada klaster sementara. Tidak ada pengujian yang memerlukan data DEV.

## 18. Demonstrasi sintetis

Data uji berasal dari fixture pending melalui collect dan publish dengan sumber tiruan. Angka kandidat mengacu pada permintaan otomatis dari sync. Reuse dihitung saat worker benar-benar membuka artefak.

| Tahap | Kandidat sync | Permintaan tambahan | Panggilan preprocessing | Artefak baru | Reuse | Total artefak |
|---|---:|---:|---:|---:|---:|---:|
| A, 100 baru | 100 | 0 | 100 | 100 | 0 | 100 |
| B, 100 identik | 0 | 100 | 0 | 0 | 100 | 100 |
| C, 50 tambahan | 50 | 0 | 50 | 50 | 0 | 150 |
| C, verifikasi 100 lama | 0 | 100 | 0 | 0 | 100 | 150 |
| D, lima deskripsi berubah dengan last_update tetap | 5 | 0 | 5 | 5 | 0 | 155 |
| E, perubahan dan interupsi setelah persistensi | 1 | 0 | 1 | 1 | 1 | 156 |
| Tiket besar, 403 publik dan 4 privat | 1 | 0 | 1 | 1 | 0 | 157 |
| F, dua worker bersamaan | 0 | 151 | 0 | 0 | 151 | 157 |

E menyimulasikan proses yang berhenti sebelum finish dan memajukan kedaluwarsa lease lewat SQL. Token lama ditolak. F memakai dua pemanggilan worker independen dalam thread dengan UUID dan koneksi berbeda, batas 75 dan 76. Tidak ada artefak duplikat. Seluruh batch berakhir dengan nol FAILED dan nol transisi RETRY. E memiliki satu reclaim.

## 19. Pengukuran performa

Windows x86-64 Intel Family 6 Model 170, Python 3.13.5 dan PostgreSQL 19.0 lokal di loopback. Satu rangkaian sintetis dengan instrumentasi, batch 10, concurrency 1 per worker. Waktu dinding meliputi koneksi dan worker, di luar staging dan enqueue. Median dan P95 nearest-rank untuk satu step mencakup claim sampai commit finalisasi tanpa pembukaan koneksi batch. Sampel tunggal hanya menampilkan satu nilai.

| Tahap | Detik | Tiket/detik | Step median / P95 (ms) | Claim median / P95 (ms) | Finish median / P95 (ms) |
|---|---:|---:|---:|---:|---:|
| A | 7,367 | 13,57 | 38,905 / 145,476 | 3,109 / 17,273 | 1,679 / 2,951 |
| B | 4,968 | 20,13 | 25,552 / 71,551 | 3,221 / 9,768 | 1,603 / 2,988 |
| C | 3,069 | 16,29 | 33,992 / 125,190 | 2,826 / 10,552 | 1,535 / 2,400 |
| C verifikasi | 9,306 | 10,75 | 37,240 / 103,537 | 4,282 / 14,181 | 2,134 / 3,567 |
| D | 0,517 | 9,68 | 33,866 / 198,744 | 3,464 / 10,754 | 1,577 / 1,855 |
| E pemulihan saja | 0,409 | 2,44 | 227,216 | 31,099 | 2,500 |
| 407 entri | 0,552 | 1,81 | 264,719 | 12,378 | 1,828 |
| F | 4,698 | 32,14 | 32,028 / 76,647 | 3,677 / 10,396 | 1,751 / 3,075 |

## 20. Profil koneksi dan tahapan

Median / P95 dalam ms per pemanggilan. Claim dan finish di atas mengukur fungsi SQL, commit termasuk dalam step. Pengukuran fungsi bersarang tidak boleh dijumlahkan langsung.

| Fungsi | A baru | B kompatibel |
|---|---:|---:|
| Koneksi (10 per batch pengujian 100 tiket) | 181,218 / 258,133 | 155,650 / 294,334 |
| Pemeriksaan konfigurasi grant | 0,041 / 0,078 | 0,042 / 0,070 |
| Baca snapshot termasuk transaksi | 6,190 / 15,942 | 6,347 / 17,010 |
| Perakitan snapshot | 0,232 / 0,414 | 0,224 / 0,380 |
| Fingerprint | 0,310 / 0,590 | 0,291 / 0,455 |
| Lookup (200 pada A, 100 pada B) | 0,985 / 3,448 | 2,040 / 6,236 |
| Preprocessing | 2,813 / 5,985 | tidak dipanggil |
| Pembuatan payload aman | 0,470 / 0,957 | tidak dipanggil |
| Validasi ulang, serialisasi dan INSERT | 2,921 / 22,668 | tidak dipanggil |
| Observasi | 3,833 / 11,353 | 2,657 / 7,186 |
| Proses tanpa antrean | 30,333 / 100,055 | 17,610 / 38,991 |

Koneksi baru lebih mahal daripada median seluruh pemrosesan reuse pada koneksi yang sudah terbuka. Jalur manual memakai dua koneksi saat hit dan tiga saat miss. Ini mendukung hipotesis biaya koneksi pada latensi sebelumnya, tetapi tidak mengisolasi penyebab di DEV. Worker memakai ulang koneksi per lane per batch, tanpa pool global. Mulai dari 1 proses × 1 thread dan batch 10. Sisakan kapasitas PostgreSQL untuk API dan sync. Ukur backlog, CPU dan P95 sebelum menaikkan ke dua lane. Median koneksi pemeriksaan C mencapai 343,983 ms sehingga hasil tidak dapat diekstrapolasi langsung ke produksi.

## 21. Panduan validasi PowerShell

Dari root proyek. Untuk tes, arahkan DATABASE_URL ke klaster uji terisolasi dengan nama dasar audit dan role yang boleh membuat database. scripts/test_env.py membuat database acak audit_t_ delapan digit heksadesimal. Jangan gunakan --shared-test-db.

```powershell
Set-Location backend
.\.venv\Scripts\Activate.ps1
python -m alembic heads
python scripts/test_env.py
python scripts/test_env.py -p test_preprocessing.py
python scripts/test_env.py -p benchmark_preprocessing.py
```

Perintah operator berikut hanya untuk target yang sudah diperiksa. Contoh 501 adalah organisasi sintetis. Untuk deployment gunakan daftar yang disetujui. Atur flag aktif juga pada proses sync yang terpisah dan restart proses tersebut.

```powershell
python -m alembic current
python -m alembic upgrade 0012_preprocessing
$env:AUDIT_AUTO_PREPROCESS_ENABLED = 'true'
$env:AUDIT_WORKER_ORG_IDS = '501'
$env:AUDIT_WORKER_PRIVATE = 'false'
python scripts/enqueue_preprocessing.py --limit 10 --dry-run
python scripts/enqueue_preprocessing.py --ticket-id 30144
python scripts/enqueue_preprocessing.py --limit 100
python scripts/enqueue_preprocessing.py --limit 10 --failed --dry-run
python scripts/enqueue_preprocessing.py --ticket-id 30144 --failed
python scripts/run_preprocessing_worker.py --once
python scripts/run_preprocessing_worker.py --max-jobs 10
python scripts/run_preprocessing_worker.py
```

Backfill --limit 1 hingga 1000 hanya memilih tiket berizin tanpa baris antrean. Ulangi secara eksplisit untuk batch berikut atau gunakan --after ID. --ticket-id menggunakan ID lokal dan dapat meminta ulang tiket selesai. --failed memilih kegagalan. Dry-run hanya menghitung kandidat. --once menjalankan satu batch, --max-jobs berhenti saat batas tercapai atau tidak ada job siap. Mode kontinu menunggu saat kosong. Ctrl+C atau SIGTERM yang diterima handler menghentikan claim berikutnya setelah pekerjaan aktif selesai.

Rollback khusus target uji setelah semua proses dihentikan dan kehilangan antrean disetujui.

```powershell
python -m alembic downgrade 0011_ticket_facts
python -m alembic upgrade head
```

Pantau dari sesi psql operator read-only. Ini ringkasan status terakhir per tiket. Untuk total lintas generasi gunakan log worker yang berisi ID lokal, status, outcome, elapsed_ms dan wait_ms.

```sql
SELECT status, outcome, error_code, count(*) AS jobs,
       min(requested_at) AS oldest_request,
       count(*) FILTER (WHERE lease_until < now()) AS expired,
       avg(completed_at-started_at) FILTER (WHERE status='COMPLETED') AS duration,
       avg(started_at-requested_at) FILTER (WHERE started_at>=requested_at) AS wait
FROM audit_preprocessing_jobs
GROUP BY status, outcome, error_code ORDER BY status, outcome;

SELECT ticket_id, generation, claimed, attempts, max_attempts,
       status, available_at, lease_until, error_code
FROM audit_preprocessing_jobs WHERE status <> 'COMPLETED'
ORDER BY available_at LIMIT 50;
```

Jika antrean tidak bergerak, periksa head, konektivitas, grant, status proses, available_at dan lease. Jika AUTH banyak, periksa daftar organisasi sebelum requeue. Bila lease sering habis, periksa durasi dan kapasitas DB. Untuk deployment berikutnya jalankan executable venv dengan working directory backend lewat systemd di Linux atau wrapper Windows Service yang mendukung penghentian terkontrol. Gunakan akun terbatas, restart saat gagal dan waktu shutdown memadai. Tidak ada layanan OS dipasang.

## 22. Batasan

- Satu konteks worker per deployment. Sync dapat mencatat tiket di luar grant dan worker menolaknya. Perubahan izin atau versi tanpa perubahan sumber memerlukan permintaan ulang atau akses manual.
- Tidak ada polling iTop oleh worker. Ketepatan data mengikuti staging. Perbandingan JSONB menambah biaya transaksi sync yang belum diukur pada inventaris nyata.
- Tidak ada heartbeat. Pekerjaan yang melampaui lease dapat dihitung ulang. Batas waktu statement tidak membatasi CPU Python.
- Pengujian menggunakan data sintetis dan waktu lease yang dimanipulasi. Tidak dilakukan kill proses OS, pengujian supervisor, benchmark jaringan DEV atau uji beban puluhan ribu tiket.
- Proteksi CLI mengandalkan kontrol akses host, konfigurasi tepercaya dan izin DB. Tidak ada autentikasi HTTP tambahan.

## 23. Rekomendasi untuk Task 06

Gunakan kontrak on-demand yang tetap memeriksa identitas dan menghitung ulang waktu. Jangan membaca payload langsung dari artifact_id antrean. Ukur biaya koneksi dan throughput di lingkungan representatif sebelum mempertimbangkan pooling. Evaluasi kebutuhan heartbeat dan strategi permintaan ulang saat versi berubah. Rekomendasi ini belum diimplementasikan.

## 24. Checklist penerimaan

- [x] Migrasi aditif, downgrade dan upgrade ulang tanpa backfill otomatis.
- [x] Default mati, perubahan staging dan attachment tercatat atomik, rollback diuji.
- [x] Claim terbatas, pemulihan lease, generasi baru, retry dan penolakan token lama.
- [x] Izin organisasi eksplisit, privat default mati, pemisahan JWT dan artefak.
- [x] Reuse, versi berubah, riwayat, race manual serta interupsi setelah persistensi.
- [x] CLI terbatas, dry-run, requeue, monitoring, panduan operasi dan penghentian.
- [x] Regresi, tes baru dan demo sintetis A–F serta 407 entri.
- [x] Tidak menjalankan migrasi DEV, backfill nyata, AI, evaluasi atau Task 06.

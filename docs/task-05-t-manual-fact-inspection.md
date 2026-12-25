# Task 05.T — Inspeksi manual fakta tiket dan uji reuse

## Pembaruan Task 05.T.1 — diagnostik tanpa penulisan

Jalankan perintah berikut dari backend untuk memeriksa kualitas jurnal lokal dengan JWT aplikasi melalui prompt tersembunyi.

```powershell
.\.venv\Scripts\python.exe -B .\scripts\inspect_ticket_facts.py --ticket-id 25985 --view diagnostics
```

**Hanya diagnostics yang read-only.** View ini memakai snapshot Task 03, menghitung ulang di memori dan mengembalikan agregat, jumlah posisi berulang dan indeks sumber. Tidak perlu tabel audit, tidak menyimpan artefak, tidak memperbarui observasi dan tidak menampilkan teks. Hak privat tetap diperiksa. Jika memakai --repeat, setiap iterasi mengambil snapshot baru. Hasil berupa array tanpa tabel perbandingan artefak.

View lainnya tetap melalui layanan Task 05 dan dapat menulis artefak maupun observasi. Normalizer 1.1 dan skema hasil 1.2 akan menyebabkan pemrosesan ulang on-demand untuk versi lama. Hasil demo dan penilaian database di bagian berikut merupakan catatan historis Task 05.T. Lihat [laporan Task 05.T.1](task-05-t-1-journal-diagnostics-and-normalization.md) untuk detail counter dan batas kesimpulan.

CLI internal untuk melihat hasil [Task 05](task-05-fact-storage-and-reusability.md) dari inventory PostgreSQL lokal. Tidak ada endpoint baru. Tidak ada panggilan iTop, AI, worker, scheduler atau perubahan pada sinkronisasi dari inspector.

## 1. Kondisi database development yang diverifikasi

Pemeriksaan 25 Desember 2026 memakai konfigurasi backend yang aktif, transaksi PostgreSQL READ ONLY untuk katalog dan perintah Alembic heads untuk repo. Tidak ada isi tiket pelanggan yang dibaca untuk demo.

| Pemeriksaan | Hasil |
|---|---|
| Revisi database development | `0010_tickets_only` |
| Head repo | `0011_ticket_facts` |
| audit_ticket_facts | Belum ada |
| audit_ticket_observations | Belum ada |
| tickets.id | Primary key bigint |
| tickets.ticket_ref | text |
| Prasyarat dasar | Schema public, izin CREATE pada schema dan REFERENCES ke tickets tersedia |
| Konflik nama yang diperiksa | Tidak ditemukan fungsi audit_artifact_guard atau indeks audit_observation_latest |
| Hak membuat database sementara dari role aplikasi | Tidak tersedia. Launcher demo memakai klaster terpisah |

**Development memerlukan migrasi satu revisi.** [Migrasi 0011](../backend/migrations/versions/0011_ticket_facts.py) menunjuk ke revisi 0010. Pemeriksaan awal cocok. Keberhasilan DDL pada development belum diuji. Tidak ada migrasi otomatis ke development, perubahan privilege, penulisan audit development atau pengujian inspector pada tiket pelanggan dalam Task 05.T.

## 2. Coba demo dulu tanpa menyentuh development

Jalankan PowerShell dari root repo. Semua perintah berikutnya mengasumsikan direktori kerja tetap di backend.

```powershell
Set-Location .\backend
$py = ".\.venv\Scripts\python.exe"
& $py -B .\scripts\demo_ticket_facts.py
```

Jika direktori bin PostgreSQL tidak terdeteksi, tentukan lokasinya secara eksplisit.

```powershell
& $py -B .\scripts\demo_ticket_facts.py --pg-bin "C:\Program Files\PostgreSQL\19\bin"
```

[Launcher demo](../backend/scripts/demo_ticket_facts.py) memakai initdb dan pg_ctl lokal, direktori sementara, port loopback dinamis dan akun bootstrap sintetis. File bootstrap yang dibutuhkan initdb hanya berisi nilai acak sekali pakai untuk klaster uji dan dihapus sebelum server mulai. Tidak menggunakan kredensial database development. DATABASE_URL untuk proses anak diarahkan ke klaster baru. Runner [test_env.py](../backend/scripts/test_env.py) membuat database audit_t_* di sana, menjalankan migrasi dan menghapus database sesudah tes. Launcher menghentikan server dan membersihkan direktori sementara.

[Skenario demo](../backend/tests/demo_ticket_facts.py) menggunakan fixture pending Task 02 dan JWT sintetis yang ditandatangani dengan konfigurasi sementara. Hanya prompt getpass yang diganti dalam demo supaya bisa diulang tanpa input manusia. Validasi JWT, pembatasan privat, semua query dan service Task 05 tetap berjalan. Demo boleh dilakukan sebelum migrasi development.

## 3. Migrasi manual development ketika siap

Pastikan target adalah database development yang dimaksud dan tersedia backup sesuai prosedur tim. Dengan direktori backend dan variabel $py dari atas, jalankan pemeriksaan berikut.

```powershell
& $py -m alembic current
& $py -m alembic heads
```

Jika current masih 0010_tickets_only dan target sesuai, jalankan satu revisi spesifik berikut. Lewati langkah upgrade jika sudah berada di 0011_ticket_facts.

```powershell
& $py -m alembic upgrade 0011_ticket_facts
if ($LASTEXITCODE -ne 0) { throw "Migrasi gagal. Hentikan inspeksi." }
& $py -m alembic current
```

Current yang diharapkan setelah upgrade adalah 0011_ticket_facts. Perintah ini adalah instruksi untuk operator. Migration menambahkan dua tabel, indeks dan pelindung perubahan artefak. FK tiket memakai SET NULL pada DELETE. Hindari TRUNCATE CASCADE pada inventory karena dapat menghapus histori audit.

## 4. Inspeksi manual dengan JWT aplikasi

Gunakan access_token aktif dari login aplikasi yang sudah ada melalui POST /auth/login. Masukkan hanya JWT ketika diminta, tanpa awalan Bearer. Prompt tidak menampilkan karakter ketikan. Tidak ada opsi token di command line. Jangan masukkan JWT ke variabel shell, file, argumen atau tangkapan layar. Jalankan melalui terminal interaktif yang mendukung input tersembunyi.

```powershell
& $py .\scripts\inspect_ticket_facts.py --ticket-id 30144
& $py .\scripts\inspect_ticket_facts.py --ticket-id 30144 --repeat 3
```

Angka 30144 adalah contoh **tickets.id lokal**. Pilih ID inventory yang tersedia. ID iTop dan ticket_ref berbeda. Contoh keluaran dalam dokumen ini memakai fixture sintetis. Tidak ada asumsi tentang isi tiket development bernomor sama.

**Inspector dapat menulis data audit.** Setiap panggilan meminta snapshot lokal dan memanggil get_or_process_ticket_facts. Jika miss, service dapat membuat artefak dan observasi. Hit dapat memperbarui last_seen_at dan last_synced_at. Inventory tiket asli tidak diedit. Satu JWT dipakai sepanjang --repeat, dengan otorisasi divalidasi ulang per pemanggilan.

### Pilih bagian yang ingin dilihat

```powershell
& $py .\scripts\inspect_ticket_facts.py --ticket-id 30144 --view static
& $py .\scripts\inspect_ticket_facts.py --ticket-id 30144 --view temporal
& $py .\scripts\inspect_ticket_facts.py --ticket-id 30144 --view masked
& $py .\scripts\inspect_ticket_facts.py --ticket-id 30144 --view sensitive
& $py .\scripts\inspect_ticket_facts.py --ticket-id 30144 --view stats
& $py .\scripts\inspect_ticket_facts.py --ticket-id 30144 --view evidence
& $py .\scripts\inspect_ticket_facts.py --ticket-id 30144 --view all
```

| View | Bagian model yang dibaca | Cara memahami |
|---|---|---|
| summary (default) | TicketFactResult, versi, waktu, status jurnal dan hitungan ringkas | Mengecek identitas, hak akses, hasil pemrosesan dan kelengkapan tanpa teks pesan |
| static | payload.static_facts | [Task 04](task-04-data-normalization-and-facts.md) menghasilkan atribut terstruktur, hitungan, waktu dasar, durasi tetap, kualitas data dan bukti |
| temporal | temporal | Umur dan inaktivitas sesuai jam evaluasi, beserta alasan jika tidak dapat dihitung |
| masked | payload.masked_text | Proyeksi teks dan posisi yang diizinkan oleh kontrak penyimpanan |
| sensitive | payload.sensitive_data | [Task 04.1](task-04-1-sensitive-data-detection.md) memberikan jumlah rekonsiliasi, tahap, bukti placeholder dan coverage |
| stats | payload.stats | Karakter sebelum/sesudah, fallback HTML, pesan kosong, deteksi dan penggantian aktual |
| evidence | payload.static_facts.evidence dan temporal.evidence | Jalur asal perhitungan. Posisi jurnal dimulai dari nol dan hanya valid untuk versi artefak asal. Referensi deteksi tersedia di sensitive |
| all | TicketFactResult lengkap | Gabungan data berizin dari storage dan temporal, beserta metadata layanan |

View detail memakai nama field model asli dan JSON berindentasi. Timestamp datetime disajikan di Asia/Jakarta dengan +07:00. Dengan --repeat lebih dari satu, JSON merupakan array hasil sesuai urutan. Tabel perbandingan dan peringatan masuk stderr, JSON masuk stdout. Untuk masked dan all, terminal bisa berisi informasi privat yang masih terbaca. Masking berbasis pola memiliki batas. Jangan membagikan atau menyimpan keluaran mentah sembarangan. CLI tidak menampilkan snapshot, ProcessedTicket internal atau fingerprint.

### Memeriksa waktu

```powershell
& $py .\scripts\inspect_ticket_facts.py --ticket-id 30144 --view temporal --evaluation-time "2026-12-25T10:00:00+07:00"
& $py .\scripts\inspect_ticket_facts.py --ticket-id 30144 --view temporal --evaluation-time "2026-12-25T11:00:00+07:00"
```

Jam tanpa offset ditolak. Default memakai waktu aware saat awal setiap iterasi. Jika --evaluation-time diberikan, jam tersebut tetap sepanjang repeat. Waktu evaluasi hanya mengubah perhitungan temporal untuk snapshot saat ini. Ini tidak mengambil versi tiket historis pada jam tersebut. Jika tanggal awal hilang atau urutan waktu tidak valid, periksa temporal.reasons dan nilai null.

## 5. Membaca hasil dan metrik

- [Task 03](task-03-ticket-snapshot.md) memverifikasi JWT dan TICKET_PRIVATE_LOG_USERS. EMPTY berarti tersedia dengan nol entri. ACCESS_DENIED tidak membuka jumlah, isi atau keberadaan baris privat. Nilai agregat yang bergantung pada privat menjadi null. MISSING, UNKNOWN dan NOT_APPLICABLE mengikuti kontrak snapshot.
- TicketFactResult tidak menyimpan ticket_ref. Inspector mengamati pengembalian fungsi snapshot yang sudah diotorisasi dan mengambil hanya referensi berformat huruf/angka tiket yang didukung. Tidak ada query inventory tambahan. Referensi di luar format terminal aman ditampilkan sebagai tidak tersedia.
- CREATED berarti artefak pertama yang terlihat dalam konteks izin tersebut. REPROCESSED berarti versi baru. REUSED berarti memakai artefak yang tersedia. Kembali ke versi terdahulu dapat menghasilkan REUSED dengan ID berbeda dari iterasi sebelumnya.
- Kolom Pipeline mengukur jumlah masuk ke process_ticket_snapshot melalui PY_START pada sys.monitoring Python 3.13 dalam proses CLI satu thread. Tidak ada patch pada service produksi. REUSED masih mungkin memiliki panggilan preprocessing jika dua miss terjadi bersamaan dan pemanggil lain lebih dahulu menyimpan. Jika slot monitoring tidak tersedia, angka ditampilkan sebagai tanda hubung, bukan nol.
- Waktu layanan memakai perf_counter per pemanggilan, termasuk pembacaan snapshot, lookup dan transaksi. Total inspeksi setelah input mencakup loop beserta penyajian, di luar waktu memasukkan JWT dan preflight. Umur dan inaktivitas adalah durasi bisnis dalam detik. Tanda hubung pada ID berubah di baris pertama berarti belum ada pembanding.
- Agregat lengkap mengacu pada sumber lokal yang berlaku. Upstream UNKNOWN tetap berarti kelengkapan iTop langsung belum diketahui. Jumlah alasan kualitas menghitung key alasan, termasuk bidang yang memang tidak berlaku. Nol pola sensitif hanya berarti tidak ditemukan kecocokan pada sumber yang diperiksa. Tidak ada penilaian kepatuhan.

## 6. Keluaran aktual dari demo sintetis

Cuplikan eksekusi PostgreSQL 19 terisolasi. Ringkasan pertama, tabel perbandingan dan hasil skenario ditampilkan bersama. Ringkasan kedua dan ketiga yang berulang serta log runner dihilangkan. UUID, waktu pembuatan dan latensi dapat berbeda pada run lain.

```text
Tiket 30144 | R-036724 | UserRequest | pending
Artefak 42fd65bf-47bb-41a7-8916-416a21f55d9e | CREATED
Versi snapshot 1.0 | hasil 1.1 | normalisasi 1.0 | ekstraksi 1.0 | Asia/Jakarta
Dibuat 2026-12-25T04:20:44.177077+07:00 | Evaluasi 2026-12-25T10:00:00+07:00
Jurnal public AVAILABLE (6 entri)
Jurnal private AVAILABLE (4 entri)
Pola sensitif pada sumber yang diperiksa 0
Agregat lengkap True | upstream UNKNOWN | tanggal hilang 0 | tanggal invalid 0 | alasan kualitas 5
Waktu layanan 404.13 ms | panggilan preprocessing 1

Iterasi | Outcome | Artifact ID | ms | Umur (s) | Inaktif (s) | ID berubah | Pipeline
1 | CREATED | 42fd65bf-47bb-41a7-8916-416a21f55d9e | 404.13 | 6130039.0 | 6123600.0 | - | 1
2 | REUSED | 42fd65bf-47bb-41a7-8916-416a21f55d9e | 221.45 | 6130039.0 | 6123600.0 | False | 0
3 | REUSED | 42fd65bf-47bb-41a7-8916-416a21f55d9e | 157.76 | 6130039.0 | 6123600.0 | False | 0
Pembacaan ulang dapat memperbarui metadata observasi. Pipeline = jumlah panggilan terukur.
Total inspeksi setelah input 783.83 ms

A REUSED 42fd65bf-47bb-41a7-8916-416a21f55d9e umur detik 6130039.0
Satu jam kemudian REUSED 42fd65bf-47bb-41a7-8916-416a21f55d9e umur detik 6133639.0
B - deskripsi berubah REPROCESSED d7fc9dd1-c8c8-4cde-ad6f-291788f11a38 umur detik 6130039.0
Bukti PASSWORD: [REDACTED_PASSWORD]
Kembali ke A REUSED 42fd65bf-47bb-41a7-8916-416a21f55d9e umur detik 6130039.0
Jurnal public berubah REPROCESSED ffd656fa-ddbd-4303-be4f-43bce60cd72c umur detik 6130039.0
Jurnal private berubah REPROCESSED 24a2371d-1c7d-408d-ba31-0f88ece2d895 umur detik 6130039.0
Riwayat reviewer 4 artefak, 5 observasi
Pembaca biasa CREATED 0c65aa9a-c47f-4f67-88ca-1904e8233f5f umur detik 6130039.0
Jurnal private ACCESS_DENIED
```

Pada run ini ID artefak tetap selama tiga pembacaan, dengan pemanggilan pipeline 1, 0, 0. Umur bertambah tepat 3.600 detik ketika jam evaluasi bergeser satu jam. Payload statis sama. Perubahan deskripsi menghasilkan B dengan bukti tersamarkan. Mengembalikan deskripsi awal memakai A lagi. Perubahan masing-masing jurnal membuat versi berikutnya. Sebelum pembaca biasa masuk, reviewer memiliki empat artefak dan lima observasi. Outcome CREATED pembaca biasa menunjukkan pemisahan konteks akses. Tidak ada isi privat yang disalin dari artefak reviewer.

## 7. SQL read-only opsional untuk DBA berwenang

**Akses SQL langsung melewati otorisasi aplikasi.** Kueri ini dapat menghitung gabungan histori beberapa konteks akses. Hanya jalankan oleh administrator yang berwenang setelah migrasi dan hanya pada database yang dimaksud. Ganti 30144 dengan ID lokal. original_ticket_id mempertahankan identitas numerik setelah FK dilepas. Untuk membatasi pada inventory yang masih aktif, gunakan ticket_id.

```sql
BEGIN TRANSACTION READ ONLY;

SELECT count(*) AS artifact_count
FROM audit_ticket_facts
WHERE original_ticket_id = 30144;

SELECT f.id AS artifact_id,
       f.created_at AT TIME ZONE 'Asia/Jakarta' AS created_wib,
       f.snapshot_version, f.processed_version,
       f.normalizer_version, f.extractor_version, f.source_timezone,
       pg_column_size(f) AS artifact_bytes,
       (SELECT count(*) FROM audit_ticket_observations o
        WHERE o.artifact_id = f.id) AS observation_count
FROM audit_ticket_facts f
WHERE f.original_ticket_id = 30144
ORDER BY f.created_at, f.id;

SELECT o.id AS observation_id, o.artifact_id,
       o.captured_at AT TIME ZONE 'Asia/Jakarta' AS captured_wib,
       o.synced_at AT TIME ZONE 'Asia/Jakarta' AS synced_wib,
       o.observed_at AT TIME ZONE 'Asia/Jakarta' AS observed_wib,
       o.last_seen_at AT TIME ZONE 'Asia/Jakarta' AS last_seen_wib
FROM audit_ticket_observations o
JOIN audit_ticket_facts f ON f.id = o.artifact_id
WHERE f.original_ticket_id = 30144
ORDER BY o.captured_at, o.id;

ROLLBACK;
```

pg_column_size memberi ukuran representasi baris, tanpa seluruh overhead indeks, WAL atau TOAST. Histori diurutkan menurut waktu pengambilan snapshot dan ID observasi. Beberapa observasi dapat menunjuk artefak yang sama. Jumlah observasi tidak menyatakan jumlah pemanggilan CLI.

## 8. Diagnosis terminal

| Exit code | Arti |
|---|---|
| 0 | Selesai |
| 1 | Koneksi, kontrak, konfigurasi atau kegagalan lain. Pesan internal disembunyikan |
| 2 | Argumen salah, ID atau repeat tidak positif, waktu tanpa offset, opsi tidak dikenal |
| 3 | Salah satu tabel audit belum tersedia. Periksa Alembic secara manual |
| 4 | Tiket inventory tidak ditemukan |
| 5 | JWT kosong, tidak valid, kedaluwarsa atau izin berubah |
| 6 | Input dibatalkan atau terminal tidak mendukung masukan tersembunyi |

Preflight inspector hanya mengecek keberadaan kedua tabel dalam transaksi read-only. Pemeriksaan revisi dan prasyarat DDL pada bagian pertama dilakukan terpisah. Gunakan --help untuk melihat opsi yang tersedia. Jangan berikan token pada argumen, termasuk saat mencoba menguji validasi.

## 9. Pengujian dan batas verifikasi

```powershell
& $py -B .\scripts\demo_ticket_facts.py --regression
& $py -B .\scripts\demo_ticket_facts.py
.\.venv\Scripts\ruff.exe check --no-cache scripts/inspect_ticket_facts.py scripts/demo_ticket_facts.py tests/test_inspect_ticket_facts.py tests/demo_ticket_facts.py
```

| Kelompok | Lulus | Gagal | Dilewati | Tidak dijalankan |
|---|---:|---:|---:|---:|
| Regresi lama | 120 | 0 | 0 | 0 |
| Task 05.T | 11 | 0 | 0 | 0 |
| Suite utama | 131 | 0 | 0 | 0 |
| Demo terpisah | 1 | 0 | 0 | 0 |

Suite utama dijalankan dengan Python 3.13 dan PostgreSQL 19 sementara. Waktu unittest sebesar 38,993 detik. Peringatan deprecation TestClient dan Alembic serta pesan dari skenario gagal sync lama tetap muncul. Tidak ada kegagalan suite. Ruff lulus pada keempat file Python baru.

[Tes CLI](../backend/tests/test_inspect_ticket_facts.py) mencakup parsing, penolakan opsi JWT dan waktu naive, simulasi tabel belum ada, pembatalan prompt tidak aman, penyembunyian detail exception, token invalid, hasil summary, seluruh view JSON, repeat, ID tidak ditemukan, pemisahan hak akses reviewer dan pembaca biasa dan perhitungan temporal. Prompt disimulasikan dalam tes. Pengalaman mengetik JWT interaktif di terminal pengguna dan hasil tiket development belum diuji. Tidak ada perubahan auth, API, sync, migrasi atau pemrosesan otomatis.

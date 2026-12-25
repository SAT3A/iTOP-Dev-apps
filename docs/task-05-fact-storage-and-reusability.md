# Task 05 — Penyimpanan fakta PostgreSQL dan penggunaan ulang hasil preprocessing

Laporan akhir dan dokumentasi teknis untuk review arsitektur · `remake-backend`

## 1. Ringkasan eksekutif

`get_or_process_ticket_facts` mengambil snapshot berizin, menghitung SHA-256 dari input sumber dan mencari artefak yang kompatibel. Jika cocok, layanan melewati normalisasi, deteksi dan ekstraksi statis. Umur dan inaktivitas dihitung ulang setiap kali. Jika belum cocok, layanan menjalankan Task 04/04.1 dan menyimpan hasil yang diizinkan bersama observasinya dalam satu transaksi.

**Terverifikasi di PostgreSQL sementara** — 120/120 tes lulus, termasuk 100 regresi dan 20 tes Task 05. Migrasi dapat naik, turun ke revisi 0010 dan naik kembali. Tidak ada migrasi pada database aplikasi. Belum ada endpoint, pemicu otomatis, penilaian kepatuhan atau integrasi AI.

## 2. Keputusan arsitektur dan file

Seluruh implementasi Task 05 menggunakan file baru. Tidak ada perubahan pada file lama, termasuk auth, sync, snapshot, masking, skema inventaris dan suite sebelumnya.

| File baru | Tanggung jawab |
|---|---|
| [fingerprint.py](../backend/app/audit/fingerprint.py) | source_fingerprint dan pengodean kanonis |
| [storage.py](../backend/app/audit/storage.py) | StoragePayload, validasi bertingkat dan proyeksi penyimpanan |
| [reuse.py](../backend/app/audit/reuse.py) | ArtifactKey, Compatibility, TicketFactResult, lookup, publikasi dan histori |
| [0011_ticket_facts.py](../backend/migrations/versions/0011_ticket_facts.py) | Dua tabel, indeks, constraint, fungsi dan trigger imutabilitas |
| [test_fact_storage.py](../backend/tests/test_fact_storage.py) | 5 tes unit dan 15 tes PostgreSQL |
| [benchmark_fact_storage.py](../backend/tests/benchmark_fact_storage.py) | Pengukuran sintetis opsional dan batch 100 tiket |
| docs/task-05-fact-storage-and-reusability.md | Dokumen ini |

Layanan memakai koneksi Psycopg dari app.db, SQL berparameter, Pydantic dan migrasi Alembic dengan SQL eksplisit. Tidak ada dependensi baru. Dokumen terkait mencakup [snapshot](task-03-ticket-snapshot.md), [fakta deterministik](task-04-data-normalization-and-facts.md) dan [masking dua tahap](task-04-1-sensitive-data-detection.md).

## 3. ERD dan kompatibilitas inventaris

Tabel berawalan audit_ticket_ adalah tambahan Task 05. Tabel lainnya sudah ada. ticket_syncs dan alembic_version berdiri sendiri.

```mermaid
erDiagram
    tickets ||--o| ticket_details : details
    tickets ||--o{ ticket_logs : journals
    tickets ||--o{ ticket_status_history : history
    tickets ||--o{ ticket_ai_results : analysis
    tickets o|--o{ audit_ticket_facts : "live FK SET NULL"
    audit_ticket_facts ||--o{ audit_ticket_observations : "RESTRICT"
    tickets {
        bigint id PK
        bigint itop_ticket_id UK
        text ticket_ref
        text ticket_class
        text status
        timestamptz synced_at
    }
    ticket_details {
        bigint ticket_id PK,FK
        text solution
        jsonb change_data
    }
    ticket_logs {
        bigint ticket_id PK,FK
        text kind PK
        jsonb entries
    }
    ticket_status_history {
        bigint id PK
        bigint ticket_id FK
        timestamptz observed_at
    }
    ticket_ai_results {
        bigint id PK
        bigint ticket_id FK
        text model
        jsonb result
    }
    ticket_syncs {
        bigint id PK
        text status
    }
    alembic_version {
        varchar version_num PK
    }
    audit_ticket_facts {
        uuid id PK
        bigint ticket_id FK
        bigint original_ticket_id
        text source_fingerprint
        text snapshot_version
        text processed_version
        text normalizer_version
        text extractor_version
        text source_timezone
        jsonb masked_text
        jsonb static_facts
        jsonb sensitive_data
        jsonb stats
        timestamptz created_at
    }
    audit_ticket_observations {
        bigint id PK
        uuid artifact_id FK
        timestamptz captured_at
        timestamptz synced_at
        timestamptz observed_at
        timestamptz last_seen_at
        timestamptz last_synced_at
    }
```

### Inventaris yang sudah ada

Sumber DDL adalah [0008_rest_inventory.py](../backend/migrations/versions/0008_rest_inventory.py). tickets.id adalah bigint identity. itop_ticket_id unik, ticket_ref hanya diindeks. Ada indeks halaman, kelas/status dan status. ticket_details memakai PK sekaligus FK. ticket_logs memakai PK (ticket_id, kind) dengan entries berupa array JSONB. ticket_status_history memiliki indeks ticket_status_timeline(ticket_id, id DESC). Seluruh empat tabel anak lama menggunakan ON DELETE CASCADE. ticket_syncs memiliki indeks unik parsial untuk satu pekerjaan running.

[Sync REST](../backend/app/fetch_tickets/sync.py) melakukan upsert berdasarkan itop_ticket_id, memperbarui detail/jurnal dan dapat menghapus baris ticket_logs. Tidak ditemukan penghapusan tiket induk dalam jalur sync. Task 05 tidak menambah ketergantungan pada ticket_syncs atau FK ke jurnal dan tidak memecah array entries.

### Penilaian read-only ticket_ai_results

Tabel ini dirancang untuk hasil analisis per tiket dan model. Kolomnya id bigint identity PK, ticket_id bigint NOT NULL FK tickets.id ON DELETE CASCADE, source_last_update timestamp nullable, model text, result JSONB dan created_at timestamptz. Indeks ai_ticket_results(ticket_id,id DESC) tidak unik. Tidak ada constraint unik gabungan untuk model atau versi sumber.

[Inventory._detail](../backend/app/fetch_tickets/inventory.py) membaca satu hasil terbaru berdasarkan id DESC sebagai analysis. Jalur pemanggilan dari [routes.py](../backend/app/fetch_tickets/routes.py) adalah GET /v2/tickets/inventory/{ticket_id} dan GET /v2/tickets/inventory/by-ref/{ticket_ref}. Tidak ditemukan penulis hasil AI aktif di app. Test kontrak menyisipkan hasil sintetis. Penilaian ini berdasarkan implementasi dan DDL, tanpa memeriksa konten pelanggan atau jumlah baris dev.

Tabel tersebut tidak menyediakan identitas preprocessing, versi kompatibilitas atau isolasi jurnal privat seperti Task 05. Menaruh artefak di situ berisiko mengekspos data melalui analysis dan menghapus histori lewat cascade. Tabel dibiarkan utuh. Sebelum AI ditambahkan, tinjau kembali pembatasan akses analysis, versi model/prompt, keterkaitan artefak dan retensi.

## 4. Skema, indeks dan penghapusan

- audit_ticket_facts.id adalah UUID acak. ticket_id mengacu ke **tickets.id**. original_ticket_id mempertahankan identitas numerik setelah tiket dihapus. CHECK menjaga kedua ID sama selama FK masih aktif. Penghapusan tiket melepaskan FK melalui SET NULL. Lookup selalu memerlukan FK aktif sehingga baris lama tidak menempel kembali ketika ID dipakai ulang.
- Constraint unik mencakup ticket_id, source_fingerprint, snapshot_version, processed_version, normalizer_version, extractor_version dan source_timezone. Indeks B-tree unik itu melayani pencarian per tiket. Setelah FK dilepas, baris di luar namespace aktif tidak dipakai ulang.
- Trigger immutable_ticket_artifact menolak UPDATE kecuali pelepasan FK dengan seluruh kolom lain tetap sama. Ini melindungi payload historis. FK observasi memakai RESTRICT. Peran administratif tetap mampu menghapus data secara eksplisit. Tidak ada pembersihan otomatis.
- audit_ticket_observations.id bigint identity. Indeks audit_observation_latest(artifact_id, captured_at DESC, id DESC) mendukung join dan histori. CHECK memastikan last_seen_at tidak mendahului captured_at. Tidak ada GIN.
- DELETE induk telah diuji. TRUNCATE tickets kini juga memiliki dependensi FK audit. Jangan menggunakan TRUNCATE CASCADE untuk maintenance inventaris karena dapat ikut menghapus histori. Gunakan prosedur penghapusan yang mempertahankan audit. Downgrade menghapus tabel audit dan datanya. Cadangkan dahulu jika datanya diperlukan.

## 5. Fingerprint sumber

Satu SHA-256 heksadesimal dihitung sebelum preprocessing atas JSON UTF-8 ringkas. Key objek diurutkan, NaN ditolak, array mempertahankan urutan dan duplikat. Datetime aware dikonversi ke UTC ISO, datetime sumber tanpa offset tetap tanpa offset. String tanggal jurnal dipertahankan sebagai input asli. Objek change_data dikodekan terpisah dengan urutan anggota asli sampai ke tingkat terdalam. Perubahan posisi anggota dapat memindahkan bukti Task 04.1 seperti `steps[2]{1}`. Perubahan urutan itu sengaja memicu versi baru.

| Masuk fingerprint | Dikecualikan |
|---|---|
| Seluruh field Ticket selain synced_at, termasuk tiga identitas, kelas, kedua status, prioritas, organisasi, caller, penugasan, teks, waktu bisnis dan indikator lampiran | captured_at, synced_at di tiket dan metadata, waktu proses dan evaluasi |
| Kehadiran detail, tanggal/kode resolusi, solusi, change_data, data_quality dan seluruh observasi status dalam urutan snapshot | JWT, user pemanggil, request ID, job sync dan payload AI |
| Availability publik dan privat. Jika diizinkan dan ada, count serta urutan date, message, message_html, user_id, user_login. Posisi implisit dari indeks array | Isi jurnal terlarang serta atribut jurnal tambahan yang tidak dikonsumsi preprocessing |

Key absen, null, string kosong, array kosong, nol dan false terpisah pada sumber JSON yang masih membedakannya. Jika sinkronisasi sebelumnya sudah menyatukan nilai, Task 05 tidak bisa mengembalikan perbedaan yang hilang. last_update tetap bagian sumber, tetapi tidak cukup untuk memutuskan reuse. Dua nilai kredensial yang menjadi placeholder identik menghasilkan fingerprint berbeda.

Representasi mentah hanya berada di memori proses. Tidak ada logging input kanonis atau hash per kredensial. SHA-256 tanpa kunci mengungkap kesamaan input dan dapat dipakai mengecek tebakan jika sebagian besar sumber diketahui. Batasi akses kolom, backup dan diagnostik. Fingerprint tidak dimasukkan ke hasil layanan atau HTTP.

## 6. Kompatibilitas

Versi diambil dari SnapshotMetadata dan default model Metadata yang benar-benar digunakan. Kontrak saat ini adalah snapshot 1.0, processed 1.1, normalizer 1.0 dan extractor 1.0. source_timezone memakai SOURCE_ZONE.key dari ITOP_SOURCE_TIMEZONE, default Asia/Jakarta. Perubahan salah satu unsur atau sumber menghasilkan lookup berbeda.

Kesepakatan pemeliharaan yang diperlukan adalah menaikkan normalizer_version bila normalisasi, seleksi teks, masking, deteksi, rekonsiliasi atau sanitasi ekspor berubah. Naikkan extractor_version bila kalkulasi berubah dan processed_version bila bentuk hasil, bukti atau interpretasi penyimpanan berubah. Perubahan input kanonis juga harus ditinjau bersama versi kontrak. Tidak ada masking_version atau access_scope terpisah. Disiplin menaikkan versi tetap kewajiban pengembang.

## 7. Kontrak penyimpanan dan contoh JSONB

ArtifactKey berisi identitas teknis, versi, timestamp dan ketersediaan dari snapshot tepercaya. _insert menolak objek selain StoragePayload dan memvalidasi ulang JSON secara strict sebelum binding. JWT hanya digunakan untuk otorisasi. StoragePayload memiliki empat grup.

| Kolom | Isi yang diperbolehkan |
|---|---|
| masked_text | build_masked_normalized_text(processed), dengan penyaringan tambahan JWT berbentuk umum dan sisa markup. Teks jurnal menyertakan jenis, posisi dan sumber teks |
| static_facts | Indikator tiket, statistik jurnal, waktu dasar, durasi statis, data_quality dan evidence terikat versi |
| sensitive_data | Tipe, jumlah, tahap, posisi, jalur aman, bukti placeholder tetap dan coverage |
| stats | Statistik normalisasi termasuk jumlah deteksi dan masking Task 04.1 |

Model memeriksa kelas, kode status dan prioritas yang diizinkan, key alasan, jalur tanggal, posisi dan jenis jurnal, key coverage, bentuk jalur change, label bukti dan konsistensi hitungan. Kode workflow di luar allowlist ditolak agar teks bebas tidak disimpan di kolom sekunder. Perlu verifikasi kamus workflow deployment sebelum peluncuran. Field baru dalam model sumber harus melalui review kontrak.

Contoh potongan dua kolom JSONB untuk kredensial sintetis di deskripsi.

```json
{
  "masked_text": {
    "description": "Password: [REDACTED_PASSWORD]"
  },
  "sensitive_data": {
    "sensitive_data_detected": true,
    "total_occurrences": 1,
    "detections": [
      {
        "type": "PASSWORD",
        "source_field": "ticket.description",
        "journal_kind": null,
        "source_position": null,
        "occurrences": 1,
        "masked_evidence": "PASSWORD: [REDACTED_PASSWORD]",
        "detection_stage": "BOTH",
        "source_references": ["ticket.description"],
        "uncertain_match": false
      }
    ]
  }
}
```

Snapshot, full ProcessedTicket, HTML sumber, teks internal tanpa masking, array jurnal mentah, history mentah, change_data mentah, penulis, detector state dan waktu evaluasi tidak menjadi payload. Normalisasi dapat menghasilkan teks identik dengan teks asli jika tidak ada yang perlu dibersihkan. Identitas biasa tetap bisa muncul di dalam teks. Masking berbasis pola tidak menjamin seluruh rahasia atau informasi pribadi hilang.

## 8. Otorisasi dan akses historis

| Konteks | Perilaku |
|---|---|
| JWT tidak valid, kedaluwarsa atau identitas tidak dapat dipercaya | Gagal sebelum mengembalikan artefak |
| Reviewer di TICKET_PRIVATE_LOG_USERS | Snapshot boleh membaca jurnal privat. Hanya artefak dengan fingerprint dan coverage sesuai yang bisa dipakai |
| Pengguna biasa | Task 03 mengecualikan privat dari SQL. Status ACCESS_DENIED, teks dan jumlah privat null. Agregat tergantung privat ikut null. Tidak ada referensi posisi, deteksi atau statistik yang berasal dari privat |
| Reviewer dengan jurnal privat kosong | EMPTY dan jumlah 0. Berbeda dari akses ditolak |
| Akses dicabut sebelum request berikutnya | Token sama mengikuti keputusan terbaru. Versi terbatas dicari atau dibuat secara terpisah |
| Akses berubah di tengah proses | Pemeriksaan ulang sebelum lookup dan sebelum commit menolak perubahan izin. Transaksi dibatalkan |
| Sumber kembali ke versi terdahulu | Reuse hanya melalui snapshot baru yang kompatibel dan masih berizin |

Tidak ada fungsi publik baca histori berdasarkan UUID. Tidak ada parameter izin dari pemanggil. SQL menyaring ticket_id aktif dan kondisi ACCESS_DENIED dari static_facts sebelum mengembalikan payload, termasuk untuk pencarian observasi dan penentuan outcome. Fingerprint memisahkan ketersediaan sumber. Model memverifikasi ulang kedua availability. Histori terbatas tidak menggeser histori reviewer. Pemisahan ini diterapkan oleh layanan internal, bukan PostgreSQL RLS. Batasi akses SQL langsung.

## 9. Jalur cache dan pemakaian

```python
from datetime import UTC, datetime
from app.audit.reuse import get_or_process_ticket_facts

result = get_or_process_ticket_facts(
    ticket_id=30144,
    access_token=authenticated_token,
    evaluation_time=datetime(2026, 12, 23, 3, tzinfo=UTC),
)
static = result.payload.static_facts
masked = result.payload.masked_text
age = result.temporal.ticket_age_seconds
```

```mermaid
flowchart TD
    A[Validasi waktu dan JWT] --> B[Snapshot lokal Task 03]
    B --> C[Fingerprint dan versi]
    C --> D{Lookup berizin cocok?}
    D -->|Ya| E[Validasi StoragePayload]
    D -->|Tidak| F[Tutup transaksi lookup]
    F --> G[Task 04 dan 04.1 di memori]
    G --> H[Bangun proyeksi aman]
    H --> I{Lookup ulang dengan lock}
    I -->|Sudah tersedia| E
    I -->|Belum tersedia| J[Insert artefak]
    J --> K[Catat observasi]
    E --> K
    K --> L[Hitung temporal dan periksa izin]
    L --> M[Commit dan kembalikan TicketFactResult]
```

CREATED berarti artefak pertama yang terlihat dalam konteks izin saat ini. REPROCESSED berarti versi baru ketika sudah ada artefak yang terlihat. REUSED berarti artefak yang sudah tersedia dipakai, termasuk ketika pemanggil lain menang dalam perlombaan publikasi. Hasil menyertakan UUID, ID inventory, versi, waktu pembuatan, outcome, payload dan temporal.

Task 03 tetap memakai transaksi READ ONLY REPEATABLE READ. Snapshot ditutup sebelum hashing. Ketika miss, transaksi lookup awal juga ditutup sebelum preprocessing. Hit tetap membaca snapshot untuk memverifikasi data dan izin. Ia tidak menjalankan proses normalisasi, deteksi atau ekstraksi fakta statis.

## 10. Waktu, histori dan konkurensi

- calculate_temporal_facts menghitung umur dari evaluation_time dikurangi created_at serta inaktivitas dari evaluation_time dikurangi last_updated_at. Jam harus aware dan dikonversi ke UTC. Alasan data hilang dan kronologi terbalik mengikuti Task 04. Pergantian jam saja tidak menambah artefak.
- Publikasi memakai pg_advisory_xact_lock berdasarkan ID inventory. Transaksi final memeriksa ulang cache setelah mendapat lock. Dua miss bisa sama-sama menghabiskan CPU. Constraint unik dan pemeriksaan ulang mencegah dua artefak aktif yang sama. Insert dan observasi commit atau rollback bersama.
- Urutan histori mengikuti captured_at dari transaksi snapshot PostgreSQL. Jika seri, id observasi menjadi pemecah seri deterministik. observed_at adalah waktu pencatatan di database. synced_at merekam waktu sinkronisasi sumber. Ketiganya tidak membuktikan waktu transisi bisnis di iTop.
- Pembacaan berulang pada versi yang sama memperbarui last_seen_at dan last_synced_at tanpa menambah baris. Jadi hit tetap dapat melakukan UPDATE ringan. Penulisan terlambat dicocokkan dengan observasi sebelum dan sesudah waktu tangkap. Jika A1 dan A3 sudah digabung sebelum B2 tiba, interval dipecah kembali sehingga histori menjadi A1 → B2 → A3. Pembacaan terkini mengikuti urutan captured_at dan id, bukan waktu selesai pemrosesan.
- Histori menyimpan perubahan yang diamati, bukan log setiap request. Kompresi menyimpan batas awal dan akhir. Titik tengah yang sama dan transisi yang tidak pernah terbaca tidak selalu dapat direkonstruksi. Jam server yang mundur atau waktu tangkap seri membatasi presisi urutan.
- Jalur bukti berlaku hanya untuk UUID artefak dan versi snapshot asal. Jangan mencari posisi jurnal lama pada snapshot baru sebelum memverifikasi kecocokan. Teks mentah yang dihapus upstream tidak dapat direkonstruksi dari bukti tersamarkan.

## 11. Penanganan kegagalan

| Kondisi | Hasil |
|---|---|
| ID salah, evaluation_time naive, input fingerprint tidak valid | ValueError dengan pesan terbatas |
| Token atau hak berubah | TokenError atau kegagalan konfigurasi auth, akses dihentikan |
| Tiket hilang | TicketNotFound |
| Gangguan pembacaan snapshot | SnapshotReadError mengikuti Task 03 |
| Versi tidak cocok | Miss dan pembuatan artefak kompatibel |
| JSONB tidak sah, gagal koneksi/SQL penyimpanan, insert gagal | FactStorageError tanpa payload database. Transaksi aktif rollback |

Validasi mendeteksi kerusakan struktur dan pelanggaran kontrak yang diperiksa. Tidak ada tanda tangan antimanipulasi terhadap administrator database yang mampu mengganti data dengan nilai lain yang masih valid. Tidak ada fallback otomatis ke artefak beda versi.

## 12. Verifikasi migrasi dan tes

Head awal yang terverifikasi adalah 0010_tickets_only dan head baru 0011_ticket_facts. Runner memakai klaster PostgreSQL 19 sementara di loopback dengan DATABASE_URL proses khusus dan database disposable audit_t_*. Tidak ada perubahan database dev, role atau privilege. Migrasi baru diuji saat instalasi kosong, downgrade ke 0010 dan upgrade lagi dengan data tiket sintetis. Digest snapshot sebelum dan sesudah sama. Tes juga memeriksa pelepasan FK saat tiket dihapus, artefak tetap tersimpan dan UPDATE payload ditolak.

Perintah inti PowerShell dari backend. Perintah test_env dijalankan di lingkungan khusus tersebut. Pastikan base URL uji mengarah ke database bernama audit pada server disposable, dengan izin membuat database uji. Jangan arahkan pengujian destruktif ke database aplikasi.

```powershell
.\.venv\Scripts\alembic.exe heads
.\.venv\Scripts\python.exe scripts/test_env.py -p test_fact_storage.py
.\.venv\Scripts\python.exe scripts/test_env.py
.\.venv\Scripts\python.exe scripts/test_env.py -p benchmark_fact_storage.py
.\.venv\Scripts\ruff.exe check --no-cache app/audit/fingerprint.py app/audit/reuse.py app/audit/storage.py migrations/versions/0011_ticket_facts.py tests/test_fact_storage.py tests/benchmark_fact_storage.py
```

Runner memanggil alembic upgrade head lalu unittest discover. Tes migrasi memanggil command.downgrade dan command.upgrade melalui Alembic API dengan koneksi disposable. Database uji dihapus setelah runner selesai.

| Kelompok suite final | Lulus | Gagal/error | Dilewati | Tidak dijalankan |
|---|---:|---:|---:|---:|
| Regresi existing | 100 | 0 | 0 | 0 |
| Task 05 unit | 5 | 0 | 0 | 0 |
| Task 05 integrasi PostgreSQL | 15 | 0 | 0 | 0 |
| **Total suite** | **120** | **0** | **0** | **0** |

Suite penuh memerlukan 30,508 detik menurut unittest. Percobaan unit langsung di luar runner melewati 15 tes PostgreSQL sesuai guard. Semuanya kemudian dijalankan dan lulus dalam runner terisolasi. Tes benchmark dijalankan terpisah. Ruff lulus untuk enam file Python baru. Ada peringatan deprecation Starlette/TestClient dan path_separator Alembic, serta pesan kegagalan sync yang diharapkan dari tes negatif lama.

Cakupan mencakup fingerprint, tipe JSON, urutan perubahan, duplikat, kredensial dengan hasil masking identik, validasi key sekunder, penolakan objek mentah, JSONB round trip, rollback, korupsi, perubahan versi, histori, izin dua arah, pencabutan sebelum dan saat proses, konkurensi dengan barrier, hasil terlambat serta hit tanpa pemanggilan ulang pipeline.

## 13. Pengukuran performa aktual

Benchmark opsional terakhir lulus 1/1 dalam 141,140 detik termasuk batch. Untuk tiap fixture, satu iterasi pemanasan dikeluarkan, lalu 20 pengukuran dengan perf_counter_ns. Median memakai statistics.median, p95 memakai peringkat ke-19 dari 20 sampel yang diurutkan. Seluruh nilai waktu di tabel dalam milidetik.

| Tahap | 10 median | 10 p95 | 402 median | 402 p95 |
|---|---:|---:|---:|---:|
| Snapshot berizin | 131,229 | 240,437 | 127,678 | 140,040 |
| Fingerprint | 0,203 | 0,312 | 1,112 | 1,641 |
| Preprocessing satu kali | 1,896 | 2,845 | 21,571 | 25,031 |
| Proyeksi aman dan serialisasi | 0,399 | 0,490 | 2,314 | 3,521 |
| Persistensi artefak dan observasi | 16,967 | 37,077 | 16,210 | 25,008 |
| Lookup kompatibel dan validasi | 1,376 | 2,194 | 3,690 | 5,024 |
| Kalkulasi temporal | 0,041 | 0,070 | 0,039 | 0,085 |
| **End-to-end miss** | **409,119** | **487,884** | **467,317** | **538,808** |
| **End-to-end hit** | **269,438** | **292,988** | **287,240** | **327,444** |

Fixture pending memiliki 6 entri publik dan 4 privat. Fixture event memiliki 402 entri publik dan privat kosong. Input menggunakan reviewer sintetis. Judul diganti untuk menghasilkan miss dengan last_update tetap. Pembacaan ulang langsung menghasilkan hit. Tahap persistensi terisolasi mencakup transaksi insert, validasi ulang, observasi dan commit pada koneksi terbuka. Lookup terisolasi memakai koneksi terbuka yang sama. Jalur lengkap memakai koneksi layanan normal, validasi ulang izin dan lock. Karena ada bagian yang tumpang tindih, jangan menjumlahkan median tahap untuk memperkirakan end-to-end.

Pada run terakhir, median hit lebih rendah sekitar 34% untuk 10 entri dan 39% untuk 402 entri. Snapshot dan pembukaan koneksi tetap memiliki biaya besar. Pengujian awal sebelum perapihan akhir mencatat median hit 150,234 dan 162,557 ms. Variasi antar-run cukup tinggi. Pengukuran ini bukan prediksi kapasitas produksi.

### Batch sintetis

Seratus tiket unik memakai konten fixture pending. Spy membungkus pemanggilan process_ticket_snapshot yang asli. Setiap putaran memanggil layanan secara berurutan. Lima deskripsi diedit langsung tanpa menaikkan timestamp bisnis.

| Putaran | Request | Pemanggilan preprocessing | Artefak kumulatif | Observasi kumulatif |
|---|---:|---:|---:|---:|
| Inisialisasi | 100 | 100 | 100 | 100 |
| Semua tetap | 100 | 0 | 100 | 100 |
| Lima berubah | 100 | 5 | 105 | 105 |

Total 105 pemanggilan preprocessing dalam 300 request. Snapshot dan fingerprint tetap diperiksa pada setiap request.

## 14. Ukuran penyimpanan aktual

Ukuran dalam byte menggunakan pg_column_size pada tiap kolom dan whole-row artefak/observasi untuk sampel terakhir per fixture. Hasil meliputi dampak kompresi PostgreSQL pada data sintetis yang repetitif. Nilai whole-row tidak sama dengan penjumlahan sederhana komponen. Indeks, WAL, ruang halaman, dead tuples dan biaya fisik TOAST tambahan tidak dihitung sebagai kapasitas disk total.

| Komponen | 10 entri | 402 entri |
|---|---:|---:|
| masked_text | 798 | 4.297 |
| static_facts | 1.507 | 1.493 |
| sensitive_data | 496 | 448 |
| stats | 326 | 323 |
| **Artefak** | **3.296** | **6.736** |
| Observasi | 88 | 88 |

## 15. Keterbatasan dan retensi

- Hasil sebatas snapshot lokal. Ketersediaan upstream, lampiran dan perubahan yang luput dari sinkronisasi tidak dapat disimpulkan.
- Masking mengikuti batas Task 04.1. Bentuk rahasia baru, fragmen kompleks dan informasi privat nonkredensial bisa tetap muncul. Proyeksi aman adalah pembatasan struktur dan pola yang dikenali. Lakukan review tambahan sebelum data diberikan ke pihak lain.
- Penyimpanan lebih banyak versi berarti lebih banyak teks privat tersamarkan dan informasi teknis yang harus dilindungi. Persetujuan retensi harus mencakup artefak, observasi, backup, legal hold dan hak baca. Tentukan durasi bersama pemilik data dan tim keamanan. Pertahankan artefak selama masih dirujuk bukti yang wajib disimpan. Hapus hanya dengan prosedur terotorisasi yang memeriksa referensi dan backup. Tidak ada cleanup job.
- Lock menserialisasi publikasi per tiket. Pemrosesan paralel saat miss tetap bisa berulang. Pembaruan last_seen_at menghasilkan write walau jumlah baris tetap. Perlu mengukur beban koneksi, WAL dan kontensi sebelum memperbesar concurrency.
- Hasil lokal ini tidak memverifikasi konfigurasi akses, variasi status kustom, ukuran data atau performa database dev/produksi. Migrasi belum diaplikasikan ke sana.

## 16. Rekomendasi Task 05.1

Tetapkan identitas layanan tepercaya dan prinsip akses minimum untuk proses otomatis. Uji ulang pencabutan akses, gunakan batch kecil dengan batas concurrency, dan ukur biaya koneksi sebelum memilih pooling. Pisahkan metrik jumlah tiket, cache hit, CPU yang benar-benar dijalankan, error validasi dan observasi baru. Jangan mencatat isi sumber, kredensial atau fingerprint. Verifikasi kode workflow dan kebijakan retensi sebelum peluncuran.

Rekomendasi tersebut belum diimplementasikan. Task 05 berhenti pada layanan Python internal, migrasi, pengujian dan pengukuran. Tidak ada perubahan sync, scheduler, queue, rule engine, AI, pseudonimisasi, klasifikasi jurnal atau endpoint.

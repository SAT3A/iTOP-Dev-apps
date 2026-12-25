# Task 01 — Assessment backend iTop untuk audit kepatuhan tiket

**Konteks untuk AI penerima.** Dokumen ini memotret working tree branch `remake-backend` pada 23 Desember 2026, zona kerja Asia/Jakarta. Seluruh path relatif terhadap root repository. Nomor baris mengacu pada versi saat diperiksa. Sejumlah file penting, termasuk `backend/app/auth/`, `backend/app/fetch_tickets/` dan revisi 0010, masih untracked saat pemeriksaan. Isi checkout lain bisa berbeda.

**Batas pemeriksaan.** Instruksi `AGENTS.md`, `README.md`, `backend/README.md`, `data/README.md` dan `docs/panduan-database-tiket.md` dibaca sebelum implementasi. Pencarian vault dilakukan tanpa mengubahnya. Pemeriksaan menggunakan source code, metadata paket di virtual environment dan query agregat PostgreSQL lokal dengan transaksi read-only. Tidak ada panggilan API eksternal, pembacaan tiket live, pengujian layanan, eksekusi migrasi, instalasi paket atau perubahan aplikasi/database. Hanya dokumen assessment ini yang dibuat.

**Cara membaca bukti**

- **Kode** berarti perilaku yang terlihat dari implementasi. Ini belum membuktikan keberhasilan di server tujuan.
- **Lokal** berarti hasil pemeriksaan environment dan PostgreSQL saat assessment. Angka dapat berubah setelah sync.
- **Perlu verifikasi** menandai hal yang bergantung pada iTop DEV, deployment, izin atau keputusan bisnis.
- **Rekomendasi** adalah pertimbangan arsitektur. Belum ada implementasi auditor. Journal Classification dan Fact Registry di luar cakupan. Task 02 belum dimulai.

## 1. Executive Summary

**Backend cukup untuk memulai evaluasi kelengkapan dokumentasi pada kondisi tiket terakhir.** Contohnya, untuk tiket pending, auditor dapat memeriksa alasan, pihak yang ditunggu, kebutuhan dan jadwal tindak lanjut dari field dan jurnal yang diizinkan. Keberadaan teks saja belum membuktikan kepatuhan.

| Temuan lokal | Dampak ke auditor |
|---|---|
| 31.592 tiket, 31.592 nomor referensi berbeda, seluruhnya memiliki detail | Inventory lokal layak menjadi sumber baca utama lintas kelas. |
| 13 tiket pending, seluruhnya memiliki teks `pending_reason` setelah pemeriksaan spasi sederhana | Pemeriksaan kolom kosong saja tidak cukup untuk menemukan kekurangan isi. |
| 94.126 entri jurnal, 51 kumpulan jurnal berisi lebih dari 20 entri | Membaca halaman pertama saja dapat menghilangkan bukti. |
| 31.592 baris riwayat, semuanya `previous_status IS NULL` | Belum ada perpindahan status yang bisa diukur dari data lokal ini. |
| 68 ID organisasi berbeda, tidak terlihat pembatasan organisasi di query aplikasi | Cakupan akses perlu diputuskan sebelum hasil audit atau bukti dibagikan. |
| Nol hasil AI, belum ada policy engine, audit run atau scheduler aktif di kode | Tabel hasil AI yang ada belum memenuhi kebutuhan audit yang bisa ditelusuri. |

**Keputusan paling penting** adalah menetapkan kapan bukti cukup untuk menyatakan pelanggaran. Bedakan “sudah diperiksa dan syarat tidak terpenuhi” dari “sumber tidak tersedia, tidak lengkap, atau tidak boleh dibaca”. Pemeriksaan SLA historis dan respons pertama engineer belum dapat diandalkan tanpa bukti tambahan.

## 2. Existing Technology Stack

| Area | Temuan dan sumber |
|---|---|
| Bahasa dan runtime | Lokal Windows, Python 3.13.5 di `backend/.venv`. Panduan instalasi menyebut Python 3.13. |
| API | FastAPI 0.168.4, Uvicorn 0.58.0, Pydantic 2.14.4. Handler utama berupa fungsi sinkron. `backend/app/main.py:1–19`. |
| Database | PostgreSQL lokal 19.0, schema `public`. Psycopg 3.3.10 dengan `dict_row`, SQL langsung dan parameter terikat. `backend/app/db.py:11–17`. Tidak ditemukan ORM untuk entitas aplikasi atau connection pool eksplisit. |
| Migrasi | Alembic 1.20.1 dan SQLAlchemy 2.1.10 untuk koneksi migrasi. DDL SQL eksplisit, tanpa metadata model untuk autogenerate. `backend/alembic.ini`, `backend/migrations/env.py:1–24`. |
| Dependensi | `backend/requirements.txt:1–8` mendefinisikan rentang dependensi, instalasi via pip di README. Tidak ada lockfile aktif. Versi di tabel ini adalah yang terpasang, bukan jaminan hasil install ulang. |
| Klien iTop | HTTPX 0.29.0 sinkron, REST 1.3 dan OQL. `tzdata` 2026.6 terpasang. Tidak ada jalur MCP aktif di backend. |
| Autentikasi | `LoginRequest` → `ItopApi.check_credentials()` → JWT HS256 buatan aplikasi dengan pustaka standar. TTL default 480 menit, dapat dikonfigurasi. Pembatasan 10 kegagalan per 60 detik per alamat klien disimpan dalam memori proses. `backend/app/auth/routes.py:13–93`, `tokens.py:20–108`. |
| Otorisasi | FastAPI `HTTPBearer`, `current_claims()`, `current_user()`, identitas dari `sub`. Jurnal privat memakai daftar username yang diizinkan. Tidak terlihat pemeriksaan role khusus untuk memulai sync. `backend/app/auth/deps.py:7–22`. |
| Background dan scheduler | `BackgroundTasks` dalam proses API untuk sync, CLI terpisah dan `ThreadPoolExecutor` untuk membaca halaman. Tidak ditemukan antrean persisten, worker terpisah atau penjadwal di repository. Konfigurasi di luar repo belum diperiksa. |
| Logging | `logging.getLogger(__name__)`, ringkasan kegagalan terbatas dan metadata di `ticket_syncs`. Tidak terlihat konfigurasi log terstruktur lintas request. `backend/app/fetch_tickets/sync.py:12,222–238`. |
| Konfigurasi | `backend/app/envfile.py:10–42` membaca `backend/.env` melalui `db.py`. Variabel proses yang sudah ada diprioritaskan. Kunci penting meliputi `DATABASE_URL`, `AUDIT_DB_PORT`, `ITOP_BASE_URL`, `ITOP_REST_TOKEN`, `AUTH_JWT_SECRET`, `AUTH_TOKEN_EXPIRE_MINUTES` dan `TICKET_PRIVATE_LOG_USERS`. |
| Pengujian | `unittest`, `unittest.mock`, FastAPI `TestClient`, PostgreSQL sementara untuk integrasi. Detail di bagian 12. |
| AI | Tidak ditemukan pemanggilan LLM, SDK provider aktif, prompt atau pipeline ekstraksi. Hanya pembacaan hasil tersimpan oleh `inventory._detail()`. OpenAI-compatible untuk development/demo dan Bedrock untuk produksi adalah target. |

## 3. Existing Project Structure

| Lokasi | Peran dan konvensi |
|---|---|
| `backend/app/main.py:7–19` | Uvicorn memuat `app.main:app`. Mendaftarkan dua router, redirect `/` ke `/docs`, dan `GET /health` statis. Tidak ada middleware kustom yang didaftarkan di sini. Health tidak menguji PostgreSQL atau iTop. |
| `backend/app/auth/` | `routes.py` menangani login dan identitas. `deps.py` memasok dependensi, `tokens.py` menangani token. |
| `backend/app/fetch_tickets/routes.py:14–108` | Controller memvalidasi parameter, menyuntikkan pengguna, memanggil fungsi domain dan menerjemahkan error ke HTTP. |
| `backend/app/fetch_tickets/service.py:8–31` | Query live untuk UserRequest, allowlist status, pola referensi dan pemilihan field. |
| `backend/app/fetch_tickets/itop_rest.py:19–149` | `ItopApi` mengurus transport, validasi respons, pagination dan retry. |
| `backend/app/fetch_tickets/inventory.py:8–108` | Lapisan baca SQL fungsional. `progress`, `page`, `detail`, `detail_by_ref`, `_detail`, `private_access`, `logs`. |
| `backend/app/fetch_tickets/sync.py:13–249` | Seleksi field, transformasi, orkestrasi dan penulisan SQL dalam satu modul. Bisa dijalankan sebagai CLI. |
| `backend/app/fetch_tickets/probe.py:15+` | CLI pemeriksaan live. Membutuhkan akses iTop dan dapat mencetak data tiket. Tidak dijalankan. |
| `backend/app/db.py`, `envfile.py` | Utilitas koneksi dan konfigurasi. Koneksi dibuka langsung oleh fungsi data. Tidak ada abstraksi repository berbasis class atau session ORM. |
| `backend/migrations/versions/` | Model relasional ditentukan oleh DDL. Revisi 0007–0010 memuat evolusi schema. |
| `backend/tests/`, `backend/scripts/` | Tes dan pembungkus pengujian terisolasi. |

### Kontrak API yang aktif

Selain health, terdapat dua operasi auth dan sembilan operasi tiket. Semua route di bawah `/v2/tickets` membutuhkan Bearer JWT lewat `Depends(current_user)` pada router.

| Method dan path | Implementasi dan batas data |
|---|---|
| `POST /auth/login`, `GET /auth/me` | `login()`, `me()`. Login menerima model Pydantic `LoginRequest`. Me membaca klaim token. |
| `GET /v2/tickets`, `GET /v2/tickets/{ref}` | `list_tickets()`, `ticket_detail()`. Live UserRequest dengan field terbatas. Default pending, halaman 1, limit 25. Tidak mengisi PostgreSQL. |
| `POST /v2/tickets/sync` | `start_rest_sync()`, parameter `full_refresh=false`. HTTP 202 saat diterima dan 409 bila sedang sibuk. |
| `GET /v2/tickets/sync/latest`, `GET /v2/tickets/sync/{sync_id}` | `inventory.progress()` mengembalikan status dan indikator `interrupted`. |
| `GET /v2/tickets/inventory` | `local_inventory()` → `page()`. Filter kelas, status, lampiran dan referensi eksak. Default 25, maksimum 100. Urutan `start_date DESC NULLS LAST, id DESC`. Respons memuat `total, page, limit, items, filters`. |
| `GET /v2/tickets/inventory/by-ref/{ticket_ref}`, `GET /v2/tickets/inventory/{ticket_id}` | `_detail()` membaca tiket, detail tambahan, hitungan jurnal yang diizinkan, riwayat dan hasil AI terakhir. HTTP 404 bila tidak ditemukan, 409 bila ref ambigu. |
| `GET /v2/tickets/inventory/{ticket_id}/logs/{kind}` | `ticket_log()` → `inventory.logs()`. Lihat bagian 7. |

Parameter memakai type hint, `Query` dan `Literal`. Controller mengembalikan dictionary, list atau baris SQL tanpa model respons eksplisit. Perubahan kolom yang ikut terbaca melalui `t.*` atau `s.*` dapat mengubah respons API. Dependency injection dipakai untuk identitas dan pekerjaan latar. Klien REST dibuat langsung dengan context manager.

## 4. Existing Architecture Diagram

```mermaid
flowchart TD
    UI["Klien API / Swagger"] --> API["FastAPI app.main"]
    API --> AUTH["auth.routes"]
    AUTH -->|check_credentials| REST["ItopApi"]
    AUTH --> JWT["JWT lokal"]
    API --> DEP["Depends current_user"]
    DEP --> ROUTES["fetch_tickets.routes"]
    ROUTES -->|live| SERVICE["service.py"]
    SERVICE --> REST
    ROUTES -->|inventory dan jurnal| READ["inventory.py"]
    ROUTES -->|reserve dan BackgroundTasks| SYNC["sync.py"]
    CLI["CLI sync"] --> SYNC
    SYNC -->|collect| REST
    REST -->|HTTPS REST 1.3| ITOP["iTop DEV"]
    READ -->|SQL via psycopg| PG[("PostgreSQL")]
    SYNC -->|staging dan publish| PG
    ALEMBIC["Alembic"] -->|DDL| PG
```

Jalur inventory dapat membaca data dengan JWT valid tanpa meminta tiket lagi ke iTop. Jalur live menggunakan kredensial layanan yang dikonfigurasi pada backend. Login memverifikasi kredensial pengguna secara terpisah.

## 5. iTop Synchronization Flow

Semua rujukan pendek di bagian ini berada di `backend/app/fetch_tickets/`.

1. **Koneksi.** `itop_rest.py:19–65` memvalidasi HTTPS dan token, lalu mengirim form POST ke `/webservices/rest.php?version=1.3` melalui HTTPX. Form membawa token layanan dan JSON operasi. Timeout default 30 detik, sync memakai 120 detik. `core/check_credentials` dipakai saat login. `core/get` membaca objek melalui OQL. Tidak ditemukan operasi tulis ke iTop.
2. **Permintaan sync.** `routes.py:27–34` memanggil `sync.reserve()` sebelum menyerahkan koneksi dan job ke `BackgroundTasks`. CLI `sync.py:241+` memanggil fungsi yang sama secara langsung. HTTP 202 berarti diterima, keberhasilan perlu dicek terpisah.
3. **Penguncian dan rentang.** `sync.py:200–220` menggunakan koneksi autocommit dan advisory lock PostgreSQL per sesi. Setelah lock diperoleh, job lama yang masih running ditandai gagal. Baris baru dimulai pada tahap attachments. Tanpa sync sukses sebelumnya atau dengan full refresh, `since` bernilai NULL. Selain itu gunakan waktu mulai paling akhir dari sync sukses, konversi ke Asia/Jakarta dan mundurkan lima menit. Query inkremental memakai `last_update >= since`. Perubahan yang tidak memperbarui field tersebut bisa terlewat.
4. **Lampiran.** `collect()` di `sync.py:118–135` selalu membaca metadata seluruh Attachment yang terlihat, memilih `item_class,item_id`, membuang duplikasi pasangan lalu menyalinnya ke tabel sementara `attached`. Tidak ada file yang diunduh. Kelas dan ID dicocokkan bersama.
5. **Pengambilan tiket.** `sync.py:13–52,136–156` membaca enam kelas satu per satu. `ItopApi.get()` menurunkan nama kelas dari OQL, mengirim field dan halaman, memeriksa kode respons serta pola total `Found: N`, lalu memetakan key objek ke ID numerik. Sync meminta 256 objek per halaman.
6. **Pagination dan error baca.** `itop_rest.py:94–149` membaca halaman pertama, lalu maksimal tiga halaman paralel. `_read_page()` melewati retry untuk kebanyakan HTTP 4xx kecuali 429. Pada error yang sesuai, ulangi setelah dua detik, lalu pecah ukuran halaman genap untuk kegagalan tertentu seperti HTTP 5xx, kegagalan request atau format total. `get_all()` menolak perubahan total, ID berulang, jumlah berlebih atau hasil akhir kurang. Validasi ini berlaku pada kumpulan objek, bukan jaminan kelengkapan isi setiap jurnal.
7. **Transformasi.** `journal()` dan `normalize()` di `sync.py:74–115` memeriksa kehadiran field, referensi dan status. ID relasi kosong atau nol menjadi NULL. Sejumlah nilai kosong menjadi NULL. Jurnal harus mempunyai array `entries` bila tersedia. Hanya array itu yang dipertahankan. Field Change dikelompokkan ke JSONB. Psycopg COPY mengisi tabel sementara `incoming` dengan PK `itop_ticket_id`.
8. **Rekonsiliasi.** Progres per kelas dan jumlah baris diperbarui selama pengambilan. Untuk full sync, jumlah dari enam kelas harus cocok dengan total `SELECT Ticket WHERE id > 0`. Pada mode inkremental, `expected` diisi dari jumlah yang terkumpul. Angka tersebut tidak memvalidasi perubahan yang tidak terambil.
9. **Publikasi atomik.** `sync.py:159–193` membandingkan `status` lama dan baru dengan `IS DISTINCT FROM` sebelum upsert. Tiket di-upsert berdasarkan `itop_ticket_id`, detail berdasarkan `ticket_id`. Status awal maupun perubahan ditambahkan ke history. Jurnal tiket yang masuk diganti sepenuhnya. Penanda lampiran dihitung ulang untuk seluruh inventory. Penulisan ini beserta status completed dilakukan dalam satu transaksi. Tiket yang tidak muncul pada full sync tidak dihapus atau ditandai nonaktif.
10. **Kegagalan.** `execute()` di `sync.py:222–238` mencatat jenis kegagalan atau ringkasan terbatas ke log dan `error_summary`. Kegagalan saat publish membatalkan transaksi publikasi. Progres di luar transaksi dapat tetap ada. Jika proses mati atau koneksi putus, `inventory.progress():8–20` mendeteksi job running tanpa lock. Tidak terlihat mekanisme melanjutkan job dari halaman terakhir.

### Field menurut kelas

| Kelas | Field tambahan yang diminta di luar data umum |
|---|---|
| UserRequest, Incident | `priority`, `pending_reason`, `resolution_date`, `resolution_code`, `solution`, `public_log` |
| Problem | `priority`, `resolution_date` |
| RoutineChange | Alasan, requestor, waktu pembuatan, impact, ID pengawas/manajer dan grup, outage, fallback, parent |
| EmergencyChange | Field Change serta tanggal dan komentar persetujuan |
| NormalChange | Field Change dan persetujuan serta tanggal dan komentar penerimaan |

Semua kelas meminta identitas tiket, judul, deskripsi, kedua status, ID organisasi/caller/tim/agen, tanggal mulai/perubahan/akhir/penutupan dan `private_log`. Daftar ini menggambarkan permintaan aplikasi. Kemampuan lengkap tiap kelas pada server tujuan perlu diverifikasi.

## 6. Existing Database Schema and ER Diagram

**Lokal.** PostgreSQL 19.0 mencatat revisi `0010_tickets_only`. Terdapat tujuh tabel reguler di schema public. Definisi utama ada di `backend/migrations/versions/0008_rest_inventory.py:16–74`. Revisi 0009 memensiunkan inventory MCP. Revisi 0010 menghapus objek policy dan audit lama, dengan downgrade yang mengharuskan pemulihan backup. Hindari menyimpulkan tabel lama masih aktif dari file migrasi historis.

| Tabel dan fungsi | Kolom penting | PK, FK dan indeks aktual | Potensi reuse |
|---|---|---|---|
| `tickets` — kondisi terakhir | `itop_ticket_id`, `ticket_ref`, `ticket_class`, `title`, `description`, `status`, `operational_status`, `priority`, `pending_reason`, `itop_org_id`, `itop_caller_id`, `itop_team_id`, `itop_agent_id`, `start_date`, `last_update`, `end_date`, `close_date`, `synced_at`, `has_attachment` | PK `id` (`tickets_pkey`), tanpa FK keluar. UNIQUE `tickets_itop_ticket_id_key`. `tickets_ref(ticket_ref)` nonunik, `tickets_page(start_date DESC NULLS LAST,id DESC)`, `tickets_class_status(ticket_class,status)`, `tickets_status(status)` | Seleksi cakupan, informasi dasar dan pembanding versi sumber. |
| `ticket_details` — detail per tiket | `resolution_date`, `resolution_code`, `solution`, `change_data` JSONB | `ticket_id` PK sekaligus FK, `ticket_details_pkey`. Maksimal satu baris per tiket. | Bukti penyelesaian, alasan dan persetujuan Change. |
| `ticket_logs` — jurnal per jenis | `kind` public/private, `entries` array JSONB | PK gabungan `ticket_logs_pkey(ticket_id,kind)`, FK `ticket_id`. Maksimal dua baris per tiket. Tidak ada indeks pencarian isi jurnal. | Bukti komunikasi dan dokumentasi teknis. |
| `ticket_status_history` — status yang terlihat saat sync | `previous_status`, `new_status`, `source_last_update`, `observed_at` | PK `id` (`ticket_status_history_pkey`), FK `ticket_id`, `ticket_status_timeline(ticket_id,id DESC)` | Urutan pengamatan, dengan keterbatasan waktu kejadian. |
| `ticket_syncs` — satu percobaan sync | `status`, `stage`, `started_at`, `finished_at`, `since`, `ticket_count`, `expected`, `error_summary` | PK `id` (`ticket_syncs_pkey`), tanpa FK. Indeks unik parsial `one_rest_sync` pada konstanta 1 ketika running. | Indikator kesegaran inventory dan contoh pelacakan job. Tidak memetakan anggota per sync. |
| `ticket_ai_results` — keluaran generik per tiket | `model`, `source_last_update`, `result` JSONB, `created_at` | PK `id` (`ticket_ai_results_pkey`), FK `ticket_id`, `ai_ticket_results(ticket_id,id DESC)` | Pola penyimpanan hasil. Belum mewakili policy, bukti atau banyak pelanggaran per audit. |
| `alembic_version` — revisi schema | `version_num` | PK `version_num` dengan indeks `alembic_version_pkc`, tanpa FK | Kontrol kompatibilitas schema. Tidak memuat riwayat audit. |

Keempat FK `ticket_id` mengarah ke `tickets.id` dengan `ON DELETE CASCADE`. Organisasi, pelapor, agen dan tim hanya berupa ID eksternal. Tidak ada master lokal, riwayat assignment, arsip versi deskripsi, baris lampiran permanen atau relasi sync per tiket. Tabel sementara untuk pengumpulan data tidak termasuk ERD.

```mermaid
erDiagram
    tickets ||--o| ticket_details : detail
    tickets ||--o{ ticket_logs : jurnal
    tickets ||--o{ ticket_status_history : pengamatan
    tickets ||--o{ ticket_ai_results : analisis
    tickets {
        bigint id PK
        bigint itop_ticket_id UK
        text ticket_ref
        text ticket_class
        text status
        timestamp last_update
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
        text previous_status
        text new_status
        timestamptz observed_at
    }
    ticket_ai_results {
        bigint id PK
        bigint ticket_id FK
        jsonb result
    }
    ticket_syncs {
        bigint id PK
        text status
        timestamp since
    }
    alembic_version {
        varchar version_num PK
    }
```

## 7. Ticket and Journal Data Availability

### 7.1 Penelusuran endpoint contoh

`GET /v2/tickets/inventory/30144/logs/public?page=1&limit=20`

Ketiga identifier di bawah hanya contoh. Tidak dilakukan lookup untuk membuktikan apakah ketiganya merujuk ke tiket yang sama.

| Contoh | Arti | Cara menggunakan |
|---|---|---|
| `30144` | `tickets.id`, PK inventory lokal | Parameter `ticket_id` pada route jurnal dan FK `ticket_logs.ticket_id`. |
| `36678` | `tickets.itop_ticket_id`, ID sumber | Kunci pencocokan saat sync. Tidak ada route inventory khusus ID sumber. |
| `R-036724` | `tickets.ticket_ref`, nomor yang dilihat pengguna | `GET /v2/tickets/inventory/by-ref/R-036724` lalu gunakan `id` dari respons untuk jurnal. |

1. `backend/app/fetch_tickets/routes.py:14,82–95` memeriksa autentikasi. `ticket_log()` menerima integer ID, `Literal["public","private"]`, halaman 1–10.000.000 dan limit 1–100. Default 1 dan 20.
2. **Jurnal privat didukung oleh kode.** Path yang sama menerima `/logs/private`. Fungsi `inventory.private_access():51–52` memeriksa username terhadap daftar konfigurasi. Tanpa JWT yang valid, HTTP 401. Tanpa izin privat, HTTP 403 sebelum membaca jurnal. Parameter yang tidak valid menghasilkan 422.
3. `inventory.logs():100–108` memilih baris berdasarkan ID lokal dan jenis. PostgreSQL menghitung panjang array dengan `jsonb_array_length` dan mengambil indeks memakai `generate_series`. Contoh di atas membaca posisi 0 sampai maksimal 19, tanpa query live ke iTop.
4. Respons berisi `total` dan `items`. Baris jurnal yang absen menghasilkan HTTP 404, termasuk jika tiket tidak ada. Jurnal kosong atau halaman melewati akhir menghasilkan HTTP 200 dengan daftar kosong jika baris ada. Ambil halaman berikut sampai jumlah entri mencapai total. Respons detail hanya menyediakan jumlah per jenis yang boleh dilihat.
5. **Batas akses.** Pemeriksaan izin privat berada di route dan pada ringkasan detail. Fungsi SQL `logs()` sendiri tidak menerima identitas pengguna. Pemanggil internal seperti worker audit harus menegakkan otorisasi secara eksplisit.

### 7.2 Ketersediaan untuk evaluasi

Penilaian berlaku untuk kemampuan menyimpulkan kepatuhan dari data yang dikumpulkan sekarang. AVAILABLE berarti bukti yang dibutuhkan tersedia untuk lingkup yang disebut. PARTIALLY AVAILABLE berarti hanya sebagian kelas, aspek, atau bukti yang tersedia. NOT AVAILABLE berarti bukti yang diperlukan belum disimpan. UNKNOWN berarti belum bisa dipastikan dari pemeriksaan ini. Status ini tidak menyatakan suatu tiket lulus atau gagal.

| Kemampuan | Status | Bukti dan batas keputusan |
|---|---|---|
| Justifikasi pending | PARTIALLY AVAILABLE | UserRequest dan Incident memiliki field khusus. 13 dari 13 tiket pending lokal memiliki teks alasan. Isi, pihak yang ditunggu, kebutuhan dan jadwal follow-up perlu dibuktikan dari konteks. Tidak semua kelas meminta field ini. |
| Kelengkapan next action | PARTIALLY AVAILABLE | Deskripsi, jurnal dan alasan pending dapat menyebut tindakan, penanggung jawab dan deadline. Belum ada field terpisah untuk ketiganya. |
| Dokumentasi investigasi | PARTIALLY AVAILABLE | Teks tiket dan jurnal bisa memuat diagnosis dan temuan. Bukti di file lampiran tidak tersedia. |
| Dokumentasi action dan result | PARTIALLY AVAILABLE | Pesan, solusi dan data Change dapat memuat tindakan serta hasil. Tidak ada kaitan eksplisit antara tindakan dan hasilnya. |
| Kelengkapan handover | PARTIALLY AVAILABLE | Catatan dan ID agen/tim saat ini bisa membantu menilai isi serah terima. Kejadian handover, pihak sebelumnya dan waktu perpindahan tidak terekam sebagai event. |
| Dokumentasi resolusi | PARTIALLY AVAILABLE | UserRequest dan Incident meminta tanggal, kode dan solusi. Problem hanya meminta tanggal resolusi. Change memiliki field berbeda. Lokal menemukan 34 UserRequest resolved/closed dengan solusi NULL atau kosong setelah trim sederhana. Ini kandidat pemeriksaan, belum membuktikan pelanggaran. |
| Inaktivitas sejak update terakhir | AVAILABLE | Semua 31.592 tiket memiliki `last_update`. Dapat dihitung relatif terhadap waktu evaluasi setelah zona waktu sumber dipastikan. Tidak otomatis sama dengan durasi tanpa respons engineer atau tanpa aktivitas bermakna. |
| Waktu respons publik pertama oleh engineer | PARTIALLY AVAILABLE | Ada tanggal, penulis dan isi jurnal publik untuk dua kelas. Dua tiket tidak memiliki `start_date`. Tidak ada pemetaan peran historis penulis, kalender SLA atau bukti bahwa semua pesan awal ikut diambil. Pesan pertama belum tentu respons engineer. |
| Perubahan status historis | PARTIALLY AVAILABLE | Tabel dapat merekam perbedaan status antar-sync. Semua baris lokal masih pengamatan awal. Urutan lengkap dan waktu transisi aktual sebelum atau di antara sync tidak tersedia. |
| Isi lampiran dan histori assignment lengkap | NOT AVAILABLE | Hanya penanda keberadaan lampiran serta ID agen/tim terkini. |
| Kelengkapan jurnal terhadap iTop DEV dan izin efektif akun sumber | UNKNOWN | Tidak diverifikasi live. Total tiket dan jumlah elemen lokal tidak membuktikan semua jurnal terlihat oleh akun layanan. |

### 7.3 Profil data dan kualitas bukti

**Lokal, pemeriksaan agregat.** Data di bawah menunjukkan cakupan penyimpanan, bukan jumlah tiket di iTop DEV saat ini.

| Kelas | Tiket | Baris detail | Deskripsi terisi menurut trim sederhana | Tanggal resolusi terisi |
|---|---:|---:|---:|---:|
| UserRequest | 28.604 | 28.604 | 28.604 | 28.549 |
| Incident | 118 | 118 | 118 | 117 |
| Problem | 1 | 1 | 1 | 1 |
| NormalChange | 1.911 | 1.911 | 1.911 | 0 |
| EmergencyChange | 65 | 65 | 65 | 0 |
| RoutineChange | 893 | 893 | 893 | 0 |

| Jenis jurnal | Baris | Entri | Baris >20 entri | Terpanjang | `message` kosong dengan HTML terisi |
|---|---:|---:|---:|---:|---:|
| Publik | 28.722 | 46.236 | 30 | 402 | 10 |
| Privat | 31.592 | 47.890 | 21 | 54 | 1.233 |

- **Representasi teks.** Seluruh entri yang diperiksa mempunyai key `date`, `message`, `message_html`, `user_id` dan `user_login`. Tidak ditemukan key ID entri. Ada 1.243 kasus dengan teks kosong menurut pemeriksaan NULL/trim dan HTML terisi. HTML terisi bisa hanya berisi markup. Ada pula pola mirip tag dalam `message`. Jangan menganggap field tersebut selalu teks bersih atau mengeksekusi markup sebagai konten tepercaya.
- **Identitas bukti.** Ada 380 kelompok dengan kombinasi tiket, jenis, waktu dan penulis yang sama berulang. Kombinasi tersebut tidak unik. Indeks array dapat berubah ketika sync mengganti jurnal. `journal()` hanya menyimpan `entries`, sehingga metadata lain dari pembungkus jurnal tidak tersedia. Apakah iTop menyediakan ID stabil melalui cara lain masih UNKNOWN.
- **Urutan dan kelengkapan.** API lokal mengikuti urutan array. Dalam data lokal, perbandingan tanggal berurutan tidak menemukan langkah mundur dan menemukan beberapa waktu identik. SQL tidak melakukan pengurutan berdasarkan waktu. Sync meminta jurnal sebagai field tiket tanpa pagination tersendiri untuk entri. Membaca beberapa halaman lokal saat sync berlangsung bisa mencampur versi jurnal.
- **Waktu.** Semua string tanggal jurnal yang dicek berpola `YYYY-MM-DD HH:MM:SS` tanpa offset. Waktu sumber seperti `start_date`, `last_update`, `resolution_date`, `source_last_update` dan batas `since` bertipe timestamp tanpa zona. `synced_at`, `observed_at`, waktu job dan `created_at` AI bertipe timestamptz. Sesi PostgreSQL lokal memakai Asia/Bangkok. Perhitungan batas sync memakai Asia/Jakarta. Keduanya UTC+7 saat pemeriksaan, tetapi zona waktu sumber belum dikonfirmasi. `source_last_update` tidak membuktikan jam perubahan status.
- **Preservasi.** Tiket, detail dan jurnal menyimpan kondisi terakhir. `status` yang berubah menghasilkan baris baru, perubahan `operational_status` saja tidak. Contoh hipotetis pending → assigned → resolved di antara dua sync dapat tersimpan sebagai pending → resolved. Jika kembali ke status awal, tidak ada perubahan teramati.
- **Lampiran.** 6.495 tiket lokal memiliki penanda true. False berarti sync tidak menemukan pasangan lampiran yang terlihat. Kelengkapan akses sumber perlu dipastikan sebelum menganggapnya bukti ketiadaan.
- **Organisasi.** Tidak ada filter organisasi pada query daftar, detail maupun jurnal. Ketujuh tabel lokal memiliki RLS nonaktif. Hak akses berbasis organisasi pada gateway atau server iTop belum diverifikasi. Pembatasan privat pada API tidak otomatis melindungi hasil AI yang menyalin bukti privat.

## 8. Reusable Components

| Komponen aktif | Yang dapat digunakan ulang | Batas |
|---|---|---|
| `auth/deps.py` dan `auth/routes.py` | Identitas pengguna, validasi token dan pola error | Belum mengatur wewenang auditor, admin policy, organisasi atau identitas job terjadwal. |
| `fetch_tickets/itop_rest.py` | Pembacaan sumber, retry dan validasi halaman | Tidak perlu dipanggil ulang untuk tiap evaluasi yang bukti lokalnya cukup. |
| `sync.py` | Pemetaan kelas, normalisasi, staging, transaksi dan lock | Hindari mengikat durasi sinkronisasi pada waktu inferensi model. |
| `inventory.py` | Filter, pemisahan ringkasan/detail, SQL berparameter dan kontrol jurnal | `page()` hanya satu halaman. `_detail()` melakukan beberapa query dan tidak mengembalikan isi pesan. |
| `db.py` dan Alembic | Akses PostgreSQL, JSONB serta pola evolusi schema | Belum ada persistence untuk fakta, versi policy, temuan dan bukti. |
| `ticket_syncs`, `progress()` | Contoh lifecycle job, status dan indikasi interupsi | Job sync tidak memiliki cakupan audit, versi policy atau rincian hasil per tiket. |
| `tests/test_rest_inventory.py` | Simulasi iTop, kontrol izin, dan pengujian PostgreSQL terisolasi | Keberhasilan simulasi tidak menjamin kesetaraan data live. |

## 9. Gap Analysis

| Kebutuhan | Kesiapan saat ini |
|---|---|
| Policy dinamis dari upload Markdown, bahasa alami, dan manual rule builder | Belum ada endpoint, representasi aturan bersama, penyimpanan sumber, validasi, status publikasi atau versioning policy aktif. |
| Ekstraksi fakta terstruktur dan penggunaan ulang hasil | Dokumen sumber dan field operasional tersedia sebagian. Belum ada hasil ekstraksi yang mengikat fakta ke bukti, versi input, versi ekstraktor dan batas hak akses. |
| Evaluasi deterministik dan semantik | Ada validasi teknis data sync. Belum ada evaluasi aturan bisnis, penanganan ketidakcukupan bukti, atau kontrak keluaran model. |
| Manual dan scheduled audit | Yang tersedia saat ini adalah manual sync dan CLI sync. Belum ada run audit, jadwal, pelacakan cakupan per run, retry audit atau kontrol biaya. Otomasi sync masih ditunda sesuai konteks proyek. |
| Banyak pelanggaran dan severity | Tidak ada identitas temuan per aturan, severity Critical/High/Medium/Low, atau dasar klasifikasi. Satu objek `analysis` pada detail tidak cukup untuk kontrak tersebut. |
| Riwayat audit, evidence dan dashboard | Belum ada snapshot audit, hubungan run–tiket–aturan–bukti, riwayat keputusan atau endpoint agregasi compliance. |
| OpenAI-compatible dan Bedrock | Belum ada adapter, kebijakan pemilihan provider, pengukuran penggunaan token/biaya, atau pembatasan data yang boleh dikirim. |

## 10. Recommended Integration Points

Rekomendasi berikut menunjukkan lokasi integrasi, tanpa menetapkan desain tabel, kontrak final, urutan implementasi atau vendor tambahan.

| Area | Titik integrasi dan alasan |
|---|---|
| Pengambilan data | Gunakan PostgreSQL lokal dan definisi filter `inventory.page()` sebagai dasar cakupan. Bedakan seluruh hasil filter dari satu halaman UI. Pertahankan ID lokal untuk relasi dan bawa ID sumber serta ref untuk penelusuran. |
| Ekstraksi fakta | Baca snapshot field, detail dan jurnal yang diizinkan setelah publikasi sukses. Pertahankan sumber, konteks waktu dan representasi teks. Gunakan pembacaan batch agar jumlah query tidak tumbuh beberapa kali per tiket. |
| Persistence dan penggunaan ulang | Ikuti pola Psycopg dan Alembic. Bedakan identitas isi sumber, versi ekstraksi, serta versi evaluasi policy. Perubahan policy bisa memerlukan evaluasi baru atas fakta yang masih valid tanpa mengulang inferensi ekstraksi. |
| Policy | Router FastAPI dan service terpisah sesuai pola `app/auth` dan `app/fetch_tickets`. Tiga metode input perlu menghasilkan definisi aturan yang dapat ditinjau dan dihubungkan kembali ke sumber policy. |
| Rule evaluation | Pakai Python/SQL untuk pemeriksaan terukur. Gunakan LLM untuk makna yang tidak bisa dinilai dari field saja. Bedakan tidak berlaku, bukti kurang dan pelanggaran. Evaluasi berbasis waktu dapat kedaluwarsa walau tiket tidak berubah. |
| Provider AI | Tempatkan kontrak provider di batas pemanggilan model. Pisahkan transport OpenAI-compatible untuk development/demo dan Bedrock untuk produksi dari evaluasi domain. Hasil terstruktur, bukti, batas data, error, biaya dan versi model perlu dapat dibandingkan. |
| Eksekusi dan penjadwalan | Gunakan service eksekusi yang sama untuk trigger manual dan otomatis. Pola HTTP 202 dan polling sync dapat digunakan ulang. Ketahanan antrean, pemulihan setelah restart dan identitas pemicu perlu diputuskan sebelum memakai model background yang sama. |
| Hasil dan dashboard | Pisahkan hasil evaluasi akhir dari output mentah model. Simpan konteks run, waktu, aturan dan bukti yang dapat ditelusuri. Satu tiket dapat memiliki banyak temuan. Agregasi perlu membedakan jumlah tiket unik dan jumlah pelanggaran. |


## 11. Potential Risks

Prioritas berikut adalah penilaian arsitektur. Ini terpisah dari severity pelanggaran tiket yang belum ditetapkan.

| Prioritas | Risiko | Konsekuensi |
|---|---|---|
| Tinggi | Isolasi organisasi dan jurnal privat | Identitas token tidak menentukan organisasi di query. Worker, cache, hasil AI dan dashboard dapat memperluas akses jika bukti privat diteruskan tanpa pemeriksaan. |
| Tinggi | Bukti berubah setelah audit | Jurnal diganti, deskripsi ditimpa dan FK memakai cascade. Mengandalkan posisi entri atau membaca ulang versi terkini dapat menghasilkan bukti yang berbeda. |
| Tinggi | Salah menilai SLA atau kepatuhan | Tidak ada riwayat transisi penuh, peran penulis historis, atau jaminan kelengkapan jurnal. Ketiadaan bukti di halaman pertama dapat menghasilkan temuan keliru. |
| Tinggi | Kerahasiaan data pada LLM | Deskripsi, pesan dan HTML merupakan input yang tidak tepercaya dan dapat berisi informasi sensitif atau instruksi yang mencoba memengaruhi model. Tentukan izin pengiriman, minimisasi, pemisahan instruksi dan validasi keluaran sebelum penggunaan provider. |
| Tinggi | Hasil lama dianggap mutakhir | Detail mengambil hasil AI ber-ID tertinggi tanpa memeriksa kesesuaian versi. Perubahan lampiran saja dapat memperbarui flag tanpa mengubah `synced_at`. Perubahan aturan atau berlalunya deadline juga dapat membatalkan hasil. |
| Menengah | Snapshot tidak konsisten | `page()` memakai repeatable read untuk satu request. `_detail()` dan halaman berikutnya tidak berbagi snapshot global. Hasil audit lintas tiket dapat mencampur beberapa sync. |
| Menengah | Cakupan sumber berubah | Kelas baru berisiko menyebabkan mismatch jumlah sync penuh. Tiket yang hilang dari sumber tetap dapat terlihat lokal. Pergeseran hak token bisa mengubah visibilitas. |
| Menengah | Beban dan kontinuitas | Setiap sync membaca ulang metadata lampiran. Pekerjaan dalam proses dapat terputus saat restart. Pemanggilan model per tiket dan per aturan dapat memperbesar biaya. |
| Menengah | Reproduksibilitas | Working tree berisi file untracked dan dependensi tidak dikunci. Revisi 0010 tidak dapat mengembalikan data lama melalui downgrade biasa. |

## 12. Existing Testing Commands

**Referensi saja. Tidak ada perintah pengujian yang dijalankan dalam assessment ini.** Jalankan dari folder `backend` pada PowerShell. Ada 22 metode tes berdasarkan inspeksi statis.

Tes terpilih tanpa kebutuhan membuat database sementara untuk suite tersebut

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_auth_and_tickets_v2.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -p test_envfile.py
```

Suite terintegrasi melalui salah satu pembungkus berikut, hanya dalam konteks yang mengizinkan pembuatan database, migrasi dan pembersihan database uji

```powershell
.\.venv\Scripts\python.exe scripts/test_env.py
.\scripts\test_env.ps1
```

- `backend/scripts/test_env.py:34–47,83–143` membuat database sementara `audit_t_*`, menjalankan Alembic dan unittest, lalu membersihkan database sementara secara default. Script PowerShell memanggil script Python. Role koneksi lokal saat assessment memiliki `rolcreatedb=false`.
- `backend/tests/test_rest_inventory.py:14–45,100+` memeriksa paging, respons tidak lengkap, duplikasi, full/incremental sync, log, flag lampiran, detail by-ref, konflik, kegagalan dan recovery. Tes sync dilewati jika nama database tidak berawalan `audit_t_`. Menjalankan discovery biasa tidak menjamin tes integrasi tersebut berjalan.
- `backend/tests/test_auth_and_tickets_v2.py:27–213` mencakup token, login, rate limit, proteksi, parameter dan registrasi route. `backend/tests/test_envfile.py:12–35` memeriksa parser dan prioritas environment.
- Belum ada tes auditor. Perlu verifikasi runtime terpisah terhadap iTop DEV untuk kelengkapan data, pemetaan waktu, pembatasan akses sumber dan kontrak aktual jurnal.

## 13. Questions or Clarifications Required

Pertanyaan berikut menentukan validitas hasil audit. Tidak ada keputusan yang diasumsikan sudah disetujui.

1. **Cakupan dan izin.** Siapa yang boleh menjalankan audit lintas organisasi, membaca bukti privat, melihat ringkasan hasil dan memicu sync? Identitas apa yang digunakan untuk jadwal otomatis?
2. **Standar bukti.** Apakah bukti boleh berasal dari jurnal privat, lampiran atau hanya field tertentu? Jika data tidak dapat diakses, apakah hasil perlu review dan bagaimana dampaknya pada denominator compliance?
3. **Sumber dan waktu.** Apakah iTop menyediakan ID entri stabil, histori perubahan lengkap, informasi peran penulis, dan timezone yang terjamin? Bagaimana jam kerja, hari libur, automated reply dan titik awal SLA didefinisikan?
4. **Aturan dan severity.** Siapa yang menyetujui aturan dari tiga metode input? Bagaimana menentukan aturan yang berlaku, menangani konflik versi serta menetapkan Critical, High, Medium dan Low?
5. **Kesegaran dan histori.** Seberapa lama snapshot boleh digunakan, bagaimana jika sync gagal, dan berapa lama bukti perlu dipertahankan bila tiket sumber diedit atau dihapus?
6. **Penggunaan AI.** Data apa yang diizinkan keluar ke provider demo dan produksi? Berapa anggaran biaya, batas latensi, kebijakan retensi, dan kapan diperlukan pemeriksaan manusia?

## 14. Summary for Task 02

**Konteks siap diteruskan.** Backend FastAPI menggunakan JWT, REST iTop, Psycopg dan Alembic. Inventory lokal enam kelas merupakan titik baca utama. Nomor tiket digunakan untuk pencarian dan ID lokal untuk hubungan antartabel serta endpoint jurnal. Sync manual dan CLI tersedia. Penjadwalan dan audit belum aktif.

**Kemampuan yang dapat diandalkan saat ini.** Pemilihan tiket berdasarkan kondisi terkini, pembacaan detail, waktu pembaruan, jurnal berizin dan indikator lampiran. Pendekatan ini mendukung pemeriksaan dokumentasi awal selama keterbatasan bukti dilaporkan.

**Batas yang harus dibawa ke diskusi berikutnya.** Jangan menyamakan nomor tiket dengan ID, status pertama dengan histori lengkap, halaman jurnal dengan seluruh percakapan, AI terbaru dengan hasil audit valid, atau sebuah field kosong dengan pelanggaran otomatis. Perlu keputusan tentang akses, bukti, versi input dan aturan waktu sebelum hasil dipakai sebagai ukuran kepatuhan.

Dokumen berakhir pada Task 01. Tidak ada implementasi, desain rinci Task 02, Journal Classification atau Fact Registry.

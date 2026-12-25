# Panduan database tiket iTop

Dokumen ini menjelaskan backend di branch `remake-backend`, PostgreSQL lokal `audit`, schema `public`, revisi Alembic `0010_tickets_only`. Angka di bawah berasal dari pemeriksaan lokal tanggal **22 Desember 2026**. Angka dapat berubah setelah sync. Contoh tiket dan pesan di bagian latihan bersifat fiktif.

## Mulai dari pertanyaan yang ingin dijawab

| Pertanyaan | Lihat tabel | Arti satu baris | Baris saat diperiksa |
|---|---|---|---:|
| Tiket ini sekarang seperti apa? | `tickets` | Satu tiket pada kondisi terakhir yang tersimpan | 31.592 |
| Bagaimana penyelesaiannya atau apa detail Change-nya? | `ticket_details` | Detail tambahan satu tiket | 31.592 |
| Apa yang ditulis di jurnal tiket? | `ticket_logs` | Satu kumpulan entri publik atau privat untuk satu tiket | 60.314 |
| Status apa yang pernah terlihat saat sync? | `ticket_status_history` | Satu pengamatan awal atau satu perbedaan status | 31.592 |
| Apakah proses penarikan data berhasil? | `ticket_syncs` | Satu percobaan sinkronisasi | 4 |
| Apakah ada hasil analisis AI tersimpan? | `ticket_ai_results` | Satu hasil analisis untuk satu tiket | 0 |
| Struktur database sudah sampai versi berapa? | `alembic_version` | Revisi migrasi aktif | 1 |

**Batas penting.** Kalau pertanyaannya “siapa mengubah priority dari 3 menjadi 2, kapan, dan apa nilai lamanya?”, tujuh tabel ini belum menyediakan catatan perubahan selengkap itu. Jurnal berisi tulisan. Riwayat status hanya membandingkan kolom `status` antarhasil sync.

## ERD dan cara membaca relasi

```mermaid
erDiagram
    tickets ||--o| ticket_details : "punya detail"
    tickets ||--o{ ticket_logs : "punya jurnal"
    tickets ||--o{ ticket_status_history : "punya riwayat"
    tickets ||--o{ ticket_ai_results : "punya hasil analisis"

    tickets {
        bigint id PK
        bigint itop_ticket_id UK
        text ticket_ref
        text ticket_class
        text status
        text operational_status
        boolean has_attachment
    }
    ticket_details {
        bigint ticket_id PK,FK
        timestamp resolution_date
        text resolution_code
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
        timestamp source_last_update
        timestamptz observed_at
    }
    ticket_ai_results {
        bigint id PK
        bigint ticket_id FK
        text model
        jsonb result
        timestamp source_last_update
        timestamptz created_at
    }
    ticket_syncs {
        bigint id PK
        text status
        timestamp since
        integer ticket_count
        text stage
    }
    alembic_version {
        varchar version_num PK
    }
```

Diagram menampilkan kolom utama. **PK** adalah kunci unik satu baris. **FK** adalah kolom yang merujuk ke baris di tabel lain. **UK** menandai nilai yang tidak boleh duplikat. Keempat tabel anak memakai `ticket_id` yang mengarah ke `tickets.id`.

- Satu tiket bisa punya nol atau satu baris detail, nol sampai dua baris jurnal, serta banyak baris riwayat dan hasil AI. Batas dua jurnal berasal dari pasangan unik `(ticket_id, kind)` dan dua nilai `kind` yang diizinkan.
- Jika baris induk dihapus dari PostgreSQL, `ON DELETE CASCADE` ikut menghapus empat jenis data anaknya. Kode sync saat ini tidak menghapus tiket lokal yang absen dari hasil full refresh.
- `ticket_syncs` dan `alembic_version` berdiri sendiri. Tidak ada FK yang bisa dipakai untuk mencari daftar persis tiket yang diproses oleh satu sync.

## 1. tickets

Anggap tabel ini sebagai daftar utama. Satu tiket yang masuk kembali saat sync akan memperbarui baris lama berdasarkan `itop_ticket_id`. Istilah untuk operasi tambah atau perbarui ini adalah *upsert*.

| Kolom | Contoh fiktif | Dipakai untuk |
|---|---|---|
| `id` | `42` | ID lokal untuk relasi tabel dan endpoint inventory |
| `itop_ticket_id` | `8901` | ID internal iTop yang unik untuk mencocokkan tiket saat sync |
| `ticket_ref` | `R-008901` | Nomor yang dibaca pengguna dan dipakai untuk pencarian dengan `ref` |
| `ticket_class` | `UserRequest` | Menentukan kelas tiket dan field yang diminta dari iTop |
| `status`, `operational_status` | `assigned`, `ongoing` | Status spesifik dan status operasional yang diterima terpisah dari iTop |
| `has_attachment` | `true` | Ada setidaknya satu lampiran yang ditemukan untuk pasangan kelas dan ID iTop |

Tabel ini juga menyimpan `title`, `description`, `priority`, `pending_reason`, ID organisasi, pelapor, tim, agen, serta tanggal tiket. `last_update` datang dari iTop. `synced_at` adalah waktu backend menulis data utama tiket ke database lokal. Pembaruan penanda lampiran saja tidak mengubah `synced_at`.

Kelas yang diproses adalah UserRequest, Incident, Problem, NormalChange, EmergencyChange, dan RoutineChange. Ambil pilihan status per kelas dari `filters` pada respons inventory. Nilai tersebut mengikuti data lokal yang tersedia.

## 2. ticket_details

Nama tabelnya `ticket_details`. Kolom `ticket_id` sekaligus PK dan FK sehingga dua baris detail tidak bisa merujuk tiket yang sama. Saat sync sukses, backend menulis satu baris detail untuk tiap tiket yang masuk. Semua tiket lokal saat pemeriksaan punya pasangan detail.

- `resolution_date` menyimpan tanggal penyelesaian, `resolution_code` menyimpan kode penyelesaian, dan `solution` menyimpan solusi.
- `change_data` menyimpan JSON khusus kelas Change. Contohnya alasan perubahan, dampak, rencana pemulihan, dan data persetujuan jika tersedia untuk kelas itu.
- Kolom boleh kosong. Tiket yang belum terselesaikan bisa sudah punya baris detail dengan `solution = NULL`. Untuk membaca deskripsi awal, lihat `tickets.description`.

Endpoint daftar mengambil kolom ringkas dari `tickets`. Saat membuka detail, backend menggabungkan keduanya dengan `LEFT JOIN`, sehingga tiket tetap bisa ditampilkan jika pasangan detail belum ada.

## 3. ticket_logs

Di sini, log berarti **jurnal percakapan atau catatan pada tiket**. Backend mengambil `public_log` untuk UserRequest dan Incident serta `private_log` untuk semua kelas yang didukung. Akses jurnal privat lewat API dibatasi oleh daftar username `TICKET_PRIVATE_LOG_USERS`.

Contoh satu tiket dengan dua pesan publik dan satu catatan internal bisa tersimpan dalam dua baris seperti berikut. Contoh JSON disingkat.

| ticket_id | kind | entries |
|---:|---|---|
| 42 | public | `[{"message":"VPN gagal tersambung."},{"message":"Silakan coba lagi."}]` |
| 42 | private | `[{"message":"Tim jaringan sudah memeriksa konfigurasi."}]` |

`entries` adalah array JSONB, yaitu daftar objek JSON yang disimpan PostgreSQL dalam satu kolom. Entri yang diperiksa memiliki field seperti `date`, `user_id`, `user_login`, `message`, dan `message_html`.

| Jenis | Baris jurnal | Baris dengan array kosong | Total entri di dalam array |
|---|---:|---:|---:|
| Publik | 28.722 | 8.884 | 46.236 |
| Privat | 31.592 | 4.903 | 47.890 |
| Total | 60.314 | 13.787 | 94.126 |

Saat sebuah tiket diproses ulang, backend mengganti jurnal lokal tiket itu dengan isi yang diterima saat ini. Jurnal yang nilainya `NULL` tidak dibuatkan baris. Array kosong `[]` tetap disimpan. Untuk pengguna yang berizin, jurnal yang tidak tersedia menghasilkan HTTP 404, sedangkan jurnal kosong menghasilkan HTTP 200 dengan `total = 0`. Pengguna tanpa akses privat menerima HTTP 403 saat meminta jurnal privat.

Perubahan judul, tim, atau prioritas tidak otomatis membuat entri di sini. Jangan menyimpulkan urutan semua perubahan field dari pesan yang kebetulan tertulis di jurnal.

## 4. ticket_status_history

Saat menulis hasil sync, backend membandingkan `tickets.status` yang lama dengan `status` yang baru. Data berikut menggambarkan satu tiket fiktif.

| Waktu sync | Yang terlihat | Dampak ke riwayat |
|---|---|---|
| 09.00 | Pertama kali ditemukan dalam status pending | Tambah `NULL → pending` |
| 09.15 | Ada pesan baru, status tetap pending | Tidak ada baris tambahan |
| 09.30 | Sudah resolved | Tambah `pending → resolved` |
| 10.00 | Sudah closed | Tambah `resolved → closed` |

`NULL` berarti backend belum punya pembanding. Tiket yang pertama diambil saat sudah closed langsung tercatat `NULL → closed`. **Dari 31.592 baris saat pemeriksaan, semuanya pengamatan pertama. Belum ada baris dengan status sebelumnya terisi.**

`observed_at` menunjukkan kapan backend lokal mencatat perbedaan. `source_last_update` berasal dari waktu pembaruan tiket di iTop. Keduanya tidak membuktikan jam tepat perpindahan status. Kalau status berubah dari pending ke assigned lalu resolved di antara dua sync, backend bisa hanya melihat `pending → resolved`. Perubahan `operational_status` saja juga tidak menambah riwayat.

## 5. ticket_syncs

Tabel ini menjawab “terakhir kali backend menarik data, hasilnya bagaimana?” Setiap permintaan sync yang diterima mendapat satu `id`. Satu proses bisa memeriksa ribuan tiket. `ticket_syncs.status` menjelaskan prosesnya, sedangkan `tickets.status` menjelaskan keadaan tiket.

| ID lokal | Mode | Status proses | Tahap terakhir | ticket_count |
|---:|---|---|---|---:|
| 1 | Penuh | failed | UserRequest | 27.500 |
| 2 | Penuh | failed | UserRequest | 24.576 |
| 3 | Penuh | completed | done | 31.592 |
| 4 | Inkremental | completed | done | 0 |

Proses 1 dan 2 sempat mengumpulkan sebagian data sebelum gagal. `ticket_count` menunjukkan jumlah tiket yang sudah dikumpulkan, sehingga angka tersebut tidak membuktikan tiket berhasil disimpan. Proses 3 berhasil memublikasikan hasil penuh. Proses 4 tidak menemukan tiket yang cocok dalam rentang pembaruannya. Inventory tetap berisi 31.592 tiket.

### Cara backend memilih data

1. `POST /v2/tickets/sync` memanggil `reserve()`. Backend mengunci proses agar hanya satu sync berjalan. Permintaan yang diterima mendapat HTTP 202 dan identitas proses. Jika sedang sibuk, API mengembalikan 409.
2. Jika belum pernah sukses atau `full_refresh=true`, kolom `since` kosong dan backend mengambil semua tiket dari enam kelas. Untuk sync berikutnya, `since` dihitung dari waktu **mulai** sync sukses terakhir dalam waktu Jakarta, dikurangi lima menit. Contohnya jika sync sukses terakhir dimulai pukul 10.00, query berikutnya memakai `last_update >= 09.55` pada tanggal itu. Tiket yang sama bisa masuk lagi.
3. `collect()` memeriksa ulang seluruh pasangan kelas dan ID pemilik lampiran pada setiap sync. Backend hanya menyimpan boolean pada tiket. Pengumpulan tiket berjalan per kelas dalam halaman berukuran 256. Hasil ditampung di tabel sementara. Pada sync penuh, jumlah yang terkumpul dibandingkan dengan total Ticket dari iTop.
4. `publish()` memperbarui tiket, detail, jurnal, riwayat, penanda lampiran, dan status sukses dalam satu transaksi. Jika penulisan gagal, transaksi dibatalkan. `execute()` mencatat kegagalan dan ringkasan kesalahan.
5. Pantau `GET /v2/tickets/sync/latest` atau `GET /v2/tickets/sync/{sync_id}`. Periksa `started_at`, `finished_at`, `stage`, `ticket_count`, `expected`, dan `error_summary`. Pada mode inkremental, `expected` diisi dengan jumlah yang terkumpul. API menghitung `interrupted` jika status masih running tetapi kunci proses sudah hilang.

## 6. ticket_ai_results

Tabel ini disiapkan untuk menyimpan hasil analisis per tiket agar hasil yang sudah ada dapat dibaca lagi. Satu tiket bisa punya beberapa analisis. Setiap baris memuat `ticket_id`, `model`, `source_last_update`, `created_at`, dan `result` dalam JSONB.

**Implementasi sekarang.** Tabel masih kosong. Alur sync tidak menjalankan model AI. Fungsi `detail()` hanya mencari hasil dengan `id` terbesar untuk tiket tersebut dan mengembalikannya sebagai `analysis`. Jika belum ada, nilainya `null`. Membuka daftar atau detail tiket tidak memicu biaya inferensi AI dari alur ini.

**Untuk pengembangan berikutnya.** Sebelum memakai ulang hasil, periksa apakah data input masih sama. Kode sekarang belum membandingkan `source_last_update` hasil analisis dengan `tickets.last_update`. Jika aturan atau model bisa berganti, simpan versi aturan dan identitas model yang dipakai agar hasil lama bisa dibedakan dari hasil yang masih berlaku. Ini rekomendasi, belum diimplementasikan.

## 7. alembic_version

Alembic adalah alat untuk menerapkan perubahan struktur database secara berurutan. Misalnya, saat pengembang menambahkan kolom, skrip migrasi menjelaskan perubahan yang harus dijalankan. Alembic membaca `version_num` untuk menentukan posisi database saat ini dalam urutan migrasi.

Di database ini nilainya `0010_tickets_only`. Tabel ini menyimpan penanda versi aktif. Riwayat dan cara mengubah struktur ada di file migrasi. Membaca tiket atau menjalankan sync tidak mengubah versi ini. Jangan mengedit nilainya secara manual untuk melewati migrasi.

Dari folder `backend`, gunakan perintah berikut untuk membandingkan versi database dengan revisi terakhir yang tersedia di kode.

```powershell
.\.venv\Scripts\python.exe -m alembic current
.\.venv\Scripts\python.exe -m alembic heads
```

## Kebutuhan audit dan sinkronisasi

Bagian ini mencatat kebutuhan untuk pengembangan berikutnya. Tujuannya agar pengguna bisa memilih sekumpulan tiket, misalnya seluruh tiket berstatus `pending`, lalu melihat tiket mana yang memenuhi policy, aturan apa yang dilanggar, dan bukti yang mendasari setiap temuan. Pending adalah contoh awal. Pemilihan aturan perlu memperhitungkan kelas, status, dan kondisi tiket.

| Proses | Dipicu manual | Dipicu otomatis |
|---|---|---|
| Sync tiket | Sudah ada melalui `POST /v2/tickets/sync` | Dibutuhkan. Fungsi sync bisa dijalankan dari CLI. Jadwal belum dikonfigurasi di aplikasi |
| Run audit | Dibutuhkan untuk menjalankan audit sesuai filter pilihan pengguna | Dibutuhkan untuk memeriksa tiket pada cakupan yang dikonfigurasi |

Backend saat ini belum memiliki pelaksana audit. Waktu 09.00, 13.00, dan 16.00 WIB adalah usulan jadwal sync. Jadwal audit dan aturan pemicunya belum ditetapkan.

### Contoh audit Pending

Acuan contoh ini adalah bagian 8, Status Pending, di `it-operations-ticket-documentation-handover-policy.md`. Periksa apakah tiket benar-benar memiliki ketergantungan yang membuat pekerjaan tertunda. Dokumentasinya harus menjelaskan apa yang ditunggu, pihak yang ditunggu, apa yang dibutuhkan, dan kapan tindak lanjut dilakukan. Periksa juga bagian lain yang berlaku sesuai konteks tiket.

Misalnya, seluruh bukti yang relevan pada tiket fiktif hanya menyebut “Menunggu persetujuan tim aplikasi untuk restart server.” Temuan yang bisa ditindaklanjuti adalah **bagian 8, jadwal tindak lanjut tidak dicantumkan**. Sertakan rujukan aturan, lokasi bukti, alasan penilaian, dan saran untuk melengkapi jadwal. Jika sumber bukti yang diperlukan gagal diambil, tandai pemeriksaan itu sebagai **belum bisa dinilai**. Jangan menyimpulkan pelanggaran dari kegagalan akses atau dari satu field kosong ketika informasi tersedia di jurnal lain yang sah.

### Rekomendasi alur

- Pisahkan proses sync dari audit. Sync memperbarui inventory lokal. Audit membaca seluruh tiket yang cocok dengan filter pada saat audit dimulai, termasuk tiket di luar halaman yang sedang dibuka. Tampilkan waktu sync sukses terakhir dan waktu audit secara terpisah.
- Untuk otomasi awal, jalankan audit setelah sync sukses agar data yang diperiksa mutakhir. Jika sync gagal, tampilkan kegagalannya dan jangan menyajikan hasil lama sebagai hasil terbaru. Audit manual bisa memakai data lokal tanpa memicu full refresh.
- Simpan hasil per tiket dan per aturan, berikut versi policy dan waktu evaluasi. Bedakan **memenuhi**, **melanggar**, dan **belum bisa dinilai**. Sembunyikan bukti privat dari pengguna tanpa hak akses. Hasil audit dapat mencakup pemeriksaan SQL atau Python serta penilaian AI jika diperlukan.
- Saat memakai ulang hasil, periksa perubahan data relevan, versi policy, dan aturan yang perlu dinilai ulang karena waktu. Tiket yang tidak berubah bisa perlu diaudit lagi. Keberadaan jadwal tindak lanjut dan kepatuhan terhadap tenggat adalah dua pertanyaan berbeda. Terapkan penilaian tenggat hanya jika ada aturan yang mendasarinya.
- Pertahankan `ticket_logs` dengan `kind` dan `entries` untuk tahap awal. Riwayat lengkap dibutuhkan untuk aturan yang bergantung pada urutan kejadian atau durasi tertentu. Untuk menilai kelengkapan dokumentasi Pending saat ini, mulai dari `pending_reason` dan entri jurnal yang relevan serta diizinkan.

## Latihan di DBeaver

Keempat query di bawah hanya membaca data. Jalankan di database `audit`. Contoh sengaja menghitung entri tanpa membuka isi pesan privat.

### Lihat tiket dan keberadaan detailnya

```sql
SELECT t.id, t.itop_ticket_id, t.ticket_ref, t.ticket_class,
       t.status, t.operational_status, t.has_attachment,
       d.ticket_id IS NOT NULL AS punya_detail,
       d.resolution_date, d.resolution_code
FROM public.tickets AS t
LEFT JOIN public.ticket_details AS d ON d.ticket_id = t.id
ORDER BY t.start_date DESC NULLS LAST, t.id DESC
LIMIT 10;
```

### Bandingkan jumlah baris jurnal dan jumlah pesan

```sql
SELECT kind, COUNT(*) AS jumlah_baris,
       COUNT(*) FILTER (WHERE jsonb_array_length(entries) = 0) AS jurnal_kosong,
       SUM(jsonb_array_length(entries)) AS jumlah_entri
FROM public.ticket_logs
GROUP BY kind
ORDER BY kind;
```

### Pisahkan pengamatan pertama dari perubahan yang terdeteksi

```sql
SELECT COUNT(*) FILTER (WHERE previous_status IS NULL) AS pertama_dilihat,
       COUNT(*) FILTER (WHERE previous_status IS NOT NULL) AS perubahan_terdeteksi
FROM public.ticket_status_history;
```

### Cek proses penarikan terakhir

```sql
SELECT id, status, stage, started_at, finished_at, since,
       ticket_count, expected, error_summary
FROM public.ticket_syncs
ORDER BY id DESC
LIMIT 10;
```

## Panduan untuk coding agent

Semua path berikut relatif terhadap root repository. Baca kode aktif sebelum mengubah perilaku. Data lokal dan data live bisa berbeda waktu pembaruannya.

| Tujuan | File dan fungsi |
|---|---|
| Memahami struktur, kunci dan indeks tabel | [0008_rest_inventory.py](../backend/migrations/versions/0008_rest_inventory.py), [0009_retire_legacy_mcp.py](../backend/migrations/versions/0009_retire_legacy_mcp.py), [0010_tickets_only.py](../backend/migrations/versions/0010_tickets_only.py) |
| Mencari endpoint aktif | [main.py](../backend/app/main.py) dan [fetch_tickets/routes.py](../backend/app/fetch_tickets/routes.py) |
| Memahami alur penulisan | [fetch_tickets/sync.py](../backend/app/fetch_tickets/sync.py) melalui `reserve`, `execute`, `collect`, `normalize`, `journal`, dan `publish` |
| Membaca data lokal dan memeriksa izin | [fetch_tickets/inventory.py](../backend/app/fetch_tickets/inventory.py) melalui `page`, `detail`, `logs`, `private_access`, dan `progress` |
| Memahami akses langsung iTop | [fetch_tickets/service.py](../backend/app/fetch_tickets/service.py) dan [fetch_tickets/itop_rest.py](../backend/app/fetch_tickets/itop_rest.py) |
| Mengecek regresi | [test_rest_inventory.py](../backend/tests/test_rest_inventory.py) dan [test_auth_and_tickets_v2.py](../backend/tests/test_auth_and_tickets_v2.py) |

- Gunakan `GET /v2/tickets/inventory` untuk daftar lokal lintas kelas. Parameter yang didukung adalah `page`, `limit`, `ticket_class`, `status`, `has_attachment`, dan `ref`. Tanpa filter, semua kelas dan status dihitung dalam `total`, dengan 25 baris per halaman secara default.
- Gunakan `GET /v2/tickets/inventory/by-ref/{ticket_ref}` dengan nomor tiket lengkap sesuai nilai `tickets.ticket_ref`. Nomor yang tidak ditemukan menghasilkan HTTP 404. Jika nomor ganda, API mengembalikan HTTP 409. Cari kandidat melalui filter `?ref=` pada daftar inventory, lalu gunakan ID lokal.
- `GET /v2/tickets/inventory/{ticket_id}` dengan ID lokal memberikan respons yang sama, termasuk detail, riwayat, jumlah entri jurnal yang diizinkan, dan hasil analisis terakhir. Muat isi jurnal lewat `GET /v2/tickets/inventory/{ticket_id}/logs/{kind}` dengan `kind=public` atau `private` pada segmen path. Default 20 entri per halaman.
- `GET /v2/tickets` dan `GET /v2/tickets/{ref}` membaca UserRequest langsung dari iTop. Default daftar live adalah pending, 25 tiket per halaman. Keduanya tidak mengisi inventory lokal.
- Hindari menggabungkan beberapa tabel anak satu-ke-banyak dalam satu query daftar tanpa agregasi. Dua jurnal dikalikan tiga riwayat bisa menghasilkan enam baris untuk satu tiket. Pertahankan pagination dan pembatasan akses jurnal privat.
- Dua paket aktif adalah `app/auth` untuk autentikasi dan `app/fetch_tickets` untuk REST dan inventory. Gunakan `GET /v2/tickets/inventory?has_attachment=true` untuk membaca tiket dengan lampiran berdasarkan hasil sync terakhir.

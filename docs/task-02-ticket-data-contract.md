# Task 02 — Kontrak data tiket dan jurnal

Branch `remake-backend`, revisi database `0010_tickets_only`. Acuan utama adalah [sinkronisasi](../backend/app/fetch_tickets/sync.py), [query inventory](../backend/app/fetch_tickets/inventory.py), [route](../backend/app/fetch_tickets/routes.py), dan [DDL tiket](../backend/migrations/versions/0008_rest_inventory.py). Contoh di sini sintetis. Kontrak ini mendeskripsikan perilaku saat ini, tanpa menetapkan keputusan audit.

## 1. Identitas dan detail

| Contoh | Arti | Penggunaan |
|---|---|---|
| `30144` | `tickets.id` | PK lokal, FK tabel anak, parameter detail dan jurnal |
| `36678` | `tickets.itop_ticket_id` | ID dari key objek iTop. Unik untuk upsert. |
| `R-036724` | `tickets.ticket_ref` | Referensi untuk pengguna. Diindeks tanpa jaminan unik. |

Untuk fixture utama, kedua URL berikut memberikan objek JSON yang sama.

- `GET /v2/tickets/inventory/by-ref/R-036724`
- `GET /v2/tickets/inventory/30144`

Gunakan `id` dari hasil detail saat meminta jurnal. Ref yang ambigu menghasilkan 409, tiket tidak ditemukan menghasilkan 404. `GET /v2/tickets/{ref}` adalah pembacaan live UserRequest dengan field terbatas dan tidak dipakai oleh tes baru.

Detail berisi seluruh kolom tiket dan empat kolom hasil LEFT JOIN ke `ticket_details` pada tingkat JSON yang sama, yaitu `resolution_date`, `resolution_code`, `solution`, `change_data`. Data tambahan meliputi:

- `logs` berisi daftar ringkasan seperti `[{"kind":"public","count":6}]` sesuai izin. Isi pesan hanya diperoleh dari endpoint jurnal.
- `history` berisi pengamatan status, diurutkan berdasarkan ID riwayat menurun.
- `analysis` bernilai null atau hasil dengan ID terbesar yang memuat `model`, `source_last_update`, `created_at`, `result`. Hasil dapat lebih lama dari tiket. API belum memeriksa kesegarannya.

## 2. Field sumber dan kolom lokal

Pada batas keluaran `ItopApi.get()`, setiap baris memiliki `id` sumber ditambah semua key `sync.COMMON` dan key sesuai kelas. Common mencakup `ref`, `title`, `description`, `status`, `operational_status`, `org_id`, `caller_id`, `team_id`, `agent_id`, `start_date`, `last_update`, `end_date`, `close_date`, dan `private_log`.

| Kelas | Key tambahan yang diminta |
|---|---|
| UserRequest, Incident | `priority`, `pending_reason`, `resolution_date`, `resolution_code`, `solution`, `public_log` |
| Problem | `priority`, `resolution_date` |
| RoutineChange | `reason`, `requestor_id`, `creation_date`, `impact`, `supervisor_group_id`, `supervisor_id`, `manager_group_id`, `manager_id`, `outage`, `fallback`, `parent_id` |
| EmergencyChange | Semua key RoutineChange ditambah `approval_date`, `approval_comment` |
| NormalChange | Semua key EmergencyChange ditambah `acceptance_date`, `acceptance_comment` |

**Kehadiran key dan nilai terisi adalah dua hal berbeda.** `sync.normalize()` menolak key yang diminta tetapi hilang dan nilai ref/status yang falsy. Field yang tidak diminta untuk suatu kelas boleh absen. Di PostgreSQL, kolom wajib pada `tickets` adalah ID lokal, ID iTop, ref, kelas, judul, `synced_at` dan `has_attachment`. Status lokal nullable di DDL meskipun sync memerlukan status. Kolom lain, termasuk tanggal mulai, bisa null.

ID relasi kosong atau nol menjadi null. Begitu pula sejumlah nilai kosong seperti solusi, tanggal dan kode resolusi. Untuk kelas Change, data tambahan masuk ke JSONB `change_data`. API detail tidak membedakan solusi kosong yang dikonversi ke null, solusi yang tidak diminta untuk kelas tersebut dan tidak adanya baris detail. Lihat kelas tiket sebelum menafsirkan nilai.

`has_attachment` hanya penanda hasil pencocokan kelas dan ID pemilik lampiran. Nama, jumlah dan isi file tidak tersedia dari field ini.

## 3. Jurnal dan otorisasi

Sumber berbentuk `{"entries":[...]}` atau null. `sync.journal()` memvalidasi bentuk pembungkus dan array, tanpa memvalidasi seluruh key setiap elemen. Untuk tiket yang diproses, `publish()` mengganti jurnal lokal. Satu baris `ticket_logs(ticket_id, kind, entries)` menyimpan satu array JSONB dengan PK `(ticket_id,kind)`. Ada maksimal satu baris public dan satu private per tiket.

`GET /v2/tickets/inventory/30144/logs/public?page=1&limit=1` mengembalikan contoh berikut.

```json
{
  "total": 6,
  "items": [
    {
      "date": "2026-10-15 11:14:17",
      "message": "Your request has been received.",
      "message_html": "<p>Your request has been received.</p>",
      "user_id": "73",
      "user_login": "synthetic.writer"
    }
  ]
}
```

| Kondisi | Hasil |
|---|---|
| Tanpa Bearer JWT valid | 401 sebelum membaca jurnal |
| JWT valid, jurnal public | 200 jika baris tersedia |
| Jurnal private, username tidak masuk `TICKET_PRIVATE_LOG_USERS` | 403 sebelum membaca isi, termasuk pada ID yang tidak ada. Ringkasan privat juga disembunyikan. |
| Jurnal private, username diizinkan | 200 jika tersedia. Gunakan segmen `/logs/private`. |
| Tiket hilang atau baris jurnal hilang, akses diizinkan | 404 pada endpoint jurnal. Cek detail tiket untuk membedakan kedua kasus. |
| Array tersimpan kosong | 200 dengan `total=0` dan `items=[]`. Ringkasan jenis tersebut tetap ada dengan count 0. |
| Halaman melewati batas data | 200 dengan total asli dan array kosong |
| Jenis, page atau limit tidak valid | 422 untuk permintaan terautentikasi |

Halaman dimulai dari 1 hingga 10.000.000. Limit 1–100, default 20. Offset dihitung sebagai `(page-1)*limit`. Untuk 402 entri yang tidak berubah, halaman 1–20 berisi 20 entri masing-masing, halaman 21 berisi 2 dan halaman 22 kosong.

SQL membaca posisi array asli. Urutan tanggal bisa tidak kronologis. Entri identik pada posisi berbeda tetap dikembalikan. Tidak ada ID entri stabil dalam contoh. Indeks posisi, waktu dan penulis tidak menjamin identitas lintas sinkronisasi. `message` bisa kosong atau berisi spasi walau HTML berisi pesan. HTML juga bisa hanya berisi markup. Keduanya dipertahankan apa adanya.

## 4. Waktu dan riwayat

- Tanggal mulai sumber `2026-10-15 11:12:41` muncul sebagai `2026-10-15T11:12:41` pada detail. Waktu jurnal pertama tetap berupa string `2026-10-15 11:14:17`. Keduanya tanpa offset. Jika menggunakan zona waktu yang sama, selisih aritmetisnya 96 detik. Peran penulis dan pemenuhan SLA tidak disimpulkan.
- `previous_status=null` berarti belum ada pembanding. `source_last_update` adalah pembaruan tiket dari sumber tanpa zona waktu. `observed_at` menggunakan timestamptz dan mencatat waktu pengamatan lokal. Keduanya tidak menjamin waktu persis transisi.
- Status perantara bisa terlewat antar-sync. Tes menggunakan urutan pengamatan sintetis yang jarang, tanpa mengarang kejadian di antaranya.

## 5. Fixture yang dapat digunakan ulang

[Modul fixture](../backend/tests/ticket_fixtures.py) menyediakan fungsi pabrik yang mengembalikan data baru tanpa jaringan atau database. [Tes kontrak](../backend/tests/test_ticket_contract.py) memakai fungsi tersebut langsung. Gunakan `import ticket_fixtures as fx` saat discovery dari `backend/tests`.

| Skenario | Cara memperoleh fixture |
|---|---|
| A, H, J | `fx.ticket_cases()["pending"]` → pasangan kelas dan row. Gunakan `fx.attachment_rows()` untuk penanda lampiran. Publish menghasilkan pengamatan awal. |
| B, C, D, E | Key `generic`, `assigned`, `resolved`, `closed`. Masing-masing mewakili alasan Pending saja, tanpa next action, solusi kosong dan solusi terisi. |
| F, G | `event` dengan deskripsi HTML, tanda tangan dan disclaimer. `problem` dengan tanggal mulai null. |
| I | `fx.OBSERVATIONS` untuk riwayat sintetis tiket closed, dari terlama ke terbaru. |
| Variasi Change | `routine`, `emergency`, `normal` |
| Jurnal 1, 3–7, 11, 16–17 | `fx.public_entries()` untuk teks, HTML, spasi, email, waktu tanpa offset dan urutan tidak kronologis |
| Jurnal 2, 8–11 | `fx.private_entries()` untuk aktivitas teknis, penulis dan waktu sama, serta dua kemunculan identik |
| Jurnal 12–13 | `assigned.public_log` memakai array kosong, `generic.public_log` bernilai null sehingga baris tidak dibuat |
| Jurnal 14–15 | `fx.long_entries()` menghasilkan 402 entri deterministik. Jumlah dapat diubah seperti `fx.long_entries(21)`. |

## 6. Menjalankan dan menafsirkan tes

Dari folder `backend`, jalankan tujuh tes independen berikut tanpa koneksi PostgreSQL.

```powershell
$env:PYTHONPATH = 'tests'
.\.venv\Scripts\python.exe -B -m unittest -v test_ticket_contract.SourceContract test_ticket_contract.JournalAccess
```

Untuk suite penuh, gunakan PostgreSQL uji terisolasi yang ditunjuk oleh `DATABASE_URL` dengan nama dasar `audit` dan role uji yang sudah bisa membuat database. Jangan ubah privilege role aplikasi. Pembungkus membuat database sementara, menerapkan migrasi existing di sana dan membersihkannya setelah tes.

```powershell
.\.venv\Scripts\python.exe -B scripts/test_env.py -v
```

`InventoryContract` memeriksa pola nama `audit_t_<8 hex>` sebelum mengisi data. Setiap tes memakai transaksi rollback. Fungsi `inventory.connect` diarahkan ke koneksi transaksi yang sama supaya TestClient bisa melihat data sementara. Autentikasi JWT dan keputusan akses tetap melewati kode aplikasi. Hanya input iTop yang disimulasikan. Tes ambiguitas ref dan sync inkremental sudah ada di [test_rest_inventory.py](../backend/tests/test_rest_inventory.py).

**Batas pengujian.** Suite memeriksa kontrak lokal pada dataset stabil. Belum ada jaminan kelengkapan jurnal live, konsistensi ketika sync terjadi di antara dua halaman, ataupun identitas entri lintas versi. Task ini tidak menerapkan snapshot, klasifikasi, deduplikasi, ekstraksi fakta, penilaian policy atau pemanggilan AI.

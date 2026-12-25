# Task 03 — Ticket Snapshot Service

Service Python internal untuk mengambil satu versi konsisten dari satu tiket lokal, detailnya, jurnal yang diizinkan, dan riwayat pengamatan status. Kontrak versi `1.0` melanjutkan [kontrak data Task 02](task-02-ticket-data-contract.md). Tidak ada endpoint baru, akses iTop, inferensi, penilaian atau penyimpanan snapshot.

## Pemakaian oleh komponen internal berikutnya

Jalankan dari konteks backend. Parameter `access_token` adalah JWT aplikasi milik pemanggil tanpa awalan Bearer. Jangan memasukkan token ke log atau snapshot.

```python
from app.audit.snapshot import get_ticket_snapshot

def read_input(inventory_id: int, access_token: str):
    snapshot = get_ticket_snapshot(inventory_id, access_token=access_token)
    return snapshot.model_dump(mode="json")
```

Gunakan `snapshot.model_dump_json()` jika perlu string JSON. Objek Pydantic bersifat frozen untuk atribut model. Objek JSON bersarang seperti dictionary entri masih dapat diubah di memori. Perlakukan hasil sebagai data baca-saja. Jangan membagikan hasil antaridentitas dengan izin berbeda.

## Arsitektur dan konsistensi

- [snapshot.py](../backend/app/audit/snapshot.py) memverifikasi JWT dengan `verify_access_token` dan menentukan akses lewat `inventory.private_access(sub)`. Keputusan privat dilakukan sebelum koneksi dibuka. Tidak ada parameter username atau flag pemberi izin.
- `_read()` memakai satu `app.db.connect()`, satu transaksi PostgreSQL `REPEATABLE READ READ ONLY` dan maksimal tiga SELECT berparameter. Pertama, tiket dan detail melalui LEFT JOIN. Kedua, seluruh array JSONB untuk pasangan ID lokal dan jenis yang diizinkan. Ketiga, seluruh riwayat status menurut `id ASC`. Query jurnal dilewati jika tidak ada jenis yang boleh dan perlu dibaca.
- Indeks yang relevan adalah PK tiket dan detail, PK komposit jurnal serta indeks riwayat berdasarkan tiket dan ID. Tidak ada query per entri, pagination HTTP, atau pemuatan inventory penuh. Biaya memori mengikuti ukuran jurnal dan history satu tiket.
- PostgreSQL menetapkan snapshot data saat pembacaan pertama. Commit transaksi lain setelah itu tidak masuk ke pembacaan berikutnya dalam transaksi yang sama. Koneksi ditutup sebelum `_assemble()` membentuk [model Pydantic](../backend/app/audit/schemas.py). Dua pemanggilan independen dapat melihat versi berbeda.
- `captured_at` adalah waktu mulai transaksi database, `synced_at` berasal dari baris tiket. Keduanya timezone-aware. Perubahan flag lampiran saja tidak selalu mengubah `synced_at`. Tidak ada klaim bahwa waktu tersebut mewakili versi semua sumber.

## Kontrak dan kualitas data

| Bagian | Makna |
|---|---|
| `snapshot_metadata` | Versi schema, waktu, ID lokal, ID iTop dan nomor tiket. Input fungsi adalah `tickets.id`, misalnya 30144. ID sumber 36678 dan ref R-036724 adalah identifier berbeda. |
| `ticket` | Seluruh 20 field inventori saat ini. Nilai null dipertahankan. Tanggal sumber tanpa offset tetap tanpa offset. |
| `details` | Null jika tidak ada pasangan. Jika ada, objek berisi empat field termasuk nilai null. |
| `journals.public`, `journals.private` | Status ketersediaan, entri dan jumlah. Semua elemen array lokal disertakan bila valid dan diizinkan. |
| `status_history` | ID, status sebelumnya yang bisa null, status baru, waktu update sumber dan waktu observasi. Urutan berdasarkan ID lokal, tanpa menyimpulkan transisi yang tidak teramati. |
| `data_quality` | `detail_row` membedakan PRESENT dan MISSING. `applicable_detail_fields` mengikuti kelas atau null untuk kelas tidak dikenal. `upstream_completeness` selalu UNKNOWN. |

UserRequest dan Incident mendukung tanggal, kode dan solusi resolusi. Problem hanya tanggal resolusi. RoutineChange, EmergencyChange dan NormalChange memakai `change_data`. Daftar field yang berlaku mengikuti `sync.CLASS_FIELDS`. Field yang tidak berlaku tidak boleh dianggap hilang hanya karena nilainya null.

## Ketersediaan dan privasi jurnal

| Availability | Kondisi | count dan entries |
|---|---|---|
| AVAILABLE | Baris valid berisi entri | Jumlah aktual dan seluruh array |
| EMPTY | Baris ada dengan array kosong | 0 dan [] |
| MISSING | Jenis berlaku dan diizinkan, baris absen | null dan null |
| NOT_APPLICABLE | Jenis tidak diminta kontrak sync kelas tersebut | null dan null |
| ACCESS_DENIED | Pemanggil tidak memiliki izin privat | null dan null, tanpa membaca atau mengungkap keberadaan baris |
| UNKNOWN | Kelas tidak dikenal atau struktur bukan array objek | null dan null |

Akses privat mengikuti `TICKET_PRIVATE_LOG_USERS`. Penolakan mendahului penentuan kelas. Publik berlaku untuk UserRequest dan Incident. Privat berlaku untuk enam kelas saat pengguna diizinkan. Izin organisasi tidak ditambahkan oleh service ini. Identitas terjadwal belum ditentukan.

Semua field objek sumber, termasuk field tambahan, HTML, signature, spasi, duplikasi dan waktu, diteruskan tanpa interpretasi. Bentuk objek divalidasi secara struktural, bukan kelengkapan isi setiap key. Posisi dalam array hanya bermakna di snapshot tersebut. Tidak ada ID jurnal permanen yang dibuat.

## Contoh JSON sintetis lengkap

Contoh Incident dengan jurnal publik kosong, pembaca tanpa akses privat, dan detail yang ada dengan kolom kosong. Nomor dan waktu hanya ilustrasi.

```json
{
  "snapshot_metadata": {
    "schema_version": "1.0", "captured_at": "2026-10-15T14:00:00+07:00",
    "synced_at": "2026-10-15T13:30:00+07:00",
    "ticket_id": 30146, "itop_ticket_id": 37002, "ticket_ref": "I-037002"
  },
  "ticket": {
    "id": 30146, "itop_ticket_id": 37002, "ticket_ref": "I-037002",
    "ticket_class": "Incident", "title": "Lab ticket I-037002",
    "description": "Lab alarm reported.", "status": "assigned",
    "operational_status": "ongoing", "priority": "2", "pending_reason": null,
    "itop_org_id": 501, "itop_caller_id": 502, "itop_team_id": 503, "itop_agent_id": null,
    "start_date": "2026-10-15T11:12:41", "last_update": "2026-10-15T13:00:00",
    "end_date": null, "close_date": null, "synced_at": "2026-10-15T13:30:00+07:00",
    "has_attachment": false
  },
  "details": {
    "resolution_date": null, "resolution_code": null, "solution": null, "change_data": null
  },
  "journals": {
    "public": {"availability": "EMPTY", "count": 0, "entries": []},
    "private": {"availability": "ACCESS_DENIED", "count": null, "entries": null}
  },
  "status_history": [],
  "data_quality": {
    "detail_row": "PRESENT",
    "applicable_detail_fields": ["resolution_date", "resolution_code", "solution"],
    "upstream_completeness": "UNKNOWN"
  }
}
```

## Error dan pengujian

- JWT tidak valid menghasilkan `TokenError`. Konfigurasi JWT yang bermasalah mengikuti `TokenConfigError` aplikasi.
- ID harus integer positif dalam rentang bigint bertanda. Input tidak valid menghasilkan `ValueError`. Tiket absen menghasilkan `TicketNotFound`.
- Kegagalan Psycopg atau validasi model menghasilkan `SnapshotReadError` dengan pesan generik. Service tidak mencatat data tiket, JWT atau isi jurnal ke log. Jangan menafsirkan kegagalan teknis sebagai jurnal kosong.
- [Tes snapshot](../backend/tests/test_ticket_snapshot.py) menggunakan [fixture sintetis Task 02](../backend/tests/ticket_fixtures.py), JWT asli yang dibuat dengan secret sementara, dan PostgreSQL disposable. Uji konsistensi memaksa koneksi kedua melakukan commit setelah SELECT tiket dan sebelum SELECT jurnal. Pembacaan pertama tetap mendapatkan semua nilai lama, sedangkan pembacaan kedua mendapatkan semua nilai baru.

Dari folder `backend`, jalankan suite pada instance PostgreSQL uji dengan `DATABASE_URL` khusus pengujian yang bernama dasar `audit` dan role uji yang sudah bisa membuat database sementara. Jangan mengarahkannya ke database aplikasi.

```powershell
.\.venv\Scripts\python.exe -B scripts/test_env.py -v
```

Komponen berikutnya dapat memakai objek `TicketSnapshot` langsung setelah fungsi kembali. Tidak ada pemrosesan lanjutan di transaksi ini.

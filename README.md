# iTop Tickets

Branch `remake-backend` berisi API FastAPI untuk login, sinkronisasi dan pencarian tiket. Buka [Swagger](http://127.0.0.1:8000/docs) untuk mencoba endpoint.

Lihat [panduan backend](backend/README.md) untuk instalasi, migrasi, worker dan pengujian.

## Jalankan di PowerShell

Dari root project dengan virtual environment dan `backend/.env` yang sudah tersedia, jalankan

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Untuk instalasi baru atau migrasi, baca [panduan backend](backend/README.md) dulu.

## Coba API dari Swagger

1. Buka `POST /auth/login` dan masukkan username serta password iTop. Login membutuhkan koneksi ke iTop.
2. Salin nilai `access_token` ke **Authorize**. Cek identitas dengan `GET /auth/me`.
3. Buka `GET /v2/tickets/inventory` untuk melihat tiket lokal semua kelas dan status per halaman. Coba `?status=pending&limit=10&page=1` atau `?has_attachment=true`.
4. Masukkan nomor tiket lengkap di `GET /v2/tickets/inventory/by-ref/{ticket_ref}`, misalnya `R-700001`. Detail juga tersedia lewat `GET /v2/tickets/inventory/{ticket_id}` menggunakan ID lokal. Untuk isi jurnal, pakai `GET /v2/tickets/inventory/{ticket_id}/logs/{kind}` dengan `id` dari respons detail. Jurnal privat memerlukan izin.
5. Jika ingin membaca langsung dari iTop, gunakan `GET /v2/tickets` untuk kelas UserRequest. Defaultnya `status=pending`, `limit=25`, dan `page=1`. Gunakan `GET /v2/tickets/{ref}` untuk satu tiket.

Kalau inventory sudah terisi, data bisa langsung dibaca dengan token yang masih valid. Untuk menyegarkan data, jalankan `POST /v2/tickets/sync` lalu cek `GET /v2/tickets/sync/latest` atau `GET /v2/tickets/sync/{sync_id}`. Sinkronisasi pertama mengambil semua kelas yang didukung. Sinkronisasi berikutnya mengambil perubahan sejak sinkronisasi sukses terakhir dengan overlap lima menit dan memeriksa ulang penanda lampiran. Gunakan `full_refresh=true` hanya untuk memindai ulang semua tiket.

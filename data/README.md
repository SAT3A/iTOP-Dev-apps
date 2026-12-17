# Data lokal

Folder ini memisahkan data runtime yang tidak masuk Git dari kode:

- `postgres/` — berkas data PostgreSQL bila Docker memakai bind mount.
- `backups/` — dump database dan hitungan validasi sebelum/sesudah pemindahan.
- `diagnose/` — keluaran alat diagnosis dan perbandingan.
- `tmp/` — skrip sementara untuk operasi terkontrol.

Semua isi runtime diabaikan Git; hanya README dan `.gitkeep` yang dilacak.
Jangan pernah menambahkan dump, data DB, atau keluaran diagnosis ke Git.

## Backup dan restore

Jalankan dari root repo. Untuk backup konsisten gunakan `pg_dump -Fc` terhadap
database yang benar, simpan dump di `data/backups/`, lalu verifikasi dengan
`pg_restore --list` dan catat SHA-256. Jangan mengalirkan dump biner melalui
stdout PowerShell; tulis dump ke file di kontainer lalu salin dengan `docker cp`.

Untuk restore, buat database tujuan terlebih dahulu, salin dump ke kontainer DB,
lalu jalankan `pg_restore --no-owner -U audit -d <database> <file.dump>`.
Periksa hasilnya dengan hitungan tabel dan versi migrasi sebelum memakai DB.
Simpan salinan backup di lokasi terpisah dari mesin ini untuk pemulihan bencana.

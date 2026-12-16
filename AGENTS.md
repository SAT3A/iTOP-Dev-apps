# Knowledge Base

Vault Obsidian: `C:\Satria Punya\All About Cloud\MCP ITOP`

Sebelum menjawab pertanyaan domain iTop/cloud, cari dulu di vault pakai `rg`.
Prioritaskan file `.md`.
Jangan ubah isi vault tanpa instruksi eksplisit.

## MCP iTop

Untuk setiap tugas yang berkaitan dengan iTop, gunakan MCP iTop yang aktif di konfigurasi sesi ini sebagai sumber utama. Target default adalah iTop DEV, kecuali pengguna menyebut environment lain.

- Untuk daftar kelas, panggil `iTop-list-all-classes`. Untuk field, tipe, dan relasi suatu kelas, panggil `iTop-get-class-schema` dengan nama kelasnya.
- Untuk tiket, kontak, tim, organisasi, atau record aktual lainnya, panggil tool MCP yang sesuai. Gunakan lookup khusus kalau ada. Gunakan `iTop-search-any-object-by-oql` untuk filter atau pencarian lintas kelas kalau tersedia.
- Kalau pengguna minta "semua", lanjutkan pagination sampai lengkap. Kalau ada batas akses atau hasilnya belum lengkap, sebutkan.
- Sebelum mengisi field relasi seperti `org_id`, cari record rujukannya dan pakai ID internal yang terverifikasi. Kalau ada beberapa kecocokan dan pilihan pengguna belum jelas, tanyakan.
- Jalankan create, update, atau perubahan status hanya kalau pengguna memintanya. Setelah berhasil, laporkan ID record dan perubahan yang dikonfirmasi iTop.
- Kalau MCP atau tool yang diperlukan gagal, sebutkan blocker yang terlihat. Jangan pakai dokumen lama, XML lokal, atau tebakan sebagai pengganti hasil query live tanpa persetujuan pengguna.
- Gunakan kredensial yang sudah dikonfigurasi di sesi ini. Jangan tampilkan PAT di chat atau output.
- Ikuti format output yang diminta. Kalau pengguna cuma minta list, langsung tampilkan list-nya.

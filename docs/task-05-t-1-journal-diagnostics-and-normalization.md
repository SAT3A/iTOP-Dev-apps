# Task 05.T.1 — Diagnostik jurnal dan perbaikan normalisasi

## Ringkasan eksekutif

Inspector sekarang memiliki view **diagnostics** yang membaca satu snapshot lokal berizin dan memprosesnya di memori. View ini tidak membuat ataupun memperbarui artefak, observasi atau inventory. Output hanya berisi statistik, label tetap dan posisi dalam snapshot. Seluruh kemunculan jurnal dipertahankan, termasuk array yang berulang dan pesan kosong.

Normalizer 1.1 menambahkan pengenalan tanda tangan, footer legal, sel tabel kosong, enam alasan pesan kosong dan pengecualian URL dekoratif yang sangat sempit. Versi hasil 1.2 menambah counter wajib. Tidak diperlukan migration. Tidak ada perubahan auth, sinkronisasi atau pemrosesan latar.

**Batas verifikasi** — tidak tersedia sesi JWT interaktif milik operator. Ketujuh sumber development dan pola URL aslinya belum diverifikasi. Angka development di bawah berasal dari laporan operator. File ekspor tiket lokal tidak digunakan sebagai pengganti akses berizin. Tidak ada pembacaan iTop langsung atau perubahan database development.

## Cara memeriksa development secara read-only

Dari root proyek di PowerShell, pilih satu ID inventory lokal. Masukkan JWT aplikasi aktif tanpa awalan Bearer saat diminta secara tersembunyi. Jangan menaruh token pada command line atau laporan.

```powershell
Set-Location .\backend
$py = ".\.venv\Scripts\python.exe"
& $py -B .\scripts\inspect_ticket_facts.py --ticket-id 25985 --view diagnostics
```

Untuk memeriksa pertanyaan yang berbeda, gunakan salah satu perintah berikut sesuai kebutuhan.

```powershell
& $py -B .\scripts\inspect_ticket_facts.py --ticket-id 4920  --view diagnostics
& $py -B .\scripts\inspect_ticket_facts.py --ticket-id 25203 --view diagnostics
& $py -B .\scripts\inspect_ticket_facts.py --ticket-id 28173 --view diagnostics
& $py -B .\scripts\inspect_ticket_facts.py --ticket-id 24    --view diagnostics
& $py -B .\scripts\inspect_ticket_facts.py --ticket-id 25828 --view diagnostics
& $py -B .\scripts\inspect_ticket_facts.py --ticket-id 30144 --view diagnostics
```

Hanya diagnostics yang bebas penulisan. Tidak perlu tabel Task 05. --repeat dengan diagnostics mengambil snapshot ulang untuk setiap iterasi dan mengeluarkan array laporan. View reguler seperti --view stats menjalankan layanan Task 05, dapat membuat artefak kompatibel baru dan mencatat observasi. Lihat [panduan inspector](task-05-t-manual-fact-inspection.md).

Task 03 memverifikasi JWT dan TICKET_PRIVATE_LOG_USERS sebelum SELECT jurnal privat, dalam transaksi PostgreSQL READ ONLY REPEATABLE READ. Diagnostik memeriksa kembali izin sebelum mengembalikan laporan. ACCESS_DENIED hanya berisi availability tanpa jumlah dan posisi privat. Hanya sumber berizin yang masuk statistik keseluruhan. Data jurnal mentah dan nilai pembanding berada di memori sementara, tidak dicetak atau disimpan sebagai hash.

## Penilaian akar masalah

### Temuan development yang belum diverifikasi

| tickets.id | Laporan operator | Apa yang perlu dibandingkan |
|---|---|---|
| 25985 | 402 publik, 5 privat. Tiga teks publik masked unik dan satu muncul 399 kali. Tiga pesan privat kosong. 482.518 → 480.092 karakter | Periksa repeated_masked_groups publik dan empty_reasons privat. Teks yang sama tidak membuktikan 399 entri sumber identik |
| 4920 | 4 publik, 54 privat, 28 kosong, 19 teks privat masked unik | Bedakan sumber kosong, konten gambar, bukti lampiran, markup dan hasil pemangkasan |
| 25203 | 0 publik, 32 privat, 21 teks privat masked unik | Verifikasi availability publik serta distribusi kelompok privat |
| 28173 | 25 publik, 4 privat. PASSWORD pada posisi 19 dan 20, teks masked sama, delapan penggantian | Cari kelompok yang memuat posisi tersebut. Dua nilai berbeda bisa menghasilkan placeholder identik. Penggantian tambahan bisa berasal dari salinan literal |
| 24 | 12 publik, 13 privat. Indikasi signature dan kutipan | Periksa signature_blocks_removed dan disclaimer_blocks_removed. Kutipan tetap dipertahankan |
| 25828 | 17 publik, 8 privat. Sembilan URL_SECRET raw, delapan dari HTML dan satu dari deskripsi | Bandingkan image_context, description_image_context dan hitungan URL per bidang utama. Kandidat img tidak otomatis dekoratif |
| 30144 | Satu publik dan satu privat. Satu URL_SECRET raw pada deskripsi, signature serta disclaimer dwibahasa | Periksa hasil blok dan konteks gambar. Domain dan query asli belum dikonfirmasi |

### Perilaku sync yang terverifikasi dari kode

[fetch_tickets/sync.py](../backend/app/fetch_tickets/sync.py) fungsi journal memvalidasi entries lalu membungkus array dalam Jsonb. Jalur publikasi melakukan upsert tiket, menghapus baris ticket_logs bagi tiket masuk dan menyisipkan array public/private dari staging. PK (ticket_id, kind) membatasi satu baris per jenis. Tidak ditemukan operasi append antar-sync atau penggandaan per entri di jalur ini. PK tidak membatasi isi array. Tidak ada modifikasi sync.

Hipotesis yang masih terbuka mencakup pesan berulang yang memang berasal dari sumber, entri identik di payload sebelum penyimpanan, atau tampilan yang menyatu saat seleksi teks, normalisasi dan masking. Bahkan kesamaan seluruh objek lokal belum menentukan tahap asal duplikasi. Pembuktian upstream memerlukan bukti tambahan yang berizin. Diagnostik hanya mengamati inventory lokal.

### Membaca kesamaan

Untuk setiap jurnal yang tersedia, raw_message_count, normalized_message_count dan masked_message_count menunjukkan jumlah kemunculan, termasuk pesan kosong. raw_plain_strings dan raw_html_strings menunjukkan jumlah nilai bertipe string. exact_equality membandingkan raw_plain, raw_html, raw_pair, normalized, masked, timestamp, author, other_metadata dan source_entry secara independen. JSON objek dibandingkan berdasarkan isi, urutan key tidak penting. Key absen, null dan string kosong berbeda. Tidak ada pembulatan waktu atau pemadanan nama.

Setiap dimensi memuat unique, repeated_groups, occurrences_in_repeated_groups, extra_occurrences dan largest_group. Lima kemunculan sama berarti lima anggota kelompok dan empat kemunculan di luar yang pertama. repeated_masked_groups memuat indeks nol asli, jumlah dan banyaknya nilai berbeda per dimensi. Posisi hanya berlaku di snapshot asal. Jumlah timestamp/author unik satu dapat juga berarti semuanya absen. Lihat missing_timestamp dan missing_author. Penulis dibandingkan dari pasangan user_id dan user_login yang tersedia, tanpa mencetak nilainya.

- identical_source_entries berarti semua objek JSON lokal dalam kelompok itu sama.
- different_representations_same_normalized menunjukkan lebih banyak pasangan sumber daripada teks bersih. Pemilihan message dibanding message_html juga dapat menyebabkannya.
- different_normalized_same_masked berarti beberapa teks bersih yang berbeda berakhir pada satu teks masked. Ini tidak membuktikan apa isi nilai aslinya.

Pengelompokan hanya untuk menghitung statistik. Tidak ada perubahan posisi, deduplikasi atau penggabungan jurnal. Teks masked dibandingkan di tahap proyeksi Task 04.1. Filter tambahan JWT dan markup pada ekspor Task 05 dapat menghasilkan perbedaan dengan artefak tersimpan.

## Pesan kosong

Pesan hanya dianalisis jika kedua representasi tidak memberikan teks bersih. Gunakan journals.public.empty_reasons atau journals.private.empty_reasons. Prioritas berikut memastikan satu alasan per kemunculan kosong.

1. EMPTY_AFTER_NORMALIZATION bila blok yang dikenali dibuang hingga kosong.
2. UNKNOWN bila parser melaporkan kegagalan atau representasi non-null bertipe tidak didukung.
3. ATTACHMENT_ONLY bila entri sendiri memiliki has_attachment boolean true, attachment_id positif atau attachments berupa array dengan anggota ber-ID positif. Dukungan bentuk tersebut diuji sintetis. Ketersediaan pada feed development belum diketahui. Flag tiket tidak dipakai.
4. IMAGE_ONLY bila parser mengenali img tanpa teks.
5. MARKUP_ONLY bila ada markup tanpa isi terlihat dan tanpa bukti media di atas.
6. SOURCE_EMPTY bila setidaknya satu key pesan ada dengan konten kosong, spasi atau null. Jika keduanya absen dan tidak ada bukti, gunakan UNKNOWN.

Statistik menyimpan empty_source_messages, image_only_messages, markup_only_messages, attachment_only_messages, empty_after_normalization_messages dan unknown_empty_messages. Jumlahnya sama dengan empty_message_count. Tidak ada keputusan kebijakan. Alasan lama untuk 28 dan 3 pesan privat belum dapat ditentukan dari teks hasil saja.

## Normalisasi dan perlindungan bukti

[normalization.py](../backend/app/audit/normalization.py) memeriksa batas blok hingga 18 baris setelah salam. Penghapusan membutuhkan konteks identitas/perusahaan disertai kontak atau identitas bersama disclaimer yang dikenali. Alamat dalam blok, telepon, fax dan alamat email mengikuti pola terbatas. Setiap sel yang terisi harus cocok sebelum baris dibuang. Konten asing menghentikan pemangkasan. Baris teknis, kata tindakan, struktur pending, instruksi berikutnya, postscript dan permintaan diteruskan dipertahankan pada kasus yang diuji. Teks pre/code dilindungi. Footer legal dikenali berdasarkan template kalimat Inggris atau Indonesia dan lanjutan legal terbatas. Tidak ada pemotongan semua isi setelah sapaan atau penghapusan umum quoted email.

boilerplate_removals menghitung bidang/pesan yang dipangkas satu kali. signature_blocks_removed dan disclaimer_blocks_removed menghitung blok. Jika kedua sumber sama-sama kosong dipilih maksimum per kategori untuk menghindari penghitungan ganda pada representasi alternatif. formatting_artifacts_removed menghitung sel kosong yang disingkirkan dari baris multisel, bukan semua karakter whitespace. Sel bermakna tetap dipisahkan. Pola yang tidak dikenal bisa tertinggal dan bentuk yang menyerupai identitas tetap berisiko salah cocok.

## Gambar dekoratif dan deteksi sensitif

[image_urls.py](../backend/app/audit/image_urls.py) memeriksa markup lokal dengan HTMLParser. Pengecualian terbatas pada contoh aset relatif statis yang digunakan di fixture sintetis. Tidak ada allowlist host development yang sudah terverifikasi. Semua syarat berikut harus terpenuhi.

- Elemen img berada dalam div terdekat dengan class persis gmail_signature, email-signature atau corporate-signature.
- Atribut img hanya src dan alt tanpa duplikasi. Alt persis Company logo, Corporate logo atau Email signature.
- src persis `/static/mail/logo.png?key=logo` atau `/static/mail/signature.png?key=signature`. Nilai key mengulang nama aset literal. Tidak ada host, token opak, parameter lain atau fragment. Bentuk literal src harus muncul sekali dalam start tag.

Pola tersebut merupakan keputusan konservatif untuk aset contoh. Keamanan semantik parameter pada server deployment belum dikonfirmasi. Tidak ada pengecualian bagi Google, domain perusahaan, URL eksternal, URL bertanda tangan, AWS presigned, password, API key atau parameter ambigu. Tidak ada URL yang diakses. Hanya posisi query yang memenuhi pola diberi nama parameter netral pada salinan sementara sebelum matcher. URL asli tidak disimpan. Deteksi lain pada tautan dan atribut tetap berlaku.

image_context dan description_image_context memuat hitungan bentuk sumber tanpa URL atau parameter asli. url_secret_candidates_in_image_src menghitung kandidat sebelum pengecualian. single_key_image dan access_parameter_image adalah indikator struktur yang bisa tumpang tindih dengan signature_image_with_query. url_secret_occurrences_by_primary_field menghitung hasil rekonsiliasi menurut sumber utama. Kedua kelompok pengukuran tidak boleh dikurangkan begitu saja karena sebuah temuan bisa punya beberapa sumber. decorative_image_url_exclusions menghitung kemunculan raw yang dikecualikan, termasuk kedua representasi jika keduanya cocok.

Tahap raw tetap memeriksa message dan message_html sebelum seleksi atau pemangkasan. Setelah normalisasi dijalankan deteksi kedua, rekonsiliasi per posisi dan masking. Password pada disclaimer serta API key pada atribut yang dipangkas tetap terdeteksi sebagai RAW. Nilai yang baru terbentuk setelah penggabungan tag dapat terdeteksi sebagai NORMALIZED. Kecocokan kedua tahap diberi BOTH. Tidak ada nilai rahasia pada laporan.

## Kompatibilitas Task 05

| Versi | Lama | Baru | Alasan |
|---|---|---|---|
| Snapshot | 1.0 | 1.0 | Struktur sumber tetap |
| Processed | 1.1 | 1.2 | Stats memiliki field wajib baru |
| Normalizer | 1.0 | 1.1 | Normalisasi dan keputusan deteksi berubah |
| Extractor | 1.0 | 1.0 | Rumus fakta statis dan temporal tetap |

Fingerprint meliputi attachment_id, has_attachment dan attachments di tingkat entri karena memengaruhi alasan kosong. Field yang tidak ada tetap absen. Versi diambil oleh reuse._versions dan menjadi bagian constraint unik yang sudah ada. Request reguler pertama dapat membuat artefak baru, lalu memakai ulang versi kompatibel. Payload lama tidak ditulis ulang. Tes pergantian versi memakai simulasi key lama pada artefak sintetis dan membandingkan statistik historis setelah publikasi. Tidak ada migrasi, bulk reprocessing atau pembacaan payload lama dengan model baru.

## Evaluasi sebelum dan sesudah

Pengukuran aktual menggunakan [fixture benchmark sintetis](../backend/tests/benchmark_journal_diagnostics.py) yang sama sebelum dan sesudah perubahan. Fixture sengaja menempatkan footer berulang dan logo yang sesuai pola di 399 entri. Ini uji mekanisme dengan distribusi mirip laporan 25985, bukan salinan sumber tiket itu. Pengukuran memanggil process_ticket_snapshot pada satu snapshot siap pakai. Satu pemanasan lalu 20 sampel memakai perf_counter_ns. P95 adalah urutan ke-19. Waktu tidak mencakup SQL, pembentukan fixture, diagnostik perbandingan teks atau serialisasi. Dua run terpisah dapat mengalami beban mesin yang berbeda.

| Metrik | Normalizer 1.0 | Normalizer 1.1 |
|---|---:|---:|
| Karakter sumber | 455.149 | 455.149 |
| Karakter setelah normalisasi | 454.726 | 341.011 |
| Reduksi dari sumber | 0,09% | 25,08% |
| Bidang atau pesan dipangkas | 0 | 399 |
| Blok signature | Tidak ada counter | 399 |
| Blok disclaimer | Tidak ada counter | 798 |
| Pengecualian gambar | Tidak ada mekanisme | 399 |
| Artefak tabel dibersihkan | Tidak ada counter | 0 |
| Deteksi raw | 402 | 3 |
| Deteksi normalized | 2 | 2 |
| Temuan rekonsiliasi | 402 | 3 |
| Penggantian teks | 2 | 2 |
| Entri publik dan privat | 402 + 5 | 402 + 5 |
| Pesan kosong | 3 | 3 |
| Posisi bukti PASSWORD | 399 dan 400 | 399 dan 400 |
| Median | 904,06 ms | 1.137,27 ms |
| P95 | 962,48 ms | 1.426,02 ms |

Selisih 113.715 karakter berasal dari pemangkasan konten pada fixture tanpa deduplikasi. Semua indeks 0–401 dan 0–4 tetap ada. Jalur first_public_message_at tetap journals.public.entries[0].date. Tiga pesan privat kosong baru terurai menjadi SOURCE_EMPTY 1, IMAGE_ONLY 1 dan MARKUP_ONLY 1. Tiga kategori lain nol. Baseline lama tidak memiliki distribusi alasan. Fixture menghasilkan dua nilai password berbeda yang menjadi teks masked sama dan satu URL ber-token yang tetap terdeteksi. Penurunan jumlah temuan raw seluruhnya terkait 399 aset sintetis yang dikecualikan. Tidak ada dasar untuk memperkirakan penurunan pada development dari angka ini.

Median naik sekitar 25,8% dan p95 sekitar 48,2%. Hasil ini tidak mengukur token, biaya model atau throughput produksi. Diagnostik membutuhkan memori ekstra untuk perbandingan per entri dan menghitung ulang konteks gambar serta alasan kosong. Penggunaan dimaksudkan per tiket.

### Reproduksi dan hasil tes

Dari backend dengan Python 3.13 dan PostgreSQL 19 lokal:

```powershell
$py = ".\.venv\Scripts\python.exe"
& $py -B .\tests\benchmark_journal_diagnostics.py
& $py -B .\scripts\demo_ticket_facts.py --regression
```

Benchmark memakai kode yang aktif. Untuk mengulang angka versi lama gunakan salinan backend pra-05.T.1 beserta skrip benchmark yang sama di workspace terpisah. Run lama diukur sebelum perubahan. Tidak ada salinan pipeline lama atau sakelar downgrade di aplikasi. Kode backend awal mencakup file untracked sehingga checkout Git saja belum tentu mereproduksi baseline.

| Kelompok | Lulus | Gagal | Dilewati | Tidak dijalankan |
|---|---:|---:|---:|---:|
| Regresi lama | 131 | 0 | 0 | 0 |
| Tes baru unit dan diagnostik | 9 | 0 | 0 | 0 |
| Tes baru integrasi PostgreSQL | 2 | 0 | 0 | 0 |
| Total | 142 | 0 | 0 | 0 |

Suite final lulus dalam 89,551 detik menurut unittest. PostgreSQL disposable dibuat dan dihapus oleh runner. Dua tes integrasi yang dilewati saat unit lokal langsung sudah dijalankan dalam suite penuh. Terdapat warning deprecation TestClient dan Alembic serta pesan sync dari skenario negatif lama. Ruff lulus pada file Python terkait.

[Tes baru](../backend/tests/test_journal_diagnostics.py) memeriksa bahasa Indonesia dan Inggris, kontak dan alamat, instruksi dan postscript, kode, jurnal pending, gambar ambigu dan bertanda tangan, kredensial di atribut atau disclaimer, masking dan bukti, distribusi alasan, 402 entri, perubahan metadata, akses privat dan histori. Tes lama tetap aktif. Tidak ada assertion lama dihapus atau dilonggarkan. Satu input mock dalam test_fact_storage.py berubah dari processed_version 1.2 ke 1.1 karena 1.2 kini versi aktif dan skenario harus menyimulasikan ketidakcocokan.

### Lokasi implementasi

- [diagnostics.py](../backend/app/audit/diagnostics.py) dan [inspector](../backend/scripts/inspect_ticket_facts.py) menangani perbandingan dan CLI.
- [processing.py](../backend/app/audit/processing.py), [processed.py](../backend/app/audit/processed.py) dan [normalization.py](../backend/app/audit/normalization.py) menangani pemilihan sumber, statistik, versi dan blok teks.
- [detection.py](../backend/app/audit/detection.py) dan [image_urls.py](../backend/app/audit/image_urls.py) membatasi pengecualian.
- [fingerprint.py](../backend/app/audit/fingerprint.py) menjaga validitas reuse bila indikator lampiran tingkat entri berubah.

## Rekomendasi Task 05.T.2

Mulai dengan laporan agregat berizin pada tujuh ID di atas. Verifikasi dulu apakah posisi berulang memiliki metadata sama dan apakah gambar memang aset publik dengan parameter nonakses. Pertahankan deteksi pada pola yang belum jelas. Sebelum mengubah quoted email, tambahkan fixture balasan bertingkat dua bahasa, persetujuan dan instruksi setelah footer. Ukur kehilangan bukti dan latensi secara terpisah dari reduksi karakter. Jangan mengurangi jumlah jurnal sumber. Task 05.T.2 belum dimulai.

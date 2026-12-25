# Task 04.1 — Deteksi data sensitif sebelum normalisasi

Laporan akhir dan dokumentasi teknis untuk review arsitektur · branch `remake-backend`

## 1. Ringkasan eksekutif

Pipeline sekarang memeriksa setiap sumber teks berizin sebelum pemilihan pesan atau penghapusan HTML dan footer. Ia memeriksa ulang hasil normalisasi dan menggabungkan temuan yang cocok. Konsumen internal dapat mengambil proyeksi teks tersamarkan tanpa mengekspor objek lengkap.

Seluruh **100 tes lulus**. Ada 85 tes lama dan 15 tes baru. Dalam pengukuran lokal, median untuk 402 entri bertambah 3,156 ms. Tidak ada perubahan autentikasi, API, basis data atau sinkronisasi. Task 05 belum dimulai.

## 2. Keputusan arsitektur

- [TicketSnapshot](task-03-ticket-snapshot.md) tetap menjadi sumber berizin. Pemanggil bertanggung jawab atas konteks akses. Objek sumber tetap utuh.
- [Normalisasi Task 04](task-04-data-normalization-and-facts.md) tetap menghasilkan teks internal dan fakta. Task 04.1 memperbarui kontrak keluaran ProcessedTicket menjadi **1.1**. Versi normalizer dan extractor fakta tetap 1.0. Contoh JSON 1.0 pada dokumentasi lama adalah catatan historis.
- Satu Detector hidup selama satu pemanggilan. Objek ini menahan nilai pembanding di memori sementara. Tidak ada nilai atau hash kredensial dalam metadata yang dikembalikan. Tidak ada penyimpanan, cache, logging isi, kueri tambahan atau komunikasi jaringan.
- Hasil masking dibuat saat teks dan informasi pencocokan masih tersedia. Helper ekspor mengembalikan model Pydantic khusus yang hanya memiliki bidang teks tersamarkan dan referensi pesan. Ia tidak menjalankan ulang detektor. String tanpa perubahan dapat dipakai bersama.
- Setiap jurnal mengikuti keputusan Task 03. ACCESS_DENIED, MISSING, UNKNOWN dan NOT_APPLICABLE dilewati sebelum membaca isi. EMPTY menghasilkan array kosong. Ketidaksesuaian antara jumlah dan array pada jurnal berizin menjadi UNKNOWN. Pemrosesan tidak melakukan pemeriksaan JWT ulang atau mengambil jurnal tambahan.

## 3. Keterbatasan lama yang diatasi

Pada Task 04, pesan plain text dapat menyebabkan versi HTML tidak pernah diperiksa. URL di href, kredensial dalam atribut tanda tangan dan teks disclaimer juga bisa hilang saat pembersihan. Kini seluruh representasi yang tersedia diperiksa terlebih dahulu. Pemeriksaan kedua tetap diperlukan jika tag memecah nama field menjadi beberapa fragmen.

Contoh sintetis sebelum pemrosesan menggunakan domain yang tidak berfungsi.

```json
{
  "message": "Buka panduan",
  "message_html": "<a href=\"https://lab.invalid/?token=contoh-tidak-aktif\">Buka panduan</a>"
}
```

Sesudah pemrosesan, teks terpilih tetap `Buka panduan`. Terdapat satu URL_SECRET tahap RAW di message_html. Tidak ada penggantian teks akhir karena URL sudah hilang dari representasi terpilih.

## 4. File baru

| Lokasi | Peran |
|---|---|
| backend/app/audit/detection.py | Deteksi sumber, traversal JSON, rekonsiliasi, cakupan dan proyeksi tersamarkan |
| backend/tests/test_audit_detection.py | 15 metode unittest untuk 35 skenario logis bersama regresi lama |
| docs/task-04-1-sensitive-data-detection.md | Dokumen teknis dan laporan lengkap ini |

## 5. File yang diubah

| Lokasi | Peran |
|---|---|
| backend/app/audit/masking.py | Matcher bersama, batas markup, tahap, bukti dan model cakupan |
| backend/app/audit/processed.py | Skema 1.1, MaskedMessage, MaskedNormalized dan statistik |
| backend/app/audit/processing.py | Pemanggilan dua tahap, pemeriksaan otorisasi yang sudah ada dan helper ekspor |

Tidak ada tes lama yang diubah. File lain di working tree dipertahankan. Tidak ada staging, commit atau push.

## 6. Alur pemrosesan

```mermaid
flowchart TD
    A[TicketSnapshot berizin] --> B[Periksa ketersediaan sumber]
    B --> C[Scan raw per bidang dan kedua versi pesan]
    C --> D[Seleksi dan normalisasi Task 04]
    D --> E[Scan dan masking teks bersih]
    C --> F[Rekonsiliasi per bidang atau posisi]
    E --> F
    F --> G[Metadata dan statistik]
    E --> H[Proyeksi teks tersamarkan]
    D --> I[Fakta dan teks internal]
```

Pemrosesan dilakukan per bidang atau per entri. Untuk jurnal, kedua versi diperiksa sebelum _select. change_data diperiksa sebagai JSON sumber saja. Proyeksi akhir juga memeriksa apakah nilai yang sudah dikenali muncul kembali tanpa label di teks lain, misalnya sebagai teks suatu tautan.

## 7. Cakupan deteksi raw

| Sumber | Perilaku |
|---|---|
| ticket.title, description, pending_reason | Baca string yang tersedia termasuk markup |
| details.solution | Sama, dengan penanganan detail kosong atau hilang |
| details.change_data | Telusuri nilai tekstual dalam objek dan array secara iteratif. Key kredensial yang dikenali dapat memberikan konteks untuk string tanpa label |
| journals.public dan journals.private | Periksa message serta message_html untuk setiap kemunculan berizin, termasuk representasi yang kelak tidak dipilih |
| HTML | Decode referensi karakter dan spasi nonbreaking dalam salinan pemeriksaan. Pindai teks serta atribut termasuk tujuan tautan dan query URL tanpa merender atau mengikuti URL |

Pola mencakup assignment password dan password database, URI koneksi tertentu, AWS access key dan secret access key, API key, Bearer, token, blok private key dan parameter URL yang dikenali. Tidak ada eksekusi script, pengunduhan gambar, lampiran atau akses iTop.

Coverage mencatat status kedua jurnal, jumlah string nonkosong yang dipindai per grup (scanned), string kosong (empty), nilai null atau absen (unavailable), tipe tidak didukung (unsupported) dan normalized_fields_scanned. Container JSON digunakan untuk traversal. Penghitung tidak memberi inventaris lengkap semua container. Grup tanpa kejadian dapat tidak muncul di peta hitungan. Status jurnal menentukan apakah grup dapat diakses. Tidak ada hitungan atau referensi isi jurnal yang ditolak.

## 8. Cakupan deteksi setelah normalisasi

Pemeriksaan ulang berlaku untuk judul, deskripsi, pending_reason, solusi dan representasi terpilih tiap pesan. Misalnya `Pass<b>word</b>: contoh-tidak-aktif` menghasilkan `Password: [REDACTED_PASSWORD]` pada proyeksi tersamarkan dan tahap NORMALIZED. Teks perubahan JSON tidak disalin ke proyeksi ini.

## 9. Strategi rekonsiliasi

Unit pencocokan adalah satu bidang tiket, satu jalur nilai JSON atau satu pasangan jenis jurnal dan posisi sumber. Posisi dimulai dari nol dan hanya berlaku pada snapshot asal.

1. Buat penghitung sementara per representasi berdasarkan jenis pola dan nilai yang cocok persis. Label assignment dipisahkan dari nilai. Entitas HTML diperiksa setelah decoding.
2. Pasangkan kemunculan menurut urutan untuk setiap kombinasi jenis dan nilai. Dua kemunculan plain, satu HTML dan dua hasil normalisasi untuk nilai sama menghasilkan dua kemunculan logis. Dengan demikian jumlah per kombinasi merupakan maksimum di antara representasi.
3. Tandai RAW jika hanya ditemukan sebelum normalisasi, NORMALIZED jika hanya sesudah, dan BOTH jika ada di kedua tahap. Gabungkan metadata yang memiliki lokasi, tipe, tahap dan referensi sama dengan menambah occurrences.
4. Nilai berbeda tetap dihitung terpisah meskipun tipenya sama. Bila tahap kedua menemukan nilai baru dengan sumber terpilih yang juga berisi temuan raw, uncertain_match menandai potensi ketidakcocokan pada tipe terkait. Misalnya nilai yang terpotong markup dapat menghasilkan dua kandidat. Keduanya dipertahankan.

Pencocokan tidak membandingkan jurnal satu dengan yang lain. Dua posisi identik tetap dua kejadian. Satu nilai yang identik pada dua representasi dalam satu entri dapat memiliki maksud berbeda. Tanpa ID atau pemetaan karakter yang stabil, kesamaan tersebut tetap sebuah asumsi. Flag ketidakpastian bersifat indikatif.

## 10. Contoh metadata deteksi

Satu kredensial sintetis di message dan message_html entri privat ketiga menghasilkan satu item berikut. Kedua referensi berasal dari sumber berizin.

```json
{
  "type": "DATABASE_PASSWORD",
  "source_field": "message",
  "journal_kind": "private",
  "source_position": 2,
  "occurrences": 1,
  "masked_evidence": "DATABASE_PASSWORD: [REDACTED_PASSWORD]",
  "detection_stage": "BOTH",
  "source_references": [
    "journals.private.entries[2].message",
    "journals.private.entries[2].message_html"
  ],
  "uncertain_match": false
}
```

Bukti menggunakan label tetap tanpa potongan teks sekitar. Jalur JSON menggunakan nama bidang yang diizinkan, indeks array `[i]` dan posisi anggota objek `{i}` untuk key bebas. Contoh `details.change_data.steps[2]{1}{0}` tidak menyebarkan key arbitrer. Urutan hanya valid untuk objek snapshot tersebut.

sensitive_data_detected bernilai false jika tidak ada pola yang didukung ditemukan di sumber yang sempat diperiksa. Selalu baca coverage bersama indikator ini.

## 11. Antarmuka dan contoh teks tersamarkan

```python
from datetime import UTC, datetime
from app.audit.processing import (
    build_masked_normalized_text,
    process_ticket_snapshot,
)

processed = process_ticket_snapshot(
    snapshot=snapshot,
    evaluation_time=datetime(2026, 10, 15, 8, tzinfo=UTC),
)
masked = build_masked_normalized_text(processed)
text_payload = masked.model_dump_json()
detection_payload = processed.sensitive_data.model_dump_json()
```

Contoh elemen masked.private_journals untuk bukti di atas.

```json
{
  "journal_kind": "private",
  "source_position": 2,
  "text_source": "MESSAGE",
  "text": "Database Password: [REDACTED_PASSWORD]"
}
```

Empat batas data perlu dijaga.

| Objek | Pemakaian |
|---|---|
| snapshot | Sumber asli berizin |
| processed.normalized | Teks internal yang masih sensitif |
| build_masked_normalized_text(processed) | Proyeksi judul, deskripsi, alasan pending, solusi dan pesan yang sudah dimasking |
| processed.sensitive_data | Metadata deskriptif dengan bukti dan cakupan |

**Jangan mengekspor processed.model_dump_json() sebagai payload penyimpanan.** Kontrak internal tetap mendukung round trip dan menyertakan normalized. Helper hanya mengekspor proyeksi yang diizinkan. Isi pesan tersamarkan bisa tetap bersifat privat. Otorisasi tetap diperlukan.

## 12. Statistik pemrosesan

| Sifat | Field normalization_stats |
|---|---|
| Semua kecocokan awal di seluruh representasi | raw_sensitive_detections |
| Kecocokan pada teks bersih terpilih | normalized_sensitive_detections |
| Jumlah logis setelah pencocokan, sama dengan sensitive_data.total_occurrences | reconciled_sensitive_occurrences |
| Jumlah penggantian pada proyeksi akhir, termasuk salinan literal | sensitive_patterns_masked |

| Kasus sintetis | Raw | Normalized | Rekonsiliasi | Penggantian |
|---|---:|---:|---:|---:|
| Password sama pada kedua versi pesan | 2 | 1 | 1 | 1 |
| Password di disclaimer yang dibuang | 1 | 0 | 1 | 0 |
| Nama field terpisah tag | 0 | 1 | 1 | 1 |
| Nilai berbeda pada dua versi | 2 | 1 | 2 | 1 |
| Teks tautan mengulang token pada href | 1 | 0 | 1 | 1 |

Statistik karakter Task 04 tetap membandingkan satu representasi terpilih dengan teks bersih sebelum masking.

## 13. Perbandingan performa

Median 20 pemanggilan process_ticket_snapshot setelah satu pemanasan menggunakan perf_counter_ns. Input sudah dirakit dengan sample dan NOW dari test_audit_processing. Pengukuran mencakup pembuatan proyeksi tersamarkan, tanpa pembacaan database atau serialisasi. Angka Task 04 berasal dari pengukuran historis dengan metode sama, tanpa menjalankan kedua versi secara berselang-seling.

| Fixture | Entri | Task 04 | Task 04.1 | Tambahan | Kenaikan |
|---|---:|---:|---:|---:|---:|
| pending | 10 | 0,411 ms | 0,644 ms | 0,233 ms | 56,7% |
| event | 402 | 7,024 ms | 10,180 ms | 3,156 ms | 44,9% |

Biaya tambahan mencakup pemeriksaan representasi raw, statistik dan objek pesan tersamarkan. Tidak ada perbandingan berpasangan antarentri. Ketika ada deteksi, struktur prefiks sementara dipakai untuk mencari salinan literal. Biaya bisa naik untuk nilai sangat panjang atau banyak prefiks yang sama. Fixture ini tidak mengukur beban produksi atau kasus ekstrem dengan banyak rahasia.

## 14. Cakupan tes otomatis

| Skenario | Pemeriksaan |
|---|---|
| 1–10 | Semua bidang tiket, JSON bertingkat dan key sensitif, tanda tangan, disclaimer, href, HTML alternatif, privat dan entitas |
| 11–18 | Dua representasi, dua tahap, duplikat, nilai berbeda, sumber terpisah, markup terpecah dan ketidakpastian |
| 19–27 | Metadata, proyeksi, exception, guard sebelum baca privat, snapshot dan normalized tetap utuh, posisi, identitas teknis |
| 28–35 | Regresi, 402 entri, pengulangan, JSON, koneksi DB dan jaringan diblokir dalam tes pemrosesan, sumber kosong/hilang, akses ditolak dan UNKNOWN |

Tes baru memakai fixture sintetis Task 02 dan helper perakitan Task 04. Tidak ada data pelanggan.

## 15. Hasil tes aktual

Perintah dari folder backend dengan PowerShell. Runner penuh dipanggil melalui pembungkus Python sementara yang menginisialisasi PostgreSQL 19 khusus uji di loopback pada port temporer, mengatur DATABASE_URL khusus proses uji, lalu menghentikan server. Jalankan perintah runner terakhir hanya di lingkungan terisolasi sejenis.

```powershell
$env:PYTHONPATH='tests'
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_audit_detection.py'
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_audit_*.py'
.\.venv\Scripts\ruff.exe check --no-cache app/audit/detection.py app/audit/masking.py app/audit/processed.py app/audit/processing.py tests/test_audit_detection.py
.\.venv\Scripts\python.exe scripts/test_env.py
```

| Kelompok | Lulus | Gagal/error | Dilewati | Tidak dijalankan |
|---|---:|---:|---:|---:|
| Regresi sebelum Task 04.1 | 85 | 0 | 0 | 0 |
| Task 04.1 | 15 | 0 | 0 | 0 |
| Total | **100** | **0** | **0** | **0** |

Tes baru terpisah lulus 15/15. Subset test_audit_* lulus 44/44. Suite penuh lulus 100/100 dalam 15,359 detik menurut unittest. Subset tidak ditambahkan dua kali. Ruff lulus pada lima file Python terkait. Pada iterasi awal satu tes gagal karena spasi HTML setelah decoding. Konversi nonbreaking space di tahap raw memperbaikinya tanpa mengubah ekspektasi tes.

## 16. Regresi existing

Seluruh 85 tes lama tetap lulus tanpa perubahan assertion. Runner mencetak warning deprecation Starlette/TestClient dan pesan kegagalan REST dari skenario negatif yang sudah ada. Database disposable dihapus dan server sementara dihentikan. Tidak ada perubahan hak akses atau skema database aplikasi.

## 17. Keterbatasan

- Regex mendeteksi format tertentu. Nilai terenkode berlapis, markup rusak, atribut yang memerlukan korelasi antarelemen, sintaks kutip kompleks atau kredensial tanpa konteks bisa lolos.
- Representasi yang tidak dipilih dan change_data hanya mendapat pemeriksaan raw. Pola yang baru terlihat setelah menggabungkan tag pada sumber tersebut dapat terlewat.
- Pencocokan berdasarkan nilai identik dapat menggabungkan konteks berbeda di dalam satu entri atau menghitung dua kandidat ketika format nilai berubah. Masking literal juga dapat menyamarkan teks biasa yang kebetulan sama dengan suatu rahasia pendek.
- Nilai sementara berada di memori Python tanpa jaminan penghapusan memori secara fisik. Tidak ada pseudonimisasi. Nama, IP dan rincian privat lain dapat tetap terlihat.
- Bukti dan hasil berlaku untuk snapshot yang diberikan. Tidak ada klaim kelengkapan upstream, pemindaian attachment, keputusan policy atau penilaian severity.

## 18. Rekomendasi untuk Task 05

Gunakan kontrak ekspor eksplisit MaskedNormalized bersama metadata versi, cakupan dan hak baca. Uji bahwa jalur penyimpanan menolak objek internal lengkap, dan periksa kembali hak privat saat hasil dipakai ulang. Tetapkan retensi serta versi input sebelum memakai ulang fakta. Fingerprint, persistensi dan pekerjaan latar belum diimplementasikan.

## 19. Checklist penerimaan

- [x] Deteksi raw dilakukan sebelum seleksi dan penghapusan konten.
- [x] Deteksi kedua berjalan sesudah normalisasi.
- [x] Rekonsiliasi mempertahankan nilai berbeda, pengulangan, posisi dan ketidakpastian.
- [x] Metadata memiliki tahap, referensi, cakupan dan bukti tanpa nilai kredensial asli.
- [x] Tersedia proyeksi tersamarkan terpisah tanpa mutasi snapshot atau normalized.
- [x] Statistik membedakan empat hitungan dan benchmark lokal dilaporkan.
- [x] Seluruh 100 tes lulus termasuk 85 regresi. Tidak ada akses iTop live atau layanan AI.
- [x] Perubahan hanya mencakup Task 04.1.

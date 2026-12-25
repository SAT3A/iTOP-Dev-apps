# Task 05.T.2 — Compact LLM Input Builder

Laporan teknis dan panduan inspeksi • Cabang `remake-backend`

## 1. Ringkasan eksekutif

Builder menyiapkan kandidat masukan AI dari satu hasil Task 05 yang sudah diotorisasi dan dimasking. Dalam uji sintetis, 402 entri publik menghasilkan tiga definisi teks dengan frekuensi 399, 2 dan 1. Bersama lima entri privat, seluruh 407 kejadian masih bisa ditelusuri. JSON kandidat menyusut 99,59% pada kasus ini. Pada kasus 402 pesan unik, ukuran tetap sama karena builder memilih format inline. Pengukuran ini berlaku untuk fixture lokal. Tidak ada tiket development yang dibuka atau data yang dikirim ke penyedia AI.

## 2. Keputusan arsitektur

```mermaid
flowchart TD
  CLI[Inspector dan JWT tersembunyi] --> S[Task 05 verifikasi akses dan reuse]
  S --> V[Validasi TicketFactResult dan StoragePayload]
  V --> T[Proyeksi field tiket yang diizinkan]
  T --> P[Proses publik dan privat secara terpisah]
  P --> C[Opsional bersihkan footer dan cek kutipan]
  C --> G[Kelompokkan teks persis dan bandingkan byte]
  G --> A[CandidatePayload]
  G --> E[EvidenceMap internal]
  G --> M[CompactStats internal]
```

Builder murni di memori. Tidak ada kueri tambahan, pembacaan snapshot, ekstraksi ulang, penyimpanan proyeksi, atau inferensi. Versi proyeksi 1.0 berdiri sendiri. Pengelompokan memakai kamus dengan biaya rata-rata linear terhadap jumlah entri dan panjang teks. Validasi ulang dan pengukuran JSON memerlukan beberapa lintasan dan alokasi sementara.

## 3. File baru

- `backend/app/audit/compact.py` menjalankan validasi, proyeksi, pemetaan, pengukuran dan resolusi ID.
- `backend/app/audit/compact_schemas.py` mendefinisikan tiga kontrak keluaran Pydantic.
- `backend/app/audit/compact_cleanup.py` mengenali footer dan batas kutipan.
- `backend/tests/compact_fixtures.py`, `backend/tests/test_compact.py`, `backend/tests/benchmark_compact.py` memuat data sintetis, tes dan pengukuran.
- `docs/task-05-t-2-compact-llm-input-builder.md` memuat laporan lengkap ini.

## 4. File yang diubah

`backend/scripts/inspect_ticket_facts.py` mendapat tiga pilihan tampilan dan empat opsi proyeksi. File ini sudah ada di working tree dalam keadaan untracked. Tidak ada perubahan pada autentikasi, inventory, sinkronisasi, normalisasi, deteksi, fingerprint, skema atau migrasi.

## 5. Antarmuka Python

```python
from datetime import UTC, datetime
from app.audit.reuse import get_or_process_ticket_facts
from app.audit.compact import build_compact_input, resolve_message

facts = get_or_process_ticket_facts(
    ticket_id, access_token=token, evaluation_time=datetime.now(UTC)
)
compact = build_compact_input(
    facts, include_chronology=False, cleanup=False,
    omit_quotes=False, force_grouped=False,
)
request_scope = compact.evidence.scope
candidate = compact.payload.model_dump_json()
# Jika PUB-001 tercantum di hasil permintaan ini
group = resolve_message(compact, "PUB-001", scope=request_scope)
```

Simpan konteks permintaan di sisi server selama dibutuhkan. Hanya `compact.payload` yang menjadi kandidat masukan. Hindari meneruskan seluruh `CompactTicketInput`. Semua opsi default mati. Pengelompokan persis dan pemilihan format otomatis selalu berjalan.

## 6. Skema payload

`ticket` berisi kelas, status, judul, deskripsi, alasan pending dan solusi. `journals.public` dan `journals.private` menyimpan status ketersediaan. Jika dapat dibaca, setiap bagian juga memuat mode, jumlah entri, jumlah entri berteks setelah proyeksi, jumlah teks unik dan pesan. Array urutan bersifat opsional. ID artefak, fingerprint, statistik internal, identitas penulis dan indeks deteksi tidak ikut dalam kandidat. Teks bebas tetap bisa menyebut identitas.

Contoh lengkap pada lampiran dihasilkan dari fixture sintetis `result(["A", "B", "A", "C", "A"], [])` dengan `force_grouped=True` dan `include_chronology=True`.

## 7. Hasil pengelompokan persis

Kesamaan menggunakan string masked akhir dengan kapitalisasi, angka, tanda baca dan spasi yang tersisa. ID mengikuti kemunculan pertama per jenis jurnal. `PUB-001` dan `PRV-001` tetap terpisah walaupun teks sama. Perbedaan IP, HTTP, perintah, waktu, persetujuan, penolakan dan ID resource diuji. Dalam contoh, A merujuk posisi 0, 2, 4. Dua kredensial sintetis berbeda pada posisi 19 dan 20 dapat menghasilkan teks masked yang sama. Dua referensi deteksinya tetap terpisah.

Mode `grouped` mengirim satu definisi per teks beserta frekuensi. Jika biaya byte lebih tinggi, mode `inline` mengirim satu pasangan ID dan teks per kejadian berteks, dengan ID sama untuk teks sama. Jika seri, grouped menang. Pilihan berlaku per jurnal setelah opsi pembersihan. `--force-grouped` memaksa definisi unik walaupun lebih besar.

## 8. Strategi bukti

`scope` mengikat UUID artefak, versi proyeksi dan keempat opsi. Resolver menolak scope berbeda dan ID tidak dikenal. ID sendiri bisa muncul kembali di artefak lain. Gunakan hasil dan scope asli yang disimpan backend untuk permintaan itu. Posisi dan indeks deteksi dimulai dari nol. Untuk setiap jenis jurnal, gabungkan `messages[*].occurrences` dengan `without_text` lalu urutkan berdasarkan `source_position` untuk memulihkan urutan. `text_source` menunjuk representasi yang dipilih. `detection_indices` menunjuk array deteksi Task 05 pada artefak itu. `ticket_cleanup` mencatat pasangan jumlah tanda tangan dan disclaimer per field. Peta tidak memuat isi pesan.

## 9. Urutan dan waktu

`source_order` mempertahankan urutan array, termasuk ID null jika teks tidak tersedia. Timestamp berasal dari fakta pertama atau terakhir yang memiliki satu referensi eksplisit ke posisi jurnal tersebut. `timestamp_references` menyimpan jalurnya. Waktu lain tetap null, termasuk kasus waktu sama tanpa referensi tersendiri. Urutan array tidak menjamin urutan waktu. Tidak ada kueri untuk mengisi kekosongan.

## 10. Entri kosong dan gambar

`empty_reasons` menyimpan angka gabungan yang diizinkan untuk sumber kosong, gambar, lampiran, markup, kosong setelah normalisasi dan tidak diketahui. Task 05 tidak menyimpan hubungan alasan tersebut dengan posisi. `NO_STORED_TEXT` menandai posisi tanpa teks. `FOOTER_ONLY` dan `VERIFIED_QUOTE` menandai teks yang habis pada proyeksi. Contoh 54 privat mempertahankan 26 posisi berteks dan 28 tanpa teks. Total gambar pada fixture adalah 28. Tidak ada label gambar yang ditebak per posisi, OCR, unduhan, atau keputusan kepatuhan.

## 11. Pembersihan footer

`--cleanup` hanya memeriksa deskripsi, solusi dan pesan masked. Pola tanda tangan memerlukan salam, nama, jabatan, perusahaan, lalu sedikitnya dua kontak termasuk telepon atau faks. Alamat dan baris kosong di antaranya diizinkan. Pola legal mencocokkan satu baris penuh dalam bahasa Inggris atau Indonesia termasuk tanda kutip tipografis. Salam saja tidak cukup. Tes menjaga instruksi setelah tanda tangan, log, persetujuan, bagian pending dan penanggung jawab. Pada fixture footer, satu blok tanda tangan dan dua disclaimer hilang.

## 12. Kutipan terverifikasi

`--omit-quotes` mengenali header Inggris dan Indonesia serta awalan > berulang. Hanya blok akhir yang setelah pelepasan format kutipan cocok persis dengan field tiket atau pesan nonkandidat di jurnal sejenis yang dapat dihilangkan. Header dipertahankan. Pesan kandidat tidak dapat menjadi acuan sehingga referensi melingkar dihindari. `quoted_from` menyimpan ID acuan atau jalur field untuk setiap penghilangan terverifikasi. Rantai bertingkat, balasan tersisip dan permintaan unik dipertahankan saat kecocokan tidak terbukti. Fixture percakapan panjang menghilangkan 30 salinan terverifikasi dan mempertahankan pesan acuannya.

## 13. Otorisasi dan privasi

CLI memanggil layanan Task 05 dengan JWT tersembunyi setiap iterasi. Builder mewajibkan tipe hasil konkret, versi yang didukung dan validasi ulang JSON ketat atas StoragePayload. Pemanggil internal wajib memperoleh hasil baru untuk identitas aktif. Objek Python tidak membuktikan izin terkini. Jangan membagikan hasil lintas pengguna.

| Kondisi | Keluaran |
|---|---|
| AVAILABLE | Teks masked, jumlah dan bukti yang diizinkan |
| EMPTY | Jumlah nol terkonfirmasi |
| ACCESS_DENIED, MISSING, UNKNOWN, NOT_APPLICABLE | Hanya status jenis jurnal itu, tanpa jumlah atau bukti |

Total hanya menghitung entri yang dapat dibaca. Ukuran JSON mencakup label status. Masking berbasis pola tidak menjamin bebas rahasia atau informasi pribadi. Kandidat perlu tinjauan izin pengiriman terpisah. Tidak ada pseudonimisasi.

## 14. Hasil tes otomatis

Tes terarah awal meluluskan 16 tes dan melewati satu tes CLI yang membutuhkan database sementara. Tes tersebut kemudian dijalankan dan lulus dalam regresi lengkap. Skenario meliputi pengelompokan, validasi ID dan scope, perbedaan teknis, masking, ketersediaan, kutipan, footer, urutan, data kosong, ukuran JSON, fallback, determinisme, input tidak berubah dan penjagaan terhadap koneksi atau preprocessing tambahan. Tes integrasi menjalankan tiga view dengan akses berbeda dan memeriksa dua artefak terpisah. Ruff lulus pada tujuh file Python terkait.

## 15. Regresi PostgreSQL sementara

| Kelompok | Lulus | Gagal | Dilewati | Tidak dijalankan |
|---|---:|---:|---:|---:|
| Lama | 142 | 0 | 0 | 0 |
| Baru | 17 | 0 | 0 | 0 |
| Total | 159 | 0 | 0 | 0 |

unittest mencatat 105,572 detik. Wrapper membuat database sementara, menjalankan tes lalu menghapusnya dan menghentikan server. Terdapat peringatan deprecasi TestClient dan Alembic serta log kegagalan sinkronisasi dari skenario negatif. Semua assertion lama dipertahankan.

```powershell
Set-Location backend
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_compact.py'
.\.venv\Scripts\python.exe -B scripts/demo_ticket_facts.py --regression
.\.venv\Scripts\ruff.exe check --no-cache app/audit/compact.py app/audit/compact_cleanup.py app/audit/compact_schemas.py tests/test_compact.py tests/compact_fixtures.py tests/benchmark_compact.py scripts/inspect_ticket_facts.py
```

## 16. Benchmark lokal

Jalankan dari backend dengan `.\.venv\Scripts\python.exe -B tests/benchmark_compact.py`. Setiap fixture disiapkan sebelum pengukuran. Tiga pemanasan dan 40 sampel per kasus memakai perf_counter_ns. Median dan p95 (urutan ke-38 dari 40) mencakup validasi, pengelompokan, pemetaan dan perhitungan ukuran di builder. Pengambilan DB, preprocessing Task 05 dan cetak CLI dikecualikan. Angka dapat berubah sesuai beban mesin.

| Kasus | Entri | Unik berteks | Bukti | Peta byte | Median ms | p95 ms |
|---|---:|---:|---:|---:|---:|---:|
| small | 2 | 2 | 2 | 1173 | 1.034 | 1.461 |
| ten | 10 | 1 | 10 | 2301 | 1.371 | 1.717 |
| unique25 | 25 | 25 | 25 | 6173 | 2.101 | 2.785 |
| images | 58 | 22 | 58 | 11720 | 2.577 | 3.137 |
| repeated | 407 | 5 | 407 | 68106 | 102.915 | 338.676 |
| unique402 | 402 | 402 | 402 | 87745 | 24.048 | 28.006 |
| quoted | 31 | 31 | 31 | 7455 | 12.608 | 14.204 |
| footer | 2 | 2 | 2 | 1191 | 1.571 | 2.063 |

small memuat satu pesan per jenis. ten memuat sepuluh pengulangan. unique25 membagi 12 publik dan 13 privat. images memuat 4 publik dan 54 privat termasuk 28 tanpa teks. repeated memuat 402 publik dan 5 privat. unique402 memuat 402 pesan publik berbeda. quoted mengaktifkan penghilangan kutipan pada 30 balasan dan satu pesan awal. footer mengaktifkan cleanup untuk satu tiket dengan dua entri. Kasus lain menggunakan default. Variasi p95 pada repeated cukup besar sehingga angka ini belum cocok untuk memprediksi kapasitas produksi.

## 17. Reduksi karakter dan byte

Baseline memakai field tiket yang sama, teks masked sebelum cleanup, ID dan teks berulang per kejadian, status ketersediaan serta opsi urutan yang sama. Semua ukuran JSON menggunakan Pydantic model_dump_json tanpa indentasi, lalu UTF-8. JSON CLI berindentasi dapat lebih panjang. Persen = 100 × (awal − akhir) / awal, dengan nol untuk penyebut nol. Angka negatif berarti membesar. Ukuran peta backend terpisah. Tidak ada estimasi token atau biaya model.

| Kasus | Karakter JSON awal | Akhir | Byte awal | Akhir | Reduksi karakter % | Reduksi byte % |
|---|---:|---:|---:|---:|---:|---:|
| small | 648 | 648 | 648 | 648 | 0 | 0 |
| ten | 1179 | 648 | 1179 | 648 | 45.04 | 45.04 |
| unique25 | 1469 | 1469 | 1469 | 1469 | 0 | 0 |
| images | 1787 | 1748 | 1787 | 1748 | 2.18 | 2.18 |
| repeated | 489566 | 2019 | 489566 | 2019 | 99.59 | 99.59 |
| unique402 | 18955 | 18955 | 19759 | 19759 | 0 | 0 |
| quoted | 33697 | 3277 | 33697 | 3277 | 90.28 | 90.28 |
| footer | 1193 | 815 | 1201 | 815 | 31.68 | 32.14 |

Hitungan di bawah hanya menjumlahkan karakter judul, deskripsi, pending, solusi dan teks jurnal. Bandingkan kolom berturutan untuk memisahkan kontribusi masing-masing tahap. Kolom unik mensimulasikan grouped di kedua jenis, dan terpilih mengikuti keputusan byte. `grouping_reduction_percent` hanya mengukur teks jurnal setelah tahap kutipan terhadap teks unik. `repeats_beyond_first` menghitung kejadian berteks tambahan per kelompok. Kelompok berulang terbesar bernilai nol jika semuanya unik.

| Kasus | Masked | Setelah footer | Setelah kutipan | Unik | Terpilih |
|---|---:|---:|---:|---:|---:|
| small | 208 | 208 | 208 | 208 | 208 |
| ten | 524 | 524 | 524 | 218 | 218 |
| unique25 | 402 | 402 | 402 | 402 | 402 |
| images | 588 | 588 | 588 | 476 | 476 |
| repeated | 478268 | 478268 | 478268 | 1443 | 1443 |
| unique402 | 7712 | 7712 | 7712 | 7712 | 7712 |
| quoted | 31484 | 31484 | 1994 | 1994 | 1994 |
| footer | 727 | 368 | 368 | 368 | 368 |

## 18. Kompatibilitas penyimpanan

Versi yang diperiksa pada implementasi dan fixture adalah snapshot 1.0, processed 1.2, normalizer 1.1 dan extractor 1.0. Zona harus sesuai konfigurasi aktif, Asia/Jakarta saat pengujian. Versi tidak cocok ditolak. Tidak ada invalidasi akibat perubahan opsi kompak. Bukti harus tetap terikat pada versi artefak asal. Pembacaan melalui Task 05 dapat membuat artefak atau memperbarui observasi normal.

## 19. Batasan

- Ukuran penghematan bergantung pada panjang pesan dan rasio pengulangan. Inline mempertahankan repetisi bila lebih hemat. Builder tetap memproses semua entri.
- Timestamp terbatas, alasan pesan kosong agregat, dan teks asli yang sudah dihapus atau dimasking tidak dapat direkonstruksi dari proyeksi.
- Pembersihan sengaja sempit. Variasi lain dapat tertinggal. Jika perlu membandingkan bukti, matikan kedua opsi. Tidak ada pengujian otomatis terhadap tujuh tiket development. Temuan operator hanya menginspirasi data sintetis.
- ID bisa berubah jika konfigurasi, urutan, atau artefak berubah. Hasil yang sudah dipegang di memori tidak mendeteksi pencabutan akses dengan sendirinya.

## 20. Inspeksi manual PowerShell

Dari root repo gunakan virtual environment backend dan konfigurasi aplikasi yang sudah siap untuk Task 05. Nomor berikut adalah ID inventory internal. Jalankan sendiri bila diizinkan. Masukkan JWT aplikasi tanpa awalan Bearer saat prompt tersembunyi. Gunakan terminal privat karena teks masked dapat berisi informasi internal.

```powershell
Set-Location backend
$py = ".\.venv\Scripts\python.exe"
$cli = "scripts/inspect_ticket_facts.py"
& $py $cli --ticket-id 25985 --view compact-stats
& $py $cli --ticket-id 25985 --view compact
& $py $cli --ticket-id 25985 --view compact-evidence
& $py $cli --ticket-id 25985 --view compact --include-chronology
& $py $cli --ticket-id 25985 --view compact-stats --force-grouped
& $py $cli --ticket-id 30144 --view compact-stats --cleanup
& $py $cli --ticket-id 30144 --view compact-stats --cleanup --omit-quotes
```

stdout berisi JSON untuk tampilan yang dipilih. Informasi operasional masuk stderr. Cocokkan opsi pada ketiga tampilan dan periksa scope sebelum menelusuri bukti. Setiap eksekusi mengambil hasil Task 05 lagi sehingga data bisa berubah antarperintah. Operasi kompak di memori, tetapi CLI dapat menulis penyimpanan audit lewat Task 05.

## 21. Rekomendasi untuk Task 05.1

Pisahkan otorisasi identitas layanan dari pengguna interaktif, pertahankan mekanisme reuse Task 05, dan ukur biaya validasi ulang pada tiket besar sebelum menentukan kapasitas worker. Buat proyeksi sementara sesuai kebutuhan permintaan mendatang. Untuk integrasi AI kelak, validasi izin pengiriman, simpan scope permintaan di backend dan tolak referensi yang tidak dikenal. Belum ada implementasi worker atau integrasi AI.

## 22. Checklist penerimaan

- [x] Kandidat, bukti dan statistik terpisah dengan validasi Pydantic.
- [x] Pengelompokan persis per jenis, posisi dan deteksi tetap independen, termasuk skenario 399/2/1.
- [x] Posisi kosong terjaga, alasan agregat tidak dipaksakan ke posisi tertentu.
- [x] Cleanup dan penghilangan kutipan opsional, acuan kutipan dapat ditelusuri.
- [x] Pembatasan privat dan perilaku CLI diuji dengan identitas sintetis.
- [x] Ukuran nyata dan fallback diukur, kompatibilitas artefak dipertahankan.
- [x] Tidak ada migrasi, perubahan inventory, endpoint baru, inferensi, atau pekerjaan Task 05.1.
- [x] Seluruh 159 tes regresi lulus.

## Lampiran — JSON sintetis dari builder

### Masukan masked dari StoragePayload

```json
{
  "title": "Lab ticket R-036724",
  "description": "Synthetic lab request",
  "pending_reason": "Waiting for Demo Owner to approve the lab restart. Approval requested 2026-10-15 11:13 WIB. Next follow-up 2026-10-15 15:00 WIB. Owner: Lab Ops.",
  "solution": null,
  "public_journals": [
    {
      "journal_kind": "public",
      "source_position": 0,
      "text_source": "MESSAGE",
      "text": "A"
    },
    {
      "journal_kind": "public",
      "source_position": 1,
      "text_source": "MESSAGE",
      "text": "B"
    },
    {
      "journal_kind": "public",
      "source_position": 2,
      "text_source": "MESSAGE",
      "text": "A"
    },
    {
      "journal_kind": "public",
      "source_position": 3,
      "text_source": "MESSAGE",
      "text": "C"
    },
    {
      "journal_kind": "public",
      "source_position": 4,
      "text_source": "MESSAGE",
      "text": "A"
    }
  ],
  "private_journals": []
}
```

### Kandidat AI

```json
{
  "ticket": {
    "ticket_class": "UserRequest",
    "status": "pending",
    "title": "Lab ticket R-036724",
    "description": "Synthetic lab request",
    "pending_reason": "Waiting for Demo Owner to approve the lab restart. Approval requested 2026-10-15 11:13 WIB. Next follow-up 2026-10-15 15:00 WIB. Owner: Lab Ops.",
    "solution": null
  },
  "journals": {
    "public": {
      "availability": "AVAILABLE",
      "mode": "grouped",
      "total_entries": 5,
      "text_entries": 5,
      "unique_text_count": 3,
      "messages": [
        {
          "id": "PUB-001",
          "text": "A",
          "occurrences": 3
        },
        {
          "id": "PUB-002",
          "text": "B",
          "occurrences": 1
        },
        {
          "id": "PUB-003",
          "text": "C",
          "occurrences": 1
        }
      ],
      "source_order": [
        {
          "id": "PUB-001",
          "timestamp": "2026-10-15T04:14:17Z"
        },
        {
          "id": "PUB-002",
          "timestamp": null
        },
        {
          "id": "PUB-001",
          "timestamp": null
        },
        {
          "id": "PUB-003",
          "timestamp": null
        },
        {
          "id": "PUB-001",
          "timestamp": "2026-10-15T04:18:17Z"
        }
      ]
    },
    "private": {
      "availability": "EMPTY",
      "mode": "grouped",
      "total_entries": 0,
      "text_entries": 0,
      "unique_text_count": 0,
      "messages": [],
      "source_order": []
    }
  }
}
```

### Peta bukti internal

```json
{
  "scope": {
    "artifact_id": "00000000-0000-0000-0000-000000000001",
    "compaction_version": "1.0",
    "cleanup": false,
    "omit_quotes": false,
    "include_chronology": true,
    "force_grouped": true
  },
  "messages": {
    "PUB-001": {
      "journal_kind": "public",
      "occurrences": [
        {
          "source_position": 0,
          "text_source": "MESSAGE",
          "timestamp": "2026-10-15T04:14:17Z",
          "detection_indices": [],
          "omitted": null,
          "quoted_from": null,
          "signature_blocks": 0,
          "disclaimer_blocks": 0
        },
        {
          "source_position": 2,
          "text_source": "MESSAGE",
          "timestamp": null,
          "detection_indices": [],
          "omitted": null,
          "quoted_from": null,
          "signature_blocks": 0,
          "disclaimer_blocks": 0
        },
        {
          "source_position": 4,
          "text_source": "MESSAGE",
          "timestamp": "2026-10-15T04:18:17Z",
          "detection_indices": [],
          "omitted": null,
          "quoted_from": null,
          "signature_blocks": 0,
          "disclaimer_blocks": 0
        }
      ]
    },
    "PUB-002": {
      "journal_kind": "public",
      "occurrences": [
        {
          "source_position": 1,
          "text_source": "MESSAGE",
          "timestamp": null,
          "detection_indices": [],
          "omitted": null,
          "quoted_from": null,
          "signature_blocks": 0,
          "disclaimer_blocks": 0
        }
      ]
    },
    "PUB-003": {
      "journal_kind": "public",
      "occurrences": [
        {
          "source_position": 3,
          "text_source": "MESSAGE",
          "timestamp": null,
          "detection_indices": [],
          "omitted": null,
          "quoted_from": null,
          "signature_blocks": 0,
          "disclaimer_blocks": 0
        }
      ]
    }
  },
  "without_text": {
    "public": [],
    "private": []
  },
  "ticket_cleanup": {},
  "empty_reasons": {
    "empty_source_messages": 0,
    "image_only_messages": 0,
    "markup_only_messages": 0,
    "attachment_only_messages": 0,
    "empty_after_normalization_messages": 0,
    "unknown_empty_messages": 0
  },
  "timestamp_references": {
    "first_public_message_at": "journals.public.entries[0].date",
    "last_public_message_at": "journals.public.entries[4].date"
  }
}
```

### Statistik proyeksi

```json
{
  "compaction_version": "1.0",
  "journals": {
    "public": {
      "mode": "grouped",
      "total_entries": 5,
      "original_text_entries": 5,
      "empty_entries": 0,
      "projected_text_entries": 5,
      "unique_text_count": 3,
      "repeats_beyond_first": 2,
      "largest_repeated_group": 3,
      "original_chars": 5,
      "after_cleanup_chars": 5,
      "after_quotes_chars": 5,
      "after_grouping_chars": 3,
      "signature_blocks_removed": 0,
      "disclaimer_blocks_removed": 0,
      "verified_quotes_omitted": 0
    },
    "private": {
      "mode": "grouped",
      "total_entries": 0,
      "original_text_entries": 0,
      "empty_entries": 0,
      "projected_text_entries": 0,
      "unique_text_count": 0,
      "repeats_beyond_first": 0,
      "largest_repeated_group": 0,
      "original_chars": 0,
      "after_cleanup_chars": 0,
      "after_quotes_chars": 0,
      "after_grouping_chars": 0,
      "signature_blocks_removed": 0,
      "disclaimer_blocks_removed": 0,
      "verified_quotes_omitted": 0
    }
  },
  "authorized_entries": 5,
  "original_text_entries": 5,
  "empty_entries": 0,
  "empty_reasons": {
    "empty_source_messages": 0,
    "image_only_messages": 0,
    "markup_only_messages": 0,
    "attachment_only_messages": 0,
    "empty_after_normalization_messages": 0,
    "unknown_empty_messages": 0
  },
  "unique_text_count": 3,
  "repeats_beyond_first": 2,
  "largest_repeated_group": 3,
  "original_chars": 189,
  "after_cleanup_chars": 189,
  "after_quotes_chars": 189,
  "after_grouping_chars": 187,
  "projected_chars": 187,
  "grouping_reduction_percent": 40,
  "signature_blocks_removed": 0,
  "disclaimer_blocks_removed": 0,
  "verified_quotes_omitted": 0,
  "baseline": {
    "characters": 948,
    "utf8_bytes": 948
  },
  "grouped": {
    "characters": 942,
    "utf8_bytes": 942
  },
  "compact": {
    "characters": 942,
    "utf8_bytes": 942
  },
  "mapping": {
    "characters": 1588,
    "utf8_bytes": 1588
  },
  "serialized_character_reduction_percent": 0.63,
  "serialized_byte_reduction_percent": 0.63,
  "evidence_occurrences": 5
}
```

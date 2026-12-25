# Laporan akhir Task 04 — Normalisasi data dan ekstraksi fakta deterministik

## 1. Ringkasan eksekutif

Komponen internal mengolah satu TicketSnapshot yang sudah diotorisasi menjadi ProcessedTicket. Seluruh 85 tes lulus, termasuk 29 tes baru. Fixture 402 entri tetap utuh. Hasil menyajikan fakta dan bukti tanpa mengambil keputusan audit. Task 05 belum dimulai.

## 2. Keputusan arsitektur

Pemrosesan berlangsung di memori setelah transaksi pembacaan Task 03 berakhir. Model Pydantic terpisah menjaga snapshot sumber tetap utuh. Kontrak kelas memakai CLASS_FIELDS dan applicable_detail_fields. Zona dimuat saat startup. Hasil bergantung pada snapshot, konfigurasi, versi dan waktu evaluasi eksplisit. Tidak ada endpoint, akses jaringan, kueri tambahan, dependensi baru atau perubahan skema.

## 3. File baru

| File | Peran |
|---|---|
| backend/app/audit/processing.py | Orkestrasi, pemilihan sumber dan statistik |
| backend/app/audit/normalization.py | Parsing HTML, spasi dan footer |
| backend/app/audit/masking.py | Masking serta bukti tersamarkan |
| backend/app/audit/facts.py | Fakta dan kalkulasi waktu |
| backend/app/audit/processed.py | Skema keluaran |
| backend/tests/test_audit_text.py | Tes teks dan masking |
| backend/tests/test_audit_processing.py | Tes fakta, waktu, akses dan integritas |
| docs/task-04-data-normalization-and-facts.md | Kontrak teknis, contoh lengkap dan penggunaan |
| docs/task-04-final-report.md | Laporan ini |

## 4. File lama yang diubah

Hanya backend/.env.example mendapat baris ITOP_SOURCE_TIMEZONE=Asia/Jakarta untuk Task 04. File tersebut sudah memiliki perubahan lokal sebelumnya. Konfigurasi rahasia, source Task 03, sinkronisasi, autentikasi dan tes lama tetap utuh. Tidak ada staging, commit atau push.

## 5. Antarmuka internal

```python
from datetime import UTC, datetime
from app.audit.processing import process_ticket_snapshot
from app.audit.facts import calculate_temporal_facts
from app.audit.masking import mask_sensitive

result = process_ticket_snapshot(
    snapshot=snapshot,
    evaluation_time=datetime(2026, 10, 15, 8, tzinfo=UTC),
)
later = calculate_temporal_facts(
    result.facts, datetime(2026, 10, 15, 9, tzinfo=UTC)
)
masked = mask_sensitive(result.normalized.title, "ticket.title")
```

Pemanggil harus mendapatkan snapshot dari Task 03 sesuai izin pengguna. ProcessedTicket menyediakan metadata, normalized, facts, temporal, normalization_stats dan sensitive_data. Versi skema, normalizer dan extractor masing-masing 1.0.

## 6. Strategi normalisasi teks

HTMLParser mengekstrak teks terlihat, memisahkan paragraf, daftar dan tabel, mempertahankan teks tautan dan blok teknis serta mengabaikan gambar, script dan style. Spasi prosa dan baris kosong dirapikan. Penutup email Inggris/Indonesia memerlukan bukti tambahan seperti identitas beserta kontak atau disclaimer. Batas ambigu dipertahankan.

Judul, deskripsi, alasan pending, solusi dan pesan jurnal diproses. Pemilihan mendahulukan message yang berisi teks, dilanjutkan message_html bila perlu. Jika keduanya kosong, sumber ditandai EMPTY. Posisi, duplikat dan urutan tidak berubah.

## 7. Strategi masking data sensitif

mask_sensitive menghasilkan teks terpisah. Deteksi mencakup password, kredensial database dan AWS, API key, token Bearer, blok private key serta parameter URL tertentu. Setiap kelompok deteksi memuat jenis, bidang, jenis jurnal, posisi, jumlah dan label bukti dengan placeholder. Contoh bukti sintetis adalah `DATABASE_PASSWORD: [REDACTED_PASSWORD]`. Metadata tidak menyertakan nilai asli atau teks tetangga. Tidak ada pseudonimisasi atau penentuan tingkat pelanggaran.

**Batas keamanan** — normalized dan hasil serialisasi penuh tetap sensitif. Pemindaian hanya mencakup teks bersih yang dipilih. Format baru, nilai terenkode dan rahasia terpecah dapat lolos. Hasil tidak boleh langsung dikirim ke layanan eksternal.

## 8. Penanganan zona waktu

ITOP_SOURCE_TIMEZONE default Asia/Jakarta mengikuti konfigurasi startup. ZoneInfo menolak nama zona tidak valid. Waktu tanpa offset ditafsirkan sesuai zona sumber. Waktu aware dipertahankan instannya lalu direpresentasikan di UTC. evaluation_time tanpa zona ditolak. Timestamp jurnal asli tersedia di setiap pesan. Data hilang dan rusak dicatat terpisah.

## 9. Inventaris fakta deterministik

| Grup | Fakta |
|---|---|
| ticket | Kelas, kedua status, prioritas, organisasi, tim, agen, keberadaan penugasan dan lampiran, judul, deskripsi, alasan pending, solusi, tanggal/kode resolusi dan data change |
| journals | Jumlah per jenis dan total, pesan kosong, fallback HTML, penulis unik |
| timestamps | Waktu pembuatan, pembaruan, resolusi, penutupan, pesan pertama dan terakhir per jenis, jurnal terbaru |
| durations | Selisih pesan publik pertama, resolusi dan penutupan terhadap pembuatan |
| temporal | Umur dan inaktivitas per waktu evaluasi |

Hanya teks persis pending setelah normalisasi dan casefold yang memicu indikator placeholder. Reason terperinci tetap utuh. Problem tidak memiliki solution menurut kontrak. Tiga kelas Change memiliki change_data. Bidang tidak berlaku dan detail hilang memiliki alasan berbeda.

AVAILABLE dihitung sesuai array, EMPTY bernilai nol, NOT_APPLICABLE dikecualikan. MISSING, UNKNOWN dan ACCESS_DENIED menghasilkan hitungan null dan agregat yang bergantung padanya ikut null. Entri privat yang ditolak dilewati sebelum pemrosesan isi. ID penulis diutamakan, login menjadi alternatif. Tanpa keduanya jumlah penulis unik tidak pasti.

## 10. Pemisahan fakta statis dan temporal

Selisih pesan publik pertama, resolusi dan penutupan memakai timestamp tujuan dikurangi start_date. Umur memakai evaluation_time dikurangi start_date, inaktivitas memakai evaluation_time dikurangi last_update. Durasi dalam detik. Nilai negatif menjadi null dengan INVALID_CHRONOLOGY. calculate_temporal_facts dapat dipanggil tanpa melakukan parsing ulang. Umur terus bertambah setelah penutupan, sedangkan durasi siklus selesai tetap.

## 11. Referensi bukti

Setiap pesan membawa jenis, posisi mulai nol, waktu asli dan UTC, ID/login penulis bila tersedia, serta representasi terpilih. Indeks hanya valid di snapshot asal. facts.evidence dan temporal.evidence menyimpan jalur input. Minimum dan maksimum tanggal dicari tanpa mengurutkan array. Jika seri, kemunculan pertama dipilih. Satu tanggal yang tidak diketahui menahan klaim batas waktu jenis tersebut dan waktu terbaru gabungan.

## 12. Contoh input dan output

Fixture sintetis pending memiliki start_date 2026-10-15 11:12:41 WIB dan pesan publik paling awal 11:14:17 WIB. Ketika urutan publik dibalik, pesan tersebut berada di posisi 5. Berikut cuplikan keluaran.

```json
{
  "timestamps": {
    "created_at": "2026-10-15T04:12:41Z",
    "first_public_message_at": "2026-10-15T04:14:17Z"
  },
  "durations": {"first_public_message_delay_seconds": 96.0},
  "evidence": {
    "first_public_message_delay_seconds": [
      "ticket.start_date",
      "journals.public.entries[5].date"
    ]
  }
}
```

Selisih ini tidak menyatakan respons engineer atau hasil SLA. [Contoh JSON lengkap](task-04-data-normalization-and-facts.md#contoh-json-lengkap) telah divalidasi ulang dengan ProcessedTicket.model_validate_json dan dibandingkan dengan hasil fixture assigned.

## 13. Statistik reduksi karakter

| Fixture | Entri | Awal | Akhir | Reduksi | Fallback HTML | Pesan kosong |
|---|---:|---:|---:|---:|---:|---:|
| pending | 10 | 469 | 443 | 5,54% | 1 | 2 |
| event | 402 | 8.071 | 8.043 | 0,35% | 0 | 0 |

Satu representasi sumber per entri. Reduksi = 100 × (awal − akhir) / awal. Jika awal nol, hasil 0%. Nilai negatif diizinkan. Statistik juga mencatat bidang yang dipangkas footernya dan jumlah pola yang disamarkan. Karakter tidak mengukur token atau biaya AI.

## 14. Observasi performa

Median 20 pemanggilan lokal setelah satu pemanasan menggunakan perf_counter_ns adalah 0,411 ms untuk pending dan 7,024 ms untuk event. Pengukuran hanya meliputi process_ticket_snapshot dengan objek siap pakai. Pembuatan fixture, pengambilan database dan serialisasi tidak diukur. Tidak ada pengurutan atau kueri per entri. Ukuran hasil bertambah mengikuti jumlah pesan dan panjang teks.

## 15. Cakupan tes otomatis

| Skenario permintaan | Tes |
|---|---|
| 1–17 | TextTests meliputi HTML rusak, entitas, footer dwibahasa, kasus ambigu, operator perbandingan, whitespace dan format perintah |
| 18–23 | MaskTests dan ProcessingTests mencakup kredensial sintetis, bukti aman dan sumber utuh |
| 24–32 | TimeTests memeriksa zona, selisih 96 detik, data tak berurutan, tanggal hilang/rusak, kronologi serta perubahan jam |
| 33–43 | ProcessingTests dan TimeTests memeriksa enam kelas, ketersediaan jurnal, akses ditolak, duplikat, penulis dan agregat |
| 44–50 | Perbandingan snapshot sebelum/sesudah, pengulangan, 402 entri, JSON round trip, blokir koneksi dan jalur bukti |

Tes memakai ticket_fixtures, sync.normalize dan perakitan snapshot Task 03 dengan data sintetis. Skenario digabung dalam metode dan subtest.

## 16. Hasil tes aktual

Perintah dari backend menggunakan PowerShell. Runner penuh dijalankan melalui pembungkus sementara yang mengatur DATABASE_URL khusus klaster uji loopback PostgreSQL 19, tanpa menampilkan kredensial. Runner mengelola database disposable. Jangan arahkan runner ke database aplikasi.

```powershell
$env:PYTHONPATH='tests'
.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_audit_*.py'
# Hanya dalam lingkungan PostgreSQL uji terisolasi
.\.venv\Scripts\python.exe scripts/test_env.py -v
.\.venv\Scripts\python.exe scripts/test_env.py
.\.venv\Scripts\ruff.exe check --no-cache app/audit/normalization.py app/audit/masking.py app/audit/processed.py app/audit/facts.py app/audit/processing.py tests/test_audit_text.py tests/test_audit_processing.py
```

| Kelompok | Lulus | Gagal/error | Dilewati | Tidak dijalankan |
|---|---:|---:|---:|---:|
| Task 04 | 29 | 0 | 0 | 0 |
| Regresi lama | 56 | 0 | 0 | 0 |
| Gabungan | 85 | 0 | 0 | 0 |

Unit terpisah terakhir 0,064 detik. Suite gabungan 19,997 detik menurut unittest. Tes yang diulang dihitung sekali. Error awal pada import json di tes baru diperbaiki sebelum verifikasi akhir. Ruff lulus untuk tujuh file Python baru. Database disposable dihapus dan server sementara berhenti setelah pengujian.

## 17. Hasil regresi lama

Baseline aktual 56, termasuk dua pengujian di test_private_access.py untuk pencabutan akses dengan token sama dan prioritas environment proses. Semua tetap lulus. Angka 54 pada deskripsi tugas tertinggal dua tes. Runner memunculkan peringatan depresiasi TestClient/httpx dan log kegagalan sinkronisasi dari skenario negatif. Keduanya tidak menggagalkan suite.

## 18. Keterbatasan

- Snapshot lokal tidak memastikan kelengkapan upstream. Waktu observasi status tidak dipakai untuk menghitung durasi Pending.
- Hak akses mengikuti snapshot yang diberikan. Pencabutan izin tidak mengubah objek yang sudah terlanjur dibuat.
- Pencocokan identitas campuran ID/login bisa menghitung penulis yang sama dua kali.
- HTML kompleks, footer bebas, perintah yang tidak dikenali dan kredensial nonstandar perlu pemeriksaan tambahan. Tidak ada jaminan sanitasi menyeluruh.
- Pengukuran memakai data sintetis lokal. Tidak ada pengujian terhadap iTop langsung atau model AI.

## 19. Rekomendasi untuk Task 05

Tentukan identitas versi snapshot, cakupan akses dan versi pemrosesan sebelum menggunakan ulang fakta. Pisahkan penyimpanan fakta statis dari hasil temporal. Tetapkan retensi, kontrol baca dan perlakuan khusus untuk teks privat serta bukti. Uji pencabutan akses lintas versi dan perubahan posisi jurnal. Seluruh rekomendasi ini belum diimplementasikan.

## 20. Checklist penerimaan

- [x] Snapshot sumber dan kontrak lama tetap utuh.
- [x] Normalisasi tiket dan jurnal berizin dengan urutan serta duplikat terjaga.
- [x] Masking terpisah dan metadata deskriptif tanpa nilai rahasia terdeteksi.
- [x] Zona eksplisit, fakta deterministik, bukti, statistik dan alasan kualitas data.
- [x] Fakta temporal dapat dihitung ulang secara mandiri.
- [x] Enam kelas, enam status ketersediaan, 402 entri dan 50 skenario tercakup.
- [x] Seluruh 85 tes lulus, dokumentasi dan contoh JSON tervalidasi tersedia.
- [x] Tidak ada perubahan API, auth, sinkronisasi, skema, persistensi, AI atau keputusan kebijakan.

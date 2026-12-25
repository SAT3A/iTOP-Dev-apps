# Task 04 — Normalisasi dan fakta deterministik

## Batas komponen

Input adalah satu `TicketSnapshot` yang sudah diotorisasi oleh [Task 03](task-03-ticket-snapshot.md). Pemanggil wajib memakai snapshot sesuai hak pengguna saat pengambilan. Proses ini mempercayai status akses pada snapshot. Ia tidak memeriksa JWT atau membaca ulang izin. Jangan bagikan hasil privat ke pengguna lain.

Pemrosesan hanya menggunakan memori. Tidak ada panggilan HTTP, AI, SQL, penulisan file, perubahan snapshot, atau keputusan kepatuhan. Kontrak sumber ada di [Task 02](task-02-ticket-data-contract.md).

| Modul di backend/app/audit | Tanggung jawab |
|---|---|
| processing.py | process_ticket_snapshot memilih satu representasi teks per entri dan merakit hasil |
| normalization.py | normalize_text mengembalikan teks dan penanda penghapusan footer |
| masking.py | mask_sensitive menghasilkan salinan tersamarkan dan deteksi deskriptif |
| facts.py | source_utc, extract_static_facts dan calculate_temporal_facts |
| processed.py | Model Pydantic ProcessedTicket beserta grup data berversi |

## Pemakaian internal dan batas untuk Task 05

```python
from datetime import UTC, datetime
from zoneinfo import ZoneInfo
from app.audit.processing import process_ticket_snapshot
from app.audit.facts import calculate_temporal_facts
from app.audit.masking import mask_sensitive

# snapshot sudah diperoleh dari layanan Task 03
result = process_ticket_snapshot(
    snapshot=snapshot,
    evaluation_time=datetime(2026, 10, 15, 8, tzinfo=UTC),
)
later = calculate_temporal_facts(
    result.facts, datetime(2026, 10, 15, 9, tzinfo=UTC)
)
created = result.facts.timestamps.created_at
local = created.astimezone(ZoneInfo("Asia/Jakarta")) if created else None
masked = mask_sensitive(result.normalized.description or "", "ticket.description")
```

Untuk penggunaan ulang, pasangkan fakta statis dengan versi sumber, zona, tiga versi pemrosesan dan cakupan akses yang sama. Simpan waktu evaluasi bersama hasil temporal jika kelak dibutuhkan. Jangan menganggap ID tiket saja cukup untuk membuktikan versi input atau hak baca.

`result.normalized` dan `result.model_dump_json()` dapat berisi kredensial serta jurnal privat. Jangan catat atau kirim sebagai payload AI. Gunakan `masked.text` per bidang jika membutuhkan representasi terpisah. Snapshot asli tetap dipegang pemanggil.

## Aturan teks

- Bidang yang diproses meliputi title, description, pending_reason, details.solution dan kedua jurnal. Null tiket tetap null. Pesan kosong menghasilkan string kosong.
- Pilih message bila ada isi setelah normalisasi, lalu coba message_html. Penanda MESSAGE, MESSAGE_HTML atau EMPTY menunjukkan hasil. Dua representasi tidak digabung. Setiap kemunculan dipertahankan.
- HTMLParser membaca entitas, paragraf, br, teks tautan, daftar, sel tabel dan blok pre/code. Gambar tidak diambil. Isi script, style, head dan template diabaikan. Notasi teknis seperti <host> dapat dipertahankan. Keluaran diperlakukan sebagai teks biasa dan harus di-escape bila ditampilkan di HTML.
- CRLF dan CR menjadi LF. Spasi nonbreaking menjadi spasi biasa. Prosa dirapikan, baris kosong berlebih dikurangi. Indentasi dan spasi internal dipertahankan pada blok pre, baris berindentasi dan pola perintah/log yang dikenali. Spasi akhir baris dibuang.
- Hanya footer di ujung yang cocok pola Inggris atau Indonesia yang dipangkas. Penutup seperti Regards memerlukan baris identitas dan kontak atau disclaimer yang teridentifikasi. Pola tindakan yang dikenali dan batas ambigu dipertahankan. Ini heuristik terbatas. Tanda tangan bebas, disclaimer multibaris dan HTML rusak dapat menyisakan teks atau kehilangan sebagian isi. Rujuk snapshot asli untuk pemeriksaan.

| Input sintetis | Hasil |
|---|---|
| `<p>CPU&nbsp; &gt; 90%</p><script>ignored()</script>` | `CPU > 90%` |
| message berupa spasi, message_html berisi `<p>HTTP 503</p>` | `HTTP 503` dari MESSAGE_HTML |
| `Pending customer approval for production restart.` | Teks utuh, placeholder false |
| `Pending` dengan spasi tepi | `Pending`, placeholder true |

## Masking dan batas privasi

Pola mengenali assignment password, password database, API key, AWS access key dan secret key, token Bearer, blok private key, URI database tertentu dan parameter URL seperti token/signature. Pemindaian hanya pada teks normalisasi terpilih. Teks mentah, atribut HTML, footer terbuang, lampiran, change_data dan representasi alternatif tidak dipindai. Salinan tersamarkan tidak diduplikasi dalam hasil utama.

`sensitive_data` memuat indikator deteksi, total dan daftar per tipe per bidang per kemunculan jurnal. Setiap item berisi type, source_field, journal_kind, source_position, occurrences dan masked_evidence. Bukti menggunakan label tetap seperti `DATABASE_PASSWORD: [REDACTED_PASSWORD]` agar teks sekitar tidak ikut bocor. Nama, IP, hostname dan ID sumber daya tidak dipseudonimkan. Tidak ada jaminan seluruh rahasia tersaring. Format tidak dikenal, nilai terenkode, rahasia terpecah dan sintaks kutip kompleks dapat lolos. Kecocokan palsu juga mungkin. Nol berarti tidak terdeteksi dalam teks yang diproses.

## Fakta dan kualitas

`metadata` berisi ID lokal, referensi, captured_at, evaluation_time, zona sumber dan versi schema, normalizer, extractor. `facts` bersifat statis selama input, konfigurasi dan versi sama. `temporal` dapat dihitung ulang secara terpisah.

- Ticket memuat kelas, status, operational_status, priority, ID organisasi/tim/agen, indikator penugasan, lampiran, judul, deskripsi, alasan pending, placeholder, solusi, tanggal/kode resolusi dan change_data. Indikator teks memakai hasil bersih. Placeholder hanya cocok tepat dengan pending sesudah strip dan casefold.
- UserRequest dan Incident memiliki priority, pending_reason, public_log dan ketiga bidang resolusi. Problem memiliki priority dan resolution_date. RoutineChange, EmergencyChange dan NormalChange memakai change_data. Semua mendukung private_log. Kontrak mengacu pada CLASS_FIELDS dan applicable_detail_fields. Bidang tak berlaku bernilai null dengan alasan NOT_APPLICABLE. Detail hilang memberi MISSING_DETAIL_ROW pada indikator yang berlaku. Bidang yang berlaku dan terkonfirmasi kosong menghasilkan false.
- Journals menghitung entri, pesan kosong dan fallback HTML per jenis dan total. distinct_author_count memakai user_id, lalu user_login dalam ruang kunci terpisah. Jika salah satu entri tanpa keduanya, hasil penulis unik null. Satu orang dengan dua bentuk identitas dapat terhitung dua kali.
- facts.data_quality menyimpan status per jenis, aggregate_complete untuk ketersediaan baris lokal, alasan nilai null, indeks tanggal hilang/rusak dan jumlah penulis tanpa identitas jika cakupan lengkap. Kelengkapan upstream tetap tidak diketahui.

| Availability | Entri dan hitungan | Dampak ke agregat |
|---|---|---|
| AVAILABLE | Urutan sumber, termasuk duplikat | Dihitung |
| EMPTY | [] dan 0 | Dihitung |
| MISSING | null | Total tidak diketahui |
| NOT_APPLICABLE | null | Dikecualikan |
| ACCESS_DENIED | null, isi dan hitungan tidak dibaca | Total tidak diketahui |
| UNKNOWN | null, termasuk inkonsistensi jumlah dengan array | Total tidak diketahui |

Jika tidak ada jurnal berlaku, total juga null. Statistik normalisasi hanya menggambarkan teks yang benar-benar diproses. Statistik tersebut tidak membuktikan jumlah entri yang tidak dapat diakses.

## Waktu dan bukti

`ITOP_SOURCE_TIMEZONE=Asia/Jakarta` di backend/.env.example mengikuti pemuatan konfigurasi saat startup. Environment proses didahulukan. Muat ulang proses untuk mengganti zona. Nama zona tidak valid memicu ValueError saat modul dimuat. zoneinfo memakai data zona yang tersedia saat startup. Waktu sumber tanpa offset memakai zona ini. Waktu ber-offset mempertahankan instan. datetime dan string ISO dengan tanggal serta jam dikonversi ke UTC. evaluation_time wajib aware. Task 03 mempertahankan tanggal tiket naive, sedangkan string jurnal bisa memiliki offset.

| Fakta dalam detik | Rumus |
|---|---|
| temporal.ticket_age_seconds | evaluation_time − ticket.start_date |
| temporal.inactivity_seconds | evaluation_time − ticket.last_update |
| facts.durations.first_public_message_delay_seconds | first_public_message_at − ticket.start_date |
| facts.durations.resolution_duration_seconds | details.resolution_date − ticket.start_date |
| facts.durations.closure_duration_seconds | ticket.close_date − ticket.start_date |

Umur terus bertambah sesudah tiket ditutup. Durasi negatif menjadi null dengan INVALID_CHRONOLOGY. Input hilang atau rusak memiliki alasan tersendiri. Inaktivitas memakai last_update, bukan waktu jurnal terakhir. Tidak ada kalkulasi SLA, durasi Pending, atau rekonstruksi transisi.

Batas waktu jurnal memakai minimum dan maksimum seluruh tanggal entri, termasuk pesan kosong. Jika ada tanggal hilang/rusak, kedua batas jenis tersebut dan latest_journal_at menjadi null. Jenis lain tetap bisa dihitung. Untuk waktu seri, kemunculan pertama dipilih. latest_journal_at memerlukan cakupan seluruh jenis yang berlaku.

Setiap pesan memuat jenis, indeks sumber mulai nol, waktu asli, waktu UTC, user_id, user_login dan text_source. Indeks hanya berlaku di snapshot asal. facts.evidence dan temporal.evidence merujuk jalur sumber. Pada fixture terbalik, bukti selisih pertama memakai ticket.start_date dan journals.public.entries[5].date. Pukul 11.12.41 hingga 11.14.17 WIB pada 15 Oktober 2026 berselisih 96 detik. Penulis belum tentu engineer.

## Statistik dan pengujian

Panjang memakai len pada satu representasi terpilih sebelum dan sesudah normalisasi. Reduksi = 100 × (awal − akhir) / awal, dibulatkan dua desimal, 0 jika awal nol. Nilai bisa negatif. Ini ukuran karakter, tanpa estimasi token. Satu penghapusan footer dihitung per bidang atau pesan yang dipangkas. Statistik juga mencakup entri terproses, fallback, pesan kosong dan jumlah pola tersamarkan.

Median 20 pemanggilan setelah satu pemanasan dengan perf_counter_ns pada snapshot sintetis siap pakai, tanpa pembuatan fixture atau serialisasi JSON.

| Fixture | Entri | Karakter awal → akhir | Reduksi | Median |
|---|---:|---:|---:|---:|
| pending | 10 | 469 → 443 | 5,54% | 0,411 ms |
| event | 402 | 8.071 → 8.043 | 0,35% | 7,024 ms |

Tidak ada pengurutan jurnal. Pemrosesan melakukan beberapa lintasan linear atas entri dan menyimpan hasil per kemunculan. Waktu bergantung pada bentuk teks dan mesin. Hasil ini tidak memprediksi beban produksi.

Dari backend jalankan `.\.venv\Scripts\python.exe -B -m unittest discover -s tests -p 'test_audit_*.py'`. Tes menggunakan fixture Task 02 dan perakitan snapshot Task 03. Lihat [laporan pengujian](task-04-final-report.md).

## Contoh JSON lengkap

Hasil sintetis `process("assigned")` dari tests/test_audit_processing.py dengan kedua jurnal kosong.

```json
{
  "metadata": {
    "schema_version": "1.0",
    "normalizer_version": "1.0",
    "extractor_version": "1.0",
    "ticket_id": 30144,
    "ticket_ref": "I-037002",
    "captured_at": "2026-10-15T08:00:00Z",
    "evaluation_time": "2026-10-15T08:00:00Z",
    "source_timezone": "Asia/Jakarta"
  },
  "normalized": {
    "title": "Lab ticket I-037002",
    "description": "Lab alarm reported.",
    "pending_reason": null,
    "solution": null,
    "public_journals": [],
    "private_journals": []
  },
  "facts": {
    "ticket": {
      "ticket_class": "Incident",
      "status": "assigned",
      "operational_status": "ongoing",
      "priority": "2",
      "organization_id": 501,
      "assigned_team_id": 503,
      "assigned_agent_id": null,
      "has_assigned_agent": false,
      "has_assigned_team": true,
      "has_attachment": false,
      "has_title": true,
      "has_description": true,
      "has_pending_reason": false,
      "pending_reason_is_placeholder": false,
      "has_solution": false,
      "has_resolution_date": false,
      "has_resolution_code": false,
      "has_change_data": null
    },
    "journals": {
      "public_journal_count": 0,
      "private_journal_count": 0,
      "total_journal_count": 0,
      "public_empty_message_count": 0,
      "private_empty_message_count": 0,
      "empty_message_count": 0,
      "public_html_fallback_count": 0,
      "private_html_fallback_count": 0,
      "html_fallback_count": 0,
      "distinct_author_count": 0
    },
    "timestamps": {
      "created_at": "2026-10-15T04:12:41Z",
      "last_updated_at": "2026-10-15T06:00:00Z",
      "resolution_at": null,
      "closed_at": null,
      "first_public_message_at": null,
      "last_public_message_at": null,
      "first_private_message_at": null,
      "last_private_message_at": null,
      "latest_journal_at": null
    },
    "durations": {
      "first_public_message_delay_seconds": null,
      "resolution_duration_seconds": null,
      "closure_duration_seconds": null
    },
    "evidence": {
      "created_at": [
        "ticket.start_date"
      ],
      "last_updated_at": [
        "ticket.last_update"
      ],
      "resolution_at": [
        "details.resolution_date"
      ],
      "closed_at": [
        "ticket.close_date"
      ],
      "pending_reason_is_placeholder": [
        "ticket.pending_reason"
      ],
      "public_journal_count": [
        "journals.public.entries"
      ],
      "private_journal_count": [
        "journals.private.entries"
      ],
      "resolution_duration_seconds": [
        "ticket.start_date",
        "details.resolution_date"
      ],
      "closure_duration_seconds": [
        "ticket.start_date",
        "ticket.close_date"
      ]
    },
    "data_quality": {
      "public": "EMPTY",
      "private": "EMPTY",
      "aggregate_complete": true,
      "missing_author_count": 0,
      "invalid_dates": [],
      "missing_dates": [],
      "reasons": {
        "has_change_data": "NOT_APPLICABLE",
        "resolution_at": "MISSING_RESOLUTION_DATE",
        "closed_at": "MISSING_CLOSE_DATE",
        "first_public_message_at": "EMPTY",
        "last_public_message_at": "EMPTY",
        "first_private_message_at": "EMPTY",
        "last_private_message_at": "EMPTY",
        "latest_journal_at": "EMPTY",
        "first_public_message_delay_seconds": "EMPTY",
        "resolution_duration_seconds": "MISSING_RESOLUTION_DATE",
        "closure_duration_seconds": "MISSING_CLOSE_DATE"
      },
      "upstream_completeness": "UNKNOWN"
    }
  },
  "temporal": {
    "evaluation_time": "2026-10-15T08:00:00Z",
    "ticket_age_seconds": 13639,
    "inactivity_seconds": 7200,
    "reasons": {},
    "evidence": {
      "ticket_age_seconds": [
        "ticket.start_date",
        "evaluation_time"
      ],
      "inactivity_seconds": [
        "ticket.last_update",
        "evaluation_time"
      ]
    }
  },
  "normalization_stats": {
    "original_characters": 38,
    "normalized_characters": 38,
    "reduction_percent": 0,
    "journal_entries_processed": 0,
    "html_fallback_count": 0,
    "empty_message_count": 0,
    "boilerplate_removals": 0,
    "sensitive_patterns_masked": 0
  },
  "sensitive_data": {
    "sensitive_data_detected": false,
    "total_occurrences": 0,
    "detections": []
  }
}
```

# Full-Document V3: kontrak database

**Pemilik kontrak:** database (migrasi `0006_full_document_v3`). Kode V3 wajib mengikuti dokumen ini; bila kode butuh bentuk lain, ubah migrasi dan dokumen ini lebih dulu, jangan menyiasati di kode.

Tanpa teks SOP. Semua contoh sintetis.

## 1. Strategi dan tahap

| Hal | Aturan |
|---|---|
| `compile_runs.compiler_strategy` | `FULL_DOCUMENT_V3` untuk jalur baru; `LEGACY` untuk semua run V1 dan V2 (default) |
| `compile_runs.stage` | Tetap 5 kode lama (FK ke `ref_compile_stage`): `SPLIT` = indeks section dan manifest, `EXTRACT` = scan dokumen utuh dan enrichment, `VALIDATE` = grounding sumber, `OMISSION_CHECK` = pemeriksaan kelengkapan seluruh dokumen. Jangan menulis kode tahap baru |
| `compile_runs.extractor` | `bedrock`; `prompt_version` = `full-document-v3`; `schema_version` = versi DTO scan |
| `compile_runs.input_hash` | **Harus** sama dengan `policy_versions.source_hash` (SHA-256 sumber). Dicek oleh aktivasi |
| Run baru tidak menimpa run lama | Satu run QUEUED atau RUNNING per versi (index lama tetap berlaku) |

## 2. Isi `compile_runs.validation_report` untuk V3

Kunci yang DIBACA DB (`policy_activation_blockers`): `scan.complete` dan `scan.truncated`. Kunci lain bebas untuk UI dan diagnosis.

```json
{
  "pipeline": "full_document_v3",
  "scan": {
    "complete": true,
    "truncated": false,
    "stop_reason": "end_turn",
    "model": "<model id>",
    "calls": 1,
    "input_tokens": 0,
    "output_tokens": 0,
    "input_chars": 0,
    "passes": ["SCAN", "ENRICH", "COMPLETENESS"]
  },
  "assets": {"status": "TEXT_SCANNED", "references": 0, "pending": 0, "manifest": []},
  "grounding": {"candidates": 0, "grounded": 0, "source_unverified": 0, "ambiguous": 0, "duplicates": 0},
  "metrics": {"calls": 0, "input_tokens": 0, "output_tokens": 0, "seconds": 0.0}
}
```

Aturan menulis `scan.complete = true`: stop reason bukan `max_tokens`, schema valid, semua continuation (bila ada) selesai, dan tidak ada bagian dokumen yang dilewati. Selain itu `false` dan buat issue `DOCUMENT_SCAN_INCOMPLETE`. Nilai `assets.status`: `TEXT_SCANNED` (ada aset belum dibaca), `ASSETS_PENDING`, `ASSETS_SCANNED`, atau `NO_ASSETS`.

Jangan menyimpan token, URL bertoken, atau kredensial di kolom mana pun.

## 3. `policy_rules.source_refs`

Array JSONB. Kosong (`[]`) = baris legacy atau rule tanpa sumber V3 (kode harus jatuh ke kolom primary lama untuk legacy).

```json
{
  "role": "PRIMARY",
  "section_id": "sec-4",
  "line_start": 57,
  "line_end": 57,
  "exact_quote": "<teks persis dari snapshot, diambil Python>",
  "quote_hash": "<hash kutipan>",
  "source_hash": "<policy_versions.source_hash>",
  "anchor": "<opsional, potongan yang cocok>",
  "grounding": "<opsional: mode cocok, SECTION_CORRECTED, dst.>"
}
```

CHECK DB (`policy_rules_source_refs_chk`): elemen berupa objek; `role` salah satu `PRIMARY`, `SUPPORT`, `CONTEXT`; `section_id`, `exact_quote`, `quote_hash`, `source_hash` tidak kosong; `line_start >= 1` dan `line_end >= line_start`; **tepat satu** `PRIMARY` bila array tidak kosong, dan PRIMARY itu **harus sama persis** dengan kolom `section_id`, `line_start`, `line_end`, `source_quote`. Kolom primary lama tetap diisi (kompatibilitas).

Python yang memverifikasi tiap `exact_quote` terhadap `policy_versions.source_markdown`; DB hanya menjaga bentuk dan konsistensi primary.

## 4. `policy_unresolved_items`

| Kolom | Pemakaian V3 |
|---|---|
| `kind` | Kode kasar lama: `AMBIGUITY`, `CONFLICT`, `UNREADABLE_ASSET`, `UNRESOLVED_REFERENCE` |
| `issue_code` | Rincian (CHECK): `SOURCE_UNVERIFIED`, `SOURCE_AMBIGUOUS`, `DOCUMENT_SCAN_INCOMPLETE`, `DOCUMENT_TOO_LARGE`, `CRITERIA_INCOMPLETE`, `CONDITION_UNMAPPED`, `ASSET_UNREADABLE`, `ASSET_PENDING`, `DUPLICATE_CANDIDATE`, `COMPLETENESS_FINDING`, `OBLIGATION_UNSUPPORTED`, `NOT_STANDALONE`, `MODEL_QUESTION`, `MANUAL` |
| `candidate_key` | Kunci kandidat di `compile_runs.extract_output` atau `policy_rules.local_key`; memungkinkan UI membuka kandidat |
| `origin` | `EXTRACT`, `VALIDATE`, `OMISSION_CHECK`, atau `MANUAL` |

Satu baris = satu masalah yang butuh keputusan manusia. **Dilarang** satu baris per unit teks.

## 5. `policy_review_events` (append-only)

| Event | Wajib | Catatan |
|---|---|---|
| `RULE_APPROVED`, `RULE_EDITED`, `RULE_REJECTED`, `RULE_ADDED` | `policy_rule_id` | `before_state` dan `after_state` berisi field yang berubah (tanpa rahasia) |
| `ISSUE_RESOLVED` | `unresolved_item_id` | Catatan keputusan ada di `after_state` dan `resolution_note` |
| `DOCUMENT_REVIEW_ATTESTED` | `compile_run_id`, `state_fingerprint` | Lihat §6 |
| `ATTESTATION_REVOKED` | tanpa rule dan issue | Membatalkan attestation terakhir |

Rule, issue, dan run yang dirujuk harus milik **versi yang sama** (FK komposit). UPDATE, DELETE, dan TRUNCATE ditolak trigger. `actor` tidak boleh kosong; **bukan** identitas terautentikasi sampai auth ada.

Akibat: baris `policy_rules` dan `policy_unresolved_items` yang sudah punya event tidak bisa dihapus. Compile ulang pada versi yang sudah punya event harus **membuat versi DRAFT baru** (tidak boleh `delete_children` pada versi itu).

## 6. Fingerprint, attestation, dan kesiapan aktivasi

- `SELECT policy_state_fingerprint(<version_id>)` mengembalikan SHA-256 keadaan yang ditinjau (hash sumber, run saat ini, seluruh rule beserta isinya, seluruh issue beserta status selesai). **Hanya fungsi ini** yang boleh menghitungnya; aplikasi tidak menghitung sendiri.
- Memasukkan `DOCUMENT_REVIEW_ATTESTED` hanya berhasil bila: versi `IN_REVIEW`, `compile_run_id` = run saat ini, **tidak ada blocker selain attestation**, dan `state_fingerprint` = fingerprint sekarang (trigger `policy_review_events_attest`).
- Perubahan apa pun pada rule atau issue sesudahnya mengubah fingerprint, sehingga attestation menjadi basi (`ATTESTATION_STALE_STATE`) tanpa menghapus baris event.
- `SELECT policy_activation_readiness(<version_id>)` mengembalikan `{can_activate, blockers[], checked_at, fingerprint}`; `policy_activation_blockers` hanya daftar blocker. Bentuk blocker: `{"code": "...", "detail": ...}`.
- Aktivasi (`IN_REVIEW` ke `ACTIVE`) dievaluasi ulang di trigger `policy_version_guard` pada saat UPDATE; UI hanya menampilkan saran.

### Kode blocker

| Kode | Arti |
|---|---|
| `NOT_IN_REVIEW`, `RUN_MISSING`, `RUN_NOT_OF_VERSION`, `RUN_NOT_SUCCEEDED` | Status versi atau run saat ini tidak sah |
| `SOURCE_HASH_INVALID` (V3) | `source_hash` bukan SHA-256 dari `source_markdown` |
| `SOURCE_CHANGED_SINCE_SCAN` (V3) | `compile_runs.input_hash` berbeda dari `source_hash` |
| `SCAN_INCOMPLETE`, `SCAN_TRUNCATED` (V3) | `validation_report.scan` |
| `NO_ACCEPTED_RULE` | Tidak ada rule `APPROVED` atau `EDITED` |
| `RULES_PENDING_REVIEW` | Masih ada rule `PROPOSED` |
| `SEVERITY_MISSING` | Rule diterima tanpa `severity` atau `mandatory` |
| `NEEDS_VALIDATOR` | Rule diterima dengan `needs_validator` |
| `CRITERIA_INCOMPLETE` | Rule diterima tanpa `pass_when`, `fail_when`, atau `evidence_sources` |
| `SOURCE_REFS_MISSING` (V3) | Rule diterima dengan `source_refs` kosong |
| `OPEN_ISSUES` | Ada `policy_unresolved_items` belum selesai |
| `ATTESTATION_MISSING`, `ATTESTATION_STALE_RUN`, `ATTESTATION_STALE_STATE` (V3) | Attestation tidak ada atau basi |
| `LEGACY_BLOCKING_FLAGS` (LEGACY) | Flag penghalang lama masih terbuka (jalur LEGACY saja) |

Pada run V3, `policy_version_flags` **tidak** dibaca oleh aktivasi. Selama masa transisi flag boleh tetap ditulis untuk UI lama.

### Kunci konkurensi

Semua mutasi review (rule, issue, event) harus mengambil `SELECT ... FROM policy_versions WHERE id = %s FOR UPDATE` lebih dulu, supaya serial dengan UPDATE aktivasi dan trigger attestation (yang memakai `FOR SHARE`).

## 7. Snapshot sumber

- `source_hash` harus SHA-256 hex dari UTF-8 `source_markdown` pada INSERT, atau saat kedua kolom itu di-UPDATE (trigger `policy_versions_source_hash`). Baris lama tidak diperiksa ulang: 40 versi uji lama memakai hash acak 32 karakter. **Fixture tes harus menghitung hash asli.**
- Sumber, `policy_id`, `version_no`, `source_type` terkunci begitu versi keluar dari `DRAFT`. `source_meta` terkunci untuk `ACTIVE`, `DEACTIVATED`, `DISCARDED`.

## 8. Append-only

`policy_version_status_history` dan `policy_review_events`: UPDATE, DELETE, TRUNCATE ditolak. Akibat praktis: versi apa pun tidak bisa dihapus (selalu punya baris history), sehingga data uji yang tertulis tidak bisa dibersihkan lewat DELETE. **Tes yang menulis harus memakai database sekali pakai** yang dibuat dan dibuang oleh skrip tes, bukan `audit` atau `audit_test` bersama.

## 9. Yang tidak diubah migrasi ini

Seluruh `ref_*` dan FK ke tabel itu, `policy_version_flags`, `policy_version_status_transitions`, `policy_not_requirements`, `policy_rule_additional_sources`, `policy_rule_examples`, tabel pilot `audit_*` dan `policy_status_sections`. Pemensiunan dilakukan di migrasi lain, hanya setelah matriks dependensi disetujui dan dengan izin pemilik.

## 10. Rollback

`alembic downgrade 0005_policy_compiler` menolak berjalan bila ada baris `policy_review_events`, run `FULL_DOCUMENT_V3`, `source_refs` terisi, atau `issue_code`/`candidate_key` terisi; mengembalikan fungsi guard 0005 apa adanya.

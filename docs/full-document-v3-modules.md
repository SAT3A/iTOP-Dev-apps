# FULL_DOCUMENT_V3: modul murni

Modul di bawah hanya mengolah teks dan DTO. Tidak ada akses database, Bedrock, jaringan, atau perubahan pada jalur V1/V2.
Semua contoh dalam dokumen ini sintetis.

## API publik

### Kontrak scan — `app.policy.v3.contract`

- `scan_wire_schema() -> str`: JSON Schema wire versi `3.0`; semua properti wajib, objek tertutup, dan tanpa batas panjang di schema wire.
- `parse_scan(text) -> ScanParseResult`: menerima JSON biasa atau code fence JSON. Envelope yang invalid/terpotong ditolak; setiap rule divalidasi terpisah dan dikembalikan dalam `accepted` atau `rejected`.
- `ScanRule`, `ReviewQuestion`, `ScanOutput`: model domain Pydantic strict. `requirement` 3–500 karakter, enum dibatasi, `candidate_key` unik pada `ScanOutput`. Nilai kosong tetap diwakili string/array kosong.

Contoh hasil sintetis:

```json
{
  "schema_version": "3.0",
  "document_summary": "Prosedur sintetis untuk pencatatan tiket.",
  "scope_notes": [],
  "rules": [{
    "candidate_key": "candidate-1",
    "requirement": "Engineer wajib mencatat status tiket.",
    "obligation": "MUST",
    "subject_hint": "TICKET_STATE",
    "source_refs": [{"section_id": "sec-0", "anchor_hint": "wajib mencatat status tiket"}],
    "scope_text": "",
    "exception_text": "",
    "notes_for_admin": ""
  }],
  "review_questions": []
}
```

### Prompt — `app.policy.v3.prompt`

- `PROMPT_VERSION_V3 == "full-document-v3"` dan `SCAN_SYSTEM`: kontrak instruksi scan satu dokumen utuh.
- `build_scan_request(markdown, manifest, title="") -> str`: manifest hanya memuat locator section; dokumen disertakan dalam `<document>`. Penanda dokumen yang sama dinetralkan hanya pada salinan prompt.

### Manifest — `app.policy.v3.manifest`

- `build_manifest(markdown, title="") -> dict`: mengembalikan `source_hash`, `sections`, `assets`, dan `stats`. `manifest["source_hash"]` adalah SHA-256 UTF-8 setelah normalisasi newline splitter, sehingga tidak selalu sama dengan hash snapshot DB.
- `verify_snapshot(source_markdown, source_hash) -> (ok, normalized_equal)`: `ok` membandingkan hash mentah UTF-8 dengan hash DB; `normalized_equal` menunjukkan apakah hash yang diberikan juga cocok dengan teks ternormalisasi. Referensi aset hanya berisi locator, kelas host, hash URL tanpa query, dan status `PENDING`; tidak ada fetch.
- `assets_summary(manifest) -> dict`: `NO_ASSETS` bila kosong, selain itu `ASSETS_PENDING` karena modul ini tidak membaca aset.

Contoh metadata sintetis:

```json
{
  "source_hash": "<sha256-sumber-sintetis>",
  "sections": [{"section_id":"sec-0","position":0,"level":1,"heading":"Aturan",
    "heading_path":"Aturan","start_line":1,"end_line":2,"chars":40}],
  "assets": [],
  "stats": {"chars":40,"lines":2,"estimated_tokens":14}
}
```

### Grounding — `app.policy.v3.grounding`

- `ground_candidates(candidates, markdown, source_hash) -> GroundingResult`: mencari `anchor_hint` pada unit section melalui `anchors.resolve_anchor`; menghitung posisi, kutipan, nomor baris, dan hash dari snapshot Markdown.
- Satu `source_ref` hasil memiliki bentuk kontrak DB §3: `role`, `section_id`, `line_start`, `line_end`, `exact_quote`, `quote_hash`, `source_hash`, serta opsional `anchor` dan `grounding`. Tepat satu ref PRIMARY, diletakkan pertama; referensi berikutnya SUPPORT dan konteks warisan Inventory menjadi CONTEXT.
- Koreksi section diberi warning `SECTION_CORRECTED`; kegagalan/ambiguitas menjadi `GroundingIssue` dengan kode kontrak DB. Kandidat tidak dibuang jika ref lain masih dapat menjadi PRIMARY.

### Kualitas — `app.policy.v3.quality`

- `check_standalone(requirement) -> (bool, reason)`: heuristik kalimat utuh (minimal empat kata, bukan pengantar berakhiran titik dua atau fragmen jelas).
- `check_obligation_support(candidate, grounded) -> (bool, reason)`: menggunakan kelas kata dari `app.policy.shared.obligations`, kutipan sumber dan konteks warisan. Menolak kelas/polaritas yang tidak didukung serta sumber tanpa modal pada section tujuan/ruang lingkup.
- `find_duplicates(candidates, grounded) -> list[QualityIssue]`: melaporkan teks requirement ternormalisasi sama atau hash PRIMARY sama dengan obligation sama; tidak menghapus kandidat.
- `quality_issues(candidates, grounded) -> list[QualityIssue]`: menggabungkan `NOT_STANDALONE`, `OBLIGATION_UNSUPPORTED`, dan `DUPLICATE_CANDIDATE` dalam bentuk issue `AMBIGUITY`.

Contoh issue sintetis:

```json
{"candidate_key":"candidate-2","kind":"AMBIGUITY",
 "issue_code":"OBLIGATION_UNSUPPORTED","description":"Kutipan sumber dan konteks warisan tidak memuat kata kewajiban."}
```

## Alur orkestrator

1. Orkestrator menghitung/mengambil `policy_versions.source_hash` dan wajib memastikan `verify_snapshot(source_markdown, source_hash)[0]` bernilai true. Jika tidak, hentikan run dengan error jelas; jangan menimpa atau menormalisasi snapshot tersimpan.
2. Gunakan hash DB tersebut—bukan `manifest["source_hash"]`—untuk setiap `source_refs[].source_hash` dan `compile_runs.input_hash`. Hash manifest hanya locator/diagnostik teks ternormalisasi. Keduanya sama hanya bila `source_markdown` yang tersimpan sudah ternormalisasi.
3. `build_manifest(markdown, title)` membuat section locator, statistik, serta manifest aset. Orkestrator membentuk `build_scan_request(...)`, mengirim dokumen lengkap satu kali ke layanan scan, lalu menguraikan jawaban dengan `parse_scan(...)`.
4. Kandidat accepted diteruskan ke `ground_candidates(...)`; seluruh kutipan/posisi diverifikasi terhadap snapshot yang sama. Jalankan `quality_issues(...)`; kandidat berkualitas maupun bermasalah tetap dibawa ke Admin Review bersama issue dan warning.

## Keputusan desain dan batasan

- Wire schema dan model domain sengaja terpisah: model menerima schema ringkas yang ramah structured output, sedangkan Python menerapkan enum, panjang, dan keunikan.
- Tidak ada rule-per-line, pemilihan konten model berdasarkan inventory, salvage JSON terpotong, atau pemilihan posisi pertama saat ambigu.
- `quote_hash` memakai `app.policy.shared.assemble.quote_hash`: SHA-256 teks kutipan yang whitespace-nya diringkas dan hurufnya dilowercase, sama dengan konvensi assembler yang ada.
- Anchor ber-ellipsis dipecah menjadi fragmen minimal delapan huruf/angka dan harus ditemukan berurutan pada unit yang sama/bersebelahan. Kutipan panjang dipotong di batas baris sampai 2000 karakter; jika satu baris sendiri terlalu panjang, ref ditolak daripada memotong di tengah baris.
- Pemetaan klasifikasi aset bersifat lokal dan heuristik; file/gambar tidak diambil atau dibaca. Ekstraksi aset di luar Markdown image/link dan HTML `img`/`a` tidak dicoba.
- Pemeriksaan standalone adalah heuristik bahasa, bukan parser tata bahasa. Semua hasil tetap saran untuk review manusia.

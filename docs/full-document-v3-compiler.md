# FULL_DOCUMENT_V3 compiler murni

Modul ini mengubah satu snapshot Markdown menjadi kandidat rule dan rencana INSERT untuk Admin Review. Tidak ada koneksi
database, akses AWS, approve/activate, write ke `policy_not_requirements`, atau keputusan severity/mandatory/weight oleh model.
Semua rule yang dirakit berstatus `PROPOSED`; nilai severity dan mandatory `None`, weight `1`.

## API

```python
run_full_document(markdown, source_hash, title, slug, config, client, settings,
                  progress=None, clock=time.time, sleep=time.sleep) -> CompileResult
scan_is_complete(result) -> bool
```

`CompileResult` membawa `status` (`complete`/`incomplete`), `plan`, `usage`, dan `warnings`. `plan` berisi `rules`, `issues`,
`extract_output`, `omission_report`, `document_map`, dan `validation_report`. `rules`/`issues` adalah dict siap diteruskan
oleh lapisan persistence, tetapi belum mencakup `policy_version_id`/`compile_run_id` milik pemanggil. Pemanggil dapat
memberi `existing_rules=[{rule_id, quote_hash, requirement}, ...]`; ID lama dipakai ulang bila kutipan + requirement cocok,
dan ID baru meneruskan nomor tertinggi.

Sebelum panggilan model, SHA-256 UTF-8 snapshot dibandingkan persis dengan `source_hash`. Dokumen dan estimasi keluaran
dibandingkan dengan `settings.context_window_tokens` (atau `document_context_tokens`, default 100000); dokumen yang terlalu
besar menghasilkan `DOCUMENT_TOO_LARGE`, tanpa fallback ke pemrosesan per baris. Scan memakai `SCAN_SYSTEM` dan skema V3
yang sudah ada. Jawaban `max_tokens` memicu hingga tiga continuation dengan seluruh dokumen disertakan lagi; key duplikat
ditolak dan dicatat. Batas keluaran scan memakai `COMPILER_SCAN_MAX_TOKENS` (default 16000; valid 1000–64000), termasuk
continuation. Nilai yang ditolak model tidak diturunkan otomatis; model tersebut dilewati dan penolakan dicatat. Saat
`stop_reason=max_tokens`, compiler dapat mengambil hanya objek rule JSON yang sudah tertutup, lalu memvalidasi setiap
`ScanRule`; objek terbuka tidak dilengkapi/diterima. Ini pengecualian terbatas: salvage hanya aktif untuk `max_tokens`,
bukan JSON invalid biasa. Jumlahnya dicatat pada `scan.salvaged`. Scan yang masih terpotong atau tak valid tidak pernah
dilaporkan lengkap.

Grounding dijalankan pada kandidat hasil scan. Kandidat tanpa kutipan sumber terverifikasi tetap ada pada
`extract_output.candidates` dengan issue dan tidak menjadi rule. Pemeriksaan kualitas tidak menghapus rule grounded; temuan
seperti `OBLIGATION_UNSUPPORTED`, `NOT_STANDALONE`, dan `DUPLICATE_CANDIDATE` menjadi unresolved issue untuk review.

Enrichment menggunakan `policy.full_document_enrich.enrich_candidates`. Batas keluaran `COMPILER_ENRICH_MAX_TOKENS`
(default 8000), batch default 4 (env `COMPILER_ENRICH_BATCH_SIZE`, rentang 1–8), DTO tertutup `3.0`, nilai condition dan validator diperiksa terhadap katalog
serta kutipan kandidat yang bersangkutan. Hasil enrichment tidak dapat menulis ulang requirement, obligation, atau sumber.
Kondisi FIELD yang tidak terbukti menjadi `applicability.unmapped_scope`; enrichment yang gagal meninggalkan criteria
kosong dan membuat `CRITERIA_INCOMPLETE` (tidak ada kriteria pengganti karangan).

Pemeriksaan COMPLETENESS memakai role `OMISSION`, batas keluaran `COMPILER_COMPLETENESS_MAX_TOKENS` (default 4000), dan
dapat dimatikan dengan `COMPILER_COMPLETENESS=0`. Finding menjadi issue hanya jika tersambung ke anchor yang berhasil
di-ground atau candidate key yang ada; lainnya dicatat sebagai `omission_report.unverified_findings`. Jika aktif tetapi
tidak berjalan/gagal, compiler menambah issue terbuka `DOCUMENT_SCAN_INCOMPLETE` untuk meminta review manual. Jika sengaja
dimatikan, pass tidak dicatat, warning menyebut setting, dan issue tersebut tidak dibuat.

`load_v3_settings(environ=None)` membaca batas V3 (`COMPILER_SCAN_MAX_TOKENS`, `COMPILER_ENRICH_MAX_TOKENS`,
`COMPILER_COMPLETENESS_MAX_TOKENS`, `COMPILER_ENRICH_BATCH_SIZE`, `COMPILER_COMPLETENESS`) serta guard `V2_MAX_CALLS`,
`V2_DEADLINE_SECONDS`, dan `V2_CIRCUIT_BREAKER` dari environment (tidak membaca `.env`). Setiap panggilan memeriksa budget/deadline dan memanggil
callback `progress` lebih dulu dengan `stage`, `batch`, `attempt`, `model`, `calls`, `tokens`. Callback yang mengembalikan
tepat `False` atau melempar `Cancelled` membatalkan proses; `None`/`True` berarti lanjut. `Cancelled` dan `BudgetExceeded`
adalah nama publik dari modul compiler. Error auth menghentikan run, error transient memakai backoff terbatas, dan
kegagalan tahap menghasilkan rencana parsial yang tidak lengkap. `validation_report.scan.max_tokens` mencatat batas scan.
Metrik per panggilan/tahap disimpan pada `result.usage` dan `validation_report.metrics`.

## Tes offline

`tests.v3_support.FakeBedrockClient` hanya menjawab dari skrip lokal dan merekam request; tes tidak mengimpor modul DB dan
tidak membuat panggilan Bedrock. Jalankan dari `backend`:

```powershell
venv\Scripts\python.exe -m unittest tests.test_policy_v3_contract tests.test_policy_v3_enrich tests.test_policy_v3_compiler
```

Kontrak DB yang diikuti tetap `docs/full-document-v3-db-contract.md`; modul ini tidak melakukan dispatch service/API/UI.

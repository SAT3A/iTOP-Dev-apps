ARSIP (V2-era, 2026-12-17): tidak mencerminkan FULL_DOCUMENT_V3
# Policy Compiler V2, Tahap 1: catatan P0a (sebelum coding)

Dibuat dari pembacaan kode aktual `backend/` pada 2026-12-17. Bagian "Perbedaan dengan brief" harus dibaca lebih dulu.

## Perbedaan antara brief dan kode/lingkungan nyata

| # | Brief | Kenyataan | Tindakan |
|---|-------|-----------|----------|
| 1 | venv `backend\.venv313` | Tidak ada di disk. Yang ada `backend\venv` (Python 3.12.10; pydantic 2.14, boto3 1.45). Python 3.13 tidak terpasang. | Semua perintah memakai `backend\venv`. `markdown-it-py` 4.4.0 dipasang ke venv itu. Pemilik perlu `pip install -r requirements.txt` di venv sendiri. |
| 2 | Semua tes lama harus lolos | Baseline sebelum perubahan: `Ran 159 tests`, `errors=3`, `skipped=4`. Tiga error berasal dari `ReferenceTest.test_checked_in_schemas_match_models` (subtest): file `../policy-compile-output.schema.json`, `../policy-document-map.schema.json`, `../policy-omission-report.schema.json` tidak ada. Tidak terkait V2. | Tidak diperbaiki (di luar lingkup). "Lolos" berarti tidak ada regresi dari baseline ini. |
| 3 | Graph codebase-memory | Satu-satunya project terindeks adalah `Netops-policy`, bukan repo ini. | Kode dibaca langsung. |
| 4 | `sec-N` = nomor heading + 1 | `splitter.split_markdown` memberi `sec-0` untuk teks sebelum heading pertama (bila ada), lalu `sec-N` urut per heading H1/H2 di luar code fence. | Tidak diubah. Unit memakai `SplitResult.section_at(offset)`. |
| 5 | Wire schema dari domain | `bedrock_schema._clean` menjadikan SEMUA properti wajib dari model domain. | Wire V2 ditulis tangan di `wire_v2.py`; `to_wire_schema` tidak dipakai V2 dan tidak diubah. |
| 6 | `validation_report` tempat unit | Kolom JSONB ini ditimpa `_tick` (progress) saat run berjalan dan ditulis penuh saat selesai. | Ledger/metrik V2 ditulis sekali di laporan akhir di bawah kunci `v2`. Saat run berjalan hanya `progress` yang terlihat. |
| 7 | Stage CLASSIFY/ENRICH | `ref_compile_stage` (migrasi 0005) hanya SPLIT/MAP/EXTRACT/VALIDATE/OMISSION_CHECK. Tanpa migrasi, stage baru tidak bisa ditulis ke `compile_runs.stage`. | Kolom `stage` tetap memakai lima nilai lama (CLASSIFY, EXTRACT, ENRICH dipetakan ke EXTRACT). Sub-tahap V2 ada di `progress.v2_stage`. |
| 8 | `CompileOutput` | `validate_compile_output` menandai `MISSING_SECTION` (fatal di `service._run_compile`) bila section punya teks tetapi tidak ada di output. `SectionResult` NOT_REQUIREMENT butuh minimal satu `not_requirements`. Section yang seluruh unitnya unresolved tidak punya item yang sah. | Adapter V2 melewatkan section tanpa hasil dan jalur V2 di service mengecualikan `MISSING_SECTION` untuk section itu (tercatat di laporan). Unit unresolved TIDAK dijadikan `not_requirements` supaya tidak menutup coverage lama. |
| 9 | quote | `RuleSource.quote` dan `not_requirements.quote` dibatasi 3..2000 karakter. | Unit lebih panjang: kutipan kompatibilitas = 2000 karakter pertama (awalan, tetap substring), ditandai `quote_truncated` di laporan. Teks penuh tetap dikirim ke model. |
| 10 | Struktur lama `policy_rules` | Tidak ada kolom tautan unit. Tautan unit tidak bisa disimpan relasional tanpa migrasi. | Tautan (primary/support) disimpan di `validation_report.v2.links`. Hanya unit PRIMARY yang menjadi `additional_sources` (SUPPORT tidak, agar tidak menutup coverage lama secara keliru). |
| 11 | `max_attempts` boto | `Config(retries={"max_attempts": 1})` berarti 1 retry (hingga 2 request fisik) per panggilan, jadi dikalikan retry transien aplikasi. | Opsi `BEDROCK_BOTO_TOTAL_ATTEMPTS` (kosong = perilaku lama tidak berubah). |

## Pemetaan komponen lama yang disentuh

- `policy/splitter.py`: tidak diubah. Dipakai `split_markdown`, `locate`, `fence_open/closes`, `FENCE`, `HEADING`.
- `policy/source_check.py`: tidak diubah. `validate_compile_output`, `compute_coverage`, `check_omission` tetap dipakai jalur v1 dan sebagai validasi akhir jalur V2.
- `policy/assemble.py`: tidak diubah. `normalize_output` (pembumian FIELD -> `unmapped_scope`), `build_plan` (pengaman kata kewajiban), `assign_rule_ids` tetap dipakai kedua jalur.
- `policy/bedrock_extractor.py`: `BedrockRuntimeClient.converse` mendapat argumen opsional `max_tokens`; `BedrockExtractor` mendapat `run_v2`. Jalur v1 tidak berubah.
- `policy/service.py`: satu cabang di `_run_compile` untuk `COMPILER_PIPELINE=v2`; `insert_plan` dan flag tidak berubah.
- Tanpa migrasi baru. Head tetap 0005.

## Keputusan desain yang diambil di tahap 1 (di luar teks brief, perlu diketahui pemilik)

1. Heading, header tabel, dan paragraf pengantar berakhiran ":" tanpa kata kewajiban menjadi konteks (state awal `CONTEXT_LINKED`). Bila memuat kata kewajiban, unit itu juga menjadi target CLASSIFY.
2. `params` validator di wire berupa string JSON (`params_json`) karena schema Bedrock tidak mengizinkan objek bebas. Backend mem-parse lalu memvalidasi dengan `registry.validate_validator`.
3. Nilai opsional di wire memakai sentinel enum (`NONE`, `UNSPECIFIED`, `weight=0`), bukan union nullable, supaya jumlah properti opsional dan union di schema = 0.
4. `scope_text` dan `exception_text` dari EXTRACT masuk `applicability.unmapped_scope` (teks model, belum terverifikasi) dengan awalan "Cakupan:"/"Pengecualian:". Tidak dijadikan `PolicyException` karena kontrak lama mewajibkan kutipan dan DTO EXTRACT di brief tidak membawa unit untuk itu.
5. Unit yang diklasifikasikan REQUIREMENT/MIXED tetapi tidak berakhir pada rule yang diterima menjadi UNRESOLVED dan dikeluarkan sebagai item unresolved (memblokir aktivasi lewat flag lama).
6. Bila ENRICH gagal untuk rule yang sudah diterima, rule tetap disimpan dengan evaluasi SEMANTIC dan kriteria placeholder yang dibuat backend dari teks rule, ditandai di `ambiguities`, plus satu item unresolved. Alasannya: rule valid tidak dibuang karena satu panggilan gagal, tetapi tidak bisa lolos aktivasi.

## Temuan tambahan selama implementasi

- `botocore`: `retries={"max_attempts": 1}` disimpan sebagai `total_max_attempts = 2`, jadi jalur v1 yang ada bisa mengirim 2 request fisik per panggilan. Terbukti di tes. Tidak diubah di v1; opsi `BEDROCK_BOTO_TOTAL_ATTEMPTS=1` tersedia.
- Anchor adalah substring dari teks unit apa adanya, termasuk tanda Markdown (`**wajib** dicatat`). Model yang menulis `wajib dicatat` ditolak. Pelonggaran (abaikan `*`, `_`, backtick saat mencocokkan) menyimpang dari brief dan menunggu keputusan pemilik.
- Satu modul tes yang sudah ada memuat `backend/.env` ke `os.environ` saat suite berjalan. Tes V2 yang memakai env diisolasi dengan `mock.patch.dict(..., clear=True)`.
- `CompileOutput` hanya menerima item unresolved yang section-nya punya hasil. Untuk section tanpa hasil, `section_id` dan `quote` item dikosongkan dan koordinat unit (unit, section, baris) ditulis di deskripsi.
- Konteks batch ditambah "dependen" (maks 12): unit ber-kata-kewajiban membawa butir list/baris tabel/teks di bawahnya, karena konteks lain hanya mengalir dari anak ke induk.

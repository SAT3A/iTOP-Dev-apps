ARSIP (V2-era, 2026-12-17): tidak mencerminkan FULL_DOCUMENT_V3
# Briefing: Policy Ingestion Pipeline iTop AI Policy Auditor

Tanggal dokumen: 17 Desember 2026. Proyek: `auditor-lab` (iTop AI Policy Auditor).
Tujuan dokumen: bahan diskusi untuk AI/reviewer lain. Dokumen ini menjelaskan apa yang sudah dibangun dari ujung ke ujung, seluruh skema database, dan masalah yang sedang membuat pipeline macet. Dokumen sengaja jujur tentang apa yang sudah dibuktikan dan apa yang baru dugaan.

**Cara membaca label status**

| Label | Arti |
|---|---|
| **Terbukti** | Sudah dijalankan dan hasilnya terlihat (log, output skrip, metrik AWS, atau screenshot dari pengguna) |
| **Teruji sebagian** | Lolos tes otomatis dengan klien palsu atau fixture, tetapi belum dijalankan terhadap sistem nyata |
| **Belum dijalankan** | Kode sudah ditulis, belum pernah dieksekusi di lingkungan nyata |
| **Dugaan** | Penjelasan yang cocok dengan data, belum diuji ulang |

Dokumen ini memuat beberapa potongan kecil teks SOP internal sebagai contoh kegagalan. Periksa dulu sebelum dibagikan ke luar tim.

---

## 1. Ringkasan eksekutif

**Apa yang dibangun.** Pipeline yang mengubah dokumen policy Markdown (ditarik dari Outline) menjadi *compiled rules* terstruktur: rule atomik dengan kutipan sumber, tipe evaluasi, kriteria PASS/FAIL/UNKNOWN, dan syarat berlaku. Rule itu nanti dipakai untuk mengaudit tiket iTop. LLM (AWS Bedrock) mengusulkan rule, kode Python memvalidasi semuanya, admin mereview, lalu versi diaktifkan.

**Seberapa jauh.** Alur lengkap sudah tertulis ujung ke ujung: tarik `.md`, simpan sebagai draft, compile (5 tahap), review admin, aktivasi, lengkap dengan API, UI, dan skema database dengan trigger. Yang **belum pernah terjadi**: satu compile penuh dengan Bedrock yang selesai sampai status `SUCCEEDED`.

**Di mana macet.** Pada tahap **EXTRACT** (LLM mengusulkan rule per kelompok section). Model terus menolak lolos validasi, atau lolos tetapi hasilnya terlalu sedikit. Dalam diagnosis bertahap, tiap perbaikan menyingkap masalah berikutnya:

1. Model memakai *nomor heading* sebagai id section (diperbaiki, **terbukti** hilang).
2. Schema untuk Bedrock memaksa model mengisi field tak relevan (diperbaiki dengan perbaikan otomatis, **terbukti** hilang).
3. Model terlalu konservatif: banyak kalimat berkata kewajiban dinyatakan "bukan requirement" (dijaga dengan pengaman deterministik, **teruji sebagian**).
4. Model menyambung dua bagian dokumen menjadi satu kutipan (perbaikan prompt dan umpan balik sudah ditulis, **belum diuji ulang**). Ini masalah terakhir yang tampak. Batch 3 sampai 7 dan tahap OMISSION_CHECK belum pernah dijalankan.

**Akar masalah yang paling mungkin (dugaan).** Desainnya menuntut model mengutip *setiap* potongan teks dokumen secara verbatim, lengkap dengan klasifikasinya (rule atau bukan-requirement). Untuk SOP 44 section dengan sekitar 300 butir teks, ini menghasilkan jawaban panjang dengan ratusan kutipan yang harus persis sama dengan sumber. Setiap kutipan adalah satu titik kegagalan. Lihat bagian 12 untuk analisis dan pilihan desain alternatif.

---

## 2. Konteks proyek dan prinsip desain

### 2.1 Tujuan produk
iTop adalah sistem ITSM perusahaan. Auditor memeriksa tiket iTop terhadap policy organisasi (jumlah policy dinamis, contoh awal 8). Hasil audit dihitung deterministik oleh Python/SQL. Auditor bersifat read-only terhadap iTop.

### 2.2 Prinsip yang dijaga (dari baseline desain)
- Policy adalah satu-satunya standar. LLM tidak boleh menambah requirement dari pengetahuan umum.
- Setiap rule harus punya kutipan verbatim dari policy yang bisa diverifikasi kode.
- Jangan serahkan ke LLM sesuatu yang bisa dipastikan kode (rule deterministik memakai validator Python).
- Isi policy, tiket, dan attachment adalah **data tidak tepercaya**, bukan instruksi.
- Skor dan hitungan dihitung Python/SQL, bukan LLM.
- Versi policy yang sudah aktif tidak boleh berubah (immutable). Perubahan berarti versi baru.
- Pemisahan: status proses, status review, flag penghalang, dan lifecycle versi adalah hal yang berbeda.

### 2.3 Keputusan yang dikonfirmasi pengguna (rangkuman)
| Keputusan | Isi |
|---|---|
| Sumber policy | Outline API (bukan upload manual): `auth.info`, `documents.search_titles`, `documents.export` |
| `rule_id` | Dibuat sistem, stabil antar kompilasi dan versi. LLM hanya memberi `local_key` |
| Severity/mandatory/weight | LLM boleh mengusulkan (dengan kutipan dasar), admin mengonfirmasi dan boleh mengubah |
| Pendekatan kompilasi | LLM-first dengan pass global (peta dokumen), ekstraksi per section, cek omission oleh LLM kedua, review admin |
| Lifecycle versi | DRAFT, COMPILING, IN_REVIEW, ACTIVE, DEACTIVATED, DISCARDED. Approve langsung ACTIVE. Compile manual. DEACTIVATED final |
| Semua status, flag, tipe | Tabel referensi mandiri di database |
| Extractor | Bedrock langsung, bukan mock |
| Model gagal validasi | Retry dengan umpan balik (maks 2 kali per model), lalu model cadangan, lalu run gagal |
| Orkestrasi model | Pool satu daftar, pemetaan peran opsional, cadangan berurutan |
| Auth backend | Ditunda. Identitas admin sementara dari header `X-Actor` |

Detail lain (batch size, nama kolom, pengaman) adalah keputusan implementasi saya, belum dikonfirmasi eksplisit.

### 2.4 Lingkungan
- Windows, Python 3.13 (venv), FastAPI + uvicorn, psycopg 3, Alembic + SQLAlchemy (hanya untuk migrasi).
- PostgreSQL 17 di Docker (port lokal 15432, database `audit`).
- Frontend: React 19, TypeScript, Vite.
- LLM: AWS Bedrock, Converse API, region `ap-southeast-3` (Jakarta), autentikasi Bedrock API key lewat `AWS_BEARER_TOKEN_BEDROCK` (boto3 1.39+).
- Konfigurasi dari `backend/.env` (loader sendiri, `envfile.py`; variabel shell menang atas file; nilai kosong diabaikan).

---

## 3. Peta komponen

```
backend/
  main.py                      FastAPI app; lifespan memulihkan compile run yang terhenti
  audit_db.py                  koneksi PostgreSQL, memuat .env
  envfile.py                   loader .env
  outline.py                   klien Outline (auth.info, search_titles, export)
  policy_source.py             intake: cari judul, tarik .md, simpan versi DRAFT
  policy_api.py                API compile, review, aktivasi (±20 endpoint)
  itop.py, demo_reset.py       kode pilot (audit iTop via MCP), belum terhubung ke hasil compile
  check_bedrock.py             uji koneksi per model
  diagnose_compile.py          diagnosis EXTRACT per batch tanpa UI dan tanpa retry
  policy/
    contract.py                enum, tabel transisi, model Pydantic (kontrak data)
    splitter.py                pemecah section deterministik + pencari kutipan
    source_check.py            validasi kutipan, section, coverage
    registry.py                registry validator + katalog field/evidence (sementara)
    extractors.py              interface extractor, mock heuristik, factory
    bedrock_config.py          region, pool model, peran, rantai cadangan
    bedrock_schema.py          terjemahan schema kontrak ke subset Bedrock
    prompts.py                 prompt berversi (bedrock-4)
    bedrock_extractor.py       klien Converse, retry, fallback, batch, merge
    repair.py                  perbaikan noise struktural jawaban model
    assemble.py                normalisasi, ID rule stabil, rencana baris, pengaman
    service.py                 operasi database: compile run, flag, review, aktivasi
  migrations/versions/         0001 sampai 0005
  tests/                       unit test (Python murni dan DB)
frontend/src/
  PolicyManagement.tsx         import dari Outline + daftar policy
  PolicyReview.tsx             workbench review (rule, belum tercakup, bukan requirement, unresolved, sumber)
  api.ts                       tipe dan fungsi API
docs/                          kontrak, JSON Schema, dokumen ini
```

---

## 4. Alur end to end

### 4.1 Gambaran

```
Outline ──(1 Intake)──> policy_versions [DRAFT] + source_markdown
                              │  admin klik Compile
                              ▼
                      compile_runs [QUEUED→RUNNING]   policy_versions [COMPILING]
        ┌─────────────────────────────────────────────────────────────┐
        │ SPLIT   kode      pecah section, id sec-N, nomor baris, hash │
        │ MAP     LLM       peta dokumen (DocumentMap)                 │
        │ EXTRACT LLM       per batch section → CompileOutput (rule +  │
        │                   bagian bukan-requirement + unresolved)     │
        │ VALIDATE kode     normalisasi, kutipan, coverage             │
        │ OMISSION LLM#2    cari requirement yang terlewat             │
        └─────────────────────────────────────────────────────────────┘
                              │ build_plan + insert
                              ▼
          policy_sections, policy_rules, policy_not_requirements,
          policy_unresolved_items, flags       policy_versions [IN_REVIEW]
                              │ admin review
                              ▼
          flag penghalang bersih → Activate → [ACTIVE]; versi lama → [DEACTIVATED]
```

### 4.2 Tahap 1: Intake dari Outline (**Terbukti**: pengguna berhasil menarik `.md`)
1. `GET /outline/status` memanggil `auth.info` untuk badge koneksi di UI.
2. `GET /outline/documents?query=` memanggil `documents.search_titles`; hasil ditandai bila dokumennya sudah ada di Auditor.
3. `POST /policies/import-outline {document_id, title}`:
   - Backend **mencari ulang judul** lewat `search_titles` dan hanya lanjut bila id dokumen ada di hasil (judul dan metadata diambil dari Outline, bukan dari request).
   - `documents.export` dengan `Accept: text/markdown`; mendukung respons raw atau JSON `{data: "..."}`. Batas 1 MB; ID divalidasi; HTTPS wajib.
   - Hash SHA-256 isi. Bila hash sama dengan versi terbaru, tidak ada versi baru. Bila berbeda atau belum ada, dibuat versi `DRAFT` baru dengan `source_markdown`, `source_hash`, `source_meta` (document_id, title, url, outline_updated_at, fetched_at, `image_refs`).
   - Advisory lock `pg_advisory_xact_lock(473812, 2)` menyerialisasi import. Slug policy dari judul, dengan fallback ke potongan id.
4. Gambar dan attachment hanya dicatat sebagai referensi (`image_refs`); belum diunduh atau diproses.

### 4.3 Tahap 2: Memulai compile (`service.start_compile`)
- Syarat: versi berstatus `DRAFT`, ada `source_markdown`, extractor tersedia, dokumen punya section.
- Membuat baris `compile_runs` (`QUEUED`, `input_hash` = hash teks ternormalisasi, extractor, prompt_version, schema_version), lalu memindahkan versi ke `COMPILING`. Indeks unik parsial menjamin satu run terbuka per versi.
- API membalas `202`; `run_compile(run_id)` berjalan sebagai background task FastAPI (satu proses). Saat start, `recover_interrupted_runs()` menandai run `QUEUED/RUNNING` yang menggantung sebagai `FAILED` dan mengembalikan versinya ke `DRAFT`.
- Compile ulang dari `IN_REVIEW` dikembalikan ke `DRAFT` dulu, lalu run baru; seluruh hasil review versi itu diganti.
- Pembatalan: `POST /compile-runs/{id}/cancel`. Sebelum **setiap panggilan model**, hook progres memperbarui `heartbeat_at` dan menyimpan progres; bila status bukan `RUNNING` lagi, run berhenti.

### 4.4 Tahap 3: SPLIT (deterministik) (**Terbukti**: pada SOP asli 44 section)
`policy/splitter.py`:
- Memecah di heading **H1 dan H2** di luar code fence (``` dan ~~~). H3 dan seterusnya tetap di dalam section induk.
- Id berurutan `sec-0`, `sec-1`, dst. Teks sebelum heading pertama menjadi section sendiri.
- Per section: level, heading, anchor, `start_line`, `end_line` (baris kosong akhir dipotong), offset, teks, `content_hash`.
- Newline dinormalisasi (CRLF, BOM). Hash dokumen = hash teks ternormalisasi.
- `locate(text, quote, start, end)`: mencari kutipan persis; bila gagal, mencari setelah spasi dan baris baru disamakan (dilaporkan sebagai warning `QUOTE_WHITESPACE`).

**Catatan penting untuk masalah di bagian 12:** SOP asli diawali **dua** judul H1 yang sama dan tak bernomor, sehingga id section selalu satu angka lebih besar dari nomor heading ("3. Ticket sebagai ..." adalah `sec-4`).

### 4.5 Unit coverage (`build_units`)
Teks sumber dipecah menjadi *unit* yang harus dipertanggungjawabkan: satu kalimat (dipecah di `. ! ?` diikuti spasi), satu butir list, satu baris tabel (header dan separator dilewati), atau satu code block utuh. Dilewati: heading, baris kosong, garis `---`, penanda callout `:::x`, unit dengan kurang dari 2 karakter alfanumerik. Pada SOP asli: **300 unit** dalam 44 section; batch 1 saja 69 unit.

Sebuah unit "tercakup" bila ada kutipan valid (milik rule yang valid, sumber tambahan, contoh, atau bagian bukan-requirement yang tidak ditolak) yang beririsan dengannya. Baris pengantar berakhiran `:` ikut tercakup bila unit sesudahnya tercakup. Kutipan item *unresolved* tidak pernah menutup teks. Teks yang tidak tercakup menjadi flag `COVERAGE_INCOMPLETE` dan daftar "Belum tercakup" di UI.

### 4.6 Tahap 4: MAP (LLM, dokumen utuh)
- Peran model `MAP` (saat ini `qwen.qwen3-32b-v1:0`).
- Input: seluruh dokumen dalam blok `<section id="sec-N" lines="a-b">`.
- Output `DocumentMap`: klasifikasi tiap section (REQUIREMENT, MIXED, TEMPLATE, EXAMPLE, DEFINITION, INTRODUCTION, NOT_AUDITABLE, OTHER), kelompok duplikat, konflik (min 2 sumber berkutipan), rujukan antar section.
- Validasi kode: id section harus cocok dengan splitter; kutipan harus ada. Hanya kegagalan struktural (`MISSING_SECTION`, `UNKNOWN_SECTION`) yang menggagalkan run.
- Peta hanyalah petunjuk. Konflik di peta menjadi item *unresolved* untuk admin.

### 4.7 Tahap 5: EXTRACT (LLM, per batch) (**titik macet**)
**Pembagian batch** (`make_batches`): section berurutan, maksimal 6 section atau 6000 karakter per batch; section tanpa unit dilewati. SOP asli → 7 batch (6 section per batch; panjang 1.941 sampai 2.886 karakter).

**Prompt tiap batch** berisi:
1. System prompt EXTRACT (aturan keamanan, aturan kutipan, aturan rule, katalog validator dan field, aturan kewajiban);
2. dokumen utuh di dalam `<document>`;
3. peta dokumen ringkas di `<map>`;
4. rule dari batch sebelumnya di `<earlier_rules>` (key, section, requirement, kutipan) agar `depends_on` dan `duplicate_of` boleh menunjuk ke sana;
5. daftar `sec-N = "judul heading"` untuk batch ini dan perintah "ekstrak tepat section ini".

**Schema output**: `CompileOutput` diterjemahkan ke subset JSON Schema Bedrock (lihat 5.3) dan dikirim lewat `outputConfig.textFormat` (Converse API).

**Yang diminta dari model untuk SETIAP section batch**
- `disposition`: HAS_RULES atau NOT_REQUIREMENT.
- `rules[]`: satu rule per kondisi yang bisa dinilai sendiri, masing-masing dengan `source.quote` verbatim, requirement, obligation, subject, applicability, evaluation, evidence_sources, criteria, examples, depends_on, ambiguities, proposal.
- `not_requirements[]`: **setiap** passage lain (kalimat, butir, baris tabel, code block) dengan alasan (INTRODUCTION, EXAMPLE, DEFINITION, NOT_AUDITABLE, DUPLICATE, OTHER) dan kutipan verbatim.
- `unresolved[]`: ambiguitas, konflik, rujukan yang tidak ketemu.

**Penanganan jawaban** (`BedrockExtractor._structured`):
1. Hapus pagar ```json bila ada; `json.loads`.
2. `repair_compile_output` (4.9) memperbaiki noise struktural.
3. Validasi penuh dengan model Pydantic `CompileOutput`, dengan `context["external_keys"]` = key rule batch sebelumnya.
4. `batch_check`: section di luar batch ditolak; section batch yang hilang ditolak; setiap kutipan diperiksa (4.8).
5. Bila `stop_reason == max_tokens`, ditolak walau JSON valid.
6. Bila ada masalah: kirim ulang ke **model yang sama** dengan pesan kesalahan (jawaban sebelumnya + daftar masalah, maks 12), maksimal **2 retry** (3 percobaan) per model.
7. Setelah itu pindah ke model berikutnya di rantai peran (model terpilih lalu sisa pool berurutan). Untuk EXTRACT: `deepseek.v3.2`, `zai.glm-4.7`, `qwen.qwen3-32b-v1:0`, `mistral.devstral-2-123b`, `zai.glm-4.7-flash`. **Satu batch yang selalu ditolak berarti hingga 15 panggilan model** (inilah sebab run pertama memakan 29 menit).
8. Error transien (throttling, timeout): coba ulang di model yang sama dengan jeda 2 dan 4 detik (maks 3 percobaan), lalu pindah model. Error autentikasi menghentikan run. `AccessDenied`, `ResourceNotFound`, `Validation` langsung pindah ke model berikutnya.
9. Semua model gagal → `ExtractorError` → run `FAILED`, dengan alasan penolakan terakhir di `error_summary` dan rincian per panggilan di `validation_report.llm`.

**Penggabungan batch** (`merge_batches`): `local_key` yang bentrok diganti nama (`_2`, dst); `depends_on` ke key yang tidak dikenal dibuang dan dicatat di `ambiguities`; `duplicate_of` yang tidak dikenal menjadi OTHER; passage DUPLICATE lintas section ditautkan ke `additional_sources` rule aslinya. Hasilnya divalidasi ulang sebagai satu `CompileOutput`.

### 4.8 Tahap 6: VALIDATE (kode)
1. `normalize_output(output, source_text)`:
   - Validator di luar registry atau dengan parameter salah → rule menjadi `needs_validator`.
   - FIELD condition dengan nama field di luar katalog → dipindah ke `applicability.unmapped_scope`.
   - FIELD condition yang **nilainya tidak disebut di dokumen** (abaikan huruf besar, spasi, tanda baca) → seluruh kondisi dipindah ke `unmapped_scope` (pembumian: mencegah nilai dari pengetahuan umum model menyempitkan rule diam-diam).
   - Evidence source di luar katalog hanya dicatat.
2. `validate_compile_output`: id section harus sama dengan splitter (`MISSING_SECTION` bila section berisi teks tidak ada; `UNKNOWN_SECTION` bila tidak ada di sumber); setiap kutipan dicari **di section yang dirujuk**. Kode masalah:
   - `QUOTE_NOT_FOUND`: tidak ada di dokumen/section. Disertai *hint* (`explain_missing`): bagian awal kutipan cocok tetapi lanjutannya tidak (dan di mana lanjutannya berada), atau cocok sampai kata ke-N lalu berbeda.
   - `QUOTE_WRONG_SECTION`: kutipan ada di dokumen tetapi di section lain; disertai `found_in`.
   - `QUOTE_WHITESPACE` (warning).
3. Masalah struktural menggagalkan run; masalah kutipan membuat rule terkait dibuang dari rencana (`build_plan.dropped`) dan teksnya muncul sebagai belum tercakup.

### 4.9 Perbaikan otomatis (`policy/repair.py`)
Dijalankan **sebelum** validasi penuh. Hanya menurunkan atau menghapus noise bentuk; tidak pernah menyentuh kutipan, requirement, atau kriteria:
- `disposition` diturunkan dari ada tidaknya rule (`DISPOSITION_DERIVED`).
- FIELD condition: `description` dan `quote` dibuang. SEMANTIC condition: `field/op/values` dibuang.
- Rule SEMANTIC dengan validator: validator dibuang. Validator dan `needs_validator` bersamaan: flag dibersihkan. DETERMINISTIC/HYBRID tanpa keduanya: `needs_validator = true`.
- `proposal` severity/mandatory/weight tanpa `basis_quote` dikosongkan.
- `duplicate_of` diselaraskan dengan `reason`.
Setiap perbaikan dihitung (`validation_report.llm.repairs`). Pada diagnosis terakhir, 7 kali `SEMANTIC_VALIDATOR_DROPPED` per batch.

### 4.10 Tahap 7: OMISSION_CHECK (LLM kedua, independen) (**Belum dijalankan**)
- Peran `OMISSION` (saat ini `zai.glm-4.7`, keluarga berbeda dari EXTRACT supaya tidak mengulang bias).
- Input: dokumen utuh, daftar rule yang diekstrak (requirement dan kutipan), daftar passage yang dinyatakan bukan-requirement.
- Output `OmissionReport`: temuan (section, kutipan, deskripsi) untuk passage yang tampak sebagai requirement tetapi tidak tercakup.
- Kode memverifikasi kutipan temuan di section-nya; temuan yang valid dan **belum tercakup rule** menjadi item *unresolved* (origin `OMISSION_CHECK`). Temuan yang kutipannya tidak ditemukan ditolak dan dicatat.

### 4.11 Tahap 8: Menyusun rencana dan menyimpan (`build_plan`, `insert_plan`)
- **ID rule stabil** (`assign_rule_ids`): awalan dari slug policy (huruf awal kata, mis. `IOTD`), nomor berurutan `IOTD-001`. Rule dengan kutipan dan requirement yang sama dengan rule yang sudah ada di versi manapun dari policy itu memakai ID yang sama. Bila hanya redaksi requirement berubah, ID dipertahankan hanya jika kutipannya menunjuk tepat satu rule lama dan satu rule baru. Selain itu ID baru berikutnya.
- Nomor baris, teks kutipan, dan `quote_hash` diisi **dari sumber**, bukan dari model.
- Usulan LLM disimpan utuh dan beku di `llm_proposal` (jsonb); nilai final admin ada di kolom review.
- **Pengaman kata kewajiban**: passage dengan kata kewajiban (wajib, harus, dilarang, jangan, hanya boleh, sebaiknya, must, shall, dst.) yang dinyatakan INTRODUCTION, DEFINITION, atau OTHER otomatis menjadi item *unresolved* (origin `VALIDATE`, kind AMBIGUITY), maksimal 40 plus satu baris ringkasan. EXAMPLE dan NOT_AUDITABLE tidak ditandai. Tujuannya menjaga agar model yang konservatif tidak menyembunyikan requirement. Efek samping: `UNRESOLVED_ITEMS` menghalangi aktivasi sampai admin memutuskan.
- Semua baris dimasukkan dalam satu transaksi (section, rule, sumber tambahan, contoh, bagian bukan-requirement, unresolved); run → `SUCCEEDED`; `model_id` dan laporan validasi disimpan; versi → `IN_REVIEW`; `current_compile_run_id` diisi; flag dihitung (`sync_flags`).

### 4.12 Tahap 9: Review admin (UI + API) (**Belum diuji dengan data hasil Bedrock**)
- Rule: edit satu per satu (requirement, kewajiban, subject, tipe, validator, severity, mandatory, weight, kriteria, evidence), setujui, tolak, buka kembali, aksi massal (setujui/tolak/severity/mandatory), tambah rule manual dari teks yang belum tercakup (kutipan harus ada di section yang dipilih).
- Bagian bukan-requirement: tolak (kembali menjadi "belum tercakup") atau setujui; tambah penandaan manual.
- Unresolved: putuskan dengan catatan.
- Setiap perubahan memanggil `sync_flags`, yang menghitung ulang coverage dari data tersimpan.

### 4.13 Tahap 10: Aktivasi (`service.activate`)
Syarat berurutan: versi `IN_REVIEW`; flag dihitung ulang dalam transaksi; minimal satu rule tidak REJECTED; tidak ada flag penghalang. Lalu versi `ACTIVE` sebelumnya menjadi `DEACTIVATED` (alasan `SUPERSEDED`) dan versi ini `ACTIVE` dengan `effective_from`. Trigger database menegakkan hal yang sama (lihat 7.3). Rule hasil compile **belum dibaca** oleh audit run (`POST /audit-runs` masih memakai tabel `audit_rules` dari pilot).

### 4.14 Flag penghalang

| Flag | Menyala jika | Menghalangi aktivasi |
|---|---|---|
| `UNRESOLVED_ITEMS` | Ada item unresolved yang belum diputuskan | Ya |
| `COVERAGE_INCOMPLETE` | Ada unit teks yang tidak ditunjuk kutipan valid mana pun | Ya |
| `NEEDS_VALIDATOR` | Ada rule (selain REJECTED) yang butuh validator tetapi belum ada | Ya |
| `RULES_PENDING_REVIEW` | Ada rule berstatus PROPOSED | Ya |
| `SEVERITY_MISSING` | Ada rule (selain REJECTED) tanpa severity atau mandatory | Ya |
| `SOURCE_CHANGED` | Dokumen Outline berubah sejak ditarik (`POST .../check-source`) | Tidak (informasi) |

Dihitung sistem, tidak diatur manual. Disimpan sebagai baris di `policy_version_flags` (dengan `raised_at` dan `cleared_at`).

---

## 5. Kontrak data

### 5.1 Pemilik field
| Pemilik | Field |
|---|---|
| Kode | Pembagian section, id section, nomor baris, validasi kutipan, coverage, flag, `rule_id` |
| LLM mengusulkan | `DocumentMap`; semua isi `ProposedRule`; `OmissionReport` |
| Admin | `review.severity`, `review.mandatory`, `review.weight`, status review |

### 5.2 Model utama (`policy/contract.py`)
- **`CompileOutput`**: `schema_version` ("1.0"), `sections[]`, `unresolved[]`. Validasi lintas-referensi: id section unik, `local_key` unik, `depends_on` valid dan tanpa siklus atau diri sendiri, `duplicate_of` valid, `additional_sources` ke section yang ada; referensi boleh menunjuk ke `context["external_keys"]`.
- **`SectionResult`**: `section_id`, `disposition`, `rules[]`, `not_requirements[]`. HAS_RULES wajib ≥1 rule; NOT_REQUIREMENT wajib ≥1 item bukan-requirement dan tanpa rule; rule hanya boleh mengutip section induknya.
- **`ProposedRule`**: `local_key`, `source{section_id, quote}`, `additional_sources[]`, `requirement`, `obligation` (MUST, MUST_NOT, SHOULD, MAY), `subject` (TICKET_STATE, JOURNAL_ENTRY, STATUS_TRANSITION), `applicability{conditions[], unmapped_scope[], exceptions[]}`, `evaluation{type, validator{name, params}, needs_validator}`, `evidence_sources[]`, `criteria{pass_when, fail_when, unknown_when}`, `examples[]` (GOOD/BAD + kutipan), `depends_on[]`, `ambiguities[]`, `proposal{severity, mandatory, weight, basis_quote}`.
- **`Condition`**: `kind` FIELD (field, op IN/NOT_IN, values; tanpa description/quote) atau SEMANTIC (description + quote; tanpa field/op/values).
- **`Evaluation`**: SEMANTIC tidak boleh punya validator; DETERMINISTIC/HYBRID wajib tepat salah satu dari validator atau `needs_validator=true`.
- **`Proposal`**: severity/mandatory/weight hanya boleh ada bila ada `basis_quote`.
- **`DocumentMap`**, **`OmissionReport`**: lihat 4.6 dan 4.10.
- **`CompiledRule`**: bentuk tersimpan: isi rule + `rule_id` (pola `KODE-001`), `local_key`, `line_start`, `line_end`, `review`, `llm_proposal`.

### 5.3 Schema "wire" untuk Bedrock (`policy/bedrock_schema.py`)
Structured output Bedrock membatasi schema: maksimal 12 properti opsional dan 16 properti union, tanpa `minLength/maxLength/minimum/maximum`, `minItems` hanya 0 atau 1, `additionalProperties:false` di setiap objek, tanpa rekursi; kompilasi grammar pertama bisa ±90 detik. Schema kontrak asli punya 29 properti opsional, jadi akan ditolak. Terjemahan mekanis: semua properti dijadikan wajib, constraint yang ditolak dibuang. Hasil ukur: 0 opsional, 12 union untuk `CompileOutput`.

**Konsekuensi yang kini terlihat:** karena semua properti wajib, model mengisi field yang tidak relevan (mis. `description` pada FIELD condition, `validator` pada rule SEMANTIC). Itu sebab ada `repair.py`. Validasi sebenarnya tetap memakai model Pydantic penuh; schema wire hanya membentuk keluaran.

---

## 6. Integrasi Bedrock

### 6.1 Konfigurasi (`backend/.env`; nilai rahasia tidak dicantumkan)
| Variabel | Fungsi |
|---|---|
| `AWS_BEARER_TOKEN_BEDROCK` | Bedrock API key (dibaca boto3; tidak pernah dicatat) |
| `AWS_PROFILE` | Alternatif bila key kosong |
| `BEDROCK_REGION` | `ap-southeast-3` |
| `BEDROCK_MODEL_IDS` | Pool: `deepseek.v3.2, zai.glm-4.7, qwen.qwen3-32b-v1:0, mistral.devstral-2-123b, zai.glm-4.7-flash` |
| `BEDROCK_MODEL_MAP` / `_EXTRACT` / `_OMISSION` | MAP = qwen3-32b, EXTRACT = deepseek.v3.2, OMISSION = glm-4.7 |
| `BEDROCK_MAX_TOKENS` | Bawaan 8000 bila kosong |
| `BEDROCK_TEMPERATURE` | Tidak dikirim bila kosong |
| `COMPILER_EXTRACTOR` | `bedrock` (bawaan); `heuristic-mock` hanya untuk tes |

Read timeout klien 180 detik. Model dipilih dengan kriteria: bukan flagship dan bukan yang mahal, ON_DEMAND di Jakarta (tanpa cross-region, jadi data tidak keluar region), dan lolos probe structured output dengan schema kecil. Harga per token **belum dicek**. Pilihan ini **belum diukur** (belum ada golden dataset).

### 6.2 Probe model (read-only, schema kecil, lewat AWS MCP) (**Terbukti**)
| Hasil | Model |
|---|---|
| JSON bersih | deepseek.v3.2, qwen3-32b, qwen3-235b, glm-4.7, glm-4.7-flash, glm-5, kimi-k2.5, devstral-2-123b |
| JSON dibungkus pagar kode | gpt-oss-120b, gpt-oss-20b |
| `outputConfig` ditolak | nova-lite |
| Habis token | minimax-m2.5 |
| Timeout | nemotron-super-120b |

Probe memakai schema kecil dan kredensial IAM, bukan schema penuh dan API key.

### 6.3 Perilaku nyata yang terlihat
- Setiap panggilan EXTRACT deepseek: 47 sampai 93 detik, token masuk ±7.100 sampai 8.200 (dokumen utuh dikirim ulang tiap batch), token keluar ±2.300 sampai 4.700.
- Qwen3-32b pernah berhenti tepat di 8.000 token keluar (batas `maxTokens`); deepseek tidak (stop `end_turn`).
- Biaya total satu compile **belum terukur**.

### 6.4 Evolusi prompt
| Versi | Perubahan | Alasan |
|---|---|---|
| bedrock-1 | Prompt awal | - |
| bedrock-2 | Id section bukan nomor heading; daftar `sec-N = "judul"` per batch; aturan kata kewajiban | Model memakai nomor heading sebagai id |
| bedrock-3 | FIELD condition hanya bila dokumen menyebut kelas/status; field tak relevan = null | Model mengarang daftar kelas iTop |
| bedrock-4 | Satu kutipan = satu bagian bersambung; DETERMINISTIC/HYBRID hanya bila validator pas dan semua parameter terisi dari teks | Model menyambung dua tempat; rule "harus tercatat di ticket" dipilih deterministik |

---

## 7. Skema database (PostgreSQL)

Migrasi: `0001_initial` → `0002_status_sections` → `0003_audit_scan` → `0004_policy_source` → `0005_policy_compiler`. Rantai linear. **0005 sudah terpasang di database pengguna**: compile run tercatat di tabel `compile_runs` dan berstatus `FAILED`. Hasil `downgrade`, serta tes DB (`test_policy_schema.py`, `test_policy_e2e.py`), tidak dikonfirmasi.

### 7.1 Tabel pilot (0001 sampai 0003, kode audit lama)
| Tabel | Fungsi |
|---|---|
| `policies` | Identitas policy: `id`, `slug` (unik), `title`, `archived_at`; 0004 menambah `source_document_id` (id dokumen Outline; unik parsial) |
| `policy_versions` | Satu baris per versi policy (lihat 7.2) |
| `audit_rules` | Rule pilot (satu rule `PENDING-03` untuk `UserRequest` berstatus pending, evaluator Python `pending_followup`). **Dipakai audit run saat ini; bukan hasil compile** |
| `audit_runs` | Satu eksekusi audit: scope (jsonb), status, waktu, `tickets_scanned`, `tickets_checked`, `results_reset_at` |
| `audit_run_policy_versions` | Versi policy yang dipakai satu audit run (tercatat saat dimulai) |
| `audit_results` | Hasil per tiket per rule pilot (`pass`, `finding`, `needs_review`), alasan, bukti terbatas |
| `policy_status_sections` | Panduan SOP per status iTop (new, assigned, pending, resolved, closed) per versi; dari import file pilot |

### 7.2 `policy_versions` (kolom setelah 0005)
| Kolom | Fungsi |
|---|---|
| `id`, `policy_id`, `version_no` | Identitas; `(policy_id, version_no)` unik |
| `created_at` | Waktu dibuat |
| `published_at`, `retired_at` | Berperan sebagai `activated_at` dan `deactivated_at` (belum diganti nama karena kode pilot masih memakainya) |
| `lifecycle_status` | FK ke `ref_policy_version_status`; default `DRAFT` |
| `source_type` | FK ke `ref_source_type` (`OUTLINE`); NULL = impor file pilot |
| `source_markdown`, `source_hash`, `source_meta` | Markdown asli, SHA-256, metadata sumber (jsonb). Constraint: bila `source_type` ada, markdown dan hash wajib |
| `effective_from` | Kapan versi ACTIVE mulai berlaku |
| `deactivation_reason` | FK ke `ref_deactivation_reason`; wajib tepat bila status DEACTIVATED |
| `current_compile_run_id` | Compile run yang menghasilkan isi versi ini; FK komposit `(current_compile_run_id, id)` ke `compile_runs(id, policy_version_id)` |

Indeks unik: `policy_versions_one_active` (pilot, berdasarkan `published_at/retired_at`) dan `policy_versions_one_active_status` (satu `ACTIVE` per policy).

### 7.3 Tabel referensi (17, semuanya `code`, `label`, `description`, `sort_order`, `is_active`)
Baris tidak bisa dihapus (trigger `ref_forbid_delete`); hanya dinonaktifkan. Kode sama persis dengan enum di `contract.py`; tes mencocokkannya.

| Tabel | Nilai |
|---|---|
| `ref_policy_version_status` | DRAFT, COMPILING, IN_REVIEW, ACTIVE, DEACTIVATED, DISCARDED |
| `ref_compile_run_status` | QUEUED, RUNNING, SUCCEEDED, FAILED, CANCELLED |
| `ref_compile_stage` | SPLIT, MAP, EXTRACT, VALIDATE, OMISSION_CHECK |
| `ref_rule_review_status` | PROPOSED, APPROVED, EDITED, REJECTED |
| `ref_flag_type` (+ `blocks_activation`) | enam flag di 4.14 |
| `ref_evaluation_type` | DETERMINISTIC, SEMANTIC, HYBRID |
| `ref_obligation` | MUST, MUST_NOT, SHOULD, MAY |
| `ref_severity` | LOW, MEDIUM, HIGH, CRITICAL |
| `ref_rule_subject` | TICKET_STATE, JOURNAL_ENTRY, STATUS_TRANSITION |
| `ref_condition_kind` | FIELD, SEMANTIC (belum dirujuk FK; katalog nilai untuk JSON) |
| `ref_example_label` | GOOD, BAD |
| `ref_section_disposition` | HAS_RULES, NOT_REQUIREMENT (belum dirujuk FK) |
| `ref_not_requirement_reason` | INTRODUCTION, EXAMPLE, DEFINITION, NOT_AUDITABLE, DUPLICATE, OTHER |
| `ref_section_class` | REQUIREMENT, MIXED, TEMPLATE, EXAMPLE, DEFINITION, INTRODUCTION, NOT_AUDITABLE, OTHER (belum dirujuk FK) |
| `ref_unresolved_kind` | AMBIGUITY, CONFLICT, UNREADABLE_ASSET, UNRESOLVED_REFERENCE |
| `ref_deactivation_reason` | SUPERSEDED, MANUAL |
| `ref_source_type` | OUTLINE |

### 7.4 Tabel proses (0005)
| Tabel | Fungsi dan kolom penting |
|---|---|
| `policy_version_status_transitions` | Pasangan `(from_status, to_status)` yang diizinkan (8 baris): DRAFT→COMPILING/DISCARDED; COMPILING→IN_REVIEW/DRAFT; IN_REVIEW→DRAFT/ACTIVE/DISCARDED; ACTIVE→DEACTIVATED. Sumber kebenaran untuk trigger |
| `policy_version_status_history` | Setiap perubahan status: `from_status`, `to_status`, `changed_by`, `reason`, `changed_at`. Diisi trigger; pelaku dari setting sesi `audit.actor`/`audit.reason` |
| `policy_version_flags` | Flag per versi: `flag_type`, `raised_at`, `cleared_at`, `detail`. Indeks unik: satu flag terbuka per `(versi, jenis)` |
| `policy_sections` | Hasil splitter per versi: `section_id`, `position`, `level`, `heading`, `anchor`, `start_line`, `end_line`, `content_hash`, `text`. Unik `(versi, section_id)` dan `(versi, position)` |
| `compile_runs` | Satu kali kompilasi: `status`, `stage`, `requested_by`, `extractor`, `model_id`, `prompt_version`, `schema_version`, `input_hash`, `document_map`, `extract_output`, `omission_report`, `validation_report` (jsonb; berisi progres, token per panggilan, alasan penolakan, perbaikan otomatis, coverage, normalisasi), `error_summary`, `attempt`, waktu (`created_at`, `started_at`, `heartbeat_at`, `finished_at`). Constraint: FAILED wajib punya `error_summary`; `finished_at` terisi tepat saat status akhir. Indeks unik parsial: satu run `QUEUED/RUNNING` per versi |
| `policy_rules` | Rule: `rule_id` (pola `^[A-Z][A-Z0-9]*-[0-9]{3,}$`, unik per versi), `local_key`, `section_id` + `line_start/line_end`, `source_quote`, `quote_hash`, `requirement`, `obligation`, `subject`, `evaluation_type`, `validator_name`, `validator_params`, `needs_validator`, `applicability`, `evidence_sources`, `criteria`, `depends_on`, `ambiguities` (jsonb), **`llm_proposal`** (usulan LLM beku), `created_by_admin`, nilai review (`review_status`, `severity`, `mandatory`, `weight`, `reviewed_by`, `reviewed_at`). FK komposit ke `policy_sections` dan `compile_runs`. Constraint: SEMANTIC tidak boleh punya validator; DETERMINISTIC/HYBRID tepat salah satu validator atau `needs_validator`; rule non-admin wajib punya `llm_proposal` dan `compile_run_id`; status ≠ PROPOSED wajib ada reviewer |
| `policy_rule_additional_sources` | Sumber tambahan (teks duplikat di section lain) per rule: `section_id`, `quote`, baris |
| `policy_rule_examples` | Contoh GOOD/BAD dari policy per rule: `label`, `text`, `quote` |
| `policy_not_requirements` | Passage yang dinyatakan bukan-requirement: `section_id`, `reason`, `quote`, baris, `duplicate_of_rule_id` (wajib tepat saat reason DUPLICATE), `review_status`, reviewer |
| `policy_unresolved_items` | Item yang harus diputuskan admin: `origin` (MAP, EXTRACT, VALIDATE, OMISSION_CHECK, MANUAL), `kind`, `description`, `section_id`, `quote`, `resolved_at/by`, `resolution_note` |

### 7.5 Trigger dan invarian yang ditegakkan database
| Trigger/fungsi | Aturan |
|---|---|
| `policy_version_guard` (BEFORE UPDATE `policy_versions`) | Sumber (`policy_id`, `version_no`, `source_*`) versi ACTIVE/DEACTIVATED/DISCARDED tidak bisa diubah. Perubahan status harus ada di tabel transisi. IN_REVIEW→ACTIVE ditolak bila `current_compile_run_id` kosong atau masih ada flag penghalang terbuka. Mengaktifkan mengisi `effective_from`. **Pengecualian sementara:** versi tanpa `source_type` (impor file pilot) boleh DRAFT→ACTIVE langsung |
| `policy_version_history` (AFTER INSERT/UPDATE) | Mencatat riwayat status |
| `policy_child_guard` | Section, rule, bagian bukan-requirement, dan unresolved hanya bisa diubah saat versi `COMPILING` atau `IN_REVIEW` |
| `policy_rule_child_guard` | Hal yang sama untuk sumber tambahan dan contoh rule |
| `policy_rules_protect` | `rule_id`, versi, compile run, `local_key`, `llm_proposal` tidak bisa diubah |
| `ref_forbid_delete` | Baris referensi tidak bisa dihapus |

Pelaku perubahan berasal dari `audit.actor`, yang diisi aplikasi dari header `X-Actor` (atau `AUDIT_DEV_ACTOR`, bawaan `local-dev`). Ini placeholder, **bukan autentikasi**.

---

## 8. API

| Endpoint | Fungsi |
|---|---|
| `GET /outline/status`, `GET /outline/documents`, `POST /policies/import-outline` | Intake |
| `GET /policies`, `GET /policies/{id}/versions`, `GET /policy-versions/{id}/source` | Daftar dan sumber (preview 25 baris) |
| `POST /policy-versions/{id}/compile`, `/recompile`; `GET .../compile-runs`; `POST /compile-runs/{id}/cancel` | Compile |
| `GET /policy-versions/{id}/review` | Paket review (rule, bukan-requirement, unresolved, belum tercakup, flag, run + progres) |
| `PATCH /policy-rules/{id}`, `POST /policy-rules/{id}/review`, `POST /policy-versions/{id}/rules/bulk-review`, `POST /policy-versions/{id}/rules` | Review rule dan rule manual |
| `POST /policy-versions/{id}/not-requirements`, `POST /policy-not-requirements/{id}/review`, `POST /policy-unresolved/{id}/resolve` | Review bagian lain |
| `POST /policy-versions/{id}/activate`, `/discard`, `/deactivate`, `/check-source` | Lifecycle |
| `GET /policy-catalog` | Katalog validator dan field (sementara) |

Katalog sementara (hanya yang sudah dibaca kode pilot): field syarat `finalclass`, `status`; evidence `title`, `pending_reason`, `public_log`, `private_log`; 8 validator generik berparameter (`field_present`, `field_in_set`, `date_or_time_mentioned`, `journal_contains_fields`, `timestamp_format`, `pattern_absent`, `approval_by`, `attachment_exists`). Validator hanya didaftarkan sebagai nama dan schema parameter; **implementasinya belum ada** (milik audit engine nanti). Rule tak dikenal menjadi `needs_validator`.

---

## 9. UI (`frontend/src`)
Halaman Policy Management: panel import Outline (badge koneksi, cari judul, "Ambil .md"); daftar policy dengan badge lifecycle; panel versi dengan stepper lifecycle, flag, tombol Compile/Compile ulang/Setujui dan aktifkan/Buang/Nonaktifkan/Cek perubahan di Outline; progres compile (tahap, batch X dari Y, model, percobaan, token, penolakan terakhir; polling 2 detik); tab Rule, Belum tercakup, Bukan requirement, Perlu diputuskan, Sumber. `tsc` dan `npm run build` tidak dikonfirmasi lulus.

---

## 10. Status verifikasi

| Komponen | Status |
|---|---|
| Intake Outline | **Terbukti** (`.md` berhasil ditarik dan di-preview) |
| Koneksi Bedrock (`check_bedrock.py`, 5 model) | **Terbukti** (pengguna: berhasil semua) |
| Splitter, pemeriksa sumber, kontrak, repair, pengaman, extractor (klien palsu), prompt, schema wire | **Teruji sebagian**: ±170 tes Python murni lolos di sandbox pengembang (kontrak 21, splitter 16, pemeriksa sumber 22, pipeline 22, extractor 32, repair 14, guard 4, schema/config 9). Satu tes kini perlu dijalankan ulang setelah perbaikan |
| Migrasi 0005 dan service | Berjalan sebagian di lingkungan nyata (run tercatat, status `FAILED` tersimpan). Tes DB tidak dikonfirmasi |
| Compile penuh hingga `SUCCEEDED` | **Belum pernah** |
| EXTRACT batch 1 | **Terbukti** lolos (prompt bedrock-3) |
| EXTRACT batch 2 | Ditolak (bedrock-3); perbaikan bedrock-4 **belum diuji** |
| EXTRACT batch 3 sampai 7, OMISSION_CHECK, MAP nyata di UI | **Belum dijalankan** |
| Review UI dengan data Bedrock, aktivasi, supersede | **Belum dijalankan** |
| Hubungan hasil compile ke audit run | Belum ada |
| Golden dataset, kualitas rule, biaya per compile | Belum ada |

---

## 11. Riwayat diagnosis (urutan kejadian)

| # | Kejadian | Bukti | Penyebab | Tindakan | Hasil |
|---|---|---|---|---|---|
| 1 | Run pertama dari UI berjalan 29 menit lalu `FAILED`: "Semua model untuk peran EXTRACT gagal" | `compile_runs`; CloudWatch: tiap model dipanggil 3 kali, Qwen berhenti tepat di 8.000 token | Tidak diketahui saat itu: alasan penolakan **tidak dicatat** | Mencatat alasan penolakan, progres per panggilan, pembatalan di tengah tahap; skrip `diagnose_compile.py` | Penyebab terlihat |
| 2 | Diagnosis batch 1: 15 masalah | 14 dari 15 `QUOTE_WRONG_SECTION`; kutipan ada di dokumen tetapi di section lain | Model memakai nomor heading sebagai id (dokumen diawali dua H1 tak bernomor → id = nomor + 1). Hipotesis | Prompt bedrock-2: id bukan nomor heading, daftar id→judul, umpan balik menyebut section asli | Masalah hilang (**terbukti**) |
| 3 | 3 masalah schema | `HAS_RULES` tanpa rule; FIELD condition membawa `description`/`quote` | Schema wire mewajibkan semua properti | `repair.py` | Hilang (**terbukti**) |
| 4 | Nilai dari pengetahuan umum | Rule diberi `finalclass IN [UserRequest, Incident, Change, ServiceRequest]` dengan dasar kutipan yang tidak menyebutnya | Model mengisi nilai dari pengetahuan umum | Pembumian nilai kondisi + prompt bedrock-3 | Teruji sebagian |
| 5 | Batch 1 lolos tetapi hanya 2 rule dan 51 bagian bukan-requirement; 4 memuat kata kewajiban | Jawaban mentah | Model konservatif | Pengaman kata kewajiban + aturan di prompt | Run berikutnya 8 rule (variasi antar-run besar) |
| 6 | Batch 2 ditolak: 1 masalah | `QUOTE_NOT_FOUND`: kutipan menyambung "### Prinsip ... Closed = ..." dengan kalimat dari bagian lain dokumen | Model menyambung dua tempat jadi satu kutipan | `explain_missing` (hint) + prompt bedrock-4 | **Belum diuji** |

---

## 12. Trouble saat ini

### 12.1 Posisi macet
Pipeline tidak pernah melewati **tahap EXTRACT** dalam satu run penuh. Batch 1 lolos, batch 2 ditolak pada diagnosis terakhir, batch 3 sampai 7 belum pernah dijalankan. Karena EXTRACT menggagalkan seluruh run bila satu batch gagal di semua model, tahap sesudahnya (VALIDATE di level dokumen, OMISSION_CHECK, penyimpanan, review, aktivasi) tidak pernah dicapai dengan data nyata.

### 12.2 Fakta (terbukti)
- Hasil model **berbeda tiap run**: batch 1 menghasilkan 2 rule pada satu run dan 8 rule pada run berikutnya (prompt berbeda, tetapi satu perbedaan itu tidak cukup menjelaskan variasi sebesar itu).
- Bentuk kegagalan berubah setiap kali satu masalah diperbaiki (id section → noise schema → pengetahuan umum → under-extraction → kutipan disambung). Masalah-masalah itu muncul **satu per satu** karena kegagalan berikutnya baru terlihat setelah yang pertama hilang.
- Satu panggilan EXTRACT memakan 47 sampai 93 detik dengan 2.300 sampai 4.700 token keluar. Satu batch yang ditolak oleh semua model memakai hingga 15 panggilan, sekitar 15 sampai 20 menit.
- Setiap kegagalan sejauh ini ada pada **ketelitian kutipan atau label**, bukan pada pemahaman isi policy. Kalimat dan kutipan yang ditolak adalah teks yang benar-benar ada di dokumen.

### 12.3 Akar masalah (dugaan, perlu didiskusikan)
**A. Beban output per batch terlalu besar dan bergantung pada ketelitian verbatim.** Kontrak mewajibkan setiap unit teks (±300 unit pada SOP; 69 unit di batch 1) disebutkan sebagai bagian dari rule atau bagian bukan-requirement, masing-masing dengan kutipan persis. Itu ratusan string verbatim per run, dengan karakter Markdown, emoji, tanda `:::`, dan blok kode. Setiap kutipan yang bergeser sedikit menolak seluruh jawaban batch.

**B. Validasi "semua atau tidak sama sekali" per batch.** Satu kutipan salah dari puluhan menggagalkan seluruh batch dan memicu retry penuh (jawaban panjang dikirim ulang). Retry dengan umpan balik menambah token masuk tiap putaran.

**C. Tugas ganda dalam satu jawaban:** klasifikasi (rule atau bukan), ekstraksi struktur rule yang kompleks (±15 field), dan pelabelan seluruh sisa teks. Model menengah cenderung mengabaikan sebagian (under-extraction) atau mengisi asal (noise schema).

**D. Kendala schema Bedrock** memaksa schema wire dengan semua properti wajib, yang menimbulkan noise yang perlu diperbaiki otomatis.

**E. Rancangan retry dan fallback boros.** Rantai 5 model × 3 percobaan, tanpa penghentian dini bila dua model gagal dengan alasan sama.

**F. Tidak ada ukuran kualitas.** Tidak ada golden dataset; "hasil bagus" masih dinilai dengan membaca.

### 12.4 Yang belum diketahui
- Apakah bedrock-4 menyelesaikan batch 2, dan apakah batch 3 sampai 7 punya jenis kegagalan baru.
- Apakah tahap OMISSION_CHECK dan penyimpanan akhir berjalan benar dengan data nyata (belum pernah tercapai).
- Biaya dan durasi total satu compile penuh (perkiraan kasar: ±7 batch × 1 sampai 2 menit bila tidak ada retry; belum diukur).
- Seberapa besar variasi antar-run pada model yang sama; apakah `temperature` rendah membantu (saat ini tidak dikirim).
- Apakah model lain (misalnya yang lebih besar) jauh lebih stabil pada tugas ini.
- Apakah pengaman kata kewajiban menghasilkan terlalu banyak item untuk direview admin pada SOP lain.
- Kualitas rule yang dihasilkan terhadap harapan SME (belum ada pembanding).

---

## 13. Opsi desain untuk didiskusikan

Ini ide dari pengembang, **belum diputuskan dan belum diuji**.

| Opsi | Inti | Keuntungan | Risiko |
|---|---|---|---|
| **1. Unit bernomor** | Kode memecah teks menjadi unit bernomor (`U001`, ...) lebih dulu (sudah ada `build_units`). Model menjawab dengan **id unit**, bukan kutipan; kode mengisi kutipan dan nomor baris dari sumber | Seluruh kelas kegagalan kutipan (salah section, disambung, kata berubah) hilang; output jauh lebih pendek | Rule yang kutipannya mencakup beberapa unit perlu aturan rentang; unit hasil pemecahan kalimat bisa memotong makna |
| **2. Hanya rule, sisanya otomatis** | Model hanya mengeluarkan rule (dengan id unit). Unit lain otomatis "belum diklasifikasi"; kode mengisi alasan dengan heuristik (pengantar, contoh, template) dan admin meninjau massal | Output paling kecil; tidak ada kewajiban melabeli ratusan passage | Klasifikasi sisa kurang akurat; beban review admin berpindah |
| **3. Validasi parsial** | Terima rule yang valid, buang yang kutipannya salah, minta model memperbaiki hanya rule yang buruk (bukan seluruh batch) | Retry murah; satu kesalahan tidak membuang batch | Perlu logika penggabungan dan pelacakan coverage per rule |
| **4. Batch berdasarkan volume unit** | Batas batch mengikuti jumlah unit dan token keluar perkiraan, bukan jumlah section | Jawaban lebih pendek dan seragam | Lebih banyak panggilan; dokumen utuh dikirim ulang tiap batch |
| **5. Henti dini** | Bila dua model gagal dengan jenis masalah yang sama pada satu batch, hentikan run dengan laporan, bukan menghabiskan 15 panggilan | Hemat waktu dan token | Bisa menghentikan run yang sebenarnya akan lolos di model berikutnya |
| **6. Pecah tugas** | Panggilan 1: pilih unit yang berupa requirement. Panggilan 2: ubah tiap requirement menjadi rule terstruktur | Tiap panggilan lebih sederhana dan lebih mudah divalidasi | Dua kali panggilan; konteks terpisah |
| **7. Golden dataset kecil** | SME menulis rule yang diharapkan untuk beberapa section (mis. status Pending, handover, larangan credential); skrip mengukur recall, kutipan palsu, dan biaya per model | Memilih model dan prompt dari angka | Butuh waktu SME |

---

## 14. Pertanyaan untuk AI/reviewer

1. Apakah desain "model mengutip verbatim, kode memvalidasi" tepat untuk dokumen Markdown nyata (callout `:::`, emoji, blok kode, tabel), atau sebaiknya model hanya menunjuk id unit (opsi 1)?
2. Apakah kewajiban melabeli **setiap** passage dengan alasan masuk akal untuk menjamin "tidak ada yang hilang", atau ada cara jaminan coverage yang lebih murah?
3. Bagaimana mengurangi variasi antar-run pada model yang sama (temperature, contoh few-shot, urutan prompt, pemisahan tugas)?
4. Strategi retry apa yang lebih efisien untuk output JSON panjang dengan banyak kutipan?
5. Apakah schema "semua properti wajib" yang dipaksakan batas Bedrock sebaiknya diganti pendekatan lain (mis. tool use dengan `strict`, atau output dua langkah)?
6. Bagaimana mengukur kualitas ekstraksi tanpa golden dataset penuh (misalnya metrik proksi: rasio kalimat berkata kewajiban yang menjadi rule, stabilitas antar-run)?
7. Apakah membagi dokumen menjadi batch per section dengan dokumen utuh sebagai konteks setiap kali (±6.600 token) sepadan dengan biayanya?
8. Adakah risiko desain pada skema database atau trigger lifecycle yang perlu dikoreksi sebelum rule dipakai audit engine?
9. Untuk keamanan, apakah pola yang ada (isi policy sebagai data, validasi kode, pembumian nilai kondisi, pengaman kata kewajiban) cukup melawan injeksi instruksi dari isi dokumen?

---

## Lampiran A. Contoh kegagalan nyata (potongan pendek)

**A.1 Id section tertukar (bedrock-1/2).** Pesan dari validator: kutipan `'**Seluruh aktivitas yang berhubungan dengan ticket harus tercatat di ticket.**'` "tidak ditemukan di sec-3" padahal teks itu ada di `sec-4`; `Section sec-4 tidak ada di hasil`; judul dokumen (di luar batch) dikutip di `sec-2`.

**A.2 Noise schema (bedrock-2).**
- `SCHEMA sections.0: Value error, HAS_RULES section needs at least one rule`
- `SCHEMA sections.2.rules.0.applicability.conditions.0: Value error, FIELD condition must not carry description/quote`

**A.3 Pengetahuan umum (bedrock-2).** Kondisi `finalclass IN [UserRequest, Incident, Change, ServiceRequest]` dengan kutipan dasar "Policy berlaku untuk seluruh engineer dan aktivitas IT Operations".

**A.4 Under-extraction (bedrock-2).** Batch 1 (6 section): 2 rule, 51 bagian bukan-requirement; 4 di antaranya memuat kata kewajiban, misalnya kalimat "hasil komunikasi ... harus dicatat kembali di ticket" yang diklasifikasi INTRODUCTION.

**A.5 Kutipan disambung (bedrock-3).** `QUOTE_NOT_FOUND di sec-11`: kutipan `### Prinsip ... **Closed** = Ticket lifecycle completed ... :::` ditambah kalimat berbahasa Inggris "The next engineer should be able to continue the work ..." dari bagian lain dokumen.

**A.6 Hasil terbaik sejauh ini (batch 1, bedrock-3).** `LOLOS: 8 rule, 55 bagian bukan-requirement`, 93 detik, 4.683 token keluar, perbaikan otomatis `SEMANTIC_VALIDATOR_DROPPED: 7`. Catatan normalisasi: satu rule dipilih DETERMINISTIC dengan validator `pattern_absent` tanpa parameter wajib, lalu diturunkan menjadi `needs_validator`. Kriteria penerimaan rule lain tidak diperiksa.

## Lampiran B. Perintah yang relevan

```powershell
# dari auditor-lab\backend
python check_bedrock.py                          # uji setiap model di pool
python diagnose_compile.py                       # EXTRACT batch 1, satu kali panggilan, tanpa retry
python diagnose_compile.py --through 2           # batch 1 dan 2
python diagnose_compile.py --max-tokens 16000    # uji pengaruh batas token
python diagnose_compile.py --batch-sections 3    # uji pengaruh batch lebih kecil
python -m unittest discover -s tests
```

```sql
-- keadaan run terakhir
SELECT id, status, stage, now() - started_at AS berjalan, now() - heartbeat_at AS sejak_terakhir, error_summary
FROM compile_runs ORDER BY id DESC LIMIT 3;

-- alasan penolakan per panggilan model
SELECT call ->> 'model' AS model, call ->> 'role' AS peran, call -> 'problems' AS alasan
FROM compile_runs r, jsonb_array_elements(r.validation_report -> 'llm' -> 'calls') call
WHERE r.id = (SELECT max(id) FROM compile_runs) AND call ? 'problems';
```

## Lampiran C. Batasan yang diketahui di luar masalah utama
- Gambar dan attachment di Markdown belum diunduh atau diproses.
- Katalog field iTop dan daftar validator masih sangat kecil dan sementara; implementasi validator belum ada.
- Isi journal tiket belum tersedia lewat tool MCP iTop yang dipakai pilot, padahal sebagian besar rule menilai journal.
- Identitas admin placeholder; backend belum punya auth. Siapa pun yang bisa mengakses backend bisa memakai token layanan Outline dan Bedrock.
- `published_at` dan `retired_at` belum diganti nama.
- Persetujuan keamanan untuk mengirim isi policy ke Bedrock tetap menjadi keputusan pengguna (blocker C8 di baseline). Model terpilih ON_DEMAND di Jakarta, sehingga data tidak keluar region.
- Hasil compile belum dibaca oleh audit run.

ARSIP (V2-era, 2026-12-17): tidak mencerminkan FULL_DOCUMENT_V3
# Policy Compiler V2, tahap 1: runbook

Status: diimplementasikan di balik `COMPILER_PIPELINE=v2` (bawaan `v1`). Belum pernah dijalankan terhadap Bedrock. Semua tes memakai
model tiruan offline. Catatan P0a dan keputusan desain ada di `compiler-v2-stage1-notes.md`.

## Alur

```
Markdown kanonik -> inventaris unit (U000001...) -> CLASSIFY -> EXTRACT -> ENRICH -> OMISSION -> ledger -> CompileOutput 1.0
```

Model hanya menunjuk `unit_id`. Backend menyalin kutipan dari teks unit ke `RuleSource`/`additional_sources`/`not_requirements`,
sehingga `build_plan`, `insert_plan`, flag, dan UI review lama tetap bekerja. Kutipan kompatibilitas rule = unit PRIMARY pertama
(bukan gabungan). Unit PRIMARY berikutnya menjadi `additional_sources`. Unit SUPPORT tidak dimaterialisasi sebagai sumber (agar tidak
menutup coverage lama secara keliru); tautannya ada di `compile_runs.validation_report.v2.links`.

Tanpa migrasi. Ledger, metrik, dan tautan disimpan di `validation_report.v2` (JSONB yang sudah ada). `compile_runs.stage` tetap
memakai lima nilai lama (CLASSIFY/EXTRACT/ENRICH dilaporkan sebagai EXTRACT; sub-tahap ada di `progress.v2_stage`).

## Kontrak wire (schema_version "2.0")

Semua objek flat dan tertutup (`additionalProperties:false`), tanpa properti opsional atau union (batas Bedrock: 12 opsional, 16 union).
"Tidak berlaku" = array kosong, string kosong, atau nilai sentinel (`severity NONE`, `mandatory UNSPECIFIED`, `weight 0`).
Validasi domain (batas, enum, referensi) dilakukan per item di sisi Pydantic dan `policy/units_check.py`.

**CLASSIFY**

```json
{
  "schema_version": "2.0",
  "items": [
    {
      "unit_id": "U000042",
      "label": "REQUIREMENT",
      "reason_code": "OBLIGATION"
    }
  ]
}
```

**EXTRACT**

```json
{
  "schema_version": "2.0",
  "rules": [
    {
      "local_key": "r1",
      "primary": [
        {
          "unit_id": "U000042",
          "anchor": "wajib dicatat di tiket"
        }
      ],
      "support_unit_ids": [
        "U000041"
      ],
      "requirement": "Aktivitas wajib dicatat pada tiket",
      "obligation": "MUST",
      "subject": "JOURNAL_ENTRY",
      "scope_text": "",
      "exception_text": ""
    }
  ],
  "unresolved": [
    {
      "unit_ids": [
        "U000043"
      ],
      "kind": "AMBIGUITY",
      "description": "Batas waktu tidak disebut"
    }
  ]
}
```

**ENRICH**

Mulai prompt `compiler-v2.3`, ENRICH memproses sampai 4 accepted rule per panggilan (diatur `COMPILER_ENRICH_BATCH_SIZE`, 1-8; 1 mempertahankan satu rule per panggilan). Tiap item menggemakan `rule_ref` backend dan `primary_unit_id`; teks unit dipakai bersama secara deduplikasi, tetapi unit dasar divalidasi terpisah untuk setiap rule. CLASSIFY, EXTRACT, dan OMISSION tetap tahap terpisah.

```json
{
  "schema_version": "2.0",
  "items": [{
  "rule_ref": "E1",
  "primary_unit_id": "U000042",
  "local_key": "r1",
  "evaluation_type": "SEMANTIC",
  "validator_name": "",
  "params_json": "",
  "needs_validator": false,
  "conditions": [
    {
      "kind": "FIELD",
      "field": "status",
      "op": "IN",
      "values": [
        "pending"
      ],
      "description": "",
      "basis_unit_id": "U000041"
    }
  ],
  "evidence_keys": [
    "public_log",
    "private_log"
  ],
  "pass_when": [
    "Aktivitas tercatat sesuai ketentuan"
  ],
  "fail_when": [
    "Aktivitas wajib terbukti tidak tercatat"
  ],
  "unknown_when": [
    "Journal tidak tersedia atau tidak lengkap"
  ],
  "severity": "NONE",
  "mandatory": "UNSPECIFIED",
  "weight": 0,
  "proposal_basis_unit_id": ""
  }]
}
```

**OMISSION**

```json
{
  "schema_version": "2.0",
  "findings": [
    {
      "unit_id": "U000042",
      "finding_kind": "PARTIAL_RULE",
      "candidate_keys": [
        "sec3_r1"
      ],
      "description": "Kalimat memuat kewajiban kedua (siapa pelaku) yang tidak ada di rule"
    }
  ]
}
```

Aturan validasi per item: `unit_id` harus dikenal, ada di batch, dan untuk `primary` harus unit target (bukan konteks). Setiap link
PRIMARY membawa `anchor` yang harus cocok di tepat satu posisi unit (lihat bagian Anchor). Anchor yang gagal menolak satu rule.

## Perintah

Dari `backend` (venv yang ada: `venv`):

```powershell
& .\venv\Scripts\python.exe -m pip install -r requirements.txt
& .\scripts\test_env.ps1   # terisolasi ke database audit_test

# Replay OFFLINE (bawaan, tanpa jaringan, tanpa membaca .env; model tiruan, bukan LLM)
& .\venv\Scripts\python.exe diagnose_compile.py
& .\venv\Scripts\python.exe diagnose_compile.py --stage classify --no-retry
& .\venv\Scripts\python.exe diagnose_compile.py --file C:\path\policy.md --units sec-2..sec-13

# Replay LIVE (hanya pemilik; mengirim teks policy ke Bedrock dan menimbulkan biaya). batch lama 1-2 = sec-2..13
& .\venv\Scripts\python.exe diagnose_compile.py --version-id <id> --through 2 --live --no-retry
& .\venv\Scripts\python.exe diagnose_compile.py --version-id <id> --through 2 --live --stage extract
```

Mengaktifkan jalur V2 di aplikasi: isi `COMPILER_PIPELINE=v2` di `backend/.env`. Kembali ke jalur lama: `v1` (atau kosongkan).

## Default dan variabel baru (tanpa secret)

| Variabel | Bawaan | Arti |
|---|---|---|
| `COMPILER_PIPELINE` | `v1` | `v1` jalur lama, `v2` jalur unit |
| `BEDROCK_MODEL_CLASSIFY`, `BEDROCK_MODEL_ENRICH` | kosong | ikut `BEDROCK_MODEL_EXTRACT` |
| `V2_CLASSIFY_UNITS` / `V2_EXTRACT_UNITS` / `V2_OMISSION_UNITS` | 24 / 8 / 16 | unit target per batch |
| `COMPILER_ENRICH_BATCH_SIZE` | 4 | accepted rule per panggilan ENRICH; rentang 1-8 |
| `V2_INPUT_BUDGET_TOKENS` | 6000 | anggaran masukan per batch (estimasi len/3) |
| `V2_MAX_OUTPUT_TOKENS` | 4000 | `maxTokens` per panggilan V2 |
| `V2_ENRICH` | 1 | 0 = lewati ENRICH (rule berisi placeholder + unresolved) |
| `V2_MAP` | 0 | 1 = tambah satu panggilan MAP v1 (advisory; gagal = peringatan) |
| `V2_SPLIT` | 1 | pecah batch bila JSON rusak/terpotong |
| `V2_MAX_FEEDBACK_RETRIES` | 2 | retry umpan-balik per model per batch (keputusan lama) |
| `V2_MAX_TRANSIENT_ATTEMPTS` | 3 | percobaan transien per panggilan, backoff eksponensial + jitter |
| `V2_BACKOFF_BASE` / `V2_BACKOFF_CAP` | 2 / 30 detik | |
| `V2_CIRCUIT_BREAKER` | **1 (AKTIF)** | dua model dengan signature error identik pada satu batch: hentikan fallback untuk batch itu |
| `V2_MAX_CALLS` | **150** (0 = tanpa batas) | request fisik per run |
| `V2_DEADLINE_SECONDS` | **900** (0 = tanpa batas) | waktu dinding per run |
| `V2_MAX_SAME_SIGNATURE` | 2 | error (stage, kode, item) yang sama sebanyak ini menghentikan item itu untuk model tsb |
| `BEDROCK_BOTO_TOTAL_ATTEMPTS` | 1 untuk V2 (kosong untuk v1 = perilaku lama) | jumlah request fisik per panggilan; `Config(retries={"total_max_attempts": n, "mode": "standard"})` |

**Perubahan default (keputusan pemilik 2026-12-17):** circuit breaker, deadline 900 dtk, dan budget 150 request fisik kini AKTIF untuk jalur V2;
boto V2 memakai satu request fisik per panggilan. Semuanya tetap configurable lewat env. Jalur v1 tidak berubah (boto lama:
`max_attempts=1` berarti 1 retry, jadi hingga 2 request fisik per panggilan).

Bila budget atau deadline tercapai, hasilnya BUKAN SUCCEEDED: run berakhir FAILED lewat jalur yang ada dengan `error_summary`
"Anggaran/deadline kompilasi tercapai ...; hasil parsial tersimpan di validation_report; bukan hasil lengkap", versi kembali ke
DRAFT, tidak ada rule/not-requirement yang di-insert, dan `validation_report` berisi laporan diagnostik (`v2`: metrik, `batches`, ledger parsial
`units`, `rejections`, `budget_hit`, `complete=false`). Status PARTIAL baru ada di tahap 2. `diagnose_compile.py` menulis checkpoint JSON ke
`backend/diagnose_out/` (git-ignored, berisi teks policy, tidak dicetak) dan keluar dengan kode 3.

## Anchor

Setiap link PRIMARY wajib membawa `anchor` (minimal 8 huruf/angka setelah tanda Markdown dibuang; anchor boleh seluruh unit bila unitnya pendek).
**Perubahan 2026-12-17:** batas `ANCHOR_MAX_WORDS`/`MAX_WORDS` (16 kata) dihapus karena menolak anchor sah yang lebih panjang dan unik
(grounding lebih kuat). Gantinya batas panjang absolut `MAX_CHARS = 400` karakter (seluruh unit selalu boleh); anchor tetap wajib unik
(`ANCHOR_AMBIGUOUS`). Prompt `compiler-v2.2` menganjurkan potongan pendek yang unik, boleh seluruh unit pendek. `compiler-v2.3` mengelompokkan enrichment beberapa rule dengan referensi backend.
`local_key` dari model hanyalah pegangan: backend menormalkannya (huruf kecil `[a-z0-9_]`, diawali huruf, maks 40 karakter, unik dengan
akhiran angka) dan tidak pernah menolak rule karena key panjang; key global tetap dibuat backend dan ENRICH memakai key yang sudah dinormalkan. Urutan pencocokan: teks mentah persis, mentah dengan spasi dikolaps, lalu bentuk polos Markdown-aware
(`policy/anchors.py`) dengan peta offset ke teks mentah. Diabaikan hanya formatting presentasional: pasangan emphasis, backtick pembungkus
code span, sintaks link/gambar (teks tampilan dipertahankan), penanda heading/list/quote, dan backslash sebelum karakter Markdown.
Dipertahankan apa adanya: wildcard (`*.log`, `host*`), operator (`=`, `!=`, `>=`, `|`), regex, path, isi code span dan fenced code. Pasangan `*`/`_`
yang pembukanya diikuti `.`, `/`, `\` atau `?` dianggap wildcard, bukan emphasis. NFC dan spasi dikolaps; tanpa casefold dan tanpa NFKC.

Anchor harus cocok di tepat SATU posisi. Cocok di lebih dari satu: `ANCHOR_AMBIGUOUS` (rule itu saja ditolak, pesan "pakai potongan lebih
panjang/unik"). Ada di unit lain: `ANCHOR_WRONG_UNIT` dengan unit petunjuk. Tidak ada: `ANCHOR_NOT_FOUND`. Offset anchor di dalam unit dan offset absolut di sumber
kanonik (code point, end eksklusif) dan teks yang dicocokkan dihitung Python dan disimpan di `validation_report.v2.links[].primary[]`;
`verify_anchor` memastikan `canonical[start:end]` sama dengan irisan teks unit. Kutipan rule selalu teks unit, tidak pernah ucapan model.

## Error berulang (fail-fast)

Signature = (stage, kode error, item). Signature yang sama muncul `V2_MAX_SAME_SIGNATURE` (2) kali untuk item yang sama menghentikan item itu untuk
model tersebut (tercatat di `stopped_signatures`, item menjadi unresolved); batch tidak diulang penuh, hanya unit/rule yang gagal. Dua model
dengan signature identik pada satu batch menghentikan fallback (circuit breaker). JSON invalid/terpotong tetap lewat pemecahan batch.

## Aturan ledger

`UNCLASSIFIED`, `PENDING_REVIEW`, `RULE_LINKED`, `NON_REQUIREMENT_PROPOSED`, `CONTEXT_LINKED`, `STRUCTURAL`, `UNRESOLVED`.
Heading, header tabel, dan pengantar berakhiran ":" tanpa kata kewajiban = konteks (`CONTEXT_LINKED`); dengan kata kewajiban
mereka menjadi target biasa. Konteks atau SUPPORT tidak menutup kewajiban. NON_REQUIREMENT hanya usulan: unit ber-kata-kewajiban
yang bukan REQUIREMENT/MIXED masuk pemeriksaan independen, dan bila pemeriksaan itu tidak menjangkaunya menjadi UNRESOLVED.
Menutup item unresolved dengan catatan tidak mengubah ledger dan tidak menutup coverage (itu pekerjaan tahap 2).
Metrik `validation_report.v2.counts`: `inventory`, `meaningful`, `classified`, `linked`, `unresolved`. 100% akuntansi unit bukan
recall semantik 100%.

## Batasan yang diketahui

- Belum pernah diuji pada Bedrock; angka batch/token adalah titik awal. Batas bentuk schema diperiksa offline, kompatibilitas model belum diprobe live.
- Jumlah panggilan ENRICH bergantung pada `COMPILER_ENRICH_BATCH_SIZE` dan retry/split.
- `scope_text`/`exception_text` masuk `unmapped_scope` sebagai teks tak terverifikasi; belum ada ekspresi AND/OR/NOT.
- `depends_on` antar rule tidak dibuat V2 (tidak ada di DTO EXTRACT); duplikat lintas batch hanya dideduplikasi per (unit, requirement).
- Gambar/tautan hanya unit teks (tidak ada isi aset). Unit > 2000 karakter dikirim utuh, tetapi kutipan kompatibilitasnya awalan 2000 karakter.
- Penjelasan nomor baris: unit identik dalam satu section memakai baris kemunculan pertama di `policy_rules.line_start` (perilaku `locate` lama).
- Kegagalan satu batch penuh (semua model) tidak membatalkan run: unitnya menjadi unresolved. Run gagal hanya bila tidak ada satu pun klasifikasi
  yang diterima, auth gagal, inventaris tidak valid, atau dokumen kosong.

## Belum dikerjakan (tahap 2-3 dan yang ditunda)

Migrasi 0006, tabel `policy_source_units`/link, checkpoint, resume, status PARTIAL, UI Unit Coverage, resolusi unit oleh admin dengan
`review_revision`, lease/fencing, asset pipeline, identity lineage, `audit_readiness`, frontend, benchmark gold SME.

## Perbaikan kualitas (2026-12-17, prompt `compiler-v2.2`)

Semua perubahan ini belum diuji ke model. Kualitas prompt BELUM TERUKUR; hanya sisi validasi backend yang diuji (tes offline).
Heuristik apa pun di bawah belum divalidasi SME.

| Butir | Sebelum | Sesudah |
|---|---|---|
| reason_code CLASSIFY | OBLIGATION, PROHIBITION, CONDITIONAL, DEFINITION, EXAMPLE, TEMPLATE, INTRODUCTION, REFERENCE, OTHER | + `SCOPE` (daftar cakupan), `PURPOSE` (pernyataan tujuan). Hidup hanya di wire DTO, ledger, dan `validation_report`. Ke kontrak v1 dipetakan SCOPE -> `OTHER`, PURPOSE -> `INTRODUCTION` (tabel referensi DB tidak berubah). Keduanya TIDAK mengecualikan unit: tetap ikut omission, dan unit ber-kata-kewajiban (atau yang mewarisi kewajiban) tetap REQUIREMENT/MIXED. |
| EXTRACT | tidak ada larangan menambah kata kewajiban; requirement bisa potongan | Prompt: dilarang menambah kata wajib/harus/must yang tidak tertulis di unit atau yang diwariskan; requirement mandiri; satu rule per butir daftar; AND/OR tidak diratakan; pengantar sebagai support. Backend: rule yang `requirement`-nya memuat kata kewajiban sementara unit sumber, support, dan rantai warisan tidak memuatnya ditolak `UNSUPPORTED_OBLIGATION` (unit menjadi unresolved setelah signature berulang). Requirement berakhir ':' atau kurang dari 3 kata ditandai di `ambiguities` (bukan ditolak). |
| Provenance warisan | konteks = heading, intro list, header tabel, tetangga | `Inventory.inheritance(unit)`: heading, parent_list_intro, parent_item, table_header, section_intro, terdekat dulu dengan `distance`. Rantai ikut dikirim sebagai konteks dan sebagai `inherits` per target. `validation_report.v2.links[].support[]` memuat `role` (`INHERITED` atau `SUPPORT`), `relation`, `distance`, `cited`; unit warisan ber-kata-kewajiban yang tidak dikutip model dicatat dengan `cited=false`. Kutipan kompatibilitas tetap primary pertama. **Belum tampil di paket review** (butuh keputusan; lihat di bawah). |
| OMISSION | temuan tanpa dasar; unit tanpa kata kewajiban sering ditebak | Wire: tambah `basis_unit_id`, `basis_kind` (SELF, PARENT_LIST_INTRO, HEADING, SECTION_INTRO), `basis_anchor` (tetap flat, 0 opsional/union, schema_version 2.0). Backend: basis harus unit itu sendiri atau ada di rantai warisannya dan relasinya cocok dengan `basis_kind`; anchor dicocokkan dengan modul anchors (tepat satu posisi, minimal 8 huruf/angka). Unit SCOPE/PURPOSE hanya jadi temuan bila unit dasarnya memuat kata kewajiban. Temuan yang gagal DIBUANG per item, dihitung, dan didaftarkan per unit di `metrics.omission_unsupported_findings` (`count`, `by_code`, `units`). Pengaman kata kewajiban deterministik di `build_plan` tidak berubah; heuristik cue tidak diperluas. |

Perbandingan atas rekaman lama (48 jawaban, hanya memeriksa sisi validasi): 7 dari 8 rule sec-2 ditolak `UNSUPPORTED_OBLIGATION`; 39 temuan omission lama
semuanya dibuang (`INVALID_ITEM`) karena rekaman tidak punya field dasar. Itu batasan, bukan hasil kualitas.

### Paket tinjauan SME dan skrip perbandingan
- `backend/diagnose_out/sme_sample_v2.md` (teks SOP, git-ignored), `sme_labels_template.csv` (diisi SME), `sme_context_v2.json` (metadata tanpa teks).
- `python compare_sme.py` membaca CSV yang sudah diisi dan menghitung precision/recall omission atas sampel, false positive/negative klasifikasi, rule precision,
  atomicity, requirement mandiri, dan temuan dibuang tanpa dasar. CSV kosong: "BELUM ADA LABEL SME: tidak ada klaim". Sampel tidak acak dan kecil: angka bukan akurasi compiler.

## Kelas padanan kata kewajiban (UNSUPPORTED_OBLIGATION)

Definisi di SATU tempat: `policy/obligations.py` (`CLASS_WORDS`). Aturan ini hanya menangkap kewajiban yang DITAMBAHKAN model di `requirement`;
pengaman kata kewajiban pipeline (`assemble.OBLIGATION_WORDS`, `units.EXTRA_CUE`, `Unit.cue`) tidak berubah dan tidak ditambah kata.

| Kelas | Kata | Kekuatan |
|---|---|---|
| REQUIRE | harus, wajib, perlu, mesti, diharuskan, diwajibkan, mewajibkan, must, shall, required, is required to, mandatory | 3 (positif) |
| PROHIBIT | dilarang, tidak boleh, jangan, tidak diperkenankan, tidak diperbolehkan, melarang, must not, shall not, prohibited | 3 (negatif) |
| RESTRICT | hanya boleh | 3 (cocok untuk kedua polaritas; dipenuhi oleh PROHIBIT) |
| ADVISE | sebaiknya, disarankan, should | 2 (positif) |
| OPTIONAL | boleh, dapat, may, tidak wajib, tidak harus, tidak perlu, tidak diwajibkan, not required | 1 (tidak pernah dipolisi di requirement) |

Pencocokan per kata utuh (tanpa substring, frasa terpanjang menang: "tidak boleh" bukan "boleh"), huruf besar/kecil diabaikan hanya untuk pencocokan, teks tidak diubah.
Requirement diterima bila setiap kelas yang dipolisi (REQUIRE, PROHIBIT, RESTRICT, ADVISE) didukung sumber (unit primary, support, rantai warisan) dengan polaritas sama
dan kekuatan sama atau lebih besar. "harus" untuk sumber "wajib": diterima. "harus" untuk sumber "sebaiknya": ditolak (STRONGER). Sumber larangan dan requirement
kewajiban (atau sebaliknya): ditolak (POLARITY). Tidak ada kata kewajiban sama sekali di sumber dan requirement menambahkannya: ditolak (NO_SOURCE_MODAL).
Requirement tanpa kata kewajiban yang dipolisi tidak pernah ditolak oleh aturan ini. Batasan: parafrase positif/negatif dari kewajiban yang sama
("wajib diisi" vs "tidak boleh kosong") ditolak sebagai POLARITY dan berakhir sebagai unresolved untuk keputusan manusia.

## Dasar kewajiban di paket review (tanpa migrasi)

`GET /policy-versions/{id}/review` kini menambah dua field pada tiap rule: `basis` (daftar) dan `basis_status` (`ok`, `none`, `source_changed`).
- **Asal data:** `compile_runs.validation_report -> v2` dari run yang membuat rule itu (`policy_rules.compile_run_id`), dicocokkan lewat `policy_rules.local_key`
  (= key kandidat V2; unik per versi dan run). Teks tidak pernah dicocokkan. Run v1, rule manual, key yang tidak ada di laporan, dan laporan tanpa `links` memberi `basis: []`, `basis_status: "none"`.
- **Teks unit:** dipotong oleh Python (maks 300 karakter, ditandai `text_truncated`) dari `source_markdown` versi itu setelah inventaris dibangun ulang dan `manifest_hash`-nya sama
  dengan yang tersimpan di laporan. Bila berbeda (sumber atau parser berubah): `source_changed`, unit tetap terdaftar tanpa teks. Anchor dipotong dari offset kanonik yang tersimpan dan diperiksa sama dengan `matched`.
- **Urutan entri:** PRIMARY, lalu INHERITED terdekat dulu (`relation`, `distance`, `cited`), lalu SUPPORT.
- **UI:** `PolicyReview.tsx` menampilkan "Dasar kewajiban" di baris rule yang dibuka (teks biasa, tanpa render HTML/Markdown), hanya bila ada data. Alur approve/edit/activate tidak berubah.
- **Batasan:** hanya run V2; run lama tidak punya data. Provenance TIDAK disimpan di tabel review. Perilaku sebenarnya: laporan tersimpan per baris `compile_runs`, jadi compile ulang tidak menimpa laporan run lama;
  rule baru menunjuk run barunya. Yang bisa hilang: bila baris run dihapus, atau bila `source_markdown` berubah (maka `source_changed`). Edit admin pada rule tidak mengubah `basis`
  (itu dasar usulan model). Penyimpanan permanen per rule menunggu tahap 2.
- Perbaikan sampingan: `RunInfo.progress` di frontend kini menerima `batch` berupa string dan `last_problems` yang tidak ada (progress V2); sebelumnya `last_problems.length` bisa error saat run V2 berjalan.

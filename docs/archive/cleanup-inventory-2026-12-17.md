# Inventaris Rapikan Repo: auditor-lab

Dibuat 2026-12-17. Hanya baca: tidak ada file repo yang diubah. Sumber bukti: pemindaian AST (`backend\diagnose_out\tmp_v3\inv_scan.py`, keluaran mentah `inv_out.txt`), `git status/ls-files/check-ignore`, dan pembacaan kode. Graf codebase-memory yang terindeks adalah proyek lain (`Netops-policy`), jadi graf tidak dipakai.

Konvensi: `file:baris` merujuk berkas di `backend\` kecuali ditulis lain. "PROD" = diimpor kode non-tes non-CLI.

## 0. Temuan pendahuluan yang memengaruhi semua langkah

| # | Fakta | Bukti |
|---|---|---|
| a | Git hanya punya 1 commit (`befe856`). **Hampir semua kode V1/V2/V3 BELUM ter-commit**: `backend/policy/`, `backend/tests/` (seluruhnya), `backend/scripts/`, migrasi 0004-0006, `policy_api.py`, `policy_source.py`, `outline.py`, `envfile.py`, `source_text.py`, `check_bedrock.py`, `compare_sme.py`, `diagnose_compile.py`, `docs/`, 3 file frontend baru, `opencode.json` berstatus `??` (untracked). | `git status --short`, `git ls-files` (hanya 31 file tracked, semuanya dari commit awal) |
| b | Memindahkan file tanpa commit lebih dulu berarti `git mv` tidak bisa dipakai untuk riwayat dan tidak ada titik kembali. | turunan dari (a) |
| c | `.gitignore` root berisi `it-operations-ticket-documentation-handover-policy.md` (SOP sumber). File itu tidak ada di repo, tetapi dirujuk `backend\README.md` (`import_policy.py ../it-operations-...md`) dan tes `tests\test_policy_splitter.py:136` (di-skip bila tak ada). | `.gitignore:1`, `git check-ignore -v` |
| d | Postgres memakai **named volume** Docker `audit_data` (bukan bind mount). Memindahkan `compose.yaml` ke folder lain mengubah nama project Compose, sehingga volume baru yang kosong akan dibuat. Data tampak hilang. | `backend\compose.yaml` (`volumes: audit_data`) |
| e | Venv aktual `backend\venv`; `HANDOVER.md:15-43` dan README menyebut `.venv313`. | `HANDOVER.md` baris 15, 19, 23, 43 vs `.gitignore:2` |

## 1. Peta repo

```
auditor-lab/
  .gitignore                (tracked, M)   AGENTS.md (tracked)   HANDOVER.md (tracked, 14.8 KB)
  opencode.json             (untracked)    .kiro/settings/mcp.json (ignored)
  backend/
    *.py di root (14 modul, lihat bagian 3)  README.md  requirements.txt  alembic.ini  compose.yaml  .env.example
    migrations/{env.py, script.py.mako, versions/0001..0006}
    policy/        33 modul + __init__.py (kosong) + fixtures/ (6 file)
    scripts/       run_backend_test_db.{py,ps1}  test_env.{py,ps1}
    tests/         35 file test_*.py + 3 file dukungan (v2_support, v3_support, v3_db_support); TANPA __init__.py
    diagnose_out/  60 file (ignored)   backups/ 2 file (ignored)   venv/ (ignored)
  docs/            14 file (11 .md + 3 .schema.json)
  frontend/
    src/ (9 file)  index.html  package.json  package-lock.json  tsconfig.json  vite.config.ts  README.md
    dist/ node_modules/ (ignored)
```

### File `.py/.ts/.tsx` > 300 baris (hitungan baris dari skrip)

| File | Baris | Catatan |
|---|---|---|
| `policy\v2_runner.py` | 757 | V2 |
| `policy\service.py` | 746 | percabangan LEGACY/V2/V3 |
| `policy\units.py` | 623 | V2 |
| `policy\contract.py` | 617 | bersama |
| `policy\full_document_compiler.py` | 581 | V3 |
| `policy_api.py` | 549 | API policy (V1+V3) |
| `policy\prompts.py` | 472 | V1/V2 |
| `policy\units_check.py` | 475 | V2 |
| `policy\bedrock_extractor.py` | 414 | bersama |
| `diagnose_compile.py` | 456 | CLI |
| `main.py` | 392 | |
| `policy\full_document_review.py` | 392 | V3 |
| `policy\anchors.py` | 350 | V2, dipakai V3 |
| `policy\source_check.py` | 336 | V1 |
| `policy\full_document_contract.py` | 334 | V3 |
| `policy\v2_assemble.py` | 328 | V2 |
| `policy\wire_v2.py` | 322 | V2 |
| `policy\full_document_enrich.py` | 307 | V3 |
| `migrations\versions\0005_policy_compiler.py` / `0006_full_document_v3.py` | 611 / 584 | JANGAN SENTUH |
| tes: `test_policy_v2_pipeline` 700, `test_policy_bedrock_extractor` 466, `test_policy_contract` 384, `test_policy_v2_quality` 382, `test_policy_units_check` 340, `test_policy_v3_compiler` 310 | | |
| `frontend\src\PolicyReviewV3.tsx` 593, `PolicyReview.tsx` 550, `api.ts` 383, `main.tsx` 319 | | |

File > 500 baris (produksi, di luar migrasi): `v2_runner`, `service`, `units`, `contract`, `full_document_compiler`, `policy_api`, `PolicyReviewV3.tsx`, `PolicyReview.tsx`.

## 2. Artefak non-kode

Ukuran dihitung dengan `Get-ChildItem -Recurse`; status dari `git check-ignore -v` dan `git status`.

| Item | Ukuran | Status git | Bukti / catatan |
|---|---|---|---|
| `backend\diagnose_out` | 60 file, 0,2 MB | ignored | `backend/.gitignore:6`. Berisi keluaran model (`v2_*_deepseek.v3.2.json`), `sme_*`, `cleanup_*.json`, `tmp_v3\`. Mengandung teks policy, jangan dibagikan. Dua CLI menulis ke sini: `diagnose_compile.py:31`, `compare_sme.py:19`. |
| `backend\backups` | 2 file `.dump`, 0,3 MB | ignored | `backend/.gitignore:7`. Dibuat manual (tidak ada kode yang menulisnya; tidak dirujuk docs). |
| `backend\__pycache__` | 11 file, 0,2 MB | ignored | `backend/.gitignore:4` |
| `__pycache__` lain | `policy` 33 file/0,6 MB, `tests` 38/0,7 MB, `migrations` 1, `migrations\versions` 6, `scripts` 1 | ignored | pola sama |
| `frontend\dist` | 3 file, 0,3 MB | ignored | `frontend/.gitignore:2` |
| `frontend\node_modules` | 565 file, 73 MB | ignored | `frontend/.gitignore:1` |
| `backend\venv` | 6270 file, 88 MB | ignored | `.gitignore:2` (root). `.venv313/.venv/` hanya di `backend/.gitignore`. |
| `backend\.env` | 1,9 KB | ignored | isi tidak dibuka. `.env.example` (3,8 KB) untracked. |
| `.kiro` | 1 file (`settings\mcp.json`) | ignored | `.gitignore:3` |
| `opencode.json` | 251 B | **untracked** (tidak di-ignore) | config model Bedrock `deepseek.v3.2`, region `us-east-1`. Tidak berisi rahasia. Keputusan pemilik: commit atau ignore. |
| `AGENTS.md` | 1,7 KB | tracked | bukan tentang repo ini: aturan vault Obsidian dan MCP iTop untuk agen. Di luar kode. |
| `HANDOVER.md` | 14,8 KB | tracked, **usang sebagian** | masih menyebut `.venv313`, `uvicorn main:app`, daftar modul hanya `main/itop/audit_db/demo_reset/import_policy/status_sections`; tidak menyebut `policy/`, V2, V3. |
| File root repo | `.gitignore`, `AGENTS.md`, `HANDOVER.md`, `opencode.json` | lihat atas | tidak ada `README.md` root, tidak ada `LICENSE`. |
| `backend\policy\fixtures` | 6 file, 0,03 MB | **untracked** | dipakai 9 file tes (`FIXTURES = ... "policy" / "fixtures"`: test_policy_bedrock, bedrock_extractor, contract, e2e, pipeline, repair, source_check, units, v2_support) dan `diagnose_compile.py:32`. Bukan kode produksi, ini data tes. |

### docs\*: akurasi dan rujukan silang

| Dokumen | Cakupan | Akurat vs kode saat ini? | Rujukan yang rusak bila dipindah |
|---|---|---|---|
| `compiler-v2-stage1.md` (19,7 KB) | runbook V2 | V2 saja. Baris 3 berkata "Belum pernah dijalankan terhadap Bedrock", tetapi `diagnose_out\v2_001..017_*_deepseek.v3.2.json` ada. Kemungkinan usang. Tidak menyebut V3 (0 hit). | `docs/archive/compiler-v2-stage1-notes.md`; `diagnose_out` (2 kali); `sme_sample_v2.md` |
| `compiler-v2-stage1-notes.md` (6,9 KB) | catatan P0a V2 | snapshot historis | `docs/policy-compile-output.schema.json`; `backend/` |
| `policy-ingestion-pipeline-briefing.md` (52 KB) | briefing masalah pipeline V1/V2 per 17 Des 2026 | V2-era; hanya 4 hit V3/FULL_DOCUMENT. Bagian 12 "Trouble saat ini" sudah dilewati V3. Berisi jalur Windows absolut. | tidak ada tautan keluar; dirujuk HANDOVER? (tidak) |
| `db-core-schema-map.md` (19,8 KB) | 36 tabel setelah 0006 | **akurat** (menyebut 0006 dan 36 tabel) | menyebut `backend/` dan nama modul (`policy/service.py` 20 kali, `contract.py` 18 kali, `main.py` 17 kali). Semua rujukan teks akan basi bila modul dipindah. |
| `e2e-ui-test.md` (8,2 KB) | panduan UI di `audit_test` | terikat data (policy id 111, versi 126); menyebut `run_backend_test_db.ps1`, `venv\Scripts\python.exe`, `uvicorn main:app` (baris 151), path `E:\Work\...\auditor-lab` absolut | `scripts/run_backend_test_db.ps1` |
| `full-document-v3-api.md`, `-compiler.md`, `-db-contract.md`, `-modules.md`, `-persist.md`, `-ui.md` | V3 | **akurat/terbaru**; `-db-contract` = kontrak yang menjadi acuan 0006 | `-compiler` -> `docs/full-document-v3-db-contract.md`. Menyebut modul `policy.full_document_*` secara bernama. |
| `policy-compile-output.schema.json`, `policy-document-map.schema.json`, `policy-omission-report.schema.json` | skema kontrak V1/V2 | dibangkitkan oleh `policy\export_schema.py:13` dan **dicek tes** `tests\test_policy_contract.py:21,371-377` (`DOCS = BACKEND.parent / "docs"`) | memindahkan `docs\` merusak `export_schema.py` dan tes itu |

Rujukan rusak yang sudah ada sekarang: `policy\contract.py:7` menunjuk `docs/policy-compiler-contract.md`, file itu **tidak ada**.
`backend\README.md`: baris 49 ("hanya `heuristic-mock`") bertentangan dengan baris 58 ("`bedrock` bawaan"). Baris 67 ("Belum pernah dijalankan terhadap Bedrock") kemungkinan usang. README tidak menyebut V3, `COMPILER_STRATEGY`, atau `FULL_DOCUMENT_V3` (0 hit).

## 3. Kode: siapa mengimpor siapa

Metode: AST seluruh `.py` di `backend\` (tanpa venv), termasuk impor lokal di dalam fungsi. PROD = modul non-tes yang bukan CLI. Daftar lengkap importer ada di `inv_out.txt`.

Ringkasan klasifikasi (modul aplikasi, di luar tes dan migrasi):

| Klasifikasi | Jumlah | Modul |
|---|---|---|
| KEEP (dipakai produksi dari `main.py`) | 40 | root: `audit_db, demo_reset, envfile, itop, main, outline, policy_api, policy_source, source_text`; `policy/`: semua kecuali `export_schema` dan `offline_v2` (31 modul) |
| TEST-ONLY / hanya CLI | 1 | `policy\offline_v2.py` (importer PROD hanya `diagnose_compile`; 4 tes) |
| CLI/SKRIP | 8 | `check_bedrock.py`, `compare_sme.py`, `diagnose_compile.py`, `import_policy.py`, `status_sections.py` (hanya dipakai `import_policy`), `policy\export_schema.py`, `scripts\run_backend_test_db.py`, `scripts\test_env.py` |
| TAK TERPAKAI (modul utuh) | 0 | tidak ada |
| Tes | 35 test + 3 dukungan | 521 `def test_` (`Select-String '^\s*(async )?def test_'`) |
| Migrasi | 1 `env.py` + 6 revisi | tidak mengimpor modul aplikasi, kecuali `env.py` -> `audit_db.database_url` (`migrations\env.py:3`) |

### KEEP: importer produksi (ringkas)

| Modul | Importer PROD | Tes |
|---|---|---|
| `audit_db` | demo_reset, main, policy_api, policy_source, policy.service, policy.full_document_runner, diagnose_compile, `migrations.env`, scripts | 3 |
| `envfile` | audit_db, check_bedrock, diagnose_compile | 1 |
| `itop` / `demo_reset` | main | 0 |
| `outline` | policy_api, policy_source | 1 |
| `source_text` | policy_source | 1 |
| `policy_source`, `policy_api` | main | 0 (hanya via `test_policy_v3_api` -> main) |
| `policy.service` | main, policy_api, full_document_{persist,review,runner} | 8 |
| `policy.contract` | 11 modul (assemble, bedrock_extractor, export_schema, extractors, full_document_review, registry, service, source_check, v2_assemble, policy_api, diagnose_compile) | 11 |
| `policy.splitter` | 11 modul | 12 |
| `policy.registry` | 8 modul | 1 |
| `policy.assemble` | service, units, v2_assemble, full_document_{compiler,enrich,review}, rule_grounding, diagnose_compile | 6 |
| `policy.bedrock_config` | bedrock_extractor, full_document_{enrich,runner}, v2_runner, diagnose_compile | 5 |
| `policy.bedrock_extractor` | extractors, full_document_{compiler,enrich,runner}, v2_runner, diagnose_compile | 5 |
| `policy.units` | offline_v2, provenance, rule_grounding, v2_assemble, v2_runner, diagnose_compile | 7 |
| `policy.anchors` | rule_grounding, units_check | 2 |
| `policy.v2_batching` | document_manifest, full_document_compiler, offline_v2, v2_runner | 4 |
| `policy.obligations` | rule_quality, units_check | 1 |
| modul `full_document_*`, `rule_grounding`, `rule_quality`, `document_manifest` | lihat bagian 4 | 1-4 per modul |

Modul berimpor produksi tunggal (risiko saat dipindah rendah): `bedrock_schema` (<- bedrock_extractor), `repair` (<- bedrock_extractor), `provenance` (<- service), `v2_assemble`, `units_check`, `wire_v2` (<- v2_runner), `full_document_prompt/_contract/_enrich` (<- full_document_compiler).

### CLI/skrip

| File | Tujuan | Dirujuk README/docs? |
|---|---|---|
| `check_bedrock.py` | tes tiap model Bedrock dengan satu permintaan | README:62, briefing (3x) |
| `compare_sme.py` | bandingkan label SME (CSV) dengan konteks V2, hanya baca | `compiler-v2-stage1.md` (1x); tes `test_compare_sme.py` |
| `diagnose_compile.py` | jalankan V2 offline/nyata, tulis ke `diagnose_out` | README (1x), `compiler-v2-stage1.md` (6x), briefing (6x); tes `test_diagnose_compile.py`; 22 entri impor lokal sengaja (env dimuat dulu) |
| `import_policy.py` (+`status_sections.py`) | impor SOP lokal ke DB (path `../it-operations-...md` yang di-ignore) | README:10, HANDOVER (3x). `status_sections` duplikat logika dengan migrasi 0002 (tidak diverifikasi baris per baris). |
| `policy\export_schema.py` | bangkitkan 3 `.schema.json` ke `docs\` | hanya docstring; tes `test_policy_contract` memverifikasi hasilnya |
| `scripts\run_backend_test_db.{py,ps1}` | DB `audit_test` + backend untuk uji UI, memakai `venv\Scripts\python.exe` | `e2e-ui-test.md` (2x), `db-core-schema-map.md` |
| `scripts\test_env.{py,ps1}` | migrasi + suite tes pada DB terpisah | README:76 (`./scripts/test_env.ps1`), `compiler-v2-stage1.md` |

Dua skrip itu menduplikasi `database_name` (`scripts\run_backend_test_db.py:16`, `scripts\test_env.py:18`).

### Fungsi publik tak terpakai (yakin)

Pencarian nama (`\bnama\b`) di seluruh `.py`, tanpa dekorator. Tidak ada fungsi/kelas publik yang nol rujukan di mana pun. Yang hanya dipakai tes:

| Simbol | Lokasi | Rujukan |
|---|---|---|
| `check_wire_schema` | `policy\bedrock_schema.py:67` | 3 tes |
| `can_transition` | `policy\contract.py:207` | 1 tes (transisi sebenarnya dijaga trigger DB) |
| `blocking_flags` | `policy\contract.py:211` | 1 tes |
| `collect_quotes` | `policy\contract.py:474` | 1 tes |
| `compute_flags` | `policy\contract.py:606` | 1 tes |
| `verify_snapshot` | `policy\document_manifest.py:155` | 1 tes (V3, jangan dihapus) |
| `anchor_error` | `policy\units_check.py:59` | 1 tes |

Batas pencarian: tidak memeriksa metode kelas, konstanta modul, field Pydantic, dan ekspor TS/TSX.

## 4. Generasi LEGACY / V2 / V3

| Generasi | Modul |
|---|---|
| **LEGACY V1** | `extractors` (HeuristicExtractor + `get_extractor`), `source_check`, `repair`, `bedrock_schema` (juga dipakai V2 wire), `prompts` (V1+V2), bagian `bedrock_extractor` (map/extract/omission), `export_schema` |
| **V2** | `units`, `units_check`, `v2_assemble`, `v2_batching`, `v2_runner`, `wire_v2`, `offline_v2`, `provenance`, `anchors`, `obligations`; CLI `diagnose_compile`, `compare_sme` |
| **V3** | `full_document_{compiler,contract,enrich,persist,prompt,review,runner}`, `rule_grounding`, `rule_quality`, `document_manifest` |
| **Bersama** | `contract`, `registry`, `splitter`, `assemble`, `bedrock_config`, `bedrock_extractor` (klien dan retry), `service`, `policy_api`, `policy_source`, `audit_db`, `envfile` |

**V3 bergantung pada kode V1/V2** (tidak boleh dipindahkan sebagai paket terisolasi tanpa memperhitungkan ini):
- `rule_grounding` -> `units`, `anchors`, `assemble`, `splitter` (`inv_out.txt`, importer `policy.units`/`policy.anchors`).
- `full_document_compiler` -> `assemble`, `registry`, `v2_batching`, `bedrock_extractor`.
- `document_manifest` -> `v2_batching`; `rule_quality` -> `obligations`.
- `full_document_review` -> `contract`, `assemble`, `rule_grounding`.

### Titik percabangan

| Titik | Mekanisme | Bukti |
|---|---|---|
| `policy\service.py` | `_start_compile` memilih `strategy` dari argumen atau env `COMPILER_STRATEGY` (default `LEGACY`; hanya `LEGACY`/`FULL_DOCUMENT_V3`) | `service.py:72-75`; `run_compile` -> `full_document_runner.run_compile_v3` bila baris run `FULL_DOCUMENT_V3` (`:177-180`); `_run_compile` memilih V2 lewat `extractor.pipeline == "v2"` (`:223`) |
| `policy\service.py recompile` | V3 membuat salinan DRAFT baru (`clone_draft_version`), V1/V2 menimpa | `service.py:108-118` |
| `policy_api.py` | `_strategy_for_version` membaca run terakhir; `_require_v3` / `_require_legacy_version` (409 `USE_V3_ENDPOINTS`); `CompileBody.strategy` | `policy_api.py:75-91, 199` |
| `bedrock_extractor.py` | `build_bedrock_extractor` membaca `pipeline_name()`; V2 memilih klien `v2=True` dan `run_v2` (impor lokal `v2_runner`) | `bedrock_extractor.py:391-414` |
| `bedrock_config.py` | `pipeline_name` (`COMPILER_PIPELINE` v1/v2), `load_v2_settings` (`V2_*`) | `bedrock_config.py:125-150` |
| `extractors.py` | `COMPILER_EXTRACTOR` memilih `heuristic-mock` atau `bedrock` | `extractors.py:193-205` |
| Frontend | `PolicyReview.tsx` (LEGACY) mengimpor `PolicyReviewV3.tsx`; pemilihan layar dari `compiler_strategy` run terbaru (`docs\full-document-v3-ui.md`) | `PolicyReview.tsx` import `./PolicyReviewV3` |

### Env var per generasi

| Kelompok | Variabel |
|---|---|
| Aplikasi | `DATABASE_URL`, `AUDIT_DB_PORT`, `ITOP_MCP_URL`, `ITOP_PAT_TOKEN`, `OUTLINE_URL`, `OUTLINE_API_KEY`, `OUTLINE_ALLOW_HTTP`*, `AUDIT_DEMO_RESET`, `AUDIT_DEV_ACTOR` |
| Pemilih | `COMPILER_STRATEGY` (LEGACY/V3), `COMPILER_EXTRACTOR` (bedrock/heuristic-mock), `COMPILER_PIPELINE` (v1/v2) |
| Bedrock bersama | `AWS_BEARER_TOKEN_BEDROCK`, `AWS_PROFILE`, `BEDROCK_REGION`, `BEDROCK_MODEL_ID(S)`, `BEDROCK_MAX_TOKENS`, `BEDROCK_TEMPERATURE`, `BEDROCK_READ_TIMEOUT_SECONDS`, `BEDROCK_BOTO_TOTAL_ATTEMPTS` |
| V1 | `BEDROCK_MODEL_MAP`, `BEDROCK_MODEL_EXTRACT`, `BEDROCK_MODEL_OMISSION` |
| V2 | `BEDROCK_MODEL_CLASSIFY`, `BEDROCK_MODEL_ENRICH`, `V2_*` (16 variabel), `COMPILER_ENRICH_BATCH_SIZE` (juga V3) |
| V3 | `COMPILER_V3_READ_TIMEOUT_SECONDS`, `COMPILER_V3_DEADLINE_SECONDS`, `COMPILER_COMPLETENESS`*, `COMPILER_COMPLETENESS_MAX_TOKENS`*, `COMPILER_CONTEXT_WINDOW_TOKENS`*, `COMPILER_ENRICH_MAX_TOKENS`*, `COMPILER_SCAN_MAX_TOKENS`*, `COMPILER_ENRICH_BATCH_SIZE` |

`*` = dibaca kode tetapi tidak ada di `.env.example` (`full_document_compiler.py`, `outline.py`).

## 5. Bau kode / risiko bug

| # | Temuan | Bukti | Risiko |
|---|---|---|---|
| 1 | **Impor sirkular** `policy.service` <-> `full_document_persist` / `full_document_review` / `full_document_runner`: tiga sisi modul-level, sisi balik impor lokal dalam fungsi | `full_document_persist.py:10` vs `service.py:111`; `full_document_review.py:16` vs `service.py:704`; `full_document_runner.py:11` vs `service.py:179` | **sedang**: urutan impor rapuh saat memecah paket. `set_actor` dan `sha` hidup di `service.py` padahal dipakai V3. |
| 2 | Sirkular `bedrock_extractor` <-> `extractors` (`:19` vs `extractors.py:201`) dan `bedrock_extractor` <-> `v2_runner` (`:391` vs `v2_runner.py:377`) | idem | sedang |
| 3 | `policy_api.call()` dan `v3_call()` hampir identik (penanganan error + `set_actor`); `v3_call` menyalin pemetaan status `_V3_NOT_FOUND/_V3_INVALID` | `policy_api.py:46-110` | sedang |
| 4 | **Duplikasi kelas/helper**: `BudgetExceeded` (`full_document_compiler.py:98`, `v2_runner.py:40`); `ConditionKind/ConditionOp/EvaluationType/Obligation/UnresolvedKind` di `contract.py` dan `wire_v2.py` (+`Obligation` di `full_document_contract.py:14`); `_s/_arr/_enum/_obj` di `full_document_contract.py` dan `wire_v2.py`; `Unit` (`source_check.py:28` vs `units.py:76`); `is_meaningful`, `make_batches`, `_find`, `_get`, `_issue`, `_number` ganda; pembuat SHA-256 tersebar: `assemble.sha`, `service.sha`, `units.sha256_text`, plus `hashlib.sha256` di 9 file | skrip `DEFS duplicated` | sedang. `full_document_enrich.py:218` mendeteksi `BudgetExceeded` lewat `type(error).__name__` karena kelasnya ganda: rapuh. |
| 5 | Normalisasi JSON ganda: `_plain` (`full_document_persist.py:22`, parse string -> JSON), `_json_safe` (`full_document_review.py:39`, tanggal -> ISO), `Jsonb(...)` dibungkus manual di `service.py`, `full_document_review.py`, `policy_source.py`, `main.py` | idem | rendah |
| 6 | `except Exception` yang mengubah error menjadi catatan: `full_document_compiler.py:284, 367, 527, 545` (tercatat di `warnings`/`note` tanpa `logger`), `full_document_runner.py:113` (`_sanitize_failed_plan`) dan `:118` (`return` diam-diam). `main.py:28` dan `:337`, `service.py:185, 488` memakai logger. | skrip `except` | `:118` **sedang** (kegagalan `fail_run_v3` hilang tanpa jejak; komentar menyebut sengaja untuk run dibatalkan). Lainnya rendah. |
| 7 | `except (BudgetExceeded, Cancelled, BedrockCallError)` setelah `except Cancelled: raise`: `Cancelled` di tuple tak terjangkau | `full_document_compiler.py:~540` | rendah |
| 8 | **SQL via f-string**: semua interpolasi adalah nama kolom/tabel konstan atau di-whitelist. `service.py:584, 611, 168, 510`, `full_document_review.py:214` (kunci dibatasi `EDITABLE_FIELDS`, `:27`), `policy_api.py:93` (tabel di-whitelist `:90`), `policy_source.py` (`VERSION_COLUMNS`). Tidak ada nilai pengguna yang diinterpolasi. | baca kode | **rendah**, tetapi pola bergantung pada disiplin. `service.py:584` tidak punya whitelist eksplisit (kunci dari `values` yang disusun dari daftar tetap). |
| 9 | OQL via f-string: `ref` divalidasi regex `[A-Z]{1,12}-\d{1,20}`, status berasal dari konstanta `CLASS_AUDIT_STATUSES` | `itop.py:101-113` | rendah |
| 10 | `print` di kode non-CLI: tidak ada. `print` hanya di CLI (`check_bedrock` 12, `compare_sme` 11, `diagnose_compile` 43, `import_policy` 1, `export_schema` 1). | skrip | rendah |
| 11 | Hard-coded: kredensial dev `audit:audit@127.0.0.1:15432` di `audit_db.py:13` dan `compose.yaml`; `127.0.0.1:8000` di `frontend\vite.config.ts`; jalur absolut hanya di docs (`e2e-ui-test.md`, briefing) | grep | rendah (hanya dev lokal) |
| 12 | Tes memakai `sys.path.insert(...parents[1])` di hampir semua file (dan `tests` tanpa `__init__.py`), `__import__("v2_support")` | `tests\*.py` | sedang saat pindah paket |
| 13 | Fungsi > 60 baris (23, termasuk 2 di `scripts\`): `full_document_contract.salvage_closed_rules` 144, `full_document_compiler.run_full_document` 120, `anchors._walk` 99, `service._run_compile` 98, `rule_grounding.ground_candidates` 96, `units_check.check_extract` 95, `assemble.build_plan` 94, `full_document_compiler._scan` 93, `v2_runner._process` 89, `full_document_enrich.enrich_candidates` 85, `v2_assemble.build_output` 84, dst. | skrip | rendah-sedang; `_run_compile` memadukan jalur V1 dan V2 dalam satu fungsi |
| 14 | **Endpoint tanpa tipe respons**: 47 endpoint (`main.py` 12, `policy_api.py` 28, `policy_source.py` 5, `demo_reset.py` 2); 0 memakai `response_model` atau anotasi return. OpenAPI tidak mendokumentasikan respons. | skrip `ENDPOINTS` | sedang |
| 15 | Konstanta ajaib berulang: string `'FULL_DOCUMENT_V3'` (12 kali di 4 file), `'LEGACY'`, status `'IN_REVIEW'` (15), `'section_id'` (98 kali di 20 file), `'input_tokens'/'output_tokens'` (35 kali). Tidak ada modul konstanta/enum untuk strategi dan status run. | skrip literal | rendah |
| 16 | TODO/FIXME/HACK: tidak ada | skrip | n/a |
| 17 | Frontend: impor sirkular `PolicyReview.tsx` <-> `PolicyReviewV3.tsx` (V3 mengimpor `formatTime, messageOf` dari PolicyReview; PolicyReview mengimpor `PolicyReviewV3`). `Workspace.tsx:118` hanya me-re-export `PolicyManagement`. Tidak ada `any`, `console.`, `@ts-`. | grep | rendah |
| 18 | Migrasi 0005/0006 memakai f-string DDL (nama tabel/kolom dari daftar tetap) | `0005_policy_compiler.py:155-584` | JANGAN SENTUH |

## 6. Cakupan linting dan dependensi

| Aspek | Keadaan | Bukti |
|---|---|---|
| Python lint/format/type | **tidak ada** konfigurasi ruff/black/flake8/mypy/pyproject/setup.cfg/pre-commit/pytest.ini | pencarian file config (hanya `compose.yaml` ditemukan) |
| Runner tes | `unittest` (`python -m unittest discover -s tests`), tanpa pytest | README:54; tidak ada `import pytest` |
| Frontend lint/format | tidak ada eslint/prettier/vitest; `build` = `tsc --noEmit && vite build` | `frontend\package.json` |
| tsconfig | `strict: true`, `skipLibCheck`; tanpa `noUnusedLocals/Parameters` | `frontend\tsconfig.json` |
| CI | tidak ada (`.github` tidak ada) | listing root |
| `requirements.txt` | 8 baris berupa rentang (`fastapi>=0.115,<1`, `boto3>=1.39,<2`, ...), **tidak terkunci**; tidak ada lockfile atau constraints; tidak ada dev-requirements | `backend\requirements.txt` |
| `package-lock.json` | ada (terkunci) | `frontend\` |
| Diimpor tetapi tak tercatat | `pydantic` (10 file; masuk transitif lewat fastapi), `botocore` (transitif boto3). Tidak ada impor pihak ketiga lain di luar daftar. | skrip `THIRD PARTY` |
| Tercatat tetapi tak diimpor | `uvicorn` (runtime server, dijalankan `-m uvicorn`; wajar), `sqlalchemy` (hanya `migrations\env.py` dan `0002`; wajar untuk Alembic) | idem |
| Tes memakai | hanya stdlib `unittest` + `unittest.mock` | idem |

## 7. Usulan struktur target backend

### Pohon

```
backend/
  alembic.ini  requirements.txt  README.md  .env.example
  migrations/ (tidak berubah: env.py, versions/0001..0006)
  app/
    __init__.py
    main.py                        <- main.py
    db.py                          <- audit_db.py
    envfile.py                     <- envfile.py
    demo_reset.py                  <- demo_reset.py
    integrations/
      itop.py                      <- itop.py
      outline.py                   <- outline.py
      source_text.py               <- source_text.py
    policy/
      api.py                       <- policy_api.py
      source_import.py             <- policy_source.py
      service.py                   <- policy/service.py
      shared/                      contract.py, registry.py, splitter.py, assemble.py
      bedrock/                     config.py <- bedrock_config.py, extractor.py <- bedrock_extractor.py,
                                   schema.py <- bedrock_schema.py, extractors.py <- extractors.py
      legacy/                      prompts.py, source_check.py, repair.py, export_schema.py (CLI -> cli/)
      v2/                          units.py, units_check.py, assemble.py <- v2_assemble.py,
                                   batching.py <- v2_batching.py, runner.py <- v2_runner.py,
                                   wire.py <- wire_v2.py, offline.py <- offline_v2.py,
                                   anchors.py, provenance.py, obligations.py
      v3/                          compiler.py <- full_document_compiler.py, contract.py, enrich.py,
                                   persist.py, prompt.py, review.py, runner.py <- full_document_*.py,
                                   grounding.py <- rule_grounding.py, quality.py <- rule_quality.py,
                                   manifest.py <- document_manifest.py
    cli/                           check_bedrock.py, compare_sme.py, diagnose_compile.py,
                                   import_policy.py, status_sections.py, export_schema.py
  scripts/                         (tetap; perbarui path)
  tests/                           tetap datar pada gelombang awal; fixtures/ <- policy/fixtures/
```

Catatan: `anchors`, `obligations`, `provenance` sengaja ditaruh di `v2/` karena asalnya V2, tetapi dipakai V3 (bagian 4); alternatif: `shared/`. Ini keputusan pemilik.

### Peta lama -> baru (semua file)

| Lama | Baru |
|---|---|
| `main.py` | `app/main.py` |
| `audit_db.py` | `app/db.py` |
| `envfile.py` | `app/envfile.py` |
| `demo_reset.py` | `app/demo_reset.py` |
| `itop.py`, `outline.py`, `source_text.py` | `app/integrations/` |
| `policy_api.py` | `app/policy/api.py` |
| `policy_source.py` | `app/policy/source_import.py` |
| `policy/service.py` | `app/policy/service.py` |
| `policy/contract.py, registry.py, splitter.py, assemble.py` | `app/policy/shared/` |
| `policy/bedrock_config.py, bedrock_extractor.py, bedrock_schema.py, extractors.py` | `app/policy/bedrock/{config,extractor,schema,extractors}.py` |
| `policy/prompts.py, source_check.py, repair.py` | `app/policy/legacy/` |
| `policy/units.py, units_check.py, anchors.py, provenance.py, obligations.py` | `app/policy/v2/` |
| `policy/v2_assemble.py, v2_batching.py, v2_runner.py, wire_v2.py, offline_v2.py` | `app/policy/v2/{assemble,batching,runner,wire,offline}.py` |
| `policy/full_document_*.py` (7) | `app/policy/v3/{compiler,contract,enrich,persist,prompt,review,runner}.py` |
| `policy/rule_grounding.py, rule_quality.py, document_manifest.py` | `app/policy/v3/{grounding,quality,manifest}.py` |
| `check_bedrock.py, compare_sme.py, diagnose_compile.py, import_policy.py, status_sections.py, policy/export_schema.py` | `app/cli/` |
| `policy/fixtures/*` | `tests/fixtures/*` |
| `policy/__init__.py` | digantikan `__init__.py` tiap paket |

### Urutan aman (per gelombang)

| Gelombang | Isi | Titik uji (dijalankan pemilik) |
|---|---|---|
| 0 | **Commit** seluruh pekerjaan untracked (tag mis. `pre-restructure`). Baseline: `python -m unittest discover -s tests` (521 tes), `alembic heads`. Catat nama volume Docker. | 521 tes hijau |
| 1 | Hanya non-kode: `data\` (di bawah), perbarui `.gitignore`, perbaiki docs/README/HANDOVER (venv, `.venv313`, kontradiksi README 49 vs 58, V3). Tanpa pindah modul. | `git status` bersih; `docker compose config` tetap menunjuk volume lama |
| 2 | Daun tanpa dependensi internal: `envfile`, `audit_db`->`db`, `itop`, `outline`, `source_text`, `demo_reset`. Ubah `migrations\env.py:3` (`from app.db import database_url`; `env.py` bukan revisi). Tinggalkan shim re-export di nama lama sampai gelombang 7. | tes `envfile`, `outline`; `alembic heads`; `alembic upgrade head --sql` |
| 3 | `policy/shared` + `bedrock` + `legacy` | tes contract, splitter, pipeline, bedrock*, source_check, repair, guard |
| 4 | `policy/v2` | tes `v2_*`, units*, anchors, obligations, provenance, wire_v2 |
| 5 | `policy/v3` (termasuk impor ke `shared`/`v2`) | tes `v3_*` |
| 6 | `service.py`, `policy_api`, `policy_source`, `main` (+ ubah string `patch("policy.service...")`, `patch("policy.full_document_runner...")`) | seluruh suite; `uvicorn app.main:app` start |
| 7 | `cli/`, `scripts/`, `tests/fixtures`, hapus `sys.path.insert` dengan `python -m unittest discover -s tests -t .`; hapus shim; perbarui README/docs/ps1 (`uvicorn app.main:app`) | 521 tes + skrip `test_env.ps1` |
| 8 (opsional, terpisah) | pecah file > 500 baris, hilangkan sirkular `service`<->V3, `response_model` | per perubahan |

### Impor yang harus diperbarui

- 278 pernyataan `from/import` internal (hitungan regex pada `*.py`, `policy\*.py`, `scripts\*.py`, `tests\*.py`), termasuk 32 entri impor lokal dalam fungsi (daftar di `inv_out.txt`, bagian LOCAL).
- String: `patch("policy.service.get_extractor")`, `patch("policy.service.run_compile")` (`test_policy_v3_api.py:61-62`); `patch("policy.full_document_runner.{load_config,make_client,load_v3_settings}")` (`test_policy_v3_runner.py:69-71`); `__import__("v2_support")` (`test_policy_v2_guards.py:268`).
- Jalur: `docs` dari `export_schema.py:13` dan `test_policy_contract.py:21`; `FIXTURES` di 9 file tes dan `diagnose_compile.py:32`; `VERSIONS` di `test_policy_migration.py:15`; `OUT`/`BACKEND` di `compare_sme.py:18-19` dan `diagnose_compile.py:30-31`; `sys.path.insert(parents[1])` di `scripts\*.py`, `export_schema.py:9`.
- Perintah: `uvicorn main:app` (README:10,63; HANDOVER:43; `e2e-ui-test.md:151`; briefing:67); `python import_policy.py`; `python check_bedrock.py`; `scripts/*.ps1` memanggil `venv\Scripts\python.exe` dan `docker compose` di `backend`.

### Rujukan ke modul yang wajib dicatat

- **Migrasi**: tidak mengimpor modul aplikasi. `migrations\env.py:3` -> `audit_db`; `alembic.ini` memakai `prepend_sys_path = %(here)s` (harus tetap `backend`). `test_policy_migration.py` membaca isi file revisi: jangan ubah/rename 0001-0006.
- **Skrip**: `scripts\*.py` impor `audit_db`; `*.ps1` memanggil `venv\Scripts\python.exe`.
- **README/docs**: modul disebut dengan nama lama di `db-core-schema-map.md` (puluhan kali), `full-document-v3-*.md`, `compiler-v2-stage1*.md`, briefing, HANDOVER.

### Struktur `data\` di root

```
data/
  postgres/    volume Postgres (opsional, lihat risiko)
  backups/     <- backend/backups/*.dump
  diagnose/    <- backend/diagnose_out/ (termasuk tmp_v3/)
```

`.gitignore` root: `data/` (semua), plus `backend/venv`, `frontend/node_modules`, `frontend/dist`, `**/__pycache__/`, `.pytest_cache/`, `.kiro`. Pertahankan `data/.gitkeep` + `data/README.md` bila ingin folder ada di klon baru (gunakan pengecualian `!data/README.md`).

Risiko yang harus diputuskan pemilik:
1. Bind mount `data\postgres` pada Docker Desktop Windows sering bermasalah dengan izin/fsync Postgres. Alternatif aman: pertahankan named volume dan taruh hanya `backups` dan `diagnose` di `data\`.
2. Bila `compose.yaml` pindah ke root, tetapkan `name:` Compose atau `volumes: audit_data: {name: <nama_volume_lama>}` agar tidak membuat volume kosong baru. Nama volume lama tidak saya verifikasi (Docker tidak boleh disentuh).
3. Perubahan `OUT` di `diagnose_compile.py`/`compare_sme.py` ke `..\data\diagnose`, dan README/docs yang menyebut `diagnose_out`.
4. Migrasi data bila bind mount dipilih: `pg_dump` -> volume baru -> `pg_restore` (ada dump di `backups`).

## 8. Daftar hapus yang diusulkan (TIDAK ada yang dieksekusi)

### AMAN (bukti tak terpakai / dapat dibangkitkan ulang)

| Item | Bukti |
|---|---|
| Semua `__pycache__` (backend, policy, tests, migrations, scripts) | ignored, dibangkitkan otomatis |
| `backend\.pytest_cache` bila ada | tidak ada saat inventaris |
| `frontend\dist` | ignored, `npm run build` membangkitkan ulang |
| `backend\diagnose_out\tmp_v3\inv_scan.py`, `inv_out.txt` setelah laporan ini dipakai | file sementara saya |

### PERLU KEPUTUSAN PEMILIK

| Item | Alasan |
|---|---|
| `backend\diagnose_out\` (60 file; `cleanup_plan/result/snapshot_before.json`, `v2_*_deepseek*.json`, `batch*`, `sme_*`) | keluaran riil dari Bedrock; `sme_labels_template.csv` dan `sme_context_v2.json` adalah input `compare_sme.py` |
| `backend\backups\*.dump` (2 file) | satu-satunya salinan data DB; hanya pindah, jangan hapus |
| `opencode.json` | commit atau ignore |
| `HANDOVER.md`, `docs\policy-ingestion-pipeline-briefing.md`, `docs\compiler-v2-stage1*.md` | usang sebagian; perbarui atau arsipkan ke `docs\archive\` |
| `AGENTS.md` | aturan agen untuk vault eksternal, tidak terkait repo |
| `policy\offline_v2.py` | hanya CLI + 4 tes; tetap diperlukan oleh tes V2 |
| `policy\export_schema.py` + 3 `.schema.json` | kontrak V1/V2; dicek tes; baru layak dihapus bila LEGACY/V2 dipensiunkan |
| Fungsi test-only di `contract.py` (`can_transition`, `blocking_flags`, `collect_quotes`, `compute_flags`) dan `bedrock_schema.check_wire_schema`, `units_check.anchor_error` | masing-masing punya tes; hapus fungsi dan tesnya bersama atau pertahankan |
| Entri `.gitignore` `it-operations-ticket-documentation-handover-policy.md` | SOP sumber tidak ada di repo; README/tes merujuknya |
| Duplikasi enum `wire_v2.py` vs `contract.py`, `BudgetExceeded` ganda | refaktor, bukan hapus; Gelombang 8 |

### JANGAN SENTUH

| Item | Alasan |
|---|---|
| `migrations\versions\0001..0006` | aturan proyek; `test_policy_migration.py` membaca isinya; `0005`/`0006` mendefinisikan trigger dan kontrak V3 |
| Seluruh kode LEGACY/V2 (`extractors, source_check, repair, prompts, units*, v2_*, wire_v2, anchors, provenance, obligations`) | V3 belum lulus E2E Bedrock; V3 memakai `units`, `anchors`, `v2_batching`, `obligations`, `assemble` |
| Seluruh tes (521) dan `policy\fixtures` | jaring pengaman; fixtures dipakai 9 file tes |
| `backend\.env` | rahasia |
| `compose.yaml` dan volume `audit_data` | memuat data DB |
| `frontend\package-lock.json` | satu-satunya penguncian dependensi frontend |
| `demo_reset.py` | di balik flag `AUDIT_DEMO_RESET`, terpasang di `main.py:34` |

## Batas pemeriksaan

- Graf codebase-memory tidak dipakai (proyek terindeks lain). Analisis AST bersifat statis: impor dinamis, string `patch(...)` dan rujukan lewat nama string tidak terdeteksi kecuali dicari manual (hasilnya di bagian 7).
- "Tak terpakai" untuk simbol berbasis pencocokan nama, bukan analisis aliran data. Metode kelas, konstanta, dan ekspor TS tidak diperiksa.
- Akurasi docs dinilai dari judul, kepala, dan pencarian kata kunci, bukan pembacaan penuh 52 KB briefing.
- Nama volume Docker aktual dan perilaku bind mount Postgres tidak diverifikasi.
- Tidak ada tes yang dijalankan; angka 521 diambil dari hitungan `def test_`, bukan dari hasil eksekusi.

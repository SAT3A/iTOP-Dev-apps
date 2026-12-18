# FULL_DOCUMENT_V3 service dan API

Dokumen ini menjelaskan integrasi compiler FULL_DOCUMENT_V3 dengan service/API backend. Compiler menyusun usulan untuk
review manusia; tidak ada keputusan severity/mandatory otomatis. Endpoint memerlukan dependency actor yang sama dengan API
lain (`X-Actor`, atau `AUDIT_DEV_ACTOR`). Identitas ini dicatat pada event review, tetapi bukan autentikasi sampai sistem
auth disediakan.

## Strategi dan konfigurasi

| Variabel | Default | Pemakaian |
|---|---|---|
| `COMPILER_STRATEGY` | `LEGACY` | `LEGACY` menjaga jalur saat ini. `FULL_DOCUMENT_V3` memilih compiler full-document untuk compile baru. |
| `BEDROCK_READ_TIMEOUT_SECONDS` | kosong | Opsional untuk semua adapter Boto; bilangan bulat 30–1800. Kosong mempertahankan timeout lama 180 detik pada LEGACY/V2. |
| `COMPILER_V3_READ_TIMEOUT_SECONDS` | `600` | Timeout V3 bila `BEDROCK_READ_TIMEOUT_SECONDS` kosong; bilangan bulat 30–1800. Nilai efektif dicatat sebagai angka di `validation_report.scan.read_timeout_seconds`. |
| `COMPILER_V3_DEADLINE_SECONDS` | `1500` | Deadline V3 dalam detik; `0` berarti tanpa batas. Menggantikan `V2_DEADLINE_SECONDS` hanya pada V3. `V2_MAX_CALLS` tetap menjadi budget V3 (default 150). |

`POST /policy-versions/{id}/compile` boleh mengirim `{"strategy":"LEGACY"}` atau `{"strategy":"FULL_DOCUMENT_V3"}`
untuk override satu compile. Nilai lain mendapat HTTP 422. Bila body tidak menyebut strategy, service memakai environment;
nilai environment kosong berarti `LEGACY`. Compile V3 mensyaratkan SHA-256 UTF-8 sumber sama dengan `source_hash` versi;
ketidakcocokan menghasilkan HTTP 409.

Untuk beralih, isi `COMPILER_STRATEGY=FULL_DOCUMENT_V3` di environment service atau kirim override pada compile. Gunakan
snapshot DRAFT yang telah tersimpan, konfigurasi model Bedrock yang sudah disetujui, dan pantau review/readiness. Untuk
kembali, set `COMPILER_STRATEGY=LEGACY`; ini tidak mengubah run V3 yang sudah ada. Tidak ada migrasi tambahan.

## Endpoint

Path di bawah memakai prefix router policy yang sama. Semua mutasi memakai actor dependency. Error V3 yang berasal dari
ReviewError/PersistError berbentuk `{"code":"...","message":"...","detail":{...}}` tanpa SQL atau stack trace.

| Method | Path | Body | Error utama |
|---|---|---|---|
| POST | `/policy-versions/{id}/compile` | opsional `{"strategy":"LEGACY\|FULL_DOCUMENT_V3"}` | 404 versi; 409 status/hash; 422 strategy/sumber |
| POST | `/policy-versions/{id}/recompile` | — | 404 versi; 409 status/`NEW_VERSION_REQUIRED`; 422 input; V3 mengembalikan `new_version_id` |
| POST | `/compile-runs/{id}/cancel` | — | 404 run; 409 run sudah selesai |
| GET | `/policy-versions/{id}/v3/review` | — | 404 versi; 409 `NOT_V3_VERSION` |
| POST | `/policy-versions/{id}/v3/rules/{rule_id}/approve` | `severity`, `mandatory`, opsional `weight`, `note` | 404 rule/versi; 409 issue terbuka/status; 422 keputusan wajib/tidak valid |
| POST | `/policy-versions/{id}/v3/rules/{rule_id}/reject` | `{"note":"..."}` | 404 rule/versi; 409 status; 422 catatan/field tidak valid |
| PATCH | `/policy-versions/{id}/v3/rules/{rule_id}` | `{"changes":{...}}` | 404 rule/versi; 409 issue/status; 422 field immutable atau nilai tidak valid |
| POST | `/policy-versions/{id}/v3/rules/bulk-approve` | `{"items":[{"rule_id":"...","severity":"...","mandatory":true,"weight":1}],"note":"..."}` | 404 versi; 409 status per item; 422 input; hasil per-item memuat approved/rejected |
| POST | `/policy-versions/{id}/v3/rules` | rule manual: `section_id`, `anchor_hint`, `requirement`, `obligation`, `subject`, `evaluation_type`, `evidence_sources`, `criteria`, `severity`, `mandatory`, opsional validator/applicability/weight | 404 versi; 409 bukan IN_REVIEW; 422 sumber/field tidak valid |
| POST | `/policy-versions/{id}/v3/issues/{issue_id}/resolve` | `{"resolution_kind":"...","note":"..."}` | 404 issue/versi; 409 sudah selesai/status; 422 resolusi/catatan tidak valid |
| POST | `/policy-versions/{id}/v3/attest` | — | 404 versi; 409 blocker/guard; 422 field tidak valid |
| POST | `/policy-versions/{id}/v3/attest/revoke` | `{"note":"..."}` | 404 versi; 409 tidak ada attestation aktif/status; 422 catatan tidak valid |
| GET | `/policy-versions/{id}/v3/readiness` | — | 404 versi; 409 `NOT_V3_VERSION` |
| GET | `/policy-versions/{id}/v3/events` | — | 404 versi; 409 `NOT_V3_VERSION` |
| POST | `/policy-versions/{id}/activate` (yang sudah ada) | opsional `{"effective_from":"..."}` | V3 memakai readiness dan guard V3; 409 `ACTIVATION_BLOCKED` |

Pada review V3 dikembalikan run terkini (status/stage/progress/usage/error summary/scan), seluruh kolom rule termasuk
`source_refs`, `review_status`, severity, mandatory, criteria, evidence_sources, `llm_proposal`, issue dan resolusinya,
section beserta text, readiness DB, status/actor/waktu attestation, dan event append-only. Teks snapshot sumber penuh
tidak dikembalikan. Endpoint V3 tidak menerima teks sumber atau hash. Untuk rule manual, `anchor_hint` hanya locator;
kutipan dan nomor baris aktual ditentukan Python oleh `add_manual_rule` setelah grounding unik.

Endpoint review/rules/not-requirements LEGACY menolak versi dengan run V3 dan mengembalikan 409 `USE_V3_ENDPOINTS`.
Endpoint V3 pada versi LEGACY mengembalikan 409 `NOT_V3_VERSION`. Bulk approve tetap menjalankan keputusan per item.
Semua mutasi review mengunci baris `policy_versions FOR UPDATE` sebelum perubahan, sehingga dua approve bersamaan
diserialkan; satu hanya dapat membuat event saat status rule masih PROPOSED.

## Siklus status

```text
Versi: DRAFT --compile--> COMPILING --scan lengkap dan persist atomik--> IN_REVIEW
          ^                    |                                      |
          |                    +--error/incomplete/cancel/recover-----+
          |                                                           |
          +--V3 recompile membuat DRAFT baru <------------------------+
                                                                      |
                                review + resolve + attest + readiness --activate--> ACTIVE
```

```text
Run: QUEUED --> RUNNING (compile_runs.stage tetap EXTRACT; substage ada di validation_report.progress.v3_stage)
       |             |\
       |             +--plan lengkap/persist--> SUCCEEDED
       |             +--error, budget/deadline, scan incomplete--> FAILED
       +--cancel--> CANCELLED
       +--process restart saat QUEUED/RUNNING--> FAILED (recovery)
```

Persist hasil penuh berlangsung dalam satu transaksi baru. Jika ada exception, transaksi hasil di-rollback, lalu run
ditandai FAILED di transaksi terpisah; kegagalan menyimpan plan parsial bila tersedia. Jika cancel sudah mengubah status
menjadi CANCELLED, `fail_run_v3` hanya memperbarui QUEUED/RUNNING sehingga status cancel tidak tertimpa. Callback progress
memperbarui heartbeat dan memeriksa status; status selain RUNNING menghentikan compiler.

`recover_interrupted_runs()` dijalankan pada startup. Karena service berjalan sebagai satu proses, run QUEUED/RUNNING yang
tertinggal dianggap yatim; fungsi menandainya FAILED dan mengembalikan versi COMPILING ke DRAFT. Jalankan compile baru
setelah recovery; V3 recompile pada versi review membuat versi DRAFT terpisah, bukan menimpa section/rule/event lama.

## Adapter model

V3 memakai adapter yang sudah dipakai V2: `app.policy.bedrock.extractor.BedrockRuntimeClient` melalui `make_client`. Runner
memaksa `total_attempts=1` pada adapter Boto; setiap panggilan logis hanya satu request fisik, sementara retry terbatas,
anggaran panggilan, dan deadline dikelola aplikasi/compiler. Pengujian integrasi memakai klien tiruan dan tidak melakukan
panggilan Bedrock.

Converse bersifat blocking dan tidak dapat diputus di tengah panggilan. Jika deadline tercapai ketika panggilan sedang
berjalan, waktu selesai efektif dapat melewati deadline konfigurasi hingga satu timeout baca (`BEDROCK_READ_TIMEOUT_SECONDS`
atau `COMPILER_V3_READ_TIMEOUT_SECONDS`). Atur deadline dengan mempertimbangkan tambahan waktu tersebut.

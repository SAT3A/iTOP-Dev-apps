# Peta dependensi skema inti

**Basis inventaris:** schema `audit_test` setelah migrasi `0006_full_document_v3`, katalog referensi melalui SELECT, migration `0001`–`0006`, serta grep backend Python, `backend/policy/*.py`, dan `frontend/src/*` (17 Desember 2026). Tidak memuat teks SOP atau isi rule.

> Brief menyebut 35 tabel; 35 adalah jumlah tabel sebelum 0006. Setelah tabel baru `policy_review_events`, jumlah aktual menjadi **36**. Semua 36 dicakup di bawah. `alembic_version` menghitung sebagai satu tabel.

**Legenda:** FK keluar = tabel ini menunjuk ke; FK masuk = tabel lain menunjuk ke. `—` berarti tidak ditemukan. Pembaca frontend mengakses API, bukan PostgreSQL secara langsung. Nama fungsi frontend adalah komponen atau helper API.

## ER inti

```mermaid
erDiagram
    policies ||--o{ policy_versions : owns
    policy_versions ||--o{ compile_runs : compiles
    policy_versions ||--o{ policy_sections : splits
    policy_versions ||--o{ policy_rules : reviews
    policy_versions ||--o{ policy_unresolved_items : findings
    policy_versions ||--o{ policy_version_status_history : history
    policy_versions ||--o{ policy_review_events : decisions
    compile_runs ||--o{ policy_rules : produced
    compile_runs ||--o{ policy_unresolved_items : produced
    policy_sections ||--o{ policy_rules : grounds
    policy_sections ||--o{ policy_unresolved_items : locates
    policy_rules ||--o{ policy_review_events : target
    policy_unresolved_items ||--o{ policy_review_events : target
    compile_runs ||--o{ policy_review_events : attests
    policy_versions }o--o| compile_runs : current_compile_run
```

FK komposit di `policy_review_events` memastikan run/rule/issue yang ditautkan berasal dari versi yang sama. `current_compile_run` adalah FK komposit `(current_compile_run_id, id)` ke `(compile_runs.id, compile_runs.policy_version_id)`.

## Tabel CORE

| Tabel | Fungsi | FK keluar | FK masuk | Pembaca/penulis backend dan frontend | Trigger |
|---|---|---|---|---|---|
| `policies` | Identitas policy, slug/judul, sumber Outline, arsip. | — | `policy_versions.policy_id` | Backend: `app/main.py::list_policies`, `create_policy`, `archive_policy`, `lock_policy`; `app/policy/source_import.py::create_outline_policy`, `import_outline`. Frontend: `api.ts::getPolicies`, `PolicyManagement` / `OutlineImport`. | — |
| `policy_versions` | Snapshot sumber dan lifecycle/version aktif. | `policies`; `ref_policy_version_status` (lifecycle); `ref_source_type`; `ref_deactivation_reason`; FK komposit current run → `compile_runs`. | `compile_runs`, `policy_sections`, `policy_rules`, `policy_unresolved_items`, `policy_version_status_history`, `policy_version_flags`, `policy_not_requirements`, `policy_status_sections`, `audit_rules`, `audit_run_policy_versions`, `policy_review_events`. | Backend: `app/policy/service.py::get_version`, `start_compile`, `recompile`, `activate`, `discard`, `deactivate`, `record_source_check`; `app/main.py::create_version`, `get_version`, `edit_draft`, `publish_version`; `app/policy/source_import.py::import_outline`, `list_versions`, `get_source`. Frontend: `api.ts::getPolicy`, `getPolicyVersions`, `getPolicySource`; `PolicyManagement`, `PolicyReview::Workbench`, `main::TicketDetail`. | `policy_versions_guard` → `policy_version_guard`; `policy_versions_history` → `policy_version_history`; 0006 `policy_versions_source_hash` → `policy_version_source_hash_check`. |
| `compile_runs` | Siklus/status dan output setiap proses compiler. | `policy_versions`; `ref_compile_run_status`; `ref_compile_stage`. | `policy_versions.current_compile_run_id`; `policy_rules`; `policy_not_requirements`; `policy_unresolved_items`; `policy_review_events`. | Backend: `app/policy/service.py::start_compile`, `run_compile`, `_run_compile`, `fail_run`, `cancel_run`; `app/policy/api.py::list_runs`, `cancel_run`; `run_backend_test_db.py` hanya cek run terbuka. Frontend: `api.ts` run/review helpers; `PolicyReview::Workbench`. Jalur lama `app/main.py::run_audit` membaca versi/rule. | — |
| `policy_sections` | Indeks section, heading, rentang baris dan hash per versi. | `policy_versions`. | `policy_rules`, `policy_unresolved_items`, `policy_not_requirements`; `policy_status_sections` memakai versi saja. | Backend: `app/policy/service.py::delete_children`, `insert_plan`, `uncovered_passages`, `get_review`; `app/main.py::save_draft_contents`, `get_version`; `app/cli/status_sections.py::extract_status_sections` membantu jalur lama. Frontend: `api.ts::getReview`; `PolicyReview::Workbench`, `Uncovered`. | `policy_sections_guard` → `policy_child_guard`. |
| `policy_rules` | Kandidat/final rule, status review, grounding; 0006 menambah `source_refs`. | `policy_versions`, `compile_runs` (komposit), `policy_sections` (versi+section), `ref_obligation`, `ref_rule_subject`, `ref_evaluation_type`, `ref_rule_review_status`, `ref_severity`. | `policy_rule_additional_sources`, `policy_rule_examples`, `policy_not_requirements.duplicate_of_rule_id`, `policy_review_events`, `audit_results`. | Backend: `app/policy/service.py::insert_plan`, `get_review`, `edit_rule`, `reopen_rule`, `bulk_review`, `add_manual_rule`, `activate`; `app/policy/api.py::review`, `patch_rule`, `review_rule`, `bulk_review`, `add_rule`; legacy `app/main.py::save_draft_contents`, `get_version`, `run_audit`. Frontend: `api.ts` rule helpers; `PolicyReview::RulesTable`, `RuleEditor`, `ManualRuleForm`, `Workbench`; legacy `main::TicketDetail`. | `policy_rules_guard` → `policy_child_guard`; `policy_rules_protect` → `policy_rules_protect`. |
| `policy_unresolved_items` | Isu yang menunggu keputusan; 0006 menambah `issue_code`, `candidate_key`. | `policy_versions`, `compile_runs` (komposit), `policy_sections` (versi+section), `ref_unresolved_kind`. | `policy_review_events` (komposit). | Backend: `app/policy/service.py::insert_plan`, `get_review`, `resolve_unresolved`; `app/policy/api.py::review`, `resolve_item`. Frontend: `api.ts::resolveUnresolved`; `PolicyReview::Unresolved`, `Workbench`. | `policy_unresolved_items_guard` → `policy_child_guard`. |
| `policy_version_status_history` | Ledger perubahan lifecycle; dibuat otomatis, append-only di 0006. | `policy_versions`, `ref_policy_version_status` (from/to). | — | Backend hanya menulis implisit melalui trigger `policy_versions_history`; tidak ditemukan pembaca aplikasi aktif (tests membaca). Frontend tidak membaca tabel langsung. | `policy_version_status_history_append_only` dan `_no_truncate` → `audit_forbid_modify`. |
| `policy_review_events` | Event keputusan admin dan attestation review dokumen (baru 0006). | `policy_versions`; komposit ke `compile_runs`, `policy_rules`, `policy_unresolved_items`. | — | Belum ada pembaca/penulis aplikasi backend atau frontend; saat ini digunakan fungsi/trigger DB. Kontrak mengharuskan mutasi review mendatang menulis event. | `policy_review_events_attest` → `policy_review_events_attest_check`; `policy_review_events_append_only` dan `_no_truncate` → `audit_forbid_modify`. |

## INFRA

| Tabel | Fungsi | FK | Pembaca/penulis | Trigger |
|---|---|---|---|---|
| `alembic_version` | Revision Alembic yang terpasang. | — | Alembic `migrations/env.py`; bukan tabel domain aplikasi/frontend. | — |

## RETIRE (belum dilakukan): dependensi dan hambatan per tabel

Tidak satu pun tabel di bagian ini dipensiunkan oleh 0006. “Pemakai” mencakup FK masuk, trigger/fungsi DB, atau pembaca/penulis kode yang ditemukan.

| Tabel | Fungsi; FK keluar / FK masuk | Trigger | Pembaca/penulis kode yang menghambat pemensiunan |
|---|---|---|---|
| `policy_version_status_transitions` | Matriks transisi status; keluar `from_status`, `to_status` → `ref_policy_version_status`; FK masuk —. | — | Dibaca `policy_version_guard` (0005 dan versi penguatan 0006) setiap perubahan lifecycle. Butuh pengganti aturan transisi sebelum tabel dihapus. |
| `policy_version_flags` | Flag kompatibilitas review/aktivasi; keluar `policy_versions`, `ref_flag_type`; FK masuk —. | — | Backend `app/policy/service.py::sync_flags`, `open_flags_with_blocking`, `set_flag`; dipakai aktivasi/kompatibilitas. `policy_version_guard` dan 0006 `policy_activation_blockers` membacanya pada jalur LEGACY. Review API mengembalikan flag ke frontend. |
| `policy_rule_additional_sources` | Sumber tambahan versi lama; keluar `policy_rules`; FK masuk —. | `policy_rule_additional_sources_guard` → `policy_rule_child_guard`. | `app/policy/service.py::delete_children`, `insert_plan`, `uncovered_passages`, `get_review`; review API/frontend menampilkan jumlah/basis lama. Bersihkan jalur baca/tulis dan trigger dahulu. |
| `policy_rule_examples` | Contoh GOOD/BAD rule; keluar `policy_rules`, `ref_example_label`; FK masuk —. | `policy_rule_examples_guard` → `policy_rule_child_guard`. | `app/policy/service.py::delete_children`, `insert_plan`, `uncovered_passages`, `get_review`; schema/tests masih membuat dan menguji contoh. |
| `policy_not_requirements` | Ledger section yang ditandai bukan requirement; keluar komposit ke `policy_sections`/`compile_runs`, juga `policy_rules` untuk duplicate, `ref_not_requirement_reason`, `ref_rule_review_status`; FK masuk —. | `policy_not_requirements_guard` → `policy_child_guard`. | `app/policy/service.py::delete_children`, `insert_plan`, `get_review`, `add_not_requirement`, `review_not_requirement`; `app/policy/api.py` endpoints not-requirement; `PolicyReview::NotRequirements`. |
| `policy_status_sections` | Indeks status/section pilot; keluar `policy_versions`; FK masuk dari `audit_rules` komposit. | — | `app/main.py::save_draft_contents`, `get_version`, `run_audit`; `app/cli/status_sections.py::extract_status_sections`; frontend jalur audit lama (`api.ts::getPolicy`, `main::TicketDetail`). FK `audit_rules_status_section_fk` membuatnya tidak dapat dihapus sebelum tabel/FK pemakai ditangani. |
| `audit_rules` | Rule model audit pilot; keluar `policy_versions`, `policy_status_sections`; FK masuk `audit_results.audit_rule_id`. | — | `app/main.py::save_draft_contents`, `get_version`, `run_audit`, `execute_audit`, `list_results`; frontend `main::TicketDetail`/hasil audit. `audit_results` menghalangi drop sampai pemisahan audit disetujui. |
| `ref_compile_run_status` | Katalog status run: `CANCELLED, FAILED, QUEUED, RUNNING, SUCCEEDED`. FK masuk `compile_runs.status`. | `ref_compile_run_status_no_delete` → `ref_forbid_delete`. | Backend `app/policy/shared/contract.py::CompileRunStatus`; migrasi 0005 seed dan FK; status dipakai `app/policy/service.py`. Pensiun perlu mengganti FK/check serta duplikasi enum. |
| `ref_compile_stage` | Tahap: `EXTRACT, MAP, OMISSION_CHECK, SPLIT, VALIDATE`. FK masuk `compile_runs.stage`. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::CompileStage`; `app/policy/service.py` menulis stage; kontrak V3 secara eksplisit mempertahankan nilai stage lama. Tidak boleh dihapus sebelum kontrak dan FK diganti. |
| `ref_condition_kind` | Jenis kondisi: `FIELD, SEMANTIC`. FK masuk —. | `_no_delete` → `ref_forbid_delete`. | Enum `app/policy/shared/contract.py::ConditionKind` dan `app/policy/v2/wire.py::ConditionKind`; skema/prompt memakai tipe itu. Tidak ada API SQL yang mengembalikan tabel ini. |
| `ref_deactivation_reason` | Alasan deaktivasi: `MANUAL, SUPERSEDED`. FK masuk `policy_versions.deactivation_reason`. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::DeactivationReason`; `app/policy/service.py::deactivate`, `activate` menulis kode tetap; FK versi harus diganti. |
| `ref_evaluation_type` | Evaluasi: `DETERMINISTIC, HYBRID, SEMANTIC`. FK masuk `policy_rules.evaluation_type`. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::EvaluationType`, `app/policy/v2/wire.py::EvaluationType`, service/validator. Frontend `api.ts::evaluationTypes`, `PolicyReview::RuleEditor`; pertahankan sinkronisasi nilai. |
| `ref_example_label` | Label contoh: `BAD, GOOD`. FK masuk `policy_rule_examples.label`. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::ExampleLabel`; `app/policy/service.py::insert_plan` dan tes memakai GOOD/BAD; FK dan tabel contoh masih aktif. |
| `ref_flag_type` | Flag: `COVERAGE_INCOMPLETE, NEEDS_VALIDATOR, RULES_PENDING_REVIEW, SEVERITY_MISSING, SOURCE_CHANGED, UNRESOLVED_ITEMS`. FK masuk `policy_version_flags.flag_type`. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::FlagType`, `FLAG_BLOCKS_ACTIVATION`; service flags dan guard aktivasi; `policy_activation_blockers` 0006 membaca untuk LEGACY. Frontend menerima `flag_type` dan `blocks_activation` sebagai data. |
| `ref_not_requirement_reason` | Alasan: `DEFINITION, DUPLICATE, EXAMPLE, INTRODUCTION, NOT_AUDITABLE, OTHER`. FK masuk `policy_not_requirements.reason`. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::NotRequirementReason`; frontend `api.ts::notRequirementReasons`, `PolicyReview::NotRequirements` menghardcode filter. Backend API menerima reason. |
| `ref_obligation` | Modalitas: `MAY, MUST, MUST_NOT, SHOULD`. FK masuk `policy_rules.obligation`. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::Obligation`, `app/policy/v2/wire.py::Obligation`; frontend `api.ts::obligations`, `PolicyReview::ManualRuleForm` default MUST. |
| `ref_policy_version_status` | Lifecycle: `ACTIVE, COMPILING, DEACTIVATED, DISCARDED, DRAFT, IN_REVIEW`. FK masuk `policy_versions.lifecycle_status`, `policy_version_status_history.from_status/to_status`, `policy_version_status_transitions.from_status/to_status`. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::PolicyVersionStatus`, guard/history dan service; frontend `api.ts::lifecycleSteps`/`lifecycleLabels`, `PolicyReview::Stepper`. Banyak FK status dan transition menghalangi penghapusan. |
| `ref_rule_review_status` | Status rule: `APPROVED, EDITED, PROPOSED, REJECTED`. FK masuk `policy_rules.review_status`, `policy_not_requirements.review_status`. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::RuleReviewStatus`, `app/policy/service.py` review; frontend `api.ts::ReviewStatus`, `PolicyReview::statusText`, `RulesTable`, `NotRequirements`. |
| `ref_rule_subject` | Subjek rule: `JOURNAL_ENTRY, STATUS_TRANSITION, TICKET_STATE`. FK masuk `policy_rules.subject`. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::RuleSubject`, `app/policy/v2/wire.py::Subject`; frontend `api.ts::subjects` dan editor rule. |
| `ref_section_class` | Kelas section: `DEFINITION, EXAMPLE, INTRODUCTION, MIXED, NOT_AUDITABLE, OTHER, REQUIREMENT, TEMPLATE`. FK masuk —. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::SectionClass`, pembuatan/prompt DocumentMap; tak ada FK SQL atau endpoint katalog DB yang menjadi pemakai. Daftar Python tetap perlu diselaraskan sebelum pensiun. |
| `ref_section_disposition` | Disposisi: `HAS_RULES, NOT_REQUIREMENT`. FK masuk —. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::SectionDisposition`; saat ini tidak ada FK SQL dan tidak ada endpoint yang membaca tabel. |
| `ref_severity` | Tingkat: `CRITICAL, HIGH, LOW, MEDIUM`. FK masuk `policy_rules.severity`. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::Severity`; frontend `api.ts::severities`, editor/tabel review; FK dan nilai UI harus dimigrasikan bersama. |
| `ref_source_type` | Jenis sumber: `OUTLINE`. FK masuk `policy_versions.source_type`. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::SourceType`; `app/policy/source_import.py::import_outline` dan service menulis OUTLINE; FK versi harus diganti. |
| `ref_unresolved_kind` | Jenis kasar isu: `AMBIGUITY, CONFLICT, UNREADABLE_ASSET, UNRESOLVED_REFERENCE`. FK masuk `policy_unresolved_items.kind`. | `_no_delete` → `ref_forbid_delete`. | `app/policy/shared/contract.py::UnresolvedKind`, `app/policy/v2/wire.py::UnresolvedKind`, `app/policy/service.py` materialisasi; API/frontend menerima unresolved item. 0006 menambahkan `issue_code` tetapi tidak mengganti `kind`/FK ini. |

### Inventaris tabel DEFER AUDIT

| Tabel | Fungsi dan FK | Pembaca/penulis; trigger |
|---|---|---|
| `audit_runs` | Eksekusi audit; tidak memiliki FK keluar. FK masuk `audit_run_policy_versions`, `audit_results`. | `app/main.py::run_audit`, `execute_audit`, `list_runs`, `get_run`; frontend `api.ts::getRuns`, `getRunHistory`, `getRun`, `Workspace`, `main::App`. Tidak ada trigger. |
| `audit_run_policy_versions` | Join run audit dengan versi policy; keluar ke `audit_runs`, `policy_versions`. | Ditulis `app/main.py::run_audit`; dibaca query run/history di `app/main.py`. Tidak ada trigger. |
| `audit_results` | Hasil evaluasi per rule/tiket; keluar ke `audit_runs`, `audit_rules`. | Ditulis `app/main.py::execute_audit`, dibaca `list_results`/`get_run`; `app/demo_reset.py` mereset hasil dan metadata run. Frontend `api.ts::getResults`, `main::TicketDetail`. Tidak ada trigger. |

## Duplikasi katalog dan endpoint

- Seeder 0005 membentuk 17 tabel `ref_*`; enum backend paralel ada di `backend/app/policy/shared/contract.py` (`REFERENCE_TABLES`). Enum V2 kedua yang tumpang tindih ada di `backend/app/policy/v2/wire.py` untuk `Obligation`, `Subject`, `UnresolvedKind`, `EvaluationType`, dan `ConditionKind`.
- **Catatan peta frontend (diperbarui setelah perapian 2026-12-17):** rujukan `api.ts::...` di tabel di atas kini berada di folder `frontend/src/api/` (`types.ts`, `reviewTypes.ts`, `v3Types.ts`, `policy.ts`, `audit.ts`, `outline.ts`, `client.ts`; semua tetap diekspor lewat `api/index.ts`). Rujukan `PolicyReview::...` (Workbench, RulesTable, RuleEditor, ManualRuleForm, NotRequirements, Unresolved, Uncovered) kini di `frontend/src/features/policy/reviewLegacy/`, `Stepper` di `features/policy/Stepper.tsx`, dan layar V3 di `features/policy/reviewV3/`. `main::TicketDetail` kini `features/audit/TicketDetail.tsx`. Nama simbol tidak berubah.
- Daftar frontend yang identik/beririsan dengan DB: `frontend/src/api/` (`lifecycleSteps`, `ReviewStatus`, `severities`, `obligations`, `subjects`, `evaluationTypes`, `notRequirementReasons`); `frontend/src/features/policy/reviewLegacy/` (`statusText`, filter alasan, dan default form) juga mengulang sebagian nilai. Rujuk tabel RETIRE untuk pemetaan tiap `ref_*`.
- `GET /policy-catalog` (`backend/app/policy/api.py::get_catalog`) memanggil `backend/app/policy/shared/registry.py::catalog`; ia mengembalikan registry validator, condition fields, dan evidence sources, **bukan** membaca 17 tabel `ref_*`. Frontend memanggilnya melalui `getCatalog` di `frontend/src/api/` dari `reviewLegacy/Workbench`. Tidak ditemukan endpoint API yang SELECT katalog tabel `ref_*` secara langsung.
- Semua `ref_*` memiliki trigger `ref_<nama>_no_delete` → `ref_forbid_delete`; data katalog tidak dapat dihapus langsung. Pemensiunan perlu migrasi FK/check, kontrak Python, opsi UI, dan perilaku API bersamaan.

## Aliran data V3

1. `policy_versions` menyimpan snapshot Markdown dan SHA-256; 0006 memeriksa hash saat sumber baru/berubah dan mengunci identitas/sumber setelah DRAFT.
2. `compile_runs` menjadi ledger run. Untuk legacy, `compiler_strategy` default `LEGACY`; run yang ada tetap LEGACY. Kontrak V3 mengarahkan run baru ke `FULL_DOCUMENT_V3` dan mengikat `input_hash` ke hash sumber.
3. Kandidat dipetakan ke `policy_sections`, `policy_rules` (`source_refs` untuk grounding) dan `policy_unresolved_items` (`issue_code`, `candidate_key`). Saat ini backend yang terdeteksi masih menulis jalur service compiler yang ada; grep tidak menemukan integrasi aplikasi untuk `FULL_DOCUMENT_V3` atau `policy_review_events`.
4. Admin Review mendatang menulis keputusan append-only ke `policy_review_events`; `policy_state_fingerprint` merangkum sumber/run/rule/issue, attestation mengikat review ke fingerprint dan run saat ini.
5. `policy_activation_blockers`/`policy_activation_readiness` memeriksa syarat, dan `policy_version_guard` menolak transisi IN_REVIEW → ACTIVE bila masih ada blocker. Kode saat ini belum mengekspos endpoint readiness/attestation.

## Hambatan pemensiunan (ringkasan)

Semua tabel berstatus RETIRE di atas masih aktif. Hambatan konkrit per tabel adalah FK masuk yang dicantumkan pada inventaris, trigger `*_guard`/`*_no_delete`, serta fungsi backend/frontend yang disebut per baris. Khususnya `policy_version_status_transitions` dan `policy_version_flags` masih dipakai guard legacy; tabel `policy_status_sections` dan `audit_rules` terikat satu sama lain lewat FK komposit/hasil audit. `policy_review_events` dan status history append-only menambah batasan bahwa keputusan/event tidak dapat dihapus untuk “membersihkan” dependensi. Pemensiunan memerlukan migrasi terpisah dan persetujuan pemilik; belum dilakukan.

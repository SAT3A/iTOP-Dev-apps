# FULL_DOCUMENT_V3: persistence dan review

Modul `policy.full_document_persist` dan `policy.full_document_review` memisahkan simpanan compiler murni dari keputusan admin. Keduanya menerima koneksi psycopg dengan row factory dictionary, tidak melakukan `commit`, dan mengandalkan transaksi pemanggil. Data pengujian dalam modul tes bersifat sintetis.

## API persistence

- `persist_plan(db, *, version_id, run_id, plan, markdown, actor)` memvalidasi status versi/run, strategi V3 dan SHA-256 snapshot, lalu menyimpan hasil lengkap atau menangani scan tidak lengkap.
- `fail_run_v3(db, run_id, message, plan=None, actor="compiler")` menandai run terbuka sebagai FAILED dan mengembalikan versi COMPILING ke DRAFT. Pemanggil yang membatalkan transaksi sebelumnya harus memanggil fungsi ini di transaksi baru.
- `get_readiness(db, version_id)` meneruskan hasil `policy_activation_readiness` dari database.
- `assert_recompile_allowed(db, version_id)` menolak versi yang sudah memiliki event review atau rule selain PROPOSED dengan kode `NEW_VERSION_REQUIRED`.
- `clone_draft_version(db, version_id, actor)` membuat versi DRAFT berikutnya dengan snapshot/hash sama, menambahkan `cloned_from` pada `source_meta`, dan tidak menyalin rule atau issue.

`PersistError` memiliki `code`, `message`, dan `detail`; antara lain `VERSION_NOT_FOUND`, `VERSION_NOT_COMPILING`, `RUN_NOT_V3_RUNNING`, `SOURCE_HASH_MISMATCH`, `PRIMARY_SOURCE_MISMATCH`, dan `SOURCE_NOT_GROUNDED`.

## Urutan persistence dan alasan

Untuk hasil lengkap, fungsi mengunci versi dan memeriksa run, status, strategi, serta tiga hash terlebih dahulu. Lalu urutan tulisnya adalah:

1. `policy_sections` dari `split_markdown` (baris/section tersedia untuk FK anak).
2. `policy_rules`, setelah Python memeriksa kutipan sumber dan kesamaan tepat satu PRIMARY dengan kolom sumber kompatibilitas. Setelahnya constraint DB mengulang pemeriksaan bentuk dan konsistensi.
3. `policy_unresolved_items`, mengosongkan referensi section/kutipan yang tidak menunjuk section plan.
4. `compile_runs` (seluruh payload plan, metadata scan, status SUCCEEDED) dan `policy_versions` (current run, IN_REVIEW).

Semua perubahan berada pada transaksi pemanggil. Tidak ada penghapusan/penimpaan anak, penulisan `policy_not_requirements`, atau penulisan `policy_version_flags`. Scan tidak lengkap, terpotong, terhenti, atau terlalu besar tidak menyisipkan rule: payload diagnostik tetap disimpan, run menjadi FAILED, dan versi kembali DRAFT.

## API review dan event

Semua mutasi review mengunci versi `FOR UPDATE`, mensyaratkan status IN_REVIEW dan run saat ini FULL_DOCUMENT_V3, lalu menulis event append-only dalam transaksi yang sama.

- `approve_rule`, `bulk_approve`: persetujuan satu per satu; severity dan mandatory harus diberikan admin, sumber/kriteria/evidence harus lengkap dan tidak boleh ada issue terbuka untuk kandidat. Bulk mengembalikan keberhasilan dan penolakan per item; tidak ada jalur “approve semua” tanpa keputusan per rule.
- `edit_rule`: hanya menerima field isi/evaluasi yang diizinkan. Identitas, kutipan dan referensi sumber tidak dapat diedit. Nilai enum/validator diperiksa sebelum simpan; status hasil EDITED.
- `reject_rule`: membutuhkan catatan minimal 5 karakter.
- `add_manual_rule`: hanya menerima sumber yang unik dan ter-ground ke snapshot oleh `rule_grounding.ground_candidates`; ID ditetapkan dengan `assemble.assign_rule_ids`.
- `resolve_issue`: menerima lima jenis resolusi yang ditentukan kontrak; catatan minimal 10 karakter, atau 20 untuk `ACCEPTED_AS_IS_WITH_REASON`.
- `attest_document_review`, `revoke_attestation`: memakai fingerprint otoritatif database; attestation disimpan dengan run saat ini dan guard DB menjadi pemeriksaan akhir.
- `activate_version`: menonaktifkan versi ACTIVE sebelumnya sebagai SUPERSEDED dan mengaktifkan versi sasaran dalam satu transaksi/savepoint. Bila guard menolak, transaksi perubahan kedua versi dibatalkan dan readiness disertakan.

Event berisi actor, run/target yang sesuai FK komposit, serta `before_state`/`after_state` terbatas pada keputusan/perubahan (tanpa kutipan sumber atau kredensial). `policy_review_events` dan riwayat status tetap append-only; perubahan rule atau issue sesudah attestation membuat fingerprint lama basi.

### Pemetaan ReviewError

API dapat memetakan `ReviewError.code` ke HTTP. Konflik status, kepemilikan objek, issue kandidat terbuka, attestation/aktivasi, dan versi baru umumnya cocok untuk **409** (`VERSION_NOT_IN_REVIEW`, `RUN_NOT_V3`, `OPEN_CANDIDATE_ISSUE`, `ATTESTATION_BLOCKED`, `ACTIVATION_BLOCKED`, `NEW_VERSION_REQUIRED`). Field yang hilang/tidak valid atau sumber tidak unik umumnya cocok untuk **422** (`SOURCE_REFS_REQUIRED`, `PASS_CRITERIA_REQUIRED`, `EVIDENCE_REQUIRED`, `SEVERITY_REQUIRED`, `MANDATORY_REQUIRED`, `IMMUTABLE_FIELDS`, `INVALID_RULE`, `SOURCE_AMBIGUOUS`, `SOURCE_UNVERIFIED`, `RESOLUTION_NOTE_REQUIRED`). `VERSION_NOT_FOUND`, `RULE_NOT_FOUND`, dan `ISSUE_NOT_FOUND` dapat dipetakan ke 404. Pemetaan akhir tetap milik lapisan API.

## Aturan recompile

Versi yang memiliki event review atau rule tidak lagi PROPOSED tidak boleh dikompilasi ulang. Karena event append-only dan anak yang memiliki event tidak dapat dihapus, hasil baru dibuat pada versi DRAFT baru melalui `clone_draft_version`; snapshot dipertahankan, sedangkan rule/issue baru dibuat oleh compile berikutnya.

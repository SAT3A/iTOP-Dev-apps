# Panduan UI FULL_DOCUMENT_V3

Dokumen ini menjelaskan review FULL_DOCUMENT_V3 di frontend. Versi LEGACY tetap memakai Workbench lama; pemilihan layar didasarkan pada `compiler_strategy` run terbaru dari `GET /policy-versions/{id}/compile-runs`, bukan dari tebakan terhadap error API. Nilai strategi `null`/run belum ada tetap masuk jalur lama sampai compile baru dibuat.

## Peta tab

- **Ringkasan** — lifecycle Stepper, strategi/run terakhir, tahap, durasi, pemakaian model, metadata scan, hitungan status rule, issue terbuka, blocker readiness dari server, attestation, dan aktivasi.
- **Rules** — tabel/filter rule, detail source PRIMARY dan `source_refs`, criteria, evidence, ambiguities, usulan model (petunjuk saja), approve/reject/edit, serta bulk approve.
- **Perlu keputusan** — issue dikelompokkan berdasarkan `issue_code`; issue terbuka dapat diselesaikan atau menjadi titik awal rule manual. Issue selesai dapat ditampilkan terpisah.
- **Dokumen sumber** — section, heading, rentang baris, dan teks sumber read-only. Tautan dari rule/issue membuka section terkait. Teks sumber dirender sebagai teks biasa; tidak ada HTML mentah.
- **Riwayat** — event append-only, actor, waktu, rule/issue terkait, perubahan, catatan dan jenis resolusi bila tersedia pada `after_state`.

## Alur pengguna

1. Pada versi DRAFT, pilih **Ikuti pengaturan server** (default; body compile tidak menyertakan `strategy`), **Lama (LEGACY)**, atau **Dokumen utuh (FULL_DOCUMENT_V3)**. Pilihan eksplisit saja yang dikirim. Compile V3 yang sedang berjalan menampilkan substage dan waktu berjalan; pembatalan dikirim ke endpoint cancel.
2. Jika run V3 lengkap, versi masuk IN_REVIEW dan layar V3 menampilkan data hasil dari server. Jika gagal/scan tidak lengkap, versi kembali DRAFT; UI menampilkan `error_summary` dan penjelasan bahwa rule tidak tersimpan, lalu compile dapat dicoba lagi.
3. Review rule dan issue. Approve mewajibkan admin memilih severity serta mandatory; nilai model hanya petunjuk dan tidak menjadi pilihan awal. Untuk bulk approve keputusan dapat diisi per rule atau satu nilai yang secara eksplisit diterapkan ke semua pilihan. Server mengembalikan keberhasilan/kegagalan per item.
4. Selesaikan issue memakai salah satu `resolution_kind` yang valid dan catatan wajib. Mutasi selalu diikuti pemuatan ulang data server.
5. Baca dokumen sumber lengkap dan tinjau semua rule, lalu centang konfirmasi eksplisit dan jalankan Attest. Readiness server tetap mengatur syarat; jika state/run berubah, attestation tampil USANG dan harus dilakukan ulang.
6. Aktivasi memerlukan readiness tanpa blocker pada UI, tetapi server tetap pemeriksa akhir. Dialog merangkum jumlah rule non-REJECTED dan severity. Untuk V3, server menonaktifkan versi ACTIVE sebelumnya dengan alasan `SUPERSEDED`. Compile ulang V3 membuat versi DRAFT baru; versi review lama tidak diubah.

## Bentuk data yang dipakai

- `v3/review`: `version`, `strategy`, `run` (`status`, `stage`, `progress`, `usage`, `scan`, `error_summary`), `rules`, `issues`, `sections`, `readiness`, `attestation`, `events`.
- `compile-runs`: daftar run terbaru beserta status/waktu dan `compiler_strategy`; field baru `compiler_strategy` dipakai untuk routing UI.
- Mutasi menggunakan kontrak di `full-document-v3-api.md`: approve severity/mandatory wajib, reject note, edit `changes`, bulk `items`, manual rule (`section_id`, `anchor_hint`, requirement/field rule), resolve `resolution_kind`/note, attestation, readiness/events, cancel dan activate.
- Sumber, kutipan, nomor baris, hash, dan `rule_id` yang tampil berasal dari server. Manual rule menggunakan `anchor_hint` yang dimasukkan admin sebagai locator; kutipan/nomor baris final dan `rule_id` ditentukan Python melalui grounding. UI tidak mengirim ulang kutipan issue/sumber dari response.

## Label kode dan sumber

Label yang diketahui dipetakan di `frontend/src/features/policy/labels/v3Labels.ts`. Kode tak dikenal tetap terlihat mentah agar tidak tersembunyi.

- **Issue**: `SOURCE_UNVERIFIED`, `SOURCE_AMBIGUOUS`, `DOCUMENT_SCAN_INCOMPLETE`, `DOCUMENT_TOO_LARGE`, `COMPLETENESS_FINDING`, `CRITERIA_INCOMPLETE`, `NEEDS_VALIDATOR`, `SOURCE_REFS_MISSING`, `OBLIGATION_UNSUPPORTED`, `DUPLICATE_CANDIDATE`, `MODEL_QUESTION`, `CONDITION_UNMAPPED`, `MANUAL`. Sumber kontrak: compiler/persist V3 (`full_document_v3_*`, `full_document_persist.py`) dan kolom `issue_code`.
- **Blocker**: `NEEDS_VALIDATOR`, `CRITERIA_INCOMPLETE`, `SOURCE_REFS_MISSING`, `OPEN_ISSUES`/`OPEN_ISSUE`, `PROPOSED_RULES`/`RULES_PROPOSED`, `NO_ACTIVE_RULES`, `ATTESTATION_REQUIRED`, `ATTESTATION_STALE_RUN`, `ATTESTATION_STALE_STATE`, `DOCUMENT_SCAN_INCOMPLETE`, `SOURCE_CHANGED`. Sumber otoritatif runtime adalah `readiness.blockers` dari `policy_activation_readiness`; label harus diselaraskan jika function database menambah kode.
- **Error API**: pemetaan di file tersebut mencakup kode yang ditemukan pada `ReviewError` (`backend/policy/full_document_review.py`), `PersistError` (`backend/policy/full_document_persist.py`), dan mapper `{code,message,detail}` `v3_call`/`call` dalam `backend/policy_api.py`. Jika kode tidak dikenal, fallback ke `message` server; bila tidak tersedia kode tetap ditampilkan.
- **Jenis resolusi (kontrak `resolve_issue`/`ISSUE_RESOLUTIONS` di `backend/policy/full_document_review.py`)**: `RULE_EDITED`, `RULE_REJECTED`, `SOURCE_CORRECTED`, `RULE_ADDED`, `ACCEPTED_AS_IS_WITH_REASON`. Catatan minimal 10 karakter; `ACCEPTED_AS_IS_WITH_REASON` minimal 20.
- **Field edit (allowlist `EDITABLE_FIELDS` dan `V3EditBody` di `backend/policy/full_document_review.py` / `backend/policy_api.py`)**: `requirement`, `obligation`, `subject`, `evaluation_type`, `validator_name`, `validator_params`, `needs_validator`, `applicability`, `evidence_sources`, `criteria`, `severity`, `mandatory`, `weight`, `ambiguities`, `depends_on`. Identitas dan provenance sumber tidak dapat diedit.

## Belum diverifikasi

- Daftar kode blocker yang sebenarnya bergantung pada versi SQL function `policy_activation_readiness` di database target. Label dikenal hanya berdasarkan bukti di repo; kode lain sengaja ditampilkan mentah.
- Nama issue valid berasal dari keluaran compiler; label dan perhatian isu yang tidak dikenal memakai kode mentah dan label perhatian “belum dipetakan”.
- API review tidak mengembalikan riwayat status versi. Tab Riwayat hanya menampilkan review events yang tersedia pada `events`; tidak ada endpoint riwayat status terpisah yang ditambahkan.
- Durasi bergantung pada waktu `compile-runs`; bila timestamp tidak tersedia, UI menampilkan “Belum tersedia”. Metadata scan/model/call mengikuti report run yang disediakan server.
- Tidak diverifikasi melalui browser/interaksi jaringan, ukuran payload dokumen besar, atau guard aktivasi pada database target.

## Daftar periksa manual — versi 127

Gunakan lingkungan UI yang memiliki versi uji **127**. Pastikan data tersebut aman untuk pengujian dan jangan menganggap versi 127 tersedia di semua instalasi.

1. **Compile V3**: pada DRAFT v127 pilih “Dokumen utuh (FULL_DOCUMENT_V3)”, klik Compile; pastikan tidak ada teks sumber/hash/rule_id pada request body, strategi run V3 terdeteksi, dan tampilan V3 muncul.
2. **Scan gagal**: gunakan dokumen uji yang menghasilkan scan gagal/tidak lengkap; pastikan status akhir FAILED, `error_summary` terlihat, pesan menyatakan versi kembali DRAFT dan tidak ada rule tersimpan, lalu compile lagi.
3. **Cancel**: mulai compile V3, amati substage/durasi, klik Batalkan; pastikan polling berhenti setelah status akhir dan navigasi versi tidak mempertahankan polling.
4. **Approve tanpa severity**: buka Setujui, biarkan severity atau mandatory kosong; tombol tidak dapat dijalankan dan tidak ada request approve.
5. **Approve dengan issue terbuka**: pilih rule yang memiliki issue terbuka; cobalah setujui setelah keputusan eksplisit; bila server mengembalikan konflik, pesan tetap berada pada konteks review dan issue dapat dibuka dari tab terkait.
6. **Bulk approve**: pilih beberapa rule PROPOSED, uji keputusan per item dengan field kosong (submit tertahan), lalu isi setiap severity/mandatory atau pilih mode satu keputusan bersama secara eksplisit; verifikasi hasil berhasil/gagal dan alasan per item.
7. **Resolve issue**: buka issue, pilih salah satu dari lima resolution_kind, uji catatan kurang dari minimum, lalu selesaikan dengan catatan yang cukup; issue pindah ke daftar selesai dengan actor, waktu, catatan.
8. **Attest**: tanpa centang konfirmasi, tombol nonaktif; centang konfirmasi, attest; pastikan actor/waktu dan status SAH tampil.
9. **Attestation USANG**: edit rule setelah attest; muat ulang dan pastikan readiness menandai state stale, UI menyatakan “Review berubah setelah attestation; lakukan attest ulang”, lalu lakukan attest ulang.
10. **Aktivasi**: pastikan blocker readiness ditampilkan apa adanya dan tombol nonaktif bila blocker ada. Pada versi siap, periksa ringkasan jumlah/severity, konfirmasi aktivasi, lalu cek lifecycle serta bahwa versi ACTIVE sebelumnya menjadi DEACTIVATED/SUPERSEDED.
11. **Compile ulang → versi baru**: dari IN_REVIEW pilih “Compile ulang (membuat versi baru)”, konfirmasi; pastikan UI berpindah ke DRAFT versi baru, versi v127 lama dan review-nya tidak berubah.

Build frontend yang diminta adalah pemeriksaan TypeScript dan Vite; daftar ini harus dijalankan manual di browser pada backend/database uji oleh pengguna.

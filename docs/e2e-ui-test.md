# Uji UI dengan database `audit_test`

Panduan ini hanya untuk melihat hasil uji dan panel review. Tidak ada langkah yang perlu menulis data.

## Yang diuji

- Backend dan UI membaca database terpisah bernama `audit_test`, bukan database utama `audit`.
- Isi uji yang diharapkan: policy **E2E TEST**, policy id `111`, versi id `126`, sumber berakhir pada sec-13, status **IN REVIEW**, serta 14 rule berstatus **PROPOSED**.
- Data versi 126 berasal dari klien tiruan/preflight. **Data itu bukan hasil model nyata dan bukan benchmark model.**
- Yang dilihat: daftar rule, panel **Dasar kewajiban**, bagian bukan-requirement, dan flag.

Panduan ini **bukan** uji Compile, uji Bedrock, uji database `audit`, atau persetujuan SOP. Jangan membuka/menyalin teks sumber ke laporan.

## Menjalankan

1. Buka PowerShell terminal 1, lalu jalankan dari folder backend:

   ```powershell
   Set-Location 'E:\Work\CLOUD PROJECTS\iTop AI Docs\auditor-lab\backend'
   .\scripts\run_backend_test_db.ps1
   ```

   Skrip memastikan Docker DB aktif, membuat `audit_test` jika belum ada, memigrasikannya ke head, lalu menjalankan backend di `127.0.0.1:8000`. Skrip menolak start jika port 8000 sudah dipakai. Hentikan backend lama dari terminal pemiliknya sendiri; skrip tidak akan mematikannya.

2. Buka PowerShell terminal 2, lalu jalankan frontend:

   ```powershell
   Set-Location 'E:\Work\CLOUD PROJECTS\iTop AI Docs\auditor-lab\frontend'
   npm.cmd run dev -- --host 127.0.0.1
   ```

3. Buka <http://127.0.0.1:5173/#policies>.
4. Pada daftar policy, buka **E2E TEST**. Pastikan versi terbaru berstatus **IN REVIEW** dan daftar memperlihatkan sec-2 sampai sec-13.
5. Buka panel **Rule (14)**. Pilih/buka sebuah baris rule; pastikan panel **Dasar kewajiban** tampil. Lihat juga tab **Bukan requirement** dan flag yang ditampilkan.

Jika pemilik meminta nilai batch lain, parameter skrip dibatasi 1–8; bawaan tetap 4. Contoh: ` .\scripts\run_backend_test_db.ps1 -CompilerEnrichBatchSize 4`.

## Jangan dilakukan pada sesi inspeksi ini

- Jangan klik **Setujui dan aktifkan** (Approve/Activate), aksi review rule, atau bulk review.
- Jangan klik **Compile** atau **Compile ulang** sebelum diminta secara khusus.
- Jangan menutup terminal backend dengan Ctrl+C saat kompilasi sedang berjalan.
- Jangan mengubah atau menghapus data `audit_test`, apalagi database `audit`.

**Peringatan Compile di masa depan:** tombol Compile/Compile ulang dari UI mode ini akan menghubungi Bedrock nyata dengan kredensial yang tersedia di environment/.env; panggilan dapat menimbulkan biaya. Compile ulang akan mengganti hasil kompilasi dan review versi 126 di `audit_test` (data uji, bukan data utama). Jika nanti diizinkan mencoba, pantau UI dan hentikan dengan tombol **Batalkan** bila perlu; jangan mematikan terminal ketika run berjalan.

## Gejala dan kemungkinan penyebab

| Gejala | Kemungkinan penyebab / tindakan |
|---|---|
| Skrip menolak karena port 8000 dipakai | Backend lain sedang berjalan. Periksa PID/nama yang disebut, hentikan dari terminal pemiliknya, lalu coba ulang. Jangan matikan proses yang tidak dikenal. |
| Docker DB tidak bisa siap | Docker Desktop belum berjalan atau service DB gagal health-check; minta pemilik memeriksa Docker sebelum mengulang. |
| Skrip berhenti karena database dasar bukan `audit` | Environment proses menunjuk database lain. Jangan mengubah `.env`; minta pemilik memeriksa konfigurasi. |
| Skrip berhenti karena ada run `QUEUED/RUNNING` | Ada pekerjaan kompilasi yang mungkin masih berlangsung; jangan memaksa start atau mengubah statusnya. Minta pemilik memeriksa. |
| Halaman tidak dapat memuat policy | Backend belum siap, URL/port salah, atau terminal backend berhenti. Lihat pesan aman di terminal backend; jangan menyalin secret. |
| `E2E TEST` / versi 126 tidak terlihat | `audit_test` mungkin kosong/tidak berisi data preflight yang diharapkan. Jangan impor atau membuat data; hentikan uji dan minta pemilik memeriksa. |
| Panel **Dasar kewajiban** kosong | Rule mungkin tidak punya basis atau sumber berubah. Catat hanya id rule dan status basis; jangan menyalin teks sumber. |
| Compile nanti gagal autentikasi/throttle | Koneksi/izin/kuota Bedrock atau batas layanan; hentikan dengan **Batalkan** bila masih berjalan dan hubungi pemilik. Jangan mengulang Compile tanpa izin. |

## Verifikasi read-only di DBeaver

Pilih koneksi database **`audit_test`**. Semua query di bawah hanya `SELECT`; jangan menjalankan query perubahan.

### Status versi dan run

```sql
SELECT v.id AS version_id, v.policy_id, v.lifecycle_status,
       r.id AS run_id, r.status AS run_status
FROM policy_versions v
LEFT JOIN compile_runs r ON r.id = v.current_compile_run_id
WHERE v.id = 126;
```

### Jumlah rule, bukan-requirement, unresolved, dan flag

```sql
SELECT
  (SELECT count(*) FROM policy_rules WHERE policy_version_id = 126) AS rules,
  (SELECT count(*) FROM policy_not_requirements WHERE policy_version_id = 126) AS not_requirements,
  (SELECT count(*) FROM policy_unresolved_items WHERE policy_version_id = 126) AS unresolved,
  (SELECT count(*) FROM policy_unresolved_items WHERE policy_version_id = 126 AND resolved_at IS NULL) AS unresolved_open,
  (SELECT count(*) FROM policy_version_flags WHERE policy_version_id = 126 AND cleared_at IS NULL) AS open_flags;
```

### Metrik V2 tanpa mengambil seluruh validation report

```sql
SELECT id AS run_id, status,
       validation_report -> 'v2' -> 'metrics' AS v2_metrics
FROM compile_runs
WHERE policy_version_id = 126
ORDER BY id DESC
LIMIT 1;
```

### Bukti database `audit` tidak berubah

Jalankan query hitungan ini sebelum dan sesudah uji pada koneksi **`audit`**. Baseline pelaksanaan ini memiliki 35 tabel publik; semua hitungan sebelum dan sesudah uji identik:

| Tabel | Baris | Tabel | Baris |
|---|---:|---|---:|
| alembic_version | 1 | audit_results | 0 |
| audit_rules | 0 | audit_run_policy_versions | 0 |
| audit_runs | 0 | compile_runs | 41 |
| policies | 21 | policy_not_requirements | 480 |
| policy_rule_additional_sources | 0 | policy_rule_examples | 0 |
| policy_rules | 180 | policy_sections | 280 |
| policy_status_sections | 0 | policy_unresolved_items | 200 |
| policy_version_flags | 120 | policy_version_status_history | 203 |
| policy_version_status_transitions | 8 | policy_versions | 41 |
| ref_compile_run_status | 5 | ref_compile_stage | 5 |
| ref_condition_kind | 2 | ref_deactivation_reason | 2 |
| ref_evaluation_type | 3 | ref_example_label | 2 |
| ref_flag_type | 6 | ref_not_requirement_reason | 6 |
| ref_obligation | 4 | ref_policy_version_status | 6 |
| ref_rule_review_status | 4 | ref_rule_subject | 3 |
| ref_section_class | 8 | ref_section_disposition | 2 |
| ref_severity | 4 | ref_source_type | 1 |
| ref_unresolved_kind | 4 |  |  |

Query hitungan berikut menghitung baris secara tepat tanpa menampilkan nilai tabel:

```sql
SELECT t.table_name,
       (xpath('/row/n/text()', query_to_xml(
          format('SELECT count(*) AS n FROM public.%I', t.table_name),
          false, true, ''
       )))[1]::text::bigint AS row_count
FROM information_schema.tables t
WHERE t.table_schema = 'public' AND t.table_type = 'BASE TABLE'
ORDER BY t.table_name;
```

Periksa juga hash dan panjang sumber versi 1. Query ini tidak mengembalikan teks sumber:

```sql
SELECT id, length(source_markdown) AS source_length,
       md5(source_markdown) AS source_md5
FROM policy_versions
WHERE id = 1;
```

Nilai yang diharapkan: panjang `17690` dan MD5 `81d124d879e11a809f62b3170b2ab000`; hitungan semua tabel sebelum/sesudah harus sama.

## Kembali ke database utama

Setelah memastikan tidak ada kompilasi yang berjalan, hentikan backend test dengan Ctrl+C di terminal 1. Tutup terminal frontend jika sudah selesai. Lalu jalankan backend seperti biasa dari folder `backend` (environment normal dari `.env`):

```powershell
Set-Location 'E:\Work\CLOUD PROJECTS\iTop AI Docs\auditor-lab\backend'
.\venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Jangan mempertahankan terminal backend test terbuka saat memakai backend utama. Skrip test hanya mengatur `DATABASE_URL` dan flag compiler di prosesnya sendiri serta proses anaknya; tidak mengubah `.env`.

# Standar Dokumentasi Ticket (Sampel Sintetis)

## 1. Tujuan

Dokumen ini menetapkan standar dokumentasi ticket agar engineer lain dapat melanjutkan pekerjaan.

## 2. Status Pending

Status Pending hanya boleh dipakai jika ticket benar-benar menunggu pihak lain.

Alasan pending harus menyebut apa yang ditunggu, siapa yang ditunggu, dan kapan follow-up dilakukan.

Contoh tidak diperbolehkan:

```
Pending - akan dicek nanti.
```

Contoh standar:

```
[PENDING]
Reason: Menunggu approval customer.
Next Follow-up: 28-Aug-2026 13:00 WIB
```

## 3. Handover

Handover wajib dibuat jika shift engineer selesai atau ticket masih berjalan.

:::info
Handover dicatat di journal dan tidak memakai status baru.
:::

Template handover:

```
[HANDOVER]
Issue:
Next Action:
Owner:
```

## 4. Template Master

Gunakan format waktu DD/MM/YYYY HH:MM WIB pada setiap entri.

Template handover master:

```
[HANDOVER]
Issue:
Next Action:
Owner:
```

## 5. Keamanan

Dilarang menyimpan password atau token di ticket.

## 6. Tanggung Jawab Team Lead

Team Lead melakukan review kualitas ticket setiap minggu.

# Payment CMT

Implementasi PRD Payment CMT v1.0, 26 November 2026. Payment vendor tetap memakai
URL, data, peran, bukti, ekspor, dan alur sebelumnya dengan label **Payment Invoice**.
Payment CMT memiliki data penerimaan, tagihan, dan pelunasan tersendiri.

## Alur penggunaan

1. Purchasing membuka **Master → Produk → Tarif produksi CMT**, memilih produk
   dan CMT aktif, lalu mengisi harga positif dan tanggal Berlaku Mulai. Kombinasi
   produk/CMT/tanggal tidak boleh duplikat. Tarif bisa ditambahkan atau diperbaiki.
2. Di **Payment CMT → Penerimaan CMT → Tambah Penerimaan**, isi tanggal terima,
   produk, CMT, dan qty bulat positif. Tarif terbaru yang berlaku pada tanggal
   terima serta subtotal ditampilkan dari server. Tanpa JavaScript, gunakan
   **Tinjau nominal**. Contoh 240 × Rp28.500 = Rp6.840.000.
3. Tinjau harga sebelum simpan. Jika tarif atau penerimaan berubah setelah
   pratinjau, server menolak penyimpanan dan menampilkan pratinjau baru. Mengubah
   qty saja mempertahankan harga penerimaan; perubahan tanggal/produk/CMT mengambil
   tarif kembali. Penerimaan belum ditagihkan dapat diubah atau dibatalkan dengan alasan.
4. **Tagihan CMT → Buat Tagihan** mengambil semua penerimaan belum ditagihkan
   dalam rentang tanggal inklusif untuk CMT pilihan. Tinjau rincian dan total,
   lalu simpan. Penerimaan yang sudah terambil, diubah, dibatalkan, atau baru masuk
   setelah pratinjau mengharuskan peninjauan ulang. Periode tanpa penerimaan ditolak.
5. Jika sudah ada tagihan utama aktif untuk CMT dan pasangan tanggal yang sama,
   sistem membuat **Tagihan Tambahan** yang mengacu ke tagihan utama. Hanya
   penerimaan yang masih belum ditagihkan diambil. Tagihan utama yang Lunas tetap
   dapat menjadi acuan tambahan. Tagihan dibatalkan tidak menghalangi utama baru.
6. Direktur membuka rincian, memeriksa penerimaan serta total, melakukan transfer
   melalui kanal perusahaan, lalu memilih **Catat Pelunasan**. Isi tanggal bayar
   aktual dan bukti PDF/JPG/PNG maksimal 5 MB. Nominal otomatis sama dengan total
   tagihan dan hanya satu pelunasan penuh diterima. Aplikasi mencatat transfer
   yang sudah dilakukan; tidak mengirim transfer bank.
7. Purchasing dapat membatalkan tagihan Belum Lunas dengan alasan. Rincian asal
   dan audit tetap tersimpan, penerimaan tersedia lagi. Tagihan Lunas terkunci.

Tanggal penerimaan dan pelunasan tidak boleh setelah hari ini di Asia/Jakarta,
terlepas dari zona waktu aktif pada request. Tarif mendatang boleh dijadwalkan.
Semua akun aktif yang dapat membaca Payment Invoice dapat membaca rekap, histori,
dan bukti CMT melalui pemeriksaan akses yang sama. Hanya Purchasing dapat menulis
tarif/penerimaan/tagihan, dan hanya Direktur non-superuser dapat melunasi.

## Histori dan nominal

Antrean Tagihan CMT dibuka dengan semua periode agar tunggakan lama tetap terlihat.
Histori dibuka dengan **Bulan Ini**, dari hari pertama sampai terakhir bulan WIB.
Filter periode kustom, CMT termasuk nonaktif, dan status dapat digabung. Tagihan
ditampilkan jika periodenya beririsan dengan filter, dengan nilai utuh. Status
kosong berarti semua status aktif; status Dibatalkan tersedia sebagai pilihan.
Ringkasan seluruh hasil, termasuk halaman berikutnya, mengecualikan pembatalan.

Rincian menggunakan snapshot saat tagihan dibuat. Nama CMT dan nama produk pada
tagihan tetap tersimpan meskipun master berubah. Ringkasan produk memisahkan tarif
berbeda. Penerimaan, tagihan, dan pelunasan memakai Decimal; ringkasan SQL menjumlah
sen sebagai bilangan bulat agar SQLite tidak menggeser nominal desimal.
Harga, subtotal penerimaan, dan total satu tagihan dibatasi Rp999.999.999.999,99
untuk menjaga presisi sen yang sama pada SQLite dan PostgreSQL.

## Migrasi dan transaksi

Jalankan migrasi pada database/schema aplikasi yang benar sebelum membuka menu baru:

```powershell
.\.venv\Scripts\python.exe manage.py database_status
.\.venv\Scripts\python.exe manage.py migrate
```

`0014_cmt_payments` menambahkan lima tabel tanpa mengubah data invoice atau produksi
sebelumnya. Tidak ada tarif atau penerimaan yang dibuat otomatis dari PO lama.
Isi tarif master sebelum input penerimaan pertama.

Semua penulis keuangan CMT mengunci baris CMT terlebih dahulu dengan urutan yang
sama. SQLite mengambil reservasi tulis; PostgreSQL memakai row lock. Pembuatan
tagihan dan rincian/claim, pembatalan serta pelepasan claim, dan penyimpanan bukti
serta perubahan Lunas masing-masing atomik. Kegagalan bukti atau audit membatalkan
seluruh transaksi. Constraint database membatasi satu claim aktif per penerimaan,
satu tagihan utama aktif per CMT/periode, dan satu pelunasan per tagihan.

Pratinjau ditandatangani server, terikat ke akun, request ID, input, versi penerimaan,
dan tarif/daftar penerimaan. Masa berlaku satu jam; form kedaluwarsa perlu ditinjau
ulang. Request ID unik mencegah POST create/pelunasan terulang menjadi data ganda.
Perubahan penerimaan menyimpan snapshot sebelum/sesudah di Log. Pembatalan menyimpan
alasan serta akun dan waktu. Bukti disimpan di database dan hanya disajikan melalui
endpoint terautentikasi dengan `private, no-store`.

Perintah `reset_trial_data` mencakup transaksi CMT, termasuk tambahan, namun tetap
mempertahankan tarif. Tetap memakai preview dan backup wajib seperti sebelumnya.
Encoder backup mempertahankan presisi mikrodetik agar timestamp audit pulih utuh.

## Verifikasi

```powershell
.\.venv\Scripts\python.exe manage.py test tracking --noinput
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe -m ruff check tracking config scripts
node --check static/cmt.js
node scripts/test_cmt_preview.cjs
```

`tracking/test_cmt_payments.py` mencakup tarif efektif, snapshot harga, contoh PRD,
qty/tanggal/nominal tidak valid, konflik pratinjau, idempotensi, invoice tambahan,
pembatalan, transaksi rollback, hak akses server, bukti gagal, pelunasan ulang,
filter irisan/inaktif/status, agregat lintas halaman, presisi nominal besar,
reset dengan tambahan, serta permintaan tagihan/pelunasan/pembatalan bersamaan.
Suite lama tetap memeriksa Payment Invoice dan alur produksi.

Hasil akhir lokal: 265 tes selesai, 255 lulus dan 10 tes khusus PostgreSQL dilewati.
Pemeriksaan Django, drift migrasi, Ruff, whitespace diff, sintaks JavaScript, dan
uji respons pratinjau JavaScript juga lulus.

Audit migrasi `0013 → 0014` pada salinan `severli.sqlite3` memverifikasi 30 tabel
lama tetap mempertahankan isinya dan lima tabel CMT ditambahkan. Penambahan metadata
content type/permission Django diperbolehkan; baris metadata lama tetap diperiksa.
File asli tidak diubah. File `local.sqlite3` lama tidak dapat dipakai untuk audit
ini karena sudah tidak memiliki tabel `tracking_roll`; migrasi lamanya gagal
sebelum mencapai `0014`.

Pengujian lokal memakai SQLite terisolasi. Tes concurrency juga dapat dijalankan
dengan PostgreSQL terpisah melalui `TEST_DATABASE_URL`, termasuk CI proyek.
Database produksi belum dimigrasikan. Pemeriksaan visual interaktif belum selesai
karena akses browser Computer Use tidak tersedia dan akses aplikasi timeout.

# Severli PO Tracker

Pelacakan bahan dari invoice vendor, pengiriman dan penerimaan CMT, sampai hasil
produksi selesai dikirim ke gudang. Antarmuka berbahasa Indonesia.

## Lokal

Gunakan Python 3.12. Untuk menjalankan aplikasi di Windows, buka PowerShell
di folder proyek lalu jalankan:

```powershell
.\run-local.cmd
```

Buka `http://127.0.0.1:8765/login/` dan tekan `Ctrl+C` untuk menghentikan server.
Launcher ini menyiapkan virtual environment jika belum ada dan menjalankan migrasi.
Database aktif dan jumlah data ditampilkan sebelum server berjalan. Jika `.env`
berisi `DATABASE_URL`, input lokal langsung disimpan ke PostgreSQL/Supabase pada
`DATABASE_SCHEMA` yang sama. Data SQLite lama tidak dipindahkan otomatis.

Jika ingin menjalankan langkahnya secara manual:

```powershell
py -3.12 -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
./.venv/Scripts/python.exe manage.py migrate
./.venv/Scripts/python.exe manage.py createsuperuser
./.venv/Scripts/python.exe manage.py runserver 127.0.0.1:8765
```

Admin dapat membuat akun purchasing dan direktur di halaman Akun. Untuk tampilan contoh,
jalankan `manage.py seed_contoh` saat `DEBUG=true`.

## Alur operasional

1. Di **Vendor → Tambah bahan**, isi metadata invoice dan hingga 10 panel Nama bahan.
   Setiap panel memiliki baris warna dengan lokasi opsional serta yard per roll.
   **Tambah baris** menambah warna; **Tambah nama bahan** menambah panel bahan.
   Tempel yard atau impor CSV/XLSX pada baris warna yang sesuai. Nomor PO belum diisi.
2. Cari nomor invoice di detail vendor, buka invoice, lalu pilih roll Tersedia dan
   CMT tujuan untuk mengajukan alokasi. Satu pengajuan dapat memuat beberapa
   bahan/warna dari satu invoice; roll menjadi Menunggu.
3. Di Alokasi, isi tanggal kirim kain dan gunakan **ACC dan tandai dikirim**.
   Seluruh roll dalam pengajuan langsung Dikirim. Penolakan wajib menyertakan alasan.
4. Buka CMT tujuan dan catat tanggal serta roll yang sudah diterima. Penerimaan
   sebagian diperbolehkan. Isi nomor PO setelah seluruh roll dalam pengiriman
   diterima. Pilih produk dari Master; isi **Pemakaian Paten (yard/pcs)** di sebelah
   nama saat membuat atau mengubah **Master → Produk**. Patokan khusus per bahan
   dapat diisi lewat **Master → Pemakaian Paten Bahan**. Snapshot dan estimasi diambil saat
   bahan dihubungkan ke PO. Penggantian produk draft juga dikelola di CMT.
5. Buka **PO → CMT → nomor PO**. Informasi PO hanya mengubah tanggal order.
   Klik **Isi ukuran/Rincian ukuran** untuk mencatat total hasil S/M/L atau ukuran
   custom pada setiap item bahan–warna. Total item dihitung otomatis; angka baru
   mengganti hasil ukuran tersebut. Tabel utama tetap satu baris per item.
6. Tambah transaksi kiriman gudang dengan jumlah per ukuran. Pembanding selisih
   adalah estimasi dari total yard alokasi dan snapshot patokan, bukan hasil aktual.
   Pilih kelanjutan kiriman pada setiap unit. **Pengiriman sudah final** menutup unit;
   kekurangan memerlukan Keterangan Selisih dan menjadi **Selesai dengan Selisih**.
   PO selesai setelah semua unit final. Perubahan hasil aktual tidak mengubah estimasi.

Kiriman baru tidak boleh melebihi sisa setiap ukuran dan hasil ukuran tidak boleh
dikurangi di bawah kiriman ukuran tersebut. Hasil kosong berbeda dari hasil nol. Kelebihan pada
data lama tetap ditampilkan sebagai anomali per bahan/warna; jumlah bersih antarpasangan
tidak dapat menutupi kekurangan unit lain. Pengiriman tidak selesai otomatis hanya
karena terkirim sudah mencapai estimasi. Panel Roll PO tetap tidak digunakan.

Panduan patokan, snapshot, status/finalisasi, migrasi `0010–0011`, dan data lama
tersedia di [Pemakaian Paten Bahan](docs/MATERIAL_USAGE.md).

File invoice PDF, JPG, atau PNG (maksimal 10 MB) tetap disimpan di database;
unduh serta penggantian lampiran tersedia pada invoice. Purchasing mengisi dan
melakukan ACC, Direktur melihat serta mengunduh, dan Admin mengelola akun serta
melihat riwayat. Hak akses juga diperiksa pada server.

Menu **Payment Invoice** menampilkan tagihan langsung dari invoice. Purchasing wajib
mengisi total tagihan positif; format seperti `500.000.000` didukung. Semua role
dapat melihat posisi, riwayat, bukti, dan mengunduh Excel dua sheet. Hanya Direktur
dapat mencatat **Lunas/Cicil**, dengan bukti wajib per transaksi. Admin dapat
membuat akun **Accounting** untuk akses baca dan rekap. Status pembayaran berdiri
sendiri dari penyelesaian PO. Invoice lama ditandai **Perlu rekonsiliasi** sampai
posisi pembayaran dapat diverifikasi. Detail migrasi `0009`, backup lokal, serta
hasil dan batas verifikasi tersedia di [Payment Invoice](docs/PAYMENT_INVOICE.md).

Menu **Payment CMT** mencatat penerimaan barang jadi beserta biaya jasa produksinya.
Purchasing mengatur tarif per produk, CMT, dan tanggal efektif di
**Master → Produk → Tarif produksi CMT**, lalu mencatat penerimaan dan membuat
tagihan dengan pratinjau. Penerimaan terlambat untuk periode yang sudah ditagihkan
masuk ke Tagihan Tambahan. Hanya Direktur dapat mencatat pelunasan penuh dengan
bukti wajib. Panduan alur, migrasi `0014`, dan pengujian tersedia di
[Payment CMT](docs/PAYMENT_CMT.md).

Fitur **BS di CMT dan Refund Vendor** mengikuti PRD v1.1. Purchasing mengisi
**Master → Bahan → Harga per Yard (Rp)** sebelum mencatat BS. BS mengurangi yard
layak pakai dan tagihan invoice asal; kelebihan pembayaran menjadi kebutuhan
refund pada invoice yang sama. Direktur/Super Admin mencatat uang yang diterima
secara terpisah. Panduan, migrasi `0013`, hasil uji, peningkatan performa navigasi,
dan batas verifikasi tersedia di [BS dan Refund Vendor](docs/BS_REFUND_VENDOR.md).

Detail U-01 sampai U-09 dari PRD diterapkan sebagai **default implementasi yang
masih berupa usulan**, bukan keputusan yang sudah disetujui pengguna. Pilihan,
kompatibilitas data lama, dan hasil verifikasi dijelaskan di
[catatan implementasi](docs/PRD_IMPLEMENTATION.md).

Panduan ukuran, migrasi `0008`, dan rekonsiliasi kiriman historis tersedia di
[panduan ukuran per warna](docs/PRODUCTION_SIZES.md). Data lama tetap memakai
angka agregat sampai rincian dilengkapi; kiriman lama tidak dibagi otomatis.

## Variabel lingkungan

- `DEBUG`: `true` untuk lokal; `false` untuk produksi.
- `SECRET_KEY`: wajib di produksi.
- `DATABASE_URL`: URL PostgreSQL/Supabase, dipakai juga saat `DEBUG=true`.
- `DEV_DATABASE_URL`: opsional, menggantikan `DATABASE_URL` khusus mode lokal.
- `LOCAL_DATABASE`: opsional, memilih file SQLite secara eksplisit saat `DEBUG=true`,
  termasuk ketika `DATABASE_URL` terisi. Tanpa URL PostgreSQL, lokal memakai
  `severli.sqlite3`.
- `DATABASE_SCHEMA`: schema privat PostgreSQL untuk versi ini, misalnya `severli`.
  Wajib juga untuk koneksi PostgreSQL lokal; gunakan schema yang sama saat ingin
  membaca data produksi. Di Supabase Table Editor, pilih schema **severli**,
  bukan `public` atau schema lama `po_tracking`.
- `LEGACY_USERS_SCHEMA`: opsional, schema akun lama yang perlu disalin saat deploy.
- `DATABASE_SSL`: `require` secara default; `disable` untuk PostgreSQL lokal.
- `ALLOWED_HOSTS`, `CSRF_TRUSTED_ORIGINS`: host dan origin aplikasi.
- `TEST_DATABASE_URL`: opsional untuk menjalankan tes di PostgreSQL terpisah.
  Tes tidak memakai `DATABASE_URL` maupun `DEV_DATABASE_URL`.

Periksa tujuan penyimpanan tanpa menampilkan kredensial:

```powershell
$env:DEBUG = 'true'
./.venv/Scripts/python.exe manage.py database_status
```

Reset data percobaan selalu dimulai dengan pratinjau:

```powershell
./.venv/Scripts/python.exe manage.py reset_trial_data
./.venv/Scripts/python.exe manage.py reset_trial_data --apply --backup .verification/backups/trial-before-reset.json
```

Perintah ini menghapus **seluruh transaksi**: PO, invoice, roll, alokasi/penerimaan
CMT, hasil produksi, kiriman, pembayaran, BS/refund, lampiran, dan log percobaan.
Akun beserta password/hak akses, seluruh Master (termasuk CMT), dan patokan
pemakaian bahan tetap identik. Backup JSON harus berhasil ditulis dan diverifikasi
sebelum penghapusan; file yang sudah ada tidak ditimpa. Backup memuat data privat,
termasuk hash password dan lampiran, sehingga simpan di lokasi privat yang diabaikan Git.
Perintah hanya menyentuh schema/file database aktif, tidak schema lama atau SQLite lain.
Jika perlu pemulihan, lakukan segera pada database yang masih kosong melalui
`manage.py loaddata <file-backup.json>`; backup mencakup data sebelum reset.

## Deploy

`build.sh` membuat schema yang dikonfigurasi, menjalankan migrasi, lalu menyalin akun lama jika
`LEGACY_USERS_SCHEMA` diisi. Untuk layanan Render yang sudah ada, atur
`DATABASE_SCHEMA=severli` dan `LEGACY_USERS_SCHEMA=po_tracking` sebelum deploy;
schema `po_tracking` tetap tersimpan. Untuk database baru, kosongkan variabel legacy
dan buat admin dengan `python manage.py createsuperuser`.
Mekanisme penyalinan akun antar-schema ini tidak memindahkan data operasional
antar-schema; data operasional pada schema lama tetap berada di sana. Migrasi
revisi alur memetakan transaksi dalam **schema aktif yang sama**, mempertahankan
identitas roll, lampiran, hasil, kiriman, dan hubungan PO historis. Jangan mengganti
schema untuk menerapkan revisi pada data aktif.

Migrasi revisi mencakup `0004_material_cmt_workflow`, pemetaan histori pada
`0005_migrate_material_history`, dan ledger permintaan invoice pada
`0006_invoice_write_requests`. Ledger mencegah roll baru tergandakan saat POST
simpan invoice yang sama diulang.

`0007_production_material` memisahkan hasil dan kiriman berdasarkan bahan/warna.
Total lama otomatis dihubungkan ke bahan hanya jika PO/warna tersebut mempunyai
satu bahan yang diketahui. Total dengan beberapa kemungkinan bahan tetap utuh
pada baris **Bahan belum ditentukan**; Purchasing memilih bahan melalui detail PO
sebelum mengisi atau mengirim pasangan warna tersebut. Tidak ada penyalinan total
ke setiap bahan. Pilihan tidak dapat menimpa hasil atau kiriman yang sudah dicatat
untuk pasangan tujuan.

Sebelum rilis, jalankan migrasi pada salinan database aktif dan bandingkan jumlah
invoice, roll, alokasi, PO, total yard, hasil pcs, kiriman pcs, dan lampiran.
PO lama tanpa CMT atau dengan beberapa CMT tetap tersedia sebagai data historis;
pemetaan CMT tidak ditebak. Roll lama Siap kirim perlu pencatatan kirim pertama
melalui transisi legacy.

## Pemeriksaan

```powershell
./.venv/Scripts/python.exe manage.py check
./.venv/Scripts/python.exe manage.py test tracking
./.venv/Scripts/python.exe manage.py makemigrations --check --dry-run
./.venv/Scripts/python.exe manage.py audit_workflow --json
```

Tes lokal tanpa `TEST_DATABASE_URL` menggunakan database tes SQLite tersendiri.
Tes transaksi bersamaan otomatis dilewati di SQLite karena penguncian baris harus
dibuktikan dengan PostgreSQL. Gunakan PostgreSQL tes terpisah melalui
`TEST_DATABASE_URL` untuk menjalankan dua pengajuan roll bersamaan dan dua kiriman
yang sisa gabungannya tidak cukup. Jangan gunakan database operasional sebagai
database tes. Lihat catatan implementasi untuk batas verifikasi yang telah dijalankan.

Verifikasi alur sebelum fitur ukuran, tanggal 5 Oktober 2026: 70 tes, 64 lulus dan 6 tes khusus
PostgreSQL dilewati. Database aktif lokal `severli.sqlite3` sudah dimigrasi hingga
`0007` setelah backup dan audit salinan. Pemeriksaan 18 halaman/ekspor pada
database lokal aktif lulus dengan koneksi read-only; field transaksi lama dan
totalnya cocok dengan backup. Pemisahan bahan/warna juga lulus smoke test database
memori. Penguncian PostgreSQL serta QA visual browser masih perlu diperiksa;
pembaruan bahan/warna belum dideploy ke produksi.

Untuk audit salinan database SQLite lokal yang ada pada workspace ini, gunakan
`./.venv/Scripts/python.exe scripts/audit_local_migrations.py`. Script membaca
database sumber dengan koneksi read-only, menjalankan migrasi hanya pada salinan
di `.verification/`, dan menuliskan laporan konservasi. Database dengan schema
aplikasi lain dicatat sebagai pengecualian tanpa dipaksakan masuk ke model ini.

Verifikasi fitur ukuran tanggal 8 Oktober 2026: 101 tes dijalankan, 93 lulus dan
8 tes PostgreSQL dilewati. Migrasi lokal 0008 telah diterapkan setelah backup;
semua baris lama tetap identik. Panduan dan batas verifikasi ada di
[ukuran per warna](docs/PRODUCTION_SIZES.md).

Verifikasi fitur pemakaian paten tanggal 12 Oktober 2026: 172 tes dijalankan,
164 lulus dan 8 tes khusus PostgreSQL dilewati. Pemeriksaan Django, konsistensi
migrasi, lint Python, sintaks JavaScript, serta smoke test form HTTP lulus.
Migrasi lokal sampai `0011` diterapkan setelah backup tanpa mengubah jumlah transaksi
dan akun. Batas verifikasi browser dan petunjuk migrasi server dijelaskan di
[Pemakaian Paten Bahan](docs/MATERIAL_USAGE.md).

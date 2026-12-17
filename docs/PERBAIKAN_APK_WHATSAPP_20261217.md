# APK Java: buka ulang, gambar terakhir, animasi, dan WhatsApp

Pembaruan 17 Desember 2026, APK 1.6.3 (versionCode 13). Pengaturan deteksi, ambang pelanggaran, dan aturan buzzer tidak diubah.

## Perilaku aplikasi

- Implementasi aplikasi tetap Java dan layout XML. Lima tujuan navigasi memakai Fragment yang memiliki view/lifecycle sendiri. Halaman detail insiden dan live memakai Activity terpisah; Intent hanya membawa UUID, bukan bitmap atau seluruh respons API.
- `SafeGuardViewModel` mempertahankan repository ketika Activity dibuat ulang. `SafeGuardRepository` memakai SQLite bawaan Android untuk menyimpan respons baca. SQLite dipilih sebagai implementasi lokal Java tanpa menambah compiler/SDK database cloud. Database server tetap Neon.
- Buka ulang aplikasi dapat menampilkan profil, daftar kamera, daftar/detail insiden, beranda, rekap, serta riwayat/status notifikasi yang sudah pernah dimuat. Pengambilan data baru berjalan di belakang tampilan itu. Halaman yang belum pernah dimuat masih memerlukan pengambilan pertama.
- Cache dipisahkan berdasarkan alamat API dan ID akun. Metadata memuat waktu respons diterima, memiliki batas 64 entri/512 KiB per entri, dan tidak berisi access token/refresh token. Logout atau sesi ditolak membersihkan cache akun. Repository lama dari Activity lain ikut kehilangan hak menulis setelah logout.
- Data tersimpan diberi label dan waktu. Gangguan jaringan mempertahankan data tersimpan dengan keterangan belum diperbarui. Respons 401 mengembalikan pengguna ke login; 403/404 tidak disamarkan sebagai keberhasilan/offline biasa.
- Aksi penanganan/admin memerlukan verifikasi sesi saat aplikasi berada di depan dan tetap dikonfirmasi backend. Tidak ada antrean perubahan offline yang seolah sudah berhasil.
- Tab terakhir, rentang/filter, dan posisi gulir disimpan. Respons yang isinya sama tidak membangun ulang halaman. Penerapan ulang cache dan respons baru tidak menggandakan baris/cursor pagination.

## Gambar terakhir dan gerak antarmuka

`LastFrameStore` menyimpan satu gambar bertanggal per kamera di direktori privat aplikasi, terpisah per akun/server; batas disk 16 MiB dan memori 8 MiB. Saat live dibuka ulang atau menyambung kembali, gambar ini ditampilkan dengan label **Gambar tersimpan · waktu · menunggu live**. Waktunya adalah waktu terakhir gambar ditampilkan di APK, bukan waktu tangkap sensor.

H.264 mengambil snapshot dari TextureView kira-kira setiap tiga detik dan ketika player ditutup; WebSocket menyimpan frame yang sudah ditampilkan. JPEG dikompresi/ditulis pada executor terpisah. Saat frame live benar-benar dirender, gambar tersimpan memudar selama 160 ms. Frame lama tidak dihitung sebagai FPS live dan tidak memicu perhitungan deteksi.

Halaman masuk memakai pergeseran kecil 8 dp dan fade 180 ms dengan perlambatan di akhir; tombol/navigasi mempertahankan umpan balik Material. Pengaturan sistem untuk mematikan animasi dihormati. Video tidak diberi animasi pada setiap frame. H.264 tetap jalur utama, WebSocket tetap cadangan.

## Pengiriman WhatsApp

Temuan sebelum perubahan: insiden `cam-2-20261217221108-2` memiliki percobaan pertama dimulai sekitar +7,41 detik dari waktu insiden dan diterima provider +12,54 detik. Penerima kedua baru dimulai +13,59 detik dan diterima provider +17,84 detik. Jadi penerima kedua memang menunggu pengiriman penerima pertama. `NotificationAttempt.started_at` lama mencakup sebagian persiapan database; selisihnya bukan murni waktu permintaan GoWA. Waktu diterima provider juga bukan bukti tiba di HP.

Perubahan:

1. Maksimal empat job berjalan bersamaan, masing-masing memakai SQLAlchemy Session dan lease sendiri. Untuk dua penerima, permintaan foto dapat dimulai bersama.
2. Pengambilan job, insiden, penerima, konfigurasi area, kamera, dan metadata foto digabung dalam satu query claim. Lock hanya pada job, memakai `SKIP LOCKED` agar worker tidak mengambil job yang sama.
3. HTTP client GoWA dipakai ulang, termasuk koneksi dari pemeriksaan status, dengan keep-alive 60 detik. Pemeriksaan pairing berjalan di thread tersendiri sehingga tidak menghalangi job baru.
4. Foto primer yang sudah committed langsung membangunkan job awal yang belum pernah dikirim. Tidak perlu menghabiskan sisa jeda tunggu foto dua detik.
5. Pembacaan foto privat oleh penerima paralel digabung ketika cache kosong, sehingga JPEG yang sama tidak diunduh berulang.
6. Pemeriksaan lease dan heartbeat dipisahkan dari setiap putaran polling kosong; dijalankan tiap lima detik pada worker produksi.
7. Caption memakai judul dan label tebal, waktu WIB sampai detik, area, kamera, jenis pelanggaran, jumlah maksimum yang teramati, tindakan, dan referensi insiden.

Tetap **satu pesan berfoto untuk setiap penerima**. Foto wajib bukti beranotasi dari pipeline SafeGuard. Outbox persisten, deduplikasi, batas umur pesan, pemeriksaan penerima aktif, serta aturan hasil kirim tidak pasti tetap berlaku. Pesan `accepted`/`unknown` tidak dikirim ulang secara buta. Pembaruan tidak mengulang semua pesan historis atau mengubah daftar penerima.

Contoh caption (data ilustrasi):

```text
*SafeGuard · Peringatan APD*

*Pelanggaran:* tanpa helm
*Area:* Area SafeGuard
*Kamera:* cam-3
*Waktu:* 17 Desember 2026, 23:00:00 WIB
*Terdeteksi:* hingga 1 orang melanggar

Mohon periksa lokasi dan lengkapi APD. Catat penanganan melalui aplikasi SafeGuard.

Insiden <UUID>
```

## Pemasangan dan batas verifikasi

API dan worker telah diperbarui pada `safeguard-unified-16` (16 vCPU). Pembaruan menunggu worker lama tidak memiliki job `sending`, mencadangkan kode lama, lalu mengganti API/worker. YOLO dan engine tidak direstart. Database/antrean dan konfigurasi privat dipertahankan. Alamat API tetap yang tertanam di APK.

Belum ada uji penerimaan WA baru di HP setelah pembaruan; angka percepatan end-to-end belum dinyatakan. Worker mencatat `wa send_begin` (umur insiden saat permintaan akan dikirim) dan `wa send_end` (`provider_s`, hasil provider) untuk pengukuran berikutnya. Log `evidence committed` mencatat waktu handler foto selesai. Catat waktu buzzer dan waktu pesan terlihat di HP pada pengujian pengguna untuk mengetahui keseluruhan selisih.

HP tidak terdeteksi lewat ADB saat pengerjaan. Tes JVM/Robolectric menguji SQLite, lifecycle Activity/Fragment, gambar tersimpan, dan navigasi tanpa emulator; hasil tersebut tidak menjadi pengukuran FPS atau tampilan fisik HP. TextureView dan transisi perlu dicoba pada HP pengguna setelah APK dipasang.

Hasil pemeriksaan akhir:

- Backend: **70 tes lulus**, termasuk dispatch dua penerima yang harus overlap, wake-up foto, deduplikasi, hasil ambigu, serta satu unduhan foto untuk pembacaan paralel.
- Android: **24 tes lulus, 1 smoke test opsional dilewati**, 0 kegagalan. Tes navigasi menahan seluruh respons API sambil membuka cache beranda/kamera/insiden, menutup/membuka ulang Activity, serta membuat ulang Activity. Tes live memastikan poster bertanggal tampil dan controller kembali dimulai sesudah Activity dibuat ulang.
- `assembleDebug` dan `lintDebug` lulus, 0 lint error. Masih ada peringatan lint, terutama teks Indonesia langsung dalam Java dan penggunaan resource; ini bukan kegagalan build.
- APK ditandatangani dan diverifikasi dengan `apksigner`, versionCode 13. Paket: `com.example.monitoringsafeguard`.
- Berkas pemasangan: `SafeGuard-1.6.3-20261217.apk`, 12.379.544 byte; SHA-256 `379f8ec28340a39940d0c4a830fc7f1974bd0cdf3120e3d99d587dba58a81809`.

Ringkasan mesin dapat dibaca pada [hasil validasi](measurements/20261217-app-notifications-validation.json). APK lama tetap tersedia; pemasangan versi baru dilakukan sebagai pembaruan aplikasi, sehingga data login sebelumnya dapat dipakai.

## Dasar materi kuliah dan referensi

Perubahan ini berkaitan langsung dengan Activity/lifecycle, Fragment, Intent/extra ID, layout, adapter/data UI, fungsi, dan pengambilan data yang ada pada materi dosen. Firebase RTDB, Maps, atau kamera HP tidak ditambahkan tanpa kebutuhan fitur/rubrik; alur ESP → STB → SBX tetap sama.

- [Android: penyimpanan state antarmuka](https://developer.android.com/topic/libraries/architecture/views/saving-states-views)
- [Android: lifecycle proses dan Activity](https://developer.android.com/guide/components/activities/process-lifecycle)
- [Android: Fragment](https://developer.android.com/guide/fragments)
- [Material motion untuk Android Views](https://github.com/material-components/material-components-android/blob/master/docs/theming/Motion.md)
- [HTTPX: pemakaian ulang koneksi Client](https://www.python-httpx.org/advanced/clients/)
- [WhatsApp: format pesan](https://faq.whatsapp.com/539178204879377/)
- [Robolectric: kompatibilitas pengujian JVM](https://robolectric.org/compatibility_table/)

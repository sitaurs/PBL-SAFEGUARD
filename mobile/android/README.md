# SafeGuard Android 1.7.1 — aplikasi API

Untuk melanjutkan pengembangan tampilan, mulai dari
[panduan serah terima UI/UX](HANDOFF_UI_UX.md). Jangan menjalankan deployment
hanya untuk membuka proyek Android. [Catatan penghentian layanan](../../docs/SBX_DIHENTIKAN.md)
merekam kondisi sebelumnya; SBX telah diaktifkan kembali oleh pemilik untuk
pengujian 1.7.1. Revisi Android ini tidak mengubah atau memulai ulang layanan SBX.

Aplikasi Java native yang seluruh data operasionalnya berasal dari backend.
Tidak menyediakan akun lokal, pemilih role, OTP lokal, atau data simulasi.
Akun dibuat admin; role dan area berasal dari server.

## Menjalankan

1. Buka proyek di Android Studio atau pasang APK SafeGuard.
2. Alamat backend tim sudah terisi. Masukkan nama akun dan kata sandi admin.
   Alamat tetap dapat diganti untuk instalasi lain.
3. Login berhasil hanya setelah backend mengonfirmasi sesi.
4. Dashboard, kamera, insiden, foto, laporan dan notifikasi dibaca melalui API.

Origin bawaan: `https://safeguard-api.43.156.234.114.sslip.io`.
Tanpa server yang tersedia, aplikasi menampilkan keadaan belum terhubung;
tidak menggantinya dengan data contoh. Password dan token gateway tidak ada di APK.

## Fitur

- Login, Bearer, refresh terserial, logout, dan sesi terenkripsi Android Keystore.
- URL backend dapat diganti dari layar masuk; tidak terikat ID sandbox tertentu.
- Dashboard dan status kamera membedakan koneksi, inferensi dan data basi.
- Live kamera mengutamakan H.264 melalui HTTPS, dengan WebSocket dari frame
  YOLO SBX sebagai jalur alternatif. Keduanya berhenti saat layar ditinggalkan;
  jalur WebSocket mengirim ACK setelah frame ditampilkan.
- Endpoint preview snapshot JPEG juga tersedia untuk klien yang membutuhkannya.
- Foto bukti terautentikasi dengan keterangan kualitas pencocokan frame.
- Daftar insiden: pagination/dedup, filter tanggal, area, kamera, jenis dan status.
- Penanganan dengan expected_version dan Idempotency-Key; konflik tidak ditimpa.
- PIC melanjutkan insiden miliknya; admin dapat memilih PIC aktif pada area.
- Catatan, riwayat, dugaan salah deteksi dan status pengiriman WhatsApp.
- Rekap berdasarkan kejadian unik dan rentang waktu.
- Admin mengelola pengguna, area, penugasan, registry kamera/gateway,
  penerima serta pengaturan WhatsApp sesuai kontrak.
- Respons rusak tidak ditampilkan sebagai angka nol/keadaan aman.

Keputusan pelanggaran sekarang berasal dari engine di SBX; STB menjadi gateway
dan penghubung kontrol alarm. Penanganan selesai tidak mengakhiri deteksi.
GOWA accepted berarti diterima provider, bukan delivered/read.
APK masih menggambar overlay dari metadata SBX. Penyatuan renderer bbox live
dan foto bukti, event push insiden, serta uji APK terbaru di perangkat belum tuntas.

## Struktur dan pengujian

ApiClient, SessionVault, ContractValidator dan ContractShapes berada di api/.
ApiActivity dan AdminUi memakai endpoint kontrak 0.1.0-draft. Definisi asli,
bridge STB, generator schema dan alat tes berada pada repositori PBL-SAFEGUARD.

    .venv/bin/python tools/test_backend_integration.py --android-project mobile/android

Mock hanya digunakan oleh alat tes di laptop; tidak menjadi mode/fallback aplikasi.
Build debug mengizinkan HTTP loopback untuk tes USB. Build release memakai HTTPS.
Tidak ada credential produksi atau Docker PAT dalam sumber.

## Revisi kamera 1.7.1

Tetap Java/XML, versionCode 15. Revisi ini mempertahankan tema oranye/putih
1.7.0 dan tidak mengubah keputusan deteksi atau pengiriman WhatsApp.

- Reconnect H.264 mendapat anggaran waktu baru setelah pemutaran berhasil.
  Sebelumnya, waktu percobaan awal tetap terpakai sehingga gangguan setelah
  menonton lama dapat langsung dianggap gagal. Callback dari player yang sudah
  dilepas juga diabaikan. Batas pemulihan akses delapan detik dan tunggu frame
  tiga detik setelah player disiapkan mencegah percobaan berulang tanpa akhir.
- Halaman Kamera menampilkan kartu bergambar terakhir yang pernah disimpan,
  lengkap dengan waktu gambar tersebut. Seluruh kartu dapat diketuk. Gambar
  tersimpan tetap dibedakan dari video live dan belum tersedia sebelum kamera
  tersebut pernah ditonton.
- Maksimal tiga kamera online dipersiapkan aksesnya dengan dua worker:
  penemuan alamat media, autentikasi, dan koneksi HTTPS. Persiapan tidak membuka
  video, WebSocket, player, atau encoder tersembunyi. Hanya kamera yang diketuk
  mulai streaming. OkHttp dan Media3 memakai pool koneksi yang sama.
- Saat halaman Kamera terlihat, hasil persiapan berlaku 30 detik; kegagalan
  menunggu 15 detik sebelum dicoba lagi. Permintaan yang masih berjalan
  dibatalkan ketika meninggalkan halaman atau aplikasi masuk background.
- Animasi masuk bergeser empat dp selama 140 ms; teks langsung terlihat penuh
  dan tombol langsung dapat ditekan. Pengaturan sistem untuk menonaktifkan
  animasi tetap dihormati. Gambar terakhir dilepas setelah frame live tampil.

`assembleDebug`, `testDebugUnitTest`, dan `lintDebug` berhasil: 39 tes lulus,
satu tes kontrak integrasi opsional dilewati, nol lint error, dan 96 lint warning.
Tes mencakup anggaran reconnect, penggunaan ulang koneksi persiapan oleh video,
pembatalan persiapan, cache navigasi, serta animasi tanpa menahan interaksi.
Tidak memakai emulator. HP tidak terhubung saat build; waktu munculnya frame
di perangkat fisik dan pada jaringan produksi belum diukur untuk revisi ini.
Persiapan mengurangi pekerjaan sebelum pemutaran, tetapi tidak menjamin frame
live tampil seketika karena jaringan, encoder, dan decoder tetap berpengaruh.

APK siap pasang: `SafeGuard-1.7.1.apk`. Ukuran, SHA-256, dan hasil pemeriksaan
tersimpan di [laporan validasi](../../docs/measurements/android-1.7.1-validation.json).


## Revisi UI 1.7.0

Basis sumber: `9119e82`. Warna oranye/putih, tipografi tebal, dan halaman tanpa
spinner atau fade-in saat navigasi. Cache terpisah per akun/server tetap dipakai
sambil mengambil pembaruan. Saat jaringan putus data tersimpan tetap diberi label.
Halaman yang ditinggalkan membatalkan GET miliknya, tanpa membatalkan mutasi atau
rotasi token. Halaman yang terlihat disegarkan tiap tiga detik setelah request
sebelumnya selesai; polling berhenti saat background. Pagination yang sudah
melewati halaman pertama tidak diganti otomatis agar posisi daftar tidak hilang.

Video H.264 tetap pilihan awal. Bila belum mendapat frame dalam sekitar tiga
detik, jalur alternatif dicoba. Waktu tampil pertama tetap dipengaruhi server,
encoder, kamera dan jaringan. Tidak ada perubahan keputusan pelanggaran di APK.

Build dan tes: `:app:assembleDebug :app:testDebugUnitTest :app:lintDebug`.
Di Windows, tes SQLite/Robolectric memerlukan direktori sementara yang cukup
pendek karena SQLite native dapat menolak path plus journal melebihi 260 karakter.
Pilih folder sementara pendek untuk JVM pengujian; jangan menghapus data aplikasi
untuk mengatasi masalah path pengujian ini.


Pemasangan uji tanpa menimpa APK bertanda tangan lain:
`:app:assembleReview` menghasilkan paket `com.example.monitoringsafeguard.review`
bernama **SafeGuard Uji**. Paket debug utama tetap memakai ID aplikasi lama.
Varian review tidak membawa akun/token dari APK lama dan perlu login sendiri.

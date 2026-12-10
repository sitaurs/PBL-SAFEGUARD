# Integrasi kontrak 0.1.0-draft

Kontrak tim sudah diterapkan pada aplikasi. Backend HTTPS tim sudah dapat
diakses dan origin-nya diisi otomatis pada versi 1.4. Salinan kontrak,
catatan pembahasan, bridge dan tes lengkap berada di
repositori PBL-SAFEGUARD, contracts/backend-v1/ dan bridge/.

ApiClient menggunakan endpoint sesuai OpenAPI. SessionVault menyimpan sesi dan
kunci aksi terenkripsi. Semua request jaringan dikerjakan di luar UI thread.
Respons wajib sesuai bentuk kontrak sebelum dipakai untuk tampilan/ACK.
HTTP401 memicu satu refresh terserial. Refresh yang hasilnya ambigu tidak
diulang dengan token lama. Konflik409 tidak mengulang perubahan otomatis.

Perubahan handling menunggu respons backend dan membawa expected_version serta
Idempotency-Key. PIC melanjutkan insiden miliknya; admin memilih PIC area untuk
penerimaan/pembukaan ulang. Penyelesaian penanganan tidak mengubah detection_status.

Preview memakai snapshot JPEG, ETag, pemeriksaan umur maksimum5detik, dan
berhenti saat halaman/background ditutup. Foto bukti terautentikasi dibaca
melalui content_path pada origin yang sama, tidak melalui URL publik.
Status GOWA accepted berarti diterima provider, bukan delivered/read.

Registry pengguna/area/penugasan/kamera/gateway serta penerima dan pengaturan WA
dibatasi admin. Backend wajib mengulang pemeriksaan role/area pada setiap request.
Role dan area dari sesi server menentukan pilihan yang ditampilkan. Tidak ada
login lokal atau data operasional contoh di aplikasi.

Belum ada endpoint mute, FCM, eksporCSV atau overlay tersinkron pada kontrak awal.
Jangan menambahkan endpoint karangan. Registry STB dan tiga kamera telah
dihubungkan melalui device token privat; kamera berada di Area SafeGuard.
Password login tidak ditanam pada APK. Penerima dan pengaturan GOWA diisi
sesuai penggunaan nyata, bukan dengan nomor contoh.

Sumber teknis:
https://github.com/square/okhttp
https://developer.android.com/privacy-and-security/keystore

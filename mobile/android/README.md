# SafeGuard Android 1.4 — aplikasi API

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
- Preview snapshot JPEG <=1 FPS saat layar kamera terlihat, berhenti saat background.
- Foto bukti terautentikasi dengan keterangan kualitas pencocokan frame.
- Daftar insiden: pagination/dedup, filter tanggal, area, kamera, jenis dan status.
- Penanganan dengan expected_version dan Idempotency-Key; konflik tidak ditimpa.
- PIC melanjutkan insiden miliknya; admin dapat memilih PIC aktif pada area.
- Catatan, riwayat, dugaan salah deteksi dan status pengiriman WhatsApp.
- Rekap berdasarkan kejadian unik dan rentang waktu.
- Admin mengelola pengguna, area, penugasan, registry kamera/gateway,
  penerima serta pengaturan WhatsApp sesuai kontrak.
- Respons rusak tidak ditampilkan sebagai angka nol/keadaan aman.

Keputusan deteksi berasal dari STB; penanganan selesai tidak mengakhiri deteksi.
GOWA accepted berarti diterima provider, bukan delivered/read.
Mute API, FCM, CSV dan overlay tersinkron belum disediakan kontrak awal.

## Struktur dan pengujian

ApiClient, SessionVault, ContractValidator dan ContractShapes berada di api/.
ApiActivity dan AdminUi memakai endpoint kontrak 0.1.0-draft. Definisi asli,
bridge STB, generator schema dan alat tes berada pada repositori PBL-SAFEGUARD.

    .venv/bin/python tools/test_backend_integration.py --android-project mobile/android

Mock hanya digunakan oleh alat tes di laptop; tidak menjadi mode/fallback aplikasi.
Build debug mengizinkan HTTP loopback untuk tes USB. Build release memakai HTTPS.
Tidak ada credential produksi atau Docker PAT dalam sumber.

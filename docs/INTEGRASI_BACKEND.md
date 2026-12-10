# Integrasi Android dan STB

- Kontrak tim: `contracts/backend-v1/` (snapshot draft yang dipakai klien).
- Android: `mobile/android/`, Java native, data operasional hanya dari API.
- Bridge STB: `bridge/`, keluar melalui HTTPS; tidak membuka port STB ke internet.
- Petunjuk instalasi, konfigurasi, antrean dan penyimpanan: `bridge/README.md`.

Backend tetap menerima kejadian yang telah diputuskan engine STB. Penanganan
PIC, foto, laporan, audit dan pekerjaan WhatsApp adalah tanggung jawab backend.
Sesi SGSM, token node kamera, device token gateway dan sesi Android berbeda.
Mock hanya berada pada alat pengujian; aplikasi tidak menyediakan akun lokal
atau pemilih role dan tidak mengganti data gagal dimuat dengan simulasi.

Mode API Android memiliki URL yang dapat diubah di layar masuk, login username,
Bearer, rotasi refresh terserial, token terenkripsi melalui Android Keystore,
dan idempotency key persisten untuk retry aksi yang hasilnya belum pasti.
Konflik versi menampilkan permintaan memeriksa ulang data, bukan menimpa otomatis.
Foto dan preview memakai request terautentikasi; tidak ada URL publik foto.

Pengujian lokal memverifikasi pengiriman bridge sampai konsumsi klien Java,
termasuk kecocokan SHA-256 JPEG dan pemisahan detection/handling. Pengujian tersebut
tidak membuktikan server produksi, GOWA nyata, atau tampilan di HP sudah diuji.

## Deployment tim, 10 Desember 2026

Origin backend `https://safeguard-api.43.156.234.114.sslip.io` sudah menjadi
alamat bawaan Android 1.4. Pengguna tetap login dengan akunnya sendiri; password,
sesi dan token gateway tidak ditanamkan pada APK atau Git.

Gateway **STB SafeGuard** dan kamera **cam-1, cam-2, cam-3** sudah didaftarkan
ke **Area SafeGuard**. Device token dipasang pada konfigurasi privat STB dan
layanan `safeguard-bridge` diaktifkan untuk berjalan otomatis setelah restart.
Heartbeat diterima server dan 78 event dalam antrean historis mendapat ACK.

Klien Java asli berhasil login, membaca profil, dashboard, area, kamera,
insiden dan daftar administrasi dari backend HTTPS, lalu logout.
Saat verifikasi, STB belum menerima koneksi kamera sehingga ketiganya berstatus
unknown. Preview/foto dari kamera aktif dan pengiriman WhatsApp nyata belum
diverifikasi. Nama/area dapat diubah melalui administrasi aplikasi; penerima
WhatsApp harus dikonfigurasi sesuai penggunaan sebenarnya.

# Integrasi Android dan STB

- Kontrak tim: `contracts/backend-v1/` (draft, server masih dikerjakan tim backend).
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

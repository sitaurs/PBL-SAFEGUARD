# SafeGuard 1.6.0 — hasil pembaruan 17 Desember 2026

Backend, YOLO, engine keputusan dan worker berjalan bersama pada
`safeguard-unified-16` (`sbx_001ma1zqcgm96bcwwn0b5kq5ee8`), 16 vCPU/32 GiB.
YOLO memakai 6 worker × 2 thread; encoder H.264 on-demand 2 thread per kamera.
Alamat login/data tetap https://safeguard-api.43.156.234.114.sslip.io.
Neon, penyimpanan bukti dan GoWA tetap memakai layanan/data sebelumnya.

## Hasil live yang benar-benar diukur

Cam-3 VGA 640×480, dua node fisik aktif di STB. Klien uji laptop menerima dan
mendecode frame; ini **bukan pengukuran FPS rendering HP**. FPS dihitung dari
frame unik pertama sampai terakhir, sehingga tidak mencampur waktu startup.

| Jalur | Lama sesi | Frame unik | FPS decode | Frame pertama | Jeda p95 |
|---|---:|---:|---:|---:|---:|
| WSS window 1, pembanding pola ACK satu frame | 35 dtk | 88 | 2,65 | 2,30 dtk | 615 ms |
| WSS window 4 | 65 dtk | 612 | 9,76 | 2,44 dtk | 228 ms |
| WSS window 4, pengulangan | 35 dtk | 295 | 8,95 | 2,23 dtk | 291 ms |
| H.264 HTTPS, MPEG-TS kontinu | 70,17 dtk | 713 | 11,02 | 5,57 dtk | 290 ms |

Sumber cam-3 sekitar 11 FPS. H.264 mengirim 6,67 MB untuk sesi di atas; WSS
window 4 mengirim 13,01 MB. Setelah membuang waktu startup dari penyebut,
perkiraan transfer masing-masing 0,83 dan 1,66 Mb/s. Ukuran dan adegan dapat
berubah. WSS mempunyai 5 jeda >500 ms dalam 65 detik; H.264 mempunyai 7 dalam
70 detik. Ini sesi berurutan di jaringan nyata, bukan tiga kamera atau kondisi
radio yang dikontrol di laboratorium.

**Pilihan awal APK: Live cepat (WSS window 4).** Jalur ini memulai gambar lebih
cepat dan memberikan jeda antarframe lebih konsisten pada sesi utama. Pilihan
**Video H.264** tersedia di halaman kamera: frame rate lebih dekat sumber dan
bandwidth lebih rendah, dengan waktu mulai lebih lama. Tidak ada klaim bahwa
penambahan CPU saja menyelesaikan penantian ACK atau RTT jaringan.

Median umur WSS dari received_at_ms SBX sampai decode adalah 432 ms, p95 736 ms
pada sesi utama. H.264 median 661 ms/p95 2.170 ms dihitung dari **timestamp encoder**,
bukan titik waktu yang sama. Jangan menyajikannya sebagai perbandingan latensi
sensor-ke-HP yang setara. Belum ada jam capture sensor yang tersinkronisasi untuk
mengukur end-to-end tersebut.

Uji pertama decoder FFmpeg yang mengambil HTTPS sendiri gagal tersambung tanpa
request sampai backend. Stream kemudian diverifikasi HTTP 200, codec H.264
640×480, lalu diuji dengan klien TLS urllib + decoder PyAV. Pada uji awal itu,
cek izin berkala menghentikan konsumsi antrean video sehingga koneksi berakhir
setelah ~13 detik; pengecekan dipindah ke task terpisah dan uji 70 detik berhasil.

Angka mentah tanpa kredensial: [measurements/20261217-mobile-media.json](measurements/20261217-mobile-media.json).
Reproduksi (aiohttp, Pillow, PyAV diperlukan; password diminta interaktif):

```bash
.venv/bin/python tools/bench_mobile_media.py --camera cam-3 --seconds 65
```

## APK dan waktu tunggu

- Daftar monitoring meminta kamera enabled pada gateway aktif: tiga registry
  cam-1/2/3 saat ini; tiga registry lama tetap tersimpan untuk histori/admin.
  Cam-1 offline tetap ditampilkan sebagai offline, tidak disembunyikan.
- Data halaman yang sudah pernah dimuat muncul segera, disertai waktu pembaruan,
  lalu disegarkan di belakang. Navigasi ulang tidak mengosongkan layar dahulu.
- Halaman kamera membuka live bersamaan dengan pengambilan status kamera.
  Media menuju SBX langsung setelah discovery terautentikasi dari API tetap.
- Foto bukti mempunyai cache privat di RAM/disk per akun+origin+ID/hash. Foto
  di luar layar tidak mengantre sebelum foto yang sedang dibuka. Logout juga
  mencegah download yang masih berjalan menulis ulang cache yang baru dihapus.
- Koneksi storage HTTPS dipakai ulang, evidence dicache di backend setelah
  pengecekan akses, dan query validasi sesi/evidence digabung untuk mengurangi RTT.
- UI memakai hijau tua, aksen hijau muda, latar terang, kartu ringkasan 2×2,
  thumbnail insiden dan foto di bagian atas detail. HTML pengguna hanya referensi.
  Kedua player berhenti saat layar ditutup dan reconnect memakai sesi yang valid.

Sampel HTTP tunggal sesudah migrasi: daftar kamera 1.434 ms, daftar insiden
1.974 ms, detail insiden 1.602 ms, foto pertama 2.583 ms, foto backend hangat
1.629 ms. Sampel sebelum: 1.543/2.177/1.783/3.671 ms. Ini belum distribusi
p50/p95 dan request pertama tetap membutuhkan jaringan/Neon; cache APK yang
menghilangkan tunggu ulang belum diukur pada HP. Jangan mengklaim semua request
awal sekarang instan.

## Validasi dan status akhir

- 59 tes backend utama lulus; 6 tes tambahan lulus untuk filter kamera, scope
  media, bounded ACK window, encoder TS aktual dan pengecekan izin tanpa
  menghentikan pengiriman video, serta cleanup saat koneksi ASGI dibatalkan.
- Build Android dan tes unit lulus: 14 tes lulus; 1 smoke test integrasi device
  tidak dijalankan otomatis karena tidak ada perangkat/konfigurasi uji tersebut.
- APK debug 1.6.0/versionCode 10 memakai application ID dan kunci debug yang sama,
  dan tanda tangannya diverifikasi. File dibagikan untuk instalasi manual.
- HP tidak terhubung lewat ADB. Tidak memakai emulator. Penampilan visual dan
  FPS rendering H.264/WSS di HP tetap perlu dicocokkan setelah pemasangan.
- STB 192.168.2.101 terhubung ke engine SBX; cloud_connected=true, alarms=true,
  settings version 23. Cam-2 sekitar 15 FPS, cam-3 sekitar 11 FPS, keduanya normal.
  Ini koneksi kontrol siap, bukan pengujian ulang buzzer/WhatsApp pelanggaran.
- Worker VPS lama dihentikan dengan restart policy no. Worker aktif berada di
  SBX; GoWA dan storage VPS tetap hidup. Tidak mengirim peringatan sintetis.
- SBX 8 vCPU lama stopped dan semua portnya dicabut. Data/state lama tetap ada
  untuk rollback. Transfer sementara berisi runtime/kredensial sudah ditutup dan
  arsip besar VPS/laptop dihapus; backup state kecil disimpan privat.

Lihat [MEDIA_API.md](MEDIA_API.md) untuk kontrak discovery, WSS, H.264, batas
antrean dan kebijakan cache. Riset sebelum eksekusi disimpan sebagai riwayat di
[RISET_APK_LIVE_20261217.md](RISET_APK_LIVE_20261217.md).

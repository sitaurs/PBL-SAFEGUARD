# Penerapan keputusan live — SafeGuard 1.6.2

APK membuka H.264 otomatis. API discovery mengembalikan preferred=h264 ketika
video_enabled=true, atau websocket jika video dimatikan. Pergantian transport
menghentikan controller sebelumnya sehingga hanya satu stream berjalan per layar.

Cadangan WebSocket dipilih jika H.264 tidak tersedia, dua kegagalan berturut-turut
terjadi, satu percobaan tidak menghasilkan frame awal selama 8 detik, atau tidak
ada frame baru selama 5 detik setelah sebelumnya berhasil tampil. Frame berhasil
mereset hitungan kegagalan; percobaan ulang hanya mereset waktu startup. Pilihan
cadangan diingat per kamera selama Activity hidup. Pengguna bisa mencoba H.264 lagi.

Ini pengaman kegagalan, bukan target waktu buka. Parameter encoder/resolusi tetap
seperti pengujian 1.6.1: sekitar 11 FPS dan startup klien uji 2,33–2,54 detik.
Lihat [H264_STARTUP_20261217.md](H264_STARTUP_20261217.md).

Validasi sekitar 21.56–21.58 WIB pada 17 Desember 2026:

- 6 tes backend media lulus; build dan 17 tes Android lulus, 1 smoke test dilewati.
  Tes baru mencakup startup macet, pemulihan lalu stall, dan kegagalan decoder
  berurutan yang tetap dihitung melewati percobaan ulang.
- APK 1.6.2/versionCode 12, application ID dan kunci debug sama, tanda tangan valid.
- API produksi mengembalikan preferred=h264, video_available=true. Registry aktif:
  cam-1 offline; cam-2 dan cam-3 online. Registry arsip tidak tampil di monitoring.
- STB: cam-2 sekitar 15 FPS, cam-3 sekitar 11 FPS, cloud_connected=true, alarms=true,
  settings version 23. Backend/YOLO/engine/worker tetap di safeguard-unified-16.
- Worker WhatsApp mempunyai heartbeat segar (~2 detik), tidak ada job queued atau
  sending. Riwayat: accepted 89, skipped 30, failed 14; job terakhir 13 Desember.
  Tidak mengulang kiriman lama atau membuat pesan uji. Accepted bukan bukti pesan
  sudah tampil di HP.
- HP tidak terdeteksi lewat ADB; tidak memakai emulator. Rendering/failover HP dan
  waktu pelanggaran baru sampai pesan terlihat di HP masih memerlukan uji nyata.

APK: ~/Downloads/SafeGuard-1.6.2-20261217.apk (sekitar 11 MB).
SHA-256: 727f016f8a405266dddb24d0a4eafbcf785053cf822ab5db5223c3baaaf1a2c6.

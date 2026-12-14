# Uji node langsung ke SBX — 13 Desember 2026

Pembaruan setelah penelusuran: buffer kirim TCP sudah dibangun ulang dan diuji
melalui OTA. Jalur langsung naik dari 0,84 FPS menjadi 4,54 FPS (32 KB) dan
9,29 FPS (64 KB). Lihat [uji buffer TCP](UJI_TCP_BUFFER.md). Angka dan kesimpulan
berikut merekam firmware awal dengan buffer bawaan, bukan performa varian baru.

Cam-3 (ESP32-S3, sensor OV5640) diperbarui melalui ArduinoOTA dari 2.1.8 ke
2.1.9. Firmware menambahkan perintah `stream_test` yang mengganti URL/token hanya
di RAM selama 30–600 detik; expiry atau reboot mengembalikan provisioning STB.
Kekuatan drive XCLK tetap 0 dengan frekuensi 20 MHz.

Uji memakai router yang sama, VGA 640×480, kualitas JPEG 8, target 15 FPS dan model
`pbl`. Ukuran JPEG rata-rata pada pasangan uji final sama: 28,7 KB. Pengukur
berjalan pada loopback di SBX sehingga unduhan/ACK laptop tidak menjadi pembatas.
Keputusan insiden dan alarm dijeda selama perbandingan transport, lalu dipulihkan.

| Pengukuran | Lewat STB | Node langsung WSS ke SBX |
| --- | ---: | ---: |
| Durasi | 45,13 detik | 180,43 detik |
| Frame selesai dianalisis per detik, dari counter | 9,93 | 0,84 |
| FPS penerimaan dari counter | 10,02 | 0,84 |
| Jeda frame pada viewer internal, median | 0,091 detik | 1,182 detik |
| Jeda frame p95 | 0,183 detik | 1,325 detik |
| Jeda frame terlama | 0,642 detik | 1,517 detik |
| Latensi proses di server, median window | 127 ms | 126 ms |
| Reconnect selama pengukuran | 0 | 0 |
| Error inferensi | 0 | 0 |

Latensi proses server dimulai setelah frame tiba di SBX. Angka ini tidak mencakup
capture/upload node. FPS counter memakai rentang antara snapshot pertama dan
terakhir; jumlah frame viewer dapat sedikit berbeda karena frame awal tersimpan.

Pada jalur langsung, telemetri node menunjukkan capture 2 ms, pengiriman satu JPEG
1.145 ms (maksimum interval 1.174 ms), RSSI −31 dBm, error kamera 0, heap sekitar
155 KB. Ini menunjukkan pembatas pada jalur pengiriman ESP secara langsung,
sementara waktu inferensi relatif sama. Pengukuran belum mengisolasi kontribusi
TLS, TCP dan implementasi penulisan WebSocket secara terpisah.

Kesimpulan untuk board/firmware/jaringan saat uji: jalur melalui STB sekitar
11,8 kali lebih cepat. Ini bukan klaim bahwa semua implementasi ESP → cloud
akan selalu lebih lambat. Belum dilakukan optimasi firmware transport TLS.

Setelah timer mengembalikan cam-3 ke STB, pembanding tambahan 45,12 detik
menghasilkan 7,69 FPS selesai dianalisis, tanpa reconnect atau error inferensi.
Ukuran JPEG pada fase ini berubah menjadi 21,35 KB, sehingga fase ini merupakan
pemeriksaan pemulihan, bukan pasangan perbandingan ukuran JPEG yang identik.
Saat pemeriksaan penutup, engine cloud kembali `normal`, sekitar 11,3 FPS,
usia frame 0,2 detik, `alarms=true`, setelan versi 23 dan model `pbl`.
Penanda jeda benchmark sudah dihapus; cam-3 kembali melalui gateway STB.

## Perbaikan metode uji

Percobaan awal tidak dipakai sebagai angka pembanding karena relay menyimpan
koneksi inferensi walau node berpindah. Relay dan node menggantikan sesi dengan
ID kamera sama. Saat menerima perintah timed test, relay kini menutup dan
menghapus upstream kamera tersebut; upstream dibuat lagi ketika node kembali.
Uji final memastikan `gateway=false`, tanpa reconnect, dan tanpa upstream STB.

Token tujuan hanya diteruskan ke node, disamarkan pada respons/log relay.
Uji gateway lokal mencakup validasi durasi/HTTPS dan tidak membocorkan token;
seluruh skenario self-test gateway lulus. Firmware berhasil dibangun, diunggah
melalui OTA, dan dikonfirmasi oleh welcome gateway sebelum uji dimulai.

Data mentah tersimpan di `results/transport-bench-20261213/` (diabaikan Git).
`tools/bench_transport.py` mencatat snapshot server dan waktu antarframe tanpa
mengubah setelan kamera. Pada mode langsung ini kontrol alarm tetap dirancang
melalui STB; uji hanya membandingkan pengiriman gambar.

## Penelusuran penyebab

Pemeriksaan lanjutan membaca SDK yang benar-benar dipakai untuk membangun firmware,
library WebSocket/TLS, telemetri node, dan statistik socket Linux pada STB.

- SDK `qio_opi/include/sdkconfig.h`: `CONFIG_LWIP_TCP_SND_BUF_DEFAULT=5744`,
  `CONFIG_LWIP_TCP_WND_DEFAULT=5760`, `CONFIG_LWIP_TCP_MSS=1436`.
  Hardware AES juga aktif (`CONFIG_MBEDTLS_HARDWARE_AES=1`).
- `NetworkClientSecure::write` memanggil `send_ssl_data`. Versi Arduino yang
  terpasang membagi penulisan menjadi potongan maksimal 4.096 byte dan menunggu
  sampai semua data diserahkan atau terjadi kegagalan. `sendFrame()` firmware
  memanggil `ws.sendBIN()` secara sinkron, sehingga proses capture/kirim berikutnya
  menunggu penulisan tersebut selesai.
- Pada jalur lokal, `BoundedWebSocketsClient` memakai send TCP nonblocking dengan
  deadline; pada SSL ia meneruskan ke implementasi TLS library. Deadline adalah
  perlindungan saat macet, bukan bukti bahwa setiap penulisan lokal asinkron.
- `TCP_NODELAY` sudah diaktifkan oleh library WebSockets dan TLS. Mengaktifkan
  opsi itu lagi saja tidak mengatasi masalah ini.
- Socket WSS relay STB → endpoint SBX: RTT 213,608 ms, minimum 212,289 ms,
  MSS 1.388 byte, congestion window 276 segmen dan sekitar 43.819 byte antrean
  kirim pada saat snapshot. Linux memiliki ruang in-flight jauh di atas buffer
  kirim ESP. RTT ini diukur dari STB, bukan langsung dari socket ESP.

Perkiraan diagnostik dengan buffer ESP dan RTT cloud yang terukur:

```
5.744 byte / 0,213608 detik ≈ 26,26 KiB/detik
28,7 KiB JPEG / 26,26 KiB/detik ≈ 1,093 detik/JPEG
```

Hasil penulisan ESP yang benar-benar terukur adalah 1,145 detik/JPEG atau sekitar
25,07 KiB/detik. Kecocokan ini merupakan bukti kuat bahwa ruang kirim TCP yang
kecil pada link ber-RTT tinggi menjadi pembatas utama. Perhitungan ini bukan
pengukuran langsung congestion window ESP atau pemisahan waktu CPU enkripsi.
Angka overhead TLS, penjadwalan dan retransmisi tidak diisolasi.

Melalui STB, ESP hanya menunggu ACK TCP lokal. STB mengakui data yang diterima di
socket lokal dan meneruskan melalui koneksi TCP/TLS kedua dengan buffer Linux.
Mengakui TCP lokal bukan berarti YOLO selesai; jalur keputusan tetap menggunakan
hasil inferensi SBX. Relay menerima frame dan mengirim ke cloud melalui task
terpisah dengan satu slot frame terbaru. JPEG OV5640 tidak diperkecil atau
dikompres ulang oleh relay pada perbandingan ini.

Untuk membuktikan besarnya kontribusi buffer secara kausal, perlu uji firmware
yang sama dengan ukuran buffer kirim lebih besar (misalnya 32/64 KiB) atau endpoint
TLS dengan RTT lebih rendah. SDK Arduino saat ini memakai lwIP precompiled;
mengganti `-D` aplikasi saja tidak cukup. Header socket yang terpasang menandai
`SO_SNDBUF` sebagai tidak diimplementasikan, sehingga tidak mengasumsikan
`setsockopt(SO_SNDBUF)` dapat mengubah buffer pada build ini. Belum ada perubahan
buffer/firmware tambahan yang dipasang pada penelusuran ini.

Referensi:

- [RFC 6349: hubungan buffer, window, RTT dan throughput](https://www.rfc-editor.org/rfc/rfc6349.html)
- [Espressif: pengaturan buffer untuk performa Wi-Fi ESP32-S3](https://docs.espressif.com/projects/esp-idf/en/stable/esp32s3/api-guides/wifi-driver/wifi-performance-and-power-save.html)
- [Espressif Arduino: implementasi pengiriman TLS](https://github.com/espressif/arduino-esp32/blob/master/libraries/NetworkClientSecure/src/ssl_client.cpp)

Temuan source di atas berasal dari file SDK lokal yang digunakan saat build;
tautan upstream dapat berubah setelah tanggal pemeriksaan.

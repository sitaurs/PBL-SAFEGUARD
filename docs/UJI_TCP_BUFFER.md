# Uji pembesaran TCP sender buffer pada ESP32-S3

Tanggal: 13 Desember 2026. Node: cam-3, OV5640, firmware dasar 2.1.9.
Tujuan: menguji penyebab lambatnya node WSS langsung ke SBX dengan memperbesar
buffer kirim TCP, tanpa mengubah ukuran JPEG atau melepas validasi TLS.

## Implementasi

SDK Arduino 3.3.12 menggunakan ESP-IDF v5.5.5, commit
`b774170ff46c393eeb5e495ea37936038d3f4f4f`, dan esp-lwIP commit
`fd432e4ee2cfb7f7f1c7eb7227e0173412e7b84e`.

`tools/build_tcp_lwip.py` membangun ulang seluruh 93 anggota `liblwip.a`
melawan header/toolchain yang sama dengan SDK terpasang. File ABI utama
dibandingkan dengan SDK sebelum kompilasi. Library pengganti memiliki 692 simbol
publik yang sama dengan library bawaan. SDK global tidak ditimpa.

Parameter yang diganti hanya `CONFIG_LWIP_TCP_SND_BUF_DEFAULT` beserta konstanta
sender yang diturunkan oleh lwIP. Buffer penerimaan tetap 5.760 byte, MSS tetap
1.436, dan konfigurasi TLS/Wi-Fi tetap sama. Varian:

- `esp32s3cam-tcp32`: 32.768 byte, versi `2.1.10-tcp32`.
- `esp32s3cam-tcp64`: 65.535 byte (64 KiB dikurangi 1 byte), versi `2.1.10-tcp64`.

`firmware/tcp_buffer_build.py` mendahulukan archive hasil rebuild pada link path.
Peta link kedua firmware menunjukkan library `.tcp-lwip/<ukuran>/liblwip.a`.
`tcp_buffer_probe.cpp` membuat PCB sementara pada thread TCP/IP, membaca nilai
`tcp_sndbuf()` aktual, lalu melepas PCB. Nilai ini dilaporkan di hello, heartbeat,
dan stats; pembacaan runtime board sudah menunjukkan 32.768 dan 65.535 byte.
Mengganti macro aplikasi saja tidak digunakan sebagai bukti perubahan buffer.

## Cara membangun ulang

Siapkan source IDF yang cocok (sparse checkout meminimalkan ukuran unduhan):

```bash
git clone --filter=blob:none --depth 1 --branch v5.5.5 --sparse \
  https://github.com/espressif/esp-idf.git /tmp/safeguard-idf
git -C /tmp/safeguard-idf sparse-checkout set components/lwip
git -C /tmp/safeguard-idf submodule update --init --depth 1 components/lwip/lwip

python3 tools/build_tcp_lwip.py --idf /tmp/safeguard-idf \
  --output firmware/.tcp-lwip/32768 --bytes 32768
python3 tools/build_tcp_lwip.py --idf /tmp/safeguard-idf \
  --output firmware/.tcp-lwip/65535 --bytes 65535

pio run -d firmware -e esp32s3cam-tcp32 -j 2
pio run -d firmware -e esp32s3cam-tcp64 -j 2
```

Kedua firmware berhasil dibangun dan diunggah lewat ArduinoOTA ke cam-3. Source
Wi-Fi tersimpan, token node, XCLK 20 MHz drive 0, setelan sensor dan provisioning
STB dipertahankan. Sesudah OTA, node mengonfirmasi image melalui gateway sebelum
uji langsung dimulai.

## Metode

VGA 640×480, JPEG quality 8, target 15 FPS, profil YOLO `pbl`, router dan board sama.
Pengukur `tools/bench_transport.py` berjalan dari loopback SBX. Setiap buffer baru
mendapat pembanding lewat STB lalu pengukuran langsung selama 180 detik.
Perpindahan transport memakai timer RAM 240 detik dan kembali otomatis ke STB.
Relay menutup upstream lama selama uji untuk mencegah sesi ID kamera ganda.

Engine keputusan dijeda melalui penanda dengan masa berlaku selama pengukuran
transport, lalu dipulihkan sesudah node kembali. Uji tidak membuat insiden/WA
sintetis. Pengukuran FPS memakai delta counter frame selesai dianalisis.

## Hasil yang sudah terekam

| TCP sender buffer | Durasi langsung | FPS selesai dianalisis | Reconnect selama ukur | Error inferensi |
| --- | ---: | ---: | ---: | ---: |
| 5.744 byte, bawaan | 180,43 detik | 0,84 | 0 | 0 |
| 32.768 byte | 180,41 detik | 4,54 | 0 | 0 |
| 65.535 byte | 180,38 detik | 9,29 | 0 | 0 |

Pembanding 32 KB melalui STB selama 30 detik mencapai 10,97 FPS. Pada uji langsung
32 KB, ukuran JPEG rata-rata 28,8 KiB (bawaan 28,7 KiB), median jeda frame
0,216 detik, p95 0,298 detik dan jeda maksimum 0,978 detik. Latensi proses server
median 127 ms. Telemetri node di awal/akhir menunjukkan send 200/198 ms,
capture 2 ms, RSSI −31 dBm, heap 156.152 byte. Error kirim kumulatif tetap 1
sejak awal hingga akhir uji (tidak ada tambahan); error kamera 0.

Pada uji langsung 64 KB, ukuran JPEG rata-rata 28,41 KiB, median jeda frame
0,104 detik, p95 0,186 detik dan jeda maksimum 0,712 detik. Latensi proses server
median 120 ms. Telemetri awal/akhir: send 95/93 ms, capture 2 ms, RSSI −31 dBm,
heap 155.032/156.176 byte, error kamera/kirim 0/0. Terdapat sembilan hasil yang
selesai tidak sesuai urutan (late), tanpa frame buruk atau error inferensi.

Pembesaran ke 32 KB menghasilkan kenaikan sekitar 5,4 kali dan 64 KB sekitar
11,1 kali dibanding buffer bawaan, dengan waktu inferensi yang relatif tetap.
Ini memperkuat penyebab buffer kirim kecil pada jalur WAN yang ber-RTT besar.
JPEG ketiga uji langsung relatif sebanding (28,7 / 28,8 / 28,41 KiB).

Pembanding 64 KB lewat STB mencapai 15 FPS selama 30 detik, tetapi ukuran JPEG
saat itu 21,1 KiB. Karena payload berbeda, angka ini tidak digunakan untuk
mengklaim selisih transport pada ukuran gambar yang persis sama. Analisis utama
membandingkan tiga pengukuran langsung di atas. Setelan nominal seluruh uji
tetap VGA, quality 8, target 15 FPS; isi/eksposur scene tidak dikunci manual.

Firmware 64 KB dipertahankan pada cam-3. Tujuan produksi tetap STB; mode uji
langsung berakhir menurut timer, dengan engine/alarm kembali diaktifkan setelah
pemulihan. Uji ini satu kamera selama tiga menit per varian, belum pengujian
tiga node bersamaan atau ketahanan berjam-jam.

Pemeriksaan penutup: cam-3 melaporkan `2.1.10-tcp64`, buffer runtime 65.535 byte,
FPS lewat STB sekitar 11, heap 192.804 byte, error kamera/kirim 0. Engine SBX
tersambung, mode normal, usia frame 0,1 detik, alarm aktif, konfigurasi versi 23.
Penanda jeda benchmark sudah tidak ada. Perintah STOP ketika tidak ada insiden
aktif kembali mendapat ACK node `ok: true` setelah OTA; ini bukan uji insiden/WA.

Manifest build, hash binary, snapshot runtime, telemetri awal/akhir dan data
mentah ada di `results/transport-bench-20261213/` (diabaikan Git). Archive SDK
hasil rebuild ada di `firmware/.tcp-lwip/` (diabaikan Git).

# Uji template CameraWebServer — cam-2, 5 Desember 2026

Sumber: contoh CameraWebServer yang terpasang bersama Arduino ESP32 3.3.12,
platform espressif32 8.0.0, board Freenove ESP32-S3 WROOM N16R8.
Board yang diverifikasi: D8:85:AC:D6:FF:DC (ESP32-S3 rev 0.2).

Perubahan dari contoh resmi hanya: memilih pin ESP32S3_EYE; membaca jaringan
Server dari Preferences namespace stream secara read-only agar tidak menanam
password ke kode; menginisialisasi struktur config dengan nol; menambah pesan
identitas board. Tidak ada WebSocket, YOLO, OLED, relay, discovery gateway,
rate controller, atau kode aplikasi PBL di firmware pengujian ini.

Setelan awal contoh dipertahankan: XCLK 20 MHz, JPEG, dua buffer PSRAM,
CAMERA_GRAB_LATEST, QVGA (320×240), quality 10, Wi-Fi sleep dinonaktifkan.
Sesudah uji awal, endpoint /control bawaan digunakan untuk CIF (400×296),
lalu VGA (640×480), quality 12, tanpa reflashing atau mengubah NVS aplikasi PBL.
Nilai framesize 8 di SDK ini adalah CIF; VGA adalah 10. Uji menengah yang
semula berlabel VGA telah ditandai ulang sebagai CIF setelah ukuran JPEG
diperiksa. Uji VGA final memverifikasi lebar 640 pada JPEG pertama dan gagal
jika ukuran tidak sesuai.

Pengukur tools/template_fps_test.py menghitung JPEG lengkap yang benar-benar
diterima, mencatat FPS tiap sekitar 10 detik, ukuran gambar, jeda terlama,
dan pemeriksaan penanda JPEG. Pemeriksaan penanda bukan decoding gambar penuh.
Satu penerima stream diuji pada satu waktu. Laptop terhubung Wi-Fi Server;
STB terhubung Ethernet ke router yang sama. IP saat uji: cam-2 .102, STB .100.

Build/upload:

    pio run -d diagnostics/camera-webserver-template -e template -t upload --upload-port /dev/ttyACM0

Log pengukuran: ../../results/fps-template-20261205/.
Backup penuh sebelum diagnosis ada di ../../backup/flash/ (mengandung konfigurasi
pribadi; jangan dipublikasikan). Build aplikasi PBL sebelum template juga disalin
ke ../../backup/fps-fix-20261204/firmware-2.1.7-before-template.bin.

Template memakai SDK/driver kamera yang sama dengan aplikasi PBL. Hasil rendah
pada template menunjukkan kode PBL tidak diperlukan untuk memunculkan gejala;
hasil ini sendiri tidak membuktikan kerusakan fisik board/sensor dan tidak
menyingkirkan driver, Wi-Fi, kabel, atau catu USB.

## Hasil akhir

| Uji | Penerima | Rata-rata FPS | Rentang interval ~10 s | Jeda terlama |
|---|---|---:|---:|---:|
| cif-q12-laptop | Laptop Wi-Fi | 5.455 | 0.747–7.667 | 7.608 s |
| cif-q12-stb | STB Ethernet | 7.126 | 3.100–9.088 | 2.969 s |
| qvga-q10-laptop | Laptop Wi-Fi | 6.093 | 1.397–10.494 | 9.728 s |
| vga-q12-stb | STB Ethernet | 4.966 | 3.530–6.015 | 1.240 s |

Masing-masing uji berlangsung sekitar 180 detik. Tidak ditemukan penanda JPEG rusak.
JPEG VGA terakhir berhasil ditampilkan dan ukurannya 640×480. Firmware pada board
ditinggalkan dalam mode template CameraWebServer; SGSM tidak menerima stream PBL.
Alamat saat pengujian: http://192.168.2.102/ (dapat berubah karena DHCP).

## Direct SoftAP trial — template_ap

User requested cam-2 to broadcast Wi-Fi instead of joining router Server.
The separate PlatformIO environment `template_ap` selects AP-only mode:
SSID `CAM2-TEST`, WPA2 passphrase `cam2-test-2026`, channel 11, IP
192.168.4.1/24, maximum two associated clients. This is an isolated camera
network; no Internet routing or bridge to Server is configured. The existing
`stream` provisioning namespace is not read or changed by the AP branch.

Camera is VGA 640×480, quality 10, 20 MHz XCLK, two PSRAM buffers, matching
the immediately preceding router-based trials. The original `template` build
continues to start with official-example QVGA defaults and use saved Server
credentials. All HTTP handler/UI source stays the original example copy.
The board supplies its own CORE_DEBUG_LEVEL flag; compiler redefinition warnings mean stock MJPG serial messages must not be assumed available.

Build/upload:

    pio run -d diagnostics/camera-webserver-template -e template_ap -t upload --upload-port /dev/serial/by-id/usb-1a86_USB_Single_Serial_5D30006850-if00

Connect a client to CAM2-TEST, then visit http://192.168.4.1/ and select
Start Stream. Direct MJPEG endpoint is http://192.168.4.1:81/stream .


## Integrated serial diagnosis — diag_ap (6 December 2026)

Separate diagnostic build: template_ap and template retain their existing behavior.
`diag_ap` adds one-second serial JSON counters for capture wait, HTTP chunk send
latency, active blocking stage, RSSI as seen by the AP, radio settings, uptime,
heap, and failures. Counters are cumulative and protected by a critical section.
Capture timing is framebuffer acquisition time, not sensor exposure time; send
completion is socket progress, not proof the receiving application decoded it.

Serial commands: `diag status`, `diag local on/off`, `diag cameraoff/cameraon`,
`diag reset`, `diag tx 52`, `diag tx 34`, `diag bw20`, `diag phy bg/bgn`,
`diag channel 1/6/11`. Stop the stream before changing profiles or camera state.
Radio profile changes restart the AP to avoid live channel/bandwidth-change
rejections; serial remains usable. Camera-off detaches S3 XCLK explicitly.
No pin bridges, sensor register tweaks, or changed camera clocks are used.

`tools/camera_matrix_trial.py` runs with the PlatformIO Python environment,
which supplies pyserial. It temporarily joins CAM2-TEST, measures local capture,
camera-off and idle-camera ping, then screens default radio, lower TX power,
HT20, legacy b/g with HT20, HT20 channels 1 and 6, and a return to default.
Each streaming screen lasts 45 seconds; the highest-FPS candidate is rechecked
for 120 seconds. It records serial, ping, HTTP FPS, and acknowledged settings.

The test requires the laptop initially on the saved Server Wi-Fi profile and
cam-2 on its verified USB data port. Do not touch/move the board or run another
stream. An independent 1200-second watchdog and finally cleanup restore Server
and verify Internet; temporary Wi-Fi profiles are removed on normal exit.
A candidate is retained only if validation reaches at least 8 FPS, no stream
errors, max gap <=2 seconds, and >=1.5 times both baseline averages. Even this
is short-term evidence; retained radio values are volatile until reboot.
All raw runs are under results/cam2-ap-20261205/matrix-*.


## Reduced XCLK drive (retained partial mitigation)

`diag_ap_lowdrive` extends diag_ap with TEST_CAMERA_XCLK_DRIVE=0. GPIO15 pad
strength is set to GPIO_DRIVE_CAP_0 after startup, and reapplied after a camera
reinitialization. Clock frequency remains20MHz; VGA quality10 and two PSRAM
buffers are unchanged. `diag drive default` temporarily restores the original
pad strength; `diag drive 0`/`diag drive 1` select weaker drive. Readback is
reported in DIAG_CLOCK. The setting persists through resets via the firmware
build flag, not an NVS write. Normal diag_ap has no boot-drive override.

`camera_matrix_trial.py --drive-ab --outdir PATH` compares default/1/default/
0/default for60s each and validates the stronger candidate for180s, keeping
Wi-Fi association and radio settings fixed. `--drive-boot 0` performs a180s
verification without changing the drive. Sample JPEGs are saved alongside FPS
JSONL for decode inspection; per-frame validation still only checks markers.

Measured drive0 validation10.039FPS/maxgap1.150s; post-reset8.878FPS/maxgap4.690s.
The post-reset run exceeded the strict2s gap target, so this is partial
mitigation with residual stutters. See results/cam2-default-20261205/NOTES.md.

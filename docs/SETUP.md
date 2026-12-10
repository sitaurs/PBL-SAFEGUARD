# Menjalankan SafeGuard

## Lingkungan pengembangan

Gunakan Linux, Python 3.10 atau lebih baru, dan `openssl` untuk tes SGSM.
Perintah dijalankan dari akar repositori.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements/dev.txt
.venv/bin/python tools/check_project.py
.venv/bin/python tools/sgsm_dev.py
```

Demo terakhir memakai gateway/engine/server tiruan di localhost dan data uji,
bukan kamera asli. URL `https://127.0.0.1:18443`, akun pengembangan
`kiro` / `kiro-dev-pass-1`. Hentikan dengan Ctrl+C.

## Kamera ESP32-S3

Pasang PlatformIO CLI, lalu build tanpa mem-flash perangkat:

```bash
pio run -d firmware -e esp32s3cam
```

Sumber kamera utama berada di `firmware/src/main.cpp`. Pilih environment
`esp32cam` hanya untuk AI-Thinker ESP32-CAM, bukan ESP32-S3.
Untuk flash, tentukan port perangkat yang benar secara eksplisit:

```bash
pio run -d firmware -e esp32s3cam -t upload --upload-port /dev/ttyACM0
```

Port contoh dapat berubah. Cocokkan board/identitas perangkat sebelum flash.
Wi-Fi, identitas node, URL gateway, dan token disimpan di NVS, bukan di kode.
Lihat `python tools/esp_config.py --help` untuk provisioning USB; salin
`deploy/secrets.env.example` menjadi `deploy/secrets.env` dan isi konfigurasi
lokal yang sesuai. Gunakan `--url ws://IP_STB:8081/ws/camera` untuk jalur STB.
`NODE_SECRET` lokal harus cocok dengan gateway agar token HMAC node diterima.

## Monitor OLED NodeMCU ESP8266

SH1106 I2C: VCC → 3V3, GND → GND, SDA → D2, SCL → D1.
Tombol tambahan menghubungkan D5 ke GND.

Isi `STB_AP_PASS` di konfigurasi lokal, lalu:

```bash
python3 stb-monitor/firmware/build_nodemcu.py
```

Tambahkan `--upload-port /dev/ttyUSB0` hanya ketika hendak mem-flash monitor.
Panduan lengkap ada di
[`README-NodeMCU.md`](../stb-monitor/firmware/README-NodeMCU.md).
Pin OLED monitor berbeda dari OLED pada node kamera.

## Layanan STB

Pasang dependensi Python dari `requirements/stb.txt` pada interpreter yang
dipakai unit systemd. Pemetaan kode dan layanan:

| Kode | Lokasi instalasi | Unit | Port umum |
|---|---|---|---|
| `relay/` | `/opt/relay` | `flint-relay.service` | 8081 |
| `engine/` | `/opt/engine` | `safeguard-engine.service` | 8082, localhost |
| `sgsm/` | `/opt/sgsm` | `sgsm.service` | 8443, HTTPS |
| `stb-monitor/` | `/opt/stb-monitor` | `stb-status.service` | 8090, antarmuka STB-CAM |

Ini pemetaan instalasi, bukan installer satu perintah untuk STB baru. Konfigurasi
AP, firewall, sertifikat HTTPS, akun SGSM dan unit systemd perlu disiapkan sesuai
jaringan. Template tersedia di `relay/relay.env.example` dan
`sgsm/sgsm.env.example`. Simpan konfigurasi nyata dengan mode 600. Sertifikat
privat dan database tidak disediakan repositori.

Pada sistem yang sudah dipasang, `deploy/hari_tes.sh --stb` memperbarui STB,
sedangkan mode penuh juga mengelola sandbox inferensi. Tetapkan alamat aktual,
contoh `STB_HOST=root@192.168.2.100`, melalui environment. Skrip deployment
bergantung pada CLI `sbx`, akses SSH, dan konfigurasi lokal yang sudah lengkap;
mode penuh dapat membuat/menjalankan sumber daya cloud.

Repositori ini tidak mengeksekusi deployment, mengganti jaringan, atau
menyalakan inferensi hanya karena di-clone atau menjalankan tes lokal.

## Server inferensi

Gunakan mesin Linux x86_64 yang sesuai untuk PyTorch/OpenVINO. Empat model
tersedia di `models/`. Untuk lingkungan terpisah yang sudah diaktifkan:

```bash
python -m pip install --index-url https://download.pytorch.org/whl/cpu torch torchvision
python -m pip install --no-deps ultralytics==8.4.55
python -m pip install -r requirements/server.txt
python server/prepare_models.py --imgsz 640
```

Versi Ultralytics mengikuti skrip setup proyek yang sudah ada. Ekspor OpenVINO
dan pemasangan dependensi berat tidak menjadi bagian tes cepat repositori.
Atur `CAMERA_TOKEN`, `VIEW_PASSWORD`, dan `SBX_ADMIN_TOKEN` yang sesuai sebelum
menjalankan server dari direktori `server/`. Alur sandbox yang sudah digunakan
proyek tetap tersedia di `deploy/sbx_deploy.sh` dan `bench/setup.sh`.

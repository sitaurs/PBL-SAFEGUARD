# PBL SafeGuard

SafeGuard memantau penggunaan helm dan rompi keselamatan melalui kamera ESP32,
inferensi YOLO, dan gateway STB. **SGSM — SafeGuard Management System** menjadi
konsol pengelolaan kamera, inferensi, keputusan APD, insiden, dan monitor OLED.

Repositori ini menggabungkan kode proyek yang sebelumnya dikerjakan di folder
`esp32s3cam-yolo-sbx`. Susunan dibersihkan pada **10 Desember 2026**. Status di
bawah menjelaskan kemampuan kode, bukan jaminan semua perangkat sedang online.

## Alur sistem

```text
ESP32-S3-CAM × beberapa node
        │ JPEG + identitas frame / WebSocket
        ▼
STB: relay gateway ────────► server inferensi YOLO
        │                  ◄──────── hasil deteksi
        ├─ preview JPEG yang diterima STB
        ├─ engine: asosiasi APD → tracking → filter temporal → insiden/alarm
        ├─ SGSM: pengaturan, pemantauan, preview, audit, dan akun
        └─ status/layout OLED → NodeMCU ESP8266 / ESP32 + SH1106
```

Jalur kamera ke gateway memakai jaringan lokal. Pada mode `edge`, gateway
meneruskan frame ke server inferensi melalui WebSocket, lalu menerima hasilnya
untuk mesin keputusan di STB. Inferensi dapat dijeda dari SGSM; preview lokal
tetap memakai frame yang diterima gateway.

## Komponen

| Folder | Isi |
|---|---|
| [`firmware/`](firmware/) | Firmware node kamera ESP32-S3; sumber FW 2.1.8, OLED node, tombol, relay alarm, OTA dan konfigurasi sensor. Juga tersedia environment AI-Thinker ESP32-CAM. |
| [`relay/`](relay/) | Gateway kamera, penghubung inferensi, cache preview, konfigurasi node, serta peningkatan gambar khusus OV2640. |
| [`engine/`](engine/) | Asosiasi orang/APD, tracker, filter temporal, pengelolaan insiden, replay dan perekaman hasil deteksi. |
| [`sgsm/`](sgsm/) | Backend dan antarmuka web SGSM di STB. |
| [`server/`](server/) | Server inferensi YOLO dan halaman viewer server. |
| [`stb-monitor/`](stb-monitor/) | Layanan status/layout OLED di STB serta firmware monitor ESP32 dan NodeMCU ESP8266. |
| [`mobile/android/`](mobile/android/) | Aplikasi Android Java yang memakai API backend untuk login, kamera, foto, insiden, penanganan, rekap dan administrasi. |
| [`bridge/`](bridge/) | Penghubung HTTPS STB ke backend, jurnal SQLite, antrean retry, bukti JPEG dan preview. |
| [`backend/`](backend/) | API FastAPI/PostgreSQL, login/role/area, insiden, bukti, penanganan PIC dan worker GOWA. |
| [`contracts/backend-v1/`](contracts/backend-v1/) | Kontrak OpenAPI draft yang diberikan tim serta catatan integrasi. |
| [`models/`](models/) | Empat bobot model `.pt`, keterangan profil, dan checksum. |
| [`tools/`](tools/) | Konfigurasi USB, OTA, pencatat FPS, simulator kamera, dan alat pengembangan. |
| [`bench/`](bench/) | Pengukuran kapasitas server dan jaringan. |
| [`diagnostics/`](diagnostics/) | Firmware pembanding HTTP, template CameraWebServer, serta pemeriksaan perangkat keras. |
| [`deploy/`](deploy/) | Skrip operasional deployment dan contoh konfigurasi lokal. |
| [`docs/`](docs/) | Panduan, wiring, arsitektur, rencana pengembangan dan catatan historis. |
| [`requirements/`](requirements/) | Dependensi Python berdasarkan peran mesin. |

## Mulai dari sini

Untuk teman yang melanjutkan UI/UX APK, buka
[`mobile/android/`](mobile/android/) dan baca
[panduan serah terima Android](mobile/android/HANDOFF_UI_UX.md).
Backend cloud saat ini sengaja dihentikan; lihat
[status operasional](docs/SBX_DIHENTIKAN.md) sebelum menjalankan deployment.

1. Baca [panduan menjalankan proyek](docs/SETUP.md).
2. Untuk kamera, lihat [konfigurasi PlatformIO](firmware/platformio.ini) dan
   [catatan wiring](docs/hardware/WIRING.md).
3. Untuk monitor NodeMCU, lihat
   [panduan SH1106, tombol D5, dan build](stb-monitor/firmware/README-NodeMCU.md).
4. Untuk pengujian lokal tanpa kamera/STB, gunakan perintah berikut di Linux:

   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pip install -r requirements/stb.txt
   .venv/bin/python tools/check_project.py
   .venv/bin/python tools/sgsm_dev.py
   ```

   Demo SGSM tersedia di `https://127.0.0.1:18443` dengan akun uji
   `kiro` / `kiro-dev-pass-1`. Demo menggunakan layanan tiruan lokal dan
   sertifikat pengembangan. Data kamera di demo bukan data perangkat asli.
   Prasyarat sistem: `openssl`; tes publisher/Roboflow tambahan memerlukan `ffmpeg`.

   Pengujian firmware monitor memerlukan PlatformIO, dependensi ArduinoJson,
   serta `g++`. Langkahnya ada di [panduan pengujian](docs/TESTING.md).

## Mode silent buzzer

Di SGSM, toggle **Silent ON/OFF** di kanan atas mengatur buzzer semua kamera.
Operator, developer, dan owner dapat mengubahnya. Silent ON mengirim perintah
stop ke node yang terhubung dan menahan perintah bunyi berikutnya; deteksi,
insiden, foto, dan WhatsApp tetap berjalan. Silent OFF mengizinkan perintah
alarm berikutnya tanpa memutar ulang alarm lama. Preferensi tersimpan di
`/opt/relay/alarm-mode.json` (dapat diatur lewat `RELAY_ALARM_MODE_FILE`) dan
tetap berlaku setelah relay restart. Instalasi baru memakai Silent OFF.
Saat gateway tidak terhubung, toggle dinonaktifkan dan statusnya ditandai
belum terhubung. Pengujian lokal: `python sgsm/silent_selftest.py`;
pengujian browser: `python tools/test_sgsm_silent_ui.py` (Playwright dan Chrome).

## Kontribusi mata kuliah

- **IoT/WSN:** beberapa node kamera, gateway STB, heartbeat, konfigurasi jarak
  jauh, status perangkat, dan aktuator alarm.
- **AI:** deteksi orang/helm/rompi dengan YOLO, kemudian asosiasi APD ke orang.
- **PSD:** pengelompokan pengamatan berdasarkan waktu dan filter temporal
  moving average untuk membentuk keputusan APD. UNKNOWN tidak diperlakukan
  sebagai bukti aman. Lihat [arsitektur mesin keputusan](docs/handoff/ARSITEKTUR_DECISION_ENGINE.md).
- **Pemrograman Mobile Java:** aplikasi native Java ada di `mobile/android/`.
  Data operasional berasal dari API; tidak ada login lokal atau mode data simulasi.

Klien Android dan bridge STB mengikuti kontrak backend versi `0.1.0-draft`.
Backend aplikasi dan worker **GOWA/WhatsApp** tersedia di [backend/](backend/README.md),
dengan konfigurasi container di [deploy/vps/](deploy/vps/DEPLOYMENT.txt).
Koneksi operasional memerlukan backend yang
berjalan, registry, akun, serta device token gateway yang sebenarnya.
Rencana lama tidak selalu menggambarkan fitur yang sudah berjalan.

## Integrasi aplikasi dan STB

Lihat [panduan integrasi](docs/INTEGRASI_BACKEND.md),
[aplikasi Android](mobile/android/README.md), dan
[instalasi bridge STB](bridge/README.md).
Backend yang belum tersedia ditampilkan sebagai belum terhubung, tanpa data contoh.
Alat mock dan fixture hanya dipakai untuk pengujian lokal.

## Konfigurasi dan berkas lokal

Password Wi-Fi, token, API key, basis data, sertifikat privat, rekaman kamera,
hasil pengujian, cadangan flash/NVS, dan hasil build tidak disertakan di Git.
Salin contoh konfigurasi lalu isi nilainya pada masing-masing lingkungan:

```bash
cp deploy/secrets.env.example deploy/secrets.env
chmod 600 deploy/secrets.env
```

Jangan gunakan nilai placeholder sebagai kredensial perangkat. Untuk instalasi
yang sudah berjalan, pertahankan nilai rahasia yang cocok dengan perangkat;
membuat nilai baru memerlukan sinkronisasi konfigurasi terkait.

Empat bobot model utama disertakan, total sekitar 49 MiB. Ekspor OpenVINO
dibuat di mesin inferensi dan tidak disimpan di Git. Gambar contoh dapat
ditambahkan sendiri ke [`samples/`](samples/).

## Dokumentasi lanjutan

- [Pemetaan folder lama → baru](docs/STRUKTUR.md)
- [Pengujian lokal](docs/TESTING.md)
- [Wiring perangkat](docs/hardware/WIRING.md)
- [Arsitektur keputusan APD](docs/handoff/ARSITEKTUR_DECISION_ENGINE.md)
- [Rencana sistem dan aplikasi](docs/handoff/RENCANA_SYSTEM_MANAGEMENT.md)
- [Catatan sandbox dan eksperimen terdahulu](docs/archive/README-SANDBOX.md)
- [Komponen pihak ketiga](docs/THIRD_PARTY.md)

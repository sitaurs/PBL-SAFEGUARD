# SafeGuard APD: kondisi sistem yang sudah dibangun (27 Nov 2026)

Lampiran: `safeguard-apd-source-20261127.zip` (source code; password, token, stream key, dan URL sandbox sudah dihapus).
Bagian bertanda **[ISI ZAMN]** belum diketahui dari kode atau pengujian; Zamn yang mengisi.

## A. Arsitektur dan perangkat

### 1. Hardware

| Bagian | Perangkat |
|---|---|
| Node kamera (3 buah) | Board "ESP32-S3-CAM" tipe Freenove: ESP32-S3 rev 0.2, flash 16 MB, PSRAM 8 MB, USB-serial CH343. Kamera OV5640 (cam-3 saat ini terbaca OV2640; asal perubahan belum dicek). Per node: modul relay 5 V di GPIO14 yang menyalakan **buzzer aktif**, OLED SSD1306 128×64 I2C (SDA 41, SCL 42), 1 tombol GPIO21 ke GND |
| Status node | cam-2 normal. cam-3 normal (firmware 2.0.3). cam-1 rusak di hardware: begitu kamera nyala, Wi-Fi-nya jatuh ke 1,5–3,9 fps (board atau modul kamera; uji tukar modul belum dilakukan) |
| Edge Gateway | STB HG680P (Amlogic S905X, 4× Cortex-A53, RAM 794 MB, Armbian 25.11). Wi-Fi RTL8188FU 2,4 GHz yang bisa jadi AP "STB-CAM" (10.42.0.1). Tidak ada GPU/NPU yang bisa dipakai untuk YOLO. Encoder H.264 software (libx264): 3 kamera × 640×480 × 15 fps = CPU 45–60 %, suhu 63–65 °C |
| Monitor STB | ESP32 DevKit + OLED SH1106, hanya menampilkan status STB (2 halaman) |
| Relay / sink | Tidak ada perangkat terpisah. "Relay" adalah modul software di STB yang menerima kamera |
| Server / VPS | **Belum ada.** Inferensi sekarang di Roboflow Cloud. Dulu dipakai Docker cloud sandbox 16 vCPU (OpenVINO), sekarang dimatikan |
| Sensor lain | Tidak ada di proyek ini (PBL lama punya MQ-135) |
| Buzzer | **Di setiap node.** Yang berbunyi hanya buzzer node yang kameranya melihat pelanggaran (keputusan Zamn: 1 node = 1 area) |

### 2. Topologi

```
ESP32-S3-CAM (x3) --Wi-Fi 2.4 GHz--> router "Server" / AP STB-CAM
   |  WebSocket ws://<STB>:8081/ws/camera
   |  biner: header FRM1 16 byte + JPEG; teks: JSON dua arah
   v
STB Edge Gateway (Python aiohttp, relay/relay.py)
   |  1 proses ffmpeg per kamera: JPEG -> H.264 -> RTMPS
   v
Roboflow Cloud Streaming (1 source per kamera) -> Workflow: YOLO11s + ByteTrack
   |  Live Results (subscribe -> events)   <-- BELUM diimplementasikan di STB
   v
[rencana] rule engine di STB -> perintah alarm ke node -> buzzer
[rencana] STB -> VPS/aplikasi -> WhatsApp PIC
```

- **Protokol:** Wi-Fi + WebSocket. Tidak memakai ESP-NOW, LoRa, atau MQTT.
- **Dua arah:** ya, sudah.
  - Node → gateway: `hello`, `hb` (heartbeat 5 s), `stats`, `ack`, `reported`, `event` (misalnya tombol mute).
  - Gateway → node: `welcome`, `hb_ack`, `config` (fps/resolusi/kualitas), `desired` (setelan per node), `alarm` {start | stop | mute, incident, reason}, `cmd` restart.
- **Ketahanan koneksi:** sudah ada. Isinya:
  - Heartbeat 5 s. Node menyambung ulang kalau gateway diam 15 s; gateway memutus node yang diam 20 s.
  - Setiap perintah dibalas `ack`. Setelan (`desired`) dikirim ulang otomatis saat node tersambung lagi. Perintah `alarm` belum diulang otomatis.
  - Node mencari gateway sendiri: mDNS → nama .local → IP terakhir → AP STB-CAM.
  - Node mendukung banyak Wi-Fi (maks. 5) dan setup Wi-Fi lewat HP.
  - Pengaman di node:
    - watchdog loop 30 s;
    - kamera di-init ulang setelah 10 gagal ambil gambar atau 60 s tanpa frame terkirim;
    - reboot kalau 5 menit tanpa frame, atau 15 menit tanpa gateway saat Wi-Fi tersambung;
    - OTA dengan rollback;
    - safe mode setelah 3 crash berturut-turut.
- **Penyebab FPS turun (hasil ukur):**
  - Wi-Fi kampus Polinema: 9–12 fps selama ±10 s, lalu jatuh ke 1–3 fps dan bertahan. SSID terbuka: ping 685 ms, loss 25 %. Kesimpulan: kamera jangan memakai Wi-Fi kampus.
  - Kamera langsung ke cloud: ±2 fps, karena buffer TCP ESP32 (5,7 KB) dibagi RTT ±230 ms ke server di AS. Karena itu sekarang lewat gateway lokal.
  - Sinyal lemah ke AP STB (−71…−77 dBm): 3–6 fps.
  - Interferensi 2,4 GHz di rumah: turun sesaat ke 6–9 fps.
  - cam-1: rusak hardware.
  - 27 Nov: cam-3 di Wi-Fi Server hanya 1,5–7 fps (kirim 180–370 ms/frame) walau RSSI −28 dBm. Penyebabnya belum diselidiki.

## B. Kamera dan pengiriman frame

### 3. Karakteristik kamera

| Informasi | Jawaban |
|---|---|
| ESP32 + sensor | ESP32-S3 N16R8 + OV5640 (cam-3: OV2640) |
| Resolusi | VGA 640×480, JPEG kualitas 12 (±8–16 KB per frame) |
| Format | Node: JPEG per frame. Gateway → Roboflow: H.264 (baseline, GOP 2 s, 900 kbit/s) |
| FPS aktual | Target 15. cam-2 12–15 fps (terukur ke Roboflow 14 fps). cam-3 6–13 fps (hari ini 1,5–7). cam-1 1,5–3,9 fps (rusak) |
| Jarak ke orang | [ISI ZAMN] |
| Sudut pasang | [ISI ZAMN] |
| Diam / bergerak | Diam |
| Indoor / outdoor | [ISI ZAMN] |
| Maks. orang per frame | [ISI ZAMN] |

### 4. Mekanisme frame

- **Identitas frame:** header 16 byte per frame berisi `seq` (uint32, mulai 0 tiap boot), `capture_ms` (millis sejak boot, bukan jam dunia), `width`, `height`. `camera_id` dikirim sekali di `hello`. Waktu dunia baru diberikan gateway.
- **Antrian vs buang:** frame lama **dibuang**, tidak diantrekan.
  - Kamera mengambil frame terbaru (`CAMERA_GRAB_LATEST`), mengirim sesuai target fps, dan melewati jadwal yang tertinggal (dihitung di `skipped`).
  - Gateway hanya menyimpan frame terbaru per kamera.
- **Penting untuk temporal voting:** publisher mengirim ke Roboflow tepat 15 fps.
  - Kalau kamera lebih lambat, **frame terakhir diulang** (maksimal `PUBLISH_STALE_S` = 30 s). Setelah itu dikirim gambar abu-abu "NO SIGNAL".
  - Akibatnya, satu frame kamera bisa muncul beberapa kali di hasil Roboflow. Voting harus berbasis waktu, bukan jumlah frame, dan sebaiknya tahu frame mana yang ulangan.
  - Gateway mencatat pasangan (waktu kirim, seq kamera) di `Publisher.sent` untuk mencocokkan hasil dengan frame asli.
- **Gambar rusak / freeze:** belum diukur sistematis. Gateway hanya mengecek magic `FRM1`; JPEG belum divalidasi. Freeze kamera dideteksi node (60 s tanpa frame → init ulang kamera).
- **Yang diterima backend:** STB memegang JPEG asli. Roboflow menerima video H.264 dan akan mengembalikan JSON prediksi (+ gambar beranotasi kalau diminta). Pembaca hasil di STB belum dibuat.

## C. Model dan inferensi

### 5. Konfigurasi model

| Item | Jawaban |
|---|---|
| Weight yang dipakai | Model Roboflow `pbl26-mralb/3` (YOLO11s, kelas helmet/person/vest). Versi ini dari dataset original atau gabungan: [ISI ZAMN] |
| Tempat inferensi | Roboflow Cloud Streaming (Small GPU, ±0,1 kredit/jam/stream) |
| Confidence | 0,35 (di workflow) |
| IoU NMS | [ISI ZAMN / default Roboflow, belum dicek] |
| Input resolution | [ISI ZAMN] (video dikirim 640×480) |
| Tracking | ByteTrack v1 di workflow Roboflow, setelan default (activation 0,7). `tracker_id = -1` untuk deteksi tanpa track |
| Paralel per node | Ya: 1 source/stream per kamera |
| Status Roboflow | Source dan workflow sudah dibuat dan dipublish. Streaming cam-2 terbukti 14 fps. **Pembacaan hasil (Live Results) dan rule engine belum ada** |

Catatan: backend lama di `server/` (sandbox, sekarang tidak dipakai) menjalankan 2 model per frame (PPE + YOLOv8n person) dengan conf person 0,60, PPE 0,40, imgsz 640.

### 6. Dataset

Semua pertanyaan dataset: [ISI ZAMN] (cakupan box person, helm dipegang, vest tidak dipakai, pose, variasi, kesalahan tersering; confusion matrix / PR curve).

## D. Software

### 7. Software

| Item | Jawaban |
|---|---|
| Bahasa | C++ (Arduino-ESP32 3.3.12, PlatformIO) untuk node; Python 3.12 untuk gateway STB |
| Backend | aiohttp 3.9 (gateway) |
| Database | Belum ada. Setelan node disimpan di `nodes.json` (desired/reported per MAC). Rencana: SQLite |
| Dashboard / mobile | Belum ada untuk jalur Roboflow (web viewer lama ada di `server/static`) |
| Library inferensi | Roboflow Cloud. Lama: Ultralytics + OpenVINO |
| Konfigurasi | Node: NVS (Wi-Fi, URL, token, ID, setelan alarm/OLED/kamera). Gateway: `relay.env` + `nodes.json` |
| Worker per kamera | Ya: 1 koneksi WebSocket + 1 proses ffmpeg per kamera |
| Incident management | Belum ada. Protokol alarm sudah membawa `incident` id |

Struktur folder: lihat README di ZIP (firmware/, relay/, server/, stb-monitor/, tools/).

### 8. Post-processing yang sudah ada

| Metode | Status |
|---|---|
| Confidence filtering | Sebagian: conf 0,35 di Roboflow |
| Multi-Object Tracking | Sebagian: ByteTrack di Roboflow, hasilnya belum dipakai |
| Spatial Association | Hanya di backend lama `server/apd.py` (helm: pusat box di 35 % atas box orang yang dilebarkan 10 %; vest: pusat box di 20–80 % tinggi). Belum di jalur Roboflow |
| Visibility Check | Belum |
| Temporal Voting | Belum (rencana: berbasis waktu) |
| Finite State Machine | Belum (rencana: per orang) |
| ROI | Belum |
| Cooldown | Sebagian, di node: durasi alarm tetap, alarm yang sedang bunyi tidak diperpanjang, mute per incident |
| Event Deduplication | Sebagian, di node: start dengan incident yang sama diabaikan (idempotent) |
| Incident Aggregation | Belum |
| Alarm Escalation | Belum |
| Frame Integrity Check | Sebagian: magic FRM1, `seq`/`skipped`, NO SIGNAL kalau frame basi |
| Adaptive FPS | Ada di backend lama (mode Auto). Jalur Roboflow memakai 15 fps tetap |
| Heartbeat & Watchdog | Ya, lengkap di node dan gateway (lihat A.2). systemd `Restart=always`; WatchdogSec belum |

## E. Buzzer dan WhatsApp

### 9. Buzzer

- **Jenis:** buzzer aktif lewat relay 5 V. Polaritas relay (HIGH = bunyi) belum dikonfirmasi.
- **Mekanisme:** gateway mengirim `alarm start` (incident, alasan). Node membunyikan pola kedip `on_ms`/`off_ms` selama `dur_s`.
- **Pengaturan:** bisa diatur per node dari gateway/aplikasi: `dur_s` 1–120 (default 12), `on_ms` 100–3000 (500), `off_ms` 0 atau 100–3000 (500), dan aktif/nonaktif. Disimpan di node dan di gateway.
- **Tombol:** sudah ada. Klik saat alarm = mute untuk incident itu; deteksi tetap jalan. Incident baru tetap berbunyi.
- **Umpan balik ke server:** `ack` per perintah, `event mute` dari tombol, dan status `alarm`/`muted` di setiap heartbeat.
- **Per node:** hanya node yang bersangkutan.
- **Koneksi putus saat bunyi:** node menyelesaikan sisa durasi dengan timer lokal lalu berhenti sendiri. Tidak ada alarm baru sampai tersambung lagi.
- **Masalah terbuka:** sekali tercatat mute dari tombol 125 ms saat alarm, padahal mungkin tidak ditekan. Dugaan gangguan dari relay; belum dipastikan.

### 10. WhatsApp

Belum ada di proyek ini. PBL sebelumnya (repo sitaurs/pbl-ppe) punya notifikasi WhatsApp. Layanan yang dipakai, PIC per node, dan retry: [ISI ZAMN].

## F. Aturan keselamatan

Keputusan yang sudah diambil Zamn:

- Keputusan alarm hanya di STB (rule engine). Roboflow hanya deteksi + tracking. Node hanya menjalankan perintah.
- Tanpa shadow mode: pelanggaran terkonfirmasi langsung membunyikan buzzer.
- Usulan awal (belum final): person conf ≥ 0,5 dengan median ≥ 0,6; voting pelanggaran 3 s / 80 %; kembali aman 2 s / 60 %.

| Kondisi | Keputusan |
|---|---|
| Tanpa helm saja | [ISI ZAMN] |
| Tanpa vest saja | [ISI ZAMN] |
| Tanpa keduanya | [ISI ZAMN] |
| Membawa helm | [ISI ZAMN] |
| Terlalu jauh | [ISI ZAMN] |
| Terlihat sebagian | [ISI ZAMN] |
| Keluar jangkauan | [ISI ZAMN] |
| Melanggar lalu masuk lagi | [ISI ZAMN] |
| Banyak orang melanggar | [ISI ZAMN] |
| Buzzer dihentikan tombol | Mute untuk incident itu; deteksi tetap; incident baru bunyi lagi (sudah di firmware) |
| Kamera freeze / offline | Gateway kirim NO SIGNAL ke Roboflow; node init ulang kamera / reboot sendiri. Aturan alarm saat ini: [ISI ZAMN] |
| FPS turun ke 1 | [ISI ZAMN] |

## G. File

- Source code: `safeguard-apd-source-20261127.zip`.
  - Firmware node: `firmware/src/main.cpp`.
  - Gateway: `relay/relay.py`, `nodes.py`, `publisher.py`.
  - Backend lama: `server/`.
  - Tools: `tools/`.
- Contoh JSON deteksi Roboflow: **belum ada**. Mengambilnya perlu menjalankan job Roboflow (memakai kredit).
- Diagram: bagian A.2 di atas.
- Log FPS turun: angka pengukuran ada di README dan di bagian A.2.
- Video asli kamera, dashboard, mobile, database: belum ada / [ISI ZAMN].

> Catatan wiring historis; identitas board dan kondisi lapangan perlu dicocokkan
> dengan perangkat yang dipakai. Panduan NodeMCU terbaru ada di
> [README monitor](../../stb-monitor/firmware/README-NodeMCU.md).

# Handoff: wiring dan aktuator untuk SafeGuard APD Live (ESP32-S3-CAM)

Ditulis 24 Nov 2026 untuk teman tim yang mengerjakan wiring, kipas, buzzer, dan perangkat tambahan lain. Bagian firmware kamera dan server dikerjakan Zamn. Rahasia (password Wi-Fi, password web, token kamera) **tidak** ada di dokumen ini; minta langsung ke Zamn.

## 1. Sistemnya apa

Tiga ESP32-S3-CAM mengirim video JPEG terus-menerus lewat Wi-Fi dan internet ke server di Docker Cloud Sandbox (16 vCPU, 32 GB, tanpa GPU). Server menjalankan YOLO pada setiap frame:

- `best.pt`: model helm dan rompi hasil training PBL semester lalu ([sitaurs/pbl-ppe](https://github.com/sitaurs/pbl-ppe));
- `yolov8n.pt`: deteksi orang.

Web di server menampilkan ketiga kamera secara live dengan kotak deteksi dan status APD tiap orang. FPS tiap kamera diatur dari web: **Auto** (menyesuaikan jaringan dan beban server) atau **Manual**.

```
ESP32-S3-CAM ×3 ──Wi-Fi "Polinema Hotspot" (2,4 GHz)── internet ──► server YOLO di cloud sandbox
       ▲                                                                   │
       └──────────── pengaturan fps / resolusi / kualitas ◄────────────────┤
                                                    browser (login) ◄──────┘  video + kotak deteksi
```

Kipas dan buzzer **belum ada** di sistem: belum ada rangkaian, kode firmware, atau logika server untuk menyalakannya. Itu bagian yang akan kamu kerjakan.

## 2. Status saat ini

- Ketiga kamera tampil live di web dengan deteksi; CPU server ±5%, waktu proses ±120 ms per frame.
- FPS masih rendah di Wi-Fi kampus:

| Pengaturan | Ukuran frame | FPS per kamera (terukur) |
|---|---|---|
| VGA 640×480, kualitas 20 | ±11 KB | ±1–1,5 |
| QVGA 320×240 | ±5 KB | ±1–5 (naik-turun) |

- Penyebabnya dua (sudah diukur):
  1. ESP32-S3 hanya bisa Wi-Fi 2,4 GHz, dan 2,4 GHz kampus sangat padat. Upload lokal tiap board (ke laptop, tanpa internet) hanya 17–79 KB/s, padahal laptop di 5 GHz dapat 77 Mbit/s.
  2. Buffer kirim TCP bawaan library ESP32 Arduino hanya 5,7 KB, sementara server ada di AWS Amerika (jeda bolak-balik ±210 ms).
- **Rencana berikutnya (Zamn):** firmware dengan buffer TCP lebih besar. Perkiraan VGA naik ke ±3–5 fps di cam-2/cam-3 (belum diuji). Router 2,4 GHz sendiri di dekat kamera akan membantu lagi.
- Karena itu, **jangan ubah `firmware/src/main.cpp` dulu** tanpa koordinasi; file itu akan diubah dalam waktu dekat.

## 3. Board

Ketiga board identik (dibaca dengan esptool):

- ESP32-S3 (QFN56) rev 0.2, 240 MHz dual-core
- flash 16 MB (quad), PSRAM 8 MB octal di dalam chip (3,3 V)
- USB-serial CH343 (muncul sebagai `/dev/ttyACM*` di Linux)
- kamera **OV5640**, pin kamera mengikuti ESP32-S3-EYE / Freenove ESP32-S3 WROOM CAM

Merek board belum dipastikan; firmware lama di board ini dibangun dengan definisi board Freenove ESP32-S3 WROOM.

| ID kamera | MAC | Catatan |
|---|---|---|
| cam-1 | D8:85:AC:D3:E7:40 | upload Wi-Fi paling lambat (17 KB/s) |
| cam-2 | D8:85:AC:D6:FF:DC | |
| cam-3 | D8:85:AC:D6:FA:A8 | |

**Beri label fisik di tiap board.** Nomor port USB berubah setiap dicabut-pasang. Cek MAC dengan:

```sh
~/.platformio/packages/tool-esptool/esptool --port /dev/ttyACM0 chip-id
```

Membuka port serial **me-reset board**, sehingga kamera terputus ±10–20 detik lalu tersambung lagi.

## 4. Pin

### Sudah dipakai: jangan disambung ke apa pun

| GPIO | Dipakai untuk |
|---|---|
| 4, 5 | SCCB (I2C) kamera: SIOD, SIOC |
| 6, 7, 13, 15 | kamera: VSYNC, HREF, PCLK, XCLK |
| 8, 9, 10, 11, 12, 16, 17, 18 | data kamera D0–D7 |
| 26–32 | flash/PSRAM (umumnya tidak keluar ke header) |
| 35, 36, 37 | PSRAM octal |
| 43, 44 | UART0 ke CH343 (log dan konfigurasi lewat USB) |
| 19, 20 | USB native (kalau board punya port USB kedua) |

### Pin strapping: hindari, atau pastikan tidak tertarik saat boot

| GPIO | Risiko |
|---|---|
| 0 | tombol BOOT; LOW saat menyala = masuk mode download |
| 3 | pemilihan sumber JTAG |
| 45 | tegangan flash; HIGH saat boot = board bisa gagal boot |
| 46 | mode boot dan log ROM |

### Kandidat untuk kipas, buzzer, dan sensor

| GPIO | Usulan | Catatan |
|---|---|---|
| 21 | **dipakai firmware 2.x: tombol** (ke GND) | |
| 14 | **dipakai firmware 2.x: relay buzzer** (HIGH = nyala) | |
| 47 | kipas (opsi B, on/off lewat MOSFET) atau output cadangan | 3,3 V karena PSRAM 3,3 V |
| 1, 2 | sensor analog (ADC1) | Hanya ADC1 (GPIO1–10) yang bisa dibaca selagi Wi-Fi aktif; GPIO3–10 lainnya sudah dipakai atau strapping |
| 41, 42 | I2C sensor tambahan (SDA/SCL) | wajib `Wire.begin(41, 42)`, lihat peringatan di bawah |
| 38, 39, 40 | cadangan | Di board tipe Freenove dipakai slot microSD (CMD/CLK/D0) |
| 48 | cadangan | Di banyak board ESP32-S3 dipakai LED RGB |

GPIO2 di board tipe Freenove terhubung ke LED. **Cocokkan dengan sablon/pinout board kalian sebelum menyolder.** Uji satu pin dulu dengan multimeter atau LED.

### Peringatan untuk kode

- **I2C dan SPI default bentrok dengan kamera.** Definisi board ini memakai SDA=8, SCL=9 dan SPI SS=10, MOSI=11, MISO=13, SCK=12; semuanya pin kamera. `Wire.begin()` atau `SPI.begin()` tanpa pin akan merusak kamera. Selalu tulis pinnya, misalnya `Wire.begin(41, 42)`.
- **PWM (LEDC) bentrok dengan jam kamera.** Kamera memakai LEDC channel 0 / timer 0 untuk XCLK 20 MHz. Driver kamera mengaturnya langsung lewat ESP-IDF, jadi `ledcAttach()` di Arduino tidak tahu channel dan timer itu sudah terpakai dan bisa memakainya ulang. Akibatnya kamera mati.
  - Untuk tahap pertama pakai **buzzer aktif** dan **kipas on/off** saja dengan `digitalWrite`, tanpa PWM.
  - Kalau butuh PWM (kecepatan kipas, buzzer pasif bernada), bilang ke Zamn. Kamera akan dipindah ke channel/timer terakhir di firmware.
- Arus GPIO kecil (±20 mA, maksimal 40 mA). Jangan menyalakan kipas, buzzer, atau relay langsung dari pin; pakai transistor atau MOSFET.

## 5. Daya dan rangkaian

- Board + OV5640 + Wi-Fi bisa menarik ±300–500 mA saat mengirim. Pakai catu 5 V minimal 2 A per board, atau satu catu besar dengan kabel tebal dan **ground bersama**.
- **Jangan** mengambil arus kipas atau buzzer dari pin 3V3. Regulator 3,3 V di board juga memberi daya ESP32 dan kamera.
- Pasang kapasitor elektrolit 100–470 µF di dekat pin 5V–GND board.
- Board yang restart sendiri saat kipas atau buzzer menyala biasanya kekurangan daya (brownout). Cek dengan log serial: muncul `rst:` dan `boot` lagi.

Contoh kipas 5 V (on/off) dengan MOSFET logic-level, misalnya AO3400 atau IRLZ44N:

```
5V ──────────────┬──────────┐
                 │          │
               [KIPAS]   dioda 1N5819/1N4148 (katoda ke 5V)
                 │          │
                 ├──────────┘
                 │
              Drain
GPIO21 ──[100Ω]── Gate   MOSFET N
         [10kΩ ke GND dari Gate]
              Source ── GND (bersama dengan board)
```

Contoh buzzer aktif 5 V dengan transistor NPN BC547 atau 2N2222:

```
5V ── [BUZZER +]
      [BUZZER −] ── Collector
GPIO14 ──[1kΩ]── Base     NPN
                 Emitter ── GND (bersama)
```

Kipas 12 V: pakai catu 12 V terpisah dengan rangkaian MOSFET yang sama. Ground 12 V disambung ke ground board.

## 6. Keputusan yang perlu disepakati tim

1. **Di mana kipas dan buzzer dipasang.** Pilih salah satu:
   - **A. Di masing-masing board kamera.** Server mengirim perintah lewat koneksi kamera yang sudah ada. Tidak perlu board tambahan. Kekurangannya: pin terbatas, gangguan daya dekat kamera dan antena, dan masalah di rangkaian aktuator bisa me-reset kamera.
   - **B. Board ESP32 terpisah sebagai "node alarm"**, seperti di PBL lama (ESP32 + speaker/buzzer + LED + MQ-135). Board kamera tetap sederhana dan lokasi buzzer bebas. Kekurangannya: tambah satu board dan satu firmware.
2. **Pemicu buzzer.** Misalnya orang tanpa helm/rompi terdeteksi beberapa frame berturut-turut. Di PBL lama syaratnya 6 dari 8 frame; perlu disesuaikan karena fps sekarang rendah.
3. **Fungsi kipas.** Pendingin casing kamera (OV5640 cukup panas), atau aktuator lain (misalnya ventilasi saat gas terdeteksi)?
4. Sumber daya di lokasi pemasangan dan model casing.

Setelah poin 1–3 disepakati, Zamn menambahkan perintah aktuator di protokol server ↔ board. Firmware sekarang mengabaikan jenis pesan yang belum dikenal, jadi penambahan ini tidak merusak kamera yang sudah jalan.

## 7. Firmware kamera (ringkas)

- Folder proyek di laptop Zamn: `/home/zamn/SEM 5/PBL-SAFEGUARD/` (repositori bersih; konfigurasi rahasia tetap lokal).
- PlatformIO, folder `firmware/`, env `esp32s3cam`. Upload:

  ```sh
  pio run -d firmware -t upload --upload-port /dev/ttyACM0
  ```

- Pengaturan board disimpan di NVS: Wi-Fi, URL server, token, dan ID kamera. Upload firmware tidak menghapusnya. Untuk mengubahnya:

  ```sh
  python tools/esp_config.py /dev/ttyACM0 --ssid "NAMA" --password "..."
  python tools/esp_config.py /dev/ttyACM0 --show --watch 20
  ```

- Perintah serial 115200 baud: `show`, `status`, `set ssid|pass|url|token|id NILAI`, `reboot`, `factory`.
- Board yang sehat mencetak urutan event ini setelah menyala:
  1. `camera_ready` (OV5640)
  2. `wifi_connected` (IP, AP, kanal, RSSI)
  3. `server_connected`
  4. `config` (fps, resolusi, kualitas)
- Cadangan firmware lama (ESP-NOW gateway + 2 node) ada di `firmware/backup/`.

## 8. Server dan web

- Server berjalan di sandbox `yolo-stream` milik akun Docker Zamn. Biayanya dihitung per detik saat sandbox menyala.
- URL web sekarang: https://8080-001m85hpvt0qh1e576vscqc41r1.sbx.sandboxes-cloud.docker.com/ (minta password ke Zamn).
- Sandbox berhenti otomatis saat waktunya habis (sekarang ±13:17 WIB). Bisa diperpanjang maksimal 24 jam sejak dibuat. Setelah berhenti, server harus dijalankan lagi (`deploy/sbx_restart.sh`).
- Kalau sandbox dibuat ulang, URL berubah dan tiap board perlu `esp_config.py` lagi.

## 9. Jaringan

- Pakai "Polinema Hotspot" yang **berpassword** (WPA2). Varian tanpa password kemungkinan memakai halaman login yang tidak bisa dilalui ESP.
- Board otomatis memilih AP dengan sinyal terkuat. Saat diuji, ketiganya di AP 28:70:4E:DE:FE:FE, kanal 11, RSSI −47 sampai −69 dBm.
- Kalau memungkinkan, siapkan router 2,4 GHz sendiri di dekat kamera, dengan internet, tanpa halaman login, dan kanal yang tidak padat.

## 10. Uji setelah wiring

1. Board menyala tanpa restart berulang. Nyalakan kipas dan buzzer bersamaan, lalu pantau 2 menit.
2. Log serial menunjukkan `camera_ready` sampai `server_connected` seperti di bagian 7.
3. Kamera tampil di web dan fps tidak turun dibanding sebelum wiring.
4. Gambar tidak bergaris atau rusak saat kipas berputar (tanda gangguan daya).
5. Suhu board dan kamera setelah 15 menit menyala.

## 11. Referensi

- Rancangan IoT PBL lama (wiring MAX98357A, speaker, MQ-135, LED; estimasi harga): `docs/PBL-IOT-WSN.md` di [sitaurs/pbl-ppe](https://github.com/sitaurs/pbl-ppe).
- Pin kamera: `firmware/include/camera_pins.h`. Detail sistem dan hasil uji: `README.md` di folder proyek.

## 6. Wiring node dengan adaptor 12 V (4 Des 2026, berlaku untuk firmware 2.x)

Gambar: `results/wiring-node-12v.svg` / `.png` (dibuat ulang dengan `python3 tools/wiring_svg.py`).

| Dari | Ke | Catatan |
|---|---|---|
| Adaptor 12 V + | sekring 1 A → jalur +12 V | adaptor ≥ 2 A per node (±0,5 A terpakai), atau satu adaptor ≥ 3 A untuk 3 node |
| +12 V | step-down IN+ | **putar trimpot ke 5,1 V dan ukur dulu sebelum ESP dipasang** |
| step-down OUT+ (5,1 V) | pin **5V** ESP32-S3 dan VCC modul relay | kapasitor 470 µF di dekat pin 5V–GND board. Jangan ke pin 3V3 |
| +12 V | kipas + (merah) | Opsi A: kipas − (hitam) langsung ke GND, selalu nyala |
| ESP 3V3 | OLED VDD | OLED: SDA → GPIO41, SCK → GPIO42, GND → GND |
| ESP GPIO14 | relay IN | firmware: HIGH = relay nyala. Modul relay harus trigger HIGH (atau jumper H) |
| relay COM | +12 V **atau** +5 V | sesuai tegangan buzzer, pilih satu |
| relay NO | buzzer + | buzzer − ke GND |
| ESP GPIO21 | tombol | kaki tombol lainnya ke GND |
| semua GND | jadi satu | adaptor −, step-down IN−/OUT−, ESP, relay, OLED, kipas −, tombol, buzzer − |

Opsi B kipas (dinyalakan ESP): +12 V → kipas +; kipas − → Drain MOSFET N logic-level (AO3400/IRLZ44N); Source → GND; GPIO47 → 220 Ω → Gate; Gate → 10 kΩ → GND; dioda 1N5819/1N4007 paralel kipas, katoda ke +12 V. Butuh tambahan firmware.

Catatan:
- Saat flash lewat USB, cabut adaptor 12 V dulu (hindari dua sumber 5 V bertemu). Update lewat Wi-Fi (OTA) tidak perlu USB.
- Modul relay 5 V trigger LOW (umumnya pakai optocoupler) bisa tidak mati penuh dengan sinyal 3,3 V dan nyala/matinya terbalik dari firmware.
- Step-down Mini-360 terlalu kecil untuk node ini; pakai LM2596, MP1584, atau XL4015.
- ESP32-CAM AI-Thinker (firmware target `esp32cam`): relay GPIO13, OLED SDA GPIO14 / SCL GPIO15, tombol GPIO12 ke GND, daya ke pin 5V.

### 6b. Wiring yang dipakai (komponen nyata, 4 Des 2026)

Gambar dengan foto komponen: `results/wiring-node-foto.png` (3840×2160) / `.svg`, dibuat ulang dengan `python3 tools/wiring_foto.py` dari foto di `results/assets/`. Bagian ini menggantikan tabel di atas; sekring, kapasitor, dan opsi MOSFET tidak dipakai.

| Komponen | Pin | Ke |
|---|---|---|
| DC jack female | + / − | step-down IN+ / IN− (adaptor 12 V) |
| Step-down LM2596 | OUT+ / OUT− | ESP **5V** / ESP **GND** (setel 5,1 V dulu) |
| OLED 0,96" I2C | VCC / GND / SCL (SCK) / SDA | ESP 3V3 / GND / GPIO42 / GPIO41 |
| Tombol | kaki 1 / kaki 2 | GND / GPIO21 (pakai dua kaki yang diagonal) |
| Relay 1 channel (JQC3F-05VDC-C) | S (IN) / + (VCC) / − (GND) | GPIO14 / ESP 3V3 / GND |
| Relay kontak | COM / NO | +12 V / buzzer + (merah) |
| Buzzer aktif | − (hitam) | GND |
| Kipas DC 12 V | merah / hitam | +12 V / GND (selalu nyala) |

Tombol (firmware 2.x): klik = ganti halaman OLED, atau bisukan alarm kalau alarm sedang bunyi; tahan 2 detik = buka menu / OK.

Catatan:
- Relay JQC3F-05VDC-C kumparannya 5 V; batas tarik umumnya ±75 % (±3,75 V). Dengan + di 3,3 V relay bisa tidak klik atau klik tidak stabil. Kalau terjadi, pindah + relay ke pin 5V; S tetap di GPIO14.
- COM relay ke 12 V dengan anggapan buzzer tipe 3–24 V. Kalau buzzer hanya 5 V, COM ambil dari 5V.
- Menurut sablon di foto, header board ini hanya punya satu pin GND dan satu pin 3V3, jadi sambungan GND dan 3V3 dicabangkan (solder atau jalur GND bersama di PCB lubang).

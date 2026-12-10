> Arsip README sebelum penataan 10 Desember 2026. Status, IP, port USB,
> pengukuran dan batasan di bawah mengikuti tanggal eksperimen masing-masing.
> Jalur relatif lama merujuk akar proyek; log, backup dan gambar uji tetap lokal.
> Untuk penggunaan sekarang, mulai dari [README utama](../../README.md).

# ESP32-S3-CAM → deteksi APD YOLO di Docker cloud sandbox

Tiga ESP32-S3-CAM mengirim stream JPEG terus-menerus lewat satu WebSocket aman (`wss://`) per kamera ke server di cloud sandbox `yolo-stream`. Server menjalankan YOLO (`best.pt` untuk helm/rompi dan `yolov8n.pt` untuk orang) pada setiap frame. Web di sandbox menampilkan ketiga kamera beserta kotak deteksinya secara realtime. FPS tiap kamera diatur dari web: **Auto** (menyesuaikan kapasitas server dan jaringan kamera) atau **Manual**.

```
ESP32-S3-CAM ×3 ──Wi-Fi/internet── wss://…/ws/camera ──► server (aiohttp) ──► 8 worker YOLO (OpenVINO)
                  ◄── config fps/resolusi/kualitas ────┘          │
                                         browser ◄── wss://…/ws/view (JPEG + kotak deteksi + statistik)
```

## Status (24 Nov 2026, 11:10 WIB)

- **Server** berjalan di sandbox `yolo-stream` (xl, 16 vCPU / 32 GiB). URL web ada di `deploy/public_url.txt`. Password web dan token kamera ada di `deploy/secrets.env` (jangan dibagikan).
- **Board**: firmware 1.0.2 di ketiga board (hash terverifikasi), kamera **OV5640**. Ketiganya tersambung ke Wi-Fi "Polinema Hotspot" (yang berpassword) dan tampil di web dengan deteksi. Pengaturan sekarang VGA, kualitas JPEG 20, Auto maks. 10 fps.

### Hasil dengan board asli di Wi-Fi kampus

| Kamera | AP / kanal | RSSI | Upload Wi-Fi lokal (ESP → laptop, tanpa internet) | FPS ke sandbox (VGA q20, ±11 KB) |
|---|---|---|---|---|
| cam-1 | 28:70:4E:DE:FE:FE / 11 | −50 dBm | 17 KB/s (0,13 Mbit/s) | ±1 |
| cam-2 | 28:70:4E:DE:FE:FE / 11 | −47 dBm | 47 KB/s (0,37 Mbit/s) | ±1,3 |
| cam-3 | 28:70:4E:DE:FE:FE / 11 | −49…−69 dBm | 52–79 KB/s (0,41–0,62 Mbit/s) | ±1,5 |

- Laptop di jaringan yang sama (5 GHz) mendapat upload 77,8 Mbit/s di speedtest, tetapi ESP32-S3 hanya bisa 2,4 GHz. Upload ESP diukur langsung di jaringan lokal (`tools/net_test.py`), jadi angkanya tidak dipengaruhi internet.
- Batas kedua: library ESP32 Arduino memakai buffer kirim TCP 5.744 byte (`CONFIG_LWIP_TCP_SND_BUF_DEFAULT`). Dengan RTT ±210–250 ms ke sandbox (AWS AS), satu koneksi maksimal ±23 KB/s walaupun Wi-Fi bagus (hitungan, belum diuji di Wi-Fi bersih).
- QVGA (±5 KB/frame) hanya memberi 1–3 fps dan tidak stabil di Wi-Fi ini; VGA q20 1–2 fps.
- Server tidak menjadi batas: CPU ±5%, latensi server ±120 ms.

| ID | MAC | Port terakhir | Firmware sebelumnya |
|---|---|---|---|
| cam-1 | D8:85:AC:D3:E7:40 | /dev/ttyACM2 | node ESP-NOW 1 |
| cam-2 | D8:85:AC:D6:FF:DC | /dev/ttyACM1 | node ESP-NOW 2 |
| cam-3 | D8:85:AC:D6:FA:A8 | /dev/ttyACM0 | gateway ESP-NOW |

Nomor port bisa berubah saat dicabut-pasang; `tools/esp_config.py` menampilkan MAC board sebelum menyimpan apa pun.

- Juga sudah diuji dengan 3 kamera simulasi (`tools/fake_camera.py`) dari laptop lewat URL publik: login web, tampilan, mode manual, dan penyesuaian otomatis.

## Cara pakai

1. Isi Wi-Fi tiap board (2,4 GHz, ada internet, tanpa halaman login). Ulangi untuk setiap port:

   ```sh
   /home/zamn/.platformio/penv/bin/python tools/esp_config.py /dev/ttyACM0 --ssid "NAMA WIFI" --password "PASSWORD"
   ```

   Board menyimpan pengaturan di NVS lalu restart. Output menampilkan `wifi_connected`, `server_connected`, dan `config` kalau berhasil.
2. Buka URL di `deploy/public_url.txt`, lalu masuk dengan `VIEW_PASSWORD` dari `deploy/secrets.env`.
3. Atur per kamera, lalu klik **Terapkan**:
   - **Auto**: isi *FPS maks.* Server memilih fps di antara 1 dan nilai itu.
   - **Manual**: fps tetap sesuai isian (1–20).
   - **Resolusi** QVGA/VGA/SVGA dan **Kualitas JPEG** (6–40; angka kecil = lebih tajam dan lebih besar).
   Pengaturan disimpan di server dan tetap berlaku saat kamera tersambung ulang.

Warna kotak orang: hijau = APD lengkap, merah = tanpa helm, oranye = tanpa rompi, merah tua = tanpa keduanya. Kotak putus-putus biru = helm, kuning = rompi.

## Cara kerja FPS Auto

Setiap 2 detik server menghitung fps target untuk tiap kamera:

1. Mulai dari *FPS maks.* kamera itu (default 10).
2. Batasi dengan kapasitas server: worker ÷ waktu inferensi per frame × `CAPACITY_TARGET`, dibagi rata ke kamera yang online.
3. Penurunan dinilai dari jendela 15 detik (`FPS_TREND_S`), bukan 4 detik, karena Wi-Fi kadang macet 0,3–0,8 detik (terukur 28 Nov) walau sinyal −28 dBm. Kalau server menerima kurang dari 80% frame yang diminta selama 15 detik itu, jaringan kamera dianggap penuh. Fps diturunkan ke rata-rata yang benar-benar sampai, ditahan 15 detik, lalu dinaikkan +1 fps per 2 detik selama jaringan masih sanggup.
4. Pengaman server: latensi p95 >1,5 detik, atau frame dibuang >5% saat CPU sandbox >85%, menurunkan fps 20% (minimal setengah dari rencana), satu kali per 15 detik. Frame yang dibuang saat CPU longgar berasal dari ledakan frame setelah jaringan macet, jadi tidak dihitung.
5. Kenaikan maksimal +1 fps per 2 detik; penurunan langsung, lalu ditahan 15 detik.

Simulasi offline (Wi-Fi macet 0,3–1,5 detik tiap 8–20 detik): aturan lama 2–8 fps (median 4), aturan baru median 15 fps (min 11,5). Ini sama dengan pola yang terlihat di cam-3 sebelum perbaikan.

Server hanya menyimpan 2 frame yang sedang diproses dan 1 frame antre per kamera. Kalau tertinggal, frame lama dibuang supaya tampilan tetap terbaru.

## Hasil uji simulasi (lewat URL publik, dari Wi-Fi kampus)

Run `results/e2e-20261124-091446.json`, 90 detik. sim-3 dibatasi 1,5 Mbps untuk meniru jaringan lambat:

| Kamera | Mode | Hasil di akhir | Latensi server p50 / p95 |
|---|---|---|---|
| sim-1 | Manual 3 fps | 3 fps diterima dan dideteksi | 121 / 180 ms |
| sim-2 | Auto, maks. 10 | naik 6 → 10 fps dalam ±13 detik, bertahan ±10 fps | 118 / 175 ms |
| sim-3 | Auto, link 1,5 Mbps | turun dan bertahan 3,5–4,5 fps (kapasitas link ±4,3 fps) | 119 / 181 ms |

CPU sandbox ±24% untuk total ±17 fps. Tidak ada error JavaScript di halaman. Gambar: `results/e2e-20261124-091446-*.png` dan `results/viewer-people.png` (contoh kotak orang).

Latensi di tabel hanya waktu di server (terima → hasil deteksi). Waktu bolak-balik (RTT) laptop ↔ sandbox (server AWS, IP 54.188.139.218) terukur ±226 ms dari Wi-Fi kampus, jadi perkiraan jeda gambar di web dari kejadian ±0,4–0,6 detik. Jeda ini belum diukur langsung.

## Deploy ulang dan restart

```sh
bash deploy/sbx_deploy.sh          # unggah kode, pasang paket bila perlu, restart server, tulis deploy/public_url.txt
bash deploy/sbx_restart.sh         # restart server saja (misalnya setelah sandbox berhenti)
sbx --cloud ttl yolo-stream        # cek sisa waktu; perpanjang: sbx --cloud ttl +2h yolo-stream
```

Sandbox dibuat dengan TTL 4 jam dan berhenti (bukan dihapus) saat habis. Perpanjangan maksimal 24 jam sejak dibuat. Setelah sandbox berhenti, server ikut mati, jadi jalankan `deploy/sbx_restart.sh`. URL bergantung pada ID sandbox; apakah URL tetap sama setelah sandbox berhenti lalu jalan lagi belum diuji.

Membuat sandbox dari awal:

```sh
sbx --cloud create --name yolo-stream --cpus 16 --memory 32g --platform linux/amd64 --ttl 4h --on-timeout stop \
  --allow-network pypi.org:443 --allow-network files.pythonhosted.org:443 \
  --allow-network download.pytorch.org:443 --allow-network download-r2.pytorch.org:443 \
  --allow-network github.com:443 --allow-network objects.githubusercontent.com:443 \
  --allow-network release-assets.githubusercontent.com:443 shell
bash deploy/sbx_deploy.sh
```

Kalau sandbox dibuat ulang, URL berubah: jalankan lagi `tools/esp_config.py PORT` di tiap board (URL baru diambil dari `deploy/public_url.txt`).

## Firmware

- PlatformIO, `firmware/`: `pio run -d firmware -t upload --upload-port /dev/ttyACMx`.
- Board: ESP32-S3 rev 0.2, flash 16 MB, PSRAM 8 MB octal, USB-serial CH343. Pin kamera ESP32-S3-EYE/Freenove (firmware lama juga dibangun untuk board Freenove ESP32-S3 WROOM).
- Protokol: pesan teks `hello` dan `stats` (tiap 2 detik), pesan biner = header 16 byte (`FRM1`, nomor urut, waktu ambil, lebar, tinggi) + JPEG. Server membalas `config` berisi fps, resolusi, dan kualitas.
- TLS diverifikasi dengan root CA Amazon Root CA 1, Starfield Services Root G2, dan ISRG Root X1 (`firmware/include/root_ca.h`).
- Perintah serial 115200: `show`, `status`, `set ssid|pass|url|token|id NILAI`, `reboot`, `factory`.
- **Cadangan firmware lama** (ESP-NOW gateway + 2 node): `firmware/backup/flash-0-4MB-<mac>.bin`, berisi 4 MB pertama flash (bootloader, partisi, NVS, app0 yang aktif). Mengembalikan: `esptool --port PORT write-flash 0x0 firmware/backup/flash-0-4MB-<mac>.bin`. Kode sumber firmware lama tidak ditemukan di laptop ini.

## Batasan

- Belum diuji dengan board asli; ukuran frame OV5640 dan kecepatan upload Wi-Fi yang dipakai belum diketahui.
- Penentuan APD lengkap/tidak masih sederhana: helm dihitung milik orang kalau titik tengahnya di 35% atas kotak orang, rompi kalau di 20–80% tinggi kotak. Belum memakai logika lengkap `detection_filters.py` dari repo lama, dan belum ada alarm/WhatsApp.
- Akurasi `best.pt` untuk helm/rompi belum diuji; contoh frame tidak memuat helm atau rompi.
- Web dilindungi password dan kamera dilindungi token, tetapi URL-nya publik.

---

## Uji kapasitas (tahap sebelumnya)

Tujuan: memastikan sandbox **xl** (16 vCPU, 32 GiB, tanpa GPU) sanggup mendeteksi gambar dari 3 kamera sekaligus. Kamera disimulasikan di dalam sandbox, jadi jaringan tidak ikut diukur.

- Mesin: AMD EPYC 16 vCPU (KVM, hanya AVX2), 31,4 GiB RAM, Debian 13, Python 3.12.16; torch 2.15.0+cpu, ultralytics 8.4.46, openvino 2026.4.1.
- Per frame sama seperti `ServiceAPDBackend.py` di [sitaurs/pbl-ppe](https://github.com/sitaurs/pbl-ppe): decode JPEG 640×480, `best.pt` (conf 0,40), `yolov8n.pt` kelas orang (conf 0,60), input 640.
- Worker berupa proses terpisah, masing-masing dikunci ke vCPU-nya sendiri.

| fps per kamera (3 kamera) | PyTorch | OpenVINO |
|---|---|---|
| 10 | semua diproses, p95 174 ms, CPU 53% | semua diproses, p95 141 ms, CPU 47% |
| 15 | semua diproses, p95 199 ms, CPU 87% | semua diproses, p95 160 ms, CPU 71% |
| 18 | semua diproses, p95 186 ms, CPU 97% | semua diproses, p95 176 ms, CPU 88% |
| 20 | kewalahan: 17,2 fps, 14% dibuang | 19,8 fps, 0,9% dibuang, CPU 98% (batas) |

| Throughput maksimum | Total fps | Per kamera (÷3) |
|---|---|---|
| pt, 2 model, 8×2 | 54,9–56,9 | 18,3–19,0 |
| ov, 2 model, 8×2 | 63,1–63,4 | 21,0–21,1 |
| ov, 2 model, 16×1 | 79,5 | 26,5 |
| ov, `best.pt` saja, 8×2 | 125,5 | 41,8 |
| ov, 2 model, input 416, 8×2 | 124,2 | 41,4 |

Kesimpulan: sanggup 3 kamera × 18 fps (dua backend), 2–5 fps per kamera hanya ±10–25% CPU. Detail dan cara menjalankan ulang: `bench/capacity.py suite`; hasil mentah `results/suite-20261124-004117.json`, `results/extra.log`, `results/check-640.json`.

## Berkas

- `server/`: `app.py` (WebSocket kamera/viewer, kontrol fps, login), `detector.py` (worker YOLO), `apd.py` (pencocokan helm/rompi ke orang), `static/` (web).
- `firmware/`: firmware ESP32-S3-CAM, `backup/` cadangan firmware lama.
- `tools/`: `esp_config.py` (atur board lewat USB; membuka port serial me-reset board), `set_camera.py` (ubah pengaturan kamera dan pantau angka dari terminal), `net_test.py` (ukur upload Wi-Fi board di jaringan lokal, port 5001), `fake_camera.py` (kamera simulasi), `e2e_test.py` (uji ujung ke ujung dengan Chrome).
- `deploy/`: `sbx_deploy.sh`, `sbx_restart.sh`, `public_url.txt`, `secrets.env` (rahasia, dibuat otomatis).
- `bench/`: uji kapasitas. `models/`: `best.pt` (dari repo lama, sha256 `f26aae99…`) dan `yolov8n.pt` (Ultralytics v8.3.0). `samples/`: frame contoh. `results/`: hasil uji.

## Firmware 2.x + Edge Gateway protokol 2 (27 Nov 2026)

- Node: `firmware/` FW 2.0.3 (multi Wi-Fi, portal setup, tombol GPIO21, OLED 5 ukuran font 0..4 dengan gulir otomatis, alarm per node, heartbeat, watchdog, OTA + rollback, safe mode).
- **FW 2.1.0 (2 Des 2026, terpasang di ketiga node)**:
  - Setelan sensor dari SGSM (Pre & post-processing → Kamera & sensor), untuk OV2640 dan OV5640: anti-kedip `50|60|auto|off`, kecerahan, batas gain (`default` = nilai driver), mode redup, white balance, koreksi lensa. Gateway menyimpannya sebagai `desired.sensor` dan mengirim ulang saat node tersambung.
  - Node melaporkan nilai yang benar-benar dibaca balik dari sensor (`applied` di `/api/nodes`, tampil di SGSM). OV2640: kecerahan dibatasi −2..2, langkah banding (BD50) ditulis 168 untuk XCLK 20 MHz (tabel driver dihitung untuk 24 MHz). OV5640: batas gain ditulis mentah (1/16), 64x maksimal; bawaan driver ternyata sudah 50 Hz manual.
  - Alarm `start` membawa `cycle`: node mengingat 8 insiden terakhir dan menolak bunyi yang sudah terjadi (`ack.result` = `started|already_active|muted|disabled|duplicate`). Event mute membawa `incident` + `cmd_id`; `/stats` punya `mute_incident`.
  - Uji: `python3 tools/fw21_sensor_test.py` (setelan sensor lewat SGSM sampai ke sensor). Cadangan 2.0.3: `backup/fw-2.0.3/`.
- **FW 2.1.1 (2 Des 2026, ketiga node)**: nyala/mati relay buzzer bisa 10–3000 ms (dulu 100–3000; `off_ms` 0 = bunyi terus). 10 ms = periode task relay. SGSM memberi peringatan di bawah 100 ms karena relay mekanis bisa tidak mengikuti dan lebih cepat aus. Cadangan 2.1.0: `backup/fw-2.0.3/firmware-2.1.0.bin`.
- Gateway STB: `relay/relay.py` (mode roboflow) + `relay/nodes.py` + `relay/publisher.py` di `/opt/relay` (cadangan `*.bak-v1-*`). Uji tanpa kamera: `python3 /opt/relay/gw_selftest.py` di STB.
- Token per node = HMAC-SHA256(`NODE_SECRET`, MAC). `NODE_SECRET` ada di `deploy/secrets.env` dan `/opt/relay/relay.env` (jangan dicetak). Token lama `RELAY_CAMERA_TOKEN` masih diterima.
- Provisioning USB: `tools/esp_config.py PORT --id cam-3 --ssid A --password a --ssid B --password b --url ws://armbian.local:8081/ws/camera` (SSID pertama = prioritas tertinggi; token dihitung otomatis).
- OTA lewat Wi-Fi: `tools/node_ota.py <ip> <mac>`. Image baru dikonfirmasi saat dapat `welcome` dari gateway; tanpa gateway 120 s → rollback (teruji).
- API uji (hanya dari STB, 127.0.0.1:8081): `GET /api/nodes`, `POST /api/nodes/<id|MAC>/desired` `{"alarm":{"dur_s":5},"oled":{"font":1}}`, `/alarm` `{"action":"start|stop|mute","incident":"x"}`, `/cmd` `{"action":"restart"}`. "sent" belum berarti diterima; lihat `ack` di `/api/nodes`.
- mDNS `_safeguard._tcp` diumumkan avahi (`/etc/avahi/services/safeguard.service` = `relay/safeguard.service.xml`).
- Publisher: `PUBLISH_MODE=cfr` (default, 15 fps dengan ulangan) atau `vfr` (frame unik saja). Ledger frame per kamera di `/api/ledger?cam=cam-3&since=<unix>`; untuk uji `PUBLISH_LEDGER_DIR` / `PUBLISH_RECORD_DIR` (rekaman JPEG ±150 KB/s, jangan dibiarkan nyala).
- Job Roboflow dari STB: `set -a; . /opt/relay/roboflow.env; set +a; python3 /opt/relay/rf_live.py jobs|stop ID|run --cam cam-3 --seconds 180 --out DIR` (job selalu di-cancel di akhir). Analisis: `tools/p0_analyze.py DIR`. Hasil Fase 0: `docs/handoff/RENCANA_DECISION_ENGINE.md` bagian 12.
- Kode frame: `PUBLISH_FRAMECODE=1` menambah strip barcode 48 px (video 640×528; label `F<seq>`/`R<seq>`/`N<n>`), dibaca workflow inline `relay/workflow-framecode.json` (`rf_live.py run ... --spec /opt/relay/workflow-framecode.json`). Font `relay/fonts/` (OFL) harus ikut di `/opt/relay/fonts/`. Cek hasil: `tools/p0_code.py DIR`. Belum aktif di produksi.

## Edge mode: node → STB → sbx (28 Nov 2026, aktif)

- STB `RELAY_MODE=edge`: gateway melayani node (protokol 2) dan meneruskan frame lewat satu link wss per kamera ke server sbx (`relay/inference.py`, `SBX_URL`/`SBX_TOKEN` di `/opt/relay/relay.env`). Server membalas `result`/`skip` per `seq` kamera. Hasil untuk engine: `GET /api/results?cam=cam-3&since=<unix>` (localhost STB). Uji tanpa kamera: `python3 /opt/relay/edge_selftest.py`.
- Sandbox: `safeguard-infer-1` (xl, 16 vCPU / 32 GiB, TTL 23 jam lalu stop). Deploy: `bash deploy/sbx_deploy.sh safeguard-infer-1` (menolak nama di luar `safeguard-*`/`yolo-stream*`). Admin model: `SBX_ADMIN_TOKEN` di `deploy/secrets.env`; `GET /api/admin/models`, `POST /api/admin/profile {"camera":"*"|"cam-3","profile":"v3"|"v1"|"pbl"|null}`.
- Profil model (`server/detector.py`, semua dimuat di tiap worker, ganti tanpa reload): `v3` = `models/v3.pt` (pbl26-mralb/3, default), `v1` = `models/v1.pt` (pbl26-mralb/1), `pbl` = `best.pt` + `yolov8n.pt` (repo sitaurs/pbl-ppe). Ultralytics 8.4.55, OpenVINO, conf dasar 0,25 (engine yang menyaring).
- Benchmark di sbx (3 kamera palsu, 15 fps target, `bench/profile_bench.py`): `v3` 8 worker × 2 thread, CAPACITY_TARGET 0,9 → 3 × 15,0 fps, latensi server p50 149 / p95 178 ms, CPU 82 %; `pbl` 3 × 15,0 fps, p50 119 ms, CPU 70 %. 16 × 1 thread lebih buruk (11,3 fps, p50 284 ms).
- cam-3 nyata (60 s, adegan kosong): 13,4 hasil/s, 23 skip "busy" (2,8 %), 0 seq dobel, 0 seq hilang; frame tiba di STB → hasil kembali p50 391 / p95 415 / maks 759 ms (server 166 ms, sisanya jaringan ke AS). Beban STB: relay ±8 % CPU, load 0,7 (jalur Roboflow: ±125 % per encoder).

## SGSM (SafeGuard Management System) M0 — 28 Nov 2026

- Konsol developer di STB: `https://192.168.2.105:8443` (atau `https://armbian.local:8443`). Sertifikat self-signed, jadi browser memberi peringatan sekali. Tertutup dari Wi-Fi STB-CAM (10.42.0.0/24).
- Kode `sgsm/` → `/opt/sgsm`, service `sgsm` (systemd). Setelan `/opt/sgsm/sgsm.env` (600, contoh `sgsm/sgsm.env.example`), database `/opt/sgsm/sgsm.db`.
- Halaman yang sudah ada:
  - Dashboard: peringatan, STB, sbx, tabel node.
  - Node: setelan desired/reported, tes alarm, stop, mute, restart.
  - Inferensi & Model: jeda/aktifkan link STB→sbx; profil global/per kamera saat link aktif.
  - Pre & post-processing (`#pemrosesan`): semua setelan dari kamera sampai buzzer, global atau per kamera, preset, riwayat + kembalikan, dan simulasi filter waktu yang memakai kode engine (`engine/temporal.py` → `/opt/engine`). Setelan deteksi dan frame dikirim ke sbx dan disinkronkan tiap 5 detik. Nilai efektif untuk engine: `/opt/sgsm/pipeline.json`. Rincian: `docs/handoff/ARSITEKTUR_DECISION_ENGINE.md` bagian 8–10. Uji filter: `python3 /opt/engine/temporal_selftest.py`.
  - STB: sistem, jaringan, service, log yang sudah disaring, restart (owner).
  - Audit.
  - Akun: ganti password; owner bisa menambah pengguna.
- Tambah/ganti pengguna: `printf '%s\n' "$P" | ssh root@STB 'cd /opt/sgsm && set -a && . ./sgsm.env && set +a && python3 app.py adduser NAMA owner|developer'`.
- Uji: `python3 /opt/sgsm/selftest.py` (login, CSRF, peran, audit, proxy relay, jeda link, rate limit, tanpa bocor rahasia).
- Belum ada:
  - kendali sandbox (buat/stop/rotasi) dengan Docker PAT;
  - mode auto;
  - pengaturan jaringan STB/node;
  - script;
  - OTA bertahap.
- Decision engine: `engine/` → `/opt/engine`, service `safeguard-engine` (`engine/safeguard-engine.service`). Membaca hasil dari gateway, memutuskan insiden, mengirim buzzer lewat gateway, insiden di `/opt/engine/engine.db`, rekaman sesi di `/opt/engine/sessions/`. Tampil di SGSM → Insiden & APD. Uji: `python3 /opt/engine/engine_selftest.py`. Uji kering tanpa buzzer: `Environment=ENGINE_ALARMS=0` di unit, atau matikan alarm node di SGSM → Node. Rincian: `docs/handoff/ARSITEKTUR_DECISION_ENGINE.md` bagian 11–12.
- Link inferensi: jeda/aktifkan dari SGSM → Inferensi & Model. Saat dijeda (`SBX_URL_PAUSED` di relay.env) STB tidak menghubungi sandbox sama sekali.


## SGSM: preview live dari STB (6 Desember 2026)

Buka `https://192.168.2.100:8443/#preview/cam-2` dari LAN dan masuk dengan
akun SGSM yang sudah ada. Menu **Preview live STB** juga tersedia di sidebar,
serta tautan dari halaman Kamera & jalur frame. Pilih kamera, jeda/lanjutkan
preview, dan lihat FPS yang diterima STB, FPS yang ditampilkan, waktu terima,
dan usia frame. Frame lebih dari2detik ditandai terhenti. Gambar terakhir dapat
masih terlihat ketika kamera terputus; status dan usia tetap menunjukkan kondisi.

Relay menyimpan satu JPEG terbaru per koneksi kamera di RAM. Endpoint relay
`/api/preview/{camera}` hanya menerima loopback. SGSM meneruskannya melalui
endpoint bernama sama yang memerlukan sesi login, tanpa membuka koneksi baru
ke kamera atau sandbox. Header ETag mencegah transfer ulang JPEG yang sama;
waktu/usia frame tetap tersedia pada304. Halaman menampilkan maksimal15fps,
menghentikan polling saat dijeda, tab tersembunyi, logout, atau pindah halaman.
Preview bekerja saat inferensi dijeda dan tidak menambahkan kotak deteksi.

Verifikasi: sgsm/selftest.py (auth, proxy JPEG terpotong menjadi beberapa chunk,
ETag304, kamera offline/belum ada frame), relay/preview_selftest.py (cacheFRM1,
input tidak valid, usia, ETag, disconnect, loopback), dan
 tools/test_sgsm_preview_ui.py dengan tools/sgsm_dev.py (decode canvas,
pause/resume, stale frame, ganti kamera, mobile, cleanup, tanpa errorJS).
Gambar pengujian lokal berlabel fixture; bukan bukti frame kamera asli.
Pemeriksaan produksi SGSM menghasilkan401 tanpa sesi dan200 image/jpeg dengan
sesi sementara yang kemudian dicabut. JPEG asli diterima dari relay STB.

Firmware SGSM/PBL2.1.8 pada cam-2 menerapkan GPIO_DRIVE_CAP_0 pada XCLKGPIO15
setiap init/reinit khususS3, dengan readback pada hello/stats/status.
Frekuensi awal tetap20MHz. Keberhasilan sebagian di template HTTP tidak
menjamin WebSocket SGSM lancar: uji awal melalui Server masih menunjukkan
pengiriman lambat dan reconnect. Hasil mentah: results/cam2-sgsm-20261206/.


## Penerangan khusus OV2640 di STB (6 Desember 2026)

Di gateway mode edge/roboflow, sensor yang hello-nya menyebut OV2640 mendapat
profil ov2640-shadow-v1 sebelum preview dan jalur inferensi/publisher. Sensor
lain, termasuk OV5640, melewati jalur ini tanpa decode/reencode. Pemilihan
berdasarkan sensor, bukan nama cam-3. Firmware dan setelan exposure kamera
 tidak diubah. Preview Asli/Hasil STB hanya mengubah tampilan pembanding;
jalur YOLO tetap memakai JPEG hasil STB ketika link inferensi diaktifkan.

Algoritma: decode JPEG, pisahkan YCbCr, angkat luminansi bayangan memakai LUT
berbasis gamma0.65 dengan kekuatan0.9; koreksi berkurang halus pada Y160..240
sehingga highlight tidak terus diangkat. Y>=240 dan hitam murni dipertahankan.
Cb/Cr dan resolusi tetap, lalu encode JPEGquality85. Area yang sudah putih atau
hitam tanpa detail tidak dapat dipulihkan. Noise dalam bayangan juga dapat
lebih terlihat; tidak ada CLAHE, denoise, sharpen atau resize tambahan.

Pillow (Ubuntu python3-pil) diperlukan; deploy/hari_tes.sh memasangnya bila
belum tersedia dan mengirim modul baru image_enhance.py serta inference.py.
Pemrosesan dilakukan di satu worker thread, di luar event loop penerimaan.
Setiap koneksi hanya memiliki satu frame pending terbaru; frame pending lama
dilewati dengan catatan skip. FRM1 seq/capture timestamp/dimensi dipertahankan.
Waktu tiba asli di STB diteruskan ke inferensi agar latensi termasuk pengolahan.
Gagal decode/encode memakai frame asli dan menaikkan penghitung error.
OV2640_ENHANCE=0 pada environment relay menonaktifkan pemrosesan setelah restart.

`GET /stats` menampilkan image_processing.profile/frames/dropped/errors/
last_ms. Preview memberikan X-Frame-Processing dan X-Frame-Sensor; ?raw=1
mengambil JPEG asli dari pasangan frame yang sama, tanpa membuka stream kamera
baru. SGSM meneruskannya melalui sesi login. Menu preview memperlihatkan label
OV2640 · Terang STB dan tombol Lihat gambar asli / Lihat hasil STB.

Verifikasi: enhance_selftest.py (luminansi/highlight/dimensi, bypass OV5640,
headerFRM1, equality preview/uplink, antrean bounded, loop tidak diblokir,
fallback, cleanup), edge_selftest.py (piksel hasil melewati WebSocket inferensi
lokal dan preview identik, metadata tetap, seq/skip/reconnect), preview_selftest,
SGSM selftest ALL PASS, Playwright UI termasuk tombol pembanding. Uji lokal
memakai server inferensi palsu; sandbox/YOLO cloud tetap dijeda, tidak dibangunkan.
Benchmark STB pada JPEG640x480: mean34.89ms/frame. Setelah deploy,90 sampel1s:
receive FPS rata-rata15.02 (14.4–15.4), error pengolahan0, dua frame pending
terlewati saat awal; RSS relay maksimal40.7MiB. CPU relay rata-rata71.7% satu
inti (~17.9% kapasitas empat inti). Baseline20s terpisah14.4FPS; variasi ini
bukan bukti bahwa pemrosesan meningkatkan throughput.

Pasangan JPEG produksi dengan timestamp terima identik: luminansi rata-rata
63.90 menjadi95.61, ukuran tetap640x480. OV5640 byte-identical bypass diuji
lokal; cam-2 sedang offline saat pemeriksaan pasangan produksi. Hasil dan
perbandingan: results/ov2640-enhance-20261206/. Akurasi APD belum diukur ulang.

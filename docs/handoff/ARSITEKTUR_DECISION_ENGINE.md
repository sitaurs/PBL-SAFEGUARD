# SafeGuard Adaptive Decision Engine — Arsitektur

**Hybrid Deep Learning and Rule-Based System for Robust PPE Compliance Monitoring**

Versi 28 Nov 2026. Dasar: `RENCANA_DECISION_ENGINE.md` (bagian 4, 14, 15), koreksi GPT 28 Nov, dan keputusan Zamn (pembagian sbx/STB, 28 Nov).

Jalur inferensi utama adalah Docker Sandbox (sbx) dengan OpenVINO. Roboflow Cloud hanya cadangan.

## 0. Status saat dokumen ini ditulis

| Bagian | Status |
|---|---|
| Node ESP32-S3-CAM firmware 2.0.3, gateway STB (edge mode), server sbx (profil v3/v1/pbl), SGSM | Berjalan |
| Node aktif | Ketiga node firmware 2.1.0 sejak 2 Des 09:12 (sebelumnya 2.0.3): cam-1 OV5640 14,2 fps, cam-2 OV5640 12,1 fps, cam-3 OV2640 15 fps (Wi-Fi Server, 1 menit). Dugaan "cam-1 rusak hardware" tidak terbukti |
| NMS + conf minimal 0,25 di sbx | Berjalan, bisa diatur dari SGSM |
| P2 nilai ketajaman (blur) per orang di sbx | Berjalan sejak 28 Nov 17:53 (dikirim di setiap hasil sebagai `sharp`) |
| P4–P15 decision engine di STB (`safeguard-engine`) | **Berjalan sejak 28 Nov 18:32** dengan data cam-3 langsung (bagian 11). Tracking sementara di STB |
| Halaman SGSM "Pre & post-processing" dan "Insiden & APD" | Berjalan (bagian 8 dan 11) |
| P16 WhatsApp, ByteTrack di sbx, snapshot bukti | Belum |

## 1. Alur data

```
CAMERA ACQUISITION — node ESP32-S3-CAM (OV2640)
  sensor: auto exposure/gain/white balance, anti-banding 50 Hz (firmware 2.1)
  VGA 640x480, JPEG kualitas 12, 1–15 fps
  header FRM1: seq + capture_ms  (dibuat firmware node)
        |  WebSocket, protokol 2
        v
STB GATEWAY — flint-relay
  baca header 16 byte, catat waktu tiba (ledger), teruskan JPEG apa adanya
  kalau link sibuk: hanya frame terbaru yang dikirim, yang lama dicatat "skip"
        |  wss, 1 link per kamera
        v
DOCKER SANDBOX — xl, 16 vCPU (stateless worker)
  AI preprocessing : decode JPEG, letterbox 640, BGR->RGB, 0–1
  inferensi        : OpenVINO, profil v3 (YOLO11s) / v1 / pbl (YOLOv8n)
  P1 NMS (IoU 0,5) + conf minimal 0,25
  P2 cek blur/terang per orang          (rencana)
  P3 multi-object tracking              (rencana)
  -> result {seq, capture_ms, profile, w, h, objects, track_id, blur} atau skip {seq, why}
        |
        v
STB — ADAPTIVE DECISION ENGINE (semua state)
  P4–P16 (bagian 3)
        -> buzzer node, event log, SGSM, API aplikasi Android, WhatsApp (rencana)
```

## 2. Pembagian sbx dan STB

Patokan: bagian yang butuh piksel gambar atau library berat ditaruh di sbx. Bagian yang menyimpan status lebih lama dari beberapa detik ditaruh di STB, karena sandbox bisa berhenti kapan saja: masa aktif ±23 jam, rotasi jam 22, mati otomatis saat semua node offline, atau internet putus.

| Bagian | Tempat | Alasan |
|---|---|---|
| NMS, conf ≥0,25 | sbx | Bagian dari detektor |
| Cek blur/terang per orang | sbx | Butuh piksel. Variance of Laplacian terukur 1,7 ms per frame VGA (1 thread) |
| Multi-object tracking | sbx | numpy sudah ada, STB tidak terbebani. State tracker hanya ±3 s, jadi hilang saat sandbox restart tidak masalah (koneksi ulang ±10 s). Kalau ID sering tertukar, bisa naik ke tracker berbasis tampilan (butuh gambar) |
| Validasi hasil, conf per kelas, asosiasi APD, cek visibilitas | STB | Murah (angka kotak, bukan gambar). Ambang disetel dari SGSM, rekaman bisa diputar ulang dengan setelan baru tanpa sbx |
| Temporal filtering, hysteresis, FSM | STB | State per orang bertahan detik sampai menit |
| Insiden, buzzer, mute, gangguan kamera | STB | Wajib tetap jalan saat sbx atau internet mati. Perintah buzzer dan event mute memang lewat STB |

Catatan: jalur cadangan Roboflow punya tracker sendiri (`tracker_id`), jadi engine di STB tetap sama kalau provider diganti.

## 3. Daftar post-processing (urutan jalan)

**A. Post-processing deteksi (per frame)**

| No | Metode | Tempat | Fungsi | Status |
|---|---|---|---|---|
| P1 | Non-Maximum Suppression + conf minimal | sbx | Buang kotak dobel dan kotak sangat lemah (<0,25) | Berjalan |
| P2 | Blur check (variance of Laplacian) | sbx | Nilai ketajaman frame (lebar 320 px) dan per orang (tinggi 160 px). Gambar tidak diubah | Berjalan (nilai dihitung; dipakai P7 saat engine aktif) |
| P3 | Timestamp-aware Multi-Object Tracking | sbx | ID tetap per orang. Kandidat: ByteTrack dari library `trackers` (versi 2.6.0 menerima `timestamp=` di `update()` untuk fps tidak seragam). Hasil diurutkan dulu menurut `seq` karena 8 worker selesai tidak berurutan | Berjalan sementara di STB (tracker IoU, `engine/tracker.py`); ByteTrack di sbx belum final |
| P4 | Frame & result validation | STB | Hanya `seq` unik. `skip` = tidak dianalisis. Hasil >2 s dibuang dari keputusan | Berjalan (engine) |
| P5 | Class-specific confidence filtering | STB | Person <0,5 diabaikan. APD ≥0,45 = PRESENT, 0,35–0,45 = UNKNOWN | Berjalan |
| P6 | Spatial association | STB | Helm ke region kepala, vest ke region badan. IoA + Hungarian, satu helm untuk satu orang, pemilik tidak jelas = UNKNOWN | Berjalan |
| P7 | Visibility check | STB | Terlalu jauh, terpotong tepi, tertutup orang lain, atau kabur (P2) = UNKNOWN. Batas piksel diskalakan menurut ukuran frame | Berjalan (ambang blur masih 0 = mati) |

Hasil A per orang per APD: **PRESENT / MISSING / UNKNOWN** (klasifikasi dengan *reject option*).

**B. Temporal signal processing (PSD)**

| No | Metode | Fungsi | Status |
|---|---|---|---|
| P8 | Adaptive temporal filtering | Bucket 1 s: `r[k] = MISSING / (MISSING + PRESENT)`, UNKNOWN tidak dihitung. Lalu moving average FIR: helm 4 s (fps rendah 7 s), vest 3 s (6 s). Melanggar kalau ≥80 %. "Adaptive" = panjang jendela ikut mode fps | Berjalan |
| P9 | Hysteresis | Pulih hanya kalau ≥90 % PRESENT selama 2 s (fps rendah 5 s). Ini keputusan nonlinier, bukan bagian dari filter FIR | Berjalan |

**C. Keputusan, insiden, alarm**

| No | Metode | Fungsi | Status |
|---|---|---|---|
| P10 | Finite State Machine per orang × APD | `UNVERIFIED → COMPLIANT / SUSPECTED → VIOLATION → RECOVERING → RESOLVED` (+ EXITED) | Berjalan (keluar kamera = insiden ditahan 5–8 s) |
| P11 | Incident aggregation | Semua pelanggar di satu node = satu insiden | Berjalan |
| P12 | Event deduplication | ID berganti tidak membuka insiden baru. Jeda 5 s setelah insiden ditutup | Berjalan |
| P13 | Alarm repetition control | Buzzer 3 s, diulang tiap 30 s, maks. 2 per insiden. Firmware 2.1: `cmd_id` + `cycle`, perintah ulangan ditolak | Berjalan (firmware 2.1.0: bunyi yang sudah terjadi ditolak, teruji di cam-2) |
| P14 | Acknowledgement & recovery | Mute dari tombol node atau SGSM menghentikan buzzer insiden itu. Insiden ditutup → `alarm stop` | Berjalan |
| P15 | Heartbeat & watchdog (fault management) | Kamera STALE = "monitoring terganggu", tidak pernah dianggap aman | Sebagian: mode putus + insiden ditahan; kabar keluar menunggu P16 |
| P16 | Multi-stage escalation (WhatsApp lewat GOWA) | Notifikasi PIC bertahap | Rencana, menunggu backend |

Yang benar-benar menekan kesalahan deteksi AI: P1–P10. P11–P16 mencegah alarm dan notifikasi yang tidak perlu, tetapi tidak memperbaiki kesalahan deteksi.

## 4. Aturan yang wajib dipegang

| Kondisi | Perlakuan |
|---|---|
| Frame dilewati server (`skip`) | Tidak dianalisis, bukan aman |
| Hasil lebih dari 2 s (frame tiba di STB → hasil diterima) | Dibuang dari keputusan real-time, tetap dicatat |
| Frame dianalisis tanpa person | Pengamatan valid "tidak ada orang terdeteksi", bukan bukti zona kosong |
| Kotak hasil prediksi tracker (tanpa deteksi di frame itu) | Bukan bukti PRESENT atau MISSING |
| fps rendah (DEGRADED 1–4,9 fps) | Jendela filter diperpanjang. Riwayat tidak di-reset |
| Model diganti | Tracker di sbx di-reset, riwayat temporal di STB mulai dari nol, insiden terbuka tetap |
| Kamera restart (hello baru, `seq` mulai ulang) | Sesi baru |
| sbx restart / link putus | Kamera "inferensi offline". Insiden tetap terbuka dengan tanda "monitoring hilang". STALE >10 menit → ditutup "tidak terverifikasi" |
| Kamera offline | Tidak pernah menyelesaikan insiden secara otomatis |
| Jeda 5 s antarinsiden | Hanya membatasi pembukaan insiden/alarm baru. Deteksi tetap jalan dan dicatat |

## 5. Aturan buzzer

| Parameter | Ketentuan |
|---|---|
| Durasi | 3 s (setelan node) |
| Pengulangan | Tiap 30 s selama pelanggaran masih terkonfirmasi dengan bukti segar (≤3 s) |
| Maksimum | 2 kali per insiden |
| Tombol mute | Menghentikan buzzer insiden itu. Notifikasi tetap jalan |
| Pengelompokan | Per node (1 node = 1 area) |
| Perintah terkirim | Dikirim ulang tiap 2 s sampai `ack`, kedaluwarsa 10 s → node ditandai "alarm tidak terkirim" |
| Engine restart | Status alarm dimuat dari SQLite, siklus yang sudah berbunyi tidak diulang |
| Relay buzzer | Mekanis: on/off minimal 100 ms |

## 6. Kontribusi mata kuliah PBL

| Mata kuliah | Bagian |
|---|---|
| Artificial Intelligence | YOLO (v3/v1/pbl), multi-object tracking, spatial association, reject option (UNKNOWN), FSM aturan kepatuhan |
| PSD | Sampling tidak seragam (fps 1–15), binning/resampling 1 s, FIR moving average, hysteresis. Untuk analisis: respons frekuensi dan delay jendela, simulasi noise (label terbalik, burst, sampel hilang) |
| IoT / WSN | Node kamera, gateway STB, WebSocket dua arah, heartbeat/watchdog, alarm management, idempotent command |
| Pemrograman Mobile (Java) | Aplikasi Android untuk PIC: daftar insiden, status kamera, mute, setelan WhatsApp (lewat API STB) |

Kalman filter di dalam ByteTrack adalah bagian library, tidak diklaim sebagai kontribusi tim.

## 7. Belum final, ditentukan dari pengujian

- **Tracker (P3):** final setelah benchmark di sbx: CPU, tambahan latensi dari pengurutan `seq`, dan kestabilan ID pada 1/5/15 fps (uji E3, butuh orang).
- **Angka P5–P9** (conf 0,45; 4 s; 80 %; 90 %): titik awal, ditala dari rekaman tes.
- **Ambang blur (P2):** dari rekaman kamera dan ruangan sebenarnya.
- **Anti-banding 50 Hz:** dicek di bawah lampu lab. Nilai langkah banding di driver dihitung untuk clock 24 MHz, firmware memakai 20 MHz.
- **Bukti manfaat:** rekaman dan bobot YOLO yang sama dibandingkan dengan A (alarm langsung), B (timer biasa), C (adaptive filter). Metrik: alarm palsu per jam, pelanggaran terlewat, latensi alarm. Kalau C tidak lebih baik dari B, pakai B dan laporkan apa adanya.

## 8. Pengaturan pre & post-processing di SGSM (berjalan sejak 28 Nov 2026)

Halaman **SGSM → Kelola → Pre & post-processing** (`#pemrosesan`). Kode: `sgsm/pipeline.py` (daftar setelan, rentang, aturan antarsetelan, preset), `sgsm/app.py` (`/api/pipeline*`), `sgsm/static/js/pages/pemrosesan.js`.

**Prinsip**
- STB yang menentukan (control plane). Semua setelan disimpan di `sgsm.db`, global dengan nilai khusus per kamera.
- Setiap setelan menampilkan fungsi, nilai bawaan, rentang, dan kapan berlaku. Kalau ada batasan, alasannya ditulis di layar.
- Operator hanya melihat dan menjalankan simulasi. Developer/owner bisa mengubah. Setiap simpan masuk audit dan riwayat (15 terakhir, bisa dikembalikan).
- Ditolak dengan pesan jelas: nilai di luar rentang, setelan tetap, setelan global-only di level kamera, dan aturan antarsetelan (contoh: detik valid > panjang jendela, ambang melanggar + ambang pulih < 1,05 sehingga hysteresis hilang, fps kritis ≥ fps normal).

**Tampilan (dirombak 1 Des 2026, permintaan Zamn: versi pertama terlalu padat dan sulit diikuti)**
- Satu langkah per layar, urut seperti aliran data. Pre-processing: 1 Kamera & sensor, 2 Gambar untuk AI. Post-processing: 3 Hasil deteksi, 4 Penilaian APD per orang, 5 Konfirmasi waktu, 6 Alarm & buzzer. Alat: Uji setelan, Riwayat perubahan.
- Setiap langkah: satu-dua kalimat penjelasan, setelan utama saja, sisanya di "Pengaturan lanjutan". Istilah teknis untuk laporan dilipat di "Istilah untuk laporan", tidak tampil di setelan.
- Langkah 4 punya gambar area helm/rompi yang ikut berubah. Langkah 5 punya pilihan kepekaan (Normal / Cepat / Tahan alarm palsu) dan tabel Helm × Rompi, dengan persen, bukan pecahan.
- Semua perubahan terkumpul di satu bar bawah sampai "Simpan", termasuk preset.
- Sensor kamera tidak lagi khusus OV2640: SGSM menampilkan sensor yang dilaporkan node (OV2640 atau OV5640). Rentang "kecerahan otomatis" mengikuti sensor (driver esp32-camera: OV2640 −2..+2, OV5640 −5..+5).
- Kunci setelan tidak berubah, jadi data lama dan `pipeline.json` tetap terpakai. Yang hilang hanya dua entri informasi (`sbx.imgsz`, `sbx.letterbox`), yang sekarang ditampilkan sebagai teks di langkah 2.

**Kelompok dan kapan berlaku** (versi pertama; isi setelannya sama, letaknya sekarang mengikuti langkah di atas)

| Kelompok | Isi | Berlaku |
|---|---|---|
| Aliran frame (node) | Ukuran frame, kualitas JPEG, mode fps, fps | Sekarang, dikirim ke sbx (`/api/admin/camera`). Kosong = tidak diubah |
| Sensor OV2640 (node) | Anti-banding 50/60/auto/off, koreksi exposure, batas gain, AEC DSP, white balance, koreksi lensa | Disimpan, dipakai firmware 2.1 |
| Preprocessing AI & deteksi (sbx) | Input 640 dan letterbox (tetap, hanya informasi), conf minimal, NMS IoU, hitung ketajaman | Sekarang, dikirim ke sbx (`/api/admin/detect`), tanpa reload model |
| Tracking (sbx) | Lepas setelah (detik, normal/fps rendah), conf orang baru, frame konfirmasi, IoU minimal | Disimpan, dipakai saat tracker aktif |
| Post-processing deteksi (STB) | Umur hasil, conf orang/APD/ragu, skor pasangan, region kepala/badan, ukuran minimal, tepi, tertutup, ketajaman minimal | Disimpan, dipakai engine |
| Filter waktu + hysteresis (PSD) | Batas fps normal/kritis, foto valid per detik, bukti segar, jendela/detik valid/ambang/pulih untuk helm dan rompi | Disimpan, dipakai engine |
| Insiden & buzzer | Ulang tiap, maks. bunyi, jeda antarinsiden, kamera putus (kabar/tutup), kirim ulang/kedaluwarsa perintah | Disimpan, dipakai engine |

Preset (untuk conf APD dan filter waktu): **Standar** (nilai rencana), **Lebih sensitif**, **Tahan alarm palsu**. Bisa diterapkan global atau ke satu kamera.

**Sinkron ke sbx (desired vs reported)**
- Tiap 5 detik SGSM membandingkan setelan dengan yang dilaporkan sbx (`/api/admin/stats`). Kalau beda, dikirim ulang (paling cepat sekali per 15 detik per kamera). Setelah disimpan, langsung dikirim.
- Akibatnya sandbox yang dibuat ulang otomatis mendapat setelan yang sama. Perubahan dari halaman viewer sbx dikembalikan ke setelan SGSM, tetapi hanya untuk setelan frame yang sudah diisi di SGSM.
- Saat link dijeda, SGSM tidak menghubungi sandbox. Setelan dikirim saat link aktif lagi.

**File untuk engine:** `/opt/sgsm/pipeline.json` (ditulis atomik setiap simpan), berisi nilai efektif global dan per kamera. Engine membacanya saat berjalan.

**Simulasi filter (PSD)** di halaman yang sama memakai kode engine yang sama (`engine/temporal.py`, di STB `/opt/engine/`):
- Aliran PAKAI/TIDAK PAKAI buatan dengan salah deteksi yang disuntikkan berupa burst 1–3 frame (simulasi noise, P8).
- Skenario: lepas helm 30 detik, selalu pakai helm (uji alarm palsu), lepas helm 3 detik.
- Pilihan fps 0,5–15, persen salah deteksi, persen tidak bisa dinilai.
- Grafik `r[k]`, `y[k]`, ambang, pita status, dan kapan alarm aktif untuk metode A (langsung), B (timer biasa), C (filter adaptif).
- Angka yang belum disimpan ikut dipakai, jadi akibat setiap perubahan terlihat sebelum disimpan.

## 9. Hasil simulasi awal (data sintetis, 28 Nov 2026)

Bukan data kamera. Model kesalahan: burst 1–3 frame, 5 % tidak bisa dinilai, 20 pengulangan per baris (skenario lepas helm 30 detik + selalu pakai helm 3 menit).

| fps | Salah deteksi | A langsung: alarm palsu | B timer: terlewat / terlambat | C filter adaptif: palsu / terlewat / terlambat |
|---|---|---|---|---|
| 15 | 5 % | 1536 | 0/20, 7,1 dtk | 0 / 0 / 3,5 dtk |
| 15 | 10 % | 2802 | 4/20, 8,5 dtk | 0 / 0 / 3,5 dtk |
| 15 | 20 % | 5002 | 19/20, 24,3 dtk | 0 / 0 / 3,5 dtk |
| 5 | 10 % | 900 | 0/20, 6,4 dtk | 0 / 0 / 3,8 dtk |
| 1 | 10 % | 198 | 0/20, 8,4 dtk | 4 / 0 / 6,3 dtk |
| 1 | 20 % | 353 | 0/20, 8,3 dtk | 11 / 0 / 5,9 dtk |

Kesimpulan:
- Di 5–15 fps, C tidak menghasilkan alarm palsu dan tetap menemukan semua pelanggaran ±3,5 detik setelah helm dilepas. Timer biasa (B) makin lambat atau melewatkan pelanggaran saat salah deteksi naik, karena satu frame salah mereset timernya.
- **Di 1 fps, C masih memberi alarm palsu** (2,2–6,4 per jam pada salah deteksi 10–20 %). Jendela 8 detik dengan minimal 7 detik valid menurunkannya ke 0,4–1,1 per jam, dengan alarm 1 detik lebih lambat. Nilai bawaan dibiarkan 7/6 sampai uji nyata di 1 fps (model burst di simulasi ini pesimis). Kalau hasil uji mirip, ubah dari SGSM.
- Pelanggaran yang lebih singkat dari jendela (contoh: lepas helm 3 detik) memang tidak memicu alarm di C maupun B. Ini harga yang disengaja untuk menolak alarm palsu.

## 10. Riset untuk penyempurnaan (28 Nov 2026)

| Temuan | Sumber | Dipakai di SafeGuard |
|---|---|---|
| Alarm yang bagus harus butuh tindakan dan unik. Pengungkit utama melawan alarm palsu: *alarm delay* (kondisi harus bertahan sekian detik), *return delay* (meredam alarm yang bolak-balik), *deadband*, *re-alarm time*, dan *cutout* (alarm dimatikan saat kondisi tidak bermakna). Jenis alarm pengganggu: *chattering* (bolak-balik) dan *fleeting* (terlalu singkat) | [Emerson, Alarm Management Fundamentals (2026)](https://www.emersonautomationexperts.com/2026/control-safety-systems/alarm-management-fundamentals-configuring-ovation-points/), standar ANSI/ISA-18.2 dan IEC 62682 | Jendela konfirmasi = alarm delay. Jendela pulih = return delay. Hysteresis = deadband. Ulang 30 detik = re-alarm. Mode kritis/putus = cutout. Istilah ini dipakai di laporan |
| Sistem PPE lain memakai struktur yang sama: deteksi + tracking pekerja + asosiasi APD ke orang secara geometris + penyaringan bukti temporal + manajemen alert | [IJRASET, YOLOv9-e PPE compliance (2026)](https://www.ijraset.com/research-paper/an-integrated-yolov9-e-framework-for-ppe-compliance), [sistem PPE edge berbiaya rendah (ResearchGate)](https://www.researchgate.net/publication/374555598_Low-cost_system_for_real-time_verification_of_personal_protective_equipment_in_industrial_facilities_using_edge_computing_devices) | Menguatkan urutan P3–P13. Pembeda kita: jendela adaptif terhadap fps dan perbandingan A/B/C yang diukur |
| Pelanggaran berturut-turut dikelompokkan menjadi satu kejadian, dengan *grace period* yang bisa diatur | [IJARSCT Paper37761](https://www.ijarsct.co.in/Paper37761.pdf) | P11/P12 dan setelan "jeda sebelum insiden baru" |
| ByteTrack: `lost_track_buffer` dihitung dalam frame (satuan 30 fps), `track_activation_threshold` 0,5–0,9, `minimum_consecutive_frames` 2–3 menyaring orang yang muncul satu frame, `minimum_iou_threshold` 0,1–0,3. ByteTrack tidak memakai piksel gambar | [Roboflow trackers, ByteTrack](https://trackers.roboflow.com/latest/trackers/bytetrack/) | Setelan tracking di SGSM ditulis dalam detik (fps kita berubah-ubah), lalu dikonversi ke frame saat tracker dipasang |
| `trackers` 2.6.0 menerima `timestamp=` di `update()` untuk fps yang tidak tetap | [rilis 2.6.0](https://sourceforge.net/projects/trackers.mirror/files/2.6.0/), [PR #446](https://github.com/roboflow/trackers/pull/446) | Kandidat P3 tetap ByteTrack dengan waktu capture |
| Nilai variance of Laplacian bergantung pada ukuran gambar, isi, kontras dan kompresi, jadi tidak punya arti mutlak. Proyek blur detection menyamakan ukuran gambar dulu | [BlurDetection2](https://github.com/WillBrennan/BlurDetection2), [penjelasan blur detection](https://www.ventavid.com/glossary/blur-detection) | Frame diukur di lebar 320 px dan orang di tinggi 160 px. Ambang bawaan mati (0) sampai dikalibrasi per kamera. Terlihat langsung: ruangan kosong cam-3 bernilai 8,3 (sedikit tekstur) |
| Auto exposure OV2640 di fps rendah menyebabkan blur gerak. Exposure lebih pendek mengurangi blur saat cahaya cukup | [esp32-cam-demo issue #81](https://github.com/igrr/esp32-cam-demo/issues/81), [Tasmota: AE level −2..+2](https://github.com/arendst/Tasmota/discussions/23222) | Setelan "koreksi exposure" (−2..+2) dan "batas gain" di firmware 2.1, diuji bersama anti-banding |

Catatan: isi sumber diringkas dengan kata-kata sendiri.

## 11. Engine berjalan di STB (28 Nov 2026, 18:32)

Service `safeguard-engine` (systemd, `Restart=always`), kode `engine/` → `/opt/engine`:

| File | Isi |
|---|---|
| `service.py` | Tiap 0,5 s ambil hasil baru dari gateway (`/api/results`), keputusan per kamera, kirim perintah buzzer lewat gateway (diulang tiap 2 s sampai terkirim, kedaluwarsa 10 s), insiden di SQLite `/opt/engine/engine.db`, rekam sesi, API `127.0.0.1:8082` |
| `core.py` | P4 validasi (umur > 2 s, hasil terlambat, model diganti = riwayat direset), S0 mode kamera dengan hysteresis (normal / lambat / kritis / putus), P11–P13 insiden dan buzzer, mute |
| `tracker.py` | P3 sementara: tracker IoU berbasis waktu di STB (ByteTrack di sbx menyusul setelah benchmark) |
| `assoc.py` | P5–P7 per frame |
| `temporal.py` | P8–P10 (sama dengan simulasi di SGSM) |
| `replay.py` | Memutar ulang rekaman dengan setelan lain |
| `engine_selftest.py`, `temporal_selftest.py` | Uji (lulus di laptop dan STB) |

Terukur di STB (cam-3, 17–20 fps, ruangan kosong): engine 2,4 % dari satu core, RAM 32 MB.

**Keputusan yang diambil saat implementasi** (semua bisa diubah setelah uji):
- PRESENT tidak butuh cek visibilitas: APD yang cocok sudah jadi bukti. Cek visibilitas hanya untuk calon MISSING (yang memicu alarm).
- APD yang menempel region (IoA ≥ 0,3) tetapi skornya di bawah ambang dianggap UNKNOWN ("APD dekat tapi tidak cocok"), bukan MISSING. Sebabnya: rumus skor memuat conf, sehingga helm ber-conf rendah bisa tidak lolos ambang 0,65 dan salah dibaca sebagai "tidak pakai".
- Region kepala dinaikkan 10 % tinggi badan di atas kotak orang, karena helm sering menonjol di atas kotak orang.
- Pelanggar yang hilang dari kamera menahan insiden 5 s (fps rendah 8 s), supaya ID yang berganti tidak menutup lalu membuka insiden baru (buzzer dobel).
- Insiden ditutup kalau tidak ada pelanggar selama 1 s, lalu jeda 5 s. Kamera putus: insiden tetap terbuka ("monitoring hilang"), ditutup "tidak terverifikasi" setelah 10 menit.
- Engine restart saat insiden terbuka: insiden dilanjutkan dan jumlah bunyi yang sudah terjadi tidak diulang. Ada masa tunggu 12 s supaya filter melihat orangnya lagi.
- Mute terdeteksi dari status `muted` node (tombol atau "mute semua" di SGSM). Firmware 2.0.3 sendiri menolak `alarm start` untuk insiden yang sudah dibisukan.
- Lama bunyi per siklus cam-3 diubah dari 12 s ke 3 s (`dur_s`, keputusan Zamn), sudah dikonfirmasi node.

**Belum:** snapshot JPEG bukti insiden (gateway belum menyimpan JPEG per `seq`), notifikasi WhatsApp (P16), "kamera putus > 30 s" baru dicatat sebagai mode `stale` (belum dikirim ke mana pun), ByteTrack di sbx, firmware 2.1 (`cmd_id`/`cycle`).

**SGSM:** halaman **Insiden & APD** (`#insiden`, grup Pantau). Isinya per kamera: mode, fps, insiden terbuka (APD, pelanggar, jumlah bunyi, mute, kamera putus, alarm gagal), tabel orang (label helm/rompi, alasan "tidak bisa dinilai", status filter, nilai `y`, ketajaman), kejadian terakhir, riwayat insiden, dan tombol rekam sesi + unduh rekaman (developer/owner).

## 12. Daftar uji untuk kerja kelompok

Sebelum mulai: sandbox dan link sbx aktif, halaman Insiden & APD terbuka, cam-3 di VGA, mode auto 15 fps. Mulai rekaman baru untuk setiap skenario, dengan nama skenario sebagai nama sesi.

| # | Skenario | Yang dilihat |
|---|---|---|
| 1 | 1 orang lengkap (helm + rompi) berdiri 1,5 / 3 / 5 m, 1 menit | Tidak ada insiden. Label PAKAI. Di jarak berapa mulai "terlalu jauh" |
| 2 | Lepas helm 30 s, lalu pakai lagi | Insiden ±3–5 s, buzzer 3 s, bunyi ke-2 setelah 30 s kalau masih lepas, stop ±2 s setelah dipakai |
| 3 | Helm dipegang di tangan / ditaruh di meja | TIDAK PAKAI (helm tidak di region kepala) |
| 4 | Lepas rompi | Insiden rompi |
| 5 | 2 orang, 1 tanpa helm; lalu berdempetan / saling menutupi | 1 insiden, 1 pelanggar. Saat berdempetan: "tidak bisa dinilai", bukan alarm palsu |
| 6 | Keluar-masuk kamera tanpa helm | Insiden tetap satu, buzzer tidak dobel |
| 7 | Tekan tombol mute saat buzzer bunyi | Tidak ada bunyi ke-2, insiden tetap tercatat |
| 8 | Jalan cepat / menoleh / membungkuk | Nilai ketajaman (kolom Tajam) untuk kalibrasi `sharp_min` |
| 9 | fps manual 1 (SGSM → Pre & post-processing → Aliran frame) dan ulangi #2 | Mode "lambat", insiden ±7 s. Cek alarm palsu di #1 dengan 1 fps (simulasi memperkirakan 2–6 per jam) |
| 10 | Cabut daya node saat insiden | Mode "putus", insiden tetap terbuka (monitoring hilang), lanjut saat node kembali |

Setelah itu: unduh rekaman, lalu `python3 engine/replay.py FILE --quiet --set ...` untuk mencari angka yang paling sedikit alarm palsunya tanpa melewatkan pelanggaran.

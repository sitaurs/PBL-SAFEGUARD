# Rencana robust: SafeGuard APD Decision Engine (STB)

Versi 27 Nov 2026. Dasar: kode yang sudah jalan (firmware node 2.0.3, gateway protokol 2 di STB), audit GPT, jawaban Zamn, dokumentasi Roboflow Live Results dan `trackers`.

> **Arsitektur terbaru (28 Nov 2026): `ARSITEKTUR_DECISION_ENGINE.md`.** Inferensi di sbx, pembagian sbx/STB, daftar P1–P16 dengan status, setelan di SGSM, hasil simulasi dan riset. Bagian 4 dokumen ini tetap jadi rincian aturan S0–S9; bagian yang khusus Roboflow (frame ulangan, `executionGeneration`) tidak berlaku di jalur sbx.

## 1. Prinsip

1. **Bukti hanya dari frame kamera asli yang unik.** Frame ulangan dan NO SIGNAL bukan bukti.
2. **Tiga keadaan, bukan dua.** PRESENT, MISSING, UNKNOWN. UNKNOWN tidak pernah dihitung aman dan tidak pernah dihitung melanggar.
3. **Kehilangan bukti ≠ aman.** Kamera mati atau orang tak terlihat tidak menutup insiden; insiden ditutup hanya dengan bukti.
4. **Keputusan di STB, eksekusi di node.** Node tetap punya batas lokal (durasi buzzer maksimal), jadi buzzer tidak bisa menyala tanpa batas walau STB mati.
5. **Setiap perintah punya id, diulang sampai ada `ack`, dan kedaluwarsa.** Pengulangan tidak boleh membunyikan alarm dua kali.
6. **Semua keputusan bisa diputar ulang.** Engine memakai fungsi murni dengan input bercap waktu, jadi rekaman sesi nyata bisa diuji ulang offline (untuk tuning dan untuk laporan PBL, perbandingan M1–M5).
7. **Engine terpisah dari relay.** Bug di engine tidak boleh menghentikan streaming kamera.

## 2. Arsitektur

```
node ESP32-S3-CAM --WS--> relay.py (STB) --ffmpeg RTMPS--> Roboflow (YOLO11s + ByteTrack)
                            |  frame ledger                      |
                            |  (127.0.0.1 only)                  | Live Results WebSocket
                            v                                    v
                    safeguard-engine (STB, proses/systemd terpisah)
                      results client -> validasi frame -> tracking -> asosiasi
                      -> visibilitas -> voting -> FSM -> insiden -> alarm/notifikasi
                            |                     |
                 POST /api/nodes/<id>/alarm    SQLite (WAL) + snapshot bukti
                 (relay -> node, ack kembali)  outbox WhatsApp (nanti)
```

- `relay.py` tetap tipis: terima kamera, publisher, frame ledger, API lokal ke node (sudah ada).
- `safeguard-engine` (baru, `relay/decision/`): Python stdlib + aiohttp yang sudah terpasang. Tanpa scipy/numpy di tahap awal (asosiasi ≤10 orang cukup dengan Hungarian kecil versi Python murni).
- Keduanya service systemd dengan `Restart=always` dan `WatchdogSec` (sd_notify).

## 3. Fase 0: eksperimen dulu (penentu desain)

Masalah pokoknya: hasil Roboflow (`frameId`, `timestamp`) harus dipetakan ke frame kamera asli. Dokumentasi Roboflow tidak menjelaskan arti `frameId`. Jadi diuji dulu, tidak ditebak.

| Uji | Cara | Lulus kalau |
|---|---|---|
| E1: CFR + ledger | Publisher seperti sekarang (15 fps, ulang frame). Ledger mencatat tiap frame video ke-n: `seq` kamera / REPEAT / NO_SIGNAL. Job cam-3 ±3 menit. Rekam Live Results | `frameId` naik 1 per frame video, selisih `frameId − n` tetap (konstanta K) dan bisa ditentukan otomatis dari median beberapa detik pertama; jumlah `gap` kecil |
| E2: VFR tanpa ulangan | ffmpeg `-fps_mode passthrough` + cap waktu per frame, hanya frame unik yang dikirim; NO SIGNAL 1 fps saat basi; keyframe tiap 2 s (`-force_key_frames`) | Roboflow menerima stream; 1 hasil per frame unik; latensi tidak memburuk; ByteTrack tetap jalan |
| E3: Tracking pada 1 fps | Atur kamera ke 1 / 5 / 15 fps lewat `config` gateway; orang berjalan melintas | Catat jumlah ID switch per mode |
| E4: Rekaman sesi | Simpan JPEG unik + ledger + Live Results + log node ke laptop (STB disk ±900 MB) | Bisa diputar ulang offline |

Keputusan setelah Fase 0:
- E2 lulus → pakai VFR (paling bersih: tidak ada ulangan sama sekali, CPU encoder juga turun).
- E2 gagal, E1 lulus → pakai CFR + ledger (hasil dari frame REPEAT/NO_SIGNAL dibuang).
- Keduanya gagal → cadangan: kode frame (barcode kecil di strip bawah, dibaca blok barcode di workflow), atau inferensi per gambar lewat API Roboflow. Lebih berat; hanya kalau perlu.
- E3 banyak ID switch → tracking lokal di STB pakai `ByteTrackTracker` dari `trackers` dengan `timestamp` = waktu capture (perlu numpy).

Biaya: ±0,1 kredit per jam per stream. Semua uji Fase 0 ±0,1–0,2 kredit (saldo ±30).

## 4. Tahapan engine per kamera

### S0. Kesehatan stream (per kamera)

- FPS efektif = frame unik per detik (dari `seq` di ledger), jendela 5 s.
- Mode (pakai histeresis: masuk setelah 3 s, keluar setelah 5 s):

| Mode | Syarat | Perilaku |
|---|---|---|
| NORMAL | ≥5 fps | jendela voting normal |
| DEGRADED | 1–4,9 fps | jendela voting panjang |
| CRITICAL | <1 fps, masih ada frame | tidak membuka insiden baru; insiden lama tetap |
| STALE | tidak ada frame unik 3 s | tidak ada keputusan APD baru; kalau >30 s: notifikasi "gangguan monitoring" |

### S1. Validasi hasil

Buang hasil kalau:
- berasal dari frame REPEAT atau NO_SIGNAL;
- umurnya lebih dari 2 s, dihitung dari waktu frame diterima gateway sampai hasilnya diterima;
- urutannya mundur;
- `executionGeneration` berganti: job restart, jadi tracker di-reset dan K dihitung ulang.

Waktu yang dipakai engine adalah waktu terima frame di gateway, bukan waktu Roboflow. STB wajib tersinkron NTP; ini dicek di E1.

### S2. Tracking

- Yang dilacak hanya `person` (`tracker_id` dari Roboflow). Track tanpa id (`-1`) tetap dievaluasi per frame, tapi tidak membangun riwayat.
- Track baru valid setelah 2 frame unik. Track dianggap hilang setelah 3 s tanpa frame unik yang memuatnya (DEGRADED: 5 s).
- Kalau id berganti: riwayat orang mulai dari nol, tetapi **insiden kamera tetap terbuka**, jadi buzzer tidak berbunyi ulang karena ID switch.

### S3. Asosiasi APD ke orang (per frame)

- Region dari box orang, disesuaikan dengan potongan tubuh:
  - kepala = 0–25 % tinggi box (dilebarkan 10 % ke samping);
  - badan = 20–65 %;
  - kalau rasio box menunjukkan setengah badan (box pendek, bawahnya menyentuh tepi frame), region badan digeser.
- Skor = 0,5·IoA + 0,3·kedekatan pusat + 0,2·confidence.
- **Satu helm hanya untuk satu orang** (Hungarian, ≤10×10, Python murni). Pasangan dengan skor < 0,65 ditolak.
- Kalau dua orang selisih skornya < 0,15 untuk APD yang sama → UNKNOWN untuk keduanya.
- Helm yang dibawa tangan tidak masuk region kepala, jadi tidak dihitung dipakai.

### S4. Visibilitas → PRESENT / MISSING / UNKNOWN (per APD)

| Cek | Helm | Vest |
|---|---|---|
| person conf < 0,5 | UNKNOWN | UNKNOWN |
| tinggi orang < 120 px (terlalu jauh) | UNKNOWN | evaluasi kalau badan ≥40×40 px |
| region kepala < 24×24 px atau terpotong tepi atas (≤5 px) | UNKNOWN | evaluasi |
| region badan terpotong / < 40×40 px | evaluasi | UNKNOWN |
| region tertutup box orang lain > 30 % | UNKNOWN | UNKNOWN |
| APD cocok, conf ≥ 0,45 | PRESENT | PRESENT |
| APD cocok, conf 0,35–0,45 (bukti lemah) | UNKNOWN | UNKNOWN |
| tidak ada APD cocok, region terlihat | MISSING | MISSING |

Tahap 2, kalau false alarm masih tinggi: cek blur/terang pada crop JPEG asli. Ini hanya dijalankan untuk kandidat MISSING, dan JPEG di-decode di skala 1/4 supaya STB tidak berat.

### S5. Voting berbasis waktu, hanya frame unik

- Bucket 1 detik. Rasio bucket = MISSING / (MISSING + PRESENT); UNKNOWN hanya dihitung sebagai "bukti kurang".
- Bucket valid kalau punya minimal 2 pengamatan (NORMAL) atau 1 (DEGRADED).

| Parameter | Helm NORMAL | Helm DEGRADED | Vest NORMAL | Vest DEGRADED |
|---|---|---|---|---|
| jendela konfirmasi | 4 s | 7 s | 3 s | 6 s |
| bucket valid minimal | 4/4 | 6/7 | 3/3 | 5/6 |
| ambang melanggar | ≥80 % | ≥80 % | ≥80 % | ≥80 % |
| jendela pulih | 2 s | 5 s | 2 s | 5 s |
| ambang pulih | ≥90 % PRESENT | ≥90 % | ≥90 % | ≥90 % |

- Pengamatan terakhir harus mendukung keputusan.
- Riwayat tidak di-reset saat fps berubah; hanya panjang jendela yang ikut mode.
- Semua angka di atas adalah titik awal dan ditala dari rekaman E4.

### S6. FSM per orang × per APD

`UNVERIFIED → COMPLIANT | SUSPECTED → VIOLATION → RECOVERING → RESOLVED`

- Status observasi (VALID / UNKNOWN / LOST) dan status kamera disimpan terpisah dari status kepatuhan.
- Track hilang dengan status VIOLATION → **EXITED** hanya kalau kamera NORMAL/DEGRADED selama 5 s (DEGRADED 8 s) setelahnya dan tidak ada MISSING baru di dekat posisi terakhirnya. Kalau kamera STALE, tetap VIOLATION dengan observasi UNKNOWN.

### S7. Insiden per kamera (1 node = 1 area)

- Insiden dibuka saat orang pertama masuk VIOLATION. Pelanggar berikutnya digabung ke insiden yang sama.
- Satu orang tanpa helm dan tanpa vest dihitung 1 pelanggar dengan 2 jenis pelanggaran.
- Insiden ditutup kalau semua pelanggarnya RESOLVED atau EXITED. Insiden yang ditutup ditahan 5 s sebelum insiden baru boleh dibuka, supaya tidak berkedip.
- Kamera STALE: insiden tetap OPEN dengan tanda "monitoring hilang". Kalau STALE > 10 menit, insiden ditutup sebagai "tidak terverifikasi".
- Id insiden: `<cam>-<yyyymmddHHMMSS>-<n>` (maks. 32 karakter).
- Snapshot bukti: JPEG asli + box disimpan saat insiden dibuka dan saat eskalasi. Batas total 200 MB, yang terlama dihapus duluan.

### S8. Alarm manager (buzzer)

- Saat VIOLATION pertama: `alarm start` dengan `incident` + `cmd_id` unik + `cycle` (1, 2, ...).
- Durasi satu siklus = setelan node `dur_s` (per node, bisa diatur dari app).
- Pengulangan setiap `remind_s` selama masih melanggar dengan bukti segar (≤3 s), maksimal `max_cycles` per insiden. Ini setelan per node di gateway.
- Perintah dikirim ulang setiap 2 s sampai ada `ack`, kedaluwarsa setelah 10 s. Kalau kedaluwarsa, node ditandai "alarm tidak terkirim".
- Mute dari tombol (event `mute` dari node) → alarm insiden itu MUTED; tidak ada siklus buzzer lagi untuk insiden itu; WhatsApp tetap jalan.
- Insiden ditutup → `alarm stop` (idempotent).
- Engine restart → status alarm dimuat dari SQLite; siklus yang sudah dibunyikan tidak dibunyikan lagi.

### S9. Notifikasi (WhatsApp, setelah layanannya dipilih)

- Pola outbox: pesan ditulis dulu ke SQLite, worker terpisah yang mengirim. Ada retry dengan jeda bertahap dan dedup per (insiden, jenis pesan).
- Pemicu:
  - pelanggaran masih berlangsung 15 s sejak SUSPECTED (DEGRADED 20 s), dengan bukti segar;
  - pengingat tiap 5 menit kalau belum selesai;
  - pesan "selesai" saat insiden ditutup;
  - "gangguan monitoring" saat kamera STALE > 30 s, dan pesan pulih saat kamera kembali.
- Kalau pesan tertunda dan insiden sudah selesai saat terkirim, pesan dikirim sebagai laporan, bukan sebagai pelanggaran aktif.

## 5. Perubahan pendukung

### Firmware node 2.1

> 2 Des 2026: 2.1.0 terpasang di ketiga node. Poin 1–3 di bawah sudah ada, ditambah setelan sensor OV2640/OV5640 (lihat README). Poin tombol 80 ms belum, menunggu log uji.

- `alarm start` menerima `cmd_id`, `incident`, `cycle`. Node menyimpan 8 insiden terakhir beserta siklus yang sudah dibunyikan, jadi perintah ulangan atau yang terlambat tidak membunyikan lagi.
- `ack` melaporkan hasil sebenarnya: `started | already_active | muted | disabled | duplicate`.
- `event mute` membawa `incident` dan `cmd_id` terakhir (sudah sebagian).
- Tombol: tekanan saat relay berganti posisi (±50 ms) diabaikan, minimal tekanan 80 ms. Diputuskan setelah log `button` memastikan sumber "mute palsu".

### Gateway (relay.py / publisher.py)

- Frame ledger: setiap frame kamera disimpan bersama `seq`, `capture_ms`, ukuran gambar, waktu terima, dan nomor frame video (CFR) atau cap waktu (VFR). Engine membacanya lewat endpoint lokal 127.0.0.1.
- Mode publisher CFR/VFR dipilih lewat env (hasil Fase 0).
- `PUBLISH_STALE_S` diturunkan ke 3 s supaya Roboflow cepat melihat NO SIGNAL.
- systemd `WatchdogSec=30` untuk relay dan engine; `RuntimeWatchdogSec=20` (watchdog hardware STB).
- Job Roboflow tetap dimulai/dihentikan manual (karena kredit). Engine hanya mencari job yang sedang jalan lewat API dan mengikutinya (subscribe ulang, `after=seq`, ganti token, backoff 1→30 s). Ditambah tool CLI `tools/rf_jobs.py start|stop|status`.

## 6. Konfigurasi

- Satu file `/opt/relay/engine.json`, divalidasi saat start (tolak nilai di luar rentang), bisa ditimpa per kamera.
- Per node di gateway (sudah ada di `nodes.json`, ditambah): `remind_s`, `max_cycles`, nomor/grup PIC.

## 7. Pengujian

| Tingkat | Isi |
|---|---|
| Unit | Asosiasi (2 orang 1 helm, helm di tangan, orang terpotong), voting (15→1→15 fps, ulangan, UNKNOWN), FSM, dedup perintah |
| Replay | Rekaman E4 diputar ulang dengan konfigurasi M1–M5 → precision/recall event, false alarm per jam, latensi alarm, ID switch, unknown rate |
| Injeksi gangguan | fps kamera 1/5/15; Wi-Fi node putus; relay restart; engine restart saat alarm; Live Results putus/`gap`; job restart; perintah dobel/terlambat |
| Demo kelas | 5–10 orang, kamera 1,5–1,8 m, jarak 1,5–4 m (uji 5–6 m), skenario: lengkap, lepas helm, helm dipegang, lepas vest, saling tutup, keluar-masuk, mute, cabut daya kamera |

## 8. Anggaran sumber daya STB

- CPU sekarang: 3 encoder = 45–60 %. Mode VFR menurunkan beban ini kalau kamera < 15 fps. Engine Python diperkirakan ≤10 % (≤45 hasil/s, ≤10 orang); diukur di E1.
- RAM 794 MB: engine ≤60 MB.
- Disk: SQLite + snapshot dibatasi 250 MB; rekaman E4 langsung dipindah ke laptop.

## 9. Urutan kerja

| # | Pekerjaan | Gerbang |
|---|---|---|
| 1 | Ledger + pembaca Live Results + perekam sesi (tanpa keputusan) | E1/E2 jalan |
| 2 | Fase 0: E1, E2, E3, E4 (±0,2 kredit) | pilih CFR atau VFR, tracking Roboflow atau lokal |
| 3 | Engine S0–S6 + unit test + replay harness | replay rekaman E4 tanpa error |
| 4 | S7–S8 + firmware 2.1 (cmd_id, ack hasil) | uji injeksi gangguan lulus |
| 5 | Tuning ambang dari rekaman + demo kering 3 kamera | target false alarm dan latensi disepakati |
| 6 | S9 WhatsApp | setelah layanan dipilih |
| 7 | Watchdog systemd, laporan M1–M5 untuk PBL | — |

## 10. Keputusan terbuka (Zamn)

1. Lama satu siklus buzzer: 3 s (usulan GPT) atau 12 s (default node sekarang)? Default `remind_s` 30 s dan `max_cycles` 2 setuju?
2. Layanan WhatsApp (Fonnte / WAHA / Baileys / Business API) dan satu PIC untuk semua node atau per node?
3. Turunkan conf workflow Roboflow untuk helm (0,35 → mis. 0,25) supaya helm lemah tetap terlihat sebagai UNKNOWN, bukan MISSING? Diuji di E1.
4. Boleh menjalankan job Roboflow untuk Fase 0 (±0,2 kredit)?

## 11. Risiko yang diketahui

- Arti `frameId` Roboflow belum diketahui (diuji di Fase 0).
- cam-1 rusak hardware: demo 3 kamera butuh modul/board pengganti.
- FPS cam-3 di Wi-Fi Server turun ke 1,5–7 (27 Nov), sebab belum diketahui.
- Helm adalah kelas terlemah model: bergantung pada UNKNOWN + jendela helm yang lebih panjang; bisa menunda alarm.
- Saldo kredit Roboflow ±30: 3 stream ≈ 0,3 kredit/jam, jadi ±100 jam total.
- STB tidak bisa dihubungi saat rencana ini ditulis (SSH timeout), jadi NTP, sisa disk dan library belum dicek ulang.

## 12. Hasil Fase 0 (28 Nov 2026, cam-3, adegan kosong tanpa orang)

Data: `results/p0/e1` (CFR) dan `results/p0/e2` (VFR) di laptop. Isinya ledger publisher + semua pesan Live Results. Job E1 `OenCpAlFJ0hwcnFZ1Q6N` dan E2 `dOWCH1GAdPoElxhvB9Lw` sudah `cancelled`. Total job ±6 menit (±0,01 kredit).

| | E1 CFR (15 fps, ulang frame) | E2 VFR (frame unik saja) |
|---|---|---|
| Hasil diterima | 2609 dalam 181 s (14,6/s), 0 gap | 1854 dalam 181 s (10,2/s), 0 gap |
| Gambar dikirim STB | 15/s (71 % frame asli, 25 % ulangan, 4 % NO SIGNAL) | ±14/s, semuanya frame asli |
| Diambil Roboflow (`captured` / `dropped`) | 2741 / 65 | 2007 / 97 → ±26 % frame unik tidak dianalisis |
| `frameId` = nomor gambar + konstanta? | Tidak (offset bergeser, std ≥ 80 ms) | Tidak (frame dibuang sebelum diberi frameId) |
| `timestamp` Roboflow | jam server Roboflow, rapi tiap ±67 ms; jeda kamera tidak terlihat (tertutup ulangan) | datang bergerombol tiap ±250 ms; jeda kamera ≥0,4 s terlihat dengan offset ±200 ms dari waktu kirim STB |
| Hasil dari frame ulangan | ±20 % hasil (perkiraan), tidak bisa ditandai satu per satu | tidak ada (tidak pernah dikirim) |
| Latensi | hasil sampai STB 137 ms setelah `timestamp` (sangat stabil); kirim → hasil ≈ 0,34 s | sama |
| Catatan | — | percobaan pertama gagal di awal: `workflow inference failed: RuntimeError: Not found`, berhasil saat diulang |

Kesimpulan:
- `frameId` dan `timestamp` Roboflow **tidak bisa** memetakan hasil ke frame kamera secara pasti di kedua mode. Gerbang E1 dan E2 dari bagian 3 tidak lulus.
- CFR: ±20 % bukti berasal dari gambar ulangan dan tidak bisa dibuang. Saat kamera 1 fps, bagian ini menjadi ±93 %. **Tidak aman untuk voting.**
- VFR: dijamin tanpa ulangan. Waktunya perkiraan (±0,25 s), dan ±26 % frame dibuang Roboflow. Ini aman untuk voting per detik, tetapi snapshot bukti tidak bisa dipastikan frame yang mana.
- Job bisa gagal saat mulai, jadi engine perlu start ulang dengan backoff.
- Ada laporan JPEG rusak dari kamera di log ffmpeg (`[mjpeg] error y=59 x=16`). Gateway perlu memvalidasi JPEG sebelum dikirim.

Pilihan berikutnya:
- **A. Kode frame (direkomendasikan):** CFR + strip 40 px di bawah gambar berisi barcode `seq`. Workflow Roboflow ditambah blok Barcode Detection pada strip itu, sehingga setiap hasil membawa `seq` kamera yang pasti. Dengan itu:
  - ulangan dan NO SIGNAL dibuang dengan pasti;
  - waktu capture dan snapshot bukti tepat;
  - Roboflow mengambil ±97 % frame.

  Butuh perubahan workflow (versi baru) dan 1 uji ±3 menit.
- **B. VFR apa adanya:** tanpa ubah workflow, tapi dengan batasan di atas.
- C. Inferensi per gambar lewat API: tidak disarankan (biaya per panggilan, 45 panggilan/s).
- E3 (tracking) belum diuji karena tidak ada orang di depan kamera.

## 13. Opsi A diuji: kode frame (28 Nov 2026, E1b) — LULUS

Cara kerja:
- Relay menulis label ke EXIF setiap JPEG yang dikirim ke ffmpeg, tanpa encode ulang:
  - `F<seq>` = frame kamera asli;
  - `R<seq>` = ulangan;
  - `N<n>` = NO SIGNAL.
- ffmpeg menambah strip putih 48 px di bawah gambar (video menjadi 640×528) lalu menggambar label itu sebagai barcode Code 39 (`drawtext %{metadata}`, font Libre Barcode 39, lisensi OFL).
- Workflow yang dipakai adalah salinan inline (`relay/workflow-framecode.json`, dikirim lewat `workflowSpecification`), jadi workflow yang di-publish tidak diubah. Isinya workflow asli ditambah crop strip dan `roboflow_core/barcode_detector@v1`; output `frame_code` membawa `data` = label.
- Diaktifkan dengan `PUBLISH_FRAMECODE=1`. Saat ini masih mati di produksi dan akan dinyalakan bersama engine.

Hasil uji (job `G37XERwYpc9A9eynMuwl`, 181 s, sudah `cancelled`; data di `results/p0/e1b`):
- **Label terbaca di 2586 dari 2586 hasil (100 %)**, dan tidak ada label yang tidak cocok dengan ledger.
- Komposisi hasil: F 1364, R 1192, N 30. Ulangan dan NO SIGNAL terpisah dengan pasti.
- 1364 dari 1422 frame kamera unik dianalisis (96 %), tanpa duplikat dan tanpa urutan mundur.
- Latensi (khusus F): STB kirim → hasil kembali p50 520 ms, p95 540 ms, maks 929 ms. Frame tiba di STB → hasil p50 546 ms, p95 585 ms.
- Uji offline sebelumnya: 450 dari 450 label terbaca setelah H.264 900 kbit/s, di ffmpeg STB 6.1 maupun laptop 8.0.
- CPU: satu encoder 125 % dari satu core tanpa strip dan 129 % dengan strip, jadi biaya kode frame ±4 %.

Temuan baru yang penting:
- **Satu encoder ffmpeg dengan gambar kamera nyata memakai ±125 % dari satu core** (cam-3, 15 fps). Kalau 3 kamera jalan bersamaan, kebutuhannya ±375 % dari 400 % CPU STB. Benchmark lama (45–60 % total untuk 3 stream) memakai gambar uji yang ringan. Ini harus diuji dengan 3 kamera dan kemungkinan perlu dikurangi; pilihannya `-threads 1`, preset/bitrate, fps output 10, atau resolusi.

Keputusan desain yang mengikuti:
- Publisher tetap CFR + kode frame.
- Engine hanya menghitung hasil berlabel `F`, dan setiap `seq` hanya sekali. Hasil `R`/`N` atau tanpa label tidak dihitung sebagai bukti.
- Waktu bukti = `t_in` dari ledger, yaitu waktu frame tiba di STB, bukan `timestamp` Roboflow.
- Snapshot bukti diambil dari JPEG dengan `seq` itu.

## 14. Keputusan 28 Nov 2026: inferensi pindah ke sbx (Roboflow jadi cadangan)

Alasan:
- Di jalur Roboflow, STB harus meng-encode H.264, dan satu encoder makan ±125 % dari satu core. Dengan 3 kamera, STB hampir penuh.
- Di sbx, server menerima JPEG asli beserta `seq`, jadi identitas frame tersedia otomatis tanpa barcode.
- Tracker dan engine sepenuhnya kode sendiri.

Model (dicek dari checkpoint dan API Roboflow):
- `Downloads/weights.pt` = **pbl26-mralb/3**. Model yang sama dengan workflow Roboflow: dataset gabungan 3258 gambar, YOLO11s dari COCO, mAP50 93,96, mAP50-95 72,75, kelas `{0: helmet, 1: person, 2: vest}`, Ultralytics 8.4.55.
- `Downloads/weights (1).pt` = pbl26-mralb/1: dataset asli 1949 gambar, fine-tune dari v3, mAP50 97,44. Angka ini dihitung pada set validasi lain yang lebih kecil, jadi tidak bisa dibandingkan langsung dengan v3.

Arsitektur usulan:

```
node --WS protokol 2--> STB gateway (auth, desired, alarm, ledger, ENGINE + SQLite)
                          |  1 koneksi wss per kamera: FRM1 (seq, cap_ms) + JPEG, frame terbaru saja
                          v
                     sbx: server/ (aiohttp, OpenVINO, YOLO11s weights.pt, tracker per kamera
                          berbasis waktu capture) -> hasil per frame {cam, seq, boxes, track_id}
```

- **sbx tidak menyimpan state** selain tracker jangka pendek. Insiden, alarm, setelan, dan log tetap di STB, jadi sandbox yang dibuat ulang tiap 24 jam tidak menghapus apa pun.
- **Engine membaca hasil dengan `seq` yang pasti.** Ledger tetap mencatat waktu tiba di STB. Frame yang dilewati server (karena sibuk) tercatat sebagai "tidak dianalisis", bukan sebagai aman.
- **Kalau sbx mati:** kamera berstatus "inferensi offline", lalu dikirim notifikasi gangguan monitoring. Gateway terus mencoba sambung ulang dengan backoff.
- **Batas 24 jam:** dibuat tool `deploy/sbx_rotate.sh` yang membuat sandbox baru, men-deploy, mengecek `/health`, lalu memperbarui alamat upstream di STB. Sandbox lama baru dihentikan setelah yang baru sehat.
- Roboflow (source, workflow kode frame, `rf_live.py`) dibiarkan tanpa job, sebagai cadangan.

Langkah:

| # | Pekerjaan | Bukti selesai |
|---|---|---|
| 1 | Server sbx: satu model YOLO11s (OpenVINO), hasil per frame lengkap (`seq`, box, conf, class), tanpa model person terpisah | Benchmark di sbx: 3 kamera × 15 fps, p95 latensi, % CPU; pilih ukuran sandbox (large atau xl) |
| 2 | Tracker per kamera di sbx (`trackers` ByteTrack dengan `timestamp` = waktu capture) | Replay rekaman: ID switch per fps 1/5/15 |
| 3 | Gateway: link inferensi upstream per kamera (protokol node tetap 2) | Self-test + cam-3 nyata: hasil dengan `seq` kembali ke STB |
| 4 | Engine S0–S8 di STB (bagian 4), membaca hasil sbx | Unit test + replay + uji gangguan |
| 5 | `sbx_rotate.sh` | Rotasi tanpa kehilangan state, kamera tersambung lagi < 1 menit |

## 15. Kontribusi PSD (Praktikum PSD, LMS Polinema 2026/1): hanya yang memang dipakai

Materi praktikum:
- P2: Python untuk DSP
- P3: ADC, sampling, aliasing
- P4: operasi sinyal diskrit dan delay
- P5: konvolusi / LTI
- P6: Fourier / DFT
- P8: simulasi noise
- P9: filter digital FIR/IIR

Patokan memilih: sebuah materi hanya dimasukkan kalau engine tetap membutuhkannya walaupun tidak ada mata kuliah PSD.

### Dipakai saat sistem berjalan (bagian dari keputusan alarm)

| Materi | Bentuk di SafeGuard | Kenapa memang perlu |
|---|---|---|
| P3 Sampling | fps kamera = laju sampel waktu. `Ts` tidak seragam (1–15 fps; server sbx membuang frame saat sibuk). Laju sampel efektif dihitung dari `seq` unik | Tanpa ini, satu frame bisa terhitung berkali-kali, dan jendela berbasis jumlah frame berubah panjang saat fps turun |
| P4 Sinyal diskrit | Per orang per APD: `x[n] = 1` (MISSING), `0` (PRESENT), plus mask validitas `v[n]` untuk UNKNOWN (bukan 0, bukan 1) | Bentuk data masukan engine |
| P3/P5 Resampling | Rata-rata per bucket 1 s: `r[k] = Σ x[n]·v[n] / Σ v[n]`. Ini low-pass + decimation ke 1 Hz, jadi deretnya seragam lagi | Membuat bobot setiap detik sama, tidak peduli fps-nya |
| P5 Konvolusi + P9 FIR | Moving average `y[k] = (1/K)·Σ_{i=0}^{K-1} r[k−i]` = konvolusi dengan kernel persegi `h = [1/K, …]`. Lalu ambang (≥ 0,8 melanggar) dan histeresis (≥ 0,9 PRESENT untuk pulih). K = 3–4 bucket (normal) atau 6–7 (fps rendah) | Inilah mekanisme yang menekan salah deteksi sesaat helm/vest tanpa melatih ulang YOLO |

Catatan jujur: bagian yang berupa sistem LTI murni hanyalah moving average pada `r[k]` yang valid. Karena ada mask UNKNOWN, K yang adaptif, dan ambang/histeresis, sistem secara keseluruhan tidak LTI.

### Dipakai untuk analisis dan pengujian (tidak berjalan di runtime)

| Materi | Bentuk |
|---|---|
| P5/P6 Respons frekuensi | `H(e^jω)` moving average (Dirichlet/sinc) dan delay grup `(K−1)/2` bucket. Ini dasar memilih K: glitch 1 s teredam, tetapi alarm terlambat ±(K−1)/2 s |
| P8 Simulasi noise | Rekaman nyata diputar ulang dengan gangguan yang disuntikkan: label terbalik acak (impuls), kesalahan beruntun (burst), sampel hilang, frame dobel, noise Gaussian pada gambar. Dibandingkan pada 1, 5, 10, 15 fps |
| P2 Python | Notebook `.ipynb` dari data replay: grafik `x[n]`, `r[k]`, `y[k]`, ambang, alarm; parameter bisa diubah lalu dijalankan ulang saat demo |

Bukti manfaat: rekaman dan bobot YOLO yang sama dibandingkan dengan tiga metode:
- A: alarm langsung;
- B: timer biasa;
- C: adaptive moving average.

Yang diukur: alarm palsu per jam, kejadian terlewat, dan latensi alarm. Kalau C tidak lebih baik dari B, pakai B dan laporkan apa adanya.

### Bersyarat (hanya kalau masalahnya terbukti muncul)

- **Aliasing kedip lampu (P3):** lampu PLN 50 Hz berkedip 100 Hz. Kamera dengan rolling shutter bisa menampilkan garis horizontal. Penanganannya adalah setelan anti-banding 50 Hz pada sensor (exposure kelipatan 10 ms), hanya kalau garis terlihat di kelas.
- **Variance of Laplacian:** untuk cek visibilitas, hanya kalau gambar buram terbukti menyebabkan alarm palsu.

### Tidak dipakai (alasan)

- EMA/IIR di jalur keputusan: menambah delay dan tumpang tindih dengan moving average.
- Median filter: fungsinya sama dengan moving average.
- FFT pada data: tidak ada gangguan periodik yang perlu dicari.
- Blur/sharpen/CLAHE sebelum YOLO: bisa menghilangkan detail helm. Diuji hanya kalau perlu.
- Kalman filter: ada di dalam library tracker, bukan karya kita, jadi tidak diklaim.

Judul kontribusi PSD: **Adaptive Temporal Filtering (moving average FIR pada sampling tidak seragam) untuk reduksi alarm palsu pada monitoring APD berbasis YOLO dengan frame rate bervariasi.**

## 16. Status P1 (28 Nov 2026)

| Langkah | Status |
|---|---|
| 1. Server sbx dengan profil model + benchmark | **Selesai.** `v3`/`v1`/`pbl` dimuat bersamaan dan bisa diganti global/per kamera tanpa reload. xl: 3 × 15 fps untuk `v3` (p95 178 ms) dan `pbl` (p95 173 ms) |
| 2. Tracker per kamera | Belum. Perlu rekaman dengan orang (E3) |
| 3. Link gateway → sbx | **Selesai dan aktif.** cam-3 nyata: setiap `seq` dilaporkan tepat sekali; STB → hasil p50 391 ms, p95 415 ms |
| 4. Engine | Belum (berikutnya) |
| 5. Rotasi 24 jam | Belum (masuk SGSM P3) |

Bukti hasil per `seq` sudah benar: dari 827 frame dalam 60 s, 804 result dan 23 skip, tanpa ada yang dobel maupun hilang. Karena itu syarat dasar engine (bukti hanya dari frame unik) sekarang terpenuhi tanpa kode frame.

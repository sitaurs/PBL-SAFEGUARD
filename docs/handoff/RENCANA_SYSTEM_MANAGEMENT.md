# Rencana: SGSM (SafeGuard Management System) + Aplikasi Android + Backend Pengguna

Versi 28 Nov 2026 (revisi 2). Belum ada kode. Melengkapi `RENCANA_DECISION_ENGINE.md` (engine alarm; bagian 14: inferensi di sbx).

## 0. Keputusan yang sudah diambil

| Hal | Keputusan |
|---|---|
| Inferensi | sbx ukuran **xl** (16 vCPU / 32 GiB). Roboflow jadi cadangan dan pembanding |
| Model | Profil `v3` (weights.pt = pbl26-mralb/3) dan `pbl` (best.pt + yolov8n dari repo sitaurs/pbl-ppe), plus `v1`. Bisa dipilih **global maupun per kamera** |
| Kendali sbx | Dari STB dengan Docker PAT (izin Cloud Sandboxes). Pembatas di kode: hanya sandbox berawalan `safeguard-` |
| Kebijakan sbx | Mode **auto**: sbx menyala selama ada node online. Berhenti 15 menit setelah node terakhir offline. Dinyalakan otomatis saat ada node online lagi. Rotasi pada jam ke-22. Batas biaya harian bisa diatur (default mati, hanya peringatan) |
| Saldo | sbx ±$30 (+ akun teman ±$250). Roboflow ±30 kredit (+ teman ±50) |
| SGSM | Konsol web **teknis** untuk developer: STB, sbx, node, jaringan, preprocessing, model, script, Roboflow |
| Aplikasi Android (Java) | Untuk **pengguna**: PIC, penanggung jawab, mandor, kepala lab, dosen. Insiden, live, notifikasi, **setelan WhatsApp** |
| Default yang saya tetapkan (boleh diubah) | SGSM hanya bisa dibuka dari LAN (eth1) dan localhost; tertutup dari Wi-Fi STB-CAM. Peran SGSM: owner dan developer |

## 1. Gambaran sistem (3 aplikasi, 4 lapisan)

```
[Node ESP32-S3-CAM x3] --Wi-Fi, WS protokol 2--> [STB Edge Gateway]
     IoT/WSN                                       relay + engine + SGSM (web, LAN)
                                                     |  JPEG+seq / hasil      |  link keluar (TLS) + outbox
                                                     v                         v
                                     [sbx xl: inferensi YOLO]      [Backend pengguna (VPS)]
                                      preprocessing + model         API, DB, WhatsApp, push FCM
                                      + tracker, tanpa state                 |
                                                                             v
                                                              [Aplikasi Android Java]
                                                               PIC, mandor, dosen, ...
```

- **SGSM** (di STB): alat developer. Semua yang teknis bisa diatur di sini.
- **Backend pengguna** (VPS): pusat data untuk aplikasi.
  - Isinya akun, area, insiden dan riwayatnya, laporan, WhatsApp, dan push notifikasi.
  - STB **menyambung keluar** ke backend, jadi STB tidak perlu IP publik. Event dikirim lewat outbox (disimpan dulu kalau internet putus). Perintah dari aplikasi (mute, setelan alarm) turun lewat koneksi yang sama, dengan id, ack, dan kedaluwarsa.
- **Aplikasi Android** hanya bicara dengan backend, tidak pernah langsung ke STB atau sbx.

## 2. Peta ke 4 mata kuliah PBL

| Mata kuliah | Bagian sistem | Yang bisa diukur / dilaporkan |
|---|---|---|
| **IoT / WSN** | Firmware node 2.x, protokol 2 (heartbeat, ack, desired/reported), multi Wi-Fi, OTA + rollback, Edge Gateway STB, AP STB-CAM, link STB → backend | fps vs RSSI dan jarak, latensi node → STB → sbx → alarm, waktu reconnect, packet/frame loss, uptime, perbandingan topologi (router vs STB-CAM) |
| **Artificial Intelligence** | Model YOLO (v1/v3/pbl), tracker, decision engine (asosiasi APD, visibilitas, voting waktu, FSM) | mAP per model, presisi/recall **event**, alarm palsu per jam, ID switch, latensi alarm, M1–M5 |
| **Pemrograman Mobile (Java)** | Aplikasi Android SafeGuard | Fitur per peran, notifikasi real-time, live view, uji pengguna |
| **PSD (Pemrosesan Sinyal Digital)** | Hanya yang benar-benar dipakai engine (lihat `RENCANA_DECISION_ENGINE.md` bagian 15): status APD per orang sebagai sinyal diskrit; **sampling tidak seragam** (fps kamera 1–15); rata-rata per bucket 1 s sebagai low-pass + resampling ke 1 Hz; **filter FIR moving average** + histeresis untuk keputusan alarm; simulasi noise sebagai metode uji | Respons filter (redaman glitch vs delay), alarm palsu / kejadian terlewat / latensi untuk metode A–C pada 1, 5, 10, 15 fps dengan rekaman yang sama |

## 3. SGSM: modul

Semua perubahan tervalidasi dan berversi. Setiap perubahan tercatat (siapa, kapan, apa) dan bisa di-rollback. Rahasia hanya bisa ditulis, tidak bisa dibaca.

### 3.1 Dashboard

- Kesehatan node, STB, sbx, Roboflow, dan backend.
- Insiden aktif.
- Grafik 7 hari: fps, RSSI, latensi, CPU, suhu, biaya/jam sbx.
- Peringatan: node offline, disk STB < 200 MB, suhu > 75 °C, sbx tidak sehat, sisa TTL < 1 jam, saldo hampir habis.

### 3.2 Node

- **Setelan:** alarm (`dur_s` 3 s, `remind_s` 30 s, `max_cycles` 2, kedip), OLED (rotasi, font 1–5), kamera (rotasi, fps, resolusi, kualitas), ID.
- **Jaringan node** (perlu firmware 2.1):
  - lihat, tambah, hapus, dan urutkan Wi-Fi tersimpan dari jarak jauh;
  - jaringan yang sedang dipakai tidak bisa dihapus dari jauh;
  - URL gateway cadangan.
- **Sensor / preprocessing di kamera:** brightness, contrast, saturation, AEC/AGC/AWB, gain ceiling, anti-banding 50/60 Hz, lens correction, sharpness. Ada pratinjau JPEG terbaru.
- **Perintah:** restart, tes alarm, mute, minta snapshot.
- **OTA bertahap dari STB:** satu node dulu, tunggu `ota_confirmed`, baru node berikutnya. Berhenti sendiri kalau ada yang rollback.
- **Token:** cabut (blocklist), lihat status provisioning.
- **Diagnostik:** riwayat reset, bad boots, safe mode, heap, RSSI, reconnect.
- Portal Wi-Fi dan factory reset tetap hanya lewat tombol.

### 3.3 STB

- **Jaringan:**
  - eth1 DHCP/statis, DNS, NTP, uplink Wi-Fi;
  - AP STB-CAM: SSID, password, channel.

  **Cara aman mengganti AP:**
  1. kirim jaringan baru ke semua node dulu;
  2. tunggu semua node mengonfirmasi;
  3. baru AP diganti;
  4. kalau dalam 2 menit node tidak kembali, AP otomatis dikembalikan ("confirm or revert").
- **Service:** status, restart, dan log (sudah disaring dari rahasia) untuk relay, engine, SGSM, uplink backend, stb-status, avahi.
- **Sistem:** CPU, suhu, RAM, disk, klien AP, pembersihan disk.
- **Software:** deploy bundel berversi dengan backup, cek kesehatan, dan rollback otomatis.
- **Backup / restore** konfigurasi dan database.
- **Watchdog:** systemd `WatchdogSec` + `RuntimeWatchdogSec`.

### 3.4 Inferensi

- **Backend per kamera:** `sbx` (utama), `roboflow` (cadangan; maksimal 1 kamera karena beban encode di STB), atau `off`.
- **Siklus sbx:** buat (xl), deploy, cek health, publish port, alihkan gateway, stop/hapus, rotasi jam ke-22, mode auto (bagian 0).
- **Akun sbx:** akun utama, dengan opsi akun kedua (akun teman) sebagai cadangan saat saldo habis. Ini masih keputusan terbuka.
- **Metrik:** antrean, fps per kamera, latensi p50/p95, CPU sandbox, error worker, jam menyala, perkiraan biaya.
- **Roboflow:** daftar source, mulai/hentikan job (dengan konfirmasi dan auto-cancel), workflow kode frame.

### 3.5 Model

- **Registry:** `v3`, `pbl`, `v1`, dan upload model baru (`.pt`, export OpenVINO otomatis di sbx). Tiap model disimpan dengan SHA-256, kelas, mAP, dan catatan.
- **Pemakaian:** profil aktif global, dengan pengecualian per kamera.
- **Ganti model tanpa henti:** muat → uji pemanasan → pindah → rollback kalau gagal. Setiap hasil diberi label profil.
- **Mode bandingkan:** 2 profil dijalankan pada frame yang sama (fps rendah) untuk laporan AI.
- **Threshold per profil**, karena kalibrasi confidence tiap model berbeda.

### 3.6 Preprocessing dan Lab Filter (PSD)

- **Preprocessing per kamera di sbx sebelum YOLO** (alat developer, bukan klaim PSD):
  - pilihan: `none` (default), `gamma`, `CLAHE`, `ROI crop`;
  - diaktifkan hanya kalau uji menunjukkan akurasi naik.
- **Lab Filter (PSD, bagian 15 rencana engine):**
  - pilih rekaman sesi;
  - grafik `x[n]` per orang/APD, `r[k]` per detik, `y[k]` moving average, ambang, histeresis, alarm;
  - ubah K, ambang, dan fps simulasi (1/5/10/15), lalu jalankan ulang;
  - suntik noise (label terbalik, burst, sampel hilang, dobel);
  - lihat respons frekuensi dan delay filter;
  - bandingkan metode A/B/C;
  - ekspor CSV / notebook.

### 3.7 Aturan engine

- Parameter dari `RENCANA_DECISION_ENGINE.md` bagian 4.
- Zona / ROI digambar di atas snapshot.
- Bisa diatur global atau per kamera/profil, dengan versi dan validasi rentang.

### 3.8 Script dan alat developer

- **Pustaka script** (bash/python) yang bisa dijalankan di STB atau di sbx (lewat exec API):
  - output tampil langsung;
  - ada batas waktu;
  - hanya untuk owner, harus login ulang, dan tercatat di audit.
- **Alat:**
  - rekam sesi (ledger + JPEG + hasil) lalu unduh ke laptop;
  - putar ulang rekaman ke engine;
  - kamera palsu;
  - uji throughput node → STB;
  - simulasi alarm;
  - snapshot semua kamera.

### 3.9 Keamanan SGSM

- **Akun:** login dengan scrypt, sesi HttpOnly + SameSite=Strict + CSRF, batas percobaan login, TOTP opsional.
- **Peran:** owner (semua, termasuk script dan jaringan) dan developer (tanpa script, jaringan STB, dan rahasia).
- **Akses:** HTTPS self-signed, hanya dari LAN (eth1) dan localhost. Tertutup dari Wi-Fi STB-CAM.

## 4. Backend pengguna

- **Data:** pakai ulang model data dari web-dashboard repo lama: User, Role, Permission, Sector (area), SectorAssignment (PIC per area), Node, Violation → Incident, Setting, AuditLog, RecoveryCode.
- **Fungsi:**
  - auth + RBAC;
  - area dan penugasan;
  - insiden (dari STB) dengan foto bukti, status ditangani/selesai, dan catatan;
  - laporan;
  - perintah ke STB (mute, setelan alarm yang diizinkan);
  - push FCM;
  - WhatsApp.
- **WhatsApp:**
  - repo lama memakai **go-whatsapp-web-multidevice** di VPS; ini bisa dipakai ulang;
  - pesan lewat outbox, dengan retry bertahap dan dedup per (insiden, jenis);
  - kirim teks + foto bukti;
  - eskalasi sesuai engine (15 s / 20 s, pengingat 5 menit, pesan "selesai", gangguan monitoring).
- **Link STB ↔ backend:** WebSocket TLS keluar dari STB dengan token perangkat. Event disimpan di outbox STB kalau internet putus. Perintah turun dengan id, ack, dan kedaluwarsa.
- **Peringatan keamanan:** `docs/whatsapp-api.md` di repo publik sitaurs/pbl-ppe memuat URL, username, dan password gateway WhatsApp. **Ganti passwordnya** sebelum gateway dipakai lagi, lalu hapus dari repo.

## 5. Aplikasi Android (Java)

- **Peran** (dari backend, bisa diatur):
  - kepala lab / admin: semua, termasuk pengguna dan area;
  - dosen: lihat semua dan laporan;
  - PIC / penanggung jawab area: insiden area sendiri, tangani, mute, setelan WhatsApp area;
  - mandor: insiden area sendiri dan mute;
  - viewer.
- **Fitur:**
  - login (+ biometrik opsional);
  - dashboard per area;
  - status kamera;
  - live view (JPEG + kotak deteksi);
  - insiden: daftar, detail, foto, timeline, "sedang ditangani", "selesai" + catatan;
  - mute dari jauh;
  - push notifikasi (FCM);
  - **setelan WhatsApp:** penerima per area/peran, jeda eskalasi, jam tenang, tes kirim;
  - setelan alarm node yang diizinkan;
  - laporan: kepatuhan %, pelanggaran per hari/area/jenis, ekspor;
  - manajemen pengguna dan area (admin).
- **Teknologi:** Java, Android Studio, MVVM (ViewModel + LiveData), Retrofit + OkHttp (REST + WebSocket), Room (cache offline), WorkManager, Firebase Cloud Messaging, Glide.
- API backend didokumentasikan (OpenAPI), jadi aplikasi bisa dibuat paralel memakai mock server.

## 6. Tahapan

| Fase | Isi | Bukti selesai |
|---|---|---|
| P1 | Server inferensi sbx xl: profil `v3` + `pbl`, hasil per frame dengan `seq`; gateway link ke sbx | cam-3 nyata → hasil dengan `seq` kembali ke STB; benchmark 3 × 15 fps |
| P2 | Engine S0–S8 di STB → buzzer | Uji gangguan + demo pelanggaran nyata |
| P3 | SGSM inti: login, dashboard, node, kendali sbx (mode auto, rotasi), model per kamera/global | Semua dilakukan dari browser tanpa SSH |
| P4 | Backend pengguna + link STB + WhatsApp | Insiden nyata → WA + push sampai |
| P5 | Aplikasi Android | Alur per peran jalan di HP |
| P6 | SGSM lanjutan: jaringan STB/node (firmware 2.1), Lab PSD, script, OTA bertahap, Roboflow | Bukti per fitur |
| P7 | Evaluasi dan laporan 4 mata kuliah | Data dan grafik per mata kuliah |

P4 dan P5 bisa dikerjakan paralel setelah API backend disepakati.

## 7. Keputusan terbuka

1. **Backend pengguna di mana?**
   - VPS (saran saya: aplikasi dan WhatsApp tetap jalan walau STB pindah atau mati, dan riwayat aman). Apakah VPS PBL lama masih aktif dan boleh dipakai?
   - Atau STB + Cloudflare Tunnel (gratis, tapi aplikasi mati saat STB mati).
2. **WhatsApp:** pakai ulang go-whatsapp-web-multidevice, atau layanan lain (Fonnte / WAHA)? Satu nomor pengirim untuk semua area?
3. **Aplikasi Android dibuat siapa?** Saya, kamu, atau tim? Minimal Android versi berapa? Sudah ada akun Firebase?
4. **Akun sbx teman:** dipakai sebagai cadangan otomatis sekarang, atau nanti saat saldo habis?
5. **Default SGSM** (hanya LAN, owner + developer): oke?

## 8. Referensi

- Docker Sandboxes API: [konsep, image, volume](https://docs.docker.com/ai/sandboxes-api/concepts/), [PAT `sandbox:use`](https://docs.docker.com/ai/sandboxes-api/authentication/), [ukuran dan kuota](https://docs.docker.com/ai/sandboxes-api/limits/), [TTL / on-timeout / batas 24 jam](https://docs.docker.com/ai/sandboxes/cloud/usage/).
- Ganti model tanpa henti: [Triton model management](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/user_guide/model_management.html).
- Konfigurasi tervalidasi: [sistem konfigurasi Frigate](https://www.greptile.com/grepository/blakeblackshear/frigate/docs/configuration-system).
- WhatsApp gateway repo lama: [aldinokemal/go-whatsapp-web-multidevice](https://github.com/aldinokemal/go-whatsapp-web-multidevice).
- Tracking dengan waktu capture (Kalman, fps berubah): [trackers: dynamic frame rate](https://trackers.roboflow.com/latest/guides/dynamic-frame-rate/).

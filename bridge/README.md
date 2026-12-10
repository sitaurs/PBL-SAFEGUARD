# Penghubung STB ke backend aplikasi

Implementasi klien untuk kontrak `contracts/backend-v1/openapi.yaml` versi
`0.1.0-draft`. Backend aplikasi dan worker GOWA dikerjakan terpisah oleh tim.
Direktori ini tidak membuat backend, database pusat, akun cloud, atau sesi WhatsApp.

## Alur

1. Engine menyimpan insiden dan jurnal outbox dalam transaksi SQLite yang sama.
2. `source_incident_uid`, `event_id`, revisi dan payload disimpan sebelum request.
   Retry/restart menggunakan identitas dan payload yang sama.
3. JPEG terkait nomor frame diambil dari ring gateway lokal lalu disalin ke spool
   SQLite. Bukti beranotasi mensyaratkan `exact_frame` dengan nomor, waktu dan
   dimensi cocok. Frame terdekat tidak digunakan untuk menggambar kotak bukti.
   JPEG asli serta metadata disimpan terpisah untuk audit di STB.
4. Bridge mengirim snapshot, menunggu ACK yang cocok, lalu mengunggah bukti
   multipart dengan hash SHA-256. Tidak mengirim satu insiden per frame.
5. Heartbeat setiap 10 detik dan preview maksimal sekali per detik per kamera
   memakai keadaan terbaru. Keduanya tidak masuk antrean backlog.

Keputusan APD dan buzzer tetap milik engine lokal. Menyelesaikan penanganan di
Android tidak mengakhiri deteksi atau membisukan buzzer. Bridge tidak mengubah
threshold, firmware kamera, Wi-Fi, pengaturan SGSM, atau lifecycle sandbox.

## Instalasi di STB yang sudah memiliki SafeGuard

Jalankan dari akar repositori dengan akses SSH yang sudah disiapkan:

```bash
python3 deploy/install_backend_bridge.py --host root@armbian.local
```

Installer membuat backup kode dan backup SQLite konsisten, memeriksa sintaks,
memperbarui modul engine/gateway, dan memulai ulang kedua layanan tersebut.
Jika layanan gagal aktif, kode dipulihkan; database tidak ditimpa dengan backup
lama agar kejadian terbaru tidak hilang. Instalasi tidak menyalakan bridge ke
backend. Konfigurasi rahasia yang sudah ada tidak ditimpa.

Jika laptop memakai alias host key atau SSH ControlMaster, tersedia opsi
`--host-key-alias` dan `--control-path`. Jangan menggunakan skrip test-day penuh
hanya untuk memasang bridge karena skrip tersebut juga mengelola inferensi cloud.

## Mengaktifkan setelah backend tersedia

1. Admin backend mendaftarkan gateway dan kamera `cam-1`, `cam-2`, `cam-3` yang
   memang akan digunakan, beserta area masing-masing.
2. Salin `bridge.env.example` menjadi `/opt/safeguard-bridge/bridge.env`, mode 600.
3. Isi `BRIDGE_BASE_URL` dengan origin HTTPS backend dan `BRIDGE_TOKEN` dengan
   **device_token gateway** yang dikeluarkan backend. Token ini berbeda dari
   token login Android, `NODE_SECRET`, dan token YOLO.
4. Sesuaikan `BRIDGE_CAMERAS` dengan registry backend, lalu:

   ```bash
   sudo systemctl enable --now safeguard-bridge
   ```

Tanpa URL/token, bridge keluar dengan status nonaktif dan tidak menghubungi
internet. Tidak ada alamat sandbox atau kredensial produksi yang ditebak.

Periksa antrean tanpa request jaringan:

```bash
python3 /opt/safeguard-bridge/bridge.py --status --db /opt/engine/engine.db
```

Timeout, 429 dan 5xx dicoba kembali dengan backoff/jitter dan Retry-After.
Validasi 4xx/konflik diparkir dengan kode kesalahan, tidak dibuang. Setelah
konfigurasi/registry diperbaiki, antrean diparkir perlu ditinjau sebelum retry;
jangan mengganti UUID atau mengedit payload yang sudah diterima backend.

## Penyimpanan dan batas waktu

- Ring JPEG dibatasi 4 MiB / 120 frame / sekitar 8 detik per koneksi kamera.
- Spool bukti default 256 MiB (`ENGINE_EVIDENCE_SPOOL_MB` pada engine). Foto
  baru tidak disimpan jika ruang bebas kurang dari 200 MiB; metadata insiden
  tetap mencatat bahwa bukti tidak tersedia.
- Byte foto yang telah di-ACK dapat dilepas setelah 7 hari. Metadata UUID/hash
  dan pengiriman dipertahankan. Foto yang belum terunggah tidak dibuang oleh cleanup.
- Preview basi lebih dari 5 detik tidak diunggah sebagai live. Preview tidak
  otomatis menjadi foto bukti.
- Timestamp gambar menggunakan waktu observasi frame ketika diterima STB
  (`t_in`), bukan waktu upload. FRM1 saat ini hanya membawa millis perangkat,
  sehingga waktu tersebut merupakan estimasi waktu pengambilan, bukan timestamp
  eksposur sensor yang tersinkron. `exact_frame` menyatakan kecocokan frame,
  bukan jaminan akurasi clock sensor.

## Pengujian lokal

Perbaikan insiden menolak pemicu baru dari track lama, frame kosong, penilaian
UNKNOWN/PRESENT, serta kandidat terpotong batas kiri/kanan. Model YOLO masih
dapat menghasilkan false positive; anotasi bukan jaminan prediksi benar.
Overlay live disiapkan pada bridge; status pemasangannya dijelaskan di
[PREVIEW-OVERLAY.md](PREVIEW-OVERLAY.md).

```bash
.venv/bin/python -m pip install -r requirements/contract-test.txt
.venv/bin/python tools/check_project.py --contract
.venv/bin/python bridge/selftest.py
.venv/bin/python tools/test_backend_integration.py --android-project mobile/android
```

Pengujian terakhir memakai backend tiruan loopback dan JPEG bertanda simulasi.
Bridge asli mengirim data fixture, lalu klien Java Android membaca bukti dan
melakukan penanganan sesuai kontrak. Tidak ada kamera asli atau pesan WhatsApp
yang digunakan dalam pengujian tersebut. Mock bukan backend operasional.

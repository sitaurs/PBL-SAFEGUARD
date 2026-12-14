# Engine keputusan di SBX

> Operasional terbaru: SBX sengaja dihentikan atas permintaan pengguna pada 13 Desember 2026. Lihat [status penghentian dan pengaman wake](SBX_DIHENTIKAN.md). Jangan menjalankan instruksi restart di bawah sebelum diminta mengaktifkan kembali.

Pemasangan nyata: 13 Desember 2026. Engine keputusan telah dialihkan dari STB
ke `safeguard-unified-2`. Catatan ini menggantikan keterangan deployment lama
bahwa engine masih aktif di STB. GOWA dan storage HTTPS tetap di VPS; Neon tetap
menjadi database. R2 tidak termasuk perubahan ini.

## Alur aktif

Node → router → relay STB → YOLO SBX → engine SBX.

Engine mengonsumsi stream observasi YOLO melalui loopback di SBX. Konfirmasi
temporal, asosiasi APD, tracking dan hysteresis menggunakan modul engine yang
sama dengan STB. Setelan SGSM versi 23 disalin tanpa mengganti ambang. Model dan
ketajaman disertakan pada metadata observasi.

Saat insiden dikonfirmasi, engine mencatat insiden pada jurnal SQLite persisten
dan mengirim perintah alarm melalui kanal kontrol khusus. STB meneruskan perintah
ke node, lalu melaporkan ID pesan dan ACK node. Tombol mute dan heartbeat node
dikirim kembali ke engine. Foto diambil dari frame konfirmasi yang sama dan
dianotasi di SBX. Bridge cloud mengirim jurnal dan foto ke API backend pada
loopback; worker notifikasi mengambil job Neon dan menghubungi GOWA VPS.

Kanal kontrol keluar: STB → WSS `/edge/v1/engine/control` backend. Autentikasi
memakai device token gateway, diperiksa terhadap gateway yang aktif dan terdaftar
untuk inferensi. Backend meneruskan ke port loopback engine; port 8082 tidak
dipublikasikan. Kredensial diperiksa kembali selama koneksi berjalan.

Video dan kontrol memakai koneksi terpisah. Frame lama/duplikat ditolak,
successor frame menimpa frame yang belum dikirim, dan alarm memiliki ID serta masa
berlaku. Perintah disimpan sebelum dikirim, dicoba ulang sampai ACK atau kedaluwarsa;
firmware menjaga deduplikasi siklus buzzer. Status `sent_to_node` dibedakan dari
`node_ack.ok`. Putus gateway menjadikan engine stale dan tidak membuka insiden baru.

## Layanan dan berkas

| Mesin | Layanan / berkas |
| --- | --- |
| STB, alamat ditemukan `192.168.2.101` | `flint-relay`, `sgsm`, `safeguard-cloud-gateway` aktif |
| STB | `safeguard-engine` dan `safeguard-bridge` dihentikan dan dinonaktifkan saat boot |
| STB | `/opt/engine/gateway_agent.py`, `/opt/sgsm/pipeline.json` |
| STB | Device token tetap pada konfigurasi privat bridge; override origin pada `/opt/engine/cloud-gateway.env` |
| SBX | `deploy/engine_supervisor.py` memulihkan `engine/sbx_service.py` setelah proses berhenti |
| SBX | `state/engine.db`, `state/pipeline.json`, `state/engine-sessions/` |
| SBX | `state/cloud-engine.enabled` membuat `deploy/start_unified.py` menjalankan engine saat stack dimulai ulang |

SGSM membaca keadaan engine melalui agen loopback STB pada port 8082. Halaman
Insiden menampilkan lokasi SBX; konfigurasi tetap diedit melalui SGSM dan dikirim
melalui snapshot gateway setiap detik. Perekaman dan unduhan sesi diproksikan ke
SBX dengan ukuran potongan terbatas.

## Bukti verifikasi

- Core, service, tracker, anotasi dan jurnal STB sama dengan sumber migrasi;
  perbedaan temporal/asosiasi hanya jalur dokumentasi pada docstring.
- `engine/engine_selftest.py`: seluruh skenario lulus sebelum pengalihan.
- `engine/cloud_selftest.py`: tujuh uji offline lulus. Termasuk kesamaan keputusan
  temporal dan perintah dengan core lama, foto exact-frame dengan penanda EXIF,
  frame stale/duplikat, perintah kedaluwarsa, ACK dan konkurensi outbox.
- Runtime SBX: enam uji migrasi awal lulus sebelum pengalihan.
- Kredensial gateway tidak sah ditolak endpoint publik dengan HTTP 403.
- Cam-3 diterima cloud dengan setelan versi 23, profil `pbl`, mode normal.
- Perintah STOP pada kamera tanpa insiden mendapat `sent_to_node: true` dan
  ACK node `ok: true`. Uji ini tidak membuat insiden atau pesan WhatsApp.
- Rekam empat detik dari stream nyata: 33 hasil deteksi, header dan penutup,
  8.686 byte; unduhan melalui agen STB berhasil.
- Heartbeat backend menunjukkan cam-3 `online/running`; kamera lain tetap offline.
- Proses engine dihentikan dengan SIGTERM pada uji pemulihan; supervisor
  menjalankan PID baru dan gateway tersambung kembali secara otomatis.

Uji pelanggaran orang → buzzer → insiden/foto → WhatsApp setelah migrasi masih
memerlukan orang di depan kamera. Status worker dan ACK STOP tidak membuktikan
pengiriman WA atas insiden baru. Tampilan APK di HP tidak diuji pada pemasangan ini.

## Pemulihan

Restart stack SBX memakai `deploy/sbx_restart.sh safeguard-unified-2`; penanda
cloud memastikan engine ikut dijalankan. Agen STB memakai systemd restart dan
reconnect otomatis. STB tidak mengaktifkan engine lokal saat cloud terputus.

Cadangan STB sebelum cutover ada di `/opt/cloud-engine-backup-20261213-173617`.
Kode SGSM sebelum migrasi juga disimpan dengan akhiran `.before-cloud-engine`.
Cadangan kode SBX ada di
`state/cloud-migration-backup-20261213-103536`.

Untuk rollback setelah ada insiden cloud, hentikan engine cloud dan gunakan
backup SQLite terbaru dari SBX untuk engine STB. Jangan mengembalikan jurnal
lama karena dapat kehilangan revisi insiden dan status pengiriman. Matikan agen
cloud, pulihkan pengaturan SGSM, kemudian aktifkan kembali engine/bridge STB.
Jangan menjalankan kedua engine aktif bersamaan.

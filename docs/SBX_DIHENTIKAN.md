# SafeGuard cloud sengaja dihentikan

> **18 Desember 2026: pengguna meminta SEMUA SBX dimatikan dan hanya dinyalakan manual saat diperlukan.** `safeguard-unified-16`, `castorice-compress`, dan `transfer-browser` sudah menerima perintah stop dan seluruh port publik ketiganya sudah dicabut. Jangan menjalankan `exec`, `attach`, `run`, `cp`, deployment, atau probe URL sebagai pemeriksaan status. Marker `/home/zamn/.config/safeguard/cloud-stopped.json` aktif kembali; 9 skrip deployment di 3 checkout telah diverifikasi menolak berjalan (exit 3). Cloud schedule dan automasi Codex kosong. `on_timeout` ketiganya adalah `stop`. Flag bawaan `auto_resume` tetap true karena API tidak menyediakan perubahan flag tersebut; rute pemicunya ditutup. Status akhir dan panduan aktivasi manual ada di `/home/zamn/SEM 5/SBX-MANUAL/`. Pemeriksaan akhir 18 Desember 2026 pukul 00.37 WIB mengonfirmasi ketujuh resource berstatus `stopped`; bukti tersimpan di [hasil verifikasi](../results/sbx-stopped-20261218/verified-shutdown.json).

Catatan di bawah adalah riwayat sebelum penghentian terbaru.

> **Aktif kembali 17 Desember 2026 atas permintaan pengguna, lalu dipindah ke 16 vCPU/32 GiB.** Backend, YOLO, engine dan worker berjalan di `safeguard-unified-16` (`sbx_001ma1zqcgm96bcwwn0b5kq5ee8`). STB mengarah ke sana, cam-2/cam-3 kembali normal. `safeguard-unified-2` sudah stopped dengan seluruh port dicabut. Catatan penghentian di bawah adalah riwayat; lihat `PEMBARUAN_LIVE_APK_20261217.md` untuk hasil migrasi.

Permintaan pengguna: 13 Desember 2026, WIB. Jangan menyalakan kembali sandbox
SafeGuard sampai pengguna secara eksplisit meminta mengaktifkannya.

## Perubahan terakhir: gateway lokal dihidupkan

Atas permintaan pengguna berikutnya, relay STB sudah dihidupkan kembali khusus
LAN agar cam-3 tetap terhubung. `flint-relay` kini aktif dan enabled; agen
`safeguard-cloud-gateway` tetap masked. Mode edge tidak mempunyai tujuan
inferensi cloud: `SBX_URL`, `RELAY_UPSTREAM` dan semua tujuan publisher dikosongkan
melalui `/opt/relay/local-only.env` serta drop-in
`/etc/systemd/system/flint-relay.service.d/90-local-only.conf`. URL asli pada
relay.env disimpan dengan akhiran `_PAUSED`, sehingga sampler SGSM juga tidak
melakukan polling SBX. Preview lokal tersedia, AI/keputusan cloud tetap off.

Bagian pengaman di bawah merekam tindakan penghentian awal; status relay lokal
saat ini mengikuti pembaruan ini.

## Pengaman yang diterapkan

- `safeguard-unified-2` diperintahkan stop; port publik 8000 dan 8080 sudah
  dicabut melalui control plane Docker. Hasil pemeriksaan status berada di
  `results/sbx-stopped-20261213/verified-shutdown.json`.
- Flag penciptaan `auto_resume` pada resource lama tetap `true`; tidak diklaim
  telah berubah menjadi false. Pemicunya ditutup dengan menghapus seluruh port
  publik dan menghentikan koneksi otomatis dari STB.
- STB: `flint-relay` dan `safeguard-cloud-gateway` dihentikan, dinonaktifkan,
  dan dimask. Unit aslinya dipindahkan ke
  `/opt/safeguard-cloud-stopped-20261213/`. SGSM tetap ada, tetapi jalur relay/
  inferensi cloud tidak berjalan. Restart STB tidak mengaktifkan dua unit itu.
- Marker lokal: `/home/zamn/.config/safeguard/cloud-stopped.json`.
  `deploy/sbx_restart.sh`, `deploy/sbx_deploy.sh`, dan `deploy/hari_tes.sh`
  menolak berjalan selama marker ada. Pengaman yang sama dipasang pada dua
  checkout lama di `/home/zamn/SEM 5/`.
- Saat diperiksa, daftar cloud schedule kosong dan tidak ditemukan cron atau
  unit lokal yang menunjuk skrip startup SafeGuard.

Untuk mengecek status, gunakan `sbx --cloud inspect` atau `sbx --cloud ls`.
Jangan menggunakan `exec`, `attach`, `run`, copy, skrip deployment atau probe
health aplikasi sebagai pemeriksaan status setelah stop: operasi yang memerlukan
sandbox dapat mengaktifkannya. Jangan mengunjungi URL sandbox lama lain untuk
menguji tanpa memeriksa kebijakan wake-nya.

## Mengaktifkan kembali — hanya setelah diminta pengguna

1. Lepas marker lokal setelah ada permintaan pengguna untuk resume.
2. Aktifkan sandbox dan stack, lalu publish ulang port API/YOLO dan cocokkan URL
   yang dipakai backend, reverse proxy dan STB. Jangan menganggap URL tetap sama.
3. Di STB, relay sudah aktif lokal. Setelah izin mengaktifkan cloud, lepas drop-in
   `90-local-only.conf`, pulihkan SBX_URL dari SBX_URL_PAUSED dan sumber bukti cloud
   pada relay.env, kemudian daemon-reload dan restart relay. Unmask agen cloud,
   pulihkan file unit agen dari direktori backup di atas, lalu enable/start agen.
   Jangan mengaktifkan tujuan Roboflow lama tanpa kebutuhan eksplisit.
4. Pastikan engine aktif hanya di SBX. Jangan menyalakan engine/bridge lokal STB.
5. Periksa cam-3, mode normal engine, usia data dan ACK kontrol.

Data sandbox tidak dihapus. Neon, foto bukti eksternal, dan GoWA VPS tidak
ikut dihapus atau dihentikan oleh pekerjaan ini. Saat cloud mati, deteksi,
backend cloud, live APK dan pengiriman melalui worker cloud tidak berjalan.

Referensi mekanisme wake:
https://docs.docker.com/ai/sandboxes-api/cookbook/let-a-stopped-sandbox-resume-on-demand/

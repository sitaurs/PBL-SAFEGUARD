# Susunan repositori

Folder kerja bersih: `PBL-SAFEGUARD/`. Sumber awal: `esp32s3cam-yolo-sbx/`.
Folder awal tetap tersedia sebagai salinan kerja historis beserta konfigurasi,
backup dan hasil uji lokal; pengorganisasian ini tidak memindahkan layanan STB.
Lakukan pengembangan dan commit berikutnya dari folder repositori baru.

| Lokasi lama | Lokasi di repositori |
|---|---|
| `firmware/` | `firmware/` — firmware kamera utama |
| `server/`, `relay/`, `engine/`, `sgsm/` | Tetap, agar jalur deployment dan impor antarkomponen konsisten |
| `stb-monitor/` | Tetap, termasuk proyek firmware monitor |
| `firmware-httptest/` | `diagnostics/http-stream/` |
| `firmware-hwtest/` | `diagnostics/hardware/` |
| `diagnostics/camera-webserver-template/` | Tetap |
| `handoff/*.md` | `docs/handoff/` — arsitektur, rencana dan catatan historis |
| `HANDOFF_WIRING.md` | `docs/hardware/WIRING.md` |
| `README.md` yang lama | `docs/archive/README-SANDBOX.md` |
| `models/*.pt` | Tetap; ditambah checksum dan keterangan profil |
| `tools/`, `bench/`, skrip `deploy/` | Tetap |
| Log, rekaman, gambar lapangan, backup, `.pio/`, ekspor model | Tetap lokal, tidak disalin ke Git |
| `firmware/ref/` | Referensi driver lokal; tidak dipakai oleh build aplikasi dan tidak disalin |
| `.env`, `secrets.h`, sertifikat privat, basis data | Tetap lokal; hanya template konfigurasi yang masuk Git |

`docs/handoff/` dan `docs/archive/` berisi riwayat yang bisa menyebut IP lama,
artefak uji lokal, atau fitur rencana. README utama dan panduan setup menjadi
titik masuk untuk susunan sekarang. Tautan ke log/backup yang tidak ada di Git
merujuk artefak lokal di folder sumber, bukan berkas yang harus diunduh.

Direktori layanan STB tetap `/opt/relay`, `/opt/engine`, `/opt/sgsm`, dan
`/opt/stb-monitor`; berkas unit systemd tetap berada di komponen masing-masing.

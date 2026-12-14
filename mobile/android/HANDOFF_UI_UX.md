# Serah terima pengembangan tampilan APK SafeGuard

Status sumber: 14 Desember 2026. Buka direktori `mobile/android/` sebagai proyek
di Android Studio. Aplikasi native Java, bukan Flutter; versi saat ini 1.5.3
(versionCode 9). Build belum menjadi bukti bahwa seluruh alur sudah diuji di HP.

## Kondisi layanan sebelum mulai

Backend, YOLO, engine keputusan, dan worker notifikasi sudah dipasang pada SBX
yang sama. Neon tetap menjadi database; GoWA dan storage foto aktif masih di VPS.
Cloud sengaja dihentikan atas permintaan pemilik. Gateway STB boleh aktif lokal,
tetapi pengiriman ke SBX tetap dinonaktifkan. Jangan menyalakan sandbox atau
menjalankan `deploy/hari_tes.sh` untuk mengerjakan UI.

Alamat API bawaan aplikasi adalah
`https://safeguard-api.43.156.234.114.sslip.io`. Saat backend tidak tersedia,
aplikasi harus menampilkan keadaan tidak tersambung, bukan data contoh atau
angka nol yang terkesan aman. Koordinasikan jadwal uji layanan dengan pemilik.
Lihat [catatan penghentian cloud](../../docs/SBX_DIHENTIKAN.md).

## Peta kode yang dipakai

Semua path Java di bawah relatif terhadap
`app/src/main/java/com/example/monitoringsafeguard/`.

| Bagian | Berkas |
| --- | --- |
| Login dan alamat server | `LoginActivity.java` |
| Navigasi, beranda, kamera, insiden, laporan | `ApiActivity.java` |
| Formulir pengelolaan admin | `AdminUi.java` |
| Tampilan live, reconnect, ACK, bbox | `LiveCamera.java` |
| Komponen tampilan bersama | `ui/Ui.java` |
| Request REST/WSS, error, refresh token, foto | `api/ApiClient.java` |
| Konfigurasi origin dan sesi aplikasi | `api/Backend.java` |
| Penyimpanan sesi terenkripsi | `api/SessionVault.java` |
| Validator dan bentuk respons kontrak | `api/ContractValidator.java`, `api/ContractShapes.java` |

Entrypoint aktif di manifest adalah `LoginActivity` lalu `ApiActivity`.
Sebagian layar dibangun secara programatik di Java; mengubah XML saja belum
tentu mengubah layar yang aktif. Periksa juga `app/src/main/res/layout/`,
`menu/`, `drawable/`, dan `values/` untuk resource yang dipakai.

## Fitur yang sudah terhubung di kode

- Login/refresh/logout, role admin/PIC/viewer dan pembatasan area dari backend.
- Beranda, daftar/detail kamera, daftar/detail insiden, penanganan dan riwayat.
- Foto bukti, status pengiriman WhatsApp, laporan dan pengaturan admin.
- Live kamera WSS dengan sumber frame SBX. Satu frame menunggu ACK tampilan;
  frame lama tidak boleh menumpuk. Stream dihentikan saat meninggalkan layar.
- Detail utama insiden dimuat lebih dahulu; riwayat dan status WA dimuat
  bersamaan. Foto yang sudah dibuka memiliki cache memori.

## Fokus perbaikan yang dibutuhkan

1. Rapikan alur navigasi, hierarki informasi, kartu kamera/insiden, tipografi,
   warna status, dan konsistensi komponen antarlayar.
2. Buat loading, keadaan kosong, error, offline/stale dan retry yang jelas.
   Bedakan kamera tersambung dari inferensi yang benar-benar berjalan.
3. Perjelas halaman detail insiden: bukti foto, jenis pelanggaran, waktu,
   area/kamera, PIC, tindakan dan status WhatsApp.
4. Periksa live pada rotasi layar, background/foreground, pindah kamera,
   jaringan putus, sesi berakhir, dan perangkat yang lambat.
5. UI/UX dan uji perangkat nyata belum selesai. APK 1.5.3 belum diuji di HP
   setelah perubahan terbaru ini; jangan menganggap semua fitur sudah lolos.

## Kontrak dan perilaku yang perlu dipertahankan

- Kontrak runtime: [`docs/api/openapi.yaml`](../../docs/api/openapi.yaml).
  `contracts/backend-v1/` adalah arsip kontrak awal, bukan pengganti kontrak runtime.
- `ContractShapes.java` dihasilkan oleh `tools/generate_android_contract.py`;
  perbarui lewat generator saat kontrak berubah, jangan mengubah schema itu
  hanya agar sebuah respons yang salah terlihat valid.
- Role dan hak area diputuskan server. Jangan membuat pemilih role lokal atau
  menyimpan password admin/device token/Docker PAT di aplikasi.
- Pertahankan pagination, expected_version, Idempotency-Key, pembatalan hasil
  request layar lama, refresh sesi, serta batas akses foto dan kamera.
- Bedakan hasil deteksi per frame dari insiden yang sudah dikonfirmasi engine.
  Bedakan WA accepted, delivered dan read; accepted bukan bukti pesan tiba di HP.
- Live sudah bersumber dari SBX, tetapi bbox masih digambar di APK dari metadata.
  Penyatuan anotasi live/foto di server belum selesai. Jangan menambahkan
  perhitungan keputusan pelanggaran baru di APK untuk menyamakan warna bbox.
- Kanal push perubahan insiden/status belum tersedia; WebSocket yang ada
  sekarang untuk live video. Penambahan event baru perlu perubahan backend
  dan kontrak, bukan sekadar perubahan layout.

## Build dan pemeriksaan lokal

Siapkan SDK Android dan JDK sesuai konfigurasi proyek. `local.properties`, cache,
keystore dan APK hasil build tidak dimasukkan ke Git.

```bash
cd mobile/android
./gradlew :app:testDebugUnitTest :app:assembleDebug :app:lintDebug
```

Jika butuh fixture kontrak lokal untuk pengujian, dari root repositori:

```bash
.venv/bin/python tools/test_backend_integration.py --android-project mobile/android
```

Fixture hanya alat pengujian. Jangan memasukkan mock/fallback data palsu ke APK
produksi. Uji menyeluruh yang masih dibutuhkan: pelanggaran nyata → buzzer →
insiden/foto → WhatsApp → pembaruan APK, dengan waktu tiap tahap dicatat.

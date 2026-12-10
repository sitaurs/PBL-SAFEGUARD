# Pengujian lokal

Tes berikut memakai fixture/simulasi lokal, tidak memerlukan kamera asli,
tidak mengirim perintah buzzer ke perangkat, dan tidak mengaktifkan cloud.

```bash
python -m pip install -r requirements/stb.txt
python tools/check_project.py
```

Pemeriksa menjalankan validasi sintaks sumber Python dan skrip shell, validasi
checksum bobot model, kemudian self-test filter temporal, mesin keputusan,
preview gateway, pengolahan OV2640, dan SGSM. Tes HTTP membuka port localhost;
pastikan port pengujian tidak sedang dipakai proses lain. `openssl` diperlukan
oleh self-test SGSM. Tes bukan pengukuran akurasi model atau FPS kamera asli.

Tes gateway/publisher tambahan, dengan `ffmpeg` terpasang:

```bash
python relay/edge_selftest.py
python relay/gw_selftest.py
python relay/pub_selftest.py
```

Tes parser/menu monitor menggunakan kode C++ firmware asli, `g++`, ASan dan
UBSan. Unduh dependensi PlatformIO sebelum menjalankannya:

```bash
pio pkg install -d stb-monitor/firmware -e stbmon8266
python stb-monitor/firmware/tests/run.py
```

Build kamera tanpa flash: `pio run -d firmware -e esp32s3cam`.
Build monitor tanpa flash: `python stb-monitor/firmware/build_nodemcu.py` dengan
`STB_AP_PASS` lokal sudah disiapkan. Hasil build di `.pio/` tidak masuk Git.

## Pengujian lapangan

- `tools/rekam_fps.py`: merekam frame/FPS dari HTTP MJPEG setelah pengguna
  menyambungkan Wi-Fi sendiri. Lihat `tools/REKAM_FPS.txt`.
- `engine/replay.py`: mengulang sesi hasil deteksi untuk evaluasi keputusan.
- SGSM → Pre & post-processing → Konfirmasi waktu: simulasi filter temporal.

Rekaman hasil deteksi berisi timestamp, objek dan label; log FPS saja tidak cukup
untuk menunjukkan pengaruh filter APD. Grafik sebelum/sesudah dari data deteksi
lapangan belum disertakan karena rekaman yang sesuai belum tersedia lokal.
Tandai simulasi sebagai simulasi saat dipakai dalam laporan/demo.

## Latensi viewer sandbox

Viewer `/ws/view?flow=ack` menunggu konfirmasi browser setelah decode/tampil,
menyimpan paling banyak satu frame belum dikonfirmasi dan satu pengganti terbaru
per kamera. Inferensi tetap mengolah frame secara terpisah. Tab yang disembunyikan
menutup koneksi preview; ketika dibuka lagi, koneksi baru meminta frame terbaru.
Frame lebih tua dari lima detik (dengan toleransi ketidakpastian clock jaringan)
tidak digambar. Usia yang ditampilkan dihitung sejak penerimaan server, bukan
sejak eksposur sensor.

    .venv/bin/python server/viewer_selftest.py
    node --check server/static/app.js

Tes mencakup browser lambat, lompatan langsung ke frame terbaru, ACK yang salah
atau terlambat, serta kamera lain yang tetap berjalan. Tes ini juga dijalankan
oleh `tools/check_project.py`. Setelah pembaruan viewer, muat ulang halaman agar
JavaScript menggunakan protokol ACK. Klien lama tetap bisa tersambung.

# Komponen pihak ketiga

Repositori mempertahankan pemberitahuan lisensi pada berkas sumber dan aset
pihak ketiga. Pengorganisasian folder tidak mengubah lisensi komponen tersebut.

- Firmware memakai Arduino-ESP32 / Arduino-ESP8266 dan library yang disebut
  dalam masing-masing `platformio.ini`; dependensi diambil oleh PlatformIO,
  bukan disalin dari direktori build.
- Firmware diagnosis CameraWebServer diturunkan dari contoh Arduino-ESP32.
  Berkas turunan beserta pemberitahuan yang tersedia dipertahankan.
- Font Libre Barcode 39 terdapat di `relay/fonts/`; lisensinya disertakan di
  `relay/fonts/OFL.txt`.
- Backend memakai aiohttp, Pillow, Ultralytics, PyTorch dan OpenVINO sesuai
  kebutuhan komponen; hak/lisensi mengikuti paket masing-masing.
- Asal bobot model yang dicatat proyek dijelaskan di `models/README.md`.

Repositori belum menetapkan lisensi tunggal baru untuk seluruh kode proyek.

# Monitor STB — NodeMCU V3 ESP8266 + SH1106

Target: NodeMCU V3 / LoLin ESP-12E atau ESP-12F, flash 4 MB, OLED
**SH1106 I2C 128×64 dengan 4 pin**. Environment PlatformIO: `stbmon8266`,
board ID `nodemcuv2`. Firmware ESP8266: `2.0.1-esp8266`.
SH1107 atau layar SPI memerlukan konfigurasi driver berbeda.

## Wiring OLED: 4 kabel, tombol: 2 kontak

Matikan daya ketika memasang kabel. Ikuti tulisan pada modul OLED;
urutan fisik VCC/GND berbeda antar modul.

| Pin OLED | Pin NodeMCU V3 | Fungsi |
| --- | --- | --- |
| VCC / VDD | 3V3 | Daya OLED 3,3 V |
| GND | GND | Ground |
| SDA | D2 / GPIO4 | Data I2C |
| SCL / SCK | D1 / GPIO5 | Clock I2C |

Tombol tambahan dipasang antara **D5 / GPIO14** dan **GND**.
Input memakai `INPUT_PULLUP`, jadi tidak memerlukan resistor pull-up tambahan.
Gunakan tombol momentary normally-open. Pada tombol 4 kaki, pilih dua kontak
yang hanya tersambung saat ditekan (cek continuity); bukan dua kaki yang
memang sudah terhubung di dalam tombol.

NodeMCU diberi daya dari USB. Tidak perlu kabel ke STB: data diambil
melalui Wi-Fi **STB-CAM**. Alamat OLED dideteksi otomatis pada `0x3C`
atau `0x3D`. Jangan sambungkan VCC OLED ke VIN/5 V pada wiring ini.

## Build dan flash

Dari folder ini, jalankan:

```bash
python3 build_nodemcu.py
```

Script mengambil password STB-CAM dari variabel `STB_AP_PASS`, atau dari
`../../deploy/secrets.env`. Tidak mengubah Wi-Fi laptop dan tidak melakukan
flash tanpa `--upload-port`. Password tidak dicetak di log build.

Setelah NodeMCU disambungkan lewat USB data, tentukan port yang benar:

```bash
pio device list
python3 build_nodemcu.py --upload-port /dev/ttyUSB0
```

`/dev/ttyUSB0` hanya contoh: gunakan port NodeMCU, bukan port kamera.
Binary hasil build berada di `.pio/build/stbmon8266/firmware.bin` dan
memuat kredensial Wi-Fi yang dipakai saat build.

## Pengoperasian

STB harus menyediakan Wi-Fi STB-CAM dan layanan `stb-status` pada port
8090. NodeMCU mengambil **`http://<gateway>:8090/oled`**, yaitu hasil render
yang juga dipakai pratinjau SGSM. Atur melalui menu **OLED STB** di SGSM
(`#oled`): aktif/nonaktif halaman, urutan, durasi, widget, ukuran huruf per
widget, teks, rotasi 180°, kontras, mode malam, geser piksel, dan halaman
peringatan. Pengaturan ini diterapkan pada pengambilan berikutnya tanpa flash.
Interval pengambilan mengikuti `poll_ms` SGSM (1–10 detik, bawaan 2 detik).
Mendukung 8 halaman konfigurasi ditambah 1 halaman peringatan otomatis.

## Satu tombol, perilaku seperti firmware node ESP32-S3

| Kondisi | Klik singkat | Tahan 2 detik |
| --- | --- | --- |
| Halaman status | Halaman berikutnya; masuk mode manual | Buka menu |
| Menu | Pilihan berikutnya | Pilih / masuk |
| Pilih halaman | Pilihan berikutnya, termasuk Kembali | Tampilkan pilihan / kembali |
| Edit mode otomatis/manual | Ganti nilai | Simpan, kembali ke menu |
| Informasi tampilan atau jaringan | — | Kembali ke menu |
| Konfirmasi restart | Pindah BATAL / YA | Konfirmasi pilihan |
| Setup Wi-Fi | — | Tutup setup |

Menu: **Pilih halaman**, **Mode halaman**, **Tampilan SGSM**, **WiFi &
gateway**, **Atur koneksi**, **Sinkron ulang**, **Restart monitor**, **Keluar**.
Menu/edit/konfirmasi ditutup setelah 20 detik tanpa aktivitas; edit yang
belum dikonfirmasi dibatalkan. Melepas tombol setelah tahan tidak dihitung
sebagai klik tambahan. Debounce 40 ms, sama seperti firmware node.

Untuk melanjutkan pergantian halaman otomatis: tahan 2 detik → klik ke
**Mode halaman** → tahan → klik hingga **OTOMATIS** → tahan untuk menyimpan.
Mode yang disimpan bertahan setelah restart. Klik halaman hanya menjeda
otomatis untuk sesi berjalan; tidak menulis flash setiap klik.
Isi dan durasi tetap mengikuti SGSM pada mode manual maupun otomatis.
Ukuran huruf/rotasi/kontras diedit dari SGSM agar tidak bertentangan dengan
pratinjau; menu Tampilan SGSM menjelaskan setelan yang sedang diterima.

**Restart monitor** hanya me-restart NodeMCU. Pilihan awal selalu BATAL;
STB, relay, kamera, dan inferensi tidak direstart lewat menu ini.

## Pengaturan koneksi

Tahan → pilih **Atur koneksi** → tahan. Monitor membuka Wi-Fi
`SGSM-MON-<id>` selama maksimal 3 menit; password acak dan alamat web
ditampilkan pada OLED, tidak dicetak pada serial. Sambungkan HP/laptop
ke Wi-Fi itu dan buka `http://192.168.4.1/`.

Form menyimpan SSID, password, dan IP layanan OLED gateway pada NodeMCU.
Password kosong mempertahankan password sebelumnya; centang jaringan tanpa
password bila memang jaringan terbuka. IP kosong memakai gateway Wi-Fi.
Untuk penggunaan biasa pilih **STB-CAM**, gateway otomatis `10.42.0.1`,
port 8090. Wi-Fi lain memerlukan layanan OLED STB yang dapat diakses dari
jaringan tersebut; firmware tidak mengubah binding/firewall STB.

Setelan disimpan secara atomik pada LittleFS. Koneksi sebelumnya dipertahankan
jika penyimpanan gagal. Tahan lagi 2 detik untuk menutup setup dan melihat
status koneksi; menu WiFi & gateway menampilkan IP, RSSI, channel, HTTP,
dan jumlah pengambilan yang berhasil/gagal. Pengaturan koneksi monitor
tidak mengubah jaringan STB atau kamera.

## Saat gateway terputus

Tampilan lama diberi judul **DATA LAMA** dan pergantian otomatis dijeda.
Batas usia adalah maksimum 7 detik atau 3× interval pengambilan, sehingga
interval 10 detik tidak dianggap putus sebelum jadwal berikutnya.
Tombol dan menu tetap diproses sambil menerima respons HTTP bertahap;
TCP dial dibatasi 120 ms, keseluruhan permintaan 3,5 detik, body 12 KB.
Jika respons gagal/invalid, layout terakhir tetap dipertahankan.
Deteksi OLED gagal tidak menghentikan koneksi atau log serial.
Jika OLED belum terdeteksi, alamat diperiksa ulang setiap 5 detik.
I2C memakai 100 kHz; perintah serial `i2c` memindai alamat 0x08–0x77
serta melaporkan level SDA/SCL. Status juga memuat alamat OLED dan
level tombol agar wiring fisik dapat diperiksa lewat USB.

Serial 115200: status JSON setiap 5 detik, serta perintah `oled` / `status`,
`click`, `hold`, `sync`. Perintah click/hold menjalankan state machine yang
sama dengan tombol fisik. Password Wi-Fi dan token setup tidak masuk log.

## Source dan verifikasi

Firmware NodeMCU ada di `src/monitor_sgsm.cpp`, UI/tombol di
`src/monitor_ui.h`, decoder protokol SGSM di `src/monitor_layout.h`.
Environment ESP32 sebelumnya tetap `stbmon`, memakai `src/main.cpp`,
SDA GPIO21 dan SCL GPIO22.

Uji logika tombol, rollover waktu, menu, pembatalan, konfirmasi restart,
dan parser terhadap payload renderer SGSM asli:

```bash
python3 tests/run.py
```

Firmware juga menerima endpoint v2 lama tanpa ID halaman. Perubahan
`../oled_layout.py` menambahkan ID stabil agar pilihan halaman dapat
dipertahankan saat urutan diubah; perubahan itu opsional untuk STB lama.
Catatan bantuan NodeMCU di halaman web SGSM ada di `sgsm/static/js/pages/oled.js`
di root proyek dan perlu dideploy ke STB agar teks bantuan baru terlihat.

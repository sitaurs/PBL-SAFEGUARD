# Rencana hari tes (kerja kelompok)

Dibuat 1 Des 2026 untuk tes berikutnya. Semua perintah dijalankan dari folder `esp32s3cam-yolo-sbx` di laptop.

Yang perlu dibawa: STB + adaptor, 3 node + adaptor 5 V ≥2 A, kabel USB-C (flash), laptop, helm dan rompi, 2–3 orang.

## A. Persiapan (±20 menit)

1. Nyalakan STB. Sambungkan laptop ke Wi-Fi **Server**.
2. Cek tanpa mengubah apa pun:
   ```sh
   bash deploy/hari_tes.sh --cek
   ```
3. Siapkan semuanya: sandbox baru, server YOLO, kode terbaru di STB, alamat sandbox baru di STB, self-test, cek kamera.
   Penagihan sandbox mulai di langkah ini.
   ```sh
   read -rsp 'Password STB: ' STB_PASS; echo; export STB_PASS
   bash deploy/hari_tes.sh
   ```
   - Pertama kali ±10 menit (instal torch/ultralytics dan ekspor OpenVINO di sandbox).
   - Kalau berhenti dengan pesan "kebijakan jaringan sbx belum diatur", perlu satu perintah `sbx policy init ...` di laptop. Tanyakan dulu ke Zamn, karena ini setelan sbx di akunnya.
4. (Sudah 2 Des: ketiga node 2.0.3.) Kalau ada node lain: flash lewat USB, lalu atur Wi-Fi. Cek MAC dulu karena nomor port berubah tiap colok.
   ```sh
   ~/.platformio/packages/tool-esptool/esptool --port /dev/ttyACM0 chip-id     # cocokkan MAC dengan tabel di bawah
   pio run -d firmware -t upload --upload-port /dev/ttyACM0
   ~/.platformio/penv/bin/python tools/esp_config.py /dev/ttyACM0 --id cam-1 \
       --ssid "STB-CAM" --password "<STB_AP_PASS di deploy/secrets.env>" --ssid "Server" --password "<password Wi-Fi Server>" \
       --url ws://armbian.local:8081/ws/camera
   ```
5. Buka SGSM `https://192.168.2.105:8443`.
   - Kamera & jalur frame: ketiga node online, ±15 fps.
   - Pre & post-processing → Kamera & sensor: sensor terbaca (cam-3 OV2640, cam-1 dan cam-2 OV5640). Ukuran gambar VGA.
   - Insiden & APD: engine berjalan.

| Node | MAC | Sensor | Firmware terakhir | Catatan |
|---|---|---|---|---|
| cam-1 | D8:85:AC:D3:E7:40 | OV5640 | 2.1.1 (2 Des) | 14,4 fps di Wi-Fi Server. Masalah lama 1,5–3,9 fps tidak muncul lagi |
| cam-2 | D8:85:AC:D6:FF:DC | OV5640 | 2.1.1 (2 Des) | 13,4 fps |
| cam-3 | D8:85:AC:D6:FA:A8 | OV2640 (pengganti, kabel OV5640 sobek) | 2.1.1 (OTA 2 Des) | 15 fps. Semua uji 28 Nov memakai node ini |

## B. Uji hardware (sambil menunggu orang, ±45 menit)

1. **cam-1 lambat (kemungkinan sudah beres).** 2 Des dengan firmware 2.0.3: 14,2 fps. Kalau di lokasi tes turun lagi, baru lakukan uji di bawah.
   - Kalau cam-1 masih jauh lebih rendah: tukar modul OV5640 cam-1 ↔ cam-2. Masalah ikut modul berarti modulnya, tetap di cam-1 berarti board-nya.
   - Coba juga adaptor/kabel daya lain untuk cam-1.
2. **Panas OV5640.** Satu node OV5640 di dalam kotak tertutup selama 30 menit. Catat: kabut ungu di gambar, fps turun, node restart, rasa panas di modul.
3. **Kedip lampu.** Firmware 2.1 sudah memasang anti-kedip 50 Hz di ketiga node (cek kolom "Setelan sensor yang dipakai" di SGSM). Arahkan kamera ke area di bawah lampu lab. Kalau masih ada garis terang-gelap bergerak, coba "Deteksi otomatis" di node itu dan bandingkan.

## C. Uji sistem dengan orang (±60 menit)

Untuk setiap skenario: SGSM → Insiden & APD → isi nama sesi → **Mulai rekam**, jalankan skenario, **Hentikan rekaman**. Utamakan node OV5640 untuk menyetel angka, karena cam-3 memakai sensor lain.

| # | Skenario | Yang dilihat |
|---|---|---|
| 1 | 1 orang lengkap (helm + rompi) berdiri 1,5 / 3 / 5 m, 1 menit | Tidak ada insiden. Label PAKAI. Di jarak berapa mulai "terlalu jauh" |
| 2 | Lepas helm 30 detik, lalu pakai lagi | Insiden ±3–5 dtk, buzzer 3 dtk, bunyi ke-2 setelah 30 dtk, stop ±2 dtk setelah dipakai |
| 3 | Helm dipegang di tangan / ditaruh di meja | TIDAK PAKAI |
| 4 | Lepas rompi | Insiden rompi |
| 5 | 2 orang, 1 tanpa helm; lalu berdempetan / saling menutupi | 1 insiden, 1 pelanggar. Saat berdempetan "tidak bisa dinilai", bukan alarm palsu |
| 6 | Keluar-masuk kamera tanpa helm | Insiden tetap satu, buzzer tidak dobel |
| 7 | Tombol mute saat buzzer bunyi | Tidak ada bunyi ke-2, insiden tetap tercatat |
| 8 | Jalan cepat / menoleh / membungkuk | Angka "Tajam" untuk batas kabur |
| 9 | Laju foto tetap 1 fps (Pre & post-processing → Kamera & sensor), ulangi #1 dan #2 | Mode lambat, insiden ±7 dtk, hitung alarm palsu |
| 10 | Cabut daya node saat ada insiden | Mode putus, insiden tetap terbuka, lanjut saat node kembali |

## D. Selesai

1. Unduh rekaman dari SGSM → Insiden & APD, simpan di laptop (`results/sesi/`).
2. Hentikan penagihan:
   ```sh
   bash deploy/selesai_tes.sh
   ```
   Rekaman dihentikan, link STB → sbx dijeda, sandbox berhenti (tidak dihapus).
3. Setelah itu, angka-angka disetel dari rekaman: `python3 engine/replay.py FILE --quiet --set temporal.helmet.window_n=5`.

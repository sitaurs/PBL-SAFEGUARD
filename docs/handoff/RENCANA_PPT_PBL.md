# Rencana PPT PBL SafeGuard APD

Draf 3 (2 Des 2026). Susunan dari Zamn: apa yang kita buat → SafeGuard itu apa → blok diagram → alur kerja → IoT/WSN → AI → Mobile. PSD hanya di slide cadangan. Belum ada slide yang dibuat.

## 1. Pegangan

- Bahasa Indonesia, kalimat sederhana. Satu slide satu pesan, judul berupa kalimat kesimpulan.
- Angka hanya dari pengukuran yang tercatat di proyek. Hasil simulasi ditulis "simulasi", rencana ditulis "rencana".
- Blok diagram dan alur kerja memakai gambar yang sama warnanya: node = hijau, STB = biru, cloud = ungu, aplikasi = oranye. Slide IoT/AI/Mobile memakai warna bagiannya, jadi penonton tahu sedang di blok mana.
- File PPTX baru yang bisa diedit. File lama tidak ditimpa. Slide yang dipotong disimpan sebagai cadangan setelah Terima Kasih.
- Setiap slide dicek sebagai gambar (teks tidak terpotong, tidak bertumpuk) sebelum diserahkan.

## 2. Susunan slide (21 slide inti)

### Pembuka

| # | Judul | Isi |
|---|---|---|
| 1 | Cover | Judul, kelompok, anggota, prodi, dosen |
| 2 | Apa yang kita buat | Satu kalimat: sistem yang otomatis menegur orang yang tidak memakai helm atau rompi di area kerja. Masalahnya: pengawasan manual tidak bisa terus-menerus. Data kecelakaan kerja (**perlu sumber**, dicari dan dikutip) |
| 3 | SafeGuard itu apa | Yang dipantau: helm dan rompi. 4 fitur: deteksi otomatis lewat kamera, buzzer menegur di lokasi, insiden tercatat, PIC diberi tahu lewat aplikasi |

### Blok diagram dan cara kerja

| # | Judul | Isi |
|---|---|---|
| 4 | Blok diagram | 4 blok: node kamera ×3 (ESP32-S3, kamera, buzzer, OLED, tombol) → STB edge gateway (gateway, decision engine, SGSM) → cloud Docker Sandbox (YOLO) → aplikasi Android. Panah diberi label data yang lewat. Draf: lihat bagian 3 |
| 5 | Alur kerja | 7 langkah bernomor di atas blok diagram yang sama: (1) node memotret ±15 foto/detik → (2) dikirim ke STB lewat Wi-Fi → (3) STB meneruskan ke cloud → (4) YOLO mencari orang, helm, rompi → (5) hasil kembali ke STB, ±0,4 detik dari foto tiba → (6) STB menilai tiap orang dan memastikan selama beberapa detik → (7) buzzer bunyi, insiden tercatat, aplikasi diberi tahu |
| 6 | Contoh kejadian | Garis waktu: detik 0 orang masuk tanpa helm → ±4 dtk buzzer bunyi 3 dtk → ±34 dtk bunyi ke-2 kalau masih belum pakai → pakai helm → ±2 dtk kemudian insiden selesai. Plus: kalau tombol mute ditekan, buzzer berhenti |

### IoT / WSN (warna node + STB)

| # | Judul | Isi | Bahan |
|---|---|---|---|
| 7 | Node: sensor dan aktuator nirkabel | ESP32-S3 + kamera OV5640 (cam-3 OV2640), relay buzzer GPIO14, OLED GPIO41/42, tombol GPIO21. Foto node dan kotak | **perlu foto** |
| 8 | Jaringan: 3 node ke 1 gateway | Topologi star (WSN, STB = sink node). Wi-Fi 2,4 GHz + WebSocket. Token per node, heartbeat tiap 5 dtk, sambung ulang otomatis, cari gateway otomatis (mDNS) | ada |
| 9 | Edge gateway: kenapa lewat STB | Tugas STB. Langsung ke cloud 1–1,5 fps (24 Nov) vs lewat STB 12–15 fps (2 Des). Alarm dan insiden tetap aman saat internet putus | ada |
| 10 | Node dikelola dari jauh | Setelan dikirim STB dan dilaporkan balik node, update firmware lewat Wi-Fi + kembali otomatis kalau gagal, safe mode, SGSM (2 screenshot) | ada |
| 11 | Hasil uji IoT | Tabel 3 node: fps, ukuran foto, waktu kirim. Latensi STB → hasil p50 ±385 ms. Beban STB: engine 2,4 % satu core | ada |

### AI (warna cloud + STB)

| # | Judul | Isi | Bahan |
|---|---|---|---|
| 12 | Model YOLO11s dilatih sendiri | Dataset 3258 / 1949 gambar, kelas helm/orang/rompi, mAP50 93,96 (v3) / 97,44 (v1). Jalan di cloud dengan OpenVINO, ±150 ms per foto | ada |
| 13 | Pre-processing | Sensor (anti-kedip 50 Hz) → VGA 640×480 → letterbox 640×640 → BGR ke RGB → normalisasi /255. Yang sengaja tidak dipakai dan alasannya | ada |
| 14 | Post-processing | Dari kotak YOLO ke PAKAI / TIDAK PAKAI / TIDAK BISA DINILAI: keyakinan per kelas, nomor tetap per orang, helm dipasangkan ke kepala pemiliknya (helm dipegang = tidak pakai), orang terlalu jauh/tertutup = tidak bisa dinilai | ada |
| 15 | Satu foto salah tidak memicu alarm | Konfirmasi 4 dtk (7 dtk saat kamera lambat), ≥80 % foto TIDAK PAKAI = melanggar, ≥90 % PAKAI = aman lagi. 1 kamera = 1 insiden, buzzer 3 dtk, maks. 2 kali | ada |
| 16 | Hasil uji AI | Sekarang: simulasi (alarm palsu 0 di 5–15 fps, alarm ±3,5 dtk). Nanti: 10 skenario dengan orang | simulasi ada, **uji orang menunggu** |

### Mobile (warna aplikasi)

| # | Judul | Isi | Bahan |
|---|---|---|---|
| 17 | Pengguna aplikasi | PIC, penanggung jawab, mandor, kepala lab, dosen, dan haknya masing-masing | ada (rencana) |
| 18 | Fitur dan tampilan | Daftar insiden, status kamera, mute buzzer, notifikasi, setelan WhatsApp. Screenshot | **perlu dari teman** |
| 19 | Alur data aplikasi | APK ↔ API (STB atau VPS) ↔ decision engine. Notifikasi real-time, login | **perlu keputusan backend** |

### Penutup

| # | Judul | Isi |
|---|---|---|
| 20 | Kesimpulan dan pengembangan | 1 kesimpulan per bagian (IoT, AI, Mobile). Rencana: WhatsApp (GOWA), backend, tracking ByteTrack, kotak node |
| 21 | Terima kasih | – |

**Cadangan tanya jawab** (setelah Terima Kasih): PSD (filter waktu + simulasi A/B/C), kenapa YOLO tidak di STB, IoT itu apa dan kenapa SafeGuard termasuk IoT, OV2640 vs OV5640, normalisasi citra, perilaku di 1 fps, biaya dan batas sandbox 23 jam, keamanan (token per node, HTTPS SGSM, LAN saja), kendala selama pengerjaan.

**Demo:** langsung, ditambah video cadangan 1–2 menit di dalam PPT (direkam saat kerja kelompok).

## 3. Draf blok diagram (slide 4–5)

```mermaid
flowchart LR
  subgraph NODE["Node kamera x3 - ESP32-S3"]
    CAM["Kamera OV5640"] --> MCU["ESP32-S3"]
    BTN["Tombol mute"] --> MCU
    MCU --> OLED["OLED status"]
    MCU --> BUZ["Relay + buzzer"]
  end
  subgraph STB["STB - Edge Gateway"]
    GW["Gateway"] --> ENG["Decision engine"]
    ENG --> DB[("Insiden")]
    SGSM["SGSM - web pengelola"]
  end
  subgraph CLOUD["Cloud - Docker Sandbox"]
    YOLO["YOLO11s"]
  end
  APP["Aplikasi Android - PIC"]
  MCU -- "1-2: foto JPEG 15 fps, Wi-Fi" --> GW
  GW -- "3: foto + nomor urut" --> YOLO
  YOLO -- "4-5: kotak orang/helm/rompi" --> GW
  ENG -- "7: perintah buzzer" --> MCU
  ENG -- "7: insiden, status" --> APP
```

## 4. Keputusan yang perlu dijawab

1. Judul resmi, nama kelompok, anggota, prodi/kelas, dosen pembimbing (untuk cover).
2. Berapa menit dan berapa presenter? Usulan 3 orang: IoT/WSN, AI, Mobile, pembuka dan alur kerja dibawakan presenter IoT.
3. Ada template atau logo kampus yang wajib? Kalau tidak: desain terang atau gelap?
4. Foto node/kotak dan screenshot APK disiapkan siapa?

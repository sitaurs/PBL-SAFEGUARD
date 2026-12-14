# Rencana integrasi SafeGuard

Pembaruan pelaksanaan 13 Desember 2026: engine kini berjalan di SBX, dengan agen
kontrol di STB dan ACK node yang sudah diperiksa. Rincian implementasi dan batas
verifikasi ada pada [pemasangan engine SBX](ENGINE_SBX.md). Bagian status lama di
bawah merekam keadaan sebelum pengalihan; R2 dan uji APK tetap belum tuntas.

Status: implementasi bertahap; sebagian sudah berjalan, perpindahan engine belum selesai.
Disusun 11 Desember 2026. `UNIFIED_SBX.md` mencatat susunan deployment sebelumnya.

## Status pelaksanaan 11 Desember 2026

- Backend API dan YOLO berada di SBX `safeguard-unified-2`; liveness API dan YOLO
  memberi respons sehat. Pada pemeriksaan terakhir, YOLO melihat **0 kamera online**.
- Worker WhatsApp juga sudah berjalan di SBX (`SG_WORKER_POLL_S=0.25`); liveness API
  mengembalikan 200 dan antrean WA kosong saat mulai. Worker memakai antrean Neon
  bersama dengan klaim `FOR UPDATE SKIP LOCKED`, jadi dua proses worker pada DB
  yang sama tidak mengambil job yang sama. Health GOWA merespons 200. Worker VPS
  lama belum dapat dipastikan berhenti karena koneksi SSH yang tersedia gagal
  autentikasi atau timeout.
- Daftar insiden di backend sudah memakai satu query kelompok untuk foto bukti.
  Sesudah perubahan diterapkan ke SBX, pengukuran baca/serialisasi 20 insiden
  (18 bukti) turun dari 3.361,6 ms dengan query per bukti menjadi 178,6 ms dengan
  query kelompok. Ini waktu bagian pengambilan/serialisasi bukti, bukan waktu
  seluruh layar atau SLA.
- Generator kontrak Android memakai `docs/api/openapi.yaml`; file itu dan salinan
  arsip kontrak saat ini identik.
- APK Android 1.5.3 sudah dirakit dari perubahan layar detail: informasi utama
  tampil lebih dulu, riwayat dan status WhatsApp dimuat bersamaan, gambar yang
  pernah dibuka disimpan di cache memori aplikasi, dan koneksi live pertama tidak
  mengulang GET kamera. Klien juga mendukung pengambilan foto lewat signed URL
  tanpa meneruskan bearer token ke object storage. APK belum terpasang pada HP
  karena tidak ada perangkat ADB yang tersambung saat pengerjaan.
- Mode perbandingan engine SBX tanpa alarm/WhatsApp sudah disiapkan di kode,
  tetapi belum dijalankan. Ia membutuhkan salinan `pipeline.json` terbaru yang
  sama dengan SGSM; berkas itu belum tersedia di workspace SBX.
- Engine keputusan masih di STB. STB tidak terjangkau dari jaringan kerja dan
  tidak ada kamera yang tersambung ke YOLO, sehingga hasil pembanding, kontrol
  buzzer dua arah, serta pemindahan satu kamera belum dapat dikonfirmasi.
- Worker VPS lama belum dapat dipastikan berhenti; GOWA tetap di VPS, dan storage bukti produksi
  masih adapter HTTPS ke penyimpanan privat VPS. Ada 100 bukti pada Neon dengan
  ukuran terdaftar total 2,73 MB. Adapter Cloudflare R2, boto3 dan
  signed URL sudah dipasang di SBX; URL signing lolos uji offline dengan kredensial
  contoh. R2 belum diaktifkan karena bucket, Account ID dan token privat belum ada.
  Tidak ada pesan WhatsApp uji yang dikirim.

Bagian berikut tetap menjadi target arsitektur dan urutan kerja; perubahan di atas
belum berarti seluruh sistem sudah dipindahkan atau diuji terpadu.

## Pembagian tugas yang dituju

| Tempat | Tugas |
|---|---|
| Node ESP32-CAM | Mengambil gambar, menjalankan buzzer, tombol mute, OLED dan ACK perintah |
| STB | Gateway stream, koneksi dan status node, penerusan kontrol dan ACK, SGSM/OLED gateway |
| SBX | YOLO, engine keputusan, anotasi gambar, backend API, live/event hub, pengirim notifikasi |
| Neon | Pengguna/role/area, registry kamera, konfigurasi keputusan, insiden, catatan perintah dan pengiriman |
| Object storage privat | Foto bukti dan thumbnail permanen, dengan retensi yang ditentukan kemudian |
| VPS | GOWA dan sesi WhatsApp; reverse proxy dapat dipertahankan sebagai alamat API stabil |
| APK/web | Menampilkan data/live dan mengirim tindakan sesuai role dan area |

YOLO, engine, dan API berada dalam SBX yang sama, tetapi pekerjaan berat dan I/O
dipisahkan agar inferensi, anotasi, unggahan, dan pengiriman WA tidak menahan
event loop API. Mulai dengan proses/worker yang diperlukan untuk tiga kamera;
penambahan broker atau server video diputuskan berdasarkan hasil ukur.

## Aturan agar hasilnya konsisten

1. Hanya engine aktif di SBX yang memutuskan awal/akhir pelanggaran dan pengingat.
   Engine STB berhenti mengeluarkan keputusan setelah perpindahan dinyatakan berhasil.
2. YOLO menghasilkan observasi; engine memakai filter temporal yang sama dengan
   implementasi sekarang. Nilai ambang tidak diubah diam-diam untuk mengejar kecepatan.
3. Satu frame memiliki identitas yang mencakup gateway, kamera, sesi stream, nomor
   frame dan waktu penerimaan. Nomor frame saja tidak cukup setelah reconnect/reboot.
4. Foto bukti dibekukan dari frame yang mengonfirmasi insiden. Anotasi dibuat oleh
   satu modul di SBX; APK dan web tidak menghitung atau menggambar ulang bbox sendiri.
   Live dan bukti dapat dibandingkan menggunakan ID frame. Live pada waktu lain
   memang menampilkan frame lain. Label observasi dan status insiden dibedakan.
5. Pengolahan gambar khusus OV2640 dipertahankan sesuai sensor/konfigurasi terdaftar,
   diterapkan sekali pada jalur yang menjadi masukan YOLO dan sumber gambar tampilan.
   Tidak menebak tipe sensor hanya dari nama cam-1/cam-2/cam-3.
6. Frame live yang usang boleh dilewati. Insiden, perintah, dan status pengiriman
   dicatat dan dipulihkan. Klien lambat tidak menahan kamera/klien lain.
7. Alarm dan live tidak menunggu unggahan foto atau pengiriman WA.
8. Foto bukti permanen berada di object storage. Cache frame SBX dan masa berlaku
   URL foto adalah hal sementara; URL kedaluwarsa tidak menghapus fotonya.
9. Status perintah diterima server, diterapkan node, pesan diterima GOWA, delivered,
   dan read adalah status yang berbeda. UI dan laporan tidak menyamakannya.

## Alur yang akan dibuat

### Stream dan keputusan

Node -> router -> STB -> WSS SBX -> YOLO -> engine per kamera.

STB mempertahankan koneksi cloud dan identitas gateway. SBX menerima frame
terbaru tanpa menumpuk video lama. Hasil yang terlambat/tidak sesuai urutan tidak
memundurkan keadaan engine. Frame terlalu lama dan observasi kosong tidak boleh
dipakai untuk membuka pelanggaran baru.

Sesudah keputusan: kirim kontrol alarm, dorong pembaruan APK/web, bekukan foto,
catat insiden/pengiriman, lalu mulai pekerjaan notifikasi dan penyimpanan.

### Alarm dua arah

Engine SBX -> kanal kontrol gateway -> STB -> node -> ACK -> STB -> SBX -> APK/SGSM.

Kanal kontrol dipisahkan dari pengiriman frame besar. Pesan membawa command ID,
gateway/camera ID, incident ID, aksi, durasi dan masa berlaku. Reconnect tidak
menjalankan ulang perintah yang sudah diproses atau kedaluwarsa. Durasi maksimum
buzzer serta tombol mute tetap bekerja di node.

Tombol node -> STB -> event mute -> engine SBX -> status terbaru ke APK/SGSM.
Event kontrol yang belum dikonfirmasi disimpan terbatas di STB untuk sinkronisasi.
Perubahan keadaan diproses satu per satu per kamera dengan pemeriksaan versi/ID.

### APK/web dua arah

- REST: login, daftar/detail, konfigurasi, penanganan dan permintaan akses foto.
- Live WSS: frame terbaru yang sudah dianotasi, dari layanan live SBX setelah auth.
- Event WSS: perubahan insiden, node, alarm dan pengiriman; klien tidak mengulang
  pengambilan seluruh daftar setiap kali ada perubahan kecil.
- Saat reconnect, ambil snapshot/delta sesuai cursor/version. Bila cursor habis,
  muat ulang snapshot agar perubahan selama offline tidak hilang dari tampilan.
- Tindakan APK -> backend cek role/area -> engine -> STB -> node -> ACK -> event APK.
- Identitas dan izin tetap diperiksa saat membuka dan memvalidasi ulang sesi live.
  Pemeriksaan REST yang sama tidak diulang berlapis sebelum frame pertama.
- Bila REST memakai domain reverse proxy VPS, backend dapat memberikan URL live
  SBX yang diizinkan dan berumur terbatas, agar media tidak harus memutar via VPS.
  Token live dibatasi pengguna/kamera/sesi; token admin tidak masuk APK atau URL.

### WhatsApp dua arah

Insiden dan catatan pekerjaan awal disimpan dalam satu transaksi Neon. Setelah
commit, pengirim SBX langsung dibangunkan. Pemeriksaan periodik hanya untuk
pemulihan pekerjaan tertinggal, bukan penyebab menunggu sebelum setiap pesan.

Pengirim memakai JPEG bukti yang sama dengan tampilan frame tersebut, lalu
memanggil API GOWA di VPS. JPEG yang sudah tersedia dapat langsung dipakai;
pengiriman normal tidak perlu mengunduh ulang foto melalui backend/VPS storage.
Unggah object storage berjalan terpisah dengan status pending/stored/failed dan
retry. Pekerjaan yang menunggu bukti tidak menahan insiden siap kirim lainnya.

Catatan kerja dan buffer foto sementara diperlukan sampai pekerjaan selesai.
Saat restart, pekerjaan dipulihkan dari catatan dan foto yang sudah tersimpan.
Jika file belum berhasil tersimpan, tampilkan pending/failed secara jujur; jangan
menjanjikan pemulihan foto yang hanya ada di RAM setelah sandbox dibuat ulang.

Setiap pengiriman memakai identitas insiden/penerima/jenis pengiriman. Semua worker
harus memakai Neon yang sama; job diklaim memakai row lock `SKIP LOCKED` dan status
`sending` disimpan sebelum request keluar, sehingga hanya satu worker memproses satu
job. Jangan jalankan salinan antrean pada database lain. Setelah worker SBX terpantau,
worker VPS dapat dihentikan ketika akses server tersedia. Respons tidak pasti tidak otomatis dikirim ulang karena dapat
menggandakan pesan; status unknown direkonsiliasi memakai receipt/provider ID.

GOWA -> webhook terverifikasi -> backend SBX -> status Neon -> event APK.
Tahap ini mencakup accepted/delivered/read dan balasan masuk. Tindakan melalui
teks balasan WA baru diaktifkan setelah aturan identitas PIC, area, ID insiden dan
konfirmasi tindakannya disepakati; tidak menafsirkan teks bebas sebagai perintah alarm.

### Foto permanen

SBX -> bucket object storage privat: JPEG bukti serta thumbnail.
Neon menyimpan object key, hash, dimensi, frame ID dan status upload.
APK mendapat URL sementara setelah pemeriksaan akses, lalu mengambil foto langsung
dari object storage. Cache APK privat per akun menggunakan ID/hash dan dibersihkan
saat logout. Akses baru pada foto tetap melewati pemeriksaan izin backend.

Target storage adalah Cloudflare R2 Standard, privat, dengan S3 API, region `auto`,
endpoint `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`, serta token Object Read &
Write yang dibatasi ke bucket bukti ini saja. Free tier saat ini mencakup 10 GB-month,
1 juta operasi Class A, 10 juta operasi Class B, dan egress internet gratis; pemakaian
di atas kuota ditagih. R2 credentials dan bucket belum dibuat dari workspace ini.
Retensi ditetapkan agar foto bukti tidak terhapus otomatis. Saat migrasi, pertahankan
`SG_STORAGE_URL` dan `SG_STORAGE_TOKEN` lama sebagai fallback baca sampai
`backend/scripts/migrate_evidence_to_s3.py --apply` selesai dengan `errors=0` dan
semua foto terverifikasi di R2. Setelah itu URL/token lama boleh dilepas. Skrip tidak
menghapus objek di VPS. Foto VPS lama tetap dapat dibaca selama fallback disetel.

Rujukan R2 resmi: https://developers.cloudflare.com/r2/pricing/,
https://developers.cloudflare.com/r2/api/s3/presigned-urls/,
https://developers.cloudflare.com/r2/get-started/s3/.

## Urutan pengerjaan

1. **Samakan kontrak dan catat pembanding.** `docs/api/openapi.yaml` menjadi kontrak
   runtime aktif untuk REST. Salinan lampiran tim di `contracts/backend-v1/`
   dipertahankan sebagai arsip. Generator Android dan tes backend diarahkan ke
   kontrak runtime yang sama. Protokol WSS gateway/live/event dan webhook ditulis
   sebagai schema/protokol berversi yang terhubung dengan kontrak tersebut.
   Pertahankan endpoint/field v1 yang sudah dipakai; tambahan dibuat kompatibel.
   Catat juga query DB, TTFB, ukuran respons dan waktu frame pertama.
2. **Perbaiki hambatan API dan APK.** Hilangkan query foto per baris, pakai query
   kelompok dan indeks yang sesuai hasil ukur. Tampilkan detail utama/foto tanpa
   menunggu timeline dan status WA. Muat bagian tambahan secara paralel, gunakan
   thumbnail/cache privat, dan batalkan pekerjaan layar yang sudah ditinggalkan.
   Pangkas pemeriksaan kamera berulang sebelum WebSocket.
3. **Siapkan engine, anotasi, dan kontrol SBX tanpa efek ganda.** Gunakan logika
   `engine/core.py` dan filter yang sudah ada. Jalankan pembandingan tanpa mengirim
   alarm/WA kedua. Pindahkan konfigurasi keputusan SGSM ke sumber berversi di SBX;
   jangan mempertahankan dua salinan konfigurasi yang sama-sama dianggap utama.
4. **Siapkan penyimpanan dan pengiriman SBX.** Adapter object storage, thumbnail,
   URL sementara, pekerjaan pengiriman yang langsung dibangunkan, dan webhook
   receipt. Pertahankan aturan retry/unknown serta riwayat pengiriman yang lama.
5. **Hubungkan APK, web, SGSM dan OLED.** Semua menerima status engine SBX. SGSM
   tetap mengelola STB/node dan meneruskan pengaturan keputusan ke SBX. Pembaca OLED
   yang memakai API engine lokal mendapat adapter status dari event SBX, disertai
   usia data; adapter ini tidak menjalankan engine keputusan kedua. Saat cloud
   putus, tampilkan stale/offline, bukan menampilkan cache sebagai status baru.
6. **Pindahkan satu kamera, lalu tiga kamera.** Bekukan/akhiri keadaan lama pada
   batas perpindahan yang jelas. Pastikan engine STB berhenti mengeluarkan aksi
   untuk kamera tersebut sebelum engine SBX aktif. Jangan menjalankan dua pengirim
   WA. Pertahankan registry, token, akun, role dan data Neon yang sudah ada.
7. **Uji terpadu dan dokumentasikan.** Uji tiga node bersamaan, perpindahan layar,
   mute node/APK, akses role, reconnect, restart dan kegagalan storage/GOWA. Simpan
   pengukuran, APK dan konfigurasi deployment yang bisa dijalankan kembali.
   Pembaruan image/deploy harus mempertahankan perbaikan setelah recreate,
   bukan hanya menyalin file ke container yang sedang hidup.

## Hasil yang diperiksa sebelum disebut selesai

| Yang diperiksa | Bukti yang harus ada |
|---|---|
| Keputusan konsisten | Rekaman pembanding memberi keputusan yang sesuai logika/config yang sama |
| Gambar konsisten | Frame ID cocok, hash JPEG anotasi bukti cocok dengan frame tampilan yang bersangkutan |
| Alarm tepat node | Command ID dan ACK node tercatat, mute efektif, retry/reconnect tidak menggandakan bunyi |
| WA tepat insiden | ID insiden/penerima jelas, satu kiriman awal, accepted dipisah dari delivered/read |
| APK cepat dibuka | Waktu daftar/detail/foto/frame pertama di HP nyata dibandingkan pembanding |
| Tidak menumpuk | Klien lambat tidak menyebabkan video tertinggal atau alarm tertahan |
| Aman saat gangguan | Putus sambungan terlihat, pekerjaan tidak hilang diam-diam, status unknown tidak diklaim terkirim |
| Bisa dipulihkan | Restart terkontrol dan kembali ke versi sebelumnya tidak membuat dua engine/pengirim aktif |

Pengukuran memakai beberapa percobaan dan median/p95, bukan satu contoh terbaik.
Pisahkan waktu frame diterima, keputusan engine dibuat, perintah dikirim, ACK node,
request GOWA, accepted dan delivered. Jam observasi STB bukan waktu eksposur sensor.
Waktu delivered berasal dari receipt jika tersedia dan bukan jaminan pengguna melihat notifikasi.

Pembanding yang sudah ada: konfirmasi ke GOWA accepted 11,565 detik pada satu uji
cam-3. API daftar 20 insiden 5,309 detik; detail/timeline/notifikasi berurutan
sekitar 5,186 detik; satu foto 4,299 detik, diukur dari VPS. Angka-angka ini bukan
SLA atau pengukuran waktu tampil persis di HP. Target angka akhir ditetapkan dari
hasil ukur jalur baru dan kondisi jaringan, bukan dijanjikan sebelum pengujian.

## Batas perubahan

Penulisan rencana tidak men-deploy, tidak mem-flash firmware, tidak mengganti model,
tidak menghapus foto/data lama, dan tidak mengirim pesan WA. Saat implementasi,
gunakan cabang/versi dan checkpoint deployment yang bisa dipulihkan. Rahasia
gateway, pengguna, GOWA dan object storage tetap di konfigurasi privat.

## Rujukan keputusan

- WebSocket broadcasting/backpressure: https://websockets.readthedocs.io/en/stable/topics/broadcast.html
- Pencatatan pekerjaan dan idempotensi: https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html
- GOWA v9.10 webhook/receipt: https://github.com/aldinokemal/go-whatsapp-web-multidevice/blob/v9.10.0/docs/webhook-payload.md
- R2 harga dan kuota: https://developers.cloudflare.com/r2/pricing/
- R2 signed URL: https://developers.cloudflare.com/r2/api/s3/presigned-urls/
- R2 S3 API: https://developers.cloudflare.com/r2/get-started/s3/
- Neon pooling: https://neon.com/docs/connect/connection-pooling

Untuk koneksi pooler Neon, jangan mengandalkan LISTEN/NOTIFY yang memerlukan sesi
persisten. Pemicu pengirim pada rancangan awal berada dalam layanan SBX; Neon
tetap menjadi sumber catatan durable dan pemulihan.

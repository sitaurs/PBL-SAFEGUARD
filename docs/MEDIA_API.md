# Media live SafeGuard

Login/registry/insiden tetap melalui alamat API yang ditanam pada APK. URL SBX
boleh berganti: aplikasi mengambil tujuan media dari API, menyimpannya 60 detik,
dan memperbaruinya saat reconnect. Password, device token dan token admin
inferensi tidak ditanam pada APK.

## Discovery

`GET /api/v1/cameras/{UUID}/media` dengan `Authorization: Bearer <access_token>`.

```json
{
  "origin": "https://8000-<id-sandbox>.sbx.sandboxes-cloud.docker.com",
  "video_available": true,
  "preferred": "h264",
  "websocket_path": "/api/v1/cameras/<UUID>/live?window=4",
  "video_path": "/api/v1/cameras/<UUID>/video.ts"
}
```

Origin kosong berarti gunakan origin API. Klien hanya menerima origin HTTPS
port 443 tanpa path, query, fragmen, atau userinfo. Discovery dari server yang
sudah dipercaya adalah otorisasi untuk mengirim access token pengguna ke origin
tersebut. Kedua jalur media juga memeriksa sesi, area, kamera enabled, gateway
aktif, dan menolak pemetaan source_camera_id yang ambigu. Pemeriksaan diulang
setiap 10 detik; pencabutan akses menutup koneksi pada pemeriksaan berikutnya.

## JPEG + metadata melalui WSS

`WSS {origin}/api/v1/cameras/{UUID}/live?window=4`, header Authorization sama.
Paket binary: uint32 little-endian panjang JSON, JSON metadata, lalu JPEG.
Metadata membawa identitas kamera, seq, received_at_ms, objects dan people.
ACK setelah render: `{"type":"frame_ack","seq":123}`.

Window 1–8 (default 4), maksimum total packet in-flight 1 MiB. Satu slot pending
menyimpan frame terbaru saja. ACK harus mengacu pada frame yang benar-benar
sudah dikirim; ACK frame terbaru melepaskan slot sebelumnya. Putus jika ACK
tertahan >4 detik. ACK sumber YOLO segera dilakukan setelah validasi; HP tidak
menahan aliran engine atau pelanggan lain. received_at_ms berasal dari SBX,
bukan timestamp sensor yang tersinkronisasi ujung-ke-ujung.

## H.264 melalui HTTPS

`GET {origin}/api/v1/cameras/{UUID}/video.ts`, header Authorization sama.
Respons `video/mp2t` kontinu: H.264 tanpa B-frame, GOP 6, target 1 Mb/s,
maksimum 1,5 Mb/s, encoder CPU 2 thread. Ini MPEG-TS progressive, bukan HLS.
Native Media3 di APK menggambar video dengan bbox hasil SBX dan buffer terbatas.
Label APD menggunakan hasil per-frame YOLO yang sama dengan jalur JPEG;
keputusan insiden temporal tetap dibuat engine.

Satu encoder per kamera ketika ditonton; berhenti 10 detik setelah penonton
terakhir pergi. Antrean setiap penonton dibatasi 12 chunk, masing-masing paling
besar 6.016 byte. Penonton lambat diputus agar tidak menumpuk delay. Pemeriksaan
akses berjalan terpisah dari pengiriman chunk. Tidak ada frame diulang untuk
menaikkan FPS. Resolusi mengikuti frame sumber; uji saat ini 640×480.

Konfigurasi backend: `SG_VIDEO_ENABLED=true`, `SG_VIDEO_FPS=15`,
`SG_VIDEO_THREADS=2`, `SG_MEDIA_ORIGIN=https://...`. Pasang dependency
requirements/backend-runtime.txt (termasuk binary FFmpeg imageio-ffmpeg).
Player memulai dari buffer 50 ms, batas buffer normal 400 ms dan memeriksa
load control setiap 6.016 byte. Header `Server-Timing` memisahkan waktu auth
dan tunggu encoder.
Jika rebuffer menahan kemajuan media terhadap waktu nyata, player sementara
mempercepat 1,10–1,25× untuk mengejar, kemudian kembali 1×.
LiveCamera dan VideoCamera berhenti saat layar ditutup; reconnect H.264 mengambil
ulang sesi/tujuan dan membangun player baru. Mulai APK 1.6.2, H.264 dipilih otomatis dan WebSocket menjadi cadangan.
Cadangan dipilih jika H.264 tidak tersedia, dua kegagalan berturut-turut terjadi,
tidak ada frame awal selama 8 detik, atau frame berhenti lebih dari 5 detik.
Pilihan WebSocket diingat per kamera selama Activity hidup; pengguna bisa
mencoba H.264 lagi. Hanya satu controller transport berjalan per layar.

## Registry dan cache

`GET /api/v1/cameras?enabled=true` menyaring kamera arsip/gateway nonaktif tanpa
menghapus riwayat. Tanpa parameter, API mempertahankan perilaku lama; admin tetap
bisa melihat registry lengkap. Cursor terikat pada filter enabled tersebut.

Metadata halaman disimpan selama Activity hidup dan ditampilkan segera dengan
waktu pembaruan; request baru menyegarkannya. Ini bukan klaim kamera masih
online. Foto immutable disimpan privat per origin+akun+ID/hash: RAM 12 MiB,
disk 40 MiB, dihapus saat logout. Foto daftar yang belum terlihat tidak
mengantre sebelum foto yang sedang dibuka. Backend memeriksa akses sebelum
menggunakan cache evidence 32 MiB/300 detik; koneksi HTTPS storage dipakai ulang.

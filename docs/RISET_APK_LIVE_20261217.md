# Riset live dan respons APK SafeGuard — 17 Desember 2026

Permintaan: rencanakan perbaikan FPS APK, kamera duplikat, loading daftar/foto,
dan UI. Kapasitas target pengguna 16 vCPU/32 GiB. Tidak ada reset data atau
migrasi kapasitas yang dilakukan dalam riset ini; sandbox produksi yang terakhir
diperiksa masih safeguard-unified-2 (8 vCPU/16 GiB).

## Temuan dari sistem yang ada

- Kamera API mengembalikan enam entri: cam-1/2/3 pada gateway saat ini, serta
  cam-1/2/3 pada gateway lama dengan enabled=false. Jadi kartu yang tampak
  duplikat adalah registry berbeda, bukan bukti dua stream fisik per kamera.
- ApiActivity.network menghapus seluruh body saat memulai request. Navigasi
  ulang memuat daftar/detail dari jaringan, sehingga loading kosong berulang.
- Detail kamera menunggu GET kamera selesai sebelum membuka WebSocket. Foto
  insiden diambil setelah detail selesai. Cache foto hanya di memori Activity.
- Live memproksikan ACK tampilan HP ke sumber SBX. Hanya satu frame menunggu
  ACK; ini berpotensi membatasi throughput sebesar waktu bolak-balik aplikasi.
  Belum ada pengukuran lengkap yang mengisolasi rendering HP dan setiap hop.
- Paket live berisi JPEG+metadata; LiveCamera mendecode dan menggambar bbox
  pada bitmap. Timestamp perhitungan FPS dimulai sebelum koneksi berhasil,
  sehingga angka awal juga mencakup waktu tunggu koneksi.
- Worktree mobile-live-performance memiliki rancangan LiveWindow yang belum
  selesai/di-commit. Belum dianggap lulus atau di-deploy. Jangan menimpa
  pekerjaan itu saat menerapkan perbaikan berikutnya.

Pengukuran dari laptop melalui alamat API stabil, satu sesi, 17 Desember:

| Operasi | Waktu |
|---|---:|
| GET daftar kamera | 1.543 ms |
| GET daftar insiden (20) | 2.177 ms |
| GET detail kamera | 1.559 ms |
| GET detail insiden | 1.783 ms |
| GET foto bukti 32.737 byte | 3.671 ms |

Angka merupakan total request dari klien, bukan isolasi waktu query Neon,
CPU API atau pengambilan storage. Satu sampel bukan distribusi p50/p95.
Pengukuran stream awal dihentikan saat pengguna meminta perencanaan; tidak ada
angka FPS baru yang dapat diklaim dari percobaan itu. JSON tersimpan lokal di
results/mobile-performance-20261217/baseline.json (tidak di Git).

## Kandidat utama yang disarankan untuk diuji

Untuk Android Java dan hosting SBX sekarang, uji H.264 berkemasan MPEG-TS melalui
respons HTTPS kontinu, diputar Media3 ExoPlayer native. Ini berbeda dari HLS:
tidak menunggu playlist dan sejumlah segmen terlebih dahulu. Dukungan MPEG-TS
progressive di ExoPlayer terdokumentasi; latensi pipeline kita belum diukur.

Node → STB → SBX/YOLO → frame+observasi → renderer bbox → encoder H.264 →
HTTPS stream → Media3 APK.

- Encode sekali per kamera yang ditonton, bukan setiap penonton. Gunakan
  pengaturan latensi rendah, tanpa B-frame, keyframe pendek, header konfigurasi
  berulang, output segera di-flush, dan timestamp frame yang benar.
- Klien baru mulai dari header dan keyframe yang valid. H.264 tidak boleh
  diperlakukan seperti JPEG: membuang sembarang paket/frame dependennya dapat
  merusak decode. Klien yang tertinggal harus resinkron pada keyframe/reconnect;
  antrean dibatasi, bukan dibiarkan menambah delay tanpa batas.
- Encoder dijalankan pada proses/worker tersendiri, dengan batas CPU dan
  antrean, sehingga penonton lambat tidak menahan inferensi/alarm/foto.
- Bbox dari satu renderer server. Foto insiden tetap diambil dari frame
  konfirmasi asli beserta identitasnya, tidak di-screenshot dari video player.
  Status per-frame dibedakan dari insiden temporal.
- HTTPS publik dari Docker, reverse proxy, serta player dapat melakukan
  buffering. Semua tahap harus diukur; dukungan container saja tidak menjamin
  latensi rendah. Batasi buffer, tangani sumber macet dan pergantian resolusi.
- Preview web dapat mempertahankan WebSocket JPEG sebagai fallback. MPEG-TS
  progressive bukan format yang dijamin dapat dimainkan langsung oleh semua
  browser. WebRTC/HLS tetap kandidat bila diperlukan satu player lintas platform.

API stabil tetap menjadi sumber login, area, registry, insiden dan penerbitan
izin media. APK memperoleh URL media SBX dinamis setelah otorisasi. Semua jalur
langsung memeriksa hak kamera/area dan sesi; tidak memakai token admin di APK.
Jika URL langsung tidak memberi hasil lebih baik, gunakan jalur proxy yang
stabil. Bypass VPS bukan jaminan ping atau throughput lebih baik.

## Alternatif

| Metode | Keputusan riset |
|---|---|
| JPEG WSS diperbaiki | Pembanding/fallback; ubah flow control menjadi beberapa frame in-flight yang terbatas, simpan hanya frame unsent terbaru; reset hitungan FPS saat frame pertama |
| H.264 MPEG-TS lewat HTTPS + Media3 | Kandidat utama uji Android pada SBX sekarang; perlu membuktikan waktu mulai, buffer, resinkron dan pemakaian CPU |
| H.264 WebRTC | Kandidat bila dibutuhkan adaptasi media dan web yang lebih lengkap; periksa konektivitas ICE/TURN lebih dahulu |
| LL-HLS | Android mendukung; alternatif jika toleransi delay lebih longgar, bukan pilihan pertama untuk monitoring yang menuntut delay rendah |

WebRTC membutuhkan jalur media selain HTTP signaling. Port publik cloud SBX
hanya TCP/HTTPS pada dokumentasi yang diperiksa; jangan menganggap publikasi
HTTP 8889 otomatis menyediakan ICE UDP/TCP. TURN dapat membantu, tetapi menambah
relay/jalur dan perlu izin egress yang sesuai. Penambahan 16 vCPU tidak mengubah
batasan konektivitas ini.

## Perbaikan selain format live

1. Monitoring default menampilkan registry enabled milik gateway aktif. Kamera
   nonaktif tersedia sebagai arsip admin; histori tidak dihapus dan scope area
   tidak disatukan hanya berdasarkan nama kamera. Pagination/filter tetap benar.
2. Simpan data layar yang sudah pernah dimuat; tampilkan dengan waktu pembaruan
   sambil refresh di background. Jangan gunakan cache sebagai status online baru.
3. Preload terbatas detail/foto untuk insiden yang terlihat, gunakan thumbnail
   untuk list, cache privat berdasarkan origin+akun+ID/hash, dan hapus saat logout.
   Hindari membocorkan foto antar akun lewat cache. Metadata dan foto immutable
   mempunyai kebijakan cache berbeda.
4. Ukur query Neon, storage fetch, transfer dan decode secara terpisah. Foto
   kecil memerlukan 3,67 detik pada sampel awal; ukuran saja belum menjelaskan
   waktunya. Periksa pooling, RTT, request berantai, akses storage dan cache.
5. Pertahankan halaman/koneksi ketika tab belum benar-benar ditinggalkan sesuai
   lifecycle. Saat menutup live, hentikan koneksi dan encoder on-demand dengan
   grace period terbatas agar tidak terjadi churn berulang.
6. UI baru memakai empat layar utama: beranda ringkas, kartu kamera dengan
   preview, list insiden dengan thumbnail/filter, detail dengan foto dan aksi
   PIC. HTML kiriman pengguna hanya referensi. Kurangi banner teknis, rapikan
   status loading/offline/stale, dan jangan tampilkan layar kosong saat refresh.

## Dasar kapasitas dan validasi

16 vCPU/32 GiB adalah target eksekusi yang diminta pengguna. Jumlah worker YOLO
serta thread encoder ditentukan dari benchmark, tidak diasumsikan memakai semua
CPU untuk YOLO. RAM/CPU lebih besar tidak memperbaiki penantian ACK, RTT, query
berantai, registry lama atau UI yang menghapus data sendiri.

Bandingkan satu kamera dahulu: JPEG diperbaiki vs H.264 HTTPS; opsi WebRTC jika
konektivitas memungkinkan. Catat FPS sumber/hasil/terima/tampil, waktu frame
pertama, umur frame p50/p95, CPU/RAM encoder, bandwidth dan kondisi reconnect.
Ulangi tiga node fisik saat tersedia. Perbandingan klien otomatis bukan pengganti
uji FPS rendering di HP. Jangan menjanjikan subdetik atau 11 FPS layar sebelum
angka perangkat nyata tersedia. Tidak mengirim WA sintetis untuk menguji video.

## Sumber primer

- Docker Cloud: resource baru diperlukan untuk mengganti ukuran; publikasi cloud
  mendukung TCP/HTTPS: https://docs.docker.com/ai/sandboxes/cloud/usage/
- Media3 mendukung MPEG-TS progressive dan Apple LL-HLS:
  https://developer.android.com/media/media3/exoplayer/supported-formats
- Pengaturan live offset dan buffering Media3:
  https://developer.android.com/media/media3/exoplayer/live-streaming
- FFmpeg flush_packets dan pengaturan muxer:
  https://ffmpeg.org/ffmpeg-formats.html
- Koneksi WebRTC dan kebutuhan ICE/TURN:
  https://webrtc.org/getting-started/peer-connections
- MediaMTX: HLS lebih tinggi latensinya daripada WebRTC:
  https://mediamtx.org/docs/read/web-browsers
- Android: jangan mengulang request yang dapat dicache dan tampilkan UI awal:
  https://developer.android.com/topic/performance/appstartup/analysis-optimization
- Android rendering dan biaya menggambar bitmap:
  https://developer.android.com/topic/performance/issues/render

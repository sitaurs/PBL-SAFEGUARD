# Backend dan YOLO pada satu SBX

**Pembaruan 13 Desember 2026:** engine telah dialihkan ke SBX. STB menjalankan
agen kontrol sebagai pengganti engine/bridge lokal. Lihat [pemasangan engine SBX](ENGINE_SBX.md)
untuk alur yang sekarang, verifikasi, dan batas pengujiannya. Bagian berikut adalah
catatan deployment sebelum pengalihan.

Dokumen ini mencatat susunan deployment sebelumnya, saat engine masih di STB.
Rancangan target selanjutnya ada di [Rencana integrasi SafeGuard](RENCANA_INTEGRASI_SAFEGUARD.md).
Rencana tersebut belum diterapkan; jangan membaca catatan deployment ini sebagai target baru.

Engine keputusan dan alarm tetap di STB. Neon tetap menjadi database pusat.
GOWA, sesi WhatsApp dan storage bukti tetap pada VPS. Backend API dan YOLO
berjalan di lingkungan SBX yang sama sebagai dua proses terpisah. Worker
notifikasi tetap dekat GOWA dan storage di VPS, sehingga tidak mengirim gambar
bolak-balik melalui SBX saat pengiriman WhatsApp.

## Jalur gambar

Node -> router -> STB -> YOLO SBX. Frame yang selesai dianalisis disimpan
sementara di cache SBX, maksimal 20 detik / 300 frame / 12 MiB per kamera.
Nomor frame dan waktu penerimaan gateway dikirim bersama frame. Retrieval bukti
mensyaratkan pasangan nomor/waktu yang cocok, tanpa fallback ke gambar lain.

Engine STB menetapkan pelanggaran. Relay mengambil gambar bukti dari cache SBX;
engine memberi anotasi kejadian, menyimpan jurnal dan mengunggahnya ke backend.
Worker notifikasi memakai gambar bukti tersebut. Tidak ada pesan WhatsApp uji.

Live APK memakai `wss://<backend>/api/v1/cameras/{uuid}/live`, autentikasi Bearer
pengguna dan pembatasan area yang sama dengan REST. Backend menghubungkan pengguna
ke stream read-only kamera yang terdaftar. Token admin YOLO tetap di server.
Format frame: u32 little-endian panjang JSON, metadata JSON, lalu JPEG. Metadata
memuat nomor frame, sumber SBX, dimensi, koordinat objek dan penilaian per frame.
APK mengirim `{"type":"frame_ack","seq":N}` setelah frame ditampilkan. Satu frame
menunggu ACK per kamera, penerusnya selalu diganti dengan yang terbaru. Tidak ada
antrean video tanpa batas. Layar berhenti menerima stream saat aplikasi ditinggalkan.

Hasil per frame pada live bukan konfirmasi insiden temporal. Confidence orang
diberi label sebagai confidence orang, bukan tingkat keyakinan pelanggaran.

## Operasional

`python3 deploy/start_unified.py --yolo --worker` menjalankan YOLO, API dan worker
WhatsApp. Di sandbox aktif, worker memakai polling 0,25 detik dan antrean Neon yang
sama; GOWA tetap di VPS. Job diambil dengan row lock `SKIP LOCKED`, sehingga dua
worker yang masih aktif pada Neon yang sama tidak memproses job yang sama.
Setelah sandbox berhenti atau di-resume, jalankan `deploy/sbx_restart.sh
safeguard-unified-2` untuk menyalakan kembali seluruh proses dan memeriksa health.
Perintah `sbx --cloud exec` akan menyalakan sandbox bila sedang berhenti.
Pertahankan stream.env, backend/.env, state/cameras.json, token gateway,
JWT/credential key, dan database Neon. Rahasia tidak masuk Git.

Storage aktif masih HTTPS privat ke VPS. Adapter Cloudflare R2 sudah ada dan dapat
diaktifkan setelah bucket privat serta Account ID/API token R2 disiapkan; saat itu
foto bukti tersimpan di R2, sedangkan URL signed yang diberikan ke klien berlaku
sementara. R2 free tier mencakup 10 GB-month, 1 juta Class A, 10 juta Class B dan
egress gratis; pemakaian di atas kuota ditagih. Selama migrasi, pertahankan
`SG_STORAGE_URL/TOKEN` lama sebagai fallback. Jalankan
`backend/scripts/migrate_evidence_to_s3.py --apply`, pastikan semua bukti berhasil
diverifikasi, baru hapus fallback lama; objek sumber tidak dihapus. Menghapus sandbox
tidak menghapus Neon atau foto yang sudah tersimpan di storage eksternal.

## Pengujian

Backend: `.venv/bin/python -m pytest backend/tests -q` (jalankan dari backend
menggunakan `../.venv/bin/python -m pytest tests -q`). PostgreSQL uji lokal terpisah.
Server: `.venv/bin/python server/source_selftest.py` dan `server/viewer_selftest.py`.
Android: `bash gradlew :app:testDebugUnitTest :app:assembleDebug`.

Uji jaringan nyata memerlukan kamera aktif, STB tersambung dan HP yang dibuka.
Jangan memakai data simulasi sebagai bukti uji lapangan atau mengirim insiden lama
untuk memaksa WhatsApp. Jika engine/server/link terputus, status pemantauan harus
menunjukkan gangguan, bukan dianggap aman.

## Neon pada Docker Cloud

Izinkan hostname pooler dan CNAME regional Neon secara eksplisit pada kebijakan
jaringan sandbox. Koneksi libpq memakai `sslnegotiation=direct`, `sslmode=verify-full`
dan CA sistem. Cara ini memulai TLS langsung agar hostname dapat dikenali jalur
TLS sandbox. Jangan memakai IP Neon tetap, menonaktifkan TLS, atau memindah database.
Referensi: https://www.postgresql.org/docs/17/libpq-connect.html#LIBPQ-CONNECT-SSLNEGOTIATION

## Deployment aktif 11 Desember 2026

- SBX: safeguard-unified-2, sbx_001m9hht163fr1n7m44v84j433a, 8 vCPU / 16 GiB.
- Backend proses uvicorn satu worker, port 8000. YOLO port 8080, 4 proses x 2 thread.
- API pengguna tetap https://safeguard-api.43.156.234.114.sslip.io melalui reverse proxy TLS VPS.
- API langsung: https://8000-001m9hht163fr1n7m44v84j433a.sbx.sandboxes-cloud.docker.com
- Viewer: https://8080-001m9hht163fr1n7m44v84j433a.sbx.sandboxes-cloud.docker.com
- STB: 192.168.2.253. Engine tetap lokal, relay evidence_source=sbx. STB tidak
  terjangkau saat pemeriksaan 11 Desember malam; sambungkan ulang untuk validasi.
- Database, JWT/session keys dan registry Neon dipertahankan. Tidak membuat gateway pengganti.
- Foto masih di storage HTTPS privat VPS; GOWA di VPS; worker sekarang berjalan di
  SBX, worker VPS lama belum terkonfirmasi berhenti. APK 1.5.3 (versionCode 9)
  sudah dibangun, belum dipasang pada HP. Tidak memakai emulator.
- Live API cam-2: 140 frame/35 detik, 3,96 fps, umur frame median 681 ms, maksimum 1146 ms.
  Umur dihitung dari penerimaan server YOLO, bukan waktu eksposur sensor. Ini satu uji singkat.
- Ketiga endpoint preview JPEG merespons 200; sumbernya SBX.
- Bukti lokal yang diambil melalui relay sudah menunjukkan X-Frame-Source=sbx dan exact_frame.
- Tes backend terakhir 59 lulus, viewer 3 lulus, provenance/scoped live 2 lulus;
  regresi HTTP body terpotong 1 lulus; build dan unit test Android lulus.
- TTL sandbox 24 jam dengan aksi stop. Tidak menjanjikan layanan berjalan tanpa batas.

## Perbaikan jalur WhatsApp setelah uji nyata

- Engine mengambil bukti dengan timeout 5 detik melalui task terpisah; alarm tetap berjalan.
- Relay membaca seluruh respons HTTP secara bertahap dengan batas 2 MiB. `read(n)` satu kali
  sebelumnya hanya menerima sebagian paket dan menyebabkan JPEG terpotong. Regresi diuji
  memakai HTTP body yang sengaja dipisah dalam beberapa chunk, harus identik byte demi byte.
- Foto VPS dimiliki UID/GID 10001, sama dengan worker Docker. Layanan storage systemd
  memakai akun host dengan UID/GID tersebut; buat akun host dahulu sebelum menjalankan unit.
  Direktori foto tetap privat, bukan chmod publik.
- Worker memeriksa pekerjaan setiap 0,25 detik, memproses hingga 25 pekerjaan per putaran,
  dan meng-cache pemeriksaan status GOWA 10 detik. Pekerjaan yang menunggu foto tidak
  menahan pemberitahuan lain yang fotonya sudah tersedia.
- Pemberitahuan pertama dari insiden yang dikonfirmasi saat aktif tetap boleh dikirim bila
  insiden baru berakhir saat foto diunggah. Batas umur pemberitahuan tetap berlaku.
  Pengingat untuk insiden yang berakhir tetap dilewati.
- Pengiriman nyata terverifikasi `accepted` untuk cam-2 dan cam-3. Itu konfirmasi provider,
  bukan bukti waktu notifikasi muncul pada HP penerima. Uji yang gagal mengambil foto
  tidak boleh dilaporkan sebagai pengukuran latensi kirim yang berhasil.
- VPS worker image: `safeguard-backend-worker:20261211`. GOWA/sesi tidak dipindahkan.

### Pengukuran nyata cam-3 setelah perbaikan HTTP

Insiden `cam-3-20261211110117-1`, 11 Desember 2026, WIB:

- Konfirmasi pelanggaran (waktu frame): 11:01:17.138.
- Buzzer diperintahkan (log engine): 11:01:17.723.
- Foto selesai disiapkan STB: 11:01:18.872.
- Request unggahan foto masuk backend: 11:01:22.734. Ini bukan waktu commit foto selesai.
- Upaya kirim WA dimulai: 11:01:27.278.
- GOWA menerima: 11:01:28.703 (`accepted`, satu upaya).
- Total konfirmasi ke respons provider: 11,565 detik; buzzer ke provider: 10,980 detik.
- Waktu pesan muncul di HP belum diukur otomatis; jangan menyamakan respons provider
  dengan waktu notifikasi diterima HP. Penanda manual penerima dilaporkan terpisah.
- Pengguna mengonfirmasi pesan sudah masuk di HP. Tidak mencatat stopwatch atau jam
  kemunculan pesan, sehingga latensi tepat sampai HP belum tersedia.

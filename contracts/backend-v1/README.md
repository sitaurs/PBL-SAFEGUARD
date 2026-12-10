# Kontrak backend yang diberikan tim

`openapi.yaml` dan `CONTRACT-NOTES.txt` adalah salinan lampiran pengguna tanggal
10 Desember 2026. Statusnya **0.1.0-draft**, bukan bukti server sudah tersedia.
Salinan asli dipertahankan; klien Android dan bridge tidak mengganti nama field
atau menciptakan endpoint tambahan untuk layanan produksi.

OpenAPI divalidasi dengan `openapi-spec-validator`. Fixture JSON dan bentuk
respons Android dapat dihasilkan ulang:

```bash
.venv/bin/python tools/generate_android_contract.py mobile/android
```

Generator menghasilkan pemeriksaan field wajib, tipe, enum, UUID, timestamp,
batas angka dan struktur respons yang dipakai aplikasi. Pemeriksa kecil ini
bukan implementasi penuh JSON Schema. Validasi serta otorisasi server tetap
dikerjakan backend, termasuk role/area pada setiap request.

Catatan implementasi dan deployment:

- Catatan menyebut maksimum 3 pengingat; schema `NotificationSettings.max_reminders`
  menerima sampai 20. Contoh default adalah 3. Klien mengikuti batas schema;
  tim perlu menyamakan kebijakan dan kontrak sebelum fitur diaktifkan.
- `captured_at` dari STB saat ini memakai waktu observasi/arrival frame, karena
  firmware belum memberikan epoch eksposur tersinkron. Nomor frame dan kualitas
  pencocokan tetap dilaporkan dengan jujur; lihat README bridge.
- Backend HTTPS tim, registry area/kamera/gateway, dan heartbeat STB sudah
  terhubung pada 10 Desember 2026. Kredensial deployment tidak disertakan di Git.
  Infrastruktur database/storage serta adapter GOWA dikelola tim backend;
  pengiriman WhatsApp nyata belum diverifikasi oleh pengujian klien ini.
- Preview awal berupa JPEG snapshot <=1 FPS, tanpa overlay kotak tersinkron.
  Mute dari Android, FCM, dan CSV tidak ditambahkan di luar kontrak.

Sumber teknis yang dipakai untuk implementasi klien:
[OkHttp](https://github.com/square/okhttp),
[Android Keystore](https://developer.android.com/privacy-and-security/keystore).

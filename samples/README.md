# Gambar contoh lokal

Tambahkan gambar JPG yang boleh digunakan untuk pengujian ke folder ini.
Gambar lapangan dan rekaman kamera tidak ikut dipublikasikan bersama kode.

`server/prepare_models.py` memeriksa gambar JPG yang tersedia; jika folder ini
belum berisi gambar, ekspor model tetap dilakukan tanpa pemeriksaan gambar.
Alat seperti `tools/fake_camera.py` memerlukan berkas gambar sesuai argumennya;
lihat `--help`. Hasil pengujian ditulis ke folder lokal `results/` atau lokasi
yang dipilih pengguna, dan diabaikan oleh Git.

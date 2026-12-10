# SafeGuard Backend

FastAPI + PostgreSQL + SQLAlchemy + Alembic. Kontrak: `../docs/api/openapi.yaml` (43 operasi).
Proses: API (`safeguard.main:app`, port 8000, 1 worker ASGI) dan worker WhatsApp (`python -m safeguard.worker`).

## Konfigurasi

Semua perintah di bawah (Alembic, CLI, API, worker) memakai loader yang sama
(`safeguard/config.py`), dengan urutan prioritas:

1. environment proses (`SG_*`),
2. file env: `$SG_ENV_FILE`, default `backend/.env`.

Jadi cukup isi `backend/.env` sekali; variabel environment selalu mengungguli isi file.
Di Linux/sbx file harus mode 600 (proses menolak start bila tidak). Pesan error hanya menyebut
nama variabel, tidak pernah nilainya. Skrip `scripts/backend.sh` tidak lagi men-`source` `.env`.

Jalankan semua perintah dari folder `backend/` (Alembic membaca `alembic.ini` dari sini).

### Linux / sbx

```bash
cd backend
python3 -m pip install -r ../requirements/backend.txt
cp .env.example .env && chmod 600 .env      # isi nilainya
python3 -m alembic upgrade head
SG_ADMIN_PASSWORD='...' python3 -m safeguard.cli create-admin --username admin
python3 -m uvicorn safeguard.main:app --host 0.0.0.0 --port 8000 --workers 1
python3 -m safeguard.worker
python3 -m safeguard.cli check
# atau di sbx: ./scripts/backend.sh start|stop|restart|status|check   (port: SG_PORT, default 8000)
```

### Windows (PowerShell)

```powershell
cd backend
..\.venv\Scripts\python.exe -m pip install -r ..\requirements\backend.txt
Copy-Item .env.example .env                # isi nilainya; batasi akses file ke akun Anda
..\.venv\Scripts\python.exe scripts\localpg.py safeguard_dev   # PostgreSQL lokal dev -> salin URL ke SG_DATABASE_URL
..\.venv\Scripts\python.exe -m alembic upgrade head
$env:SG_ADMIN_PASSWORD = '...'; ..\.venv\Scripts\python.exe -m safeguard.cli create-admin --username admin; Remove-Item Env:SG_ADMIN_PASSWORD
..\.venv\Scripts\python.exe -m uvicorn safeguard.main:app --port 8000 --workers 1
..\.venv\Scripts\python.exe -m safeguard.worker
..\.venv\Scripts\python.exe -m safeguard.cli check
```

### Tes

```bash
python -m pytest tests -q      # PostgreSQL asli (pgserver), DB uji baru tiap run, GOWA mock, tanpa jaringan luar
```
Tes memakai `SG_ENV_FILE` yang tidak ada, sehingga `backend/.env` developer tidak pernah dibaca.

## Batas yang perlu diketahui

### Penyimpanan foto (penting)
Hanya ada adapter **filesystem** (`SG_STORAGE_BACKEND=local`). Foto bukti hanya sepersisten direktori
`SG_STORAGE_DIR`:
- Direktori di dalam filesystem sandbox sbx **hilang** bila sandbox dihapus/dibuat ulang.
- Direktori itu hanya aman bila berupa mount eksternal yang persistensinya sudah dibuktikan untuk
  provider yang dipakai.
- Adapter object storage (S3/GCS, dll.) belum dibuat dan provider belum dipilih.

Karena itu backend **belum** boleh dinyatakan "aman saat sbx di-recreate" sampai PostgreSQL eksternal
dan penyimpanan foto eksternal benar-benar dikonfigurasi lalu diuji stop/recreate. Cache preview memang
sementara (hilang saat restart) dan bukan bukti.

### WhatsApp (GOWA)
- Default `SG_GOWA_MODE=mock`; mode `real` hanya setelah pengiriman nyata diizinkan.
- Retry hanya bila pasti belum diterima provider: koneksi gagal dibuka, atau HTTP 429.
- HTTP 408, 5xx (termasuk 503), timeout/putus setelah koneksi terbentuk, redirect, dan 2xx yang
  body-nya tidak dikenali -> `unknown`, tanpa kirim ulang. 4xx lain -> `failed`.
- Format request `/send/image` mengikuti upstream go-whatsapp-web-multidevice dan belum diverifikasi
  ke instance tim.

### Rate limit umum
600 request/60 s per pengguna (`/api/v1`) dan 1.200/60 s per gateway (`/edge/v1`), atur dengan
`SG_RATE_USER_PER_MIN` / `SG_RATE_GATEWAY_PER_MIN`. Penghitung ada di memori proses API, jadi
hanya tepat dengan 1 worker ASGI (konfigurasi default). Login memiliki batas tersendiri.

# Model inferensi

Bobot berikut disalin tanpa perubahan dari proyek lokal. SHA-256 dan ukuran
berkas tersedia di [`checksums.json`](checksums.json).

| Profil | Bobot | Kegunaan / asal yang dicatat proyek |
|---|---|---|
| `v3` | `v3.pt` | YOLO11s orang, helm, rompi; model Roboflow `pbl26-mralb/3`, profil default. |
| `v1` | `v1.pt` | YOLO11s orang, helm, rompi; model Roboflow `pbl26-mralb/1`. |
| `pbl` | `best.pt` + `yolov8n.pt` | Model APD proyek `sitaurs/pbl-ppe` ditambah model orang COCO Ultralytics. |

Keterangan tersebut mengikuti kode dan catatan proyek, bukan hasil audit ulang
dataset atau akurasi model. Dataset pelatihan dan rekaman kamera tidak disertakan.
Hak dan lisensi model/dataset mengikuti sumber masing-masing.

Ekspor OpenVINO pada mesin inferensi:

```bash
python server/prepare_models.py --imgsz 640
```

Perintah ini memuat bobot dan membuat direktori ekspor lokal. Verifikasi checksum
dilakukan tanpa memuat checkpoint Python/PyTorch oleh `tools/check_project.py`.

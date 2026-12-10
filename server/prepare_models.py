#!/usr/bin/env python3
"""Export every profile model to OpenVINO and print what each one detects.

  .venv/bin/python server/prepare_models.py [--imgsz 640]

Runs in the sandbox after models/*.pt were copied (deploy/sbx_deploy.sh).
Existing exports are kept. Prints one line per model: classes, export dir,
and a check on samples/*.jpg (number of objects per canonical class), so a
wrong or broken file shows up before the server uses it.
"""
import argparse
import json
import shutil
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import detector  # noqa: E402

ROOT = detector.ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--imgsz', type=int, default=640)
    args = parser.parse_args()
    import cv2
    from ultralytics import YOLO
    samples = sorted((ROOT / 'samples').glob('*.jpg'))
    stems = sorted({stem for parts in detector.PROFILES.values() for stem, _ in parts})
    manifest = {}
    for stem in stems:
        pt = detector.MODELS / f'{stem}.pt'
        if not pt.exists():
            print(f'skip {stem}: {pt.name} missing', flush=True)
            continue
        target = detector.MODELS / f'{stem}{args.imgsz}_openvino_model'
        if not target.is_dir():
            copy = detector.MODELS / f'{stem}{args.imgsz}.pt'
            shutil.copy(pt, copy)
            YOLO(str(copy)).export(format='openvino', imgsz=args.imgsz, half=False, dynamic=False, batch=1)
            copy.unlink()
        model = YOLO(str(target), task='detect')
        counts = Counter()
        for path in samples:
            r = model.predict(cv2.imread(str(path)), imgsz=args.imgsz, conf=0.25, device='cpu', verbose=False)[0]
            counts.update(str(r.names[int(c)]).lower() for c in r.boxes.cls.tolist())
        names = {int(k): v for k, v in YOLO(str(pt), task='detect').names.items()}
        manifest[stem] = {'file': pt.name, 'sha256': detector.file_sha256(pt), 'names': names,
                          'openvino': target.name}
        print(f'model {stem}: names {names} sha {manifest[stem]["sha256"]} samples {dict(counts)}', flush=True)
    (detector.MODELS / 'manifest.json').write_text(json.dumps(manifest, indent=1))
    print('profiles', json.dumps(detector.available_profiles()), flush=True)


if __name__ == '__main__':
    main()

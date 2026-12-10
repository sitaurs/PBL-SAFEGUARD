"""YOLO worker process for the stream server, with switchable model profiles.

Each worker is pinned to its own CPU set and loads every model of every
profile once at start, so switching a camera (or all cameras) to another
profile is instant and needs no reload:

  v3   models/v3.pt       YOLO11s helmet/person/vest = Roboflow pbl26-mralb/3
                          (combined dataset, mAP50 93.96); default
  v1   models/v1.pt       YOLO11s helmet/person/vest = pbl26-mralb/1
                          (original dataset, fine-tuned from v3, mAP50 97.44)
  pbl  models/best.pt     YOLOv8n helmet/vest  + models/yolov8n.pt COCO person:
                          the pipeline of ServiceAPDBackend.py in sitaurs/pbl-ppe

A profile whose files are missing is skipped (reported by /health). Every
detection is mapped to the canonical classes person / helmet / vest and kept
from CONF_FLOOR up: the decision engine on the STB applies the real
per-class thresholds and treats weak detections as "unknown".
OpenVINO exports (models/<name><imgsz>_openvino_model, server/prepare_models.py)
are used when present, otherwise the .pt files.
"""
import hashlib
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / 'models'
CANONICAL = ('person', 'helmet', 'vest')
# profile -> list of (model file stem, COCO-style class filter or None)
PROFILES = {
    'v3': [('v3', None)],
    'v1': [('v1', None)],
    'pbl': [('best', None), ('yolov8n', [0])],
}
_state = {}


def config_from_env():
    return {
        'backend': os.environ.get('BACKEND', 'ov'),
        'imgsz': int(os.environ.get('IMGSZ', '640')),
        'conf_floor': float(os.environ.get('CONF_FLOOR', '0.25')),
        'iou': float(os.environ.get('NMS_IOU', '0.5')),
    }


def model_path(stem, backend, imgsz):
    if backend == 'ov':
        ov = MODELS / f'{stem}{imgsz}_openvino_model'
        if ov.is_dir():
            return 'ov', ov
    return 'pt', MODELS / f'{stem}.pt'


def file_sha256(path, length=12):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()[:length]


def available_profiles():
    """Profiles whose .pt files exist (checked in the main process, no model loading)."""
    out = {}
    for name, parts in PROFILES.items():
        files = [MODELS / f'{stem}.pt' for stem, _ in parts]
        if all(f.exists() for f in files):
            out[name] = {'models': [f.name for f in files], 'sha256': [file_sha256(f) for f in files]}
    return out


def cpu_groups(workers, threads):
    cpus = sorted(os.sched_getaffinity(0))
    return [[cpus[(i * threads + j) % len(cpus)] for j in range(threads)] for i in range(workers)]


def pin_openvino(model, path, threads):
    """Recompile on CPU with a fixed thread count (Ultralytics uses AUTO/LATENCY)."""
    backend = getattr(model.predictor, 'model', None)
    if getattr(backend, 'ov_compiled_model', None) is None:
        return None
    import openvino as ov
    core = ov.Core()
    network = core.read_model(str(next(Path(path).glob('*.xml'))))
    if network.get_parameters()[0].get_layout().empty:
        network.get_parameters()[0].set_layout(ov.Layout('NCHW'))
    backend.ov_compiled_model = core.compile_model(network, 'CPU', {
        'PERFORMANCE_HINT': 'LATENCY', 'NUM_STREAMS': '1', 'INFERENCE_NUM_THREADS': str(threads)})
    return int(backend.ov_compiled_model.get_property('INFERENCE_NUM_THREADS'))


def init(counter, groups, cfg):
    with counter.get_lock():
        index = counter.value
        counter.value += 1
    cpus = groups[index % len(groups)]
    os.sched_setaffinity(0, cpus)
    threads = len(cpus)
    for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
        os.environ[key] = str(threads)
    os.environ.setdefault('YOLO_OFFLINE', 'true')
    import cv2
    import numpy as np
    import torch
    from ultralytics import YOLO
    cv2.setNumThreads(1)
    blank = np.zeros((480, 640, 3), np.uint8)
    models, backends = {}, {}
    stems = {stem for parts in PROFILES.values() for stem, _ in parts}
    for stem in sorted(stems):
        if not (MODELS / f'{stem}.pt').exists():
            continue
        backend, path = model_path(stem, cfg['backend'], cfg['imgsz'])
        model = YOLO(str(path), task='detect')
        model.predict(blank, imgsz=cfg['imgsz'], device='cpu', verbose=False)  # builds the predictor
        models[stem], backends[stem] = (model, path), backend
    torch.set_num_threads(threads)  # predictor setup resets torch to min(8, cpus - 1)
    for stem, (model, path) in models.items():
        if backends[stem] == 'ov':
            pin_openvino(model, path, threads)
    profiles = [name for name, parts in PROFILES.items() if all(stem in models for stem, _ in parts)]
    _state.update(cfg)
    _state.update(index=index, cv2=cv2, np=np, models={k: v[0] for k, v in models.items()},
                  backends=backends, profiles=profiles)


def ping(_):
    time.sleep(0.3)  # keeps workers busy so the pool starts all of them
    return os.getpid(), dict(_state.get('backends', {})), list(_state.get('profiles', []))


SHARP_FRAME_W = 320   # the frame is measured at this width ...
SHARP_PERSON_H = 160  # ... and each person crop at this height: the Laplacian variance depends on image size


def sharpness(cv2, image, objects):
    """Variance of the Laplacian (a high-pass convolution) of the frame and of every person box.

    Measured on fixed-size grey copies so numbers compare across QVGA/VGA/SVGA. The image
    given to YOLO is not changed; the STB decision engine uses the numbers to treat blurred
    people as "cannot be judged" instead of "no helmet".
    """
    grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    h, w = grey.shape
    small = cv2.resize(grey, (SHARP_FRAME_W, max(1, round(SHARP_FRAME_W * h / w))), interpolation=cv2.INTER_AREA)
    frame = float(cv2.Laplacian(small, cv2.CV_64F).var())
    per = []
    for name, _conf, x1, y1, x2, y2 in objects:
        x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
        if name != 'person' or x2 - x1 < 8 or y2 - y1 < 8:
            per.append(None)
            continue
        crop = grey[y1:y2, x1:x2]
        scale = SHARP_PERSON_H / crop.shape[0]
        crop = cv2.resize(crop, (max(8, round(crop.shape[1] * scale)), SHARP_PERSON_H),
                          interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
        per.append(round(float(cv2.Laplacian(crop, cv2.CV_64F).var()), 1))
    return {'frame': round(frame, 1), 'objects': per}


def detect(jpeg, profile, opts=None):
    """opts (from the hub, changeable at run time): conf (box floor), iou (NMS), sharp (bool)."""
    s = _state
    cv2, np = s['cv2'], s['np']
    opts = opts or {}
    conf_floor, iou = float(opts.get('conf', s['conf_floor'])), float(opts.get('iou', s['iou']))
    if profile not in s['profiles']:
        return {'error': f'profil {profile} tidak dimuat'}
    t0 = time.perf_counter()
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return {'error': 'JPEG tidak bisa dibaca'}
    t1 = time.perf_counter()
    objects, per_model = [], {}
    for stem, classes in PROFILES[profile]:
        ts = time.perf_counter()
        r = s['models'][stem].predict(image, imgsz=s['imgsz'], conf=conf_floor, iou=iou,
                                      classes=classes, device='cpu', verbose=False)[0]
        for c, box, conf in zip(r.boxes.cls.tolist(), r.boxes.xyxy.tolist(), r.boxes.conf.tolist()):
            name = str(r.names[int(c)]).lower()
            if name in CANONICAL:
                objects.append([name, round(conf, 3), *[round(v) for v in box]])
        per_model[stem] = round((time.perf_counter() - ts) * 1000, 1)
    t2 = time.perf_counter()
    out = {
        'w': image.shape[1], 'h': image.shape[0], 'profile': profile, 'objects': objects, 'worker': s['index'],
        'ms': {'decode': round((t1 - t0) * 1000, 1), 'models': per_model},
    }
    if opts.get('sharp'):
        out['sharp'] = sharpness(cv2, image, objects)
        out['ms']['sharp'] = round((time.perf_counter() - t2) * 1000, 2)
    out['ms']['total'] = round((time.perf_counter() - t0) * 1000, 1)
    return out

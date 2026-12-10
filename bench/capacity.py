#!/usr/bin/env python3
"""YOLO capacity test for several camera streams on a CPU-only machine.

Each worker is a separate process pinned to its own CPU set. A worker loads
the models once, then handles JPEG frames: decode -> PPE model (best.pt,
helmet/vest) -> person model (yolov8n, COCO class 0). ServiceAPDBackend.py in
github.com/sitaurs/pbl-ppe runs the same two models on every frame.

Commands:
  prepare  export the OpenVINO models and add sample frames
  check    run every sample once per backend and save the detections
  closed   workers process frames back-to-back: maximum throughput
  open     virtual cameras send frames at a fixed rate: latency and drops
  suite    sweep worker layouts, then camera rates; saves results/
"""
import argparse
import json
import multiprocessing as mp
import os
import queue
import statistics
import subprocess
import sys
import time
import traceback
from importlib import metadata
from pathlib import Path

os.environ.setdefault('YOLO_OFFLINE', 'true')  # no update checks or telemetry from the sandbox

ROOT = Path(__file__).resolve().parents[1]
MODELS, SAMPLES, RESULTS = ROOT / 'models', ROOT / 'samples', ROOT / 'results'
PPE_CONF = 0.40     # lowest per-class PPE threshold in pbl-ppe config.py
PERSON_CONF = 0.60  # PERSON_CONFIDENCE_THRESHOLD in pbl-ppe config.py
EXPORT_SIZES = (640, 416)
LATENCY_LIMIT_S = 1.0
DROP_LIMIT_PCT = 2.0


def model_paths(backend, imgsz):
    if backend == 'pt':
        return MODELS / 'best.pt', MODELS / 'yolov8n.pt'
    return MODELS / f'best{imgsz}_openvino_model', MODELS / f'yolov8n{imgsz}_openvino_model'


def sample_files():
    files = sorted(SAMPLES.glob('*.jpg'))
    if not files:
        sys.exit('No sample frames; run: capacity.py prepare')
    return files


def cpu_groups(workers, threads):
    cpus = sorted(os.sched_getaffinity(0))
    if workers * threads > len(cpus):
        sys.exit(f'{workers}x{threads} needs {workers * threads} CPUs, {len(cpus)} available')
    return [cpus[i * threads:(i + 1) * threads] for i in range(workers)]


def cpu_times():
    with open('/proc/stat') as f:
        fields = [int(v) for v in f.readline().split()[1:]]
    # total (without guest, already counted in user), idle + iowait, steal
    return sum(fields[:8]), fields[3] + fields[4], fields[7]


def busy_percent(before, after):
    total, idle = after[0] - before[0], after[1] - before[1]
    return round(100 * (1 - idle / total), 1) if total else None


def steal_percent(before, after):
    """CPU time the hypervisor gave to other tenants; high values slow every run."""
    total = after[0] - before[0]
    return round(100 * (after[2] - before[2]) / total, 1) if total else None


def rss_mb():
    with open('/proc/self/status') as f:
        for line in f:
            if line.startswith('VmRSS:'):
                return round(int(line.split()[1]) / 1024)
    return None


def percentile(values, q):
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, round(q / 100 * (len(values) - 1)))]


def ms(seconds):
    return None if seconds is None else round(seconds * 1000, 1)


def mean_ms(values):
    return ms(statistics.fmean(values)) if values else None


def pin_openvino(model, path, threads):
    """Recompile an Ultralytics OpenVINO model on CPU with a fixed thread count.

    Ultralytics compiles on device AUTO with the LATENCY hint, which sizes the
    thread pool by itself. Workers sharing one machine need a fixed share.
    """
    backend = getattr(model.predictor, 'model', None)
    if getattr(backend, 'ov_compiled_model', None) is None:
        return 'not pinned: no ov_compiled_model attribute'
    import openvino as ov
    core = ov.Core()
    network = core.read_model(str(next(Path(path).glob('*.xml'))))
    if network.get_parameters()[0].get_layout().empty:
        network.get_parameters()[0].set_layout(ov.Layout('NCHW'))
    try:
        compiled = core.compile_model(network, 'CPU', {
            'PERFORMANCE_HINT': 'LATENCY', 'NUM_STREAMS': '1', 'INFERENCE_NUM_THREADS': str(threads)})
    except Exception as error:  # keep the Ultralytics model; affinity still bounds it
        return f'not pinned: {error}'
    backend.ov_compiled_model = compiled
    return int(compiled.get_property('INFERENCE_NUM_THREADS'))


def worker(index, cpus, cfg, tasks, results):
    try:
        os.sched_setaffinity(0, cpus)
        threads = len(cpus)
        for key in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
            os.environ[key] = str(threads)
        import cv2
        import numpy as np
        import torch
        from ultralytics import YOLO
        # Importing ultralytics resets torch to min(8, cpu_count - 1) threads and
        # OpenCV to its default pool, so set the worker's share afterwards.
        torch.set_num_threads(threads)
        try:
            torch.set_num_interop_threads(1)
        except RuntimeError:
            pass
        cv2.setNumThreads(1)

        ppe_path, person_path = model_paths(cfg['backend'], cfg['imgsz'])
        ppe = YOLO(str(ppe_path), task='detect')
        person = YOLO(str(person_path), task='detect') if cfg['person'] else None
        frames = [np.frombuffer(p.read_bytes(), np.uint8) for p in sample_files()]

        def handle(jpeg):
            t0 = time.perf_counter()
            image = cv2.imdecode(jpeg, cv2.IMREAD_COLOR)
            t1 = time.perf_counter()
            ppe_boxes = len(ppe.predict(image, imgsz=cfg['imgsz'], conf=PPE_CONF, device='cpu', verbose=False)[0].boxes)
            t2 = time.perf_counter()
            persons = 0
            if person:
                persons = len(person.predict(image, imgsz=cfg['imgsz'], conf=PERSON_CONF, classes=[0],
                                             device='cpu', verbose=False)[0].boxes)
            t3 = time.perf_counter()
            return t1 - t0, t2 - t1, t3 - t2, t3 - t0, ppe_boxes, persons

        handle(frames[0])  # builds the predictors
        # Predictor setup calls ultralytics select_device('cpu'), which sets
        # torch back to min(8, os.cpu_count() - 1) threads; restore the share.
        torch.set_num_threads(threads)
        pinned = None
        if cfg['backend'] == 'ov':
            pinned = [pin_openvino(m, p, threads) for m, p in ((ppe, ppe_path), (person, person_path)) if m]
        for i in range(cfg['warmup']):
            handle(frames[i % len(frames)])
        results.put(('ready', index, {'cpus': cpus, 'torch_threads': torch.get_num_threads(),
                                      'openvino_threads': pinned, 'rss_mb': rss_mb()}))
        while (item := tasks.get()) is not None:
            if item[0] == 'closed':
                _, start, end = item
                time.sleep(max(0.0, start - time.monotonic()))
                done, i = [], index
                while time.monotonic() < end:
                    timing = handle(frames[i % len(frames)])
                    i += 1
                    if time.monotonic() <= end:  # count only frames finished inside the window
                        done.append(timing)
                results.put(('closed', index, done, rss_mb()))
            else:
                _, camera, seq, due, sample = item
                started = time.monotonic()
                timing = handle(frames[sample])
                results.put(('frame', index, camera, seq, due, started, time.monotonic(), timing))
    except Exception:
        results.put(('error', index, traceback.format_exc()))


class Pool:
    def __init__(self, cfg, workers, threads):
        ctx = mp.get_context('spawn')
        self.tasks, self.results = ctx.Queue(), ctx.Queue()
        self.procs = [ctx.Process(target=worker, args=(i, cpus, cfg, self.tasks, self.results), daemon=True)
                      for i, cpus in enumerate(cpu_groups(workers, threads))]
        for proc in self.procs:
            proc.start()
        self.info = [None] * workers
        deadline = time.monotonic() + 600
        while None in self.info:
            msg = self.get(deadline)
            if msg[0] == 'ready':
                self.info[msg[1]] = msg[2]

    def _check(self, msg):
        if msg and msg[0] == 'error':
            self.close()
            raise RuntimeError(f'worker {msg[1]} failed:\n{msg[2]}')
        return msg

    def get(self, deadline):
        while True:
            try:
                return self._check(self.results.get(timeout=1.0))
            except queue.Empty:
                pass
            codes = [p.exitcode for p in self.procs if p.exitcode is not None]
            if codes:
                self.close()
                raise RuntimeError(f'worker exited early with codes {codes}')
            if time.monotonic() > deadline:
                self.close()
                raise TimeoutError('workers did not answer in time')

    def poll(self, timeout):
        try:
            return self._check(self.results.get(timeout=timeout) if timeout else self.results.get_nowait())
        except queue.Empty:
            return None

    def close(self):
        for proc in self.procs:
            if proc.is_alive():
                self.tasks.put(None)
        for proc in self.procs:
            proc.join(timeout=20)
            if proc.is_alive():
                proc.kill()


def run_closed(cfg, workers, threads, duration, cameras=3):
    pool = Pool(cfg, workers, threads)
    try:
        start = time.monotonic() + 1.0
        end = start + duration
        for _ in pool.procs:
            pool.tasks.put(('closed', start, end))
        time.sleep(max(0.0, start - time.monotonic()))
        before = cpu_times()
        time.sleep(max(0.0, end - time.monotonic()))
        after = cpu_times()
        cpu, steal = busy_percent(before, after), steal_percent(before, after)
        done, rss, reports = [], [], 0
        while reports < workers:
            msg = pool.get(end + 120)
            if msg[0] == 'closed':
                done += msg[2]
                rss.append(msg[3])
                reports += 1
    finally:
        pool.close()
    fps = len(done) / duration
    total = [t[3] for t in done]
    return {
        'mode': 'closed', **cfg, 'workers': workers, 'threads': threads, 'duration_s': duration,
        'frames': len(done), 'fps_total': round(fps, 2), 'cameras': cameras,
        'fps_per_camera': round(fps / cameras, 2),
        'frame_ms_p50': ms(percentile(total, 50)), 'frame_ms_p95': ms(percentile(total, 95)),
        'decode_ms_mean': mean_ms([t[0] for t in done]), 'ppe_ms_mean': mean_ms([t[1] for t in done]),
        'person_ms_mean': mean_ms([t[2] for t in done]) if cfg['person'] else None,
        'cpu_busy_pct': cpu, 'cpu_steal_pct': steal, 'worker_rss_mb_max': max(rss) if rss else None,
        'workers_info': pool.info,
    }


def run_open(cfg, workers, threads, rate, duration, cameras=3, inflight_limit=2):
    """Each camera offers `rate` frames/s; a frame is dropped when that camera
    already has `inflight_limit` frames waiting or in progress."""
    pool = Pool(cfg, workers, threads)
    try:
        samples = len(sample_files())
        period = 1.0 / rate
        start = time.monotonic() + 1.0
        end = start + duration
        due = [start + c * period / cameras for c in range(cameras)]
        offered, dropped, inflight = [0] * cameras, [0] * cameras, [0] * cameras
        frames, before, after = [], None, None
        while True:
            now = time.monotonic()
            if before is None and now >= start:
                before = cpu_times()
            if after is None and now >= end:
                after = cpu_times()
            for c in range(cameras):
                while due[c] < end and due[c] <= now:
                    if inflight[c] >= inflight_limit:
                        dropped[c] += 1
                    else:
                        pool.tasks.put(('frame', c, offered[c], due[c], (offered[c] + c) % samples))
                        inflight[c] += 1
                    offered[c] += 1
                    due[c] += period
            msg = pool.poll(0.002)
            while msg:
                if msg[0] == 'frame':
                    _, _, camera, _, t_due, t_start, t_done, timing = msg
                    inflight[camera] -= 1
                    frames.append((camera, t_due, t_start, t_done, timing))
                msg = pool.poll(0)
            if now >= end and not any(inflight):
                break
            if now > end + 60:
                raise TimeoutError('frames still in flight 60 s after the test window')
    finally:
        pool.close()
    per_camera = []
    for c in range(cameras):
        mine = [f for f in frames if f[0] == c]
        latency = [f[3] - f[1] for f in mine]
        per_camera.append({
            'camera': c, 'offered': offered[c], 'done': len(mine), 'dropped': dropped[c],
            'fps_done': round(len(mine) / duration, 2),
            'latency_ms_p50': ms(percentile(latency, 50)), 'latency_ms_p95': ms(percentile(latency, 95)),
            'latency_ms_max': ms(max(latency)) if latency else None,
        })
    latency = [f[3] - f[1] for f in frames]
    wait = [f[2] - f[1] for f in frames]
    service = [f[3] - f[2] for f in frames]
    drop_pct = round(100 * sum(dropped) / max(1, sum(offered)), 2)
    p95 = percentile(latency, 95)
    return {
        'mode': 'open', **cfg, 'workers': workers, 'threads': threads, 'duration_s': duration,
        'cameras': cameras, 'rate_per_camera': rate, 'inflight_limit': inflight_limit,
        'offered': sum(offered), 'done': len(frames), 'dropped': sum(dropped), 'drop_pct': drop_pct,
        'fps_done_per_camera': round(len(frames) / duration / cameras, 2),
        'latency_ms_p50': ms(percentile(latency, 50)), 'latency_ms_p95': ms(p95),
        'latency_ms_p99': ms(percentile(latency, 99)), 'latency_ms_max': ms(max(latency)) if latency else None,
        'wait_ms_p95': ms(percentile(wait, 95)), 'service_ms_p50': ms(percentile(service, 50)),
        'cpu_busy_pct': busy_percent(before, after) if before and after else None,
        'cpu_steal_pct': steal_percent(before, after) if before and after else None,
        'ok': bool(frames) and drop_pct <= DROP_LIMIT_PCT and p95 is not None and p95 <= LATENCY_LIMIT_S,
        'per_camera': per_camera, 'workers_info': pool.info,
    }


def label(r):
    return f"{r['backend']} {r['imgsz']} {'ppe+person' if r['person'] else 'ppe'} {r['workers']}x{r['threads']}"


def show(r):
    if r['mode'] == 'closed':
        print(f"closed {label(r)}: {r['fps_total']} frames/s total = {r['fps_per_camera']}/camera, "
              f"frame p50 {r['frame_ms_p50']} ms p95 {r['frame_ms_p95']} ms, cpu {r['cpu_busy_pct']}% "
              f"steal {r.get('cpu_steal_pct')}%", flush=True)
    else:
        print(f"open {label(r)} {r['rate_per_camera']} fps x {r['cameras']}: done {r['fps_done_per_camera']}/camera, "
              f"drop {r['drop_pct']}%, latency p50 {r['latency_ms_p50']} p95 {r['latency_ms_p95']} "
              f"max {r['latency_ms_max']} ms, cpu {r['cpu_busy_pct']}% steal {r.get('cpu_steal_pct')}% "
              f"-> {'OK' if r['ok'] else 'OVERLOAD'}", flush=True)


def system_info():
    info = {'cpus_available': len(os.sched_getaffinity(0)), 'python': sys.version.split()[0]}
    keep = ('Architecture', 'Vendor ID', 'Model name', 'Thread(s) per core', 'Core(s) per socket', 'Socket(s)',
            'NUMA node(s)', 'L3 cache', 'Hypervisor vendor')
    try:
        for line in subprocess.run(['lscpu'], capture_output=True, text=True).stdout.splitlines():
            key, _, value = line.partition(':')
            if key.strip() in keep:
                info[key.strip()] = value.strip()
    except FileNotFoundError:
        pass
    text = Path('/proc/cpuinfo').read_text()
    flags = next((line.split(':', 1)[1].split() for line in text.splitlines() if line.startswith('flags')), [])
    info['isa'] = sorted(set(flags) & {'avx2', 'avx512f', 'avx512_vnni', 'avx512_bf16', 'avx_vnni',
                                       'amx_tile', 'amx_bf16', 'amx_int8'})
    info.setdefault('Model name', next((line.split(':', 1)[1].strip() for line in text.splitlines()
                                        if line.startswith('model name')), None))
    mem = next(line for line in Path('/proc/meminfo').read_text().splitlines() if line.startswith('MemTotal'))
    info['memory_gib'] = round(int(mem.split()[1]) / 2**20, 1)
    packages = {}
    for name in ('torch', 'ultralytics', 'openvino', 'opencv-python-headless', 'numpy'):
        try:
            packages[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            packages[name] = None
    info['packages'] = packages
    return info


def prepare(_args):
    import shutil
    import cv2
    from ultralytics import ASSETS, YOLO
    for name in ('best', 'yolov8n'):
        for size in EXPORT_SIZES:
            target = MODELS / f'{name}{size}_openvino_model'
            if target.is_dir():
                continue
            copy = MODELS / f'{name}{size}.pt'
            shutil.copy(MODELS / f'{name}.pt', copy)
            YOLO(str(copy)).export(format='openvino', imgsz=size, half=False, dynamic=False, batch=1)
            copy.unlink()
            print('exported', target.name, flush=True)
    for name in ('bus.jpg', 'zidane.jpg'):  # Ultralytics sample photos with people
        image = cv2.imread(str(ASSETS / name))
        h, w = image.shape[:2]
        scale = max(640 / w, 480 / h)
        image = cv2.resize(image, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)
        y, x = (image.shape[0] - 480) // 2, (image.shape[1] - 640) // 2
        cv2.imwrite(str(SAMPLES / f'{Path(name).stem}-640x480.jpg'), image[y:y + 480, x:x + 640],
                    [cv2.IMWRITE_JPEG_QUALITY, 80])
    for file in sample_files():
        print('sample', file.name, file.stat().st_size, 'bytes', flush=True)


def check(args):
    import cv2
    from ultralytics import YOLO
    rows = []
    for backend in ('pt', 'ov'):
        ppe_path, person_path = model_paths(backend, args.imgsz)
        ppe, person = YOLO(str(ppe_path), task='detect'), YOLO(str(person_path), task='detect')
        for file in sample_files():
            image = cv2.imread(str(file))
            r = ppe.predict(image, imgsz=args.imgsz, conf=PPE_CONF, device='cpu', verbose=False)[0]
            p = person.predict(image, imgsz=args.imgsz, conf=PERSON_CONF, classes=[0], device='cpu',
                               verbose=False)[0]
            boxes = [{'class': r.names[int(c)], 'conf': round(float(s), 3), 'xyxy': [round(v) for v in b]}
                     for c, s, b in zip(r.boxes.cls.tolist(), r.boxes.conf.tolist(), r.boxes.xyxy.tolist())]
            persons = [{'conf': round(float(s), 3), 'xyxy': [round(v) for v in b]}
                       for s, b in zip(p.boxes.conf.tolist(), p.boxes.xyxy.tolist())]
            counts = {}
            for box in boxes:
                counts[box['class']] = counts.get(box['class'], 0) + 1
            rows.append({'backend': backend, 'imgsz': args.imgsz, 'sample': file.name, 'ppe_counts': counts,
                         'persons': len(persons), 'ppe_boxes': boxes, 'person_boxes': persons})
            print(json.dumps({k: rows[-1][k] for k in ('backend', 'sample', 'ppe_counts', 'persons')}), flush=True)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f'check-{args.imgsz}.json').write_text(json.dumps(rows, indent=2))


def suite(args):
    RESULTS.mkdir(exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    path = RESULTS / f'suite-{stamp}.json'
    report = {'started': stamp, 'system': system_info(), 'closed': [], 'open': [],
              'criteria': {'latency_p95_ms_max': LATENCY_LIMIT_S * 1000, 'drop_pct_max': DROP_LIMIT_PCT}}

    def save():
        path.write_text(json.dumps(report, indent=2))

    def record(kind, result):
        report[kind].append(result)
        save()
        show(result)

    save()
    print(json.dumps(report['system']), flush=True)
    n = len(os.sched_getaffinity(0))
    layouts = [(w, n // w) for w in (1, 2, 4, 8) if n // w >= 1]
    base = {'imgsz': 640, 'person': True, 'warmup': args.warmup}
    best = {}
    for backend in ('pt', 'ov'):
        runs = []
        for workers, threads in layouts:
            runs.append(run_closed({'backend': backend, **base}, workers, threads, args.duration, args.cameras))
            record('closed', runs[-1])
        best[backend] = max(runs, key=lambda r: r['fps_total'])
    for backend in ('pt', 'ov'):
        b = best[backend]
        for variant in ({'imgsz': 640, 'person': False}, {'imgsz': 416, 'person': True}):
            cfg = {'backend': backend, 'warmup': args.warmup, **variant}
            record('closed', run_closed(cfg, b['workers'], b['threads'], args.duration, args.cameras))
    for backend in ('pt', 'ov'):
        b = best[backend]
        per_camera = b['fps_total'] / args.cameras
        rates = sorted(r for r in {2, 5, 10, round(per_camera * 0.8), round(per_camera * 1.2)} if 1 <= r <= 30)
        failures = 0
        for rate in rates:
            result = run_open({'backend': backend, **base}, b['workers'], b['threads'], rate,
                              args.open_duration, args.cameras)
            record('open', result)
            failures = 0 if result['ok'] else failures + 1
            if failures >= 2:
                break
    report['finished'] = time.strftime('%Y%m%d-%H%M%S')
    report['best_layout'] = {k: f"{v['workers']}x{v['threads']}" for k, v in best.items()}
    report['max_ok_rate_per_camera'] = {
        backend: max((r['rate_per_camera'] for r in report['open'] if r['backend'] == backend and r['ok']),
                     default=None) for backend in ('pt', 'ov')}
    save()
    print('max rate per camera meeting the criteria:', report['max_ok_rate_per_camera'], flush=True)
    print('saved', path, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('prepare')
    p = sub.add_parser('check')
    p.add_argument('--imgsz', type=int, default=640)
    for name in ('closed', 'open'):
        p = sub.add_parser(name)
        p.add_argument('--backend', choices=('pt', 'ov'), default='pt')
        p.add_argument('--imgsz', type=int, default=640)
        p.add_argument('--no-person', action='store_true', help='run only the PPE model')
        p.add_argument('--workers', type=int, default=4)
        p.add_argument('--threads', type=int, default=4)
        p.add_argument('--duration', type=float, default=20)
        p.add_argument('--cameras', type=int, default=3)
        p.add_argument('--warmup', type=int, default=5)
        if name == 'open':
            p.add_argument('--rate', type=float, default=5, help='frames per second per camera')
            p.add_argument('--inflight', type=int, default=2,
                           help='frames one camera may have queued or in progress before new ones are dropped')
    p = sub.add_parser('suite')
    p.add_argument('--duration', type=float, default=20, help='seconds per throughput run')
    p.add_argument('--open-duration', type=float, default=30, help='seconds per camera-rate run')
    p.add_argument('--cameras', type=int, default=3)
    p.add_argument('--warmup', type=int, default=5)
    args = parser.parse_args()
    if args.command == 'prepare':
        prepare(args)
    elif args.command == 'check':
        check(args)
    elif args.command == 'suite':
        suite(args)
    else:
        cfg = {'backend': args.backend, 'imgsz': args.imgsz, 'person': not args.no_person, 'warmup': args.warmup}
        if args.command == 'closed':
            result = run_closed(cfg, args.workers, args.threads, args.duration, args.cameras)
        else:
            result = run_open(cfg, args.workers, args.threads, args.rate, args.duration, args.cameras,
                              args.inflight)
        show(result)
        print(json.dumps({k: v for k, v in result.items() if k != 'workers_info'}), flush=True)
        print(json.dumps(result['workers_info']), flush=True)


if __name__ == '__main__':
    main()

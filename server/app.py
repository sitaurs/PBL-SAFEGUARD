#!/usr/bin/env python3
"""Live APD detection server for ESP32-S3 camera streams.

Each ESP32-S3 keeps one WebSocket open (/ws/camera) and pushes JPEG frames.
Frames go to a pool of YOLO worker processes (best.pt helmet/vest plus yolov8n
person, the pair ServiceAPDBackend.py in sitaurs/pbl-ppe runs). The web page
(/) shows every camera with its detections live and sets each camera's frame
rate: auto (follows server capacity and the camera's link) or manual.

Camera protocol (WebSocket, header "Authorization: Bearer CAMERA_TOKEN"):
  camera -> server  text   {"type":"hello","id":"cam-a",...} first, then
                           {"type":"stats",...} every few seconds
                    binary FRAME_HEADER (magic b"FRM1", seq, capture ms,
                           width, height; little-endian) + JPEG bytes
  server -> camera  text   {"type":"config","fps":5,"framesize":"VGA","quality":12}

Edge Gateway (STB relay, hello {"want_results": true}) also gets, for every
frame it sent:
  {"type":"result","seq":N,"capture_ms":..,"profile":"v3","w":640,"h":480,
   "objects":[["person",0.91,x1,y1,x2,y2],...],"infer_ms":..,"server_ms":..}
  {"type":"skip","seq":N}   frame dropped unanalysed (pool busy / not ready)
so the STB decision engine counts each camera frame exactly once.

Model profiles (detector.py): v3 (default), v1, pbl. Global default plus
optional per-camera override, switched without reloading (every worker holds
all profiles). Admin API, header "Authorization: Bearer SBX_ADMIN_TOKEN":
  GET  /api/admin/models
  POST /api/admin/profile {"camera": "*" | "<id>", "profile": "v3" | null}
  GET  /api/admin/stats             server + per-camera windows (fps in/done, drops, latency)
  POST /api/admin/forget {"camera": "<id>"}   drop an offline camera from the list
  POST /api/admin/detect {"conf": 0.25, "iou": 0.5, "sharp": true}   detection options (no reload)
  POST /api/admin/camera {"camera": "<id>", "mode", "fps", "framesize", "quality"}   frame settings
SGSM on the STB owns these settings and re-applies them when they differ (sandbox rebuilt, viewer change).
"""
import asyncio
import hmac
import json
import logging
import multiprocessing as mp
import os
import re
import secrets
import statistics
import struct
import time
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

from aiohttp import WSMsgType, web

import apd
import detector

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / 'static'
STATE_FILE = ROOT.parent / 'state' / 'cameras.json'

CAMERA_TOKEN = os.environ.get('CAMERA_TOKEN', '')
ADMIN_TOKEN = os.environ.get('SBX_ADMIN_TOKEN', '')
DEFAULT_PROFILE = os.environ.get('DEFAULT_PROFILE', 'v3')
VIEW_PASSWORD = os.environ.get('VIEW_PASSWORD', '')
PORT = int(os.environ.get('PORT', '8080'))
WORKERS = int(os.environ.get('WORKERS', '8'))
THREADS = int(os.environ.get('THREADS', '2'))
INFLIGHT = int(os.environ.get('INFLIGHT_PER_CAMERA', '2'))  # frames per camera in the pool at once
FPS_DEFAULT = float(os.environ.get('FPS_DEFAULT', '5'))
FPS_MIN = float(os.environ.get('FPS_MIN', '1'))
FPS_MAX = float(os.environ.get('FPS_MAX', '20'))
AUTO_MAX = float(os.environ.get('AUTO_MAX_FPS', '10'))
CAPACITY_TARGET = float(os.environ.get('CAPACITY_TARGET', '0.7'))  # share of measured worker capacity to plan for
DET_TO_CAMERA_S = 1.0       # how often a board gets its APD result (status OLED)
CONTROL_PERIOD_S = 2.0
WINDOW_S = 4.0              # status figures (fps, latency) shown to viewers / SGSM
# fps cuts are judged over this longer window: a Wi-Fi stall of up to ~1 s costs a few
# frames out of ~225 and must not lower the rate (it did with the 4 s window).
TREND_S = float(os.environ.get('FPS_TREND_S', '15'))
LINK_SHORT = 0.8            # received / asked over TREND_S below this: the camera link cannot carry the rate
EVENTS_KEEP_S = max(3 * WINDOW_S, TREND_S + 2 * CONTROL_PERIOD_S)
FRAME_HEADER = struct.Struct('<4sIIHH')
FRAMESIZES = ('QVGA', 'VGA', 'SVGA')
SESSION_TTL_S = 12 * 3600
ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,24}$')

log = logging.getLogger('stream')


def percentile(values, q):
    if not values:
        return None
    values = sorted(values)
    return values[min(len(values) - 1, round(q / 100 * (len(values) - 1)))]


def clamp(value, low, high):
    return max(low, min(high, value))


def cpu_times():
    with open('/proc/stat') as f:
        fields = [int(v) for v in f.readline().split()[1:]]
    return sum(fields[:8]), fields[3] + fields[4]


class Camera:
    def __init__(self, cam_id, saved):
        self.id = cam_id
        self.mode = saved.get('mode', 'auto')
        self.manual_fps = float(saved.get('manual_fps', FPS_DEFAULT))
        self.auto_max = float(saved.get('auto_max', AUTO_MAX))
        self.framesize = saved.get('framesize', 'VGA')
        self.quality = int(saved.get('quality', 12))
        self.profile = saved.get('profile')  # None = follow the hub default
        self.want_results = False
        self.fps = self.manual_fps if self.mode == 'manual' else min(FPS_DEFAULT, self.auto_max)
        self.reason = 'awal'
        self.ws = None
        self.info, self.esp = {}, {}
        self.connected_since = self.esp_at = None
        self.fps_changed_at = self.hold_until = 0.0
        self.link_cap = None  # fps the camera's link carried when it last fell behind
        self.asked = deque()  # (start, end, fps) per control step: the rate asked of the camera
        self.asked_at = None  # end of the last recorded step; clearing `asked` restarts the trend from here
        self.inflight, self.pending = 0, None
        self.order = self.shown = 0
        self.totals = dict(rx=0, rx_bytes=0, done=0, dropped=0, late=0, errors=0, bad=0, connects=0)
        self.events = deque()
        self.last_packet = None
        self.frame_context = None
        self.archive = deque()
        self.archive_bytes = 0
        self.summary = {}
        self.det_sent_at = 0.0  # last APD result sent to the board (its status OLED)

    def settings(self):
        return dict(mode=self.mode, manual_fps=self.manual_fps, auto_max=self.auto_max,
                    framesize=self.framesize, quality=self.quality, profile=self.profile)

    def note(self, kind, value, now):
        self.events.append((now, kind, value))
        while self.events and now - self.events[0][0] > EVENTS_KEEP_S:
            self.events.popleft()

    def ask(self, now):
        """Record the rate asked of the camera since the previous control step."""
        start = self.asked_at or self.connected_since or now
        if now > start:
            self.asked.append((start, now, self.fps))
        self.asked_at = now
        while self.asked and now - self.asked[0][0] > TREND_S:
            self.asked.popleft()

    def trend(self, now):
        """Frames received against frames asked over the last ~TREND_S; None while that is too short."""
        if not self.asked:
            return None
        start = self.asked[0][0]
        span = now - start
        if span < TREND_S - 1.5 * CONTROL_PERIOD_S:
            return None
        asked = sum((end - begin) * fps for begin, end, fps in self.asked)
        rx = dropped = 0
        latency = []
        for t, kind, value in self.events:
            if t <= start:
                continue
            if kind == 'rx':
                rx += 1
            elif kind == 'done':
                latency.append(value)
            else:
                dropped += 1
        return {
            'span': span, 'ratio': rx / asked if asked else 1.0, 'rx_fps': rx / span,
            'drop_pct': 100 * dropped / max(1, rx),
            'latency_ms_p95': round(percentile(latency, 95) * 1000) if latency else None,
        }

    def window(self, now):
        rx, done, dropped, latency, size = 0, 0, 0, [], []
        for t, kind, value in self.events:
            if now - t > WINDOW_S:
                continue
            if kind == 'rx':
                rx += 1
                size.append(value)
            elif kind == 'done':
                done += 1
                latency.append(value)
            else:
                dropped += 1
        span = WINDOW_S if not self.connected_since else clamp(now - self.connected_since, 0.5, WINDOW_S)
        return {
            'rx_fps': round(rx / span, 2), 'done_fps': round(done / span, 2),
            'drop_pct': round(100 * dropped / max(1, rx), 1),
            'latency_ms_p50': round(percentile(latency, 50) * 1000) if latency else None,
            'latency_ms_p95': round(percentile(latency, 95) * 1000) if latency else None,
            'frame_kb': round(statistics.fmean(size) / 1024, 1) if size else None,
        }


class Viewer:
    """One browser. A single task writes to its socket and keeps only the
    newest frame per camera (and the newest status) when the browser is slow."""

    def __init__(self, ws, require_ack=False, camera=None):
        self.ws, self.frames, self.status_text, self.wake = ws, {}, None, asyncio.Event()
        self.camera = camera
        self.require_ack, self.awaiting = require_ack, {}

    def push(self, cam_id, packet):
        if self.camera is not None and cam_id != self.camera:
            return
        self.frames[cam_id] = packet
        self.wake.set()

    def push_status(self, text):
        if self.camera is not None:
            return
        self.status_text = text
        self.wake.set()

    def acknowledge(self, camera, seq):
        if isinstance(camera, str) and type(seq) is int and self.awaiting.get(camera) == seq:
            self.awaiting.pop(camera)
            self.wake.set()

    async def run(self):
        try:
            while not self.ws.closed:
                await self.wake.wait()
                self.wake.clear()
                if self.status_text is not None:
                    text, self.status_text = self.status_text, None
                    await self.ws.send_str(text)
                # A successful socket write is not proof the browser displayed it:
                # TLS/proxies can buffer many seconds. Keep one unacknowledged
                # frame per camera and replace its pending successor with the latest.
                for camera in list(self.frames):
                    if self.require_ack and camera in self.awaiting:
                        continue
                    packet = self.frames.pop(camera)
                    if self.require_ack:
                        size = struct.unpack_from('<I', packet)[0]
                        self.awaiting[camera] = json.loads(packet[4:4+size])['seq']
                    await self.ws.send_bytes(packet)
        except (ConnectionResetError, RuntimeError):
            pass


class Hub:
    def __init__(self):
        self.cameras, self.viewers, self.sessions, self.logins = {}, set(), {}, {}
        self.saved = self.load_state()
        hub_saved = self.saved.pop('__hub__', {})
        self.default_profile = hub_saved.get('default_profile', DEFAULT_PROFILE)
        cfg = detector.config_from_env()
        # detection options set by SGSM on the STB (POST /api/admin/detect), applied per frame
        self.detect_opts = {'conf': cfg['conf_floor'], 'iou': cfg['iou'], 'sharp': False,
                            **{k: v for k, v in hub_saved.get('detect', {}).items() if k in ('conf', 'iou', 'sharp')}}
        self.profiles = detector.available_profiles()  # files present
        self.loaded = []  # profiles every worker loaded
        self.pool, self.pool_ready, self.pool_error = None, False, None
        self.service = deque(maxlen=300)
        self.started = time.monotonic()
        self.cpu_prev, self.cpu_busy = cpu_times(), None
        self.tasks = []

    # ---------- state ----------
    def load_state(self):
        try:
            return json.loads(STATE_FILE.read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def save_state(self):
        self.saved.update({cam_id: cam.settings() for cam_id, cam in self.cameras.items()})
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps({**self.saved, '__hub__': {'default_profile': self.default_profile,
                                                                     'detect': self.detect_opts}}, indent=2))

    def profile_for(self, cam):
        for name in (cam.profile, self.default_profile, DEFAULT_PROFILE):
            if name and name in self.loaded:
                return name
        return self.loaded[0] if self.loaded else None

    # ---------- worker pool ----------
    def make_pool(self):
        ctx = mp.get_context('spawn')
        counter = ctx.Value('i', 0)
        self.pool = ProcessPoolExecutor(max_workers=WORKERS, mp_context=ctx, initializer=detector.init,
                                        initargs=(counter, detector.cpu_groups(WORKERS, THREADS),
                                                  detector.config_from_env()))
        self.pool_ready = False
        self.tasks.append(asyncio.get_running_loop().create_task(self.warm(self.pool)))

    async def warm(self, pool):
        loop = asyncio.get_running_loop()
        started = time.monotonic()
        try:
            answers = await asyncio.gather(*(loop.run_in_executor(pool, detector.ping, i)
                                             for i in range(WORKERS * 2)))
        except Exception as error:  # model files missing, import error, ...
            self.pool_error = repr(error)
            log.exception('worker pool failed to start')
            return
        if pool is self.pool:
            loaded = set(answers[0][2])
            for answer in answers[1:]:
                loaded &= set(answer[2])
            self.loaded = sorted(loaded)
            if not self.loaded:
                self.pool_error = 'no model profile loaded'
                log.error('workers started but no profile loaded: %s', answers[0])
                return
            self.pool_ready, self.pool_error = True, None
            log.info('workers ready: %d processes, backends %s, profiles %s, default %s, %.1f s',
                     len({a[0] for a in answers}), answers[0][1], self.loaded, self.default_profile,
                     time.monotonic() - started)

    def restart_pool(self):
        old = self.pool
        self.make_pool()
        old.shutdown(wait=False, cancel_futures=True)

    # ---------- cameras ----------
    def attach(self, cam_id, ws, hello):
        cam = self.cameras.get(cam_id)
        if cam is None:
            cam = self.cameras[cam_id] = Camera(cam_id, self.saved.get(cam_id, {}))
        elif cam.ws is not None and cam.ws is not ws:
            asyncio.get_running_loop().create_task(cam.ws.close(code=4001, message=b'replaced'))
        now = time.monotonic()
        cam.ws, cam.info, cam.connected_since = ws, hello, now
        cam.want_results = bool(hello.get('want_results'))
        cam.fps_changed_at, cam.hold_until, cam.pending, cam.link_cap = now, 0.0, None, None
        cam.asked.clear()
        cam.asked_at = now
        cam.totals['connects'] += 1
        if hello.get('framesize') in FRAMESIZES and cam.id not in self.saved:
            cam.framesize = hello['framesize']
        log.info('camera %s connected: %s', cam_id, {k: hello.get(k) for k in ('mac', 'board', 'sensor', 'fw')})
        return cam

    def detach(self, cam, ws):
        if cam.ws is ws:
            cam.ws, cam.connected_since, cam.pending = None, None, None
            log.info('camera %s disconnected', cam.id)

    async def send_config(self, cam):
        if cam.ws is None or cam.ws.closed:
            return
        try:
            await cam.ws.send_str(json.dumps({'type': 'config', 'fps': cam.fps, 'framesize': cam.framesize,
                                              'quality': cam.quality}))
        except (ConnectionResetError, RuntimeError):
            pass

    def on_frame(self, cam, data):
        now = time.monotonic()
        if len(data) < FRAME_HEADER.size + 4 or data[:4] != b'FRM1' or data[16:18] != b'\xff\xd8':
            cam.totals['bad'] += 1
            return
        _, seq, capture_ms, width, height = FRAME_HEADER.unpack_from(data)
        jpeg = data[FRAME_HEADER.size:]
        cam.totals['rx'] += 1
        cam.totals['rx_bytes'] += len(jpeg)
        cam.note('rx', len(jpeg), now)
        context, cam.frame_context = cam.frame_context, None
        at = context['received_at'] if context and context['seq'] == seq else time.time()
        frame = {'seq': seq, 'capture_ms': capture_ms, 'recv': now, 'jpeg': jpeg, 'order': cam.order, 'source_at': at}
        cam.order += 1
        if not self.pool_ready:
            self.notify(cam, {'type': 'skip', 'seq': seq, 'why': 'pool'})
            return
        if cam.inflight < INFLIGHT:
            self.start(cam, frame)
        else:
            if cam.pending is not None:
                cam.totals['dropped'] += 1
                cam.note('drop', 1, now)
                self.notify(cam, {'type': 'skip', 'seq': cam.pending['seq'], 'why': 'busy'})
            cam.pending = frame

    def notify(self, cam, message):
        """Text to an Edge Gateway connection (never to a plain camera)."""
        if cam.want_results and cam.ws is not None and not cam.ws.closed:
            asyncio.get_running_loop().create_task(self._send(cam.ws, json.dumps(message, separators=(',', ':'))))

    @staticmethod
    async def _send(ws, text):
        try:
            await ws.send_str(text)
        except (ConnectionResetError, RuntimeError):
            pass

    def on_text(self, cam, text):
        try:
            message = json.loads(text)
        except ValueError:
            return
        if message.get('type') == 'frame_context':
            at, seq = message.get('received_at'), message.get('seq')
            if type(seq) is int and isinstance(at, (int, float)) and 0 < at <= time.time() + 300:
                cam.frame_context = {'seq': seq, 'received_at': at}
        if message.get('type') == 'stats':
            cam.esp, cam.esp_at = message, time.monotonic()

    def start(self, cam, frame):
        cam.inflight += 1
        asyncio.get_running_loop().create_task(self.process(cam, frame))

    async def process(self, cam, frame):
        loop = asyncio.get_running_loop()
        result = None
        profile = self.profile_for(cam)
        try:
            result = await loop.run_in_executor(self.pool, detector.detect, frame['jpeg'], profile,
                                                dict(self.detect_opts))
        except BrokenProcessPool:
            if self.pool_ready:
                log.error('worker pool broke; restarting')
                self.restart_pool()
        except Exception:
            log.exception('detection failed for %s', cam.id)
        finally:
            cam.inflight -= 1
            if cam.pending is not None and cam.ws is not None:
                frame_next, cam.pending = cam.pending, None
                self.start(cam, frame_next)
        if not result or 'error' in result:
            cam.totals['errors'] += 1
            self.notify(cam, {'type': 'skip', 'seq': frame['seq'], 'why': (result or {}).get('error', 'error')})
            return
        now = time.monotonic()
        latency = now - frame['recv']
        self.service.append(result['ms']['total'] / 1000)
        cam.totals['done'] += 1
        cam.note('done', latency, now)
        # every analysed frame goes to the gateway, also one that finished after a newer one
        message = {'type': 'result', 'seq': frame['seq'], 'capture_ms': frame['capture_ms'],
                   'profile': result['profile'], 'w': result['w'], 'h': result['h'],
                   'objects': result['objects'], 'infer_ms': result['ms']['total'],
                   'server_ms': round(latency * 1000, 1), 'worker': result['worker']}
        if 'sharp' in result:  # {frame, objects: [per object, None for non-person]}
            message['sharp'] = result['sharp']
        self.notify(cam, message)
        persons = [[*o[2:6], o[1]] for o in result['objects'] if o[0] == 'person']
        ppe = [[o[0], *o[2:6], o[1]] for o in result['objects'] if o[0] != 'person']
        result.update(persons=persons, ppe=ppe)
        people = apd.assess(result['persons'], result['ppe'])
        summary = apd.summary(people)
        meta = json.dumps({'type': 'frame', 'camera': cam.id, 'seq': frame['seq'], 'w': result['w'],
                           'h': result['h'], 'people': people, 'ppe': result['ppe'], 'summary': summary,
                           'objects': result['objects'], 'profile': result['profile'],
                           'sharp': result.get('sharp'), 'source': 'sbx',
                           'source_received_at': frame['source_at'],
                           'received_at_ms': round((time.time() - latency) * 1000),
                           'latency_ms': round(latency * 1000), 'infer_ms': result['ms']}).encode()
        packet = struct.pack('<I', len(meta)) + meta + frame['jpeg']
        cam.archive.append((frame['seq'], frame['source_at'], now, packet))
        cam.archive_bytes += len(packet)
        while cam.archive and (now - cam.archive[0][2] > 20 or cam.archive_bytes > 12 * 1024 * 1024 or len(cam.archive) > 300):
            cam.archive_bytes -= len(cam.archive.popleft()[3])
        if frame['order'] < cam.shown:
            cam.totals['late'] += 1
            return
        cam.shown, cam.summary, cam.last_packet = frame['order'], summary, packet
        for viewer in list(self.viewers):
            viewer.push(cam.id, packet)
        if cam.ws is not None and now - cam.det_sent_at >= DET_TO_CAMERA_S:
            cam.det_sent_at = now
            asyncio.get_running_loop().create_task(self.send_det(cam, now))

    async def send_det(self, cam, now):
        """APD result for the board's status OLED; older firmware ignores unknown types."""
        if cam.ws is None or cam.ws.closed:
            return
        w = cam.window(now)
        message = dict(cam.summary, type='det', det_fps=w['done_fps'], latency_ms=w['latency_ms_p50'],
                       mode=cam.mode, reason=cam.reason)
        try:
            await cam.ws.send_str(json.dumps(message, ensure_ascii=False))
        except (ConnectionResetError, RuntimeError):
            pass

    # ---------- frame-rate control ----------
    def capacity(self):
        """Frames/s the pool can sustain, from the recent per-frame worker time."""
        if len(self.service) < 10:
            return None
        return WORKERS / percentile(list(self.service), 50) * CAPACITY_TARGET

    async def control_loop(self):
        while True:
            await asyncio.sleep(CONTROL_PERIOD_S)
            total, idle = cpu_times()
            dt, di = total - self.cpu_prev[0], idle - self.cpu_prev[1]
            self.cpu_prev = (total, idle)
            self.cpu_busy = round(100 * (1 - di / dt), 1) if dt else None
            try:
                await self.control()
            except Exception:
                log.exception('control step failed')

    async def control(self):
        now = time.monotonic()
        live = [cam for cam in self.cameras.values() if cam.ws is not None]
        capacity = self.capacity()
        share = capacity / max(1, len(live)) if capacity else None
        for cam in live:
            cam.ask(now)
            w = cam.window(now)
            if cam.mode == 'manual':
                target, reason = cam.manual_fps, 'manual'
            else:
                target, reason = cam.auto_max, f'maks. auto {cam.auto_max:g} fps'
                if share is not None and share < target:
                    target, reason = share, f'kapasitas server ±{share:.1f} fps per kamera'
                planned = target
                trend = cam.trend(now)  # None until ~TREND_S of data since connect / the last cut
                cut = False
                if trend and trend['ratio'] < LINK_SHORT:
                    cut = True
                    # For ~15 s the link carried clearly less than asked: plan for what it did carry.
                    cam.link_cap = max(FPS_MIN, trend['rx_fps'])
                    cam.hold_until = now + TREND_S
                    log.info('camera %s link carried %.0f%% of %g fps over %.0f s', cam.id,
                             100 * trend['ratio'], cam.fps, trend['span'])
                elif cam.link_cap is not None and now >= cam.hold_until and w['rx_fps'] >= 0.9 * cam.fps:
                    cam.link_cap += 1.0  # probe upward, about 1 fps per 2 s
                    if cam.link_cap >= cam.auto_max:
                        cam.link_cap = None
                if cam.link_cap is not None and cam.link_cap < target:
                    target, reason = cam.link_cap, f'jaringan kamera ±{cam.link_cap:.1f} fps'
                pool_full = self.cpu_busy is not None and self.cpu_busy > 85
                if trend and now >= cam.hold_until and ((trend['latency_ms_p95'] or 0) > 1500
                                                        or (trend['drop_pct'] > 5 and pool_full)):
                    # Safety net (pool capacity is already planned above). Busy drops count only while
                    # the CPU is full: drops from bursts after a network stall do not shrink with the
                    # rate. One cut per hold, never below half the plan.
                    cut = True
                    cam.hold_until = now + TREND_S
                    target, reason = max(min(target, cam.fps * 0.8), planned * 0.5), 'server tertinggal'
                if cut:
                    cam.asked.clear()  # judge the new rate on fresh data
                if target > cam.fps:
                    # after a cut hold the rate for TREND_S, then climb about 1 fps per 2 s
                    if now < cam.hold_until:
                        target, reason = cam.fps, f'tahan {cam.hold_until - now:.0f} s setelah turun'
                    else:
                        target = min(target, cam.fps + 1)
                target = clamp(target, FPS_MIN, cam.auto_max)
            target = round(target * 2) / 2
            cam.reason = reason
            if abs(target - cam.fps) >= 0.5:
                log.info('camera %s fps %g -> %g (%s)', cam.id, cam.fps, target, reason)
                cam.fps, cam.fps_changed_at = target, now
                await self.send_config(cam)

    async def apply_command(self, message):
        cam = self.cameras.get(str(message.get('camera')))
        if cam is None:
            return
        try:
            fps = clamp(float(message.get('fps', cam.fps)), FPS_MIN, FPS_MAX)
            quality = int(clamp(int(message.get('quality', cam.quality)), 6, 40))
        except (TypeError, ValueError):
            return
        mode = message.get('mode') if message.get('mode') in ('auto', 'manual') else cam.mode
        framesize = message.get('framesize') if message.get('framesize') in FRAMESIZES else cam.framesize
        cam.mode, cam.framesize, cam.quality = mode, framesize, quality
        if mode == 'manual':
            cam.manual_fps = cam.fps = fps
            cam.reason = 'manual'
        else:
            cam.auto_max = fps
            cam.fps = min(cam.fps, fps)
            cam.hold_until, cam.link_cap = 0.0, None
        cam.asked.clear()
        cam.fps_changed_at = cam.asked_at = time.monotonic()
        log.info('camera %s set by viewer: %s', cam.id, cam.settings())
        self.save_state()
        await self.send_config(cam)

    # ---------- status ----------
    def status(self):
        now = time.monotonic()
        cameras = []
        for cam in sorted(self.cameras.values(), key=lambda c: c.id):
            esp = dict(cam.esp)
            if cam.esp_at:
                esp['age_s'] = round(now - cam.esp_at, 1)
            cameras.append({
                'id': cam.id, 'online': cam.ws is not None, 'fps': cam.fps, 'reason': cam.reason,
                'active_profile': self.profile_for(cam), 'gateway': cam.want_results,
                **cam.settings(), 'window': cam.window(now), 'esp': esp, 'totals': cam.totals,
                'summary': cam.summary, 'info': {k: cam.info.get(k) for k in ('mac', 'board', 'sensor', 'fw')},
                'connected_s': round(now - cam.connected_since) if cam.connected_since else None,
            })
        service = list(self.service)
        capacity = self.capacity()
        return {
            'type': 'status',
            'server': {
                'time_ms': round(time.time() * 1000),
                'uptime_s': round(now - self.started), 'workers': WORKERS, 'threads': THREADS,
                'pool_ready': self.pool_ready, 'pool_error': self.pool_error, 'cpu_busy_pct': self.cpu_busy,
                'infer_ms_p50': round(percentile(service, 50) * 1000) if service else None,
                'capacity_fps': round(capacity, 1) if capacity else None, 'viewers': len(self.viewers),
                'auto_max_default': AUTO_MAX, 'fps_min': FPS_MIN, 'fps_max': FPS_MAX,
                'profiles_loaded': self.loaded, 'default_profile': self.default_profile,
                'detect': self.detect_opts,
            },
            'cameras': cameras,
        }

    async def status_loop(self):
        while True:
            await asyncio.sleep(1.0)
            if not self.viewers:
                continue
            text = json.dumps(self.status())
            for viewer in list(self.viewers):
                viewer.push_status(text)

    # ---------- viewer sessions ----------
    def authed(self, request):
        token = request.cookies.get('session', '')
        expiry = self.sessions.get(token)
        if not expiry or expiry < time.time():
            self.sessions.pop(token, None)
            return False
        return True


def client_ip(request):
    return request.headers.get('X-Forwarded-For', request.remote or '').split(',')[0].strip()


async def index(request):
    hub = request.app['hub']
    return web.FileResponse(STATIC / ('index.html' if hub.authed(request) else 'login.html'),
                            headers={'Cache-Control': 'no-store'})


async def login(request):
    hub = request.app['hub']
    ip, now = client_ip(request), time.time()
    attempts = [t for t in hub.logins.get(ip, []) if now - t < 600]
    if len(attempts) >= 10:
        raise web.HTTPTooManyRequests(text='Terlalu banyak percobaan. Coba lagi 10 menit lagi.')
    form = await request.post()
    if not VIEW_PASSWORD or not hmac.compare_digest(str(form.get('password', '')), VIEW_PASSWORD):
        hub.logins[ip] = attempts + [now]
        raise web.HTTPFound('/?gagal=1')
    token = secrets.token_urlsafe(32)
    hub.sessions[token] = now + SESSION_TTL_S
    response = web.HTTPFound('/')
    response.set_cookie('session', token, max_age=SESSION_TTL_S, httponly=True, secure=True, samesite='Strict')
    raise response


async def logout(request):
    request.app['hub'].sessions.pop(request.cookies.get('session', ''), None)
    response = web.HTTPFound('/')
    response.del_cookie('session')
    raise response


async def api_status(request):
    hub = request.app['hub']
    if not hub.authed(request):
        raise web.HTTPUnauthorized()
    return web.json_response(hub.status(), headers={'Cache-Control': 'no-store'})


async def health(request):
    hub = request.app['hub']
    return web.json_response({'ok': True, 'pool_ready': hub.pool_ready, 'pool_error': hub.pool_error,
                              'profiles_loaded': hub.loaded, 'default_profile': hub.default_profile,
                              'cameras_online': sum(c.ws is not None for c in hub.cameras.values())})


def admin_only(request):
    header = request.headers.get('Authorization', '')
    token = header[7:] if header.startswith('Bearer ') else ''
    if not ADMIN_TOKEN or not hmac.compare_digest(token, ADMIN_TOKEN):
        raise web.HTTPUnauthorized(text='admin token salah')


async def admin_models(request):
    admin_only(request)
    hub = request.app['hub']
    return web.json_response({'files': hub.profiles, 'loaded': hub.loaded, 'default': hub.default_profile,
                              'cameras': {c.id: {'override': c.profile, 'active': hub.profile_for(c),
                                                 'online': c.ws is not None} for c in hub.cameras.values()}})


async def admin_stats(request):
    admin_only(request)
    hub = request.app['hub']
    status = hub.status()
    return web.json_response({'server': status['server'], 'cameras': [
        {k: c[k] for k in ('id', 'online', 'fps', 'reason', 'mode', 'manual_fps', 'auto_max', 'framesize', 'quality',
                           'active_profile', 'gateway', 'window', 'totals', 'connected_s')}
        for c in status['cameras']]})


async def admin_json(request):
    admin_only(request)
    try:
        body = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text='json expected')
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text='object expected')
    return body


async def admin_detect(request):
    """Detection options from SGSM: conf (box floor), iou (NMS), sharp (sharpness numbers on/off)."""
    body = await admin_json(request)
    hub = request.app['hub']
    opts = dict(hub.detect_opts)
    try:
        if 'conf' in body:
            opts['conf'] = round(float(body['conf']), 3)
        if 'iou' in body:
            opts['iou'] = round(float(body['iou']), 3)
    except (TypeError, ValueError):
        raise web.HTTPBadRequest(text='conf / iou must be numbers')
    if 'sharp' in body:
        opts['sharp'] = bool(body['sharp'])
    if not 0.05 <= opts['conf'] <= 0.6 or not 0.3 <= opts['iou'] <= 0.9:
        raise web.HTTPBadRequest(text='conf 0.05..0.6, iou 0.3..0.9')
    if opts != hub.detect_opts:
        hub.detect_opts = opts
        hub.save_state()
        log.info('detect options set: %s', opts)
    return web.json_response({'detect': hub.detect_opts})


async def admin_camera(request):
    """Frame settings of one camera from SGSM: mode auto|manual, fps (auto: upper limit), framesize, quality."""
    body = await admin_json(request)
    hub = request.app['hub']
    cam = hub.cameras.get(str(body.get('camera') or ''))
    if cam is None:
        raise web.HTTPNotFound(text='unknown camera')
    message = {'camera': cam.id}
    if body.get('mode') not in (None, 'auto', 'manual'):
        raise web.HTTPBadRequest(text='mode auto|manual')
    if body.get('framesize') not in (None, *FRAMESIZES):
        raise web.HTTPBadRequest(text=f'framesize {"|".join(FRAMESIZES)}')
    for key in ('mode', 'fps', 'framesize', 'quality'):
        if body.get(key) is not None:
            message[key] = body[key]
    if 'fps' not in message:
        mode = message.get('mode', cam.mode)
        message['fps'] = cam.manual_fps if mode == 'manual' else cam.auto_max
    await hub.apply_command(message)
    return web.json_response({'camera': cam.id, **cam.settings()})


async def admin_forget(request):
    admin_only(request)
    hub = request.app['hub']
    try:
        camera = str((await request.json()).get('camera') or '')
    except ValueError:
        raise web.HTTPBadRequest(text='json expected')
    cam = hub.cameras.get(camera)
    if cam is None and camera not in hub.saved:
        raise web.HTTPNotFound(text='unknown camera')
    if cam is not None and cam.ws is not None:
        raise web.HTTPConflict(text='camera is online')
    hub.cameras.pop(camera, None)
    hub.saved.pop(camera, None)
    hub.save_state()
    log.info('camera %s forgotten', camera)
    return await admin_models(request)


async def admin_profile(request):
    admin_only(request)
    hub = request.app['hub']
    try:
        body = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text='json expected')
    camera, profile = str(body.get('camera') or ''), body.get('profile')
    if profile is not None and profile not in hub.loaded:
        raise web.HTTPConflict(text=f'profile not loaded; loaded: {hub.loaded}')
    if camera == '*':
        if profile is None:
            raise web.HTTPBadRequest(text='default profile cannot be null')
        hub.default_profile = profile
    elif camera in hub.cameras:
        hub.cameras[camera].profile = profile
    else:
        raise web.HTTPNotFound(text='unknown camera')
    hub.save_state()
    log.info('profile set: camera %s -> %s', camera, profile)
    return await admin_models(request)


async def camera_ws(request):
    hub = request.app['hub']
    header = request.headers.get('Authorization', '')
    token = header[7:] if header.startswith('Bearer ') else ''
    if not CAMERA_TOKEN or not hmac.compare_digest(token, CAMERA_TOKEN):
        raise web.HTTPUnauthorized(text='camera token salah')
    # Long heartbeat: on a lossy camera link a pong can wait behind seconds of
    # queued frame data, and closing forces a slow new TLS handshake.
    ws = web.WebSocketResponse(protocols=('arduino',), heartbeat=60, max_msg_size=1 << 20, compress=False)
    await ws.prepare(request)
    cam = None
    try:
        first = await ws.receive(timeout=15)
        hello = json.loads(first.data) if first.type == WSMsgType.TEXT else {}
        if hello.get('type') != 'hello':
            await ws.close(code=4000, message=b'hello expected')
            return ws
        cam_id = str(hello.get('id') or '')
        if not ID_RE.match(cam_id):
            cam_id = 'cam-' + re.sub(r'[^0-9a-fA-F]', '', str(hello.get('mac', '')))[-6:].lower() or 'cam'
        cam = hub.attach(cam_id, ws, hello)
        await hub.send_config(cam)
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                hub.on_frame(cam, msg.data)
            elif msg.type == WSMsgType.TEXT:
                hub.on_text(cam, msg.data)
    except (asyncio.TimeoutError, ValueError) as error:
        log.info('camera session from %s ended early: %r', client_ip(request), error)
    finally:
        if cam:
            hub.detach(cam, ws)
            log.info('camera %s socket closed: code %s, %s', cam.id, ws.close_code, ws.exception())
    return ws


async def view_ws(request):
    hub = request.app['hub']
    camera = request.match_info.get('camera')
    if camera is not None:
        admin_only(request)
        if not ID_RE.fullmatch(camera):
            raise web.HTTPNotFound()
    elif not hub.authed(request):
        raise web.HTTPUnauthorized()
    ws = web.WebSocketResponse(heartbeat=20, compress=False)  # JPEG does not compress
    await ws.prepare(request)
    viewer = Viewer(ws, require_ack=camera is not None or request.query.get('flow') == 'ack', camera=camera)
    hub.viewers.add(viewer)
    task = asyncio.get_running_loop().create_task(viewer.run())
    try:
        if camera is None:
            viewer.push_status(json.dumps(hub.status()))
        for cam in hub.cameras.values():
            if cam.last_packet:
                viewer.push(cam.id, cam.last_packet)
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    message = json.loads(msg.data)
                except ValueError:
                    continue
                if message.get('type') == 'config' and camera is None:
                    await hub.apply_command(message)
                elif message.get('type') == 'frame_ack':
                    viewer.acknowledge(message.get('camera'), message.get('seq'))
    finally:
        hub.viewers.discard(viewer)
        task.cancel()
    return ws


async def admin_frame(request):
    """Exact analysed SBX frame, bound to gateway arrival time (no nearest fallback)."""
    admin_only(request)
    cam = request.app['hub'].cameras.get(request.match_info['camera'])
    if cam is None:
        raise web.HTTPNotFound()
    if 'seq' in request.query:
        try:
            seq, at = int(request.query['seq']), float(request.query['at'])
        except (ValueError, KeyError):
            raise web.HTTPBadRequest()
        packet = next((p for n,t,mono,p in reversed(cam.archive)
                       if n == seq and abs(t-at) <= .05 and time.monotonic()-mono <= 20), None)
    else:
        packet = cam.archive[-1][3] if cam.archive and time.monotonic()-cam.archive[-1][2] <= 3 else None
    if packet is None:
        raise web.HTTPNotFound(text='exact inference frame unavailable')
    return web.Response(body=packet, content_type='application/octet-stream', headers={'Cache-Control':'no-store'})


async def on_startup(app):
    hub = app['hub']
    hub.make_pool()
    loop = asyncio.get_running_loop()
    hub.tasks += [loop.create_task(hub.control_loop()), loop.create_task(hub.status_loop())]


async def on_cleanup(app):
    hub = app['hub']
    for task in hub.tasks:
        task.cancel()
    if hub.pool:
        hub.pool.shutdown(wait=False, cancel_futures=True)


@web.middleware
async def security_headers(request, handler):
    response = await handler(request)
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('Referrer-Policy', 'no-referrer')
    return response


def make_app():
    app = web.Application(middlewares=[security_headers], client_max_size=1 << 20)
    app['hub'] = Hub()
    app.add_routes([
        web.get('/', index), web.post('/login', login), web.get('/logout', logout),
        web.get('/api/status', api_status), web.get('/health', health),
        web.get('/api/admin/models', admin_models), web.post('/api/admin/profile', admin_profile),
        web.get('/api/admin/stats', admin_stats), web.post('/api/admin/forget', admin_forget),
        web.post('/api/admin/detect', admin_detect), web.post('/api/admin/camera', admin_camera),
        web.get('/ws/camera', camera_ws), web.get('/ws/view', view_ws),
        web.get('/api/admin/live/{camera}', view_ws), web.get('/api/admin/frame/{camera}', admin_frame),
        web.static('/static', STATIC),
    ])
    app.on_startup.append(on_startup)
    app.on_cleanup.append(on_cleanup)
    return app


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    if not CAMERA_TOKEN or not VIEW_PASSWORD:
        raise SystemExit('Set CAMERA_TOKEN and VIEW_PASSWORD')
    web.run_app(make_app(), host='0.0.0.0', port=PORT, access_log=None)


if __name__ == '__main__':
    main()

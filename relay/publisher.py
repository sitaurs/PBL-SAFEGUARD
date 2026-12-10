"""Per-camera H.264 publisher for Roboflow Cloud Streaming (relay mode `roboflow`).

Each camera's JPEG frames are piped into one ffmpeg process, which encodes
H.264 (baseline, no B-frames) and pushes it over RTMPS to the camera's
Roboflow source.

Timing is done here, not by ffmpeg: a ticker writes the newest camera frame
to ffmpeg every 1/OUT_FPS s (input -framerate OUT_FPS), repeating the last
frame when the camera is slower, so Roboflow always gets a steady stream.
(ffmpeg's wall-clock input timestamps proved unreliable: it dropped almost
every frame.) When no new frame arrived for STALE_S, the ticker feeds a
grey NO SIGNAL picture instead of repeating an old one as if it were live,
so the RTMPS stream (and the Roboflow job) stays up while a camera is away;
the publisher lives on after the camera disconnects and resumes with its
frames when it comes back.

The relay never waits on ffmpeg: a tick that finds the previous write still
pending is skipped (counted in `late`), so a slow encoder or uplink cannot
stall the camera connection. ffmpeg is restarted with backoff if it exits.

PUBLISH_MODE=vfr sends only unique camera frames instead: ffmpeg stamps each
JPEG with its arrival time (-use_wallclock_as_timestamps, -fps_mode
passthrough), so a 1 fps camera gives a 1 fps video and Roboflow never sees a
repeated picture. NO SIGNAL then goes out once per second while the camera is
stale. Key frames every 2 s in both modes.

Frame ledger (both modes): every picture handed to ffmpeg is recorded as
(epoch, n, kind, seq, cap_ms, t_in, t_out), where epoch counts ffmpeg starts,
n is the picture's index within that ffmpeg run, kind is frame / repeat /
nosignal and seq/cap_ms come from the camera's FRM1 header. Results coming
back from Roboflow are matched against it to drop repeated or placeholder
pictures (the decision engine counts only unique camera frames).
PUBLISH_LEDGER_DIR writes it as JSONL, PUBLISH_RECORD_DIR also stores each
unique camera JPEG (for offline replay); both are for tests.

Frame code (PUBLISH_FRAMECODE=1): Roboflow's frameId/timestamp cannot be
mapped back to our pictures (Phase 0, docs/handoff/RENCANA_DECISION_ENGINE.md
section 12), so every picture carries its own label. The relay writes the
label into the JPEG as an EXIF ImageDescription (no re-encoding), ffmpeg
pads the video to 640x528 and draws the label as a Code 39 barcode in the
bottom 48 px (drawtext %{metadata}, font fonts/LibreBarcode39-Regular.ttf,
OFL). The Workflow (relay/workflow-framecode.json) decodes the strip with
roboflow_core/barcode_detector@v1; the model still sees the whole frame and
camera-picture coordinates are unchanged. Each result says which picture it
came from:
  F<seq>  unique camera frame (camera seq mod 1e8, 8 digits)
  R<seq>  CFR repeat of that frame (no new evidence)
  N<n>    NO SIGNAL placeholder
Checked: 450/450 labels decoded after H.264 900 kbit/s, STB ffmpeg 6.1.
"""
import asyncio
import json
import logging
import os
import re
import shlex
import struct
import subprocess
import time
from pathlib import Path
from collections import deque

log = logging.getLogger('relay.publisher')

OUT_FPS = int(os.environ.get('PUBLISH_FPS', '15'))
BITRATE = os.environ.get('PUBLISH_BITRATE', '900k')
FFMPEG = os.environ.get('FFMPEG', 'ffmpeg')
STALE_S = float(os.environ.get('PUBLISH_STALE_S', '2'))
MODE = os.environ.get('PUBLISH_MODE', 'cfr')  # cfr | vfr
KEY_S = 2  # key frame interval
LEDGER_DIR = os.environ.get('PUBLISH_LEDGER_DIR')
RECORD_DIR = os.environ.get('PUBLISH_RECORD_DIR')
LEDGER_KEEP = 3000  # entries in memory per camera (~3 min at 15 fps)
FRAMECODE = os.environ.get('PUBLISH_FRAMECODE', '0') == '1'
FRAMECODE_FONT = os.environ.get('PUBLISH_FRAMECODE_FONT',
                                str(Path(__file__).resolve().parent / 'fonts' / 'LibreBarcode39-Regular.ttf'))
STRIP_H = 48  # px below the 640x480 camera picture
SEQ_MOD = 10 ** 8


def frame_code(kind, number):
    """Label drawn as a barcode: F/R/N + 8 digits."""
    return f'{ {"frame": "F", "repeat": "R", "nosignal": "N"}[kind]}{number % SEQ_MOD:08d}'


def tag_jpeg(jpeg, text):
    """JPEG with an EXIF APP1 (ImageDescription = text) right after SOI; ffmpeg exposes it as frame metadata."""
    if jpeg[:2] != b'\xff\xd8':
        return jpeg
    value = text.encode() + b'\0'
    ifd = struct.pack('<H', 1) + struct.pack('<HHII', 0x010E, 2, len(value), 26) + struct.pack('<I', 0) + value
    body = b'Exif\0\0' + b'II*\0' + struct.pack('<I', 8) + ifd
    return jpeg[:2] + b'\xff\xe1' + struct.pack('>H', len(body) + 2) + body + jpeg[2:]


def jpeg_ok(jpeg):
    """Cheap structural check: SOI at the start, EOI near the end."""
    return len(jpeg) > 200 and jpeg[:2] == b'\xff\xd8' and b'\xff\xd9' in jpeg[-32:]


def target_url(cam_id):
    """RTMPS URL for a camera, or None when it has no stream key configured.

    RTMPS_URL_CAM_1 for cam-1 (dashes become underscores): the "Copy full URL"
    value from Roboflow, used as is. Sources live on different ingest hosts
    (live / live2 ...), so a full URL is safer than RTMPS_SERVER + RTMPS_KEY_CAM_1,
    which is only the fallback. PUBLISH_URL_OVERRIDE (e.g. /tmp/{id}.flv)
    replaces both for offline tests.
    """
    override = os.environ.get('PUBLISH_URL_OVERRIDE')
    if override:
        return override.replace('{id}', cam_id)
    suffix = cam_id.upper().replace('-', '_')
    full = os.environ.get('RTMPS_URL_' + suffix)
    if full:
        return full.strip()
    key = os.environ.get('RTMPS_KEY_' + suffix)
    server = os.environ.get('RTMPS_SERVER', '').rstrip('/')
    if not key or not server:
        return None
    return f'{server}/{key}'


_placeholder = None


def placeholder_jpeg():
    """640x480 grey JPEG with "NO SIGNAL" (plain grey if drawtext is missing)."""
    global _placeholder
    if _placeholder is None:
        base = [FFMPEG, '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=c=0x303030:s=640x480']
        tail = ['-frames:v', '1', '-c:v', 'mjpeg', '-f', 'image2pipe', 'pipe:1']
        text = ['-vf', "drawtext=text='NO SIGNAL':fontcolor=white:fontsize=48:x=(w-tw)/2:y=(h-th)/2"]
        for args in (base + text + tail, base + tail):
            try:
                out = subprocess.run(args, capture_output=True, timeout=10).stdout
            except (OSError, subprocess.TimeoutExpired):
                out = b''
            if out.startswith(b'\xff\xd8'):
                _placeholder = out
                break
        else:
            _placeholder = b''
    return _placeholder or None


_URL_RE = re.compile(r'rtmps?://\S+')


def redact_text(text):
    """Stream keys out of any log line (ffmpeg prints the full URL on errors)."""
    return _URL_RE.sub(lambda m: redact(m.group(0)), text)


def redact(url):
    """Hide the stream key in logs and stats."""
    if url.startswith('rtmp'):
        head, _, _key = url.rpartition('/')
        return f'{head}/***'
    return url


class Publisher:
    def __init__(self, cam_id, url):
        self.cam_id, self.url = cam_id, url
        self.proc = None
        self.state = 'starting'  # starting -> running -> restarting / stopped
        self.writing = False
        self.latest, self.latest_seq, self.latest_at = None, None, 0.0
        self.latest_meta = None  # (cap_ms, t_in) of the newest camera frame
        self.mode = MODE
        self.epoch, self.n = 0, 0  # ffmpeg run, picture index within it
        self.ledger = deque(maxlen=LEDGER_KEEP)
        self.ledger_file = None
        if LEDGER_DIR:
            os.makedirs(LEDGER_DIR, exist_ok=True)
            self.ledger_file = open(os.path.join(LEDGER_DIR, f'{cam_id}-ledger.jsonl'), 'a', buffering=1)
        self.record_dir = os.path.join(RECORD_DIR, cam_id) if RECORD_DIR else None
        if self.record_dir:
            os.makedirs(self.record_dir, exist_ok=True)
        self.wake = asyncio.Event()
        self.framecode = FRAMECODE and os.path.exists(FRAMECODE_FONT)
        if FRAMECODE and not self.framecode:
            log.warning('%s: frame code off, font missing: %s', cam_id, FRAMECODE_FONT)
        self.bad_jpeg = 0
        self.frames_in = self.frames_out = self.dropped = self.restarts = 0
        self.repeats = self.late = self.stale_ticks = 0
        self.last_error = None
        self.started_at = None
        self.sent = deque(maxlen=900)  # (wall time, camera seq) of frames handed to ffmpeg
        self.closed = False
        self.no_signal = placeholder_jpeg()
        loop = asyncio.get_running_loop()
        self.task = loop.create_task(self.supervise())
        self.ticker = loop.create_task(self.tick() if self.mode == 'cfr' else self.feed())

    def command(self):
        out = ['-f', 'flv', self.url] if self.url.startswith('rtmp') else ['-y', self.url]
        if self.mode == 'vfr':  # timestamps = arrival time, every picture kept
            src = ['-use_wallclock_as_timestamps', '1', '-f', 'image2pipe', '-framerate', '1000',
                   '-c:v', 'mjpeg', '-i', 'pipe:0']
            timing = ['-fps_mode', 'passthrough']
        else:
            src = ['-f', 'image2pipe', '-c:v', 'mjpeg', '-framerate', str(OUT_FPS), '-i', 'pipe:0']
            timing = []
        vf = 'scale=640:480:in_range=pc:out_range=tv'
        if self.framecode:
            font = FRAMECODE_FONT.replace('\\', '/').replace(':', '\\:').replace("'", '')
            vf += (f',pad=640:{480 + STRIP_H}:0:0:white,drawtext=fontfile={font}:'
                   f"text='*%{{metadata\\:ImageDescription}}*':fontsize=56:fontcolor=black:"
                   f'x=(w-tw)/2:y=480+({STRIP_H}-th)/2')
        return [FFMPEG, '-hide_banner', '-loglevel', 'error', '-nostats', *src,
                '-vf', vf + ',format=yuv420p', *timing,
                '-c:v', 'libx264', '-preset', 'ultrafast', '-tune', 'zerolatency', '-profile:v', 'baseline',
                '-bf', '0', '-force_key_frames', f'expr:gte(t,n_forced*{KEY_S})',
                '-b:v', BITRATE, '-maxrate', BITRATE, '-bufsize', BITRATE, '-an', *out]

    async def supervise(self):
        backoff = 1
        while not self.closed:
            cmd = self.command()
            log.info('%s: starting ffmpeg -> %s', self.cam_id, redact(self.url))
            log.debug('%s', ' '.join(shlex.quote(c) for c in cmd[:-1]))
            try:
                self.proc = await asyncio.create_subprocess_exec(
                    *cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE)
            except OSError as error:
                self.last_error = f'ffmpeg: {error}'[:60]
                self.state = 'restarting'
                await asyncio.sleep(10)
                continue
            self.state, self.started_at = 'running', time.monotonic()
            self.epoch += 1
            self.n = 0
            self.log_entry({'ev': 'ffmpeg_start', 'epoch': self.epoch, 'mode': self.mode, 't': time.time()})
            reader = asyncio.get_running_loop().create_task(self.read_stderr(self.proc))
            code = await self.proc.wait()
            await reader
            if self.closed:
                break
            ran = time.monotonic() - self.started_at
            backoff = 1 if ran > 30 else min(backoff * 2, 30)
            self.restarts += 1
            self.state = 'restarting'
            log.warning('%s: ffmpeg exited %s after %.0f s; restart in %d s (%s)',
                        self.cam_id, code, ran, backoff, self.last_error)
            await asyncio.sleep(backoff)
        self.state = 'stopped'

    async def read_stderr(self, proc):
        async for raw in proc.stderr:
            line = redact_text(raw.decode('utf-8', 'replace').strip())
            if line:
                self.last_error = line[:80]
                log.warning('%s ffmpeg: %s', self.cam_id, line)

    def log_entry(self, entry):
        if self.ledger_file:
            try:
                self.ledger_file.write(json.dumps(entry, separators=(',', ':')) + '\n')
            except OSError as error:
                log.warning('%s: ledger write failed (%r); ledger file off', self.cam_id, error)
                self.ledger_file = None

    def push(self, jpeg, seq, cap_ms=None, t_in=None):
        """Newest camera frame; the ticker/feeder sends it. A frame replaced before it was sent is dropped."""
        if not jpeg_ok(jpeg):
            self.bad_jpeg += 1
            self.log_entry({'ev': 'bad_jpeg', 'seq': seq, 'size': len(jpeg), 't_in': round(time.time(), 3)})
            return
        self.frames_in += 1
        t_in = t_in or time.time()
        if self.latest is not None and self.latest_seq is not None:
            self.dropped += 1  # camera faster than the output: this frame was never sent
        self.latest, self.latest_seq, self.latest_at = jpeg, seq, time.monotonic()
        self.latest_meta = (cap_ms, t_in)
        self.log_entry({'ev': 'in', 'seq': seq, 'cap_ms': cap_ms, 't_in': round(t_in, 3), 'size': len(jpeg)})
        if self.record_dir:
            try:
                with open(os.path.join(self.record_dir, f'{seq:08d}.jpg'), 'wb') as f:
                    f.write(jpeg)
            except OSError as error:
                log.warning('%s: recording failed (%r); recording off', self.cam_id, error)
                self.record_dir = None
        self.wake.set()

    def start_write(self, proc, jpeg, kind, seq, meta):
        """Hand one picture to ffmpeg and record it in the ledger."""
        cap_ms, t_in = meta if meta else (None, None)
        entry = {'ev': 'out', 'epoch': self.epoch, 'n': self.n, 'kind': kind, 'seq': seq, 'cap_ms': cap_ms,
                 't_in': round(t_in, 3) if t_in else None, 't_out': round(time.time(), 3)}
        if self.framecode:
            entry['code'] = frame_code(kind, self.n if seq is None else seq)
            jpeg = tag_jpeg(jpeg, entry['code'])
        self.n += 1
        self.ledger.append(entry)
        self.log_entry(entry)
        self.writing = True
        asyncio.get_running_loop().create_task(self.write(proc, jpeg, seq))

    def writable(self):
        proc = self.proc
        if self.state != 'running' or proc is None or proc.stdin is None or proc.stdin.is_closing():
            return None
        return proc

    async def tick(self):
        """CFR: one picture every 1/OUT_FPS s, repeating the last camera frame when needed."""
        loop = asyncio.get_running_loop()
        period = 1 / OUT_FPS
        last_jpeg, last_seq, last_meta = None, None, None
        due = loop.time()
        while not self.closed:
            due += period
            await asyncio.sleep(max(0, due - loop.time()))
            if loop.time() - due > 1:  # event loop stalled: resync instead of bursting
                due = loop.time()
            if self.latest is not None:
                last_jpeg, last_seq, last_meta = self.latest, self.latest_seq, self.latest_meta
                self.latest, self.latest_seq = None, None
                kind = 'frame'
            elif last_jpeg is not None and last_seq is not None and time.monotonic() - self.latest_at < STALE_S:
                kind = 'repeat'
            elif self.no_signal:
                self.stale_ticks += 1
                last_jpeg, last_seq, last_meta, kind = self.no_signal, None, None, 'nosignal'
            else:
                self.stale_ticks += 1
                continue
            proc = self.writable()
            if proc is None:
                continue
            if self.writing:
                self.late += 1
                continue
            if kind == 'repeat':
                self.repeats += 1
            self.start_write(proc, last_jpeg, kind, last_seq, last_meta)

    async def feed(self):
        """VFR: each unique camera frame once, as soon as the previous write is done; NO SIGNAL at 1 fps when stale."""
        last_out = 0.0
        while not self.closed:
            self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=0.2)
            except asyncio.TimeoutError:
                pass
            proc = self.writable()
            if proc is None or self.writing:
                continue  # write() sets wake when it finishes
            now = time.monotonic()
            if self.latest is not None:
                jpeg, seq, meta = self.latest, self.latest_seq, self.latest_meta
                self.latest, self.latest_seq = None, None
                self.start_write(proc, jpeg, 'frame', seq, meta)
                last_out = now
            elif self.no_signal and now - self.latest_at >= STALE_S and now - last_out >= 1.0:
                self.stale_ticks += 1
                self.start_write(proc, self.no_signal, 'nosignal', None, None)
                last_out = now

    async def write(self, proc, jpeg, seq):
        try:
            proc.stdin.write(jpeg)
            await asyncio.wait_for(proc.stdin.drain(), timeout=1.0)
            self.frames_out += 1
            if seq is not None:
                self.sent.append((time.time(), seq))
        except (asyncio.TimeoutError, BrokenPipeError, ConnectionResetError):
            self.dropped += 1
        finally:
            self.writing = False
            self.wake.set()

    def ledger_since(self, t):
        """Ledger entries handed to ffmpeg after wall time t (for the decision engine)."""
        return [e for e in self.ledger if e['t_out'] > t]

    def report(self):
        return {'state': self.state, 'mode': self.mode, 'epoch': self.epoch, 'n': self.n,
                'framecode': self.framecode, 'bad_jpeg': self.bad_jpeg, 'target': redact(self.url), 'in': self.frames_in, 'out': self.frames_out,
                'dropped': self.dropped, 'repeats': self.repeats, 'late': self.late,
                'stale': self.stale_ticks, 'restarts': self.restarts, 'error': self.last_error,
                'up_s': round(time.monotonic() - self.started_at) if self.started_at else None}

    async def close(self):
        self.closed = True
        proc = self.proc
        if proc and proc.returncode is None:
            try:
                proc.stdin.close()
                await asyncio.wait_for(proc.wait(), timeout=3)
            except (asyncio.TimeoutError, BrokenPipeError, ConnectionResetError):
                proc.kill()
        self.task.cancel()
        self.ticker.cancel()
        if self.ledger_file:
            self.ledger_file.close()
            self.ledger_file = None

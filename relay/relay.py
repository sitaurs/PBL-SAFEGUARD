#!/usr/bin/env python3
"""Local WebSocket relay for the ESP32-S3-CAM -> sbx YOLO path.

Runs on the STB (same Wi-Fi as the cameras). Each camera opens a plain
ws:// connection to this relay with a few-millisecond RTT, so the ESP's
small TCP send buffer no longer throttles throughput the way a ~210 ms
hop straight to the cloud sandbox did. The relay then carries the frames
to the sandbox over one healthy wss:// TCP connection from a full Linux
stack, where the long RTT no longer matters.

It is a transparent pass-through: the camera's `Authorization: Bearer`
handshake header and the `arduino` subprotocol are forwarded upstream,
and every binary/text message is piped in both directions unchanged, so
the sandbox sees exactly what it would from a direct camera.

GET /stats reports what passes through, per camera connection (read by
stb-monitor/stb_status.py for the STB's OLED monitor): camera id (from its
hello), frames/s and KB/s upward, the camera's own stats (RSSI, send time),
the server's config (target fps, frame size) and its last APD result.

RELAY_MODE=roboflow (relay/publisher.py): the relay itself is the cameras'
server. It checks the camera token (RELAY_CAMERA_TOKEN), sends each camera a
fixed config, and pipes its JPEG frames into ffmpeg, which publishes H.264
over RTMPS to that camera's Roboflow Cloud Streaming source. In the default
RELAY_MODE=edge (relay/inference.py): like roboflow mode the relay is the
node's server (protocol 2), and each camera's frames go over one wss link per
camera to the sbx inference server, which returns one result per frame with
the camera seq (GET /api/results for the decision engine). Cameras listed in
EDGE_ROBOFLOW_CAMS also publish to Roboflow (backup / comparison).

In the default RELAY_MODE=sbx it forwards to the sandbox as before, and also publishes a
camera to Roboflow when a stream key is configured for it.

Protocol 2 (firmware 2.x, roboflow mode, see relay/nodes.py): the relay is the
node's Edge Gateway. It answers hello with `welcome` and every `hb` with
`hb_ack` (the node reconnects after 15 s of silence), drops a node that sent
nothing for NODE_SILENT_S, keeps per-node settings (desired/reported) and
logs ack/reported/event messages. Publishers are kept per camera id and
outlive the connection (NO SIGNAL picture while the camera is away).

Local-only control API (from 127.0.0.1, for tests and the future rule engine):
  GET  /api/nodes
  POST /api/nodes/<id or MAC>/desired  {"alarm": {"dur_s": 5}, "oled": {"font": 1}, ...}
  POST /api/nodes/<id or MAC>/alarm    {"action": "start|stop|mute", "incident": "...", "reason": "..."}
  POST /api/nodes/<id or MAC>/cmd      {"action": "restart"}
  GET  /api/ledger?cam=cam-3&since=<unix time>   pictures handed to ffmpeg (see publisher.py)
"""
import asyncio
import json
import logging
import os
import sys
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
from pathlib import Path

from aiohttp import ClientError, ClientTimeout, ClientSession, WSMsgType, web

import nodes
import image_enhance
from alarm_mode import AlarmMode
from frame_archive import FrameArchive
from inference import SBX_URL, InferenceLink
from publisher import OUT_FPS, Publisher, target_url

UPSTREAM = os.environ.get(
    'RELAY_UPSTREAM',
    'wss://8080-001m85hpvt0qh1e576vscqc41r1.sbx.sandboxes-cloud.docker.com/ws/camera',
)
LISTEN_PORT = int(os.environ.get('RELAY_PORT', '8081'))
MODE = os.environ.get('RELAY_MODE', 'sbx')  # sbx | roboflow | edge
LOCAL = MODE in ('roboflow', 'edge')  # the relay serves the node protocol itself
EDGE_ROBOFLOW = {c.strip() for c in os.environ.get('EDGE_ROBOFLOW_CAMS', '').split(',') if c.strip()}
CAMERA_TOKEN = os.environ.get('RELAY_CAMERA_TOKEN', '')
CAMERA_FRAMESIZE = os.environ.get('CAMERA_FRAMESIZE', 'VGA')
CAMERA_QUALITY = int(os.environ.get('CAMERA_QUALITY', '12'))
FRAME_HEADER_SIZE = 16  # FRM1 header in front of each JPEG (firmware/src/main.cpp)
MAX_MSG = 1 << 20
RATE_WINDOW_S = 5.0
NODE_SILENT_S = float(os.environ.get('NODE_SILENT_S', '20'))
GATEWAY_NAME = os.environ.get('GATEWAY_NAME', 'stb-gateway')
PROTO = 2

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s',
    handlers=[logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger('relay')
STARTED = time.monotonic()


def short_error(error):
    """A few words for the OLED; the full repr goes to the journal."""
    name = type(error).__name__
    text = str(error)
    if 'DNS' in name or 'Name or service not known' in text or 'Temporary failure in name' in text:
        return 'DNS sbx gagal'
    status = getattr(error, 'status', None)
    if status == 401 or status == 403:
        return 'token ditolak'
    if status:
        return f'sbx HTTP {status}'
    if 'SSL' in name or 'SSL' in text or 'certificate' in text:
        return 'TLS sbx gagal'
    if 'Timeout' in name or 'timed out' in text:
        return 'sbx timeout'
    if 'Connect' in name or 'Connection refused' in text or 'unreachable' in text:
        return 'sbx tdk terjangkau'
    return name[:24]


class Link:
    """One camera connection through the relay."""

    def __init__(self, peer, mac=None, app=None):
        self.peer = peer
        self.mac = mac
        self.app = app  # roboflow mode: shared publishers / node store
        self.ws = None
        self.proto = 1
        self.hello = {}
        self.hb = {}
        self.hb_count = 0
        self.last_rx = time.monotonic()
        self.dup = False  # same id as another connected node: frames ignored
        self.acks = deque(maxlen=20)
        self.last_mute = None  # last mute event from the node's button
        self.id = None
        self.since = time.monotonic()
        self.state = 'dialing'  # dialing -> up
        self.dial_ms = None
        self.frames = 0
        self.bytes = 0
        self.recent = deque()  # (time, bytes) of frames in the last RATE_WINDOW_S
        self.esp = {}  # last camera stats message
        self.config = {}  # last server config message
        self.det, self.det_at = None, None  # last server APD result
        self.publisher = None  # Roboflow H.264 publisher for this camera
        self.infer = None  # sbx inference link for this camera (edge mode)
        self.archive = FrameArchive()
        self.preview_seq = None
        self.preview = None  # one latest JPEG; no per-viewer queue or camera connection
        self.preview_at = 0.0
        self.preview_time = 0.0
        self.preview_epoch = time.monotonic_ns()
        self.preview_original = None
        self.preview_profile = 'raw'
        self.enhance_pending = None
        self.enhance_task = None
        self.enhance_frames = self.enhance_dropped = self.enhance_errors = 0
        self.enhance_ms = 0.0

    def frame(self, data):
        """Binary frame from the camera: count it and feed the inference link / publisher."""
        self.on_frame(len(data))
        received = (time.monotonic(), time.time())
        eligible = (LOCAL and image_enhance.AVAILABLE and self.app is not None
                    and self.app.get('enhance_executor') is not None
                    and os.environ.get('OV2640_ENHANCE', '1') != '0'
                    and str(self.hello.get('sensor') or '').upper() == 'OV2640')
        if eligible:
            if self.enhance_pending is not None:
                self.enhance_dropped += 1
                dropped, _, dropped_at = self.enhance_pending
                if self.infer is not None and dropped[:4] == b'FRM1':
                    self.infer.record({'type': 'skip', 'seq': int.from_bytes(dropped[4:8], 'little'),
                                       'why': 'stb enhance'}, dropped_at)
            self.enhance_pending = (data, *received)
            if self.enhance_task is None:
                self.enhance_task = asyncio.get_running_loop().create_task(self.enhance_loop())
            return
        self.deliver_frame(data, *received)

    async def enhance_loop(self):
        try:
            while self.enhance_pending is not None:
                data, received_mono, received_wall = self.enhance_pending
                self.enhance_pending = None
                original = data[FRAME_HEADER_SIZE:] if data[:4] == b'FRM1' else data
                profile, output = 'raw', data
                started = time.monotonic()
                try:
                    jpeg = await asyncio.get_running_loop().run_in_executor(
                        self.app['enhance_executor'], image_enhance.enhance_jpeg, original)
                    output = data[:FRAME_HEADER_SIZE] + jpeg if data[:4] == b'FRM1' else jpeg
                    profile = image_enhance.PROFILE
                    self.enhance_frames += 1
                except Exception as error:
                    self.enhance_errors += 1
                    if self.enhance_errors == 1 or self.enhance_errors % 100 == 0:
                        log.warning('%s: image enhancement failed, raw frame used: %s', self.id, type(error).__name__)
                self.enhance_ms = round((time.monotonic() - started) * 1000, 2)
                if self.ws is None or self.ws.closed or self.dup:
                    return
                self.deliver_frame(output, received_mono, received_wall, original, profile)
        finally:
            self.enhance_task = None

    async def stop_enhancement(self):
        self.enhance_pending = None
        if self.enhance_task is not None:
            self.enhance_task.cancel()
            await asyncio.gather(self.enhance_task, return_exceptions=True)

    def deliver_frame(self, data, received_mono, received_wall, original=None, profile='raw'):
        jpeg = data[FRAME_HEADER_SIZE:] if data[:4] == b'FRM1' else data
        if len(jpeg) >= 4 and jpeg.startswith(b'\xff\xd8') and b'\xff\xd9' in jpeg[-32:]:
            self.preview = jpeg
            if data[:4] == b'FRM1' and len(data) > FRAME_HEADER_SIZE:
                self.preview_seq = int.from_bytes(data[4:8], 'little')
                self.archive.add(self.preview_seq, received_wall, jpeg)
            self.preview_original = original if original is not None else jpeg
            self.preview_profile = profile
            self.preview_at, self.preview_time = received_mono, received_wall
        if self.infer is not None:
            self.infer.push(data, t_in=received_wall)
        if self.publisher and len(data) > FRAME_HEADER_SIZE and data[:4] == b'FRM1':
            seq = int.from_bytes(data[4:8], 'little')
            cap_ms = int.from_bytes(data[8:12], 'little')  # node millis() at capture
            self.publisher.push(data[FRAME_HEADER_SIZE:], seq, cap_ms, received_wall)

    async def forward(self, message):
        """Server config / det from the sbx link, passed on to the node."""
        if self.ws is not None and not self.ws.closed:
            if message.get('type') == 'config':
                self.config = message
            elif message.get('type') == 'det':
                self.det, self.det_at = message, time.monotonic()
            await self.ws.send_str(json.dumps(message, separators=(',', ':')))

    def start_publisher(self):
        if not self.id or self.dup:
            return
        if MODE == 'edge':
            links = self.app['infer']
            if self.id not in links:
                links[self.id] = InferenceLink(self.id, self.app['session'])
            self.infer = links[self.id]
            self.infer.node = self
            self.infer.set_hello(self.hello)
            if self.id not in EDGE_ROBOFLOW:
                return
        if self.publisher:
            return
        if self.app is not None:  # roboflow/edge mode: one long-lived publisher per camera id
            pubs = self.app['publishers']
            if self.id not in pubs:
                url = target_url(self.id)
                if url:
                    pubs[self.id] = Publisher(self.id, url)
            self.publisher = pubs.get(self.id)
            return
        url = target_url(self.id)
        if url:
            self.publisher = Publisher(self.id, url)

    def on_frame(self, size):
        now = time.monotonic()
        self.frames += 1
        self.bytes += size
        self.recent.append((now, size))
        while self.recent and now - self.recent[0][0] > RATE_WINDOW_S:
            self.recent.popleft()

    def from_camera(self, text):
        message = parse(text)
        kind = message.get('type')
        if kind == 'hello':
            self.hello = message
            self.id = str(message.get('id') or '')[:16] or None
            self.start_publisher()
        elif kind == 'stats':
            self.esp = message

    def from_server(self, text):
        message = parse(text)
        kind = message.get('type')
        if kind == 'config':
            self.config = message
        elif kind == 'det':
            self.det, self.det_at = message, time.monotonic()

    def report(self, now):
        while self.recent and now - self.recent[0][0] > RATE_WINDOW_S:
            self.recent.popleft()
        span = min(RATE_WINDOW_S, max(0.5, now - self.since))
        det = self.det or {}
        return {
            'id': self.id or '?', 'ip': self.peer, 'state': self.state,
            'up_s': round(now - self.since), 'dial_ms': self.dial_ms,
            'fps': round(len(self.recent) / span, 1),
            'kbps': round(sum(size for _, size in self.recent) / span / 1024),
            'frame_received_at': self.preview_time or None,
            'frames': self.frames, 'mb': round(self.bytes / 1048576, 1),
            'mac': self.mac, 'proto': self.proto, 'fw': self.hello.get('fw'), 'sensor': self.hello.get('sensor'),
            'dup_id': self.dup, 'hb': self.hb_count,
            'heap': self.hb.get('heap'), 'cam_ok': self.hb.get('cam_ok'),
            'tcp_send_buffer': self.esp.get('tcp_send_buffer', self.hello.get('tcp_send_buffer')),
            'alarm': self.hb.get('alarm'), 'safe_mode': self.hello.get('safe_mode'),
            'reset_reason': self.hello.get('reset_reason'),
            'rx_age_s': round(now - self.last_rx, 1),
            'rssi': self.esp.get('rssi', self.hb.get('rssi')), 'send_ms': self.esp.get('send_ms'),
            'esp_fps': self.esp.get('fps'), 'esp_target': self.esp.get('target_fps'), 'esp_kb': self.esp.get('kb'),
            'cam_errors': self.esp.get('cam_errors'), 'send_errors': self.esp.get('send_errors'),
            'node_connects': self.esp.get('connects'), 'ssid': self.hb.get('ssid'), 'ch': self.hb.get('ch'),
            'node_ip': self.hb.get('ip'), 'muted': self.hb.get('muted'), 'node_up_s': self.hb.get('up'),
            'mute_incident': (self.last_mute or {}).get('incident'),
            'bytes': self.bytes,
            'skipped': self.esp.get('skipped'),
            'target_fps': self.config.get('fps'), 'framesize': self.config.get('framesize'),
            'quality': self.config.get('quality'),
            'persons': det.get('persons'), 'violations': det.get('violations'),
            'det_fps': det.get('det_fps'), 'reason': det.get('reason'),
            'det_age_s': round(now - self.det_at) if self.det_at else None,
            'publish': self.publisher.report() if self.publisher else None,
            'image_processing': {'profile': self.preview_profile, 'frames': self.enhance_frames,
                                 'dropped': self.enhance_dropped, 'errors': self.enhance_errors,
                                 'last_ms': self.enhance_ms},
            'infer': self.infer.report() if self.infer else None,
        }


def parse(text):
    if not text.startswith('{') or len(text) > 8192:
        return {}
    try:
        message = json.loads(text)
    except ValueError:
        return {}
    return message if isinstance(message, dict) else {}


class Stats:
    def __init__(self):
        self.links = set()
        self.connects = self.upstream_fail = 0
        self.last_error = None  # (text, monotonic, camera)
        self.last_close = None  # (camera, monotonic, seconds it was up)

    def report(self):
        now = time.monotonic()
        cams = sorted((link.report(now) for link in self.links), key=lambda c: (c['id'], c['ip']))
        error = None
        if self.last_error:
            text, at, cam = self.last_error
            error = {'text': text, 'ago_s': round(now - at), 'camera': cam}
        close = None
        if self.last_close:
            cam, at, up_s = self.last_close
            close = {'camera': cam, 'ago_s': round(now - at), 'up_s': round(up_s)}
        return {
            'uptime_s': round(now - STARTED), 'mode': MODE,
            'upstream': {'roboflow': 'roboflow', 'edge': urlsplit(SBX_URL).hostname}.get(MODE, urlsplit(UPSTREAM).hostname),
            'active': sum(1 for c in cams if c['state'] == 'up'), 'connects': self.connects,
            'upstream_fail': self.upstream_fail, 'last_error': error, 'last_close': close,
            'kbps': sum(c['kbps'] for c in cams), 'cameras': cams,
        }


async def pump(src, send_bytes, send_str, on_binary=None, on_text=None, on_data=None):
    """Forward every message from one socket to the other until it closes."""
    async for msg in src:
        if msg.type == WSMsgType.BINARY:
            await send_bytes(msg.data)
            if on_binary:
                on_binary(len(msg.data))
            if on_data:
                on_data(msg.data)
        elif msg.type == WSMsgType.TEXT:
            await send_str(msg.data)
            if on_text:
                on_text(msg.data)
        elif msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED, WSMsgType.ERROR):
            break


async def send_json(link, message):
    if link.ws is None or link.ws.closed:
        return False
    await link.ws.send_str(json.dumps(message, separators=(',', ':')))
    return True


async def node_text(app, link, text):
    """One JSON message from a node in roboflow mode."""
    stats = app['stats']
    message = parse(text)
    kind = message.get('type')
    link.from_camera(text)
    if kind == 'hello':
        link.hello = message
        link.proto = int(message.get('proto') or 1)
        link.mac = link.mac or (str(message.get('mac') or '').upper() or None)
        others = [o for o in stats.links if o is not link and o.id == link.id]
        same_mac = [o for o in others if link.mac and o.mac == link.mac]
        for old in same_mac:  # the node reconnected before the old socket timed out
            log.info('node %s: closing stale connection from %s', link.id, old.peer)
            if old.ws is not None:
                await old.ws.close()
        if len(others) > len(same_mac):
            if link.infer is not None and link.infer.node is link:
                link.infer.node = None
            link.dup, link.publisher, link.infer = True, None, None
            log.warning('node %s (%s): id already in use by another node; frames ignored', link.id, link.mac)
            stats.last_error = ('ID kamera dobel', time.monotonic(), link.id)
        log.info('node %s hello: proto %s fw %s mac %s reset %s bad_boots %s safe %s ota_pending %s sensor %s',
                 link.id, link.proto, message.get('fw'), link.mac, message.get('reset_reason'),
                 message.get('bad_boots'), message.get('safe_mode'), message.get('ota_pending'),
                 message.get('sensor'))
        if link.infer is not None:
            link.infer.set_hello(message)
            link.infer.node = link
        if link.proto >= 2:
            await send_json(link, {'type': 'welcome', 'proto': PROTO, 'gw': GATEWAY_NAME,
                                   'time': round(time.time()), 'hb_s': 5})
            if app.get('alarm_mode') and app['alarm_mode'].silent:
                await send_json(link, {'type': 'alarm', 'id': 'silent-' + str(time.time_ns()),
                                       'action': 'stop', 'incident': '', 'reason': 'mode silent SGSM'})
            if link.mac:
                push = app['nodes'].on_hello(link.mac, message)
                if push:
                    log.info('node %s: pushing pending desired ver %s', link.id, push['ver'])
                    await send_json(link, push)
        if link.publisher is None and link.id and not link.dup and target_url(link.id) is None:
            stats.last_error = ('stream key tdk ada', time.monotonic(), link.id)
    elif kind == 'hb':
        link.hb = message
        link.hb_count += 1
        await send_json(link, {'type': 'hb_ack', 'seq': message.get('seq')})
    elif kind == 'ack':
        link.acks.append(message)
        log.info('node %s ack %s ok=%s %s%s', link.id, message.get('id'), message.get('ok'),
                 message.get('err') or '', f" result={message['result']}" if message.get('result') else '')
    elif kind == 'reported':
        log.info('node %s reported ver %s (%s): %s', link.id, message.get('ver'), message.get('source'),
                 json.dumps(message.get('cfg'), separators=(',', ':')))
        if link.mac:
            app['nodes'].on_reported(link.mac, message)
    elif kind == 'event':
        log.info('node %s event %s', link.id, json.dumps(message, separators=(',', ':')))
        if message.get('event') == 'mute':  # button on the node: which incident (engine matches it)
            link.last_mute = {'incident': message.get('incident') or '', 'cmd_id': message.get('cmd_id'),
                              't': round(time.time(), 1)}


async def camera_local(request, down, link):
    """RELAY_MODE=roboflow: serve the camera here, no sandbox upstream."""
    stats = request.app['stats']
    link.ws = down
    link.state, link.dial_ms = 'up', 0
    link.config = {'type': 'config', 'fps': float(OUT_FPS), 'framesize': CAMERA_FRAMESIZE,
                   'quality': CAMERA_QUALITY}
    try:
        await down.send_str(json.dumps(link.config))
        while True:
            try:
                msg = await down.receive(timeout=NODE_SILENT_S)
            except asyncio.TimeoutError:
                log.warning('node %s (%s): silent %.0f s; closing', link.id, link.peer, NODE_SILENT_S)
                stats.last_error = ('node diam', time.monotonic(), link.id or link.peer)
                break
            link.last_rx = time.monotonic()
            if msg.type == WSMsgType.BINARY:
                if not link.dup:
                    link.frame(msg.data)
            elif msg.type == WSMsgType.TEXT:
                await node_text(request.app, link, msg.data)
            elif msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSING, WSMsgType.CLOSED, WSMsgType.ERROR):
                break
    except Exception as error:
        log.warning('camera %s error: %r', link.peer, error)
        stats.last_error = (short_error(error), time.monotonic(), link.id or link.peer)
    return down


async def camera_ws(request):
    stats = request.app['stats']
    if LOCAL:
        ok, mac, how = nodes.check_auth(request.headers)
    else:
        ok, mac, how = (not CAMERA_TOKEN or request.headers.get('Authorization') == f'Bearer {CAMERA_TOKEN}'), \
            request.headers.get('X-Node-Mac'), 'legacy'
    if not ok:
        log.warning('camera %s (%s) rejected: %s', request.remote, mac, how)
        stats.last_error = ('token kamera salah' if how != 'blocked' else 'node diblokir',
                            time.monotonic(), request.remote)
        raise web.HTTPUnauthorized()
    peer = request.remote
    down = web.WebSocketResponse(protocols=('arduino',), heartbeat=60,
                                 max_msg_size=MAX_MSG, compress=False)
    await down.prepare(request)
    headers = {}
    auth = request.headers.get('Authorization')
    if auth:
        headers['Authorization'] = auth
    session = request.app['session']
    link = Link(peer, mac, request.app if LOCAL else None)
    stats.links.add(link)
    stats.connects += 1
    if LOCAL:
        log.info('camera %s connected (%s mode, mac %s, auth %s)', peer, MODE, mac, how)
        try:
            return await camera_local(request, down, link)
        finally:
            if not down.closed:
                await down.close()
            await finish(stats, link)
    log.info('camera %s connected; dialing sandbox', peer)
    try:
        dial_started = time.monotonic()
        async with session.ws_connect(UPSTREAM, protocols=('arduino',), headers=headers,
                                       heartbeat=30, max_msg_size=MAX_MSG,
                                       compress=False) as up:
            link.state, link.dial_ms = 'up', round((time.monotonic() - dial_started) * 1000)
            up_task = asyncio.create_task(pump(up, down.send_bytes, down.send_str,
                                               on_text=link.from_server))
            down_task = asyncio.create_task(pump(down, up.send_bytes, up.send_str,
                                                 on_binary=None, on_text=link.from_camera,
                                                 on_data=link.frame))
            done, pending = await asyncio.wait({up_task, down_task},
                                               return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            for task in done:
                exc = task.exception()
                if exc:
                    log.warning('camera %s pump error: %r', peer, exc)
                    stats.last_error = (short_error(exc), time.monotonic(), link.id or peer)
    except Exception as error:
        log.warning('camera %s upstream failed: %r', peer, error)
        stats.upstream_fail += 1
        stats.last_error = (short_error(error), time.monotonic(), link.id or peer)
    finally:
        if not down.closed:
            await down.close()
        await finish(stats, link)
    return down


async def finish(stats, link):
    await link.stop_enhancement()
    stats.links.discard(link)
    if link.state == 'up':
        stats.last_close = (link.id or link.peer, time.monotonic(), time.monotonic() - link.since)
    if link.publisher and link.app is None:  # roboflow/edge mode keeps the publisher alive
        await link.publisher.close()
    if link.infer is not None and link.infer.node is link:
        link.infer.node = None  # the link stays up for the next connection of this camera
    log.info('camera %s (%s) disconnected after %d frames', link.peer, link.id, link.frames)


async def health(request):
    up = {'roboflow': 'roboflow', 'edge': urlsplit(SBX_URL).hostname}.get(MODE, urlsplit(UPSTREAM).hostname)
    return web.json_response({'ok': True, 'mode': MODE, 'upstream': up})


async def stats_view(request):
    report = request.app['stats'].report()
    if LOCAL:
        report['publishers'] = {cam: pub.report() for cam, pub in request.app['publishers'].items()}
        report['infer'] = {cam: link.report() for cam, link in request.app['infer'].items()}
    return web.json_response(report)


def local_only(request):
    if request.remote not in ('127.0.0.1', '::1'):
        raise web.HTTPForbidden(text='local only')


async def api_preview(request):
    """Latest received JPEG. Exposed to LAN viewers only through SGSM authentication."""
    local_only(request)
    camera = request.match_info['camera']
    link = next((l for l in request.app['stats'].links if l.id == camera and not l.dup
                 and l.ws is not None and not l.ws.closed), None)
    if link is None:
        raise web.HTTPNotFound(text='kamera tidak tersambung')
    if link.preview is None:
        raise web.HTTPServiceUnavailable(text='menunggu frame kamera')
    raw = request.query.get('raw') == '1'
    profile = 'raw' if raw else link.preview_profile
    etag = f'"{link.preview_epoch}-{link.preview_at:.9f}-{profile}"'
    headers = {'Cache-Control': 'no-store', 'ETag': etag,
               'X-Frame-Received-At': str(link.preview_time),
               'X-Frame-Age': f'{max(0, time.monotonic()-link.preview_at):.3f}',
               'X-Frame-Processing': profile,
               'X-Frame-Sensor': str(link.hello.get('sensor') or ''),
               'X-Source-Frame-Seq': str(link.preview_seq) if link.preview_seq is not None else ''}
    if request.headers.get('If-None-Match') == etag:
        return web.Response(status=304, headers=headers)
    return web.Response(body=(link.preview_original or link.preview) if raw else link.preview, content_type='image/jpeg', headers=headers)


async def api_evidence_frame(request):
    local_only(request)
    try:
        seq, at = int(request.query['seq']), float(request.query['at'])
        if not 0 <= seq <= 4294967295 or not 0 < at <= time.time() + 300:
            raise ValueError()
    except (KeyError, ValueError, OverflowError):
        raise web.HTTPBadRequest(text='invalid frame reference')
    if os.environ.get('EVIDENCE_SOURCE') == 'sbx':
        from urllib.parse import urlsplit, urlunsplit
        import struct
        u = urlsplit(os.environ.get('SBX_URL', ''))
        base = urlunsplit(('https' if u.scheme == 'wss' else 'http', u.netloc, '', '', ''))
        token = os.environ.get('SBX_ADMIN_TOKEN', '')
        if not u.netloc or not token:
            raise web.HTTPServiceUnavailable(text='SBX evidence source not configured')
        try:
            async with request.app['session'].get(base + '/api/admin/frame/' + request.match_info['camera'],
                    params={'seq': str(seq), 'at': str(at)}, headers={'Authorization': 'Bearer ' + token},
                    timeout=ClientTimeout(total=4), allow_redirects=False) as response:
                if response.status != 200:
                    raise web.HTTPNotFound(text='SBX evidence frame unavailable')
                # read(n) may return only the first TCP chunk. Consume the
                # complete bounded response before extracting its JPEG.
                parts, total = [], 0
                async for chunk in response.content.iter_chunked(65536):
                    total += len(chunk)
                    if total > 2 * 1024 * 1024:
                        raise ValueError('oversize evidence packet')
                    parts.append(chunk)
                packet = b''.join(parts)
            if len(packet) > 2 * 1024 * 1024 or len(packet) < 4:
                raise ValueError()
            size = struct.unpack_from('<I', packet)[0]
            meta = json.loads(packet[4:4+size])
            if meta['seq'] != seq or meta['camera'] != request.match_info['camera'] or abs(meta['source_received_at']-at) > .05:
                raise ValueError()
            jpeg = packet[4+size:]
            if not jpeg.startswith(b'\xff\xd8'):
                raise ValueError()
            return web.Response(body=jpeg, content_type='image/jpeg', headers={
                'Cache-Control':'no-store', 'X-Frame-Received-At':str(meta['source_received_at']),
                'X-Source-Frame-Seq':str(seq), 'X-Match-Quality':'exact_frame', 'X-Frame-Source':'sbx'})
        except (ClientError, asyncio.TimeoutError, KeyError, ValueError, struct.error):
            raise web.HTTPServiceUnavailable(text='SBX evidence unavailable')
    link = next((l for l in request.app['stats'].links if l.id == request.match_info['camera'] and not l.dup), None)
    frame, quality = link.archive.select(seq, at, time.time()) if link else (None, None)
    if frame is None:
        raise web.HTTPNotFound(text='evidence frame unavailable')
    seq, captured, jpeg = frame
    return web.Response(body=jpeg, content_type='image/jpeg', headers={
        'Cache-Control': 'no-store', 'X-Frame-Received-At': str(captured),
        'X-Source-Frame-Seq': str(seq), 'X-Match-Quality': quality})


def link_for(app, mac):
    return next((l for l in app['stats'].links if l.mac == mac and l.ws is not None and not l.ws.closed), None)


async def api_nodes(request):
    local_only(request)
    app = request.app
    out = {}
    for mac, node in app['nodes'].nodes.items():
        link = link_for(app, mac)
        out[mac] = {**node, 'online': link is not None, 'proto': link.proto if link else None,
                    'acks': list(link.acks) if link else []}
    return web.json_response(out)


async def api_node_post(request):
    local_only(request)
    app = request.app
    store = app['nodes']
    mac = store.find(request.match_info['node'])
    if not mac:
        raise web.HTTPNotFound(text='unknown node')
    try:
        body = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text='json body expected')
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text='json object expected')
    what = request.match_info['what']
    link = link_for(app, mac)
    msg_id = f'{what[0]}{int(time.time() * 1000) % 100000000}'
    if what == 'desired':
        patch, error = nodes.validate_cfg(body)
        if error:
            raise web.HTTPBadRequest(text=error)
        message = store.set_desired(mac, patch)
    elif what == 'alarm':
        action = body.get('action')
        if action not in ('start', 'stop', 'mute'):
            raise web.HTTPBadRequest(text='action: start|stop|mute')
        message = {'type': 'alarm', 'id': msg_id, 'action': action,
                   'incident': str(body.get('incident') or '')[:32],
                   'reason': str(body.get('reason') or 'pelanggaran APD')[:40]}
        if body.get('cycle') is not None:  # firmware 2.1: a cycle that already rang is ignored
            try:
                cycle = int(body['cycle'])
            except (TypeError, ValueError):
                raise web.HTTPBadRequest(text='cycle: number')
            if not 1 <= cycle <= 50:
                raise web.HTTPBadRequest(text='cycle 1..50')
            message['cycle'] = cycle
    elif what == 'cmd':
        action = body.get('action')
        if action == 'stream_test':
            from urllib.parse import urlsplit
            u = urlsplit(str(body.get('url') or ''))
            seconds = body.get('seconds', 180)
            token = body.get('token')
            if (u.scheme != 'wss' or not u.hostname or u.username or u.password or u.query or u.fragment
                    or u.path != '/ws/camera' or type(seconds) is not int or not 30 <= seconds <= 600
                    or not isinstance(token, str) or not 16 <= len(token) <= 256):
                raise web.HTTPBadRequest(text='invalid timed stream test')
            message = {'type': 'cmd', 'id': msg_id, 'action': action, 'url': body['url'],
                       'token': token, 'seconds': seconds}
        elif action == 'restart':
            message = {'type': 'cmd', 'id': msg_id, 'action': action}
        else:
            raise web.HTTPBadRequest(text='action: restart|stream_test')
    else:
        raise web.HTTPNotFound()
    async with app['alarm_mode_lock']:
        message, suppressed = app['alarm_mode'].filter(message)
        sent = bool(link) and link.proto >= 2 and await send_json(link, message)
    if sent and what == 'cmd' and body.get('action') == 'stream_test':
        # The persistent upstream otherwise reconnects under the same camera ID
        # and replaces the direct node session. Recreate it when the node returns.
        inference = app['infer'].pop(link.id, None)
        if inference is not None:
            await inference.close()
            if link.infer is inference:
                link.infer = None
    safe_message = {k: ('***' if k == 'token' else v) for k,v in message.items()}
    log.info('api %s -> %s: %s (sent=%s)', what, mac, json.dumps(safe_message, separators=(',', ':')), sent)
    note = None
    if not sent:
        note = 'node offline; pushed on reconnect' if what == 'desired' else 'node offline or proto 1'
    return web.json_response({'sent': sent, 'message': safe_message, 'note': note,
                              'silent': app['alarm_mode'].silent, 'suppressed': suppressed})


async def api_alarm_mode(request):
    local_only(request)
    mode = request.app['alarm_mode']
    if request.method == 'GET':
        return web.json_response(mode.status())
    try:
        body = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text='json object expected')
    if not isinstance(body, dict) or set(body) != {'silent'} or type(body['silent']) is not bool:
        raise web.HTTPBadRequest(text='silent: boolean required')
    async with request.app['alarm_mode_lock']:
        try:
            mode.save(body['silent'])
        except OSError:
            raise web.HTTPServiceUnavailable(text='alarm mode could not be saved') from None
        stopped, failed = [], []
        if mode.silent:
            for link in list(request.app['stats'].links):
                if link.dup or link.ws is None or link.ws.closed or link.proto < 2:
                    continue
                message = {'type': 'alarm', 'id': 'silent-' + str(time.time_ns()),
                           'action': 'stop', 'incident': '', 'reason': 'mode silent SGSM'}
                try:
                    sent = await asyncio.wait_for(send_json(link, message), 2)
                    (stopped if sent else failed).append(link.id)
                except (OSError, RuntimeError, asyncio.TimeoutError):
                    failed.append(link.id)
        return web.json_response({**mode.status(), 'stop_sent': stopped, 'stop_failed': failed})


async def api_ledger(request):
    local_only(request)
    pub = request.app['publishers'].get(request.query.get('cam', ''))
    if pub is None:
        raise web.HTTPNotFound(text='no publisher for that camera')
    try:
        since = float(request.query.get('since', '0'))
    except ValueError:
        raise web.HTTPBadRequest(text='since: unix time')
    return web.json_response({'cam': pub.cam_id, 'mode': pub.mode, 'epoch': pub.epoch,
                              'entries': pub.ledger_since(since)})


async def api_results(request):
    """Edge mode: inference results / skips of one camera after unix time `since` (t_recv)."""
    local_only(request)
    link = request.app['infer'].get(request.query.get('cam', ''))
    if link is None:
        raise web.HTTPNotFound(text='no inference link for that camera')
    try:
        since = float(request.query.get('since', '0'))
    except ValueError:
        raise web.HTTPBadRequest(text='since: unix time')
    return web.json_response({'cam': link.cam_id, 'state': link.state, 'results': link.results_since(since)})


async def on_startup(app):
    app['session'] = ClientSession()


async def on_shutdown(app):
    for link in list(app['stats'].links):
        await link.stop_enhancement()
    for pub in list(app['publishers'].values()):
        await pub.close()
    for link in list(app['infer'].values()):
        await link.close()
    for link in list(app['stats'].links):
        if link.ws is not None and not link.ws.closed:
            await link.ws.close()


async def on_cleanup(app):
    await app['session'].close()
    if app.get('enhance_executor') is not None:
        app['enhance_executor'].shutdown(wait=True, cancel_futures=True)


def main():
    app = web.Application()
    app['stats'] = Stats()
    app['publishers'] = {}
    app['infer'] = {}
    app['enhance_executor'] = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ov2640')
    app['nodes'] = nodes.NodeStore()
    app['alarm_mode'] = AlarmMode(os.environ.get('RELAY_ALARM_MODE_FILE', str(Path(__file__).with_name('alarm-mode.json'))))
    app['alarm_mode_lock'] = asyncio.Lock()
    app.add_routes([web.get('/ws/camera', camera_ws), web.get('/health', health),
                    web.get('/stats', stats_view), web.get('/api/nodes', api_nodes),
                    web.get('/api/preview/{camera}', api_preview),
                    web.get('/api/evidence/{camera}', api_evidence_frame),
                    web.post('/api/nodes/{node}/{what}', api_node_post), web.get('/api/ledger', api_ledger),
                    web.get('/api/alarms/mode', api_alarm_mode), web.post('/api/alarms/mode', api_alarm_mode),
                    web.get('/api/results', api_results)])
    app.on_startup.append(on_startup)
    app.on_shutdown.append(on_shutdown)
    app.on_cleanup.append(on_cleanup)
    log.info('relay listening on :%d -> %s', LISTEN_PORT, UPSTREAM)
    web.run_app(app, host='0.0.0.0', port=LISTEN_PORT, print=None, access_log=None,
                shutdown_timeout=5)


if __name__ == '__main__':
    main()

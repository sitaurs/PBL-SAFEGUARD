"""Per-camera inference link from the Edge Gateway to the sbx server (RELAY_MODE=edge).

The node keeps talking protocol 2 to the gateway (relay.py). For each camera
id the gateway holds one long-lived wss connection to the sbx server
(server/app.py, /ws/camera) and speaks the camera protocol there as an Edge
Gateway: hello {"want_results": true}, then the node's FRM1 frames unchanged.
The server answers with one `result` (or `skip`) per frame, carrying the
camera seq, so every analysed camera frame is known exactly; `config`
(fps / frame size from the server's capacity control) and `det` (OLED
summary) are passed on to the node.

Only the newest frame waits for the socket: when the uplink is slower than
the camera, older frames are dropped here and recorded as skipped
(`why: uplink`). While the link is down nothing is analysed; the decision
engine sees no results and treats the camera as not monitored.

Settings: SBX_URL (wss://.../ws/camera), SBX_TOKEN (the server's camera
token). Results for the engine: InferenceLink.results_since(t).
"""
import asyncio
import json
import logging
import os
import time
from collections import OrderedDict, deque

from aiohttp import ClientSession, WSMsgType

log = logging.getLogger('relay.inference')

SBX_URL = os.environ.get('SBX_URL', '')
SBX_TOKEN = os.environ.get('SBX_TOKEN', '')
KEEP = 3000  # results / frame times kept per camera (~3 min at 15 fps)
FRAME_HEADER_SIZE = 16


class InferenceLink:
    def __init__(self, cam_id, session: ClientSession, url=SBX_URL, token=SBX_TOKEN):
        self.cam_id, self.session, self.url, self.token = cam_id, session, url, token
        self.node = None  # relay Link of the connected node (to forward config / det)
        self.hello = {}
        self.ws = None
        self.state = 'connecting'
        self.slot = None  # (bytes, seq, t_in) newest frame waiting for the socket
        self.wake = asyncio.Event()
        self.t_in = OrderedDict()  # seq -> arrival time at the STB
        self.results = deque(maxlen=KEEP)  # dicts: type result/skip + t_in, t_recv
        self.sent = self.dropped = self.n_results = self.n_skips = self.connects = self.bytes_sent = 0
        self.server_ms = deque(maxlen=300)
        self.e2e_ms = deque(maxlen=300)
        self.last_error = None
        self.up_since = None
        self.closed = False
        self.task = asyncio.get_running_loop().create_task(self.supervise())

    # ---------- from the node ----------
    def push(self, data, t_in=None):
        """FRM1 header + JPEG from the node; the newest one replaces a frame still waiting."""
        if len(data) <= FRAME_HEADER_SIZE or data[:4] != b'FRM1':
            return
        seq = int.from_bytes(data[4:8], 'little')
        now = t_in if t_in is not None else time.time()
        if self.slot is not None:
            self.dropped += 1
            self.record({'type': 'skip', 'seq': self.slot[1], 'why': 'uplink'}, self.slot[2])
        if self.ws is None or self.ws.closed:
            self.record({'type': 'skip', 'seq': seq, 'why': 'link down'}, now)
            return
        self.slot = (data, seq, now)
        self.t_in[seq] = now
        while len(self.t_in) > KEEP:
            self.t_in.popitem(last=False)
        self.wake.set()

    def set_hello(self, hello):
        self.hello = {k: hello.get(k) for k in ('fw', 'sensor', 'board', 'framesize', 'quality', 'mac')}

    # ---------- results for the engine ----------
    def record(self, message, t_in):
        message['t_in'] = round(t_in, 3) if t_in else None
        message['t_recv'] = round(time.time(), 3)
        self.results.append(message)

    def results_since(self, t):
        return [r for r in self.results if r['t_recv'] > t]

    # ---------- link ----------
    async def supervise(self):
        backoff = 1
        while not self.closed:
            started = time.monotonic()
            try:
                await self.run_once()
            except Exception as error:  # DNS, TLS, 401, reset, ...
                self.last_error = f'{type(error).__name__}: {str(error)[:120]}'
                log.warning('%s: inference link failed: %s', self.cam_id, self.last_error)
            self.ws, self.state, self.up_since = None, 'down', None
            if self.closed:
                break
            backoff = 1 if time.monotonic() - started > 30 else min(backoff * 2, 30)
            await asyncio.sleep(backoff)

    async def run_once(self):
        if not self.url:
            self.state = 'not configured'
            await asyncio.sleep(30)
            return
        self.state = 'connecting'
        async with self.session.ws_connect(self.url, headers={'Authorization': f'Bearer {self.token}'},
                                           protocols=('arduino',), heartbeat=20, max_msg_size=1 << 20,
                                           compress=False, timeout=15) as ws:
            self.ws, self.state, self.up_since = ws, 'up', time.monotonic()
            self.connects += 1
            await ws.send_str(json.dumps({'type': 'hello', 'id': self.cam_id, 'want_results': True,
                                          'via': 'stb-gateway', **self.hello}))
            log.info('%s: inference link up', self.cam_id)
            sender = asyncio.get_running_loop().create_task(self.send_loop(ws))
            try:
                async for msg in ws:
                    if msg.type == WSMsgType.TEXT:
                        await self.on_text(msg.data)
                    elif msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.ERROR):
                        break
            finally:
                sender.cancel()
            if ws.close_code and ws.close_code != 1000:
                self.last_error = f'closed {ws.close_code}'

    async def send_loop(self, ws):
        while not ws.closed:
            await self.wake.wait()
            self.wake.clear()
            if self.slot is None:
                continue
            data, seq, t_in = self.slot
            self.slot = None
            await ws.send_json({"type": "frame_context", "seq": seq, "received_at": t_in})
            await ws.send_bytes(data)
            self.sent += 1
            self.bytes_sent += len(data)

    async def on_text(self, text):
        try:
            message = json.loads(text)
        except ValueError:
            return
        kind = message.get('type')
        if kind in ('result', 'skip'):
            t_in = self.t_in.get(message.get('seq'))
            self.record(message, t_in)
            if kind == 'result':
                self.n_results += 1
                if message.get('server_ms') is not None:
                    self.server_ms.append(message['server_ms'])
                if t_in:
                    self.e2e_ms.append((time.time() - t_in) * 1000)
            else:
                self.n_skips += 1
        elif kind in ('config', 'det', 'status') and self.node is not None:
            await self.node.forward(message)

    def report(self):
        def p(values, q):
            v = sorted(values)
            return round(v[min(len(v) - 1, int(q * len(v)))]) if v else None
        return {'state': self.state, 'sent': self.sent, 'bytes_sent': self.bytes_sent,
                'results': self.n_results, 'skips': self.n_skips,
                'dropped_uplink': self.dropped, 'connects': self.connects, 'error': self.last_error,
                'up_s': round(time.monotonic() - self.up_since) if self.up_since else None,
                'server_ms_p50': p(self.server_ms, .5), 'e2e_ms_p50': p(self.e2e_ms, .5),
                'e2e_ms_p95': p(self.e2e_ms, .95)}

    async def close(self):
        self.closed = True
        self.task.cancel()
        if self.ws is not None and not self.ws.closed:
            await self.ws.close()

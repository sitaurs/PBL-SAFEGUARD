#!/usr/bin/env python3
"""Self-test of RELAY_MODE=edge (relay.py + inference.py) against a fake sbx server.

  python3 relay/edge_selftest.py        (needs aiohttp + Pillow; no camera, no cloud)

Fake sbx: accepts /ws/camera with a token, answers hello with config fps 7,
then one result per frame (every 5th frame a skip), and a det every second.
Checks: per-node auth + welcome, config/det passed on to the node,
/api/results carries every seq once with t_in, uplink drops recorded,
link down -> frames recorded as skipped, reconnect after the server returns.
"""
import asyncio
import hashlib
import hmac
import json
import os
import struct
import subprocess
import sys
import tempfile
import time
from io import BytesIO
from pathlib import Path
from PIL import Image

from aiohttp import ClientSession, WSMsgType, web

HERE = Path(__file__).resolve().parent
RELAY_PORT, SBX_PORT = 18083, 18093
SECRET, MAC, SBX_TOKEN = 'edge-secret', 'AA:BB:CC:00:22:33', 'sbx-token'
FAILS = []


def check(name, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + name + (f'  [{str(detail)[:160]}]' if detail else ''), flush=True)
    if not ok:
        FAILS.append(name)


class FakeSbx:
    def __init__(self):
        self.frames, self.hellos, self.runner, self.sockets = [], [], None, set()
        self.first_frame = self.last_frame = None

    async def ws(self, request):
        if request.headers.get('Authorization') != f'Bearer {SBX_TOKEN}':
            raise web.HTTPUnauthorized()
        ws = web.WebSocketResponse(protocols=('arduino',))
        await ws.prepare(request)
        self.sockets.add(ws)
        last_det = 0
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                hello = json.loads(msg.data)
                self.hellos.append(hello)
                await ws.send_str(json.dumps({'type': 'config', 'fps': 7.0, 'framesize': 'VGA', 'quality': 12}))
            elif msg.type == WSMsgType.BINARY:
                if self.first_frame is None: self.first_frame = msg.data
                self.last_frame = msg.data
                seq = struct.unpack_from('<I', msg.data, 4)[0]
                self.frames.append(seq)
                if seq % 5 == 4:
                    await ws.send_str(json.dumps({'type': 'skip', 'seq': seq, 'why': 'busy'}))
                else:
                    await ws.send_str(json.dumps({'type': 'result', 'seq': seq, 'profile': 'v3', 'w': 640,
                                                  'h': 480, 'objects': [['person', 0.9, 1, 2, 3, 4]],
                                                  'server_ms': 30}))
                if time.monotonic() - last_det > 1:
                    last_det = time.monotonic()
                    await ws.send_str(json.dumps({'type': 'det', 'persons': 1, 'violations': 0}))
        return ws

    async def start(self):
        app = web.Application()
        app.add_routes([web.get('/ws/camera', self.ws)])
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        await web.TCPSite(self.runner, '127.0.0.1', SBX_PORT).start()

    async def stop(self):
        for ws in list(self.sockets):
            await ws.close()
        await self.runner.cleanup()


_jpeg = BytesIO()
Image.new('RGB', (640,480), (40,40,40)).save(_jpeg,format='JPEG',quality=90)


def frame(seq):
    return struct.pack('<4sIIHH', b'FRM1', seq, seq * 66, 640, 480) + _jpeg.getvalue()


async def main():
    tmp = Path(tempfile.mkdtemp(prefix='edgetest-'))
    sbx = FakeSbx()
    await sbx.start()
    env = {**os.environ, 'RELAY_MODE': 'edge', 'RELAY_PORT': str(RELAY_PORT), 'NODE_SECRET': SECRET,
           'RELAY_STATE': str(tmp / 'nodes.json'), 'SBX_URL': f'ws://127.0.0.1:{SBX_PORT}/ws/camera',
           'SBX_TOKEN': SBX_TOKEN, 'NODE_SILENT_S': '30'}
    for key in [k for k in env if k.startswith(('RTMPS_', 'PUBLISH_', 'EDGE_ROBOFLOW'))]:
        del env[key]
    relay = subprocess.Popen([sys.executable, str(HERE / 'relay.py')], env=env,
                             stdout=open(tmp / 'relay.log', 'w'), stderr=subprocess.STDOUT)
    token = hmac.new(SECRET.encode(), MAC.encode(), hashlib.sha256).hexdigest()
    base = f'http://127.0.0.1:{RELAY_PORT}'
    try:
        async with ClientSession() as http:
            for _ in range(50):
                try:
                    async with http.get(base + '/health') as r:
                        if r.status == 200:
                            break
                except OSError:
                    await asyncio.sleep(0.2)
            ws = await http.ws_connect(base.replace('http', 'ws') + '/ws/camera', protocols=('arduino',),
                                       headers={'Authorization': f'Bearer {token}', 'X-Node-Mac': MAC})
            got = []

            async def reader():
                async for msg in ws:
                    if msg.type == WSMsgType.TEXT:
                        got.append(json.loads(msg.data))
            task = asyncio.get_running_loop().create_task(reader())

            async def heartbeat():
                n = 0
                while not ws.closed:
                    n += 1
                    await ws.send_str(json.dumps({'type': 'hb', 'seq': n}))
                    await asyncio.sleep(5)
            hb = asyncio.get_running_loop().create_task(heartbeat())
            await ws.send_str(json.dumps({'type': 'hello', 'proto': 2, 'id': 'cam-7', 'mac': MAC, 'fw': '2.0.3',
                                          'sensor': 'OV2640', 'cfg_ver': 0, 'cfg': {}}))
            await asyncio.sleep(1.0)
            check('welcome from gateway', any(m.get('type') == 'welcome' for m in got))
            check('sbx got gateway hello', bool(sbx.hellos) and sbx.hellos[0].get('want_results')
                  and sbx.hellos[0].get('id') == 'cam-7' and sbx.hellos[0].get('fw') == '2.0.3', sbx.hellos)
            for seq in range(40):
                await ws.send_bytes(frame(seq))
                await asyncio.sleep(1 / 15)
            await asyncio.sleep(1.5)
            with Image.open(BytesIO(sbx.first_frame[16:])) as image:
                check('OV2640 enhanced pixels reach inference WebSocket', image.getpixel((320,240))[0] > 65)
            check('enhancement preserves inference FRM1 metadata', sbx.first_frame[:16] == frame(0)[:16])
            async with http.get(base + '/api/preview/cam-7') as response:
                check('preview uses identical enhanced JPEG as inference', await response.read() == sbx.last_frame[16:]
                      and response.headers.get('X-Frame-Processing') == 'ov2640-shadow-v1')
            async with http.get(base + '/api/preview/cam-7?raw=1') as response:
                check('raw comparison retains original JPEG', await response.read() == _jpeg.getvalue())
            check('sbx config passed to node', any(m.get('type') == 'config' and m.get('fps') == 7.0 for m in got))
            check('sbx det passed to node', any(m.get('type') == 'det' for m in got))
            async with http.get(base + '/api/results', params={'cam': 'cam-7', 'since': '0'}) as r:
                res = (await r.json())['results']
            seqs = [m['seq'] for m in res]
            results = [m for m in res if m['type'] == 'result']
            check('each frame reported once', sorted(seqs) == sorted(set(seqs)) and set(seqs) == set(range(40)),
                  f'{len(seqs)} reports, {len(set(seqs))} unique')
            check('results carry t_in and objects', all(m.get('t_in') and m.get('objects') for m in results),
                  results[:1])
            check('server skips recorded', sum(m['type'] == 'skip' and m.get('why') == 'busy' for m in res) == 8)

            # burst faster than the link: older frames dropped locally, still reported once
            for seq in range(40, 140):
                await ws.send_bytes(frame(seq))
            await asyncio.sleep(1.5)
            async with http.get(base + '/api/results', params={'cam': 'cam-7', 'since': '0'}) as r:
                res = (await r.json())['results']
            seqs = [m['seq'] for m in res]
            check('burst: every seq reported exactly once', len(seqs) == len(set(seqs)) and set(range(140)) == set(seqs),
                  f'{len(seqs)} reports / {len(set(seqs))} unique, uplink drops '
                  f'{sum(m.get("why") == "uplink" for m in res)}')

            await sbx.stop()
            await asyncio.sleep(1.0)
            t_down = time.time()
            for seq in range(140, 150):
                await ws.send_bytes(frame(seq))
                await asyncio.sleep(0.1)
            async with http.get(base + '/api/results', params={'cam': 'cam-7', 'since': str(t_down)}) as r:
                down = await r.json()
            check('link down: frames recorded as not analysed', down['state'] != 'up'
                  and sum(m.get('why') == 'link down' for m in down['results']) >= 9, down['state'])

            sbx2 = FakeSbx()
            await sbx2.start()
            t0 = time.monotonic()
            state = None
            while time.monotonic() - t0 < 40:
                async with http.get(base + '/stats') as r:
                    state = (await r.json())['infer']['cam-7']['state']
                if state == 'up':
                    break
                await asyncio.sleep(0.5)
            check('reconnects after sbx returns', state == 'up', f'{time.monotonic() - t0:.1f} s')
            for seq in range(150, 160):
                await ws.send_bytes(frame(seq))
                await asyncio.sleep(0.1)
            await asyncio.sleep(1)
            check('results resume', len(sbx2.frames) >= 9, sbx2.frames)
            hb.cancel()
            await ws.close()
            task.cancel()
            await sbx2.stop()
    finally:
        relay.terminate()
        try:
            relay.wait(15)
        except subprocess.TimeoutExpired:
            relay.kill()
    log = (tmp / 'relay.log').read_text()
    check('no secrets in log', SECRET not in log and SBX_TOKEN not in log and token not in log)
    print(f'log: {tmp}/relay.log')
    print('RESULT', 'FAIL ' + ', '.join(FAILS) if FAILS else 'ALL PASS', flush=True)
    sys.exit(1 if FAILS else 0)


if __name__ == '__main__':
    asyncio.run(main())

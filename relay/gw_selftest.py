#!/usr/bin/env python3
"""Self-test of the protocol-2 Edge Gateway (relay.py, roboflow mode), no camera needed.

Starts relay.py on a spare port with a test NODE_SECRET and file outputs
instead of RTMPS, then plays a firmware-2 node: auth, welcome, hb_ack,
desired push + ack/reported, local change adoption, alarm command,
reconnect with pending desired, NO SIGNAL after disconnect, bad token.

  python3 relay/gw_selftest.py      (run where aiohttp + ffmpeg exist, e.g. the STB)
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
from pathlib import Path

from aiohttp import ClientSession, WSMsgType, WSServerHandshakeError

HERE = Path(__file__).resolve().parent
PORT = 18081
SECRET = 'selftest-secret'
MAC = 'AA:BB:CC:00:11:22'
BASE = f'http://127.0.0.1:{PORT}'
FAILS = []


def check(name, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + name + (f'  [{detail}]' if detail else ''), flush=True)
    if not ok:
        FAILS.append(name)


def tiny_jpeg():
    return subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'lavfi', '-i',
                           'testsrc=s=640x480', '-frames:v', '1', '-c:v', 'mjpeg', '-f', 'image2pipe',
                           'pipe:1'], capture_output=True, check=True).stdout


async def recv_type(ws, kind, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        msg = await ws.receive(timeout=end - time.monotonic())
        if msg.type != WSMsgType.TEXT:
            if msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.ERROR):
                return None
            continue
        data = json.loads(msg.data)
        if data.get('type') == kind:
            return data
    return None


def hello(ver, cfg):
    return {'type': 'hello', 'proto': 2, 'id': 'cam-9', 'mac': MAC, 'fw': '2.0.0', 'sensor': 'OV2640',
            'cfg_ver': ver, 'reset_reason': 'poweron', 'bad_boots': 0, 'safe_mode': False,
            'ota_pending': False, 'cfg': cfg}


CFG = {'alarm': {'enabled': True, 'dur_s': 12, 'on_ms': 500, 'off_ms': 500},
       'oled': {'rot': 0, 'font': 0}, 'cam': {'rot': 0}}


async def main():
    tmp = Path(tempfile.mkdtemp(prefix='gwtest-'))
    env = {**os.environ, 'RELAY_MODE': 'roboflow', 'RELAY_PORT': str(PORT), 'NODE_SECRET': SECRET,
           'RELAY_CAMERA_TOKEN': 'legacy-test', 'RELAY_STATE': str(tmp / 'nodes.json'),
           'PUBLISH_URL_OVERRIDE': str(tmp / '{id}.mkv'), 'PUBLISH_STALE_S': '2', 'NODE_SILENT_S': '6'}
    for key in [k for k in env if k.startswith('RTMPS_')]:
        del env[key]
    relay = subprocess.Popen([sys.executable, str(HERE / 'relay.py')], env=env,
                             stdout=open(tmp / 'relay.log', 'w'), stderr=subprocess.STDOUT)
    token = hmac.new(SECRET.encode(), MAC.encode(), hashlib.sha256).hexdigest()
    headers = {'Authorization': f'Bearer {token}', 'X-Node-Mac': MAC}
    url = f'ws://127.0.0.1:{PORT}/ws/camera'
    jpeg = tiny_jpeg()
    try:
        async with ClientSession() as http:
            for _ in range(50):
                try:
                    async with http.get(BASE + '/health') as r:
                        if r.status == 200:
                            break
                except OSError:
                    await asyncio.sleep(0.2)

            for name, hdr in (('bad token rejected', {'Authorization': 'Bearer nope', 'X-Node-Mac': MAC}),
                              ('token of other MAC rejected', {**headers, 'X-Node-Mac': 'AA:BB:CC:00:11:23'})):
                try:
                    ws = await http.ws_connect(url, headers=hdr, protocols=('arduino',))
                    await ws.close()
                    check(name, False, 'accepted')
                except WSServerHandshakeError as error:
                    check(name, error.status == 401, f'HTTP {error.status}')

            ws = await http.ws_connect(url, headers=headers, protocols=('arduino',))
            cfg = await recv_type(ws, 'config')
            check('config sent', cfg is not None and cfg.get('fps') == 15.0, cfg)
            await ws.send_str(json.dumps(hello(3, CFG)))
            welcome = await recv_type(ws, 'welcome')
            check('welcome on hello', welcome is not None and welcome.get('proto') == 2, welcome)
            probe_token = 'selftest-stream-target-private'
            probe = {'action': 'stream_test', 'url': 'wss://example.invalid/ws/camera',
                     'token': probe_token, 'seconds': 180}
            async with http.post(BASE + '/api/nodes/cam-9/cmd', json=probe) as r:
                answer = await r.json()
                check('stream test accepted and response token redacted', r.status == 200
                      and answer.get('sent') and probe_token not in json.dumps(answer))
            command = await recv_type(ws, 'cmd')
            check('stream test credential delivered only to node', command is not None
                  and command.get('token') == probe_token and command.get('seconds') == 180)
            for bad in ({**probe, 'seconds': 601}, {**probe, 'url': 'ws://example.invalid/ws/camera'}):
                async with http.post(BASE + '/api/nodes/cam-9/cmd', json=bad) as r:
                    check('invalid stream test rejected', r.status == 400)
            check('stream test credential absent from relay log', probe_token not in (tmp / 'relay.log').read_text())
            await ws.send_str(json.dumps({'type': 'hb', 'seq': 7, 'up': 10, 'heap': 100000, 'cam_ok': True}))
            ack = await recv_type(ws, 'hb_ack')
            check('hb_ack echoes seq', ack is not None and ack.get('seq') == 7, ack)
            for seq in range(20):
                await ws.send_bytes(struct.pack('<4sIIHH', b'FRM1', seq, 0, 640, 480) + jpeg)
                await asyncio.sleep(1 / 15)

            async with http.get(BASE + '/api/nodes') as r:
                nodes = await r.json()
            node = nodes.get(MAC, {})
            check('node stored, ver adopted', node.get('ver') == 3 and node.get('online'), node)

            async with http.post(BASE + '/api/nodes/cam-9/desired', json={'alarm': {'dur_s': 999}}) as r:
                check('desired out of range -> 400', r.status == 400, r.status)
            async with http.post(BASE + '/api/nodes/cam-9/desired', json={'alarm': {'on_ms': 5}}) as r:
                check('relay on below 10 ms -> 400', r.status == 400, r.status)
            async with http.post(BASE + '/api/nodes/cam-9/desired', json={'alarm': {'off_ms': 9}}) as r:
                check('relay off 1..9 ms -> 400', r.status == 400, r.status)
            async with http.post(BASE + '/api/nodes/cam-9/desired',
                                 json={'alarm': {'dur_s': 5}, 'oled': {'font': 1}}) as r:
                res = await r.json()
            desired = await recv_type(ws, 'desired')
            check('desired pushed', desired is not None and desired['ver'] == 4
                  and desired['cfg']['alarm']['dur_s'] == 5 and desired['cfg']['oled']['font'] == 1,
                  desired)
            new_cfg = {**CFG, 'alarm': {**CFG['alarm'], 'dur_s': 5}, 'oled': {'rot': 0, 'font': 1}}
            await ws.send_str(json.dumps({'type': 'ack', 'id': desired['id'], 'ok': True}))
            await ws.send_str(json.dumps({'type': 'reported', 'ver': 4, 'source': 'gateway', 'id': 'cam-9',
                                          'cfg': new_cfg}))
            await asyncio.sleep(0.3)
            async with http.get(BASE + '/api/nodes') as r:
                node = (await r.json())[MAC]
            check('reported clears pending', not node['pending'] and node['reported_ver'] == 4, node)

            local_cfg = {**new_cfg, 'cam': {'rot': 1}}
            await ws.send_str(json.dumps({'type': 'reported', 'ver': 5, 'source': 'local', 'id': 'cam-9',
                                          'cfg': local_cfg}))
            await asyncio.sleep(0.3)
            async with http.get(BASE + '/api/nodes') as r:
                node = (await r.json())[MAC]
            check('local change adopted', node['ver'] == 5 and node['desired']['cam']['rot'] == 1, node)

            async with http.post(BASE + '/api/nodes/cam-9/alarm',
                                 json={'action': 'start', 'incident': 'inc-1', 'reason': 'tanpa helm'}) as r:
                res = await r.json()
            alarm = await recv_type(ws, 'alarm')
            check('alarm command sent', res.get('sent') and alarm and alarm['action'] == 'start'
                  and alarm['incident'] == 'inc-1', alarm)

            # firmware 2.1: sensor settings, applied report, alarm cycle, mute event with incident
            async with http.post(BASE + '/api/nodes/cam-9/desired', json={'sensor': {'banding': '99'}}) as r:
                check('sensor setting out of range -> 400', r.status == 400, await r.text())
            async with http.post(BASE + '/api/nodes/cam-9/desired',
                                 json={'sensor': {'banding': '50', 'ae_level': -2, 'gainceiling': '16x'}}) as r:
                pass
            desired = await recv_type(ws, 'desired')
            check('sensor settings pushed', desired and desired['cfg']['sensor'] == {'banding': '50', 'ae_level': -2,
                                                                                     'gainceiling': '16x'}, desired)
            await ws.send_str(json.dumps({'type': 'reported', 'ver': desired['ver'], 'source': 'gateway', 'id': 'cam-9',
                                          'cfg': {**local_cfg, 'sensor': desired['cfg']['sensor']},
                                          'applied': {'sensor': 'OV2640', 'banding': '50', 'ae_level': -2}}))
            await asyncio.sleep(0.3)
            async with http.get(BASE + '/api/nodes') as r:
                node = (await r.json())[MAC]
            check('applied sensor values stored', (node.get('applied') or {}).get('banding') == '50', node.get('applied'))
            async with http.post(BASE + '/api/nodes/cam-9/alarm',
                                 json={'action': 'start', 'incident': 'inc-1', 'cycle': 2}) as r:
                pass
            alarm = await recv_type(ws, 'alarm')
            check('alarm cycle passed to the node', alarm and alarm.get('cycle') == 2, alarm)
            async with http.post(BASE + '/api/nodes/cam-9/alarm', json={'action': 'start', 'cycle': 0}) as r:
                check('alarm cycle out of range -> 400', r.status == 400, r.status)
            await ws.send_str(json.dumps({'type': 'event', 'event': 'mute', 'incident': 'inc-1', 'cmd_id': 'a1'}))
            await asyncio.sleep(0.3)
            async with http.get(BASE + '/stats') as r:
                cam = next(c for c in (await r.json())['cameras'] if c.get('id') == 'cam-9')
            check('mute event incident in stats', cam.get('mute_incident') == 'inc-1', cam.get('mute_incident'))
            local_cfg = {**local_cfg, 'sensor': desired['cfg']['sensor']}

            async with http.get(BASE + '/stats') as r:
                stats = await r.json()
            pub = stats.get('publishers', {}).get('cam-9', {})
            check('publisher running with frames', pub.get('state') == 'running' and pub.get('in', 0) >= 15, pub)
            await ws.close()

            # offline desired -> pushed on reconnect
            async with http.post(BASE + '/api/nodes/' + MAC + '/desired', json={'alarm': {'off_ms': 0}}) as r:
                res = await r.json()
            check('offline desired queued', r.status == 200 and not res['sent'], res)
            await asyncio.sleep(3.5)
            async with http.get(BASE + '/stats') as r:
                pub = (await r.json())['publishers'].get('cam-9', {})
            # CFR keeps 15 pictures/s (repeats, then NO SIGNAL); VFR sends NO SIGNAL at 1/s
            min_out = 30 if pub.get('mode') == 'cfr' else pub.get('in', 0) + 1
            check('publisher alive after disconnect (NO SIGNAL)', pub.get('state') == 'running'
                  and pub.get('stale', 0) > 0 and pub.get('out', 0) >= min_out, pub)
            if pub.get('mode') == 'vfr':
                check('vfr sends no repeats', pub.get('repeats') == 0, pub)

            ws = await http.ws_connect(url, headers=headers, protocols=('arduino',))
            await recv_type(ws, 'config')
            await ws.send_str(json.dumps(hello(5, local_cfg)))
            await recv_type(ws, 'welcome')
            desired = await recv_type(ws, 'desired')
            check('pending desired pushed on reconnect', desired is not None and desired['ver'] == 7
                  and desired['cfg']['alarm']['off_ms'] == 0, desired)

            # silent node gets dropped (NODE_SILENT_S=6)
            t0 = time.monotonic()
            msg = await ws.receive(timeout=12)
            while msg.type == WSMsgType.TEXT:
                msg = await ws.receive(timeout=12)
            check('silent node closed', msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSED)
                  and 5 < time.monotonic() - t0 < 9, f'{msg.type} after {time.monotonic() - t0:.1f}s')

            legacy = await http.ws_connect(url, headers={'Authorization': 'Bearer legacy-test'},
                                           protocols=('arduino',))
            check('legacy token accepted', not legacy.closed)
            await legacy.close()
    finally:
        t0 = time.monotonic()
        relay.terminate()
        try:
            relay.wait(30)
        except subprocess.TimeoutExpired:
            relay.kill()
        check('relay stops on SIGTERM < 10 s', time.monotonic() - t0 < 10, f'{time.monotonic() - t0:.1f} s')
    log = (tmp / 'relay.log').read_text()
    check('no secret in log', SECRET not in log and token not in log)
    print(f'log: {tmp}/relay.log', flush=True)
    print('RESULT', 'FAIL ' + ', '.join(FAILS) if FAILS else 'ALL PASS', flush=True)
    sys.exit(1 if FAILS else 0)


if __name__ == '__main__':
    asyncio.run(main())

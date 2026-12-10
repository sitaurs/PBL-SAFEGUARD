#!/usr/bin/env python3
"""Change a camera's settings from the command line (same as the web form) and
optionally watch its live numbers.

  python tools/set_camera.py cam-1 --mode auto --fps 10 --framesize QVGA --quality 12 --watch 40
  python tools/set_camera.py --watch 20            # only print status
"""
import argparse
import asyncio
import json
import time
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parents[1]


def line(cam):
    e, w = cam['esp'], cam['window']
    return (f"{cam['id']:6} {'on ' if cam['online'] else 'off'} target {cam['fps']:>4} {cam['mode']:6} "
            f"{cam['framesize']:4} q{cam['quality']:<2} | esp {e.get('fps', '-')} fps send {e.get('send_ms', '-')} ms "
            f"{e.get('kb', '-')} KB rssi {e.get('rssi', '-')} ch {e.get('channel', '-')} ap {e.get('bssid', '-')} "
            f"tls {e.get('connect_ms', '-')} ms err {e.get('send_errors', '-')} conn {e.get('connects', '-')} "
            f"age {e.get('age_s', '-')} s "
            f"| rx {w['rx_fps']} det {w['done_fps']} lat {w['latency_ms_p50']} ms | {cam['reason']}")


async def main(args):
    base = (ROOT / 'deploy' / 'public_url.txt').read_text().strip().rstrip('/')
    secrets = dict(l.split('=', 1) for l in (ROOT / 'deploy' / 'secrets.env').read_text().splitlines() if '=' in l)
    async with aiohttp.ClientSession() as session:
        async with session.post(base + '/login', data={'password': secrets['VIEW_PASSWORD']}, allow_redirects=False) as r:
            if 'session' not in r.cookies:
                raise SystemExit('login failed')
        if args.camera:
            async with session.ws_connect(base.replace('https', 'wss', 1) + '/ws/view') as ws:
                status = json.loads((await ws.receive()).data)
                cam = next((c for c in status['cameras'] if c['id'] == args.camera), None)
                if cam is None:
                    raise SystemExit(f'unknown camera {args.camera}')
                command = {'type': 'config', 'camera': args.camera, 'mode': args.mode or cam['mode'],
                           'fps': args.fps if args.fps is not None else (cam['manual_fps'] if (args.mode or cam['mode']) == 'manual' else cam['auto_max']),
                           'framesize': args.framesize or cam['framesize'], 'quality': args.quality or cam['quality']}
                await ws.send_str(json.dumps(command))
                print('sent', command, flush=True)
                await asyncio.sleep(1)
        end = time.monotonic() + args.watch
        while time.monotonic() < end:
            async with session.get(base + '/api/status') as r:
                status = await r.json()
            stamp = time.strftime('%H:%M:%S')
            for cam in status['cameras']:
                if cam['online'] or args.all:
                    print(stamp, line(cam), flush=True)
            await asyncio.sleep(args.every)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('camera', nargs='?')
    p.add_argument('--mode', choices=('auto', 'manual'))
    p.add_argument('--fps', type=float)
    p.add_argument('--framesize', choices=('QVGA', 'VGA', 'SVGA'))
    p.add_argument('--quality', type=int)
    p.add_argument('--watch', type=float, default=0)
    p.add_argument('--every', type=float, default=4)
    p.add_argument('--all', action='store_true', help='also print offline cameras')
    asyncio.run(main(p.parse_args()))

#!/usr/bin/env python3
"""Capacity per model profile: N fake cameras against the running server.

  cd ~/workspace/yolo && set -a && . ./stream.env && set +a && \\
    .venv/bin/python bench/profile_bench.py --profiles v3 pbl --cams 3 --seconds 70

For each profile: set it as default (admin API), start N tools/fake_camera.py
(they follow the server's fps control, auto up to AUTO_MAX_FPS), sample
/api/status every 2 s and report the last 30 s: analysed fps per camera,
server latency p50/p95, drops, CPU busy and inference ms.
"""
import argparse
import asyncio
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

from aiohttp import ClientSession

ROOT = Path(__file__).resolve().parents[1]
BASE = 'http://127.0.0.1:8080'


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--profiles', nargs='+', default=['v3', 'pbl'])
    ap.add_argument('--cams', type=int, default=3)
    ap.add_argument('--seconds', type=float, default=70)
    a = ap.parse_args()
    admin = {'Authorization': f'Bearer {os.environ["SBX_ADMIN_TOKEN"]}'}
    out = {}
    async with ClientSession() as http:
        async with http.post(BASE + '/login', data={'password': os.environ['VIEW_PASSWORD']},
                             allow_redirects=False) as r:
            cookie = r.cookies.get('session').value
        for profile in a.profiles:
            async with http.post(BASE + '/api/admin/profile', json={'camera': '*', 'profile': profile},
                                 headers=admin) as r:
                assert r.status == 200, await r.text()
            procs = [subprocess.Popen([sys.executable, str(ROOT / 'tools' / 'fake_camera.py'), '--url',
                                       'ws://127.0.0.1:8080/ws/camera', '--token', os.environ['CAMERA_TOKEN'],
                                       '--id', f'bench-{i}', '--fps', '15', '--duration', str(a.seconds)],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for i in range(a.cams)]
            samples, t0 = [], time.monotonic()
            while time.monotonic() - t0 < a.seconds - 2:
                await asyncio.sleep(2)
                async with http.get(BASE + '/api/status', cookies={'session': cookie}) as r:
                    st = await r.json()
                if time.monotonic() - t0 > a.seconds - 32:
                    samples.append(st)
            for p in procs:
                p.wait(30)
            cams = {}
            for st in samples:
                for c in st['cameras']:
                    if c['id'].startswith('bench-') and c['online']:
                        w = c['window']
                        cams.setdefault(c['id'], []).append((w['done_fps'], w['latency_ms_p50'] or 0,
                                                             w['latency_ms_p95'] or 0, w['drop_pct'], c['fps']))
            mean = lambda v: round(statistics.fmean(v), 1) if v else None
            out[profile] = {
                'per_camera_done_fps': {k: mean([x[0] for x in v]) for k, v in sorted(cams.items())},
                'target_fps': {k: mean([x[4] for x in v]) for k, v in sorted(cams.items())},
                'latency_ms_p50': mean([x[1] for v in cams.values() for x in v]),
                'latency_ms_p95': mean([x[2] for v in cams.values() for x in v]),
                'drop_pct': mean([x[3] for v in cams.values() for x in v]),
                'cpu_busy_pct': mean([s['server']['cpu_busy_pct'] for s in samples if s['server']['cpu_busy_pct']]),
                'infer_ms_p50': mean([s['server']['infer_ms_p50'] for s in samples if s['server']['infer_ms_p50']]),
            }
            print(profile, json.dumps(out[profile]), flush=True)
            await asyncio.sleep(5)  # cameras disconnect before the next profile
        async with http.post(BASE + '/api/admin/profile', json={'camera': '*', 'profile': 'v3'}, headers=admin):
            pass


if __name__ == '__main__':
    asyncio.run(main())

#!/usr/bin/env python3
"""Pretend to be an ESP32-S3 camera, for testing the stream server.

Speaks the same WebSocket protocol as firmware/src/main.cpp: hello, then JPEG
frames at the frame rate the server sends in its config message, plus a stats
message every 2 s. Frames come from sample JPEG files.

  python tools/fake_camera.py --url wss://HOST/ws/camera --token TOKEN --id cam-a
  python tools/fake_camera.py ... --uplink-kbps 800   # simulate a slow camera link
"""
import argparse
import asyncio
import json
import struct
import time
from pathlib import Path

import aiohttp

HEADER = struct.Struct('<4sIIHH')


def jpeg_size(data):
    """Width/height from the JPEG SOF marker."""
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker, length = data[i + 1], int.from_bytes(data[i + 2:i + 4], 'big')
        if marker in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(data[i + 7:i + 9], 'big'), int.from_bytes(data[i + 5:i + 7], 'big')
        i += 2 + length
    return 0, 0


async def run(args):
    frames = [p.read_bytes() for p in sorted(Path(args.samples).glob('*.jpg'))]
    sizes = [jpeg_size(f) for f in frames]
    state = {'fps': args.fps, 'framesize': 'VGA', 'quality': 12}
    seq, start = 0, time.monotonic()
    while time.monotonic() - start < args.duration:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.ws_connect(args.url, protocols=('arduino',), heartbeat=15,
                                              headers={'Authorization': f'Bearer {args.token}'}) as ws:
                    await ws.send_str(json.dumps({'type': 'hello', 'id': args.id, 'mac': args.mac, 'fw': 'fake-1',
                                                  'board': 'fake_camera.py', 'sensor': 'sample-jpeg',
                                                  'framesize': 'VGA', 'quality': 12}))

                    async def reader():
                        async for msg in ws:
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                config = json.loads(msg.data)
                                if config.get('type') == 'config':
                                    if config['fps'] != state['fps']:
                                        print(f'{args.id}: server set fps {state["fps"]} -> {config["fps"]}', flush=True)
                                    state.update(fps=config['fps'], framesize=config['framesize'],
                                                 quality=config['quality'])

                    read_task = asyncio.create_task(reader())
                    sent, send_s, sent_bytes, skipped = 0, 0.0, 0, 0
                    window_start = due = time.monotonic()
                    while not ws.closed and time.monotonic() - start < args.duration:
                        now = time.monotonic()
                        if now < due:
                            await asyncio.sleep(due - now)
                        frame = frames[seq % len(frames)]
                        width, height = sizes[seq % len(frames)]
                        packet = HEADER.pack(b'FRM1', seq, int((time.monotonic() - start) * 1000) & 0xFFFFFFFF,
                                             width, height) + frame
                        t0 = time.monotonic()
                        if args.uplink_kbps:
                            await asyncio.sleep(len(packet) * 8 / (args.uplink_kbps * 1000))
                        await ws.send_bytes(packet)
                        send_s += time.monotonic() - t0
                        sent, sent_bytes, seq = sent + 1, sent_bytes + len(frame), seq + 1
                        interval = 1 / max(0.2, state['fps'])
                        due += interval
                        if time.monotonic() - due > interval:  # behind schedule: skip, like the firmware
                            missed = int((time.monotonic() - due) / interval)
                            skipped += missed
                            due += missed * interval
                        span = time.monotonic() - window_start
                        if span >= 2:
                            stats = {'type': 'stats', 'fps': round(sent / span, 2),
                                     'send_ms': round(1000 * send_s / max(1, sent)),
                                     'kb': round(sent_bytes / max(1, sent) / 1024, 1), 'rssi': None,
                                     'skipped': skipped, 'uptime_s': round(time.monotonic() - start)}
                            await ws.send_str(json.dumps(stats))
                            if args.verbose:
                                print(args.id, stats, flush=True)
                            sent, send_s, sent_bytes, window_start = 0, 0.0, 0, time.monotonic()
                    read_task.cancel()
        except (aiohttp.ClientError, ConnectionError, asyncio.TimeoutError) as error:
            print(f'{args.id}: connection error {error!r}; retrying in 2 s', flush=True)
            await asyncio.sleep(2)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--url', required=True)
    parser.add_argument('--token', required=True)
    parser.add_argument('--id', default='cam-test')
    parser.add_argument('--mac', default='00:00:00:00:00:00')
    parser.add_argument('--samples', default=str(Path(__file__).resolve().parents[1] / 'samples'))
    parser.add_argument('--fps', type=float, default=5, help='rate before the first server config')
    parser.add_argument('--uplink-kbps', type=float, default=0, help='simulate a slow link (0 = off)')
    parser.add_argument('--duration', type=float, default=60)
    parser.add_argument('--verbose', action='store_true')
    asyncio.run(run(parser.parse_args()))


if __name__ == '__main__':
    main()

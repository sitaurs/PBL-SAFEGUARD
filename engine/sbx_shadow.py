#!/usr/bin/env python3
"""Run the SGSM decision engine against SBX YOLO frames without external effects.

This is a migration shadow only: it logs decisions and always discards the buzzer
outbox. It never writes incidents to the backend and never sends WhatsApp.
"""
import asyncio
import json
import logging
import os
import struct
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from aiohttp import ClientSession, ClientTimeout, WSMsgType

import core

URL = os.environ.get('ENGINE_SHADOW_URL', 'http://127.0.0.1:8080').rstrip('/')
TOKEN = os.environ.get('ENGINE_SHADOW_TOKEN') or os.environ.get('SBX_ADMIN_TOKEN', '')
PIPELINE = Path(os.environ.get('ENGINE_SHADOW_PIPELINE', ''))
CAMERAS = tuple(x.strip() for x in os.environ.get('ENGINE_SHADOW_CAMERAS', 'cam-1,cam-2,cam-3').split(',') if x.strip())
MAX_PACKET = 2 * 1024 * 1024
log = logging.getLogger('engine-shadow')


def ws_url(camera):
    u = urlsplit(URL)
    if not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ('', '/'):
        raise ValueError('ENGINE_SHADOW_URL must be an origin')
    if u.scheme == 'https':
        scheme = 'wss'
    elif u.scheme == 'http' and u.hostname in ('127.0.0.1', 'localhost', '::1'):
        scheme = 'ws'
    else:
        raise ValueError('non-loopback ENGINE_SHADOW_URL must use HTTPS')
    return urlunsplit((scheme, u.netloc, '/api/admin/live/' + camera, '', ''))


class Shadow:
    def __init__(self):
        if not TOKEN:
            raise SystemExit('ENGINE_SHADOW_TOKEN or SBX_ADMIN_TOKEN is required')
        if not PIPELINE.is_file():
            raise SystemExit('ENGINE_SHADOW_PIPELINE must point to the current SGSM pipeline.json')
        self.doc, self.mtime = {}, None
        self.engines = {}
        self.reload(force=True)
        for camera in CAMERAS:
            self.engines[camera] = core.CameraEngine(camera, self.cfg_for(camera), self.event)
        self.started = time.time()

    def cfg_for(self, camera):
        return (self.doc.get('cameras') or {}).get(camera) or self.doc.get('global') or {}

    def reload(self, force=False):
        mtime = PIPELINE.stat().st_mtime
        if not force and mtime == self.mtime:
            return
        doc = json.loads(PIPELINE.read_text())
        if not isinstance(doc, dict) or not isinstance(doc.get('version'), (int, float, str)):
            raise ValueError('pipeline has no version')
        self.doc, self.mtime = doc, mtime
        for camera, engine in self.engines.items():
            engine.set_config(self.cfg_for(camera))
        log.info('shadow settings version=%s cameras=%s', doc.get('version'), ','.join(CAMERAS))

    def event(self, event):
        # JSON lines make STB-vs-SBX comparisons easy to archive without creating
        # backend incidents or triggering alarms/notifications.
        print(json.dumps({'shadow': True, **event}, separators=(',', ':'), sort_keys=True), flush=True)

    def feed(self, camera, packet):
        if len(packet) < 8 or len(packet) > MAX_PACKET:
            raise ValueError('invalid packet size')
        size = struct.unpack_from('<I', packet)[0]
        if not 0 < size <= 128 * 1024 or size + 8 > len(packet):
            raise ValueError('invalid metadata size')
        meta = json.loads(packet[4:4 + size])
        jpeg = packet[4 + size:]
        if (meta.get('type') != 'frame' or meta.get('camera') != camera or meta.get('source') != 'sbx'
                or type(meta.get('seq')) is not int or not jpeg.startswith(b'\xff\xd8') or b'\xff\xd9' not in jpeg[-32:]):
            raise ValueError('frame identity or JPEG mismatch')
        received = meta.get('received_at_ms')
        source_at = meta.get('source_received_at')
        if type(received) is not int or not isinstance(source_at, (int, float)):
            raise ValueError('frame timestamps missing')
        now = time.time()
        if not 0 <= now - received / 1000 <= 5:
            return int(meta['seq'])  # release stale frame; never let it alter engine state
        result = {
            'type': 'result', 'seq': meta['seq'], 't_in': float(source_at), 't_recv': received / 1000,
            'capture_ms': meta.get('capture_ms'), 'profile': meta.get('profile'),
            'w': meta.get('w'), 'h': meta.get('h'), 'objects': meta.get('objects') or [],
            'sharp': meta.get('sharp') or {}, 'server_ms': meta.get('latency_ms') or 0,
        }
        self.engines[camera].feed(result)
        self.engines[camera].outbox.clear()  # shadow mode can never send an alarm
        return int(meta['seq'])

    async def stream(self, http, camera):
        delay = 1
        while True:
            try:
                async with http.ws_connect(ws_url(camera), headers={'Authorization': 'Bearer ' + TOKEN},
                                           max_msg_size=MAX_PACKET, compress=0, heartbeat=20) as ws:
                    log.info('shadow stream connected camera=%s', camera)
                    delay = 1
                    async for message in ws:
                        if message.type == WSMsgType.BINARY:
                            try:
                                seq = self.feed(camera, message.data)
                                await ws.send_json({'type': 'frame_ack', 'camera': camera, 'seq': seq})
                            except (ValueError, TypeError, KeyError, struct.error):
                                log.exception('invalid shadow frame camera=%s', camera)
                                await ws.close(code=1002, message=b'invalid frame')
                                break
                        elif message.type in (WSMsgType.CLOSED, WSMsgType.ERROR):
                            break
            except (OSError, asyncio.TimeoutError, ValueError) as exc:
                log.warning('shadow stream unavailable camera=%s error=%s', camera, type(exc).__name__)
            await asyncio.sleep(delay)
            delay = min(30, delay * 2)

    async def tick(self):
        while True:
            try:
                self.reload()
            except (OSError, ValueError, json.JSONDecodeError):
                log.exception('shadow pipeline reload failed; keeping last settings')
            now = time.time()
            for engine in self.engines.values():
                engine.tick(now)
                engine.outbox.clear()
                engine.to_save.clear()
            states = {camera: engine.state(now) for camera, engine in self.engines.items()}
            log.info('shadow state %s', json.dumps(states, separators=(',', ':'), sort_keys=True))
            await asyncio.sleep(5)

    async def run(self):
        timeout = ClientTimeout(total=None, connect=5, sock_connect=5, sock_read=None)
        async with ClientSession(timeout=timeout) as http:
            tasks = [asyncio.create_task(self.stream(http, camera)) for camera in CAMERAS]
            tasks.append(asyncio.create_task(self.tick()))
            try:
                await asyncio.gather(*tasks)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)


async def main():
    shadow = Shadow()
    await shadow.run()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    asyncio.run(main())

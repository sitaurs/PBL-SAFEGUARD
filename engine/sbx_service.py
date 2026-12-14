#!/usr/bin/env python3
"""Cloud decision service using the existing SGSM engine and durable journal.

YOLO frames remain local to SBX. Only configuration/status and alarm commands
cross the outbound gateway tunnel. The local STB agent exposes state to SGSM.
"""
import asyncio
import base64
import json
import logging
import os
import struct
import sys
import time
import uuid
from collections import OrderedDict
from pathlib import Path

from aiohttp import ClientError, ClientSession, ClientTimeout, WSMsgType, web

import service
import evidence
import backend_journal as journal
from sbx_shadow import ws_url, MAX_PACKET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bridge'))
from bridge import Bridge

log = logging.getLogger('engine-sbx')
CAMERAS = ('cam-1', 'cam-2', 'cam-3')
YOLO = os.environ.get('ENGINE_SHADOW_URL', 'http://127.0.0.1:8080').rstrip('/')
TOKEN = os.environ.get('SBX_ADMIN_TOKEN', '')
GATEWAY = os.environ.get('ENGINE_GATEWAY_ID', '')


class Cloud(service.Service):
    def __init__(self):
        super().__init__()
        self.gateway = None
        self.gateway_at = 0
        self.active = False
        self.stats = {'cameras': []}
        self.nodes = {}
        self.pending = {}
        self.frames = {c: OrderedDict() for c in CAMERAS}
        self.flush_tasks = {}
        self.bridge_task = None
        self.commands = OrderedDict()
        self.store.db.execute('CREATE TABLE IF NOT EXISTS cloud_commands '
                              '(id TEXT PRIMARY KEY, camera TEXT, command TEXT, status TEXT, response TEXT)')
        self.store.db.commit()

    def command_id(self, cmd):
        return uuid.uuid5(uuid.NAMESPACE_URL, '%s/%s/%s/%s/%s' % (
            GATEWAY, cmd['cam'], cmd['incident'], cmd['action'], cmd.get('cycle', 0))).hex

    def camera(self, camera):
        existed = camera in self.cams
        ce = super().camera(camera)
        if not existed:
            rows = self.store.db.execute("SELECT command FROM cloud_commands WHERE camera=? AND status IN ('queued','sent','rejected')", (camera,))
            ce.outbox.extend(json.loads(r[0]) for r in rows)
        return ce

    def connected(self):
        return self.gateway is not None and not self.gateway.closed and time.time() - self.gateway_at < 10

    def state(self):
        d = super().state()
        d.update(engine_location='sbx', cloud_connected=self.connected(),
                 alarms=self.active and self.connected(),
                 gateway_id=GATEWAY, commands=list(self.commands.values())[-30:])
        return d

    def snapshot(self, data):
        doc = data.get('pipeline')
        if (not isinstance(doc, dict) or 'version' not in doc or not isinstance(doc.get('global'), dict)
                or not isinstance(data.get('stats'), dict) or abs(time.time() - data.get('at', 0)) > 10):
            raise ValueError('invalid gateway snapshot or clock mismatch')
        encoded = json.dumps(doc, sort_keys=True)
        if encoded != json.dumps(self.doc, sort_keys=True):
            temp = service.PIPELINE.with_suffix('.new')
            temp.write_text(encoded)
            temp.chmod(0o600)
            temp.replace(service.PIPELINE)
            self.reload(force=True)
        self.gateway_at = time.time()
        self.active = data.get('active') is True
        self.stats, self.nodes = data['stats'], data.get('nodes') or {}
        acknowledgements = {a.get('id'): a for n in self.nodes.values() for a in n.get('acks', [])}
        for ident, command in self.commands.items():
            ack = acknowledgements.get((command.get('node_message') or {}).get('id'))
            if ack is not None:
                command['node_ack'] = ack
                self.store.db.execute('UPDATE cloud_commands SET response=?,status=? WHERE id=?',
                                      (json.dumps(command), 'applied' if ack.get('ok') else 'rejected', ident))
        self.store.db.commit()
        for c in self.stats.get('cameras') or []:
            ce = self.cams.get(c.get('id'))
            if ce and ce.incident and not ce.incident['muted']:
                if c.get('mute_incident') == ce.incident['id'] or (c.get('muted') and not self.muted_prev.get(c['id'])):
                    ce.mark_muted(time.time(), 'tombol/aplikasi')
            self.muted_prev[c.get('id')] = bool(c.get('muted'))

    async def flush(self, http, ce, now):
        if not self.active or not self.connected():
            return
        keep = []
        batch, ce.outbox = ce.outbox, []
        for cmd in batch:
            ident = self.command_id(cmd)
            self.store.db.execute('INSERT OR IGNORE INTO cloud_commands VALUES(?,?,?,?,?)',
                                  (ident, ce.cam, json.dumps(cmd), 'queued', None))
            self.store.db.commit()
            saved = self.store.db.execute('SELECT status FROM cloud_commands WHERE id=?', (ident,)).fetchone()
            if saved and saved[0] == 'applied':
                continue
            if cmd['action'] == 'start' and (ce.incident is None or ce.incident['id'] != cmd['incident']):
                self.store.db.execute("UPDATE cloud_commands SET status='superseded' WHERE id=?", (ident,))
                self.store.db.commit()
                continue
            if now < cmd['next']:
                keep.append(cmd)
                continue
            if now - cmd['first'] >= ce.alarm.get('cmd_expire_s', 10):
                ce.event(now, 'alarm_error', incident=cmd['incident'], action=cmd['action'], text='alarm kedaluwarsa')
                self.store.db.execute("UPDATE cloud_commands SET status='expired' WHERE id=?", (ident,))
                self.store.db.commit()
                continue
            future = asyncio.get_running_loop().create_future()
            self.pending[ident] = future
            try:
                await self.gateway.send_json({'type': 'alarm', 'id': ident, 'camera': cmd['cam'],
                    'expires_at': cmd['first'] + ce.alarm.get('cmd_expire_s', 10),
                    'body': {k: cmd[k] for k in ('action', 'incident', 'reason', 'cycle') if k in cmd}})
                reply = await asyncio.wait_for(future, 3)
                self.commands[ident] = {'id': ident, 'camera': cmd['cam'], 'incident': cmd['incident'],
                    'sent_to_node': bool(reply.get('sent')), 'at': time.time(), 'node_message': reply.get('message')}
                while len(self.commands) > 100:
                    self.commands.popitem(last=False)
                if reply.get('sent'):
                    self.store.db.execute("UPDATE cloud_commands SET status='sent',response=? WHERE id=?",
                                          (json.dumps(self.commands[ident]), ident))
                    self.store.db.commit()
            except (ClientError, OSError, asyncio.TimeoutError):
                pass
            finally:
                self.pending.pop(ident, None)
            cmd['next'] = time.time() + ce.alarm.get('cmd_retry_s', 2)
            keep.append(cmd)
        # Preserve any commands appended while waiting for the gateway ACK.
        ce.outbox = keep + ce.outbox

    async def capture_evidence(self, http, inc):
        snapshot = json.loads(json.dumps(inc))
        seq, at = snapshot['source_frame_seq'], snapshot['source_frame_at']
        packet = self.frames[inc['cam']].get((seq, at))
        try:
            if packet is None:
                async with http.get(YOLO + '/api/admin/frame/' + inc['cam'],
                        params={'seq': seq, 'at': at}, headers={'Authorization': 'Bearer ' + TOKEN}) as r:
                    r.raise_for_status()
                    packet = await r.read()
            size = struct.unpack_from('<I', packet)[0]
            meta, original = json.loads(packet[4:4+size]), packet[4+size:]
            if meta['seq'] != seq or abs(meta['source_received_at'] - at) > .05:
                raise ValueError('evidence identity mismatch')
            jpeg, metadata = await asyncio.to_thread(evidence.prepare, snapshot, original, seq, at, 'exact_frame')
            journal.capture(self.store.db, snapshot, jpeg, at, seq, 'exact_frame', original_jpeg=original, metadata=metadata)
        except (ClientError, OSError, ValueError, KeyError, asyncio.TimeoutError, struct.error):
            log.exception('exact evidence unavailable camera=%s frame=%s', inc['cam'], seq)
            journal.capture(self.store.db, snapshot)

    def feed(self, camera, packet):
        if not 8 <= len(packet) <= MAX_PACKET:
            raise ValueError('invalid frame')
        size = struct.unpack_from('<I', packet)[0]
        if not 0 < size <= 131072 or size + 8 > len(packet):
            raise ValueError('invalid frame metadata')
        meta = json.loads(packet[4:4+size])
        if meta.get('camera') != camera or meta.get('source') != 'sbx' or type(meta.get('seq')) is not int:
            raise ValueError('frame identity mismatch')
        received, at = meta['received_at_ms'] / 1000, meta['source_received_at']
        if not self.active or not self.connected() or not 0 <= time.time() - received <= 3:
            return meta['seq']
        key = (meta['seq'], at)
        frames = self.frames[camera]
        if key in frames:
            return meta['seq']
        frames[key] = packet
        while len(frames) > 32:
            frames.popitem(last=False)
        ce = self.camera(camera)
        result = {'type': 'result', 'seq': meta['seq'], 't_in': at, 't_recv': time.time(),
                 'profile': meta.get('profile'), 'w': meta['w'], 'h': meta['h'],
                 'objects': meta.get('objects') or [], 'sharp': meta.get('sharp') or {},
                 'server_ms': meta.get('latency_ms') or 0}
        self.rec.write({'cam': camera, **result})
        ce.feed(result)
        return meta['seq']

    async def stream(self, http, camera):
        while True:
            try:
                async with http.ws_connect(ws_url(camera), headers={'Authorization': 'Bearer ' + TOKEN},
                        max_msg_size=MAX_PACKET, heartbeat=20, compress=0) as ws:
                    async for message in ws:
                        if message.type == WSMsgType.BINARY:
                            seq = self.feed(camera, message.data)
                            await ws.send_json({'type': 'frame_ack', 'camera': camera, 'seq': seq})
            except (ClientError, OSError, asyncio.TimeoutError, ValueError, KeyError, struct.error):
                log.exception('YOLO stream unavailable camera=%s', camera)
            await asyncio.sleep(2)

    async def run(self, http):
        streams = [asyncio.create_task(self.stream(http, c)) for c in CAMERAS]
        try:
            while True:
                now = time.time()
                self.relay.update(ok=self.connected(), t=now, error=None if self.connected() else 'gateway disconnected')
                for ce in self.cams.values():
                    if not self.active or not self.connected():
                        ce.update_mode(now, stale=True)
                    ce.tick(now)
                    task = self.flush_tasks.get(ce.cam)
                    if not task or task.done():
                        if task:
                            task.result()
                        self.flush_tasks[ce.cam] = asyncio.create_task(self.flush(http, ce, now))
                    for inc in list(ce.to_save) + ([ce.incident] if ce.incident else []):
                        self.store.save(inc)
                        if journal.evidence_pending(self.store.db, inc):
                            self.queue_evidence(http, inc)
                    ce.to_save.clear()
                if self.connected():
                    try:
                        await self.gateway.send_json({'type': 'state', 'state': self.state()})
                    except (ClientError, OSError):
                        pass
                await asyncio.sleep(.2)
        finally:
            for t in streams + list(self.flush_tasks.values()):
                t.cancel()
            await asyncio.gather(*streams, *self.flush_tasks.values(), return_exceptions=True)


async def gateway(request):
    service.local_only(request)
    svc = request.app['svc']
    if not GATEWAY or request.headers.get('X-Gateway-ID') != GATEWAY:
        raise web.HTTPForbidden()
    if svc.gateway is not None and not svc.gateway.closed:
        raise web.HTTPConflict(text='gateway already connected')
    token = request.headers.get('Authorization', '')
    if not token.startswith('Bearer '):
        raise web.HTTPForbidden()
    ws = web.WebSocketResponse(heartbeat=20, max_msg_size=262144)
    await ws.prepare(request)
    svc.gateway = ws
    bridge = Bridge(svc.store.db, 'http://127.0.0.1:8000', token[7:],
                    relay='http://127.0.0.1:8082', engine='http://127.0.0.1:8082', test_http=True)
    async def no_previews(http):
        pass  # APK live comes directly from the SBX frame hub.
    bridge.previews = no_previews
    svc.bridge_task = asyncio.create_task(bridge.run())
    try:
        async for message in ws:
            if message.type != WSMsgType.TEXT:
                continue
            data = json.loads(message.data)
            if data.get('type') == 'snapshot':
                svc.snapshot(data)
            elif data.get('type') == 'reply':
                future = svc.pending.get(data.get('id'))
                if future is not None and not future.done():
                    future.set_result(data)
            elif data.get('type') == 'request':
                op, body = data.get('operation'), data.get('body') or {}
                if op == 'incidents':
                    result = svc.store.incidents(max(1, min(500, int(body.get('limit', 50)))))
                elif op == 'record':
                    svc.rec.start(str(body.get('label', 'sesi')), svc.doc) if body.get('on') else svc.rec.stop()
                    result = svc.rec.state()
                elif op == 'recordings':
                    result = [{'name': p.name, 'mb': round(p.stat().st_size / 2**20, 2), 't': p.stat().st_mtime}
                              for p in sorted(service.SESSIONS.glob('*.jsonl'), reverse=True)[:50]]
                elif op == 'recording_chunk':
                    name = str(body.get('name') or '')
                    offset = body.get('offset', 0)
                    path = service.SESSIONS / name
                    if not service.NAME_RE.fullmatch(name) or not path.is_file() or type(offset) is not int or offset < 0:
                        result = {'error': 'recording not found'}
                    else:
                        with path.open('rb') as file:
                            file.seek(offset)
                            chunk = file.read(65536)
                        result = {'data': base64.b64encode(chunk).decode(), 'eof': len(chunk) < 65536}
                elif op == 'control_probe':
                    camera = body.get('camera')
                    ce = svc.cams.get(camera)
                    if camera not in CAMERAS or ce is None or ce.incident:
                        result = {'error': 'camera unavailable or incident active'}
                    else:
                        # An idle STOP validates the real control route without creating
                        # an incident, sounding the buzzer or sending a notification.
                        now = time.time()
                        cmd = dict(cam=camera, incident='control-check-' + uuid.uuid4().hex[:12],
                                   action='stop', first=now, next=now)
                        ce.outbox.append(cmd)
                        result = {'command_id': svc.command_id(cmd), 'action': 'stop'}
                else:
                    result = {'error': 'unsupported operation'}
                await ws.send_json({'type': 'response', 'id': data.get('id'), 'body': result})
    except (ValueError, TypeError, KeyError):
        log.exception('invalid gateway message')
    finally:
        svc.active = False
        svc.gateway = None
        svc.bridge_task.cancel()
        await asyncio.gather(svc.bridge_task, return_exceptions=True)
    return ws


async def stats(request):
    service.local_only(request)
    svc = request.app['svc']
    data = json.loads(json.dumps(svc.stats))
    age = time.time() - svc.gateway_at
    for c in data.get('cameras') or []:
        c['rx_age_s'] = (c.get('rx_age_s') or 0) + age
    return web.json_response(data)


async def shutdown(app):
    svc = app['svc']
    if svc.gateway is not None:
        await svc.gateway.close(code=1001, message=b'engine restarting')


def make_app():
    app = web.Application()
    app['svc'] = Cloud()
    app.add_routes([web.get('/gateway', gateway), web.get('/stats', stats), web.get('/state', service.h_state),
                    web.get('/incidents', service.h_incidents), web.post('/record', service.h_record),
                    web.get('/recordings', service.h_recordings), web.get('/recordings/{name}', service.h_recording)])
    app.on_startup.append(service.start)
    app.on_shutdown.append(shutdown)
    app.on_cleanup.append(service.stop)
    return app


if __name__ == '__main__':
    if not GATEWAY or not TOKEN:
        raise SystemExit('ENGINE_GATEWAY_ID and SBX_ADMIN_TOKEN are required')
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    web.run_app(make_app(), host='127.0.0.1', port=8082, access_log=None, print=None)

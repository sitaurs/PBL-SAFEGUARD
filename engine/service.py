#!/usr/bin/env python3
"""SafeGuard decision engine service on the STB (systemd unit safeguard-engine).

Every 0.5 s: new results of each camera from the gateway (relay GET /api/results), decisions per
camera (core.py), buzzer commands back through the gateway (POST /api/nodes/<cam>/alarm, retried
until sent), incidents kept in SQLite so a restart never rings a cycle twice. Settings come from
SGSM (/opt/sgsm/pipeline.json, reloaded when it changes). Test sessions can be recorded (raw results
+ decisions, JSONL) for replay and tuning (engine/replay.py).

API on 127.0.0.1:8082 (SGSM proxies it):
  GET  /state                 cameras: mode, fps, people with labels and filter states, open incident
  GET  /incidents?limit=50    incident history
  POST /record {"on": true, "label": "skenario-1"}   start / stop a recording
  GET  /recordings, GET /recordings/<name>
"""
import asyncio
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import time
from pathlib import Path

from aiohttp import ClientError, ClientSession, ClientTimeout, web

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import core  # noqa: E402
import backend_journal as journal
import evidence

RELAY = os.environ.get('ENGINE_RELAY', 'http://127.0.0.1:8081')
PIPELINE = Path(os.environ.get('ENGINE_PIPELINE', '/opt/sgsm/pipeline.json'))
DB = os.environ.get('ENGINE_DB', str(HERE / 'engine.db'))
BIND, PORT = os.environ.get('ENGINE_BIND', '127.0.0.1'), int(os.environ.get('ENGINE_PORT', '8082'))
SESSIONS = Path(os.environ.get('ENGINE_SESSIONS', str(HERE / 'sessions')))
ALARMS = os.environ.get('ENGINE_ALARMS', '1') == '1'  # 0 = decide and record, never send buzzer commands
REC_MAX_MB, DISK_MIN_MB, POLL_S = 150, 200, 0.5
NAME_RE = re.compile(r'^[0-9]{8}-[0-9]{6}-[a-z0-9_-]{0,40}\.jsonl$')
log = logging.getLogger('engine')


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        if path != ":memory:": os.chmod(path, 0o600)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('CREATE TABLE IF NOT EXISTS incidents (id TEXT PRIMARY KEY, cam TEXT, opened REAL, '
                        'closed REAL, state TEXT, data TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS events (t REAL, cam TEXT, kind TEXT, data TEXT)')
        self.db.commit()
        journal.setup(self.db)
        self.saved_cache = {}
        with self.db:
            for row in self.db.execute('SELECT data FROM incidents').fetchall():
                old = json.loads(row[0])
                journal.record(self.db, old, now=old.get('closed') or old['opened'])

    def save(self, inc):
        encoded = json.dumps(inc, sort_keys=True, separators=(',', ':'))
        key = (inc['id'], inc['opened'])
        if self.saved_cache.get(key) == encoded:
            return
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO incidents VALUES (?,?,?,?,?,?)',
                            (inc['id'], inc['cam'], inc['opened'], inc['closed'], inc['state'], encoded))
            journal.record(self.db, inc)
        self.saved_cache[key] = encoded

    def open_incidents(self):
        return [json.loads(r[0]) for r in self.db.execute("SELECT data FROM incidents WHERE state='open'")]

    def incidents(self, limit):
        return [json.loads(r[0]) for r in self.db.execute('SELECT data FROM incidents ORDER BY opened DESC LIMIT ?',
                                                          (limit,))]

    def event(self, e):
        if e['kind'] in ('mode', 'reset', 'incident_open', 'incident_close', 'buzzer', 'muted', 'alarm_error',
                         'violation', 'resolved', 'exited'):
            self.db.execute('INSERT INTO events VALUES (?,?,?,?)', (e['t'], e['cam'], e['kind'], json.dumps(e)))
            self.db.commit()

    def trim(self):
        self.db.execute('DELETE FROM events WHERE t < ?', (time.time() - 14 * 86400,))
        self.db.execute('DELETE FROM incidents WHERE opened < ? AND state != "open"', (time.time() - 60 * 86400,))
        self.db.commit()


class Recorder:
    def __init__(self):
        self.f = self.path = None
        self.label, self.started, self.lines, self.stop_reason = '', None, 0, None

    def start(self, label, config):
        self.stop('diganti sesi baru')
        SESSIONS.mkdir(parents=True, exist_ok=True)
        label = re.sub(r'[^a-z0-9_-]+', '-', label.lower()).strip('-')[:40]
        self.path = SESSIONS / f'{time.strftime("%Y%m%d-%H%M%S")}-{label}.jsonl'
        self.f = open(self.path, 'a', buffering=1 << 16)
        self.label, self.started, self.lines, self.stop_reason = label, time.time(), 0, None
        self.write({'type': 'session', 'label': label, 'started': self.started, 'pipeline': config})

    def write(self, obj):
        if not self.f:
            return
        self.f.write(json.dumps(obj, separators=(',', ':')) + '\n')
        self.lines += 1
        if self.lines % 500 == 0:
            self.f.flush()
            if self.path.stat().st_size > REC_MAX_MB << 20:
                self.stop(f'batas {REC_MAX_MB} MB')
            elif shutil.disk_usage(SESSIONS).free < DISK_MIN_MB << 20:
                self.stop(f'disk STB tinggal < {DISK_MIN_MB} MB')

    def stop(self, reason='dihentikan'):
        if self.f:
            self.write({'type': 'end', 't': time.time(), 'reason': reason})
            self.f.close()
            self.f, self.stop_reason = None, reason

    def state(self):
        return {'on': self.f is not None, 'label': self.label, 'started': self.started, 'lines': self.lines,
                'file': self.path.name if self.path else None, 'stopped': self.stop_reason,
                'mb': round(self.path.stat().st_size / 2 ** 20, 2) if self.path and self.path.exists() else 0}


class Service:
    def __init__(self):
        self.store = Store(DB)
        self.cams, self.since, self.doc, self.mtime = {}, {}, {}, None
        self.rec = Recorder()
        self.relay = {'ok': None, 'error': None, 't': None}
        self.muted_prev = {}
        self.evidence_tasks = {}
        self.started = time.time()
        self.reload(force=True)

    # ---------------------------------------------------------------- settings
    def cfg_for(self, cam):
        return (self.doc.get('cameras') or {}).get(cam) or self.doc.get('global') or {}

    def reload(self, force=False):
        try:
            mtime = PIPELINE.stat().st_mtime
        except OSError:
            mtime = None
        if not force and mtime == self.mtime:
            return
        self.mtime = mtime
        try:
            self.doc = json.loads(PIPELINE.read_text()) if mtime else {}
        except (OSError, ValueError) as error:
            log.warning('pipeline file unreadable (%s); keeping the previous settings', error)
            return
        for cam, ce in self.cams.items():
            ce.set_config(self.cfg_for(cam))
        log.info('settings version %s loaded', self.doc.get('version'))

    def camera(self, cam):
        ce = self.cams.get(cam)
        if ce is None:
            ce = self.cams[cam] = core.CameraEngine(cam, self.cfg_for(cam), self.on_event)
            for inc in self.store.open_incidents():
                if inc['cam'] == cam:  # engine restarted while an incident was open: continue it
                    inc['restored_until'] = time.time() + 12
                    ce.incident = inc
                    log.info('incident %s restored (cycles %s)', inc['id'], inc['cycles'])
        return ce

    def on_event(self, e):
        self.store.event(e)
        self.rec.write({'type': 'event', **e})
        if e['kind'] not in ('violation', 'resolved'):
            log.info('%s %s %s', e['cam'], e['kind'], {k: v for k, v in e.items() if k not in ('t', 'cam', 'kind')})

    # ---------------------------------------------------------------- loop
    async def run(self, http):
        last_stats, stats = 0.0, {}
        while True:
            await asyncio.sleep(POLL_S)
            now = time.time()
            self.reload()
            try:
                if now - last_stats >= 1.0:
                    async with http.get(RELAY + '/stats') as r:
                        stats = await r.json()
                    last_stats = now
                for c in stats.get('cameras') or []:
                    cam = c.get('id')
                    if not cam or cam == '?' or not c.get('infer'):
                        continue
                    ce = self.camera(cam)
                    since = self.since.get(cam, now - 2)
                    async with http.get(RELAY + '/api/results', params={'cam': cam, 'since': f'{since:.3f}'}) as r:
                        if r.status != 200:
                            continue
                        results = (await r.json()).get('results') or []
                    results.sort(key=lambda x: x.get('t_in') or x.get('t_recv') or 0)
                    for res in results:
                        self.since[cam] = max(self.since.get(cam, 0), res.get('t_recv') or 0)
                        if self.rec.f:
                            self.rec.write({'cam': cam, **{k: res.get(k) for k in (
                                'type', 'seq', 't_in', 't_recv', 'capture_ms', 'profile', 'w', 'h', 'objects', 'sharp',
                                'why', 'server_ms') if res.get(k) is not None}})
                        ce.feed(res)
                    muted = bool(c.get('muted'))
                    if ce.incident and not ce.incident['muted']:
                        if c.get('mute_incident') and c['mute_incident'] == ce.incident['id']:
                            ce.mark_muted(now, 'tombol node')  # firmware 2.1 names the incident
                        elif muted and not self.muted_prev.get(cam):
                            ce.mark_muted(now, 'tombol/aplikasi')
                    self.muted_prev[cam] = muted
                self.relay.update(ok=True, error=None, t=now)
            except (OSError, asyncio.TimeoutError, ValueError) as error:
                self.relay.update(ok=False, error=str(error)[:160], t=now)
            for ce in self.cams.values():
                ce.tick(now)
                await self.flush(http, ce, now)
                pending = list(ce.to_save)
                if ce.incident and not any(i is ce.incident for i in pending):
                    pending.append(ce.incident)
                for inc in pending:
                    self.store.save(inc)
                    if journal.evidence_pending(self.store.db, inc):
                        self.queue_evidence(http, inc)
                ce.to_save.clear()

    def queue_evidence(self, http, inc):
        key = (inc['id'], inc['opened'])
        if key in self.evidence_tasks:
            return
        task = asyncio.create_task(self.capture_evidence(http, inc))
        self.evidence_tasks[key] = task
        def finished(done):
            self.evidence_tasks.pop(key, None)
            if not done.cancelled() and done.exception():
                log.error('evidence capture failed for %s: %s', inc['id'], type(done.exception()).__name__)
        task.add_done_callback(finished)

    async def capture_evidence(self, http, inc):
        # Keep the triggering frame/people stable while the live incident keeps updating.
        snapshot = json.loads(json.dumps(inc))
        jpeg = None
        original, metadata = None, None
        at, seq, quality = None, None, None
        try:
            async with http.get(RELAY + '/api/evidence/' + inc['cam'],
                                params={'seq': str(inc['source_frame_seq']), 'at': str(inc['source_frame_at'])},
                                timeout=ClientTimeout(total=5)) as response:
                if response.status == 200 and response.content_type == 'image/jpeg':
                    parts, size = [], 0
                    async for chunk in response.content.iter_chunked(65536):
                        size += len(chunk)
                        if size > 5242880: raise ValueError('evidence too large')
                        parts.append(chunk)
                    jpeg = b''.join(parts)
                    at = float(response.headers['X-Frame-Received-At'])
                    seq = int(response.headers['X-Source-Frame-Seq'])
                    quality = response.headers['X-Match-Quality']
                    if quality not in ('exact_frame', 'nearest_frame') or jpeg[:2] != bytes((255, 216)) or bytes((255, 217)) not in jpeg[-32:]:
                        jpeg = None
                    if jpeg:
                        original = jpeg
                        jpeg, metadata = await asyncio.to_thread(evidence.prepare, snapshot, jpeg, seq, at, quality)
                else:
                    log.warning('%s evidence HTTP %s', inc['cam'], response.status)
        except (ClientError, OSError, asyncio.TimeoutError, ValueError, KeyError) as error:
            log.warning('%s evidence error: %s: %s', inc['cam'], type(error).__name__, str(error)[:180])
            jpeg = None
        if shutil.disk_usage(Path(DB).resolve().parent).free < DISK_MIN_MB << 20:
            jpeg = None
        journal.capture(self.store.db, inc, jpeg, at, seq, quality,
                        max_bytes=max(1, int(os.environ.get('ENGINE_EVIDENCE_SPOOL_MB', '256'))) << 20,
                        original_jpeg=original if jpeg else None, metadata=metadata)
        log.info('%s evidence %s frame=%s', inc['cam'], 'ready' if jpeg else 'unavailable', seq)

    async def flush(self, http, ce, now):
        keep = []
        a = ce.alarm
        for cmd in ce.outbox:
            if now < cmd['next']:
                keep.append(cmd)
                continue
            sent = False
            if ALARMS:
                try:
                    async with http.post(f'{RELAY}/api/nodes/{cmd["cam"]}/alarm',
                                         json={k: cmd[k] for k in ('action', 'incident', 'reason', 'cycle') if k in cmd}) as r:
                        sent = r.status == 200 and bool((await r.json()).get('sent'))
                except (OSError, asyncio.TimeoutError, ValueError):
                    sent = False
            else:
                sent = True  # dry run
            if sent:
                continue
            if now - cmd['first'] >= a.get('cmd_expire_s', 10):
                e = ce.event(now, 'alarm_error', incident=cmd['incident'], action=cmd['action'],
                             text='alarm tidak terkirim (node offline?)')
                if ce.incident and ce.incident['id'] == cmd['incident']:
                    ce.incident['alarm_error'] = e['text']
                    ce.save(ce.incident)
                continue
            cmd['next'] = now + a.get('cmd_retry_s', 2)
            keep.append(cmd)
        ce.outbox = keep

    def state(self):
        now = time.time()
        return {'t': now, 'up_s': round(now - self.started), 'settings_version': self.doc.get('version'),
                'alarms': ALARMS, 'relay': self.relay, 'recording': self.rec.state(),
                'cameras': {cam: ce.state(now) for cam, ce in sorted(self.cams.items())}}


# ---------------------------------------------------------------- HTTP
def local_only(request):
    if request.remote not in ('127.0.0.1', '::1'):
        raise web.HTTPForbidden(text='local only')


async def h_state(request):
    local_only(request)
    return web.json_response(request.app['svc'].state())


async def h_incidents(request):
    local_only(request)
    limit = max(1, min(500, int(request.query.get('limit', '50'))))
    return web.json_response(request.app['svc'].store.incidents(limit))


async def h_record(request):
    local_only(request)
    svc = request.app['svc']
    body = await request.json()
    if body.get('on'):
        svc.rec.start(str(body.get('label') or 'sesi'), svc.doc)
        log.info('recording started: %s', svc.rec.path.name)
    else:
        svc.rec.stop()
        log.info('recording stopped')
    return web.json_response(svc.rec.state())


async def h_recordings(request):
    local_only(request)
    files = sorted(SESSIONS.glob('*.jsonl'), reverse=True) if SESSIONS.exists() else []
    return web.json_response([{'name': f.name, 'mb': round(f.stat().st_size / 2 ** 20, 2), 't': f.stat().st_mtime}
                              for f in files[:50]])


async def h_recording(request):
    local_only(request)
    name = request.match_info['name']
    if not NAME_RE.match(name) or not (SESSIONS / name).exists():
        raise web.HTTPNotFound()
    return web.FileResponse(SESSIONS / name, headers={'Content-Disposition': f'attachment; filename="{name}"'})


async def start(app):
    app['http'] = ClientSession(timeout=ClientTimeout(total=5))
    app['task'] = asyncio.get_running_loop().create_task(app['svc'].run(app['http']))
    app['trim'] = asyncio.get_running_loop().create_task(trim_loop(app['svc']))


async def trim_loop(svc):
    while True:
        svc.store.trim()
        await asyncio.sleep(3600)


async def stop(app):
    for key in ('task', 'trim'):
        app[key].cancel()
    tasks = list(app['svc'].evidence_tasks.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    app['svc'].rec.stop('engine berhenti')
    await app['http'].close()


def make_app():
    app = web.Application()
    app['svc'] = Service()
    app.add_routes([web.get('/state', h_state), web.get('/incidents', h_incidents), web.post('/record', h_record),
                    web.get('/recordings', h_recordings), web.get('/recordings/{name}', h_recording)])
    app.on_startup.append(start)
    app.on_cleanup.append(stop)
    return app


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    log.info('engine: relay %s, settings %s, alarms %s', RELAY, PIPELINE, 'on' if ALARMS else 'DRY RUN')
    web.run_app(make_app(), host=BIND, port=PORT, access_log=None, print=None)

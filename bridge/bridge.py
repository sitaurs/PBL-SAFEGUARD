#!/usr/bin/env python3
"""Outbound STB bridge for the supplied v1 draft. No buzzer or cloud lifecycle control."""
import asyncio
import datetime as dt
from email.utils import parsedate_to_datetime
import hashlib
import json
import logging
import os
import random
import re
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession, ClientTimeout, FormData
import preview_overlay

sys.path.insert(0, os.environ.get('BRIDGE_ENGINE_DIR', str(Path(__file__).resolve().parent.parent / 'engine')))
import backend_journal as journal

log = logging.getLogger('safeguard-bridge')

def validate_base(url, test_http=False):
    u = urlsplit(url)
    local_http = test_http and u.scheme == 'http' and u.hostname in ('127.0.0.1', 'localhost', '::1')
    if (not u.hostname or (u.scheme != 'https' and not local_http) or u.username or u.password
            or u.query or u.fragment or u.path not in ('', '/') or u.hostname.endswith('.invalid')):
        raise ValueError('backend must be an HTTPS origin; HTTP only allowed for explicit loopback tests')
    return url.rstrip('/')

class Bridge:
    def __init__(self, db, base, token, relay='http://127.0.0.1:8081',
                 engine='http://127.0.0.1:8082', cameras=('cam-1', 'cam-2', 'cam-3'), test_http=False):
        self.db = db
        self.base, self.token = validate_base(base, test_http), token
        if not token:
            raise ValueError('gateway credential is required')
        self.relay, self.engine, self.cameras = relay, engine, cameras
        if any(not re.fullmatch(r'[A-Za-z0-9_-]{1,24}', c) for c in cameras):
            raise ValueError('invalid source camera id')
        journal.setup(db)

    def headers(self):
        return {'Authorization': 'Bearer ' + self.token}

    def fail(self, table, key, ident, status, code, headers):
        retry = status is None or status in (401, 403, 408, 425, 429) or status >= 500
        attempts = self.db.execute(f'SELECT attempts FROM {table} WHERE {key}=?', (ident,)).fetchone()[0] + 1
        wait = min(300, 2 ** min(attempts, 8)) * random.uniform(0.8, 1.2)
        try:
            wait = max(wait, min(3600, float(headers.get('Retry-After', 0))))
        except (ValueError, TypeError):
            try:
                retry_at = parsedate_to_datetime(headers.get('Retry-After', '')).timestamp()
                wait = max(wait, min(3600, retry_at-time.time()))
            except (ValueError, TypeError, AttributeError):
                pass
        safe_code = re.sub(r'[^A-Z0-9_-]', '', str(code).upper())[:64] or 'REQUEST_FAILED'
        self.db.execute(f'UPDATE {table} SET state=?,attempts=?,next_at=?,error=? WHERE {key}=?',
                        ('queued' if retry else 'parked', attempts, time.time() + wait, safe_code, ident))
        self.db.commit()

    async def drain_incidents(self, http):
        rows = self.db.execute("SELECT event_id,uid,revision,body FROM backend_outbox "
                               "WHERE state='queued' AND next_at<=? ORDER BY rowid LIMIT 20", (time.time(),)).fetchall()
        for event_id, uid, revision, body in rows:
            status, headers, code = None, {}, 'NETWORK_ERROR'
            try:
                async with http.post(self.base + '/edge/v1/incidents', data=body.encode(),
                                     headers={**self.headers(), 'Content-Type': 'application/json'}, allow_redirects=False) as r:
                    status, headers = r.status, r.headers
                    value = await r.json(content_type=None)
                    if not isinstance(value, dict): raise ValueError('invalid ACK')
                    if status == 200:
                        if value.get('event_id') != event_id or value.get('current_source_revision', 0) < revision:
                            raise ValueError('uncorrelated ACK')
                        backend_id = str(uuid.UUID(value['incident_id']))
                        with self.db:
                            self.db.execute("UPDATE backend_outbox SET state='sent',ack_at=?,error=NULL WHERE event_id=?",
                                            (time.time(), event_id))
                            self.db.execute('UPDATE backend_mapping SET backend_id=? WHERE uid=?', (backend_id, uid))
                        continue
                    code = (value.get('error') or {}).get('code', 'HTTP_ERROR')
            except (ClientError, OSError, asyncio.TimeoutError, ValueError, KeyError):
                if status is None or 200 <= status < 300: status = None
            self.fail('backend_outbox', 'event_id', event_id, status, code, headers)

    async def drain_evidence(self, http):
        rows = self.db.execute("SELECT e.uid,e.evidence_id,e.captured_at,e.seq,e.quality,e.sha256,e.jpeg "
                               "FROM backend_evidence e JOIN backend_mapping m ON m.uid=e.uid "
                               "WHERE e.state='queued' AND e.next_at<=? AND m.backend_id IS NOT NULL LIMIT 4",
                               (time.time(),)).fetchall()
        for uid, eid, at, seq, quality, digest, jpeg in rows:
            form = FormData()
            for key, value in dict(evidence_id=eid, captured_at=at, sha256=digest, match_quality=quality).items():
                form.add_field(key, value)
            if seq is not None:
                form.add_field('source_frame_seq', str(seq))
            form.add_field('file', jpeg, filename=eid + '.jpg', content_type='image/jpeg')
            status, headers, code = None, {}, 'NETWORK_ERROR'
            try:
                async with http.post(self.base + f'/edge/v1/incidents/{uid}/evidence', data=form,
                                     headers=self.headers(), allow_redirects=False) as r:
                    status, headers = r.status, r.headers
                    value = await r.json(content_type=None)
                    if not isinstance(value, dict): raise ValueError('invalid ACK')
                    if status == 200:
                        if value.get('id') != eid or value.get('sha256') != digest:
                            raise ValueError('uncorrelated evidence ACK')
                        with self.db:
                            self.db.execute("UPDATE backend_evidence SET state='sent',ack_at=?,error=NULL WHERE uid=?",
                                            (time.time(), uid))
                        continue
                    code = (value.get('error') or {}).get('code', 'HTTP_ERROR')
            except (ClientError, OSError, asyncio.TimeoutError, ValueError, KeyError):
                if status is None or 200 <= status < 300: status = None
            self.fail('backend_evidence', 'uid', uid, status, code, headers)

    def next_status_revision(self):
        with self.db:
            row = self.db.execute("SELECT value FROM backend_meta WHERE key='status_revision'").fetchone()
            n = int(row[0]) + 1 if row else 1
            self.db.execute("INSERT INTO backend_meta VALUES('status_revision',?) "
                            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(n),))
        return n

    def heartbeat(self, stats, state, now):
        observed = {c.get('id'): c for c in stats.get('cameras') or []}
        engine = state.get('cameras') or {}
        cameras = []
        for cid in self.cameras:
            c, e = observed.get(cid), engine.get(cid)
            online = c is not None and c.get('state') == 'up' and c.get('rx_age_s', 999) <= 30
            previous = self.db.execute('SELECT value FROM backend_meta WHERE key=?', ('seen_' + cid,)).fetchone()
            last_frame = c.get('frame_received_at') if c else (json.loads(previous[0]).get('frame') if previous else None)
            if c is not None:
                with self.db:
                    self.db.execute('INSERT INTO backend_meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                                    ('seen_' + cid, json.dumps({'frame': last_frame})))
            known = c is not None or previous is not None
            if last_frame is not None and (not isinstance(last_frame, (int, float)) or last_frame > now + 300):
                last_frame = None
            fresh_result = e is not None and e.get('last_age_s') is not None and e['last_age_s'] <= 3
            infer = (c or {}).get('infer') or {}
            monitoring = 'running' if online and fresh_result else (
                'paused' if infer.get('state') == 'paused' else 'unavailable')
            cameras.append(dict(source_camera_id=cid, connectivity='online' if online else ('offline' if known else 'unknown'),
                                monitoring=monitoring if known else 'unknown', observed_at=journal.utc(now),
                                last_frame_at=journal.utc(last_frame) if last_frame else None,
                                fps=c.get('fps') if online else None))
        return dict(request_id=str(uuid.uuid4()), status_revision=self.next_status_revision(),
                    sent_at=journal.utc(now), cameras=cameras)

    async def current_status(self, http):
        # Failed local observations are not replayed as fresh status.
        try:
            async with http.get(self.relay + '/stats') as r:
                if r.status != 200: return
                stats = await r.json()
            async with http.get(self.engine + '/state') as r:
                if r.status != 200: return
                state = await r.json()
            body = self.heartbeat(stats, state, time.time())
            async with http.post(self.base + '/edge/v1/heartbeat', json=body,
                                 headers=self.headers(), allow_redirects=False) as r:
                await r.read()
        except (ClientError, OSError, asyncio.TimeoutError, ValueError):
            pass

    async def annotated_preview(self, http, camera):
        try:
            async with http.get(self.relay + '/api/results',
                                params={'cam': camera, 'since': str(time.time() - 4)}) as r:
                if r.status != 200:
                    return None
                result = preview_overlay.latest_result((await r.json()).get('results') or [], time.time())
            if result is None:
                return None
            async with http.get(self.relay + '/api/evidence/' + camera,
                                params={'seq': str(result['seq']), 'at': str(result['t_in'])}) as r:
                if r.status != 200 or r.content_type != 'image/jpeg':
                    return None
                jpeg = await r.read()
                if len(jpeg) > 1048576:
                    return None
                at = float(r.headers['X-Frame-Received-At'])
                seq = int(r.headers['X-Source-Frame-Seq'])
                quality = r.headers['X-Match-Quality']
            jpeg = await asyncio.to_thread(preview_overlay.render, jpeg, result, seq=seq,
                                          captured_at=at, quality=quality, now=time.time())
            return jpeg, at, str(seq)
        except (ClientError, OSError, asyncio.TimeoutError, ValueError, KeyError, TypeError):
            return None

    async def previews(self, http):
        if os.environ.get('BRIDGE_PREVIEW_SOURCE') == 'sbx':
            return
        # Latest-only, <=1 FPS/camera. No durable retry queue for previews.
        for camera in self.cameras:
            try:
                annotated = await self.annotated_preview(http, camera)
                if annotated:
                    jpeg, at, seq = annotated
                else:
                    async with http.get(self.relay + '/api/preview/' + camera) as r:
                        if r.status != 200 or r.content_type != 'image/jpeg': continue
                        at = float(r.headers['X-Frame-Received-At'])
                        if time.time() - at > 5 or at > time.time() + 1: continue
                        jpeg = await r.read()
                        if len(jpeg) > 1048576: continue
                        seq = r.headers.get('X-Source-Frame-Seq')
                    jpeg = await asyncio.to_thread(preview_overlay.render, jpeg)
                if time.time() - at > 5:
                    continue
                form = FormData(); form.add_field('captured_at', journal.utc(at))
                if seq: form.add_field('source_frame_seq', seq)
                form.add_field('file', jpeg, filename='preview.jpg', content_type='image/jpeg')
                async with http.put(self.base + f'/edge/v1/cameras/{camera}/preview', data=form,
                                    headers=self.headers(), allow_redirects=False) as r:
                    await r.read()
            except (ClientError, OSError, asyncio.TimeoutError, ValueError):
                pass

    def cleanup(self):
        # Keep ACK metadata and source mappings; reclaim only uploaded image bytes after 7 days.
        with self.db:
            self.db.execute("UPDATE backend_evidence SET jpeg=NULL WHERE state='sent' AND ack_at<?",
                            (time.time() - 7 * 86400,))

    async def run(self):
        async with ClientSession(timeout=ClientTimeout(total=8, connect=3)) as http:
            async def repeat(action, interval):
                while True:
                    await action()
                    await asyncio.sleep(interval)
            async def clean():
                self.cleanup()
            tasks = [asyncio.create_task(repeat(action, interval)) for action, interval in (
                (lambda: self.drain_incidents(http), 0.25), (lambda: self.drain_evidence(http), 0.5),
                (lambda: self.current_status(http), 10), (lambda: self.previews(http), 1), (clean, 3600))]
            try:
                await asyncio.gather(*tasks)
            finally:
                for task in tasks: task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

def main():
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--status', action='store_true', help='Show local queue counts without network requests')
    parser.add_argument('--db', default=os.environ.get('BRIDGE_DB', '/opt/engine/engine.db'))
    args = parser.parse_args()
    if args.status:
        if not Path(args.db).is_file(): parser.error('engine database not found')
        db = sqlite3.connect('file:'+str(Path(args.db).resolve())+'?mode=ro', uri=True)
        result = {}
        for table in ('backend_outbox', 'backend_evidence'):
            result[table] = dict(db.execute(f'SELECT state,count(*) FROM {table} GROUP BY state').fetchall())
        print(json.dumps(result)); db.close(); return
    base, token = os.environ.get('BRIDGE_BASE_URL', ''), os.environ.get('BRIDGE_TOKEN', '')
    if not base or not token:
        log.info('bridge disabled: backend origin and gateway credential are not configured')
        return
    path = args.db
    if not Path(path).is_file(): parser.error('engine database must exist before the bridge starts')
    import fcntl  # Linux daemon lock; keep pure/HTTP checks importable on Windows.
    lock = open(path + '.bridge.lock', 'a')
    os.chmod(lock.name, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    db = sqlite3.connect(path, timeout=5)
    db.execute('PRAGMA journal_mode=WAL')
    bridge = Bridge(db, base, token, cameras=tuple(os.environ.get('BRIDGE_CAMERAS', 'cam-1,cam-2,cam-3').split(',')))
    asyncio.run(bridge.run())

if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    main()

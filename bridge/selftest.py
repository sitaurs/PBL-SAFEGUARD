"""Contract-validated loopback tests; never contacts cloud, cameras or WhatsApp."""
import asyncio
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import uuid

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer
from jsonschema import Draft202012Validator, FormatChecker
from PIL import Image
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
sys.path.insert(0, str(ROOT / 'relay'))
import backend_journal as journal
from frame_archive import FrameArchive
from bridge import Bridge, validate_base
import service

SPEC = yaml.safe_load((ROOT / 'contracts/backend-v1/openapi.yaml').read_text())

def validate(name, value):
    doc = {'$ref': '#/components/schemas/' + name, 'components': SPEC['components']}
    Draft202012Validator(doc, format_checker=FormatChecker()).validate(value)

def incident(now):
    return dict(id='cam-3-local-1', cam='cam-3', opened=now, closed=None, state='open',
                kinds=['helmet'], max_violators=1, monitoring_lost=False, reason=None,
                source_frame_seq=42, source_frame_at=now)

class JournalTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:'); journal.setup(self.db)
        self.inc = incident(time.time() - 1)
    def tearDown(self): self.db.close()
    def test_dedup_revisions_and_ended_does_not_reopen(self):
        uid = journal.record(self.db, self.inc)
        self.assertEqual(journal.record(self.db, self.inc), uid)
        self.assertEqual(self.db.execute('SELECT count(*) FROM backend_outbox').fetchone()[0], 1)
        self.inc.update(closed=time.time(), state='closed', reason='selesai')
        journal.record(self.db, self.inc)
        rows = self.db.execute('SELECT body FROM backend_outbox ORDER BY rowid').fetchall()
        self.assertEqual(len(rows), 2)
        for row in rows: validate('IncidentSnapshot', json.loads(row[0]))
        self.assertEqual(json.loads(rows[1][0])['end_reason'], 'unknown')
        self.inc.update(closed=None, state='open')
        journal.record(self.db, self.inc)
        self.assertEqual(self.db.execute('SELECT count(*) FROM backend_outbox').fetchone()[0], 2)
    def test_source_id_reuse_has_new_uid(self):
        first = journal.record(self.db, self.inc)
        self.inc['opened'] += 1
        self.assertNotEqual(first, journal.record(self.db, self.inc))
    def test_no_photo_is_honest_and_durable(self):
        journal.record(self.db, self.inc)
        journal.capture(self.db, self.inc)
        body = json.loads(self.db.execute('SELECT body FROM backend_outbox ORDER BY rowid DESC').fetchone()[0])
        self.assertEqual(body['evidence_expectation'], 'unavailable'); validate('IncidentSnapshot', body)
        self.assertEqual(self.db.execute('SELECT count(*) FROM backend_evidence').fetchone()[0], 0)
    def test_incident_and_journal_roll_back_together(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = service.Store(str(Path(tmp) / 'engine.db'))
            with patch.object(service.journal, 'record', side_effect=RuntimeError('disk failure')):
                with self.assertRaises(RuntimeError): store.save(self.inc)
            self.assertFalse(store.db.in_transaction)
            self.assertEqual(store.db.execute('SELECT count(*) FROM incidents').fetchone()[0], 0)
            store.db.close()
    def test_archive_is_bounded_and_labels_nearest(self):
        archive = FrameArchive(max_bytes=8, ttl=8, max_frames=3)
        archive.add(1, 10, b'1234'); archive.add(2, 11, b'5678'); archive.add(3, 12, b'abcd')
        self.assertEqual(archive.bytes, 8)
        frame, quality = archive.select(2, 11, 12)
        self.assertEqual(quality, 'exact_frame'); self.assertEqual(frame[0], 2)
        self.assertEqual(archive.select(1, 10, 12)[1], 'nearest_frame')
        self.assertEqual(archive.select(2, 11, 100), (None, None))
    def test_unknown_heartbeat_and_persistent_revision(self):
        b = Bridge(self.db, 'http://127.0.0.1:1', 'fixture', test_http=True)
        body = b.heartbeat({}, {}, time.time()); validate('Heartbeat', body)
        self.assertTrue(all(c['connectivity'] == 'unknown' for c in body['cameras']))
        b2 = Bridge(self.db, 'http://127.0.0.1:1', 'fixture', test_http=True)
        self.assertEqual(b2.heartbeat({}, {}, time.time())['status_revision'], body['status_revision'] + 1)
    def test_rejects_remote_http_redirect_origins_and_fake_hosts(self):
        for bad in ['http://example.com', 'https://user:pass@example.com', 'https://example.com/path',
                    'https://api.example.invalid', 'https://example.com?token=x']:
            with self.assertRaises(ValueError): validate_base(bad, True)

class WireTests(unittest.IsolatedAsyncioTestCase):
    async def test_lost_ack_restart_duplicate_and_exact_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / 'engine.db')
            db = sqlite3.connect(path); journal.setup(db)
            inc = incident(time.time()-1)
            uid = journal.record(db, inc); db.commit()
            out = BytesIO(); Image.new('RGB', (32,32), (90,70,40)).save(out, format='JPEG')
            jpeg = out.getvalue()
            journal.capture(db, inc, jpeg, inc['opened'], 42, 'exact_frame')
            bodies, evidence, received = [], [], {}
            lose_first_ack = [True]
            async def ingest(request):
                self.assertEqual(request.headers['Authorization'], 'Bearer fixture-gateway')
                raw = await request.read(); value = json.loads(raw); validate('IncidentSnapshot', value)
                bodies.append(raw); duplicate = value['event_id'] in received
                received[value['event_id']] = value
                if lose_first_ack[0]:
                    lose_first_ack[0] = False
                    return web.Response(status=503)
                ack = dict(event_id=value['event_id'], incident_id='00000000-0000-4000-8000-000000000005',
                           duplicate=duplicate, applied=not duplicate, current_source_revision=value['source_revision'],
                           received_at=journal.utc(time.time()))
                validate('IngestAck', ack); return web.json_response(ack)
            async def upload(request):
                self.assertEqual(request.match_info['uid'], uid)
                data = await request.post()
                blob = data['file'].file.read()
                self.assertEqual(blob, jpeg)
                self.assertEqual(data['sha256'], hashlib.sha256(blob).hexdigest())
                self.assertEqual(data['match_quality'], 'exact_frame')
                evidence.append(data['evidence_id'])
                value = dict(id=data['evidence_id'], captured_at=data['captured_at'], received_at=journal.utc(time.time()),
                             content_type='image/jpeg',size_bytes=len(blob),sha256=data['sha256'],
                             content_path='/api/v1/evidence/'+data['evidence_id']+'/content',
                             match_quality=data['match_quality'],source_frame_seq=int(data['source_frame_seq']))
                validate('Evidence', value)
                return web.json_response(value)
            app = web.Application(); app.router.add_post('/edge/v1/incidents', ingest)
            app.router.add_post('/edge/v1/incidents/{uid}/evidence', upload)
            async with TestServer(app) as server, aiohttp.ClientSession() as http:
                base = str(server.make_url('')).rstrip('/')
                bridge = Bridge(db, base, 'fixture-gateway', test_http=True)
                await bridge.drain_incidents(http)
                self.assertEqual(db.execute('SELECT state FROM backend_outbox').fetchone()[0], 'queued')
                db.close()
                db = sqlite3.connect(path)
                bridge = Bridge(db, base, 'fixture-gateway', test_http=True)
                db.execute('UPDATE backend_outbox SET next_at=0'); db.commit()
                await bridge.drain_incidents(http); await bridge.drain_evidence(http)
                self.assertEqual(bodies[0], bodies[1])
                self.assertEqual(len(received), 1); self.assertEqual(len(evidence), 1)
                self.assertEqual(db.execute('SELECT state FROM backend_evidence').fetchone()[0], 'sent')
                await bridge.drain_evidence(http); self.assertEqual(len(evidence), 1)
            db.close()
    async def test_engine_copies_complete_chunked_jpeg_before_upload(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = service.Store(str(Path(tmp)/'engine.db')); inc = incident(time.time()-1); store.save(inc)
            inc.update(source_width=640, source_height=480, source_objects=[],
                       evidence_people=[{'id':1,'box':[100,50,300,440],'conf':.9,'missing':['helmet']}])
            out=BytesIO(); Image.effect_noise((640,480), 60).convert('RGB').save(out, format='JPEG', quality=95)
            jpeg = out.getvalue()
            self.assertGreater(len(jpeg),65536)
            async def frame(request):
                response = web.StreamResponse(headers={'Content-Type':'image/jpeg',
                    'X-Frame-Received-At':str(inc['opened']), 'X-Source-Frame-Seq':'42', 'X-Match-Quality':'exact_frame'})
                await response.prepare(request)
                for n in range(0,len(jpeg),4096): await response.write(jpeg[n:n+4096])
                await response.write_eof(); return response
            app=web.Application(); app.router.add_get('/api/evidence/cam-3',frame)
            svc=object.__new__(service.Service); svc.store=store
            async with TestServer(app) as server, aiohttp.ClientSession() as http:
                with patch.object(service,'RELAY',str(server.make_url('')).rstrip('/')):
                    await svc.capture_evidence(http,inc)
            saved=store.db.execute('SELECT jpeg,quality FROM backend_evidence').fetchone()
            self.assertIsNotNone(saved); self.assertEqual(saved[1],'exact_frame')
            original=store.db.execute('SELECT original_jpeg FROM backend_evidence_audit').fetchone()
            self.assertEqual(original[0],jpeg)  # every chunk preserved before annotation
            self.assertEqual(Image.open(BytesIO(saved[0])).getexif()[270], 'SafeGuard annotated evidence v1')
            store.db.close()
    async def test_interrupted_evidence_does_not_stop_engine(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=service.Store(str(Path(tmp)/'engine.db'));inc=incident(time.time()-1);store.save(inc)
            async def interrupted(request):
                response=web.StreamResponse(headers={'Content-Type':'image/jpeg','Content-Length':'1000'})
                await response.prepare(request)
                await response.write(bytes((255,216))+b'incomplete')
                request.transport.close()
                return response
            app=web.Application();app.router.add_get('/api/evidence/cam-3',interrupted)
            svc=object.__new__(service.Service);svc.store=store
            async with TestServer(app) as server,aiohttp.ClientSession() as http:
                with patch.object(service,'RELAY',str(server.make_url('')).rstrip('/')):
                    await svc.capture_evidence(http,inc)
            self.assertEqual(store.db.execute('SELECT count(*) FROM backend_evidence').fetchone()[0],0)
            latest=json.loads(store.db.execute('SELECT body FROM backend_outbox ORDER BY rowid DESC').fetchone()[0])
            self.assertEqual(latest['evidence_expectation'],'unavailable')
            store.db.close()
    async def test_validation_errors_are_parked_not_deleted(self):
        db=sqlite3.connect(':memory:');journal.setup(db);journal.record(db,incident(time.time()-1));db.commit()
        async def invalid(request):
            return web.json_response({'error':{'code':'UNKNOWN_CAMERA'}},status=409)
        app=web.Application();app.router.add_post('/edge/v1/incidents',invalid)
        async with TestServer(app) as server,aiohttp.ClientSession() as http:
            await Bridge(db,str(server.make_url('')).rstrip('/'),'fixture',test_http=True).drain_incidents(http)
        self.assertEqual(db.execute('SELECT state,error FROM backend_outbox').fetchone(),('parked','UNKNOWN_CAMERA'))
        db.close()

if __name__=='__main__': unittest.main()

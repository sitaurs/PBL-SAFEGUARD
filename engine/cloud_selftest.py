"""Offline migration regressions. No real node, backend, storage or WhatsApp."""
import asyncio
from io import BytesIO
import json
import os
from pathlib import Path
import struct
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

from PIL import Image

TMP = tempfile.TemporaryDirectory()
os.environ.update(ENGINE_DB=str(Path(TMP.name)/'engine.db'),
                  ENGINE_PIPELINE=str(Path(TMP.name)/'pipeline.json'),
                  ENGINE_GATEWAY_ID='test-gateway', SBX_ADMIN_TOKEN='test-only')
import sbx_service
import core
from gateway_agent import Agent


def frame(seq=1, age=0):
    t = time.time() - age
    meta = dict(type='frame', camera='cam-3', source='sbx', seq=seq, received_at_ms=int(t*1000),
                source_received_at=t, w=640, h=480, objects=[['person', .95, 150, 50, 400, 450]], profile='pbl')
    b=BytesIO();Image.new('RGB',(640,480)).save(b,format='JPEG')
    data=json.dumps(meta).encode()
    return meta, struct.pack('<I',len(data))+data+b.getvalue()


class CloudTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.cloud = sbx_service.Cloud()
        self.cloud.gateway = AsyncMock()
        self.cloud.gateway.closed = False
        self.cloud.gateway_at = time.time()
        self.cloud.active = True

    def tearDown(self):
        self.cloud.store.db.close()

    def test_fresh_frames_match_existing_core_and_duplicate_is_ignored(self):
        meta, packet = frame()
        self.cloud.feed('cam-3', packet)
        expected=core.CameraEngine('cam-3', {})
        expected.feed(dict(type='result',seq=1,t_in=meta['source_received_at'],t_recv=time.time(),
                           w=640,h=480,objects=meta['objects'],profile='pbl'))
        ce=self.cloud.cams['cam-3']
        self.assertEqual(ce.counts,expected.counts)
        self.assertEqual(ce.view,expected.view)
        self.cloud.feed('cam-3',packet)
        self.assertEqual(ce.counts['results'],1)

    def test_stale_frames_and_disconnected_gateway_cannot_open_incidents(self):
        self.cloud.feed('cam-3',frame(age=6)[1])
        self.assertNotIn('cam-3',self.cloud.cams)
        self.cloud.gateway_at=time.time()-11
        self.cloud.feed('cam-3',frame()[1])
        self.assertNotIn('cam-3',self.cloud.cams)

    def test_config_version_preserved_and_clock_mismatch_rejected(self):
        d=dict(type='snapshot', pipeline={'version':23,'global':{'alarm':{'remind_s':31}}},
               stats={'cameras':[]},at=time.time(),active=True)
        self.cloud.snapshot(d)
        self.assertEqual(self.cloud.cfg_for('cam-3')['alarm']['remind_s'],31)
        d['at']-=20
        with self.assertRaises(ValueError):self.cloud.snapshot(d)

    async def test_commands_created_during_gateway_wait_are_preserved(self):
        ce=self.cloud.camera('cam-3');now=time.time()
        first=dict(cam='cam-3',incident='test-incident',action='stop',cycle=1,first=now,next=now)
        second=dict(cam='cam-3',incident='test-incident',action='stop',first=now,next=now)
        ce.outbox=[first]
        async def reply(data):
            ce.outbox.append(second)
            self.cloud.pending[data['id']].set_result({'sent':True,'message':{'id':'node-ack-1'}})
        self.cloud.gateway.send_json.side_effect=reply
        await self.cloud.flush(None,ce,now)
        self.assertEqual(ce.outbox,[first,second])
        status=self.cloud.store.db.execute('SELECT status FROM cloud_commands WHERE id=?',
                                           (self.cloud.command_id(first),)).fetchone()[0]
        self.assertEqual(status,'sent')
        self.cloud.snapshot(dict(pipeline={'version':23,'global':{}},stats={'cameras':[]},at=time.time(),
            nodes={'node':{'acks':[{'id':'node-ack-1','ok':True}]}},active=True))
        self.assertTrue(next(iter(self.cloud.commands.values()))['node_ack']['ok'])
        self.cloud.gateway.send_json.reset_mock()
        ce.outbox=[first]
        await self.cloud.flush(None,ce,time.time())
        self.assertEqual(ce.outbox,[])
        self.cloud.gateway.send_json.assert_not_called()

    async def test_expired_alarm_never_reaches_gateway(self):
        ce=self.cloud.camera('cam-3');now=time.time()
        ce.outbox=[dict(cam='cam-3',incident='expired',action='stop',first=now-60,next=0)]
        await self.cloud.flush(None,ce,now)
        self.cloud.gateway.send_json.assert_not_called()

    async def test_agent_expired_command_never_reaches_node(self):
        agent=Agent();http=AsyncMock();ws=AsyncMock()
        await agent.command(http,ws,dict(id='expired',camera='cam-3',expires_at=time.time()-1,body={'action':'start'}))
        http.post.assert_not_called()
        self.assertFalse(ws.send_json.call_args[0][0]['sent'])

    async def test_full_temporal_decision_and_exact_evidence_match_existing_engine(self):
        expected = core.CameraEngine('cam-3', self.cloud.cfg_for('cam-3'))
        started = time.time()
        for seq in range(1, 121):
            t = started + seq * .1
            self.cloud.gateway_at = t
            with patch('sbx_service.time.time', return_value=t):
                meta, packet = frame(seq)
                self.cloud.feed('cam-3', packet)
                expected.feed(dict(type='result',seq=seq,t_in=t,t_recv=t,w=640,h=480,
                                   objects=meta['objects'],profile='pbl'))
            if expected.incident:
                break
        ce = self.cloud.cams['cam-3']
        self.assertIsNotNone(expected.incident)
        self.assertEqual(ce.incident, expected.incident)
        self.assertEqual(ce.outbox, expected.outbox)
        self.cloud.store.save(ce.incident)
        await self.cloud.capture_evidence(None, ce.incident)
        row = self.cloud.store.db.execute('SELECT quality,jpeg FROM backend_evidence ORDER BY rowid DESC LIMIT 1').fetchone()
        self.assertEqual(row[0], 'exact_frame')
        with Image.open(BytesIO(row[1])) as im:
            self.assertEqual(im.size, (640,480))
            self.assertEqual(im.getexif().get(270), 'SafeGuard annotated evidence v1')


if __name__=='__main__':
    unittest.main()

"""Loopback regression tests for global buzzer silence; never contact real nodes/cloud."""
import asyncio
from collections import deque
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestClient, TestServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'relay'))
import relay
from alarm_mode import AlarmMode
import app as sgsm
from store import Store

class FakeSocket:
    closed = False
    def __init__(self): self.messages = []
    async def send_str(self, text): self.messages.append(json.loads(text))

class Nodes:
    def find(self, node): return 'AA:BB:CC:DD:EE:FF' if node in ('cam-2','AA:BB:CC:DD:EE:FF') else None
    def on_hello(self, mac, msg): return None

def link():
    return SimpleNamespace(id='cam-2', mac='AA:BB:CC:DD:EE:FF', proto=2,
        ws=FakeSocket(), dup=False, infer=None, publisher=None, peer='fixture',
        from_camera=lambda text: None, acks=deque())

class ModeTests(unittest.TestCase):
    def test_saved_mode_survives_restart_and_invalid_state_is_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'mode.json';m=AlarmMode(p);self.assertFalse(m.silent)
            m.save(True);self.assertTrue(AlarmMode(p).silent)
            if os.name=='posix':self.assertEqual(p.stat().st_mode & 0o777,0o600)
            for invalid in ['{corrupt', '[]', '{"silent":"false"}']:
                p.write_text(invalid);self.assertTrue(AlarmMode(p).silent)

class HttpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.mode=AlarmMode(Path(self.tmp.name)/'mode.json')
        self.node=link();self.stats=SimpleNamespace(links=[self.node])
        r=web.Application();r['alarm_mode']=self.mode;r['alarm_mode_lock']=asyncio.Lock();r['stats']=self.stats;r['nodes']=Nodes()
        r.router.add_get('/api/alarms/mode',relay.api_alarm_mode);r.router.add_post('/api/alarms/mode',relay.api_alarm_mode)
        r.router.add_post('/api/nodes/{node}/{what}',relay.api_node_post)
        self.relay=TestClient(TestServer(r));await self.relay.start_server()
        self.store=Store(str(Path(self.tmp.name)/'sgsm.db'))
        self.store.set_user('fixture-op','fixture-password-123','operator')
        token,self.csrf=self.store.new_session('fixture-op','127.0.0.1');self.cookie='sgsm='+token
        s=web.Application(middlewares=[sgsm.guard]);s['store']=self.store;s['http']=ClientSession()
        s.router.add_get('/api/alarms/mode',sgsm.alarm_mode);s.router.add_post('/api/alarms/mode',sgsm.alarm_mode)
        self.front=TestClient(TestServer(s));await self.front.start_server()
        self.patch=patch.object(sgsm,'RELAY',str(self.relay.make_url('')).rstrip('/'));self.patch.start()

    async def asyncTearDown(self):
        self.patch.stop();await self.front.app['http'].close();await self.front.close();await self.relay.close()
        self.store.db.close();self.tmp.cleanup()

    async def test_enable_stops_current_alarm_and_future_starts_become_real_stops(self):
        r=await self.relay.post('/api/alarms/mode',json={'silent':True});self.assertEqual(r.status,200)
        self.assertEqual((await r.json())['stop_sent'],['cam-2'])
        self.assertEqual(self.node.ws.messages[-1]['action'],'stop')
        r=await self.relay.post('/api/nodes/cam-2/alarm',json={'action':'start','incident':'fixture-incident','cycle':1})
        d=await r.json();self.assertTrue(d['sent']);self.assertTrue(d['suppressed'])
        self.assertEqual(d['message']['action'],'stop');self.assertEqual(self.node.ws.messages[-1]['id'],d['message']['id'])
        self.assertFalse(any(x['action']=='start' for x in self.node.ws.messages))

    async def test_disable_does_not_replay_but_new_alarm_can_pass(self):
        await self.relay.post('/api/alarms/mode',json={'silent':True});count=len(self.node.ws.messages)
        r=await self.relay.post('/api/alarms/mode',json={'silent':False});self.assertEqual(r.status,200)
        self.assertEqual(len(self.node.ws.messages),count)
        r=await self.relay.post('/api/nodes/cam-2/alarm',json={'action':'start','incident':'fixture-new','cycle':1})
        self.assertFalse((await r.json())['suppressed']);self.assertEqual(self.node.ws.messages[-1]['action'],'start')

    async def test_unknown_nodes_and_invalid_mode_cannot_change_state(self):
        for body in [{'silent':'false'},{'silent':1},{}, {'silent':True,'extra':1}]:
            r=await self.relay.post('/api/alarms/mode',json=body);self.assertEqual(r.status,400)
        self.assertFalse(self.mode.silent)
        r=await self.relay.post('/api/nodes/unknown/alarm',json={'action':'start'});self.assertEqual(r.status,404)

    async def test_silent_reconnecting_node_receives_stop(self):
        self.mode.save(True)
        await relay.node_text(self.relay.app,self.node,json.dumps({'type':'hello','proto':2,'id':'cam-2','mac':self.node.mac}))
        self.assertTrue(any(x.get('action')=='stop' for x in self.node.ws.messages))

    async def test_sgsm_requires_login_and_csrf_and_audits_operator_change(self):
        r=await self.front.post('/api/alarms/mode',json={'silent':True});self.assertEqual(r.status,401)
        r=await self.front.post('/api/alarms/mode',json={'silent':True},headers={'Cookie':self.cookie});self.assertEqual(r.status,403)
        self.assertFalse(self.mode.silent)
        r=await self.front.post('/api/alarms/mode',json={'silent':True},headers={'Cookie':self.cookie,'X-CSRF':self.csrf})
        self.assertEqual(r.status,200);self.assertTrue((await r.json())['silent'])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM audit WHERE action='alarm.silent'").fetchone()[0],1)

    async def test_save_failure_does_not_claim_success_or_stop_nodes(self):
        with patch.object(self.mode,'save',side_effect=OSError('fixture failure')):
            r=await self.relay.post('/api/alarms/mode',json={'silent':True});self.assertEqual(r.status,503)
        self.assertFalse(self.mode.silent);self.assertEqual(self.node.ws.messages,[])

    async def test_sgsm_unreachable_gateway_is_not_reported_as_silent_off(self):
        with patch.object(sgsm, 'relay_get', side_effect=OSError('fixture offline')):
            r=await self.front.get('/api/alarms/mode',headers={'Cookie':self.cookie})
            self.assertEqual(r.status,502)

if __name__=='__main__': unittest.main()

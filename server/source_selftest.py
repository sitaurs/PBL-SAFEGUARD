"""Frame provenance, scoped live delivery and exact-frame retrieval without loading models."""
import json
import struct
import time
import unittest
from aiohttp.test_utils import TestClient, TestServer
import app as stream

class SourceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.old=stream.ADMIN_TOKEN;stream.ADMIN_TOKEN='test-only'
        app=stream.make_app();app.on_startup.clear()
        self.hub=app['hub'];self.client=TestClient(TestServer(app));await self.client.start_server()
        self.cam=stream.Camera('cam-1',{});self.hub.cameras['cam-1']=self.cam
        self.at=time.time();self.packet=self.put(self.cam,42)
    def put(self,cam,seq):
        meta=json.dumps({'camera':cam.id,'seq':seq,'source':'sbx','source_received_at':self.at}).encode()
        packet=struct.pack('<I',len(meta))+meta+b'\xff\xd8jpeg\xff\xd9'
        cam.archive.append((seq,self.at,time.monotonic(),packet));cam.last_packet=packet
        return packet
    async def asyncTearDown(self):
        await self.client.close();stream.ADMIN_TOKEN=self.old
    async def test_exact_frame_requires_auth_seq_and_arrival(self):
        url='/api/admin/frame/cam-1?seq=42&at='+str(self.at)
        self.assertEqual((await self.client.get(url)).status,401)
        h={'Authorization':'Bearer test-only'}
        r=await self.client.get(url,headers=h);self.assertEqual(r.status,200);self.assertEqual(await r.read(),self.packet)
        self.assertEqual((await self.client.get('/api/admin/frame/cam-1?seq=43&at='+str(self.at),headers=h)).status,404)
        self.assertEqual((await self.client.get('/api/admin/frame/cam-1?seq=42&at='+str(self.at+1),headers=h)).status,404)
    async def test_live_scoped_and_ack_bounded(self):
        other=stream.Camera('cam-2',{});self.hub.cameras['cam-2']=other;self.put(other,99)
        ws=await self.client.ws_connect('/api/admin/live/cam-1',headers={'Authorization':'Bearer test-only'})
        self.assertEqual((await ws.receive(timeout=1)).data,self.packet)
        viewer=next(iter(self.hub.viewers));viewer.push('cam-2',b'not allowed');self.assertNotIn('cam-2',viewer.frames)
        next_packet=self.put(self.cam,43);viewer.push('cam-1',next_packet)
        self.assertEqual(viewer.awaiting['cam-1'],42)
        await ws.send_json({'type':'frame_ack','camera':'cam-1','seq':42})
        self.assertEqual((await ws.receive(timeout=1)).data,next_packet)
        await ws.close()

if __name__=='__main__':unittest.main()

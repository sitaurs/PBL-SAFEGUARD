import asyncio
import unittest
import pytest
from conftest import idem
from sqlalchemy import select
from safeguard import models as m
from safeguard.config import get_settings
from safeguard.live_flow import LiveWindow


def test_camera_enabled_filter_excludes_archived_registry(w, client):
    old = w.post('/api/v1/admin/cameras', {'gateway_id': w.gw_id, 'source_camera_id': 'cam-old',
        'name': 'Arsip', 'area_id': w.area_a}).json()
    # Existing contract defaults enabled=True unless explicitly patched.
    assert client.patch('/api/v1/admin/cameras/'+old['id'], json={'enabled': False}, headers=w.h(w.admin, **idem())).status_code==200
    data=client.get('/api/v1/cameras?enabled=true',headers=w.h(w.admin)).json()['data']
    assert old['id'] not in {c['id'] for c in data}
    assert w.cam_a['id'] in {c['id'] for c in data}
    data=client.get('/api/v1/cameras?enabled=false',headers=w.h(w.admin)).json()['data']
    assert old['id'] in {c['id'] for c in data}
    assert client.get('/api/v1/cameras?enabled=true',headers=w.h(w.viewer_a)).json()['data'][0]['area_id']==w.area_a


def test_media_discovery_is_scoped_and_video_disabled(client,w):
    settings=get_settings();old=settings.video_enabled;settings.video_enabled=False
    try:
        assert client.get('/api/v1/cameras/'+w.cam_a['id']+'/media').status_code==401
        assert client.get('/api/v1/cameras/'+w.cam_b['id']+'/media',headers=w.h(w.viewer_a)).status_code==404
        r=client.get('/api/v1/cameras/'+w.cam_a['id']+'/media',headers=w.h(w.viewer_a))
        assert r.status_code==200 and r.json()['preferred']=='websocket'
        assert r.json()['video_available'] is False
        settings.video_enabled=True
        active=client.get('/api/v1/cameras/'+w.cam_a['id']+'/media',headers=w.h(w.viewer_a))
        assert active.status_code==200 and active.json()['preferred']=='h264'
        settings.video_enabled=False
        assert client.get('/api/v1/cameras/'+w.cam_a['id']+'/video.ts',headers=w.h(w.admin)).status_code==503
    finally:settings.video_enabled=old


class FlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_sender_window_latest_frame_and_ack_validation(self):
        flow=LiveWindow(2);sent=[]
        async def send(packet):sent.append(packet)
        task=asyncio.create_task(flow.run(send))
        try:
            flow.offer(1,b'one');await asyncio.sleep(.01)
            flow.offer(2,b'two');await asyncio.sleep(.01)
            flow.offer(3,b'old');flow.offer(4,b'latest');await asyncio.sleep(.01)
            self.assertEqual(sent,[b'one',b'two'])
            flow.acknowledge(999);self.assertEqual(len(flow.awaiting),2)
            flow.acknowledge(2);await asyncio.sleep(.01)
            self.assertEqual(sent,[b'one',b'two',b'latest'])
            self.assertLessEqual(len(flow.awaiting),2)
        finally:task.cancel();await asyncio.gather(task,return_exceptions=True)


@unittest.skipUnless(__import__('shutil').which('ffmpeg'), 'Optional FFmpeg encoder is unavailable')
class VideoEncodingTests(unittest.IsolatedAsyncioTestCase):
    async def test_encoder_produces_real_transport_stream_and_stops(self):
        import io, time
        from PIL import Image
        from types import SimpleNamespace
        from unittest.mock import patch
        from safeguard.video import VideoStream
        image=io.BytesIO();Image.new('RGB',(64,48),(40,70,30)).save(image,format='JPEG');jpeg=image.getvalue()
        stream=VideoStream('cam-test')
        async def source():
            for seq in range(25):
                stream.latest=({'camera':'cam-test','seq':seq,'w':64,'h':48,
                    'received_at_ms':time.time()*1000,'objects':[]},jpeg)
                stream.changed.set();await asyncio.sleep(.08)
            await asyncio.Event().wait()
        stream.source=source
        with patch('safeguard.video.get_settings',return_value=SimpleNamespace(video_fps=15,video_threads=1)):
            queue=stream.attach()
            try:
                await asyncio.wait_for(stream.ready.wait(),5)
                self.assertIsNone(stream.error)
                chunks=[]
                for _ in range(5):
                    chunk=await asyncio.wait_for(queue.get(),3)
                    self.assertIsNotNone(chunk);chunks.append(chunk)
                data=b''.join(chunks)
                self.assertGreaterEqual(stream.input_frames,5)
                self.assertGreater(len(data),188)
                self.assertEqual(len(data)%188,0)
                self.assertTrue(all(data[i]==0x47 for i in range(0,len(data),188)))
            finally:await stream.close()
            self.assertIsNotNone(stream.process.returncode)


class VideoAuthorizationFlowTests(unittest.IsolatedAsyncioTestCase):
    async def test_slow_reauthorization_does_not_stall_video_chunks(self):
        import time, uuid, threading
        from types import SimpleNamespace
        from unittest.mock import patch
        from safeguard import routes_media
        original_sleep=asyncio.sleep
        check_started=threading.Event();calls=[]
        def authorize(*args):
            calls.append(1)
            if len(calls)>1:check_started.set();time.sleep(.3)
            return 'cam-test'
        async def sleep(delay):await original_sleep(.025 if delay==10 else delay)
        class Stream:
            def __init__(self):
                self.ready=asyncio.Event();self.ready.set();self.error=None;self.q=asyncio.Queue(maxsize=12);self.detached=False
            def attach(self):return self.q
            def detach(self,q):self.detached=True
        stream=Stream()
        async def disconnected():return False
        request=SimpleNamespace(scope={},is_disconnected=disconnected)
        async def produce():
            for _ in range(60):
                await original_sleep(.005);stream.q.put_nowait(b'ts-packet')
        with patch.object(routes_media,'authorize',authorize),patch.object(routes_media.video,'get',return_value=stream),patch.object(routes_media,'get_settings',return_value=SimpleNamespace(video_enabled=True)),patch.object(routes_media.asyncio,'sleep',sleep):
            response=await routes_media.live_video(uuid.uuid4(),request)
            producer=asyncio.create_task(produce());start=time.monotonic()
            try:
                for _ in range(30):self.assertEqual(await anext(response.body_iterator),b'ts-packet')
                self.assertTrue(check_started.is_set())
                self.assertLess(time.monotonic()-start,.4)
            finally:
                await response.body_iterator.aclose();producer.cancel();await asyncio.gather(producer,return_exceptions=True)
            self.assertTrue(stream.detached)

    async def test_asgi_cancellation_detaches_before_cleanup_await(self):
        import uuid, anyio
        from types import SimpleNamespace
        from unittest.mock import patch
        from safeguard import routes_media
        class Stream:
            def __init__(self):
                self.ready=asyncio.Event();self.ready.set();self.error=None
                self.q=asyncio.Queue();self.q.put_nowait(b'frame');self.detached=False
            def attach(self):return self.q
            def detach(self,q):self.detached=True
        stream=Stream()
        async def disconnected():return False
        with patch.object(routes_media,'authorize',return_value='cam-test'),patch.object(routes_media.video,'get',return_value=stream),patch.object(routes_media,'get_settings',return_value=SimpleNamespace(video_enabled=True)):
            response=await routes_media.live_video(uuid.uuid4(),SimpleNamespace(scope={},is_disconnected=disconnected))
            with anyio.CancelScope() as scope:
                async for chunk in response.body_iterator:
                    self.assertEqual(chunk,b'frame');scope.cancel()
            self.assertTrue(stream.detached)

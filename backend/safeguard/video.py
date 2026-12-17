"""On-demand H.264/MPEG-TS fanout. Bounded clients never stall inference.

Each camera has one encoder. A slow consumer is disconnected rather than
silently dropping dependent H.264 packets. New readers wait for the next IDR.
"""
import asyncio
import contextlib
import json
import shutil
import time
from collections import deque

import aiohttp

from . import inference
from .config import get_settings


class VideoStream:
    def __init__(self, camera):
        self.camera = camera
        self.clients = set()
        self.latest = None
        self.changed = asyncio.Event()
        self.ready = asyncio.Event()
        self.task = None
        self.process = None
        self.closed = False
        self.input_frames = 0
        self.output_bytes = 0
        self.started = time.monotonic()
        self.error = None
        self.events = deque(maxlen=300)
        self.idle_task = None

    def attach(self):
        if self.idle_task:
            self.idle_task.cancel()
            self.idle_task = None
        queue = asyncio.Queue(maxsize=12)
        self.clients.add(queue)
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.run())
        return queue

    def detach(self, queue):
        self.clients.discard(queue)
        self.schedule_idle()

    def schedule_idle(self):
        if not self.clients and not self.closed and (self.idle_task is None or self.idle_task.done()):
            self.idle_task = asyncio.create_task(self.stop_when_idle())

    async def stop_when_idle(self):
        await asyncio.sleep(10)
        if not self.clients:
            await self.close()

    async def close(self):
        self.closed = True
        if self.task and self.task is not asyncio.current_task():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        if streams.get(self.camera) is self:
            streams.pop(self.camera, None)

    async def run(self):
        tasks = []
        try:
            exe = shutil.which('ffmpeg')
            if not exe:
                with contextlib.suppress(ImportError):
                    import imageio_ffmpeg
                    exe = imageio_ffmpeg.get_ffmpeg_exe()
            if not exe:
                raise RuntimeError('Video encoder unavailable')
            settings = get_settings()
            fps = max(5, min(20, settings.video_fps))
            self.process = await asyncio.create_subprocess_exec(
                exe, '-hide_banner', '-loglevel', 'error',
                '-f', 'image2pipe', '-vcodec', 'mjpeg', '-framerate', str(fps),
                '-use_wallclock_as_timestamps', '1', '-analyzeduration', '0',
                '-probesize', '32', '-fpsprobesize', '0', '-i', 'pipe:0', '-an',
                '-c:v', 'libx264', '-preset', 'ultrafast', '-tune', 'zerolatency',
                '-pix_fmt', 'yuv420p', '-bf', '0', '-g', '6',
                '-keyint_min', '6', '-sc_threshold', '0',
                '-x264-params', 'repeat-headers=1:aud=1',
                '-threads', str(max(1, min(4, settings.video_threads))),
                '-b:v', '1000k', '-maxrate', '1500k', '-bufsize', '200k',
                '-fps_mode', 'passthrough', '-copyts',
                '-f', 'mpegts', '-mpegts_copyts', '1',
                '-mpegts_flags', '+resend_headers+pat_pmt_at_frames',
                '-omit_video_pes_length', '0', '-muxdelay', '0',
                '-flush_packets', '1', 'pipe:1',
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE)
            tasks = [asyncio.create_task(f()) for f in (self.source, self.encode, self.broadcast, self.drain_errors)]
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.error = type(error).__name__
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if self.process:
                with contextlib.suppress(ProcessLookupError):
                    self.process.terminate()
                try:
                    await asyncio.wait_for(self.process.wait(), 3)
                except asyncio.TimeoutError:
                    self.process.kill()
                    await self.process.wait()
            for queue in list(self.clients):
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(None)
            self.ready.set()

    async def drain_errors(self):
        while await self.process.stderr.read(4096):
            pass

    async def source(self):
        base, headers = inference.source()
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None, connect=5)) as http:
            async with http.ws_connect(base + '/api/admin/live/' + self.camera,
                    headers=headers, heartbeat=15, compress=0, max_msg_size=inference.MAX_PACKET) as ws:
                async for message in ws:
                    if message.type != aiohttp.WSMsgType.BINARY:
                        if message.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            break
                        continue
                    meta, jpeg = inference.unpack(message.data, self.camera)
                    self.latest = (meta, jpeg)
                    self.changed.set()
                    await ws.send_json({'type': 'frame_ack', 'camera': self.camera, 'seq': meta['seq']})

    async def encode(self):
        while True:
            await asyncio.wait_for(self.changed.wait(), 5)
            self.changed.clear()
            meta, jpeg = self.latest
            if time.time() * 1000 - meta['received_at_ms'] > 1500:
                continue
            rendered = await asyncio.to_thread(inference.annotate, meta, jpeg)
            self.process.stdin.write(rendered)
            await asyncio.wait_for(self.process.stdin.drain(), 2)
            self.input_frames += 1
            self.events.append((time.monotonic(), meta['seq']))

    async def broadcast(self):
        rest = b''
        while True:
            data = await self.process.stdout.read(188 * 32)
            if not data:
                break
            rest += data
            size = len(rest) // 188 * 188
            if not size:
                continue
            chunk, rest = rest[:size], rest[size:]
            self.output_bytes += len(chunk)
            self.ready.set()
            for queue in list(self.clients):
                try:
                    queue.put_nowait(chunk)
                except asyncio.QueueFull:
                    self.clients.discard(queue)
                    while not queue.empty():
                        queue.get_nowait()
                    queue.put_nowait(None)
            self.schedule_idle()

    def stats(self):
        now = time.monotonic()
        recent = [t for t, _ in self.events if now - t <= 10]
        return {'camera': self.camera, 'subscribers': len(self.clients),
                'input_frames': self.input_frames, 'output_bytes': self.output_bytes,
                'source_fps': round((len(recent)-1)/(recent[-1]-recent[0]), 2) if len(recent)>1 else 0,
                'error': self.error}


streams = {}


def get(camera):
    stream = streams.get(camera)
    if stream is None or stream.closed or (stream.task is not None and stream.task.done()):
        stream = streams[camera] = VideoStream(camera)
    return stream

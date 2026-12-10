"""Regression: a slow browser must not receive an ever-growing queue of JPEGs."""
import asyncio
import json
import struct
import unittest

from app import Viewer


def packet(camera, seq):
    meta = json.dumps({'camera': camera, 'seq': seq}).encode()
    return struct.pack('<I', len(meta)) + meta + b'jpeg'


class Socket:
    closed = False

    def __init__(self):
        self.sent, self.status = [], []

    async def send_bytes(self, data):
        size = struct.unpack_from('<I', data)[0]
        self.sent.append(json.loads(data[4:4+size]))

    async def send_str(self, text):
        self.status.append(text)


class ViewerTests(unittest.IsolatedAsyncioTestCase):
    async def start_viewer(self, ack=True):
        ws = Socket()
        viewer = Viewer(ws, require_ack=ack)
        task = asyncio.create_task(viewer.run())
        async def cleanup():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.addAsyncCleanup(cleanup)
        return viewer, ws

    async def test_slow_camera_waits_for_paint_ack_and_jumps_to_latest(self):
        viewer, ws = await self.start_viewer()
        viewer.push('cam-2', packet('cam-2', 1))
        await asyncio.sleep(0)
        for seq in range(2, 1001):
            viewer.push('cam-2', packet('cam-2', seq))
        viewer.push_status('fresh-status')
        await asyncio.sleep(0)
        self.assertEqual([p['seq'] for p in ws.sent], [1])
        self.assertEqual(len(viewer.frames), 1)
        self.assertEqual(ws.status, ['fresh-status'])
        viewer.acknowledge('cam-2', 1)
        await asyncio.sleep(0)
        self.assertEqual([p['seq'] for p in ws.sent], [1, 1000])

    async def test_ack_is_correlated_and_other_cameras_are_not_blocked(self):
        viewer, ws = await self.start_viewer()
        viewer.push('cam-2', packet('cam-2', 1))
        await asyncio.sleep(0)
        viewer.push('cam-2', packet('cam-2', 2))
        viewer.push('cam-3', packet('cam-3', 50))
        viewer.acknowledge('cam-2', 999)
        viewer.acknowledge('cam-2', True)
        viewer.acknowledge([], 1)
        await asyncio.sleep(0)
        self.assertEqual([(p['camera'], p['seq']) for p in ws.sent], [('cam-2', 1), ('cam-3', 50)])
        viewer.acknowledge('cam-2', 1)
        await asyncio.sleep(0)
        self.assertEqual(ws.sent[-1], {'camera': 'cam-2', 'seq': 2})
        viewer.acknowledge('cam-2', 1)
        self.assertEqual(viewer.awaiting['cam-2'], 2)

    async def test_legacy_viewer_can_still_receive_frames(self):
        viewer, ws = await self.start_viewer(ack=False)
        for seq in range(3):
            viewer.push('cam-2', packet('cam-2', seq))
            await asyncio.sleep(0)
        self.assertEqual([p['seq'] for p in ws.sent], [0, 1, 2])


if __name__ == '__main__':
    unittest.main()

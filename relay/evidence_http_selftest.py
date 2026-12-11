"""Evidence retrieval must preserve an HTTP body split over multiple network chunks."""
import asyncio
import json
import os
import struct
import time
import unittest
from unittest.mock import patch

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestClient, TestServer
import relay


class EvidenceHttpTests(unittest.IsolatedAsyncioTestCase):
    async def test_split_response_preserves_complete_jpeg(self):
        at = time.time()
        jpeg = b'\xff\xd8' + b'x' * 40000 + b'\xff\xd9'
        meta = json.dumps({'seq': 7, 'camera': 'cam-1', 'source_received_at': at}).encode()
        packet = struct.pack('<I', len(meta)) + meta + jpeg

        async def source(request):
            response = web.StreamResponse()
            await response.prepare(request)
            await response.write(packet[:8000])
            await asyncio.sleep(.05)
            await response.write(packet[8000:])
            await response.write_eof()
            return response

        upstream_app = web.Application()
        upstream_app.router.add_get('/api/admin/frame/cam-1', source)
        async with TestServer(upstream_app) as upstream, ClientSession() as session:
            app = web.Application()
            app['session'] = session
            app.router.add_get('/api/evidence/{camera}', relay.api_evidence_frame)
            async with TestClient(TestServer(app)) as client:
                with patch.dict(os.environ, {'EVIDENCE_SOURCE': 'sbx',
                        'SBX_URL': str(upstream.make_url('')).replace('http:', 'ws:'),
                        'SBX_ADMIN_TOKEN': 'test-only'}):
                    response = await client.get('/api/evidence/cam-1', params={'seq': 7, 'at': at})
                    self.assertEqual(response.status, 200)
                    self.assertEqual(await response.read(), jpeg)


if __name__ == '__main__':
    unittest.main()

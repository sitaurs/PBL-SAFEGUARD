"""Exercise the real relay JPEG cache and loopback-only preview endpoint."""
import asyncio
from types import SimpleNamespace
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import relay


async def main():
    link = relay.Link('camera')
    link.id, link.ws = 'cam-2', SimpleNamespace(closed=False)
    app = web.Application()
    app['stats'] = SimpleNamespace(links=[link])
    app.router.add_get('/api/preview/{camera}', relay.api_preview)
    async with TestClient(TestServer(app)) as client:
        response = await client.get('/api/preview/cam-2')
        assert response.status == 503
        jpeg = b'\xff\xd8jpeg-data\xff\xd9'
        header = b'FRM1' + bytes(12)
        link.frame(header + jpeg)
        response = await client.get('/api/preview/cam-2')
        assert response.status == 200 and await response.read() == jpeg
        assert response.headers['Content-Type'] == 'image/jpeg'
        response = await client.get('/api/preview/cam-2?raw=1')
        assert await response.read() == jpeg and response.headers['X-Frame-Processing'] == 'raw'
        etag = response.headers['ETag']
        assert float(response.headers['X-Frame-Age']) < 1
        link.frame(header + b'incomplete-jpeg')
        assert link.preview == jpeg
        link.preview_at -= 10
        response = await client.get('/api/preview/cam-2')
        assert float(response.headers['X-Frame-Age']) >= 10
        response = await client.get('/api/preview/cam-2', headers={'If-None-Match': response.headers['ETag']})
        assert response.status == 304
        link.frame(header + jpeg + b'\x00')
        response = await client.get('/api/preview/cam-2', headers={'If-None-Match': etag})
        assert response.status == 200 and link.preview.endswith(b'\x00')
        link.ws.closed = True
        response = await client.get('/api/preview/cam-2')
        assert response.status == 404
    try:
        relay.local_only(SimpleNamespace(remote='192.168.2.106'))
    except web.HTTPForbidden:
        pass
    else:
        raise AssertionError('preview must not be exposed directly to LAN')
    print('PASS relay: FRM1 stripping, latest JPEG, invalid input, freshness, ETag, disconnect, loopback guard')


asyncio.run(main())

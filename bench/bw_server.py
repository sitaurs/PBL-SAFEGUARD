#!/usr/bin/env python3
"""Throughput test server for the sandbox's published-port path (no YOLO).

  GET  /down?mb=50   streams N MB of zeros  -> sandbox outbound (to the client)
  POST /up           reads and discards     -> sandbox inbound  (from the client)
  GET  /ws           WebSocket sink: counts binary bytes, replies with totals

Run inside the sandbox on a spare port, publish it, measure, then unpublish.
"""
import os
import time

from aiohttp import WSMsgType, web

CHUNK = b'\0' * (256 * 1024)


async def down(request):
    total = int(float(request.query.get('mb', '50')) * 1024 * 1024)
    resp = web.StreamResponse(headers={'Content-Type': 'application/octet-stream',
                                       'Content-Length': str(total)})
    await resp.prepare(request)
    sent = 0
    while sent < total:
        part = CHUNK[:min(len(CHUNK), total - sent)]
        await resp.write(part)
        sent += len(part)
    await resp.write_eof()
    return resp


async def up(request):
    started, received = time.monotonic(), 0
    async for block in request.content.iter_chunked(256 * 1024):
        received += len(block)
    span = time.monotonic() - started
    return web.json_response({'bytes': received, 'seconds': round(span, 3),
                              'mbps': round(received * 8 / span / 1e6, 2) if span else None})


async def ws(request):
    sock = web.WebSocketResponse(max_msg_size=4 << 20)
    await sock.prepare(request)
    started, received = time.monotonic(), 0
    async for msg in sock:
        if msg.type == WSMsgType.BINARY:
            received += len(msg.data)
        elif msg.type == WSMsgType.TEXT and msg.data == 'done':
            span = time.monotonic() - started
            await sock.send_json({'bytes': received, 'seconds': round(span, 3),
                                  'mbps': round(received * 8 / span / 1e6, 2) if span else None})
    return sock


app = web.Application(client_max_size=1 << 34)
app.add_routes([web.get('/down', down), web.post('/up', up), web.get('/ws', ws)])
web.run_app(app, host='0.0.0.0', port=int(os.environ.get('BW_PORT', '8090')), print=None)

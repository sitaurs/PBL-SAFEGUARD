#!/usr/bin/env python3
"""STB outbound control agent. Decisions live in SBX; node access stays local."""
import asyncio
import base64
import json
import logging
import os
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit
from aiohttp import ClientError, ClientSession, ClientTimeout, WSMsgType, web

log = logging.getLogger('gateway-agent')
PIPELINE = Path(os.environ.get('ENGINE_PIPELINE', '/opt/sgsm/pipeline.json'))
RELAY = os.environ.get('ENGINE_RELAY', 'http://127.0.0.1:8081')


class Agent:
    def __init__(self):
        self.ws = None
        self.state = {'cameras': {}, 'relay': {'ok': False}, 'engine_location': 'sbx', 'alarms': False,
                      'recording': {'on': False}, 'up_s': 0, 'settings_version': None}
        self.state_at = 0
        self.pending = {}
        self.cache = {}
        self.tasks = set()

    async def rpc(self, operation, body=None):
        if self.ws is None or self.ws.closed:
            raise web.HTTPServiceUnavailable(text='SBX engine disconnected')
        ident = uuid.uuid4().hex
        fut = asyncio.get_running_loop().create_future()
        self.pending[ident] = fut
        try:
            await self.ws.send_json({'type': 'request', 'id': ident, 'operation': operation, 'body': body or {}})
            return await asyncio.wait_for(fut, 8)
        except asyncio.TimeoutError:
            raise web.HTTPGatewayTimeout(text='SBX engine timeout') from None
        finally:
            self.pending.pop(ident, None)

    async def command(self, http, ws, msg):
        ident = msg.get('id')
        now = time.time()
        self.cache = {k: v for k, v in self.cache.items() if now - v[0] < 1}
        if ident in self.cache:
            await ws.send_json(self.cache[ident][1])
            return
        answer = {'type': 'reply', 'id': ident, 'sent': False}
        try:
            if not isinstance(msg.get('expires_at'), (float, int)) or now > msg['expires_at']:
                raise ValueError('expired command')
            camera = msg.get('camera')
            if camera not in ('cam-1', 'cam-2', 'cam-3'):
                raise ValueError('unknown camera')
            body = msg.get('body') or {}
            if body.get('action') not in ('start', 'stop', 'mute'):
                raise ValueError('invalid alarm')
            async with http.post(RELAY + '/api/nodes/' + camera + '/alarm', json=body) as r:
                answer.update(await r.json() if r.status == 200 else {'error': 'NODE_UNAVAILABLE'})
        except (ClientError, OSError, ValueError, asyncio.TimeoutError):
            answer['error'] = 'COMMAND_UNAVAILABLE'
        if answer.get('sent'):
            self.cache[ident] = (now, answer)
        await ws.send_json(answer)

    async def snapshots(self, http, ws):
        while True:
            try:
                doc = json.loads(PIPELINE.read_text())
                async with http.get(RELAY + '/stats') as r:
                    r.raise_for_status()
                    stats = await r.json()
                async with http.get(RELAY + '/api/nodes') as r:
                    nodes = await r.json()
                try:
                    benchmark_until = float(Path('/opt/engine/cloud-benchmark-until').read_text())
                except (OSError, ValueError):
                    benchmark_until = 0
                await ws.send_json({'type': 'snapshot', 'pipeline': doc, 'stats': stats, 'nodes': nodes,
                                    'at': time.time(), 'active': os.environ.get('ENGINE_CLOUD_ACTIVE') == '1'
                                    and time.time() >= benchmark_until})
            except (ClientError, OSError, ValueError, asyncio.TimeoutError):
                log.warning('local gateway snapshot unavailable')
            await asyncio.sleep(1)

    async def run(self):
        base = os.environ['BRIDGE_BASE_URL'].rstrip('/')
        u = urlsplit(base)
        if u.scheme != 'https' or u.username or u.password or u.query or u.fragment or u.path not in ('', '/'):
            raise ValueError('backend must be HTTPS origin')
        url = urlunsplit(('wss', u.netloc, '/edge/v1/engine/control', '', ''))
        headers = {'Authorization': 'Bearer ' + os.environ['BRIDGE_TOKEN']}
        async with ClientSession(timeout=ClientTimeout(total=5)) as http:
            while True:
                try:
                    async with http.ws_connect(url, headers=headers, heartbeat=20, max_msg_size=262144) as ws:
                        self.ws = ws
                        snapshot = asyncio.create_task(self.snapshots(http, ws))
                        try:
                            async for msg in ws:
                                if msg.type != WSMsgType.TEXT:
                                    continue
                                data = json.loads(msg.data)
                                if data.get('type') == 'state':
                                    self.state, self.state_at = data['state'], time.time()
                                elif data.get('type') == 'response':
                                    fut = self.pending.get(data.get('id'))
                                    if fut is not None and not fut.done():
                                        fut.set_result(data)
                                elif data.get('type') == 'alarm':
                                    task = asyncio.create_task(self.command(http, ws, data))
                                    self.tasks.add(task)
                                    task.add_done_callback(self.tasks.discard)
                        finally:
                            snapshot.cancel()
                            await asyncio.gather(snapshot, return_exceptions=True)
                except (ClientError, OSError, ValueError, asyncio.TimeoutError):
                    log.warning('cloud engine disconnected; reconnecting')
                finally:
                    self.ws = None
                await asyncio.sleep(2)


async def local(request):
    if request.remote not in ('127.0.0.1', '::1'):
        raise web.HTTPForbidden()
    agent = request.app['agent']
    path = request.path
    if path == '/state':
        state = dict(agent.state)
        connected = agent.ws is not None and not agent.ws.closed and time.time() - agent.state_at <= 10
        state['cloud_connected'] = connected
        if not connected:
            state.update(alarms=False, relay={'ok': False, 'error': 'SBX engine disconnected'})
            state['cameras'] = {cid: {**c, 'mode': 'stale', 'last_age_s': None} for cid,c in state.get('cameras', {}).items()}
        return web.json_response(state)
    if path.startswith('/recordings/') and request.method == 'GET':
        name = path.removeprefix('/recordings/')
        offset = 0
        response = web.StreamResponse(headers={'Content-Type': 'application/x-ndjson',
                                               'Content-Disposition': 'attachment; filename="recording.jsonl"'})
        while True:
            reply = await agent.rpc('recording_chunk', {'name': name, 'offset': offset})
            body = reply.get('body') or {}
            if body.get('error'):
                raise web.HTTPNotFound()
            data = base64.b64decode(body['data'], validate=True)
            if not response.prepared:
                await response.prepare(request)
            await response.write(data)
            offset += len(data)
            if body.get('eof'):
                break
        return response
    allowed = {'/incidents': 'incidents', '/record': 'record', '/recordings': 'recordings',
               '/control-probe': 'control_probe'}
    operation = allowed.get(path)
    if not operation:
        raise web.HTTPNotFound()
    body = await request.json() if request.method == 'POST' else dict(request.query)
    result = await agent.rpc(operation, body)
    return web.json_response(result.get('body'), status=result.get('status', 200))


async def start(app):
    app['task'] = asyncio.create_task(app['agent'].run())


async def stop(app):
    app['task'].cancel()
    for task in app['agent'].tasks:
        task.cancel()
    await asyncio.gather(app['task'], *app['agent'].tasks, return_exceptions=True)


def make_app():
    app = web.Application()
    app['agent'] = Agent()
    app.router.add_route('*', '/{tail:.*}', local)
    app.on_startup.append(start)
    app.on_cleanup.append(stop)
    return app


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    web.run_app(make_app(), host='127.0.0.1', port=8082, access_log=None)

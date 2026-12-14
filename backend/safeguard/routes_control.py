"""Authenticated outbound gateway tunnel to the co-located decision engine."""
import asyncio
import aiohttp
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.requests import Request
from .config import get_settings
from .db import session_factory
from .deps import current_gateway
from .errors import ApiError

router = APIRouter()


def authorize(scope):
    with session_factory()() as db:
        gw = current_gateway(Request(dict(scope, type='http')), db)
        if str(gw.id) != get_settings().inference_gateway_id:
            raise ApiError(403, 'FORBIDDEN')
        return str(gw.id)


@router.websocket('/edge/v1/engine/control')
async def control(ws: WebSocket):
    try:
        gateway = await asyncio.to_thread(authorize, ws.scope)
    except ApiError:
        await ws.close(code=4403)
        return
    await ws.accept()
    tasks = []
    try:
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect('http://127.0.0.1:8082/gateway',
                    headers={'X-Gateway-ID': gateway, 'Authorization': ws.headers.get('authorization', '')},
                    max_msg_size=262144, heartbeat=20) as upstream:
                async def incoming():
                    while True:
                        data = await ws.receive_text()
                        if len(data.encode()) > 262144:
                            raise ValueError('gateway message too large')
                        await upstream.send_str(data)
                async def outgoing():
                    async for msg in upstream:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            await ws.send_text(msg.data)
                async def recheck():
                    while True:
                        await asyncio.sleep(30)
                        if await asyncio.to_thread(authorize, ws.scope) != gateway:
                            raise ValueError('gateway revoked')
                tasks = [asyncio.create_task(f()) for f in (incoming, outgoing, recheck)]
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    t.result()
    except (aiohttp.ClientError, asyncio.TimeoutError, WebSocketDisconnect, RuntimeError, ValueError, ApiError):
        pass
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await ws.close(code=1013)
        except (RuntimeError, WebSocketDisconnect):
            pass

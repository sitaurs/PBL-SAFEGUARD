"""Authorized camera live stream with independent producer and phone flow control."""
import asyncio
import json
import time
import uuid

import aiohttp
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select, func
from starlette.requests import Request

from . import inference, models as m
from .config import get_settings
from .db import session_factory
from .deps import current_user, scoped
from .errors import ApiError
from .live_flow import LiveWindow

router = APIRouter()


def authorize(scope, camera_id):
    request=Request(dict(scope, type='http'))
    with session_factory()() as db:
        ctx=current_user(request,db)
        if ctx.role not in ('admin','pic','viewer'):
            raise ApiError(403,'FORBIDDEN')
        c=db.get(m.Camera,camera_id)
        if c is None:
            raise ApiError(404,'NOT_FOUND')
        scoped(ctx,c.area_id)
        if not c.enabled or not db.get(m.Gateway,c.gateway_id).active:
            raise ApiError(403,'FORBIDDEN')
        configured=get_settings().inference_gateway_id
        if configured and str(c.gateway_id) != configured:
            raise ApiError(503,'DEPENDENCY_UNAVAILABLE')
        # Existing YOLO ids are global. Reject ambiguous mappings, never expose another gateway's frame.
        if db.scalar(select(func.count()).select_from(m.Camera).join(m.Gateway).where(m.Camera.source_camera_id==c.source_camera_id, m.Camera.enabled.is_(True), m.Gateway.active.is_(True))) != 1:
            raise ApiError(503,'DEPENDENCY_UNAVAILABLE')
        return c.source_camera_id


@router.websocket('/api/v1/cameras/{camera_id}/live')
async def live(ws: WebSocket, camera_id: uuid.UUID):
    try:
        camera=await asyncio.to_thread(authorize,ws.scope,camera_id)
        base,headers=inference.source()
    except ApiError as e:
        await ws.close(code=4401 if e.status==401 else 4403 if e.status in (403,404) else 1013)
        return
    await ws.accept()
    try:
        window = int(ws.query_params.get('window', '4'))
    except ValueError:
        window = 4
    flow = LiveWindow(window)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None,connect=5)) as http:
            async with http.ws_connect(base+'/api/admin/live/'+camera,headers=headers,
                    max_msg_size=inference.MAX_PACKET,compress=0,heartbeat=20) as upstream:
                async def from_sbx():
                    async for message in upstream:
                        if message.type == aiohttp.WSMsgType.BINARY:
                            try:
                                meta,_=inference.unpack(message.data,camera)
                            except (ValueError, KeyError, TypeError):
                                # Do not display buffered stale frames, but release the corresponding slot.
                                try:
                                    import struct
                                    n=struct.unpack_from('<I',message.data)[0]
                                    old=json.loads(message.data[4:4+n])
                                    await upstream.send_json({'type':'frame_ack','camera':camera,'seq':old['seq']})
                                except (ValueError, KeyError, struct.error):
                                    pass
                                continue
                            flow.offer(meta['seq'], message.data)
                            await upstream.send_json({'type':'frame_ack','camera':camera,'seq':meta['seq']})
                        elif message.type in (aiohttp.WSMsgType.CLOSED,aiohttp.WSMsgType.ERROR):
                            break
                async def from_android():
                    while True:
                        data=await ws.receive_json()
                        if data.get('type')=='frame_ack' and type(data.get('seq')) is int:
                            flow.acknowledge(data['seq'])
                async def to_android():
                    await flow.run(ws.send_bytes)
                async def recheck():
                    while True:
                        await asyncio.sleep(10)
                        if await asyncio.to_thread(authorize,ws.scope,camera_id) != camera:
                            raise ApiError(403,"FORBIDDEN")
                tasks=[asyncio.create_task(f()) for f in (from_sbx,from_android,to_android,recheck)]
                try:
                    done,_=await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
                    for t in done:t.result()
                finally:
                    for t in tasks:t.cancel()
                    await asyncio.gather(*tasks,return_exceptions=True)
    except ApiError as e:
        try:await ws.close(code=4401 if e.status==401 else 4403)
        except (RuntimeError, WebSocketDisconnect):pass
    except (aiohttp.ClientError, asyncio.TimeoutError, WebSocketDisconnect, RuntimeError, ValueError):
        try:await ws.close(code=1013)
        except (RuntimeError, WebSocketDisconnect):pass

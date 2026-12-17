"""Authenticated on-demand video and direct-origin discovery for native APK."""
import asyncio
import time
import uuid
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from starlette.responses import StreamingResponse

from . import video
from .config import get_settings
from .errors import ApiError
from .routes_live import authorize

router = APIRouter()


@router.get('/api/v1/cameras/{camera_id}/media')
async def media(camera_id: uuid.UUID, request: Request):
    await asyncio.to_thread(authorize, request.scope, camera_id)
    settings = get_settings()
    origin = settings.media_origin.rstrip('/')
    if origin:
        parsed = urlsplit(origin)
        if parsed.scheme != 'https' or parsed.username or parsed.password or parsed.path not in ('', '/') or parsed.query or parsed.fragment:
            raise ApiError(503, 'DEPENDENCY_UNAVAILABLE')
    return {'origin': origin, 'video_available': settings.video_enabled,
            'preferred': 'h264' if settings.video_enabled else 'websocket',
            'websocket_path': f'/api/v1/cameras/{camera_id}/live?window=4',
            'video_path': f'/api/v1/cameras/{camera_id}/video.ts'}


@router.get('/api/v1/cameras/{camera_id}/video.ts')
async def live_video(camera_id: uuid.UUID, request: Request):
    started = time.monotonic()
    camera = await asyncio.to_thread(authorize, request.scope, camera_id)
    authorized_at = time.monotonic()
    if not get_settings().video_enabled:
        raise ApiError(503, 'VIDEO_UNAVAILABLE')
    stream = video.get(camera)
    queue = stream.attach()
    try:
        await asyncio.wait_for(stream.ready.wait(), 8)
        if stream.error:
            raise ApiError(503, 'VIDEO_UNAVAILABLE')
    except BaseException:
        stream.detach(queue)
        raise
    async def recheck():
        try:
            while True:
                await asyncio.sleep(10)
                if await asyncio.to_thread(authorize, request.scope, camera_id) != camera:
                    raise ApiError(403, 'FORBIDDEN')
        except asyncio.CancelledError:
            raise
        except Exception:
            # Stop this viewer on access/dependency failure. Authorization I/O
            # must not pause consumption of the bounded media queue.
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait(None)

    async def chunks():
        check = asyncio.create_task(recheck())
        try:
            while True:
                data = await asyncio.wait_for(queue.get(), 5)
                if data is None or await request.is_disconnected():
                    break
                yield data
        except asyncio.TimeoutError:
            return
        finally:
            # Detach before awaiting: ASGI cancellation may interrupt awaits
            # repeatedly while the client connection is being torn down.
            stream.detach(queue)
            check.cancel()
            await asyncio.gather(check, return_exceptions=True)
    headers_at = time.monotonic()
    return StreamingResponse(chunks(), media_type='video/mp2t', headers={
        'Server-Timing': f'auth;dur={(authorized_at-started)*1000:.1f}, encoder;dur={(headers_at-authorized_at)*1000:.1f}',
        'Cache-Control': 'private, no-store', 'X-Accel-Buffering': 'no',
        'X-Frame-Source': 'sbx', 'X-Video-Codec': 'h264'})

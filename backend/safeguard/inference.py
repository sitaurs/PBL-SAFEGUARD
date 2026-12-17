"""Read-only, authenticated access to frames already analysed by the co-located YOLO service."""
import asyncio
import json
import struct
import time
from datetime import datetime, timezone
from io import BytesIO
from urllib.parse import urlsplit

import aiohttp
from PIL import Image, ImageDraw

from .config import get_settings
from .errors import ApiError
from .preview import Frame

MAX_PACKET = 2 * 1024 * 1024


def source():
    s = get_settings()
    u = urlsplit(s.inference_url)
    if not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ('', '/'):
        raise ApiError(503, 'DEPENDENCY_UNAVAILABLE')
    if u.scheme != 'https' and not (u.scheme == 'http' and u.hostname in ('127.0.0.1', 'localhost', '::1')):
        raise ApiError(503, 'DEPENDENCY_UNAVAILABLE')
    if not s.inference_token:
        raise ApiError(503, 'DEPENDENCY_UNAVAILABLE')
    return s.inference_url.rstrip('/'), {'Authorization': 'Bearer ' + s.inference_token}


def unpack(packet, camera):
    if not 8 <= len(packet) <= MAX_PACKET:
        raise ValueError('invalid frame size')
    size = struct.unpack_from('<I', packet)[0]
    if not 0 < size <= 128 * 1024 or size + 8 > len(packet):
        raise ValueError('invalid metadata length')
    meta = json.loads(packet[4:4+size])
    jpeg = packet[4+size:]
    if meta.get('camera') != camera or meta.get('source') != 'sbx' or type(meta.get('seq')) is not int:
        raise ValueError('frame identity mismatch')
    age = (time.time() * 1000 - meta['received_at_ms']) / 1000
    if not 0 <= age <= 5 or not jpeg.startswith(b'\xff\xd8'):
        raise ValueError('frame stale or invalid')
    return meta, jpeg


def annotate(meta, jpeg):
    """Same per-frame person/PPE information as the SBX viewer; no invented temporal verdict."""
    with Image.open(BytesIO(jpeg)) as im:
        if im.format != 'JPEG' or im.size != (meta.get('w'), meta.get('h')) or im.width*im.height > 2_000_000:
            raise ValueError('frame dimensions mismatch')
        im.load(); im = im.convert('RGB')
    draw = ImageDraw.Draw(im)
    for obj in meta.get('objects') or []:
        if len(obj) != 6 or obj[0] not in ('person', 'helmet', 'vest'):
            continue
        kind, conf, x1,y1,x2,y2 = obj
        if not 0 <= x1 < x2 <= im.width or not 0 <= y1 < y2 <= im.height:
            continue
        if kind == 'person' and meta.get('people'):
            continue
        color = (0,190,255) if kind == 'person' else (255,201,40) if kind == 'helmet' else (40,230,80)
        draw.rectangle((x1,y1,x2,y2), outline=color, width=3)
        label = '%s %.0f%%' % (kind, conf*100)
        pos = (x1,max(0,y1-14));draw.rectangle(draw.textbbox(pos,label),fill='black');draw.text(pos,label,fill=color)
    labels = {'ok': 'APD lengkap', 'no_helmet': 'Tanpa helm',
              'no_vest': 'Tanpa rompi', 'no_apd': 'Tanpa helm & rompi'}
    for person in meta.get('people') or []:
        box = person.get('box') or []
        state = person.get('status')
        if len(box) != 4 or state not in labels:
            continue
        x1,y1,x2,y2 = box
        if not 0 <= x1 < x2 <= im.width or not 0 <= y1 < y2 <= im.height:
            continue
        color = (40,200,90) if state == 'ok' else (240,70,70)
        label = labels[state] + ' | orang %.0f%%' % (person.get('conf', 0)*100)
        draw.rectangle(box, outline=color, width=3)
        pos = (x1,max(0,y1-14));draw.rectangle(draw.textbbox(pos,label),fill=color);draw.text(pos,label,fill='white')
    draw.rectangle((0,im.height-16,im.width,im.height),fill='black')
    draw.text((3,im.height-14),f"SafeGuard | SBX | frame {meta['seq']} | hasil per frame",fill='white')
    out=BytesIO();im.save(out,format='JPEG',quality=85)
    return out.getvalue()


async def latest(camera):
    base, headers = source()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=4)) as http:
            async with http.get(base+'/api/admin/frame/'+camera, headers=headers, allow_redirects=False) as r:
                if r.status != 200:
                    raise ValueError('frame unavailable')
                packet=await r.content.read(MAX_PACKET+1)
        meta,jpeg=unpack(packet,camera)
        rendered=await asyncio.to_thread(annotate,meta,jpeg)
        at=datetime.fromtimestamp(meta['received_at_ms']/1000,timezone.utc)
        return Frame(rendered,at,datetime.now(timezone.utc),f'"sbx-{meta["received_at_ms"]}-{meta["seq"]}"',time.monotonic())
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError, OSError):
        raise ApiError(503,'PREVIEW_UNAVAILABLE',retry_after=1) from None

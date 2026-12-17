import json
import struct
import time
import uuid

import pytest
from starlette.websockets import WebSocketDisconnect

from conftest import jpeg
from safeguard import inference
from safeguard.config import get_settings
from safeguard.routes_live import authorize
from safeguard.errors import ApiError


def packet(camera='cam-1',age=0):
    meta={'source':'sbx','camera':camera,'seq':10,'received_at_ms':(time.time()-age)*1000,
          'source_received_at':time.time(),'w':64,'h':48,'objects':[['person',.9,1,1,50,40]],'people':[]}
    m=json.dumps(meta).encode()
    return struct.pack('<I',len(m))+m+jpeg()


def test_frame_binding_and_stale_rejection():
    meta,raw=inference.unpack(packet(),'cam-1')
    assert inference.annotate(meta,raw).startswith(b'\xff\xd8')
    for p,c in [(packet(),'cam-2'),(packet(age=10),'cam-1'),(b'xxxx','cam-1')]:
        with pytest.raises((ValueError,KeyError)):inference.unpack(p,c)


def test_live_rejects_missing_session_and_wrong_area(client,w):
    for token in (None,w.viewer_a):
        with pytest.raises(WebSocketDisconnect) as e:
            with client.websocket_connect('/api/v1/cameras/'+w.cam_b['id']+'/live',
                    headers={} if token is None else w.h(token)):
                pass
        assert e.value.code in (4401,4403)


def test_live_uses_existing_area_and_gateway_scope(w):
    scope={'type':'http','headers':[(b'authorization',('Bearer '+w.viewer_a).encode())],
           'method':'GET','path':'/','query_string':b'','server':('testserver',80),'client':('127.0.0.1',1),'scheme':'http'}
    assert authorize(scope,uuid.UUID(w.cam_a['id']))=='cam-1'
    s=get_settings();old=s.inference_gateway_id;s.inference_gateway_id=str(uuid.uuid4())
    try:
        with pytest.raises(ApiError):authorize(scope,uuid.UUID(w.cam_a['id']))
    finally:s.inference_gateway_id=old


def test_snapshot_reads_sbx_and_keeps_authorization(client,w,monkeypatch):
    s=get_settings();old=s.inference_url;s.inference_url='http://127.0.0.1:8080'
    calls=[]
    async def latest(camera):
        from safeguard.preview import Frame
        from safeguard.util import now
        calls.append(camera);t=now()
        return Frame(jpeg(),t,t,'"sbx-test"',time.monotonic())
    monkeypatch.setattr(inference,'latest',latest)
    try:
        assert client.get('/api/v1/cameras/'+w.cam_b['id']+'/preview',headers=w.h(w.viewer_a)).status_code==404
        r=client.get('/api/v1/cameras/'+w.cam_a['id']+'/preview',headers=w.h(w.viewer_a))
        assert r.status_code==200 and r.content.startswith(b'\xff\xd8') and calls==['cam-1']
    finally:s.inference_url=old


def test_live_rejects_duplicate_active_sources_and_inactive_gateway(w,client):
    from conftest import idem
    other=w.post('/api/v1/admin/gateways',{'name':'Gateway lain'}).json()['gateway']
    duplicate=w.post('/api/v1/admin/cameras',{'gateway_id':other['id'],
        'source_camera_id':'cam-1','name':'Duplikat','area_id':w.area_a})
    assert duplicate.status_code==201
    scope={'type':'http','headers':[(b'authorization',('Bearer '+w.admin).encode())],
        'method':'GET','path':'/','query_string':b'','server':('testserver',80),
        'client':('127.0.0.1',1),'scheme':'http'}
    with pytest.raises(ApiError) as error:authorize(scope,uuid.UUID(w.cam_a['id']))
    assert error.value.status==503
    assert client.patch('/api/v1/admin/gateways/'+other['id'],json={'active':False},
        headers=w.h(w.admin,**idem())).status_code==200
    assert authorize(scope,uuid.UUID(w.cam_a['id']))=='cam-1'
    with pytest.raises(ApiError) as error:authorize(scope,uuid.UUID(duplicate.json()['id']))
    assert error.value.status==403

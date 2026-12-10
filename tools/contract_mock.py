#!/usr/bin/env python3
"""LOOPBACK-ONLY contract fixture. Not a deployable backend; no GOWA/cloud connections."""
import argparse
import asyncio
import copy
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import signal
import sqlite3
import sys
import tempfile
import time
import uuid
from aiohttp import web, ClientSession, ClientTimeout
from jsonschema import Draft202012Validator, FormatChecker
from PIL import Image, ImageDraw
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'engine'))
sys.path.insert(0, str(ROOT / 'bridge'))
import backend_journal as journal
from bridge import Bridge

class Mock:
    def __init__(self):
        self.doc = yaml.safe_load((ROOT/'contracts/backend-v1/openapi.yaml').read_text())
        self.incidents, self.inbox, self.evidence, self.previews, self.mutations, self.timeline = {}, {}, {}, {}, {}, {}
        self.user = self.example('User')
        self.cameras = []
        for source in ('cam-1','cam-2','cam-3'):
            camera = self.example('Camera')
            camera.update(id=str(uuid.uuid5(uuid.NAMESPACE_URL,'fixture:'+source)),source_camera_id=source,name='Kamera simulasi '+source,
                          connectivity='unknown',monitoring='unknown',last_seen_at=None,status_observed_at=None,is_stale=True,fps=None)
            self.cameras.append(camera)
        self.area = self.example('Area');self.checks = 0
        im=Image.new('RGB',(640,480),(35,45,55));draw=ImageDraw.Draw(im)
        draw.text((30,210),'SIMULASI - MOCK KONTRAK SAFEGUARD',fill=(255,210,90))
        b=BytesIO();im.save(b,format='JPEG');self.jpeg=b.getvalue()
    def example(self,name):
        return copy.deepcopy(self.doc['components']['schemas'][name].get('example',{}))
    def valid(self,name,value):
        Draft202012Validator({'$ref':'#/components/schemas/'+name,'components':self.doc['components']},
                             format_checker=FormatChecker()).validate(value)
        self.checks += 1
    def response(self,name,value,status=200):
        self.valid(name,value);return web.json_response(value,status=status)
    def error(self,code,status=422):
        return web.json_response({'error':{'code':code,'message':'Fixture: '+code,'request_id':str(uuid.uuid4()),'details':[]}},status=status)
    def page(self,name,values,request):
        limit=int(request.query.get('limit','20'))
        if not 1<=limit<=100:raise ValueError('invalid limit')
        offset=int(request.query.get('cursor','0'))
        end=offset+limit
        return self.response(name,{'data':values[offset:end],'page':{
            'has_more':end<len(values),'next_cursor':str(end) if end<len(values) else None,'limit':limit}})
    def operation(self,path,method):
        for template,methods in self.doc['paths'].items():
            regex='^'+re.sub(r'\{[^}]+\}',r'[^/]+',template)+'$'
            if re.fullmatch(regex,path) and method.lower() in methods:return methods[method.lower()]
        return None
    async def handle(self,r):
        path=r.path;method=r.method
        # Local synthetic producer endpoints for exercising the actual bridge process.
        if path=='/stats':
            now=time.time()
            return web.json_response({'cameras':[{'id':'cam-3','state':'up','rx_age_s':0,'frame_received_at':now,'fps':10.0,'infer':{'state':'up'}}]})
        if path=='/state':return web.json_response({'cameras':{'cam-3':{'last_age_s':0,'mode':'normal'}}})
        if path.startswith('/api/preview/'):
            return web.Response(body=self.jpeg,content_type='image/jpeg',headers={
                'X-Frame-Received-At':str(time.time()),'X-Source-Frame-Seq':'42'})
        if path=='/health/fixture-ready':
            return web.json_response({'mock':True,'ready':bool(self.incidents and self.evidence),'schema_checks':self.checks})
        op=self.operation(path,method)
        if op is None:return self.error('NOT_FOUND',404)
        auth=r.headers.get('Authorization')
        if path.startswith('/edge/') and auth!='Bearer fixture-gateway-token':return self.error('UNAUTHENTICATED',401)
        if path.startswith('/api/v1/') and not path.startswith('/api/v1/auth/') and auth!='Bearer example-access-token':
            return self.error('UNAUTHENTICATED',401)
        try:
            body=None;content=(op.get('requestBody') or {}).get('content',{})
            if 'application/json' in content:
                body=await r.json()
                ref=content['application/json']['schema'].get('$ref','').split('/')[-1]
                if ref:self.valid(ref,body)
            if path.startswith('/api/v1/auth/'):
                if path.endswith('/logout'):return web.Response(status=204)
                return self.response('Session',self.example('Session'))
            if path=='/api/v1/me':return self.response('User',self.user)
            if path=='/health/live':return self.response('Health',self.example('Health'))
            if path=='/edge/v1/heartbeat':
                for item in body['cameras']:
                    for c in self.cameras:
                        if c['source_camera_id']==item['source_camera_id']:
                            c.update(connectivity=item['connectivity'],monitoring=item['monitoring'],last_seen_at=item['last_frame_at'],
                                     status_observed_at=item['observed_at'],is_stale=False,fps=item['fps'])
                return self.response('HeartbeatAck',dict(accepted=True,applied=True,server_time=journal.utc(time.time()),next_heartbeat_seconds=10))
            if path=='/edge/v1/incidents':
                uid,event=body['source_incident_uid'],body['event_id']
                duplicate=event in self.inbox
                if duplicate and self.inbox[event]!=body:return self.error('IDEMPOTENCY_CONFLICT',409)
                camera=next((c for c in self.cameras if c['source_camera_id']==body['source_camera_id']),None)
                if not camera:return self.error('UNKNOWN_CAMERA',409)
                existing=self.incidents.get(uid)
                applied=not existing or body['source_revision']>existing['source_revision']
                if applied:
                    data=existing or self.example('Incident')
                    if not existing:data.update(id=str(uuid.uuid4()),source_incident_uid=uid,source_incident_id=body['source_incident_id'],
                                                camera_id=camera['id'],camera_name=camera['name'],area_id=camera['area_id'],area_name=self.area['name'],
                                                primary_evidence=None,evidence_status='awaiting',false_positive_report_count=0)
                    if existing and data['detection_status']=='ended' and body['detection_status']=='active':applied=False
                    else:
                        data.update(source_revision=body['source_revision'],version=data['version']+1 if existing else 1,
                            violation_type='both' if len(body['kinds'])==2 else 'no_helmet' if body['kinds']==['helmet'] else 'no_vest',
                            detection_status=body['detection_status'],monitoring_status=body['monitoring_status'],end_reason=body['end_reason'],
                            started_at=body['confirmed_at'],detection_updated_at=body['occurred_at'],ended_at=body['ended_at'],
                            received_at=journal.utc(time.time()),updated_at=journal.utc(time.time()),max_violators=body['max_violators'])
                        if body['evidence_expectation']=='unavailable' and data['primary_evidence'] is None:data['evidence_status']='unavailable'
                        self.incidents[uid]=data
                self.inbox[event]=body
                data=self.incidents[uid]
                return self.response('IngestAck',dict(event_id=event,incident_id=data['id'],duplicate=duplicate,applied=applied,
                    current_source_revision=data['source_revision'],received_at=journal.utc(time.time())))
            if path.startswith('/edge/') and (path.endswith('/evidence') or path.endswith('/preview')):
                parts=await r.post();blob=parts['file'].file.read()
                if len(blob)>(5242880 if path.endswith('/evidence') else 1048576):return self.error('PAYLOAD_TOO_LARGE',413)
                Image.open(BytesIO(blob)).verify()
                fields={k:parts[k] for k in parts if k!='file'}
                if 'source_frame_seq' in fields:fields['source_frame_seq']=int(fields['source_frame_seq'])
                self.valid('EvidenceUpload' if path.endswith('/evidence') else 'PreviewUpload',{**fields,'file':'binary-fixture'})
                if path.endswith('/preview'):
                    source=path.split('/')[-2];self.previews[source]=(blob,fields['captured_at'])
                    return web.Response(status=204)
                uid=path.split('/')[-2]
                if uid not in self.incidents:return self.error('INCIDENT_NOT_INGESTED',409)
                if fields['sha256']!=hashlib.sha256(blob).hexdigest():return self.error('VALIDATION_ERROR',422)
                eid=fields['evidence_id']
                data=dict(id=eid,captured_at=fields['captured_at'],received_at=journal.utc(time.time()),content_type='image/jpeg',
                    size_bytes=len(blob),sha256=fields['sha256'],content_path='/api/v1/evidence/'+eid+'/content',
                    match_quality=fields['match_quality'],source_frame_seq=fields.get('source_frame_seq'))
                self.evidence[eid]=(blob,data)
                self.incidents[uid].update(primary_evidence=data,evidence_status='available')
                return self.response('Evidence',data)
            if path=='/api/v1/areas':return self.page('AreaPage',[self.area],r)
            if path=='/api/v1/cameras':return self.page('CameraPage',self.cameras,r)
            if path.startswith('/api/v1/cameras/'):
                c=next((c for c in self.cameras if c['id']==path.split('/')[4]),None)
                if c is None:return self.error('NOT_FOUND',404)
                if path.endswith('/preview'):
                    frame=self.previews.get(c['source_camera_id'])
                    if not frame:return self.error('PREVIEW_UNAVAILABLE',503)
                    blob,at=frame;age=time.time()-__import__('datetime').datetime.fromisoformat(at.replace('Z','+00:00')).timestamp()
                    if age>5:return self.error('PREVIEW_STALE',503)
                    etag='"'+hashlib.sha256((at+str(len(blob))).encode()).hexdigest()+'"'
                    headers={'Cache-Control':'private, no-store','ETag':etag,'X-Captured-At':at,'X-Frame-Age-Seconds':str(max(0,age))}
                    if r.headers.get('If-None-Match')==etag:return web.Response(status=304,headers=headers)
                    return web.Response(body=blob,content_type='image/jpeg',headers=headers)
                return self.response('Camera',c)
            if path.startswith('/api/v1/evidence/'):
                evidence=self.evidence.get(path.split('/')[4])
                return web.Response(body=evidence[0],content_type='image/jpeg',headers={'Cache-Control':'private, no-store'}) if evidence else self.error('NOT_FOUND',404)
            if path=='/api/v1/incidents':return self.page('IncidentPage',list(self.incidents.values()),r)
            if path.startswith('/api/v1/incidents/'):
                i=next((i for i in self.incidents.values() if i['id']==path.split('/')[4]),None)
                if i is None:return self.error('NOT_FOUND',404)
                if method=='GET':
                    if path.endswith('/timeline'):return self.page('TimelineEntryPage',self.timeline.get(i['id'],[]),r)
                    if path.endswith('/notifications'):return self.page('NotificationPage',[],r)
                    return self.response('Incident',i)
                key=r.headers.get('Idempotency-Key','');uuid.UUID(key)
                signature=json.dumps(body,sort_keys=True)
                scope=(method,path,key)
                if scope in self.mutations:
                    old,kind,value,status=self.mutations[scope]
                    if old!=signature:return self.error('IDEMPOTENCY_CONFLICT',409)
                    return self.response(kind,value,status)
                if path.endswith('/handling'):
                    if body['expected_version']!=i['version']:return self.error('VERSION_CONFLICT',409)
                    i.update(handling_status=body['status'],version=i['version']+1,assignee_id=self.user['id'])
                    kind,value,status='Incident',i,200
                elif path.endswith('/notes'):
                    value=self.example('Note');value.update(id=str(uuid.uuid4()),incident_id=i['id'],text=body['text'],created_at=journal.utc(time.time()))
                    kind,status='Note',201
                else:
                    value=self.example('FalsePositiveReport');value.update(id=str(uuid.uuid4()),incident_id=i['id'],reason=body['reason'],created_at=journal.utc(time.time()))
                    i['false_positive_report_count']+=1;kind,status='FalsePositiveReport',201
                self.mutations[scope]=(signature,kind,copy.deepcopy(value),status)
                return self.response(kind,value,status)
            if path=='/api/v1/dashboard':
                value=self.example('Dashboard');value.update(incidents_active=sum(i['detection_status']=='active' for i in self.incidents.values()),incidents_today=len(self.incidents))
                return self.response('Dashboard',value)
            if path=='/api/v1/reports/incidents':
                value=self.example('Report');value.update(total_incidents=len(self.incidents),rows=[],**{'from':r.query['from'],'to':r.query['to']})
                return self.response('Report',value)
            return self.error('NOT_FOUND',404)
        except Exception as ex:
            print('FIXTURE ERROR',type(ex).__name__,flush=True)
            return self.error('VALIDATION_ERROR',422)

async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port',type=int,default=18400);parser.add_argument('--fixture-bridge',action='store_true')
    args=parser.parse_args()
    mock=Mock();app=web.Application(client_max_size=6*1024*1024);app.router.add_route('*','/{tail:.*}',mock.handle)
    runner=web.AppRunner(app,access_log=None);await runner.setup()
    await web.TCPSite(runner,'127.0.0.1',args.port).start()
    origin=f'http://127.0.0.1:{args.port}'
    stop=asyncio.Event();loop=asyncio.get_running_loop()
    for sig in (signal.SIGTERM,signal.SIGINT):loop.add_signal_handler(sig,stop.set)
    task=None;db=None
    with tempfile.TemporaryDirectory(prefix='safeguard-contract-fixture-') as temp:
        if args.fixture_bridge:
            db=sqlite3.connect(str(Path(temp)/'engine.db'));journal.setup(db);now=time.time()-1
            inc=dict(id='fixture-cam3-local',cam='cam-3',opened=now,closed=None,state='open',kinds=['helmet'],
                     max_violators=1,monitoring_lost=False,source_frame_seq=42,source_frame_at=now)
            journal.record(db,inc);db.commit();journal.capture(db,inc,mock.jpeg,now,42,'exact_frame')
            bridge=Bridge(db,origin,'fixture-gateway-token',relay=origin,engine=origin,cameras=('cam-3',),test_http=True)
            task=asyncio.create_task(bridge.run())
        Path('/tmp/safeguard-contract-mock.pid').write_text(str(os.getpid()))
        print('LOOPBACK CONTRACT MOCK:',origin,'fixture_bridge=',bool(task),flush=True)
        await stop.wait()
        if task:task.cancel();await asyncio.gather(task,return_exceptions=True)
        if db:db.close()
    await runner.cleanup()
    print('CONTRACT MOCK STOPPED. schema_checks=',mock.checks,flush=True)

if __name__=='__main__':asyncio.run(main())

#!/usr/bin/env python3
"""Requires aiohttp, Pillow and PyAV; credentials are entered interactively."""
import asyncio,time,json,struct,statistics,io,concurrent.futures
from pathlib import Path
import aiohttp,av
import os,getpass,argparse,urllib.request
parser=argparse.ArgumentParser(description="Compare decoded WSS JPEG and H.264 HTTPS streams; never sends alerts")
parser.add_argument("--base",default="https://safeguard-api.43.156.234.114.sslip.io")
parser.add_argument("--user",default="admin")
parser.add_argument("--camera",default="cam-3")
parser.add_argument("--seconds",type=int,default=65)
parser.add_argument("--out",type=Path,default=Path("results/media-benchmark"))
args=parser.parse_args()
PASSWORD=os.environ.get("SG_TEST_PASSWORD") or getpass.getpass("Password SafeGuard: ")
from PIL import Image
OUT=args.out;OUT.mkdir(parents=True,exist_ok=True)
BASE=args.base.rstrip("/")
def metrics(times,ages,first,nbytes,**extra):
 gaps=[(b-a)*1000 for a,b in zip(times,times[1:])]
 pct=lambda v,q:round(sorted(v)[min(len(v)-1,int((len(v)-1)*q))],1) if v else None
 return dict(frames=len(times),fps=round((len(times)-1)/(times[-1]-times[0]),2) if len(times)>1 else 0,first_frame_ms=round(first*1000,1) if first else None,gap_p50_ms=pct(gaps,.5),gap_p95_ms=pct(gaps,.95),stalls_over_500ms=sum(g>500 for g in gaps),age_p50_ms=pct(ages,.5),age_p95_ms=pct(ages,.95),bytes=nbytes,**extra)
async def main():
 results={'date':time.strftime('%Y-%m-%d'),'http':[],'streams':[]}
 async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25)) as h:
  async with h.post(BASE+'/api/v1/auth/login',json={'username':args.user,'password':PASSWORD}) as r:r.raise_for_status();auth=await r.json()
  headers={'Authorization':'Bearer '+auth['access_token']}
  async def get(path):
   t=time.monotonic()
   async with h.get(BASE+path,headers=headers) as r:r.raise_for_status();d=await r.json()
   results['http'].append(dict(path=path,ms=round((time.monotonic()-t)*1000,1)));return d
  try:
   cams=await get('/api/v1/cameras?enabled=true&limit=100');results['camera_count']=len(cams['data']);results['cameras']=[{k:c.get(k) for k in ('id','source_camera_id','enabled','connectivity','fps')} for c in cams['data']];print('CAMERAS',results['cameras'],flush=True)
   cam=next(c for c in cams['data'] if c['source_camera_id']==args.camera);cid=cam['id']
   route=await get('/api/v1/cameras/'+cid+'/media');origin=route['origin'] or BASE
   inc=await get('/api/v1/incidents?limit=20')
   if inc['data']:
    detail=await get('/api/v1/incidents/'+inc['data'][0]['id']);ev=detail.get('primary_evidence')
    if ev:
     for i in range(2):
      t=time.monotonic()
      async with h.get(BASE+ev['content_path'],headers=headers) as r:r.raise_for_status();data=await r.read()
      results['http'].append(dict(path='evidence/content',cache_round=i+1,bytes=len(data),ms=round((time.monotonic()-t)*1000,1)))
   async def ws_test(window,duration,delay=0):
    times=[];ages=[];nbytes=0;first=None;start=time.monotonic();seqs=set()
    url=origin.replace('https://','wss://')+'/api/v1/cameras/'+cid+'/live?window='+str(window)
    async with h.ws_connect(url,headers=headers,max_msg_size=2**21,heartbeat=15,timeout=20) as ws:
     while time.monotonic()-start<duration:
      msg=await ws.receive(timeout=12)
      if msg.type!=aiohttp.WSMsgType.BINARY:raise RuntimeError('Websocket ended: '+str(msg.type))
      n=struct.unpack_from('<I',msg.data)[0];m=json.loads(msg.data[4:4+n]);jpeg=msg.data[4+n:]
      # Decode, as the APK must; separate from UI display on an actual phone.
      with Image.open(io.BytesIO(jpeg)) as im:im.load()
      now=time.monotonic()
      if m['seq'] not in seqs:times.append(now);ages.append(time.time()*1000-m['received_at_ms']);seqs.add(m['seq'])
      first=first or now-start;nbytes+=len(msg.data)
      if delay:await asyncio.sleep(delay)
      await ws.send_json({'type':'frame_ack','seq':m['seq']})
    return metrics(times,ages,first,nbytes,transport='websocket',window=window,ack_delay_ms=delay*1000,age_basis='SBX received_at_ms to JPEG decode',duration_s=duration)
   def video_test(duration):
    start=time.monotonic();times=[];ages=[];first=None;ptsset=set();firstpts=None
    url=origin+'/api/v1/cameras/'+cid+'/video.ts'
    request=urllib.request.Request(url,headers=headers)
    response=urllib.request.urlopen(request,timeout=15)
    class Reader:
     def __init__(self,r):self.r=r;self.bytes=0
     def read(self,n):
      data=self.r.read1(n);self.bytes+=len(data);return data
     def readable(self):return True
     def seekable(self):return False
    reader=Reader(response)
    with response,av.open(reader,format='mpegts',buffer_size=4096,options={'fflags':'nobuffer','flags':'low_delay','probesize':'32768','analyzeduration':'0'}) as container:
     for f in container.decode(video=0):
      now=time.monotonic()
      if f.pts in ptsset:continue
      ptsset.add(f.pts);times.append(now);first=first or now-start
      pts=float(f.pts*f.time_base);firstpts=firstpts or pts
      # TS wraps every 2^33/90000 s; encoder uses wall-clock input timestamps.
      period=2**33/90000;age=((time.time()-pts+period/2)%period-period/2)*1000;ages.append(age)
      if now-start>duration:break
    return metrics(times,ages,first,reader.bytes,transport='h264-https',duration_s=duration,first_pts=firstpts,age_basis='encoder wall-clock PTS to client decode; excludes source processing')
   for label,fn in [('ws-window1',lambda:ws_test(1,35)),('ws-window4',lambda:ws_test(4,args.seconds)),('h264-https',lambda:asyncio.to_thread(video_test,args.seconds)),('ws-window4-repeat',lambda:ws_test(4,35))]:
    try:r=await fn();results['streams'].append(dict(label=label,**r));print('RESULT',json.dumps(results['streams'][-1]),flush=True)
    except Exception as e:results['streams'].append(dict(label=label,error=type(e).__name__,detail=str(e)[:200]));print('ERROR',label,type(e).__name__,str(e)[:150],flush=True)
    (OUT/'comparison.json').write_text(json.dumps(results,indent=2))
  finally:
   (OUT/'comparison.json').write_text(json.dumps(results,indent=2))
   async with h.post(BASE+'/api/v1/auth/logout',headers=headers) as r:pass
 print('DONE',flush=True)
asyncio.run(main())

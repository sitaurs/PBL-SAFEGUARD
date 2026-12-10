#!/usr/bin/env python3
"""Measure official CameraWebServer multipart JPEG delivery; no app/YOLO dependency."""
import argparse, http.client, json, pathlib, time, urllib.request
def jpeg_size(data):
 i=2
 while i+9<len(data):
  if data[i]!=255:i+=1;continue
  marker=data[i+1];length=int.from_bytes(data[i+2:i+4],'big')
  if marker in (0xC0,0xC1,0xC2):return int.from_bytes(data[i+7:i+9],'big'),int.from_bytes(data[i+5:i+7],'big')
  if length<2:break
  i+=2+length
 return 0,0
p=argparse.ArgumentParser();p.add_argument('--ip',required=True);p.add_argument('--seconds',type=int,default=180);p.add_argument('--phase',required=True);p.add_argument('--out',required=True);p.add_argument('--expected-width',type=int,default=0);a=p.parse_args()
path=pathlib.Path(a.out);path.parent.mkdir(parents=True,exist_ok=True)
with path.open('w') as log:
 def emit(kind,**kw):
  row=dict(t=time.time(),phase=a.phase,kind=kind,**kw);s=json.dumps(row);print(s,flush=True);log.write(s+'\n');log.flush()
 try:
  with urllib.request.urlopen(f'http://{a.ip}/status',timeout=8) as r:emit('status',data=json.load(r))
  c=http.client.HTTPConnection(a.ip,81,timeout=12);c.request('GET','/stream');r=c.getresponse()
  if r.status!=200:raise RuntimeError(f'HTTP {r.status}')
  start=last=time.monotonic();frames=total=window=window_bytes=bad=0;max_gap=0;last_frame=start
  while time.monotonic()-start<a.seconds:
   line=r.readline()
   if not line:raise EOFError('stream ended')
   if not line.lower().startswith(b'content-length:'):continue
   size=int(line.split(b':',1)[1]);stamp=None
   while True:
    line=r.readline()
    if not line:raise EOFError('header ended')
    if line.lower().startswith(b'x-timestamp:'):stamp=line.split(b':',1)[1].strip().decode()
    if not line.strip():break
   data=r.read(size)
   if len(data)!=size:raise EOFError('incomplete JPEG')
   if not (data.startswith(b'\xff\xd8') and b'\xff\xd9' in data[-32:]):bad+=1
   if frames==0:
    width,height=jpeg_size(data);emit('dimensions',width=width,height=height)
    if a.expected_width and width!=a.expected_width:raise ValueError(f'expected width {a.expected_width}, got {width}')
   now=time.monotonic();max_gap=max(max_gap,now-last_frame);last_frame=now;frames+=1;window+=1;total+=size;window_bytes+=size
   if now-last>=10:
    emit('sample',elapsed=round(now-start,2),fps=round(window/(now-last),3),frames=frames,kb=round(window_bytes/window/1024,2),max_gap_s=round(max_gap,3),bad_jpeg=bad,last_capture_timestamp=stamp)
    last=now;window=window_bytes=0;max_gap=0
  emit('summary',elapsed=round(now-start,2),fps=round(frames/(now-start),3),frames=frames,mb=round(total/1e6,3),bad_jpeg=bad)
 except Exception as e:emit('error',error=f'{type(e).__name__}: {e}');raise
 finally:
  try:c.close()
  except:pass

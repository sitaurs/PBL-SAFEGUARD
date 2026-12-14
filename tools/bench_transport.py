#!/usr/bin/env python3
"""Measure a live SBX feed without changing camera settings. Never outputs credentials."""
import argparse
import asyncio
import json
import statistics
import struct
import time
from pathlib import Path
import aiohttp


def percentile(values, q):
    values = sorted(values)
    return round(values[min(len(values)-1, int((len(values)-1)*q))], 3) if values else None


async def measure(args):
    values = {}
    for line in Path(args.env).read_text().splitlines():
        if '=' in line and not line.startswith('#'):
            k,v=line.split('=',1);values[k]=v
    token=values['SBX_ADMIN_TOKEN']
    headers={'Authorization':'Bearer '+token}
    base=args.origin.rstrip('/')
    output=Path(args.output);output.parent.mkdir(parents=True,exist_ok=True)
    samples, frames, gaps, sequences, errors = [], [], [], [], []
    started=time.monotonic()
    deadline=started+args.seconds
    async with aiohttp.ClientSession(headers=headers,timeout=aiohttp.ClientTimeout(total=8)) as http:
        async def poll():
            while time.monotonic()<deadline:
                try:
                    async with http.get(base+'/api/admin/stats') as r:
                        r.raise_for_status();d=await r.json()
                    c=next((x for x in d['cameras'] if x['id']==args.camera),None)
                    if c:
                        samples.append({'elapsed_s':round(time.monotonic()-started,3),'camera':c,
                                        'infer_ms_p50':d['server'].get('infer_ms_p50')})
                except (aiohttp.ClientError,asyncio.TimeoutError,ValueError):
                    errors.append('stats unavailable')
                await asyncio.sleep(1)
        async def stream():
            last=None
            try:
                async with http.ws_connect(base.replace('https://','wss://')+'/api/admin/live/'+args.camera,
                        heartbeat=20,max_msg_size=2*1024*1024,compress=0) as ws:
                    while time.monotonic()<deadline:
                        try:
                            message=await ws.receive(timeout=min(5,max(.1,deadline-time.monotonic())))
                        except asyncio.TimeoutError:
                            continue
                        if message.type==aiohttp.WSMsgType.BINARY:
                            n=struct.unpack_from('<I',message.data)[0]
                            m=json.loads(message.data[4:4+n]);now=time.monotonic()
                            if last is not None:gaps.append(now-last)
                            last=now
                            frames.append(now-started);sequences.append(m['seq'])
                            await ws.send_json({'type':'frame_ack','camera':args.camera,'seq':m['seq']})
                        elif message.type in (aiohttp.WSMsgType.ERROR,aiohttp.WSMsgType.CLOSED):
                            errors.append('live connection closed');break
            except (aiohttp.ClientError,asyncio.TimeoutError,ValueError):
                errors.append('live unavailable')
        await asyncio.gather(poll(),stream())
    duration=time.monotonic()-started
    windows=[s['camera'].get('window') or {} for s in samples]
    first=samples[0]['camera']['totals'] if samples else {}
    last=samples[-1]['camera']['totals'] if samples else {}
    totals={k:last.get(k,0)-first.get(k,0) for k in ('rx','done','dropped','late','errors','bad','connects')}
    span=samples[-1]['elapsed_s']-samples[0]['elapsed_s'] if len(samples)>1 else 0
    summary={'label':args.label,'camera':args.camera,'duration_s':round(duration,2),
             'gateway_modes':sorted({s['camera'].get('gateway') for s in samples}),
             'settings':{k:samples[-1]['camera'].get(k) for k in ('fps','framesize','quality')} if samples else {},
             'rx_fps_mean':round(statistics.mean([w['rx_fps'] for w in windows if w.get('rx_fps') is not None]),2) if windows else None,
             'done_fps_mean':round(statistics.mean([w['done_fps'] for w in windows if w.get('done_fps') is not None]),2) if windows else None,
             'viewer_frames':len(frames),'viewer_fps':round(len(frames)/duration,2),
             'viewer_gap_p50_s':percentile(gaps,.5),'viewer_gap_p95_s':percentile(gaps,.95),
             'viewer_gap_max_s':round(max(gaps),3) if gaps else None,
             'server_latency_p50_ms':percentile([w['latency_ms_p50'] for w in windows if w.get('latency_ms_p50') is not None],.5),
             'server_latency_p95_ms':percentile([w['latency_ms_p95'] for w in windows if w.get('latency_ms_p95') is not None],.95),
             'totals_delta':totals,'errors':errors}
    summary.update(counter_span_s=round(span,3),
                   rx_fps_from_counts=round(totals['rx']/span,2) if span else None,
                   done_fps_from_counts=round(totals['done']/span,2) if span else None,
                   frame_kb_mean=round(statistics.mean([w['frame_kb'] for w in windows if w.get('frame_kb') is not None]),2) if windows else None)
    output.write_text(json.dumps({'summary':summary,'samples':samples,'frame_elapsed_s':frames,
                                  'frame_sequences':sequences},indent=2))
    print(json.dumps(summary,indent=2),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--origin',required=True);p.add_argument('--env',required=True)
    p.add_argument('--camera',default='cam-3');p.add_argument('--seconds',type=int,default=180)
    p.add_argument('--label',required=True);p.add_argument('--output',required=True)
    asyncio.run(measure(p.parse_args()))

#!/usr/bin/env python3
"""Roboflow Cloud Streaming jobs + Live Results recorder (runs on the STB).

  python3 rf_live.py jobs                         active jobs of the workspace
  python3 rf_live.py stop JOB_ID                  cancel a job
  python3 rf_live.py run --cam cam-3 --seconds 180 --out /tmp/p0
        start a job on the camera's source, record every Live Results message
        to <out>/results-<cam>.jsonl (with local receive time t_recv), then
        cancel the job, also on errors and Ctrl-C/SIGTERM (it bills per hour)
  python3 rf_live.py record JOB_ID --seconds 60 --out /tmp/p0 [--cam cam-3]

Settings come from the environment (e.g. `set -a; . /opt/relay/relay.env`):
ROBOFLOW_API_KEY (secret, never printed), ROBOFLOW_WORKSPACE,
ROBOFLOW_WORKFLOW, ROBOFLOW_SOURCE_CAM_<N>. The results token and eventsUrl
are credentials too and are not printed. API: docs.roboflow.com
deployment/roboflow-cloud/cloud-streaming (run-a-workflow, live-results).
"""
import argparse
import asyncio
import json
import os
import signal
import sys
import time
import uuid
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, WSMsgType

API = 'https://api.roboflow.com'
ACTIVE = {'queued', 'claimed', 'running', 'waiting', 'blocked'}
ENDED = {'stopped', 'completed', 'cancelled', 'error'}


def env(name, default=None):
    value = os.environ.get(name, default)
    if value is None:
        sys.exit(f'{name} not set (source /opt/relay/relay.env)')
    return value.strip()


class Roboflow:
    def __init__(self, http):
        self.http = http
        self.ws = env('ROBOFLOW_WORKSPACE', 'muhammads-workspace-fn7q9')
        self.headers = {'Authorization': f'Bearer {env("ROBOFLOW_API_KEY")}', 'Content-Type': 'application/json'}

    async def call(self, method, path, body=None, headers=None):
        return await asyncio.wait_for(self._call(method, path, body, headers), timeout=30)

    async def _call(self, method, path, body=None, headers=None):
        async with self.http.request(method, f'{API}/{self.ws}{path}', json=body,
                                     headers={**self.headers, **(headers or {})}) as r:
            text = await r.text()
            try:
                data = json.loads(text) if text else {}
            except ValueError:
                data = {'raw': text[:300]}
            if r.status >= 400:
                raise RuntimeError(f'{method} {path}: HTTP {r.status} {str(data)[:300]}')
            return data

    async def jobs(self):
        return (await self.call('GET', '/video-jobs/v1')).get('jobs', [])

    async def job(self, job_id):
        return (await self.call('GET', f'/video-jobs/v1/{job_id}'))['job']

    async def start(self, source, max_fps=None, spec=None):
        body = {'purpose': 'deployment', 'recoveryPolicy': 'none', 'mode': 'stream', 'processorSize': 'gpu-s-v1'}
        if spec:  # inline Workflow (e.g. relay/workflow-framecode.json); the saved Workflow stays untouched
            body['workflowSpecification'] = spec
        else:
            body['workflowUrl'] = env('ROBOFLOW_WORKFLOW', 'apd-stream-3cam-1795700240866')
        if max_fps:
            body['maxFps'] = max_fps
        key = f'p0-{uuid.uuid4().hex[:16]}'
        return (await self.call('POST', f'/video-sources/v1/{source}/jobs', body, {'Idempotency-Key': key}))['job']

    async def cancel(self, job_id):
        return await self.call('POST', f'/video-jobs/v1/{job_id}/cancel', {})

    async def subscribe(self, job_id):
        return await self.call('POST', f'/video-jobs/v1/{job_id}/results/subscribe', {})


def short(job):
    return {k: job.get(k) for k in ('id', 'sourceId', 'sourceName', 'state', 'purpose', 'executionGeneration',
                                    'processorSize', 'processingPrice', 'createdAt', 'error') if job.get(k) is not None}


async def record(rf, job_id, seconds, out_file, stop_event):
    """Follows the job's feed (subscribe, connect, resume with after=seq) until seconds pass or the job ends."""
    end = time.monotonic() + seconds
    last_seq, generation, n_results, n_gaps, backoff = None, None, 0, 0, 1
    with open(out_file, 'a', buffering=1) as out:
        while time.monotonic() < end and not stop_event.is_set():
            grant = await rf.subscribe(job_id)
            if grant.get('ended'):
                out.write(json.dumps({'type': 'local', 'ev': 'ended', 't_recv': time.time(),
                                      'successor': grant.get('successorJobId')}) + '\n')
                break
            if 'retryAfterSeconds' in grant:
                await asyncio.sleep(min(float(grant['retryAfterSeconds']), 10))
                continue
            url = grant['eventsUrl'] + (f'&after={last_seq}' if last_seq is not None else '')
            try:
                async with rf.http.ws_connect(url, headers={'Authorization': f'Bearer {grant["accessToken"]}'},
                                              heartbeat=None, max_msg_size=8 << 20) as feed:
                    backoff = 1
                    while time.monotonic() < end and not stop_event.is_set():
                        try:
                            msg = await feed.receive(timeout=min(5, max(0.1, end - time.monotonic())))
                        except asyncio.TimeoutError:
                            continue
                        if msg.type != WSMsgType.TEXT:
                            if msg.type in (WSMsgType.CLOSE, WSMsgType.CLOSED, WSMsgType.ERROR):
                                break
                            continue
                        t_recv = time.time()
                        data = json.loads(msg.data)
                        kind = data.get('type')
                        if kind == 'hello':
                            if generation is not None and data.get('executionGeneration') != generation:
                                last_seq = None  # job restarted: numbering began again
                            generation = data.get('executionGeneration')
                        elif kind == 'result':
                            last_seq = data.get('seq')
                            n_results += 1
                        elif kind == 'gap':
                            n_gaps += 1
                        data['t_recv'] = round(t_recv, 3)
                        out.write(json.dumps(data, separators=(',', ':')) + '\n')
                        if kind == 'end':
                            return n_results, n_gaps
            except Exception as error:  # reconnect on any feed error
                out.write(json.dumps({'type': 'local', 'ev': 'feed_error', 'error': repr(error)[:200],
                                      't_recv': time.time()}) + '\n')
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)
    return n_results, n_gaps


async def wait_state(rf, job_id, want, timeout):
    end = time.monotonic() + timeout
    job = await rf.job(job_id)
    while job.get('state') not in want and time.monotonic() < end:
        await asyncio.sleep(3)
        job = await rf.job(job_id)
    return job


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='cmd', required=True)
    sub.add_parser('jobs')
    p = sub.add_parser('stop')
    p.add_argument('job')
    for name in ('run', 'record'):
        p = sub.add_parser(name)
        if name == 'record':
            p.add_argument('job')
        p.add_argument('--cam', default='cam-3')
        p.add_argument('--seconds', type=float, default=180)
        p.add_argument('--out', default='/tmp/p0')
        if name == 'run':
            p.add_argument('--max-fps', type=float)
            p.add_argument('--spec', help='JSON file with {"specification": ...} to run inline')
            p.add_argument('--force', action='store_true', help='start even if the source already has an active job')
            p.add_argument('--start-timeout', type=float, default=240)
    args = parser.parse_args()

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)

    # no total timeout: it would also cut the long-lived results WebSocket
    async with ClientSession(timeout=ClientTimeout(total=None, sock_connect=15)) as http:
        rf = Roboflow(http)
        if args.cmd == 'jobs':
            for job in await rf.jobs():
                if job.get('state') in ACTIVE:
                    print(json.dumps(short(job)))
            return
        if args.cmd == 'stop':
            await rf.cancel(args.job)
            print(json.dumps(short(await wait_state(rf, args.job, ENDED, 60))))
            return
        Path(args.out).mkdir(parents=True, exist_ok=True)
        out_file = Path(args.out) / f'results-{args.cam}.jsonl'
        if args.cmd == 'record':
            print(await record(rf, args.job, args.seconds, out_file, stop_event))
            return
        source = env('ROBOFLOW_SOURCE_' + args.cam.upper().replace('-', '_'))
        busy = [j for j in await rf.jobs() if j.get('sourceId') == source and j.get('state') in ACTIVE]
        if busy and not args.force:
            sys.exit(f'source of {args.cam} already has active job(s): {[short(j) for j in busy]}')
        spec = None
        if args.spec:
            loaded = json.loads(Path(args.spec).read_text())
            spec = loaded.get('specification', loaded)
        job = await rf.start(source, args.max_fps, spec)
        job_id = job['id']
        print('started', json.dumps(short(job)), flush=True)
        try:
            job = await wait_state(rf, job_id, {'running'} | ENDED, args.start_timeout)
            print('state', json.dumps(short(job)), flush=True)
            if job.get('state') == 'running' and not stop_event.is_set():
                t0 = time.time()
                n, gaps = await record(rf, job_id, args.seconds, out_file, stop_event)
                print(f'recorded {n} results, {gaps} gaps in {time.time() - t0:.0f} s -> {out_file}', flush=True)
        finally:
            try:
                await rf.cancel(job_id)
            except Exception as error:
                print('CANCEL FAILED, stop it by hand:', job_id, repr(error)[:200], flush=True)
            job = await wait_state(rf, job_id, ENDED, 90)
            print('final', json.dumps(short(job)), flush=True)


if __name__ == '__main__':
    asyncio.run(main())

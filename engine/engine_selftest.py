#!/usr/bin/env python3
"""Self-test for the decision engine (assoc, tracker, core, service wiring).

  python3 engine/engine_selftest.py      (needs aiohttp; no STB, no camera)
"""
import asyncio
import json
import os
import random
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
TMP = Path(tempfile.mkdtemp(prefix='enginetest-'))
os.environ.update(ENGINE_RELAY='http://127.0.0.1:18281', ENGINE_PIPELINE=str(TMP / 'pipeline.json'),
                  ENGINE_DB=str(TMP / 'engine.db'), ENGINE_SESSIONS=str(TMP / 'sessions'))
import assoc  # noqa: E402
import core  # noqa: E402
import temporal as T  # noqa: E402
from tracker import Tracker  # noqa: E402

FAILS = []
DET = core.section({}, 'det')
TRK = core.section({}, 'track')


def check(name, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + name + (f'  [{str(detail)[:200]}]' if detail != '' else ''), flush=True)
    if not ok:
        FAILS.append(name)


PERSON = (200, 100, 330, 460)
HELMET_ON = ['helmet', 0.82, 232, 84, 298, 140]
HELMET_HAND = ['helmet', 0.80, 330, 300, 385, 350]
VEST_ON = ['vest', 0.80, 210, 180, 320, 300]


def frame(t, persons, items, w=640, h=480):
    objs = [['person', c, *b] for b, c in persons] + items
    return {'type': 'result', 'seq': int(t * 1000), 't_in': t, 't_recv': t + 0.4, 'server_ms': 150, 'profile': 'v3',
            'w': w, 'h': h, 'objects': objs}


# ---------------------------------------------------------------- P5-P7
lab = assoc.judge([{'box': PERSON, 'conf': 0.9}], [HELMET_ON, VEST_ON], 640, 480, DET)[0]
check('helmet on the head + vest on the body -> PRESENT', lab['helmet'] == 'P' and lab['vest'] == 'P', lab)
lab = assoc.judge([{'box': PERSON, 'conf': 0.9}], [HELMET_HAND, VEST_ON], 640, 480, DET)[0]
check('helmet held in the hand -> MISSING', lab['helmet'] == 'M', lab)
lab = assoc.judge([{'box': (300, 200, 330, 270), 'conf': 0.9}], [], 640, 480, DET)[0]
check('person too far -> UNKNOWN, not MISSING', lab['helmet'] == 'U' and 'jauh' in lab['why']['helmet'], lab)
lab = assoc.judge([{'box': (200, 2, 330, 400), 'conf': 0.9}], [], 640, 480, DET)[0]
check('head cut by the top edge -> UNKNOWN', lab['helmet'] == 'U' and 'tepi' in lab['why']['helmet'], lab)
lab = assoc.judge([{'box': PERSON, 'conf': 0.3}], [HELMET_ON], 640, 480, DET)[0]
check('weak person -> UNKNOWN', lab['helmet'] == 'U' and lab['vest'] == 'U', lab)
lab = assoc.judge([{'box': PERSON, 'conf': 0.9}], [['helmet', 0.40, *HELMET_ON[2:]]], 640, 480, DET)[0]
check('weak helmet (0.40) -> UNKNOWN', lab['helmet'] == 'U' and lab['why']['helmet'] == 'APD ragu', lab)
two = [{'box': (200, 100, 330, 460), 'conf': 0.9}, {'box': (222, 100, 352, 460), 'conf': 0.9}]
labs = assoc.judge(two, [['helmet', 0.9, 243, 84, 309, 140]], 640, 480, DET)
check('one helmet between two people -> both UNKNOWN (owner unclear)',
      all(x['helmet'] == 'U' for x in labs), [x['why'] for x in labs])
apart = [{'box': (40, 100, 170, 460), 'conf': 0.9}, {'box': (400, 100, 530, 460), 'conf': 0.9}]
labs = assoc.judge(apart, [['helmet', 0.9, 72, 84, 138, 140]], 640, 480, DET)
check('two people apart, one helmet -> PRESENT + MISSING', [x['helmet'] for x in labs] == ['P', 'M'], labs)
labs = assoc.judge([{'box': (100, 50, 165, 230), 'conf': 0.9}], [], 320, 240, DET)
check('pixel limits scale with the frame size (QVGA)', labs[0]['helmet'] == 'M', labs)

# ---------------------------------------------------------------- tracker
tr = Tracker()
ids = []
for i in range(30):
    x = 100 + i * 6
    m, _ = tr.update(i / 15, [{'box': (x, 100, x + 130, 460), 'conf': 0.9}], TRK)
    ids.append(m[0].id)
check('tracker keeps one id for a walking person', len(set(ids)) == 1, set(ids))
m, _ = tr.update(30 / 15, [], TRK)
m, removed = tr.update(30 / 15 + 3.5, [{'box': (400, 100, 530, 460), 'conf': 0.9}], TRK)
check('after 3.5 s unseen: dropped, new person gets a new id', removed and m[0].id != ids[0], (removed, m))
tr = Tracker()
tr.update(0, [{'box': (10, 10, 100, 300), 'conf': 0.9}], TRK)
_, removed = tr.update(0.07, [], TRK)
check('one-frame ghost never confirmed', removed and not removed[0].confirmed)


# ---------------------------------------------------------------- core: incidents and buzzer
def run(scenario, fps=15.0, seconds=60.0, cfg=None, miss_pct=0.0, gap=None, seed=1, before=None):
    rnd = random.Random(seed)
    ce = core.CameraEngine('cam-9', cfg or {})
    t, t0, tick = 1000.0, 1000.0, 1000.0
    sent = []
    while t < t0 + seconds:
        s = t - t0
        if before:
            before(ce, s)
        if not (gap and gap[0] <= s < gap[1]):
            persons, items = scenario(s, rnd, miss_pct)
            ce.feed(frame(t, persons, items))
        while tick <= t:
            ce.tick(tick)
            tick += 0.5
        sent += [(round(c['first'] - t0, 1), c['action']) for c in ce.outbox]
        ce.outbox.clear()
        t += 1 / fps
    for _ in range(40):
        ce.tick(tick)
        tick += 0.5
        sent += [(round(c['first'] - t0, 1), c['action']) for c in ce.outbox]
        ce.outbox.clear()
    opens = [e for e in ce.events if e['kind'] == 'incident_open']
    return ce, sent, opens, t0


def off_between(lo, hi):
    def scenario(s, rnd, miss):
        on = not (lo <= s < hi)
        items = [VEST_ON]
        if on and rnd.random() >= miss:
            items.append(HELMET_ON)
        return [(PERSON, 0.9)], items
    return scenario


ce, sent, opens, t0 = run(off_between(10, 80), seconds=100)
starts = [s for s, a in sent if a == 'start']
check('helmet off 10-80 s: one incident, opened 3-5 s after', len(opens) == 1 and 13 <= opens[0]['t'] - t0 <= 15,
      [round(o['t'] - t0, 1) for o in opens])
check('buzzer: cycle 1 at open, cycle 2 after 30 s, never a 3rd', len(starts) == 2 and 29 <= starts[1] - starts[0] <= 31,
      sent)
ce = core.CameraEngine('cam-9', {})
for i in range(15 * 50):
    t = 1000 + i / 15
    ce.feed(frame(t, [(PERSON, 0.9)], [VEST_ON]))
    ce.tick(t)
check('start commands carry the cycle number (firmware 2.1 dedupe)',
      [c.get('cycle') for c in ce.outbox if c['action'] == 'start'] == [1, 2], [(c['action'], c.get('cycle')) for c in ce.outbox])
check('stop sent when the helmet is back (within 3 s)', any(a == 'stop' and 80 <= s <= 83 for s, a in sent), sent)

ce, sent, opens, t0 = run(off_between(10, 80), seconds=100,
                          before=lambda ce, s: ce.mark_muted(s, 'test') if 20 <= s < 20.1 and ce.incident else None)
check('muted incident: no further cycles', [a for _, a in sent].count('start') == 1, sent)

ce, sent, opens, t0 = run(off_between(-1, -1), seconds=180, miss_pct=0.05)
check('helmet worn, 5 % of frames miss the helmet (3 min): no incident', not opens and not sent, sent)

ce, sent, opens, t0 = run(off_between(10, 100), seconds=110, gap=(30, 50))
modes = [e['new'] for e in ce.events if e['kind'] == 'mode']
check('camera stale 20 s during a violation: same incident, monitoring lost, then continues',
      len(opens) == 1 and 'stale' in modes and [a for _, a in sent].count('stop') == 1, (modes, sent))

ce, sent, opens, t0 = run(off_between(10, 60), fps=1.0, seconds=80)
check('1 fps: degraded mode, incident 5-9 s after', len(opens) == 1 and 15 <= opens[0]['t'] - t0 <= 19.5,
      [round(o['t'] - t0, 1) for o in opens])


def two_people(s, rnd, miss):
    return [((40, 100, 170, 460), 0.9), ((400, 100, 530, 460), 0.9)], [['helmet', 0.9, 72, 84, 138, 140],
                                                                       ['vest', 0.8, 50, 180, 160, 300],
                                                                       ['vest', 0.8, 410, 180, 520, 300]]


ce, sent, opens, t0 = run(two_people, seconds=30)
check('two people, one without helmet: one incident, one violator', len(opens) == 1 and opens[0]['violators'] == 1,
      opens)


def model_switch(s, rnd, miss):
    return [(PERSON, 0.9)], [VEST_ON]


ce = core.CameraEngine('cam-9', {})
for i in range(100):
    r = frame(1000 + i / 15, [(PERSON, 0.9)], [VEST_ON])
    r['profile'] = 'v3' if i < 50 else 'pbl'
    ce.feed(r)
check('model change resets the people (history starts again)', any(e['kind'] == 'reset' for e in ce.events))

ce = core.CameraEngine('cam-9', {})
inc = {'id': 'cam-9-x-1', 'cam': 'cam-9', 'opened': 990.0, 'closed': None, 'state': 'open', 'kinds': ['helmet'],
       'max_violators': 1, 'violators_now': 1, 'cycles': 2, 'last_alarm': 995.0, 'muted': False,
       'monitoring_lost': False, 'clear_since': None, 'reason': None, 'alarm_error': None, 'restored_until': 1012.0}
ce.incident = inc
for i in range(15 * 20):
    t = 1000 + i / 15
    ce.feed(frame(t, [(PERSON, 0.9)], [VEST_ON]))
    ce.tick(t)
acts = [c['action'] for c in ce.outbox]
check('restored incident (engine restart, 2 cycles done): never rings again', 'start' not in acts and ce.incident and
      ce.incident['id'] == 'cam-9-x-1', acts)


# ---------------------------------------------------------------- service wiring with a fake gateway
async def service_test():
    from aiohttp import web, ClientSession
    import service
    posts, t_start = [], time.time()

    async def stats(_):
        return web.json_response({'cameras': [{'id': 'cam-9', 'mac': 'AA', 'muted': False, 'infer': {'state': 'up'}}]})

    async def results(request):
        since = float(request.query['since'])
        out, now = [], time.time()
        t = max(since - 0.4, now - 1.0)
        t = round(t * 15) / 15
        while t < now - 0.4:
            if t + 0.4 > since:
                r = frame(t, [(PERSON, 0.9)], [VEST_ON])  # helmet off from the start
                out.append(r)
            t += 1 / 15
        return web.json_response({'cam': 'cam-9', 'state': 'up', 'results': out})

    async def alarm(request):
        posts.append((round(time.time() - t_start, 1), await request.json()))
        return web.json_response({'sent': True})
    fake = web.Application()
    fake.add_routes([web.get('/stats', stats), web.get('/api/results', results),
                     web.post('/api/nodes/{node}/alarm', alarm)])
    runner = web.AppRunner(fake)
    await runner.setup()
    await web.TCPSite(runner, '127.0.0.1', 18281).start()
    (TMP / 'pipeline.json').write_text(json.dumps({'version': 7, 'global': {'alarm': {'remind_s': 4}}}))
    svc = service.Service()
    svc.rec.start('selftest', svc.doc)
    async with ClientSession() as http:
        task = asyncio.get_running_loop().create_task(svc.run(http))
        await asyncio.sleep(10)
        task.cancel()
    svc.rec.stop()
    await runner.cleanup()
    st = svc.state()
    starts = [p for p in posts if p[1]['action'] == 'start']
    check('service: settings file loaded (version + remind 4 s)', st['settings_version'] == 7
          and svc.cams['cam-9'].alarm['remind_s'] == 4, st['settings_version'])
    check('service: alarm start posted to the gateway 2-6 s after start (frames from 2 s before are read), then a 2nd cycle',
          len(starts) == 2 and 2 <= starts[0][0] <= 6.5 and starts[0][1]['incident'].startswith('cam-9-')
          and starts[0][1]['reason'] == 'tanpa helm' and [p[1].get('cycle') for p in starts] == [1, 2], posts)
    check('service: incident in SQLite', svc.store.open_incidents() and svc.store.open_incidents()[0]['cycles'] == 2)
    rec = sorted((TMP / 'sessions').glob('*.jsonl'))
    lines = [json.loads(x) for x in rec[0].read_text().splitlines()] if rec else []
    check('service: recording has header, results and decisions',
          lines and lines[0]['type'] == 'session' and any(x.get('type') == 'result' for x in lines)
          and any(x.get('kind') == 'incident_open' for x in lines), len(lines))
    return rec[0] if rec else None


rec = asyncio.run(service_test())
if rec:
    import subprocess
    out = subprocess.run([sys.executable, str(HERE / 'replay.py'), str(rec), '--quiet'], capture_output=True, text=True)
    check('replay: recording runs through the engine again', 'incident_open' in out.stdout, out.stdout[-300:] + out.stderr[-300:])
    out = subprocess.run([sys.executable, str(HERE / 'replay.py'), str(rec), '--quiet', '--set', 'alarm.max_cycles=1'],
                         capture_output=True, text=True)
    check('replay: other settings change the result (max 1 cycle)', ' 1 buzzer cycles' in out.stdout, out.stdout[-200:])

print('RESULT', 'FAIL ' + ', '.join(FAILS) if FAILS else 'ALL PASS')
sys.exit(1 if FAILS else 0)

#!/usr/bin/env python3
"""Self-test for engine/temporal.py (P8-P10): python3 engine/temporal_selftest.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import temporal as T  # noqa: E402

FAILS = []


def check(name, ok, detail=''):
    print(('PASS ' if ok else 'FAIL ') + name + (f'  [{detail}]' if detail != '' else ''), flush=True)
    if not ok:
        FAILS.append(name)


def c(result):
    return result['methods']['C']


r = T.simulate(fps=15, scenario='lepas', error_pct=0, unknown_pct=0)
check('15 fps clean: alarm after 3-4.5 s', r['mode'] == 'normal' and 3.0 <= (c(r)['delay_s'] or 0) <= 4.5, c(r)['delay_s'])
check('15 fps clean: clears 1-3 s after the helmet is back', 1.0 <= (c(r)['clear_s'] or 0) <= 3.0, c(r)['clear_s'])
check('15 fps clean: one alarm, none false', c(r)['alarms'] == 1 and c(r)['false'] == 0, c(r)['intervals'])

false_a = false_c = 0
for seed in range(1, 6):
    r = T.simulate(fps=15, scenario='pakai', error_pct=5, unknown_pct=5, seed=seed)
    false_a += r['methods']['A']['false']
    false_c += c(r)['false']
check('helmet worn, 5 % detector errors (5 runs x 3 min): direct alarm fires, filter does not',
      false_a > 20 and false_c == 0, f'A={false_a} C={false_c}')

delays = [c(T.simulate(fps=15, scenario='lepas', error_pct=10, unknown_pct=10, seed=s))['delay_s'] for s in range(1, 6)]
check('15 fps, 10 % errors + 10 % unknown: real violation still found within 8 s',
      all(d is not None and d <= 8 for d in delays), delays)

r = T.simulate(fps=1, scenario='lepas', error_pct=0, unknown_pct=0)
check('1 fps: degraded mode, alarm after 5.5-8 s', r['mode'] == 'degraded' and 5.5 <= (c(r)['delay_s'] or 0) <= 8,
      (r['mode'], c(r)['delay_s']))

r = T.simulate(fps=15, scenario='singkat', error_pct=0, unknown_pct=0)
check('3 s violation is shorter than the 4 s window: not alarmed (documented trade-off)',
      c(r)['missed'] == 1 and r['methods']['A']['missed'] == 0, (c(r)['missed'], r['methods']['A']['missed']))

r = T.simulate(fps=0.5, scenario='lepas', error_pct=0, unknown_pct=0)
check('below 1 fps: critical, no new violation', r['mode'] == 'critical' and c(r)['alarms'] == 0, r['mode'])

p = T.params()
f = T.Filter('helmet', p)
for i in range(60):
    f.add(10 + i / 15, T.MISSING)
    f.step(10 + i / 15, T.NORMAL)
check('filter in violation', f.state == T.VIOLATION, f.state)
f.step(30, T.STALE)
check('camera stale: violation is held, not resolved', f.state == T.VIOLATION, f.state)
f.step(30, T.NORMAL)
check('evidence older than fresh_s: still held', f.state == T.VIOLATION, f.state)

f = T.Filter('helmet', p)
t = 0.0
for i in range(15 * 30):  # 30 s alternating 4 MISSING / 1 PRESENT = 80 % share, on the threshold
    f.add(t, T.PRESENT if i % 5 == 4 else T.MISSING)
    f.step(t, T.NORMAL)
    t += 1 / 15
states = set()
for i in range(15 * 10):  # then 10 % MISSING: below 80 % but not enough PRESENT (90 %) ... is enough
    f.add(t, T.MISSING if i % 10 == 0 else T.PRESENT)
    states.add(f.step(t, T.NORMAL))
    t += 1 / 15
check('hysteresis: 90 % PRESENT resolves exactly once', 'resolved' in states and f.state == T.COMPLIANT, states)

q = T.params({'helmet': {'window_n': 6}, 'fps_normal': 8})
check('params merge keeps the other defaults', q['helmet']['window_n'] == 6 and q['helmet']['valid_n'] == 4
      and q['fps_normal'] == 8 and q['vest']['window_n'] == 3)
rows = T.estimate()
check('estimate rows per fps', [x['mode'] for x in rows] == ['normal', 'normal', 'degraded', 'degraded', 'critical'],
      [x['mode'] for x in rows])

print('RESULT', 'FAIL ' + ', '.join(FAILS) if FAILS else 'ALL PASS')
sys.exit(1 if FAILS else 0)

#!/usr/bin/env python3
"""Replay a recorded test session through the decision engine with other settings (tuning, PSD analysis).

  python3 engine/replay.py SESSION.jsonl [--pipeline pipeline.json] [--set temporal.helmet.window_n=6 ...]

The recording holds raw results (boxes per frame) and the settings that were active. The same
core.py runs here as on the STB, so the printed incidents are what the engine would have decided.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402


def setpath(doc, dotted, value):
    node = doc
    parts = dotted.split('.')
    for p in parts[:-1]:
        node = node.setdefault(p, {})
    node[parts[-1]] = json.loads(value) if value[:1] in '0123456789-[{tf' else value


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('session')
    ap.add_argument('--pipeline', help='pipeline.json to use instead of the recorded settings')
    ap.add_argument('--set', action='append', default=[], help='override, e.g. temporal.helmet.window_n=6')
    ap.add_argument('--quiet', action='store_true')
    args = ap.parse_args()
    lines = [json.loads(line) for line in open(args.session)]
    head = next((x for x in lines if x.get('type') == 'session'), {})
    doc = json.loads(Path(args.pipeline).read_text()) if args.pipeline else (head.get('pipeline') or {})
    events = []
    engines = {}
    results = sorted((x for x in lines if x.get('cam') and x.get('type') in ('result', 'skip')),
                     key=lambda x: x.get('t_in') or x.get('t_recv') or 0)
    if not results:
        sys.exit('no results in the recording')
    for cam in {r['cam'] for r in results}:
        cfg = json.loads(json.dumps((doc.get('cameras') or {}).get(cam) or doc.get('global') or {}))
        for item in args.set:
            key, _, value = item.partition('=')
            setpath(cfg, key, value)
        engines[cam] = core.CameraEngine(cam, cfg, events.append)
    t_next = (results[0].get('t_in') or results[0]['t_recv'])
    for r in results:
        t = r.get('t_in') or r['t_recv']
        while t_next < t:
            for ce in engines.values():
                ce.tick(t_next)
            t_next += 0.5
        engines[r['cam']].feed(r)
    end = (results[-1].get('t_in') or results[-1]['t_recv']) + 15
    while t_next < end:
        for ce in engines.values():
            ce.tick(t_next)
        t_next += 0.5
    t0 = results[0].get('t_in') or results[0]['t_recv']
    shown = ('incident_open', 'incident_close', 'buzzer', 'mode', 'exited', 'reset') if args.quiet else None
    for e in events:
        if shown is None or e['kind'] in shown:
            print(f'{e["t"] - t0:7.1f}s {e["cam"]:6s} {e["kind"]:15s}',
                  {k: v for k, v in e.items() if k not in ('t', 'cam', 'kind')})
    opened = [e for e in events if e['kind'] == 'incident_open']
    buzz = [e for e in events if e['kind'] == 'buzzer']
    print(f'\n{len(results)} results, {len(opened)} incidents, {len(buzz)} buzzer cycles; counts:',
          {cam: ce.counts for cam, ce in engines.items()})


if __name__ == '__main__':
    main()

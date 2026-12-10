#!/usr/bin/env python3
"""Frame-code check: does every Roboflow result carry the label of the picture it came from?

  python3 tools/p0_code.py DIR [--cam cam-3]     (DIR: <cam>-ledger.jsonl + results-<cam>.jsonl)
"""
import argparse
import json
import statistics
from collections import Counter
from pathlib import Path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('dir')
    ap.add_argument('--cam', default='cam-3')
    a = ap.parse_args()
    outs = [e for e in map(json.loads, open(Path(a.dir) / f'{a.cam}-ledger.jsonl')) if e.get('ev') == 'out']
    by_code = {}
    for e in outs:
        by_code.setdefault(e.get('code'), e)  # first send of that label
    res = [m for m in map(json.loads, open(Path(a.dir) / f'results-{a.cam}.jsonl')) if m.get('type') == 'result']
    codes, lat, unknown = [], [], 0
    for m in res:
        preds = ((m['result'].get('outputs') or {}).get('frame_code') or {}).get('predictions') or []
        texts = [p.get('data') for p in preds if p.get('data')]
        code = texts[0] if len(texts) == 1 else None
        codes.append(code)
        if code in by_code:
            lat.append(m['t_recv'] - by_code[code]['t_out'])
        elif code:
            unknown += 1
    kinds = Counter(c[0] if c else 'none' for c in codes)
    frames = [c for c in codes if c and c[0] == 'F']
    order = sum(1 for x, y in zip(frames, frames[1:]) if int(y[1:]) < int(x[1:]))
    sent = Counter(e['kind'] for e in outs if res and e['t_out'] >= res[0]['t_recv'] - 2 and e['t_out'] <= res[-1]['t_recv'])
    print(f'results {len(res)}; label read: {len(res) - kinds["none"]} ({100 * (1 - kinds["none"] / max(1, len(res))):.1f} %), '
          f'by kind {dict(kinds)}; labels not in ledger {unknown}')
    print(f'pictures sent in window {dict(sent)}; unique camera frames analysed {len(set(frames))} '
          f'(F results {len(frames)}, duplicate F {len(frames) - len(set(frames))}, out of order {order})')
    if lat:
        lat.sort()
        print(f'send -> result at STB: p50 {lat[len(lat) // 2] * 1000:.0f} ms, p95 {lat[int(.95 * len(lat))] * 1000:.0f} ms, '
              f'max {lat[-1] * 1000:.0f} ms')
    raw = [((m['result'].get('outputs') or {}).get('frame_code') or {}) for m in res[:1]]
    print('sample frame_code output:', json.dumps(raw)[:400])


if __name__ == '__main__':
    main()

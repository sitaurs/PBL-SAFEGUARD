#!/usr/bin/env python3
"""Phase 0 analysis: how Roboflow Live Results map to the pictures we sent.

  python3 tools/p0_analyze.py DIR [--cam cam-3]

DIR holds <cam>-ledger.jsonl (publisher, PUBLISH_LEDGER_DIR) and
results-<cam>.jsonl (tools/rf_live.py). Prints: result rate, frameId steps,
Roboflow timestamp vs our send time and receive time, and for each frameId
offset K the kinds of pictures (frame / repeat / nosignal) results would map
to, so a constant mapping frameId = n + K can be confirmed or ruled out.
"""
import argparse
import bisect
import json
import statistics
from collections import Counter
from datetime import datetime
from pathlib import Path


def load(path):
    out = []
    for line in Path(path).read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def ts(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp() if value else None


def pct(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))] if values else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('dir')
    parser.add_argument('--cam', default='cam-3')
    args = parser.parse_args()
    ledger = load(Path(args.dir) / f'{args.cam}-ledger.jsonl')
    msgs = load(Path(args.dir) / f'results-{args.cam}.jsonl')
    outs = [e for e in ledger if e.get('ev') == 'out']
    ins = [e for e in ledger if e.get('ev') == 'in']
    starts = [e for e in ledger if e.get('ev') == 'ffmpeg_start']
    results = [m for m in msgs if m.get('type') == 'result']
    print(f'ledger: {len(ins)} camera frames in, {len(outs)} pictures out {dict(Counter(e["kind"] for e in outs))}, '
          f'ffmpeg starts {[(s["epoch"], s["mode"]) for s in starts]}')
    print(f'feed: {len(results)} results, {sum(m.get("type") == "gap" for m in msgs)} gaps, '
          f'hello {[(m.get("executionGeneration"), m.get("nextSeq")) for m in msgs if m.get("type") == "hello"]}, '
          f'local {[m.get("ev") for m in msgs if m.get("type") == "local"]}')
    if not results:
        return
    rows = []
    for m in results:
        r = m['result']
        preds = ((r.get('outputs') or {}).get('predictions') or {}).get('predictions') or []
        rows.append({'seq': m['seq'], 'fid': r.get('frameId'), 'ts': ts(r.get('timestamp')), 'lat': r.get('latencyMs'),
                     'recv': m['t_recv'], 'n': len(preds), 'classes': Counter(p.get('class') for p in preds),
                     'tids': [p.get('tracker_id') for p in preds if p.get('class') == 'person'],
                     'img': ((r.get('outputs') or {}).get('predictions') or {}).get('image')})
    span = rows[-1]['recv'] - rows[0]['recv']
    print(f'rate {len(rows) / span:.2f} results/s over {span:.0f} s; image {rows[0]["img"]}')
    steps = Counter(b['fid'] - a['fid'] for a, b in zip(rows, rows[1:]) if a['fid'] is not None and b['fid'] is not None)
    print(f'frameId first {rows[0]["fid"]} last {rows[-1]["fid"]}; steps {dict(steps.most_common(8))}')
    print(f'seq steps {dict(Counter(b["seq"] - a["seq"] for a, b in zip(rows, rows[1:])).most_common(5))}')
    lat = [r['lat'] for r in rows if r['lat'] is not None]
    if lat:
        print(f'latencyMs p50 {pct(lat, .5):.0f} p95 {pct(lat, .95):.0f}')
    rt = [r['recv'] - r['ts'] for r in rows if r['ts']]
    if rt:
        print(f't_recv - timestamp: p5 {pct(rt, .05):.3f} p50 {pct(rt, .5):.3f} p95 {pct(rt, .95):.3f} s')
    # timestamp vs our send time of the nearest picture
    t_outs = [e['t_out'] for e in outs]
    near = []
    for r in rows:
        if r['ts'] is None or not t_outs:
            continue
        i = bisect.bisect_left(t_outs, r['ts'])
        cands = [j for j in (i - 1, i) if 0 <= j < len(t_outs)]
        j = min(cands, key=lambda j: abs(t_outs[j] - r['ts']))
        near.append((r['ts'] - t_outs[j], outs[j]))
    if near:
        d = [x for x, _ in near]
        print(f'timestamp - nearest t_out: p5 {pct(d, .05):.3f} p50 {pct(d, .5):.3f} p95 {pct(d, .95):.3f} s; '
              f'nearest kinds {dict(Counter(e["kind"] for _, e in near))}')
    # constant offset hypothesis: frameId = n + K within the last ffmpeg epoch
    epoch = starts[-1]['epoch'] if starts else 1
    by_n = {e['n']: e for e in outs if e.get('epoch') == epoch}
    if by_n and rows[0]['fid'] is not None:
        # candidate K from timestamps: n of the picture sent closest to (timestamp - median delay)
        ks = Counter()
        delay = statistics.median(d) if near else 0
        t_list = sorted((e['t_out'], e['n']) for e in by_n.values())
        tt = [t for t, _ in t_list]
        for r in rows:
            if r['ts'] is None:
                continue
            i = min(max(bisect.bisect_left(tt, r['ts'] - delay), 0), len(tt) - 1)
            ks[r['fid'] - t_list[i][1]] += 1
        print(f'K = frameId - n (timestamp-matched), top: {ks.most_common(6)}')
        for k, _ in ks.most_common(3):
            kinds = Counter(by_n[r['fid'] - k]['kind'] if (r['fid'] - k) in by_n else 'outside' for r in rows)
            print(f'  K={k}: results map to {dict(kinds)}')
    persons = Counter(r['classes'].get('person', 0) for r in rows)
    print(f'persons per result {dict(sorted(persons.items()))}; classes total '
          f'{dict(sum((r["classes"] for r in rows), Counter()))}')
    tids = Counter(t for r in rows for t in r['tids'])
    print(f'person tracker ids {dict(tids.most_common(10))}')
    print('first results:', [(r['seq'], r['fid'], r['ts'] and round(r['ts'] % 1000, 3), round(r['recv'] % 1000, 3), r['n'])
                             for r in rows[:5]])


if __name__ == '__main__':
    main()

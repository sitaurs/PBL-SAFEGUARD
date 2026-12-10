"""Decision engine P5-P7 for one analysed frame (docs/handoff/ARSITEKTUR_DECISION_ENGINE.md section 3A).

For every tracked person and PPE kind the frame gives PRESENT, MISSING or UNKNOWN:
  P5  class-specific confidence: weak person -> UNKNOWN; PPE >= ppe_conf -> PRESENT,
      ppe_weak..ppe_conf -> UNKNOWN (weak evidence), below ppe_weak -> ignored
  P6  spatial association: a helmet is looked for in the head region (top of the person box, a bit
      wider), a vest in the body region. Score = 0.5*IoA + 0.3*centre closeness + 0.2*conf; one item
      per person (optimal assignment); an item two people claim with almost the same score makes
      both UNKNOWN
  P7  visibility: MISSING needs a region that can be judged (person near enough, region not cut by
      the frame edge, not covered by another person, not blurred); otherwise UNKNOWN.
      PRESENT needs no visibility check: a matched item is evidence on its own.
Pixel limits are on a 640-pixel-wide scale so they mean the same at QVGA / VGA / SVGA.
"""
import math
from functools import lru_cache

PRESENT, MISSING, UNKNOWN = 'P', 'M', 'U'
KINDS = ('helmet', 'vest')
HEAD_WIDEN = 0.10   # head region widened by this share of the person width on each side ...
HEAD_ABOVE = 0.10   # ... and raised above the person box by this share of its height (a helmet often sticks out)
NEAR_IOA = 0.3      # an unmatched item overlapping the region this much: UNKNOWN, never MISSING
MIN_BODY_PX = 40
BASE_W = 640


def area(b):
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def inter(a, b):
    return area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def iou(a, b):
    i = inter(a, b)
    u = area(a) + area(b) - i
    return i / u if u > 0 else 0.0


def clip(b, w, h):
    return (max(0.0, b[0]), max(0.0, b[1]), min(float(w), b[2]), min(float(h), b[3]))


def regions(box, c):
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    return {'helmet': (x1 - HEAD_WIDEN * w, y1 - HEAD_ABOVE * h, x2 + HEAD_WIDEN * w, y1 + c['head_frac'] * h),
            'vest': (x1, y1 + c['body_from'] * h, x2, y1 + c['body_to'] * h)}


def score(item, conf, region):
    a = area(item)
    if a <= 0:
        return 0.0
    ioa = inter(item, region) / a
    if ioa <= 0:
        return 0.0
    cx, cy = (item[0] + item[2]) / 2, (item[1] + item[3]) / 2
    rx, ry = (region[0] + region[2]) / 2, (region[1] + region[3]) / 2
    half = 0.5 * math.hypot(region[2] - region[0], region[3] - region[1])
    close = max(0.0, 1 - math.hypot(cx - rx, cy - ry) / half) if half > 0 else 0.0
    return 0.5 * ioa + 0.3 * close + 0.2 * conf


def assign(S, minimum):
    """person index -> item index with the highest total score; pairs below `minimum` are not allowed."""
    n = len(S)
    m = len(S[0]) if n else 0
    if not n or not m:
        return {}
    if m > 8 or n > 12:  # never seen in a classroom; keep the cost bounded
        out, used = {}, set()
        for v, i, j in sorted(((S[i][j], i, j) for i in range(n) for j in range(m)), reverse=True):
            if v < minimum:
                break
            if i not in out and j not in used:
                out[i] = j
                used.add(j)
        return out

    @lru_cache(maxsize=None)
    def best(i, used):
        if i == n:
            return 0.0, ()
        res = best(i + 1, used)
        for j in range(m):
            if not (used >> j) & 1 and S[i][j] >= minimum:
                v, rest = best(i + 1, used | (1 << j))
                if v + S[i][j] > res[0] + 1e-9:
                    res = (v + S[i][j], ((i, j),) + rest)
        return res
    return dict(best(0, 0)[1])


def hidden(i, persons, kind, regs, w, h, scale, c):
    """Why a MISSING candidate cannot be judged, or None."""
    p = persons[i]
    x1, y1, x2, y2 = p['box']
    r = regs[i][kind]
    rc = clip(r, w, h)
    rw, rh = (rc[2] - rc[0]) * scale, (rc[3] - rc[1]) * scale
    if kind == 'helmet':
        if (y2 - y1) * scale < c['min_person_h']:
            return 'terlalu jauh'
        if min(rw, rh) < c['min_head_px']:
            return 'kepala terlalu kecil'
        if y1 * scale <= c['edge_px']:
            return 'kepala terpotong tepi'
    else:
        if min(rw, rh) < MIN_BODY_PX:
            return 'badan terlalu kecil'
        if area(rc) < 0.6 * area(r):
            return 'badan terpotong tepi'
    covered = sum(inter(rc, q['box']) for k, q in enumerate(persons) if k != i) / max(1.0, area(rc))
    if covered > c['occlusion_max']:
        return 'tertutup orang lain'
    if c['sharp_min'] > 0 and p.get('sharp') is not None and p['sharp'] < c['sharp_min']:
        return 'kabur'
    return None


def judge(persons, items, w, h, c):
    """persons: [{'box', 'conf', 'sharp'}]; items: [[name, conf, x1, y1, x2, y2]]; c: the 'det' settings.

    Returns one dict per person: {'helmet': label, 'vest': label, 'why': {kind: text}, 'item': {kind: conf}}.
    """
    scale = BASE_W / w if w else 1.0
    regs = [regions(p['box'], c) for p in persons]
    out = [{'helmet': None, 'vest': None, 'why': {}, 'item': {}} for _ in persons]
    for kind in KINDS:
        its = [o for o in items if o[0] == kind and o[1] >= c['ppe_weak']]
        S = [[score(o[2:6], o[1], regs[i][kind]) for o in its] for i in range(len(persons))]
        pairs = assign(S, c['assoc_min'])
        ambiguous = set()
        for j in range(len(its)):
            col = sorted(((S[i][j], i) for i in range(len(persons)) if S[i][j] >= c['assoc_min']), reverse=True)
            if len(col) >= 2 and col[0][0] - col[1][0] < c['assoc_margin']:
                ambiguous.update(i for _, i in col[:2])
        for i, p in enumerate(persons):
            o = out[i]
            if p['conf'] < c['person_conf']:
                o[kind], o['why'][kind] = UNKNOWN, 'orang ragu'
            elif i in ambiguous:
                o[kind], o['why'][kind] = UNKNOWN, 'pemilik APD tidak jelas'
            elif i in pairs:
                conf = its[pairs[i]][1]
                o['item'][kind] = round(conf, 2)
                if conf >= c['ppe_conf']:
                    o[kind] = PRESENT
                else:
                    o[kind], o['why'][kind] = UNKNOWN, 'APD ragu'
            elif any(area(o[2:6]) and inter(o[2:6], regs[i][kind]) / area(o[2:6]) >= NEAR_IOA for o in its):
                o[kind], o['why'][kind] = UNKNOWN, 'APD dekat tapi tidak cocok'
            else:
                why = hidden(i, persons, kind, regs, w, h, scale, c)
                o[kind] = UNKNOWN if why else MISSING
                if why:
                    o['why'][kind] = why
    return out

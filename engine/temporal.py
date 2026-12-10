"""SafeGuard Adaptive Decision Engine, steps P8-P10 (docs/handoff/ARSITEKTUR_DECISION_ENGINE.md).

Per person x PPE (helmet, vest):
  P8  adaptive temporal filtering: 1 s buckets r[k] = MISSING / (MISSING + PRESENT); UNKNOWN only
      lowers the evidence count. Then a moving average (FIR, rectangular kernel) over the last K
      buckets. K follows the camera mode: normal fps -> short window, low fps -> long window.
  P9  hysteresis: a violation needs y >= ratio, recovery needs a PRESENT share >= recover_ratio.
  P10 state machine: unverified / compliant / suspected / violation / recovering;
      "resolved" is the event of leaving a violation.

Pure Python (the STB has no numpy). SGSM imports this module for the settings preview
(simulate), the engine for live decisions, so the preview shows what the engine does.
"""
import math
import random

PRESENT, MISSING, UNKNOWN = 'P', 'M', 'U'
NORMAL, DEGRADED, CRITICAL, STALE = 'normal', 'degraded', 'critical', 'stale'
UNVERIFIED, COMPLIANT, SUSPECTED, VIOLATION, RECOVERING = (
    'unverified', 'compliant', 'suspected', 'violation', 'recovering')
KINDS = ('helmet', 'vest')

# Starting values (RENCANA_DECISION_ENGINE.md S5); tuned from the test recordings.
DEFAULTS = {
    'fps_normal': 5.0,      # >= this: normal mode
    'fps_critical': 1.0,    # below this: critical (no new violations)
    'min_obs_normal': 2,    # PRESENT+MISSING needed for a bucket to count
    'min_obs_degraded': 1,
    'fresh_s': 3.0,         # newest PRESENT/MISSING older than this: no decision (state is held)
    'mode_enter_s': 3.0,    # camera mode: a worse mode must last this long before it is used ...
    'mode_exit_s': 5.0,     # ... and a better one this long (hysteresis, S0)
    'helmet': {'window_n': 4, 'valid_n': 4, 'window_d': 7, 'valid_d': 6, 'ratio': 0.8,
               'recover_n': 2, 'recover_d': 5, 'recover_ratio': 0.9},
    'vest': {'window_n': 3, 'valid_n': 3, 'window_d': 6, 'valid_d': 5, 'ratio': 0.8,
             'recover_n': 2, 'recover_d': 5, 'recover_ratio': 0.9},
}


def params(cfg=None):
    """The temporal section of the pipeline config, merged over DEFAULTS."""
    out = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    for key, value in (cfg or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key].update(value)
        elif key in out:
            out[key] = value
    return out


def mode_for_fps(fps, p):
    if not fps or fps <= 0:
        return STALE
    if fps >= p['fps_normal']:
        return NORMAL
    if fps >= p['fps_critical']:
        return DEGRADED
    return CRITICAL


def windows(kind, mode, p):
    """(window_s, valid buckets needed, recover_s, recover buckets needed, min obs per bucket) for a mode."""
    q = p[kind]
    if mode == NORMAL:
        return q['window_n'], q['valid_n'], q['recover_n'], q['recover_n'], p['min_obs_normal']
    return q['window_d'], q['valid_d'], q['recover_d'], max(1, q['recover_d'] - 1), p['min_obs_degraded']


class Filter:
    """Temporal filter + state machine for one person and one PPE kind."""

    def __init__(self, kind, p):
        self.kind, self.p = kind, p
        self.buckets = {}  # whole second -> [present, missing, unknown]
        self.state, self.since = UNVERIFIED, None
        self.last = None   # (t, label) of the newest PRESENT / MISSING observation
        self.y = self.valid = None

    def add(self, t, label):
        bucket = self.buckets.setdefault(math.floor(t), [0, 0, 0])
        bucket['PMU'.index(label)] += 1
        if label != UNKNOWN and (self.last is None or t >= self.last[0]):
            self.last = (t, label)

    def window(self, now, seconds, min_obs):
        """(valid buckets, mean MISSING share) over the last `seconds` buckets, the current one included."""
        end = math.floor(now)
        shares = []
        for k in range(end - seconds + 1, end + 1):
            b = self.buckets.get(k)
            if b and b[0] + b[1] >= min_obs:
                shares.append(b[1] / (b[0] + b[1]))
        return len(shares), (sum(shares) / len(shares) if shares else None)

    def bucket_share(self, second):
        b = self.buckets.get(second)
        return b[1] / (b[0] + b[1]) if b and b[0] + b[1] else None

    def _set(self, state, now):
        self.state, self.since = state, now

    def step(self, now, mode):
        """Advance at time `now`. Returns 'violation' (entered), 'resolved' (left a violation) or None."""
        p = self.p
        horizon = max(p[self.kind]['window_d'], p[self.kind]['recover_d']) + 2
        for k in [k for k in self.buckets if k < now - horizon]:
            del self.buckets[k]
        if mode == STALE:
            return None  # no frames: hold whatever was decided
        if self.last is None or now - self.last[0] > p['fresh_s']:
            if self.state == SUSPECTED:
                self._set(UNVERIFIED, now)
            return None  # evidence too old (person turned away, blurred, ...): hold
        win, need, rec, rneed, min_obs = windows(self.kind, mode, p)
        n, y = self.window(now, win, min_obs)
        rn, ry = self.window(now, rec, min_obs)
        self.y, self.valid = y, n
        last = self.last[1]
        violating = n >= need and y is not None and y >= p[self.kind]['ratio'] and last == MISSING
        recovered = rn >= rneed and ry is not None and 1 - ry >= p[self.kind]['recover_ratio'] and last == PRESENT
        s = self.state
        if s in (UNVERIFIED, COMPLIANT, SUSPECTED):
            if violating and mode != CRITICAL:
                self._set(VIOLATION, now)
                return 'violation'
            if recovered and s != COMPLIANT:
                self._set(COMPLIANT, now)
            elif last == MISSING and s != SUSPECTED and not recovered:
                self._set(SUSPECTED, now)
        elif s == VIOLATION:
            if recovered:
                self._set(COMPLIANT, now)
                return 'resolved'
            if last == PRESENT:
                self._set(RECOVERING, now)
        elif s == RECOVERING:
            if recovered:
                self._set(COMPLIANT, now)
                return 'resolved'
            if last == MISSING:
                self._set(VIOLATION, now)  # same violation continues, no new event
        return None


# ---------------------------------------------------------------- simulation (SGSM preview, PSD lab)
SCENARIOS = {
    'lepas': {'label': 'Lepas helm 30 detik', 'duration': 60, 'off': [(10.0, 40.0)]},
    'pakai': {'label': 'Selalu pakai helm (uji alarm palsu)', 'duration': 180, 'off': []},
    'singkat': {'label': 'Lepas helm 3 detik', 'duration': 40, 'off': [(10.0, 13.0)]},
}
METHODS = {'A': 'Alarm langsung (1 frame)', 'B': 'Timer biasa', 'C': 'Filter adaptif (P8-P10)'}


def _intervals(events, end):
    out, start = [], None
    for t, on in events:
        if on and start is None:
            start = t
        elif not on and start is not None:
            out.append([round(start, 2), round(t, 2)])
            start = None
    if start is not None:
        out.append([round(start, 2), None])
    return out


def _score(alarms, truth, end):
    false = [a for a in alarms if not any(lo <= a[0] <= hi + 1.0 for lo, hi in truth)]
    delays, clears, missed = [], [], 0
    for lo, hi in truth:
        hit = [a for a in alarms if lo <= a[0] <= hi + 1.0]
        if not hit:
            missed += 1
            continue
        delays.append(round(hit[0][0] - lo, 2))
        stop = hit[-1][1]
        clears.append(round((stop if stop is not None else end) - hi, 2))
    return {'alarms': len(alarms), 'false': len(false), 'missed': missed,
            'delay_s': delays[0] if delays else None, 'clear_s': clears[0] if clears else None,
            'intervals': alarms}


def simulate(cfg=None, kind='helmet', fps=15.0, scenario='lepas', error_pct=5.0, unknown_pct=5.0,
             seed=1, latency_s=0.4):
    """Synthetic PRESENT/MISSING/UNKNOWN stream through three decision methods (PSD noise simulation).

    Errors come in bursts of 1-3 frames (a detector misses a helmet for a moment), so the overall
    share of wrong labels is about error_pct. Times in the result include the STB result latency.
    """
    p = params(cfg)
    sc = SCENARIOS[scenario]
    rnd = random.Random(seed)
    fps = max(0.2, float(fps))
    mode = mode_for_fps(fps, p)
    win, _, rec, _, _ = windows(kind, mode, p)
    flt = Filter(kind, p)
    duration, truth = sc['duration'], [list(t) for t in sc['off']]
    burst, t, frames = 0, 0.0, 0
    ev = {'A': [], 'B': [], 'C': []}
    a_on = b_on = False
    run_m = run_p = None  # start of the current uninterrupted MISSING / PRESENT run (method B)
    series, next_sec = [], 1
    while t < duration:
        truth_missing = any(lo <= t < hi for lo, hi in truth)
        if burst == 0 and rnd.random() < error_pct / 100 / 2:
            burst = rnd.choice((1, 2, 3))
        if rnd.random() < unknown_pct / 100:
            label = UNKNOWN
        elif burst:
            label = PRESENT if truth_missing else MISSING
        else:
            label = MISSING if truth_missing else PRESENT
        burst = max(0, burst - 1)
        frames += 1
        at = t + latency_s
        # A: every frame decides on its own
        if label == MISSING and not a_on:
            a_on = True
            ev['A'].append((at, True))
        elif label == PRESENT and a_on:
            a_on = False
            ev['A'].append((at, False))
        # B: MISSING without a break for window_s, cleared by PRESENT without a break for recover_s
        if label == MISSING:
            run_m = t if run_m is None else run_m
            run_p = None
        elif label == PRESENT:
            run_p = t if run_p is None else run_p
            run_m = None
        if not b_on and run_m is not None and t - run_m >= win - 1 / fps:
            b_on = True
            ev['B'].append((at, True))
        elif b_on and run_p is not None and t - run_p >= rec - 1 / fps:
            b_on = False
            ev['B'].append((at, False))
        # C: the engine's filter
        flt.add(t, label)
        event = flt.step(t, mode)
        if event:
            ev['C'].append((at, event == 'violation'))
        t += 1 / fps * (1 + rnd.uniform(-0.05, 0.05))
        while next_sec <= t and next_sec <= duration:
            share = flt.bucket_share(next_sec - 1)
            series.append({'t': next_sec, 'r': None if share is None else round(share, 3),
                           'y': None if flt.y is None else round(flt.y, 3), 'state': flt.state})
            next_sec += 1
    methods = {}
    for key in ev:
        methods[key] = {'label': METHODS[key], **_score(_intervals(ev[key], duration), truth, duration)}
    return {
        'scenario': scenario, 'label': sc['label'], 'duration': duration, 'truth': truth, 'kind': kind,
        'fps': fps, 'mode': mode, 'frames': frames, 'window_s': win, 'recover_s': rec,
        'ratio': p[kind]['ratio'], 'recover_line': round(1 - p[kind]['recover_ratio'], 3),
        'series': series, 'methods': methods,
    }


def estimate(cfg=None, kind='helmet', fps_list=(15, 5, 2, 1, 0.5)):
    """What the settings mean per fps: mode, frames in the window, rough alarm / recovery time."""
    p = params(cfg)
    rows = []
    for fps in fps_list:
        mode = mode_for_fps(fps, p)
        win, need, rec, rneed, min_obs = windows(kind, mode, p)
        rows.append({'fps': fps, 'mode': mode, 'window_s': win, 'valid': need, 'frames': round(win * fps, 1),
                     'alarm_s': None if mode == CRITICAL else win, 'recover_s': rec,
                     'min_obs': min_obs, 'enough': fps >= min_obs})
    return rows

"""Decision engine core for one camera (no I/O): P4 validation, S0 camera mode, P3 tracking,
P5-P7 per-frame judgement, P8-P10 temporal filter + state machine, P11-P13 incident and buzzer.

Time is the STB arrival time of the frame (t_in, unix seconds), so the same code runs live and
on a recording (engine/replay.py). Buzzer commands are queued in `outbox`; the service sends them.
"""
import time
from collections import deque

import assoc
import temporal as T
from tracker import Tracker

ORDER = {T.NORMAL: 0, T.DEGRADED: 1, T.CRITICAL: 2, T.STALE: 3}
STALE_AFTER_S = 3.0   # no analysed frame for this long: camera stale (S0)
FPS_WINDOW_S = 5.0
EXIT_S = {T.NORMAL: 5.0, T.DEGRADED: 8.0, T.CRITICAL: 8.0, T.STALE: 8.0}
KIND_TEXT = {'helmet': 'helm', 'vest': 'rompi'}


# Same values as sgsm/pipeline.py; used when /opt/sgsm/pipeline.json is missing or incomplete.
DEFAULTS = {
    'det': {'max_age_s': 2.0, 'person_conf': 0.5, 'ppe_conf': 0.45, 'ppe_weak': 0.35, 'assoc_min': 0.65,
            'assoc_margin': 0.15, 'head_frac': 0.25, 'body_from': 0.20, 'body_to': 0.65, 'min_person_h': 120,
            'min_head_px': 24, 'edge_px': 5, 'occlusion_max': 0.30, 'sharp_min': 0},
    'track': {'lost_s': 3.0, 'lost_s_low': 5.0, 'activation': 0.5, 'min_frames': 2, 'min_iou': 0.2},
    'alarm': {'remind_s': 30, 'max_cycles': 2, 'hold_s': 5, 'stale_notice_s': 30, 'stale_close_min': 10,
              'cmd_retry_s': 2, 'cmd_expire_s': 10},
}


def section(cfg, name):
    return {**DEFAULTS.get(name, {}), **((cfg or {}).get(name) or {})}


class CameraEngine:
    def __init__(self, cam, cfg, log=None):
        self.cam, self.log = cam, log or (lambda *a: None)
        self.tracker = Tracker()
        self.filters = {}        # track id -> {kind: Filter}
        self.view = {}           # track id -> last judgement for the UI
        self.times = deque()     # t of analysed frames (fps)
        self.mode, self.mode_target, self.mode_since = T.STALE, T.STALE, None
        self.last_t = None
        self.frame_reference = {}
        self.stale_since = None
        self.incident, self.hold_until, self.pending_exit = None, 0.0, {}
        self.outbox, self.events = [], deque(maxlen=200)
        self.to_save, self.n = [], 0  # incidents to write to SQLite; incident counter
        self.counts = dict(results=0, skips=0, old=0, late=0, judged=0)
        self.profile = None
        self.set_config(cfg)

    # ---------------------------------------------------------------- config
    def set_config(self, cfg):
        self.cfg = cfg or {}
        self.det = section(cfg, 'det')
        self.trk = section(cfg, 'track')
        self.alarm = section(cfg, 'alarm')
        self.p = T.params(section(cfg, 'temporal'))
        for kinds in self.filters.values():
            for f in kinds.values():
                f.p = self.p

    def event(self, t, kind, **detail):
        e = {'t': round(t, 3), 'cam': self.cam, 'kind': kind, **detail}
        self.events.append(e)
        self.log(e)
        return e

    # ---------------------------------------------------------------- S0 camera mode
    def fps(self, t):
        while self.times and t - self.times[0] > FPS_WINDOW_S:
            self.times.popleft()
        if not self.times:
            return 0.0
        span = min(FPS_WINDOW_S, max(1.0, t - self.times[0]))
        return len(self.times) / span

    def update_mode(self, t, stale=False):
        fps = self.fps(t)  # also drops frames older than the fps window
        if not stale and self.mode == T.STALE and self.times and t - self.times[0] < 1.0:
            return  # frames just came back: measure 1 s of fps before choosing the mode
        target = T.STALE if stale else T.mode_for_fps(fps, self.p)
        if target == self.mode:
            self.mode_target, self.mode_since = target, None
            return
        if self.mode == T.STALE or target == T.STALE:  # frames stopped / came back: switch now
            self.set_mode(t, target)
            return
        if target != self.mode_target:
            self.mode_target, self.mode_since = target, t
        wait = self.p.get('mode_enter_s', 3) if ORDER[target] > ORDER[self.mode] else self.p.get('mode_exit_s', 5)
        if t - self.mode_since >= wait:
            self.set_mode(t, target)

    def set_mode(self, t, mode):
        old, self.mode = self.mode, mode
        self.mode_target, self.mode_since = mode, None
        if mode == T.STALE:
            self.stale_since = t
        elif old == T.STALE:
            self.stale_since = None
        self.event(t, 'mode', old=old, new=mode)

    # ---------------------------------------------------------------- frames
    def feed(self, r):
        """One result/skip message from the gateway (relay /api/results)."""
        if r.get('type') != 'result':
            self.counts['skips'] += 1
            return
        t = r.get('t_in') or (r['t_recv'] - (r.get('server_ms') or 0) / 1000)
        if r['t_recv'] - t > self.det.get('max_age_s', 2.0):
            self.counts['old'] += 1  # too old for a live decision (still in the recording)
            return
        if self.last_t is not None and t < self.last_t - 1e-3:
            self.counts['late'] += 1  # finished after a newer frame: the tracker already moved on
            return
        if self.profile is not None and r.get('profile') != self.profile:
            self.reset_people(t, f'model diganti {self.profile} -> {r.get("profile")}')
        self.profile = r.get('profile')
        self.last_t = t
        self.frame_reference = {'source_frame_seq': r.get('seq'), 'source_frame_at': t,
                                'source_width': r.get('w') or 640, 'source_height': r.get('h') or 480,
                                'source_objects': [list(o) for o in (r.get('objects') or [])]}
        self.counts['results'] += 1
        self.times.append(t)
        self.update_mode(t)
        objects = r.get('objects') or []
        sharp = (r.get('sharp') or {}).get('objects') or []
        dets = [{'box': tuple(o[2:6]), 'conf': o[1], 'sharp': sharp[i] if i < len(sharp) else None}
                for i, o in enumerate(objects) if o[0] == 'person']
        items = [o for o in objects if o[0] != 'person']
        low = self.mode != T.NORMAL
        matched, removed = self.tracker.update(t, dets, self.trk, low)
        for tr in removed:
            self.drop_track(t, tr)
        people = [(di, tr) for di, tr in matched.items() if tr.confirmed]
        labels = assoc.judge([dets[di] for di, _ in people], items, r.get('w') or 640, r.get('h') or 480, self.det)
        seen = set()
        for (di, tr), lab in zip(people, labels):
            seen.add(tr.id)
            kinds = self.filters.setdefault(tr.id, {k: T.Filter(k, self.p) for k in assoc.KINDS})
            for k in assoc.KINDS:
                kinds[k].add(t, lab[k])
            self.view[tr.id] = {'id': tr.id, 'box': [round(v) for v in tr.box], 'conf': round(tr.conf, 2),
                                'sharp': tr.sharp, 'labels': {k: lab[k] for k in assoc.KINDS}, 'why': lab['why'],
                                'item': lab['item'], 't': t}
            self.counts['judged'] += 1
        self.step(t)

    def reset_people(self, t, why):
        for tr in list(self.tracker.tracks):
            self.drop_track(t, tr)
        self.tracker.reset()
        self.event(t, 'reset', why=why)

    def drop_track(self, t, tr):
        kinds = self.filters.pop(tr.id, None)
        self.view.pop(tr.id, None)
        if kinds and any(f.state in (T.VIOLATION, T.RECOVERING) for f in kinds.values()):
            self.pending_exit[tr.id] = t + EXIT_S[self.mode]
            self.event(t, 'exited', track=tr.id)

    def step(self, t):
        for tid, kinds in self.filters.items():
            for k, f in kinds.items():
                ev = f.step(t, self.mode)
                if ev:
                    self.event(t, ev, track=tid, ppe=k)
        self.incident_step(t)

    def tick(self, now):
        """Called about twice a second without frames: stale camera, reminders, incident closing."""
        if self.last_t is None or now - self.last_t > STALE_AFTER_S:
            if self.mode != T.STALE:
                self.update_mode(now, stale=True)
        if self.mode != T.STALE and self.last_t is not None:
            self.step(now)
        else:
            self.incident_step(now)

    # ---------------------------------------------------------------- incidents and buzzer (P11-P13)
    def violators(self, t):
        out, kinds = [], set()
        for tid, ks in self.filters.items():
            bad = [k for k, f in ks.items() if f.state in (T.VIOLATION, T.RECOVERING)]
            if bad:
                out.append(tid)
                kinds.update(bad)
        for tid, until in list(self.pending_exit.items()):
            if until < t and self.mode != T.STALE:
                del self.pending_exit[tid]
        return out, kinds

    def fresh_missing(self, t):
        fresh = self.p['fresh_s']
        for ks in self.filters.values():
            for f in ks.values():
                if f.state == T.VIOLATION and f.last and f.last[1] == T.MISSING and t - f.last[0] <= fresh:
                    return True
        return False

    def incident_step(self, t):
        a = self.alarm
        viol, kinds = self.violators(t)
        inc = self.incident
        if inc is None:
            # A retained temporal state is not a new observation. Never open on an
            # empty frame, an UNKNOWN judgement, or a track only held by lost_s.
            visible = self.evidence_people(t)
            if visible and t >= self.hold_until and self.mode not in (T.STALE, T.CRITICAL):
                self.open_incident(t, [p['id'] for p in visible],
                                   {k for p in visible for k in p['missing']})
            return
        inc['violators_now'] = len(viol)
        if viol:
            inc['max_violators'] = max(inc['max_violators'], len(viol))
            inc['kinds'] = sorted(set(inc['kinds']) | kinds)
            inc['clear_since'] = None
        if self.mode == T.STALE:
            inc['monitoring_lost'] = True
            if self.stale_since is not None and t - self.stale_since >= a.get('stale_close_min', 10) * 60:
                self.close_incident(t, 'tidak terverifikasi (kamera putus)')
            return
        inc['monitoring_lost'] = False
        if inc.get('restored_until', 0) > t:
            return  # after an engine restart: give the filters time to see the people again
        if not viol and not self.pending_exit:
            if inc.get('clear_since') is None:
                inc['clear_since'] = t
            elif t - inc['clear_since'] >= 1.0:
                self.close_incident(t, 'selesai')
            return
        if (not inc['muted'] and inc['cycles'] < a.get('max_cycles', 2)
                and t - inc['last_alarm'] >= a.get('remind_s', 30) and self.fresh_missing(t)):
            inc['cycles'] += 1
            inc['last_alarm'] = t
            self.command(t, 'start', inc)
            self.save(inc)
            self.event(t, 'buzzer', incident=inc['id'], cycle=inc['cycles'])

    def evidence_people(self, t):
        out = []
        for tid, ks in self.filters.items():
            p = self.view.get(tid)
            if (not p or self.last_t is None or abs(p['t'] - self.last_t) > 0.001
                    or not 0 <= t - p['t'] <= self.p['fresh_s']
                    or p['conf'] < self.det['person_conf']):
                continue
            # A person cut by the left/right boundary may show only an arm or
            # a sliver of torso. Absence of PPE is not observable in that crop.
            width = self.frame_reference.get('source_width', 640)
            edge = self.det['edge_px'] * width / 640
            if p['box'][0] <= edge or width - p['box'][2] <= edge:
                continue
            missing = [k for k, f in ks.items()
                       if f.state == T.VIOLATION and p['labels'].get(k) == T.MISSING]
            if missing:
                out.append({'id': tid, 'box': list(p['box']), 'conf': p['conf'], 'missing': missing})
        return out

    def open_incident(self, t, viol, kinds):
        stamp = time.strftime('%Y%m%d%H%M%S', time.localtime(t))
        self.n += 1
        self.incident = inc = {
            'id': f'{self.cam}-{stamp}-{self.n}'[-32:], 'cam': self.cam, 'opened': t, 'closed': None, 'state': 'open',
            'kinds': sorted(kinds), 'max_violators': len(viol), 'violators_now': len(viol), 'cycles': 1,
            'last_alarm': t, 'muted': False, 'monitoring_lost': False, 'clear_since': None, 'reason': None,
            'alarm_error': None, **self.frame_reference, 'evidence_people': self.evidence_people(t)}
        self.command(t, 'start', inc)
        self.save(inc)
        self.event(t, 'incident_open', incident=inc['id'], kinds=inc['kinds'], violators=len(viol))
        self.event(t, 'buzzer', incident=inc['id'], cycle=1)

    def close_incident(self, t, reason):
        inc = self.incident
        inc.update(closed=t, state='closed', reason=reason)
        self.command(t, 'stop', inc)
        self.save(inc)
        self.event(t, 'incident_close', incident=inc['id'], reason=reason, cycles=inc['cycles'])
        self.incident = None
        self.hold_until = t + self.alarm.get('hold_s', 5)

    def save(self, inc):
        if not any(x is inc for x in self.to_save):
            self.to_save.append(inc)

    def mark_muted(self, t, source):
        inc = self.incident
        if inc and not inc['muted']:
            inc['muted'] = True
            self.save(inc)
            self.event(t, 'muted', incident=inc['id'], source=source)

    def command(self, t, action, inc):
        kinds = ' + '.join(KIND_TEXT[k] for k in inc['kinds']) or 'APD'
        reason = f'tanpa {kinds}' if action == 'start' else 'selesai'
        cmd = {'cam': self.cam, 'action': action, 'incident': inc['id'], 'reason': reason[:40], 'first': t, 'next': t}
        if action == 'start':
            cmd['cycle'] = inc['cycles']  # firmware 2.1 never rings a cycle twice (resend, late delivery)
        self.outbox.append(cmd)

    # ---------------------------------------------------------------- view
    def state(self, now):
        people = []
        for tid, v in sorted(self.view.items()):
            ks = self.filters.get(tid, {})
            people.append({**v, 'age_s': round(now - v['t'], 1),
                           'filter': {k: {'state': f.state, 'y': None if f.y is None else round(f.y, 2),
                                          'valid': f.valid} for k, f in ks.items()}})
        inc = None
        if self.incident:
            inc = dict(self.incident)
        return {'cam': self.cam, 'mode': self.mode, 'fps': round(self.fps(self.last_t or now), 1),
                'last_age_s': None if self.last_t is None else round(now - self.last_t, 1),
                'profile': self.profile, 'people': people, 'incident': inc,
                'hold_s': max(0.0, round(self.hold_until - now, 1)), 'pending_exit': len(self.pending_exit),
                'counts': dict(self.counts), 'events': list(self.events)[-15:]}

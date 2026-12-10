"""Interim person tracker on the STB (P3) until ByteTrack in sbx is benchmarked.

Greedy IoU matching on the last box, time based: a track is dropped after `lost_s` seconds
without a match (the fps changes, so frames would be the wrong unit). New tracks start only from
confident detections and are confirmed after `min_frames` consecutive matches; an unconfirmed
track that misses one frame is dropped (filters out one-frame ghosts). Settings: pipeline "track".
If sbx results ever carry a track id, the engine can use that instead.
"""
from assoc import iou


class Track:
    __slots__ = ('id', 'box', 'conf', 'sharp', 'first', 'last', 'hits', 'confirmed')

    def __init__(self, tid, t, det):
        self.id, self.first = tid, t
        self.hits, self.confirmed = 0, False
        self.hit(t, det)

    def hit(self, t, det):
        self.box, self.conf, self.sharp = det['box'], det['conf'], det.get('sharp')
        self.last = t
        self.hits += 1


class Tracker:
    def __init__(self):
        self.tracks, self.next_id = [], 1

    def reset(self):
        self.tracks = []

    def update(self, t, dets, c, low_fps=False):
        """dets: [{'box', 'conf', 'sharp'}]. Returns ({det index: track}, [removed tracks])."""
        pairs = sorted(((iou(tr.box, d['box']), ti, di) for ti, tr in enumerate(self.tracks)
                        for di, d in enumerate(dets)), reverse=True)
        used_t, matched = set(), {}
        for v, ti, di in pairs:
            if v < c['min_iou']:
                break
            if ti in used_t or di in matched:
                continue
            used_t.add(ti)
            tr = self.tracks[ti]
            tr.hit(t, dets[di])
            if tr.hits >= c['min_frames']:
                tr.confirmed = True
            matched[di] = tr
        removed = []
        keep = []
        lost_s = c['lost_s_low'] if low_fps else c['lost_s']
        for ti, tr in enumerate(self.tracks):
            if ti not in used_t and not tr.confirmed:
                removed.append(tr)  # a ghost seen once
            elif t - tr.last > lost_s:
                removed.append(tr)
            else:
                keep.append(tr)
        self.tracks = keep
        for di, d in enumerate(dets):
            if di not in matched and d['conf'] >= c['activation']:
                tr = Track(self.next_id, t, d)
                self.next_id += 1
                tr.confirmed = c['min_frames'] <= 1
                self.tracks.append(tr)
                matched[di] = tr
        return matched, removed

    def expire(self, t, c, low_fps=False):
        """Drop tracks not seen for lost_s (called when frames arrive without people)."""
        lost_s = c['lost_s_low'] if low_fps else c['lost_s']
        removed = [tr for tr in self.tracks if t - tr.last > lost_s]
        self.tracks = [tr for tr in self.tracks if t - tr.last <= lost_s]
        return removed

"""Small per-camera memory ring; bytes are the same JPEG passed to inference."""
from collections import deque

class FrameArchive:
    def __init__(self, max_bytes=4 * 1024 * 1024, ttl=8.0, max_frames=120):
        self.max_bytes, self.ttl, self.max_frames = max_bytes, ttl, max_frames
        self.frames, self.bytes = deque(), 0

    def add(self, seq, at, jpeg):
        self.frames.append((seq, at, jpeg)); self.bytes += len(jpeg)
        while self.frames and (self.bytes > self.max_bytes or len(self.frames) > self.max_frames
                               or at - self.frames[0][1] > self.ttl):
            self.bytes -= len(self.frames.popleft()[2])

    def select(self, seq, at, now, max_delta=3.0):
        choices = [f for f in self.frames if now-f[1] <= self.ttl and abs(at-f[1]) <= max_delta]
        exact = [f for f in choices if f[0] == seq and abs(f[1]-at) < 0.1]
        frame = min(exact or choices, key=lambda f: abs(at-f[1]), default=None)
        return (frame, 'exact_frame' if exact else 'nearest_frame') if frame else (None, None)

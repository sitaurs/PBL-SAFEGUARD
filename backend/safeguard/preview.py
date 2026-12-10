"""Transient latest-JPEG cache per camera (lost on restart by design; never evidence)."""
import threading
import time
from dataclasses import dataclass
from datetime import datetime

FRESH_S = 5.0


@dataclass
class Frame:
    jpeg: bytes
    captured_at: datetime
    received_at: datetime
    etag: str
    uploaded_mono: float


_lock = threading.Lock()
_cache: dict = {}
_counter = 0


def put(camera_id, jpeg, captured_at, received_at):
    """Returns 'rate' if too soon, else stores (if newer)."""
    global _counter
    with _lock:
        old = _cache.get(camera_id)
        mono = time.monotonic()
        if old is not None and mono - old.uploaded_mono < 1.0:
            return 'rate', 1.0 - (mono - old.uploaded_mono)
        if old is not None and captured_at <= old.captured_at:
            old.uploaded_mono = mono
            return 'kept', 0
        _counter += 1
        _cache[camera_id] = Frame(jpeg, captured_at, received_at, f'"p{_counter}-{int(mono * 1000)}"', mono)
        return 'stored', 0


def get(camera_id):
    with _lock:
        return _cache.get(camera_id)


def clear():
    with _lock:
        _cache.clear()

"""GOWA adapter. Mock is the default; real mode only sends to configured server-side base URL.

The real request format (POST {base}/send/image, multipart phone/caption/image) follows upstream
go-whatsapp-web-multidevice and MUST be verified against the team's instance before use (KT-03).
"""
import threading
import uuid
from dataclasses import dataclass, field

import httpx

from .config import get_settings

ACCEPTED, RETRY, FAILED, UNKNOWN = 'accepted', 'retry', 'failed', 'unknown'


@dataclass
class Result:
    outcome: str
    code: str | None = None
    message_id: str | None = None
    retry_after: float | None = None


def gowa_target(kind, target):
    if kind == 'phone':
        return target.lstrip('+') + '@s.whatsapp.net'
    return target


@dataclass
class MockGowa:
    calls: list = field(default_factory=list)
    script: list = field(default_factory=list)   # queued Result objects for tests
    lock: threading.Lock = field(default_factory=threading.Lock)

    def send_image(self, target, caption, jpeg) -> Result:
        import hashlib
        with self.lock:
            self.calls.append({'target': target, 'caption': caption, 'sha256': hashlib.sha256(jpeg).hexdigest()})
            if self.script:
                return self.script.pop(0)
        return Result(ACCEPTED, message_id=f'mock-{uuid.uuid4()}')


class RealGowa:
    """Classification (CONTRACT-NOTES 10: retry only when it is known the provider did not accept):

    retry   : connection never established (DNS/refused/TLS/connect timeout) -> request never left;
              429 -> explicit "not processed, try later".
    failed  : 4xx other than 408/429 -> explicit rejection of this request.
    unknown : everything after the request may have reached GOWA: read/write timeout, dropped connection,
              408, 5xx (incl. 503 from a proxy in front of GOWA), 2xx with unrecognised body. Never resent.
    """

    def __init__(self, s, transport=None):
        self.base = s.gowa_base_url.rstrip('/')
        self.auth = (s.gowa_username, s.gowa_password) if s.gowa_username else None
        self.headers = {'X-Device-Id': s.gowa_device_id} if s.gowa_device_id else {}
        self.transport = transport
        # httpx.Client is thread-safe; reuse TLS and HTTP connections across
        # recipients instead of opening a fresh connection for every photo.
        self.client = httpx.Client(timeout=httpx.Timeout(30.0, connect=10.0),
                                  follow_redirects=False, auth=self.auth, headers=self.headers,
                                  transport=transport, limits=httpx.Limits(max_connections=6,
                                                                         max_keepalive_connections=4,
                                                                         keepalive_expiry=60))

    def close(self):
        self.client.close()

    def send_image(self, target, caption, jpeg) -> Result:
        try:
            r = self.client.post(self.base + '/send/image', data={'phone': target, 'caption': caption},
                                 files={'image': ('evidence.jpg', jpeg, 'image/jpeg')})
        except (httpx.ConnectError, httpx.ConnectTimeout):
            return Result(RETRY, 'PROVIDER_UNREACHABLE')
        except httpx.HTTPError:
            return Result(UNKNOWN, 'SEND_OUTCOME_UNKNOWN')   # request may have reached GOWA: never blind-resend
        ra = r.headers.get('retry-after')
        ra = float(ra) if ra and ra.isdigit() else None
        if 200 <= r.status_code < 300:
            try:
                doc = r.json()
            except ValueError:
                return Result(UNKNOWN, 'SEND_OUTCOME_UNKNOWN')
            res = doc.get('results') if isinstance(doc, dict) else None
            res = res if isinstance(res, dict) else {}
            if isinstance(doc, dict) and (str(doc.get('code', '')).upper() == 'SUCCESS' or res.get('message_id')):
                mid = res.get('message_id')
                return Result(ACCEPTED, message_id=str(mid)[:200] if mid else None)
            return Result(UNKNOWN, 'SEND_OUTCOME_UNKNOWN')
        if r.status_code == 429:
            return Result(RETRY, 'PROVIDER_RATE_LIMITED', retry_after=ra)
        if 400 <= r.status_code < 500 and r.status_code != 408:
            return Result(FAILED, 'PROVIDER_REJECTED')
        return Result(UNKNOWN, 'SEND_OUTCOME_UNKNOWN')   # 408, 3xx, 5xx: outcome not knowable


_adapter = None


def adapter():
    global _adapter
    if _adapter is None:
        s = get_settings()
        _adapter = RealGowa(s) if s.gowa_mode == 'real' else MockGowa()
    return _adapter


def set_adapter(a):
    global _adapter
    _adapter = a

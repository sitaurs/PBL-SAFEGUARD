import base64
import hashlib
import hmac
import json
import re
from datetime import datetime, timezone

from .config import get_settings
from .errors import validation


def now() -> datetime:
    return datetime.now(timezone.utc)


def ts(dt):
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str)


def body_hash(obj) -> str:
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- cursor
def _sign(raw: bytes) -> str:
    key = get_settings().jwt_secret.encode()
    return base64.urlsafe_b64encode(hmac.new(key, raw, hashlib.sha256).digest()[:16]).decode().rstrip('=')


def encode_cursor(op, filters, user_id, keys) -> str:
    raw = canonical({'o': op, 'f': filters, 'u': str(user_id), 'k': keys}).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip('=') + '.' + _sign(raw)


def decode_cursor(cursor, op, filters, user_id):
    try:
        data, sig = cursor.split('.', 1)
        raw = base64.urlsafe_b64decode(data + '=' * (-len(data) % 4))
        if not hmac.compare_digest(sig, _sign(raw)):
            raise ValueError
        doc = json.loads(raw)
    except Exception:
        raise validation('cursor', 'cursor tidak valid') from None
    if doc.get('o') != op or doc.get('f') != json.loads(canonical(filters)) or doc.get('u') != str(user_id):
        raise validation('cursor', 'cursor tidak cocok dengan filter atau pengguna')
    return doc['k']


def page(items, limit, op, filters, user_id, key_fn):
    """items: limit+1 rows fetched. Returns (data_rows, page_info)."""
    more = len(items) > limit
    rows = items[:limit]
    nxt = encode_cursor(op, filters, user_id, key_fn(rows[-1])) if more and rows else None
    return rows, {'next_cursor': nxt, 'has_more': more, 'limit': limit}


# ---------------------------------------------------------------- recipients
PHONE_RE = re.compile(r'^\+[1-9][0-9]{7,14}$')
GROUP_RE = re.compile(r'^[0-9-]+@g\.us$')


def normalize_target(kind, target):
    if kind == 'phone':
        t = re.sub(r'[\s\-.()]', '', target)
        if t.startswith('0'):
            t = '+62' + t[1:]
        elif t.startswith('62'):
            t = '+' + t
        if not PHONE_RE.match(t):
            raise validation('target', 'nomor harus E.164, contoh +6281234567890')
        return t
    if not GROUP_RE.match(target):
        raise validation('target', 'group JID harus berakhiran @g.us')
    return target


def mask_target(kind, target):
    if kind == 'phone':
        return 'phone:...' + target[-4:]
    return 'group:...' + target[:-len('@g.us')][-6:]

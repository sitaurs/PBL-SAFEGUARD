import hashlib
import secrets
import uuid
from datetime import timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, InvalidHashError
from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings
from .util import now

_ph = PasswordHasher()
# Used to equalise timing when the username does not exist.
_DUMMY = _ph.hash('dummy-password-for-timing')


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(hashed, password) -> bool:
    try:
        return _ph.verify(hashed or _DUMMY, password) and hashed is not None
    except (VerificationError, InvalidHashError):
        return False


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_refresh_token() -> str:
    return 'sgr_' + secrets.token_urlsafe(32)


def new_device_token() -> str:
    return 'sgd_' + secrets.token_urlsafe(32)


def issue_access(user_id: uuid.UUID, session_id: uuid.UUID) -> str:
    s = get_settings()
    t = now()
    return jwt.encode({'sub': str(user_id), 'sid': str(session_id), 'iss': s.jwt_issuer, 'aud': s.jwt_audience,
                       'iat': int(t.timestamp()), 'exp': int((t + timedelta(seconds=s.access_ttl_s)).timestamp()),
                       'typ': 'access'}, s.jwt_secret, algorithm='HS256')


def decode_access(token: str):
    s = get_settings()
    try:
        claims = jwt.decode(token, s.jwt_secret, algorithms=['HS256'], audience=s.jwt_audience, issuer=s.jwt_issuer,
                            options={'require': ['exp', 'sub', 'sid', 'iss', 'aud']})
        if claims.get('typ') != 'access':
            return None
        return uuid.UUID(claims['sub']), uuid.UUID(claims['sid'])
    except (jwt.PyJWTError, ValueError):
        return None


def fernet():
    return Fernet(get_settings().credential_key.encode())


def encrypt(text: str) -> str:
    return fernet().encrypt(text.encode()).decode()


def decrypt(token: str) -> str | None:
    try:
        return fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return None

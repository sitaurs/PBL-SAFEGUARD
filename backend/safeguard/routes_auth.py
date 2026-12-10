from datetime import timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from . import models as m
from . import serial
from .config import get_settings
from .db import get_db
from .deps import ANY, Ctx
from .errors import ApiError
from .schemas import Login, Refresh
from .security import issue_access, new_refresh_token, token_hash, verify_password
from .util import now

router = APIRouter(prefix='/api/v1')
NO_STORE = {'Cache-Control': 'no-store'}


def _session_payload(db, user, session_id):
    s = get_settings()
    refresh = new_refresh_token()
    db.add(m.AuthRefreshToken(token_hash=token_hash(refresh), session_id=session_id, created_at=now()))
    return {'access_token': issue_access(user.id, session_id), 'refresh_token': refresh, 'token_type': 'Bearer',
            'expires_in': s.access_ttl_s, 'user': serial.user(db, user)}


@router.post('/auth/login')
def login(body: Login, request: Request, db: Session = Depends(get_db)):
    s = get_settings()
    ip = request.client.host if request.client else '-'
    t = now()
    window = t - timedelta(seconds=s.login_window_s)
    db.execute(delete(m.LoginFailure).where(m.LoginFailure.at < t - timedelta(seconds=s.login_window_s * 2)))
    q = select(func.count(), func.min(m.LoginFailure.at)).where(
        m.LoginFailure.username == body.username[:128], m.LoginFailure.ip == ip, m.LoginFailure.at >= window)
    count, oldest = db.execute(q).one()
    if count >= s.login_max_failures:
        db.commit()
        wait = (oldest + timedelta(seconds=s.login_window_s) - t).total_seconds()
        raise ApiError(429, 'RATE_LIMITED', retry_after=max(1, wait))
    user = db.scalar(select(m.User).where(m.User.username == body.username))
    ok = verify_password(user.password_hash if user else None, body.password)
    if not ok or user is None or not user.active:
        db.add(m.LoginFailure(username=body.username[:128], ip=ip, at=t))
        db.commit()
        raise ApiError(401, 'UNAUTHENTICATED', 'Username atau password salah.')
    sess = m.AuthSession(user_id=user.id, started_at=t)
    db.add(sess)
    db.flush()
    payload = _session_payload(db, user, sess.id)
    db.commit()
    return JSONResponse(payload, headers=NO_STORE)


@router.post('/auth/refresh')
def refresh(body: Refresh, db: Session = Depends(get_db)):
    s = get_settings()
    t = now()
    row = db.scalar(select(m.AuthRefreshToken).where(m.AuthRefreshToken.token_hash == token_hash(body.refresh_token))
                    .with_for_update())
    if row is None:
        raise ApiError(401, 'UNAUTHENTICATED')
    sess = db.get(m.AuthSession, row.session_id, with_for_update=True)
    user = db.get(m.User, sess.user_id)
    if row.used_at is not None:  # reuse: revoke whole family
        if sess.revoked_at is None:
            sess.revoked_at = t
        db.commit()
        raise ApiError(401, 'UNAUTHENTICATED')
    if (sess.revoked_at is not None or user is None or not user.active
            or t - sess.started_at >= timedelta(seconds=s.refresh_max_age_s)):
        db.rollback()
        raise ApiError(401, 'UNAUTHENTICATED')
    row.used_at = t
    payload = _session_payload(db, user, sess.id)
    db.commit()
    return JSONResponse(payload, headers=NO_STORE)


@router.post('/auth/logout', status_code=204)
def logout(ctx: Ctx = Depends(ANY), db: Session = Depends(get_db)):
    db.execute(update(m.AuthSession).where(m.AuthSession.id == ctx.session_id).values(revoked_at=now()))
    db.commit()
    return Response(status_code=204)


@router.get('/me')
def me(ctx: Ctx = Depends(ANY), db: Session = Depends(get_db)):
    return serial.user(db, ctx.user)

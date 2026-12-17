"""Authentication contexts. User JWT for /api/v1, opaque gateway token for /edge/v1 (never interchangeable)."""
import uuid
from dataclasses import dataclass

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from . import ratelimit
from .config import get_settings
from .db import get_db
from .errors import ApiError, not_found
from .security import decode_access, token_hash


def bearer(request: Request) -> str | None:
    h = request.headers.get('authorization', '')
    if not h.lower().startswith('bearer '):
        return None
    return h[7:].strip() or None


@dataclass
class Ctx:
    user: m.User
    session_id: uuid.UUID
    area_ids: set | None  # None = all areas (admin)

    @property
    def role(self):
        return self.user.role

    def sees(self, area_id) -> bool:
        return self.area_ids is None or area_id in self.area_ids


def current_user(request: Request, db: Session = Depends(get_db)) -> Ctx:
    token = bearer(request)
    parsed = decode_access(token) if token else None
    if not parsed:
        raise ApiError(401, 'UNAUTHENTICATED')
    user_id, sid = parsed
    # Validate session ownership, revocation and user state in one database RTT.
    user = db.scalar(select(m.User).join(m.AuthSession, m.AuthSession.user_id == m.User.id).where(
        m.User.id == user_id, m.User.active.is_(True), m.AuthSession.id == sid,
        m.AuthSession.revoked_at.is_(None)))
    if user is None:
        raise ApiError(401, 'UNAUTHENTICATED')
    areas = None
    if user.role != 'admin':
        areas = set(db.scalars(select(m.AreaAssignment.area_id).where(m.AreaAssignment.user_id == user.id)))
    request.state.actor = str(user.id)
    ratelimit.hit(('user', user.id), get_settings().rate_user_per_min)
    return Ctx(user, sid, areas)


def roles(*allowed):
    def dep(ctx: Ctx = Depends(current_user)) -> Ctx:
        if ctx.role not in allowed:
            raise ApiError(403, 'FORBIDDEN')
        return ctx
    return dep


ANY = roles('admin', 'pic', 'viewer')
HANDLERS = roles('admin', 'pic')
ADMIN = roles('admin')


def current_gateway(request: Request, db: Session = Depends(get_db)) -> m.Gateway:
    token = bearer(request)
    if not token:
        raise ApiError(401, 'UNAUTHENTICATED')
    gw = db.scalar(select(m.Gateway).where(m.Gateway.token_hash == token_hash(token)))
    if gw is None or not gw.active:
        raise ApiError(401, 'UNAUTHENTICATED')
    ratelimit.hit(('gateway', gw.id), get_settings().rate_gateway_per_min)
    return gw


def scoped(ctx: Ctx, area_id):
    if not ctx.sees(area_id):
        raise not_found()


def scope_filter(ctx: Ctx, column):
    if ctx.area_ids is None:
        return True
    return column.in_(ctx.area_ids or [uuid.UUID(int=0)])


def check_area_param(ctx: Ctx, db: Session, area_id):
    if area_id is None:
        return
    if db.get(m.Area, area_id) is None or not ctx.sees(area_id):
        raise not_found()

"""Admin routes (/api/v1/admin). Every successful mutation writes admin_audit in the same transaction."""
import uuid

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import audit, idem
from . import models as m
from . import serial
from .db import get_db
from .deps import ADMIN, Ctx
from .errors import ApiError, not_found, validation
from .schemas import (AreaCreate, AreaPatch, AssignmentCreate, CameraCreate, CameraPatch, GatewayCreate, GatewayPatch,
                      NotificationSettingsBody, RecipientCreate, RecipientPatch, UserCreate, UserPatch)
from .security import hash_password, new_device_token, token_hash
from .util import decode_cursor, mask_target, normalize_target, now, page
from .routes_api import Limit

router = APIRouter(prefix='/api/v1/admin')
Key = Header(alias='Idempotency-Key')
CRED_TEXT = 'Simpan token ini di konfigurasi STB (mode 600). Token hanya ditampilkan sekali.'


def _list(db, ctx, model, op, cursor, limit, fn, filters=None, where=()):
    filters = filters or {}
    q = select(model).where(*where)
    if cursor:
        q = q.where(model.id > uuid.UUID(decode_cursor(cursor, op, filters, ctx.user.id)))
    rows = list(db.scalars(q.order_by(model.id).limit(limit + 1)))
    rows, info = page(rows, limit, op, filters, ctx.user.id, lambda r: str(r.id))
    return {'data': [fn(r) for r in rows], 'page': info}


def _flush_conflict(db):
    try:
        db.flush()
    except IntegrityError:
        raise ApiError(409, 'CONFLICT') from None


# ---------------------------------------------------------------- users
@router.get('/users')
def list_users(cursor: str | None = None, limit: int = Limit, ctx: Ctx = Depends(ADMIN), db: Session = Depends(get_db)):
    return _list(db, ctx, m.User, 'adminListUser', cursor, limit, lambda u: serial.user(db, u))


@router.post('/users', status_code=201)
def create_user(body: UserCreate, request: Request, key: uuid.UUID = Key, ctx: Ctx = Depends(ADMIN),
                db: Session = Depends(get_db)):
    def fn():
        if db.scalar(select(m.User.id).where(m.User.username == body.username)):
            raise ApiError(409, 'CONFLICT', 'Username sudah dipakai.')
        u = m.User(username=body.username, display_name=body.display_name, role=body.role, active=True,
                   password_hash=hash_password(body.password))
        db.add(u)
        _flush_conflict(db)
        audit.write(db, ctx.user.id, 'adminCreateUser', 'user', u.id,
                    {'username': u.username, 'display_name': u.display_name, 'role': u.role, 'password': 'set',
                     'password_set': True})
        return 201, serial.user(db, u)
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json'), fn)


@router.patch('/users/{user_id}')
def update_user(user_id: uuid.UUID, body: UserPatch, request: Request, key: uuid.UUID = Key,
                ctx: Ctx = Depends(ADMIN), db: Session = Depends(get_db)):
    def fn():
        # serialise admin-count checks
        list(db.scalars(select(m.User.id).where(m.User.role == 'admin').with_for_update()))
        u = db.get(m.User, user_id, with_for_update=True)
        if u is None:
            raise not_found()
        before = {'display_name': u.display_name, 'role': u.role, 'active': u.active}
        changes = body.model_dump(exclude_unset=True)
        for k, v in changes.items():
            if v is not None:
                setattr(u, k, v)
        if before['role'] == 'admin' and before['active'] and (u.role != 'admin' or not u.active):
            others = db.scalar(select(func.count()).select_from(m.User).where(
                m.User.role == 'admin', m.User.active.is_(True), m.User.id != u.id))
            if not others:
                raise ApiError(409, 'CONFLICT', 'Admin aktif terakhir tidak boleh dinonaktifkan/diturunkan.')
        if before['active'] and not u.active:
            db.execute(update(m.AuthSession).where(m.AuthSession.user_id == u.id,
                                                   m.AuthSession.revoked_at.is_(None)).values(revoked_at=now()))
        after = {'display_name': u.display_name, 'role': u.role, 'active': u.active}
        audit.write(db, ctx.user.id, 'adminUpdateUser', 'user', u.id, audit.diff(before, after))
        db.flush()
        return 200, serial.user(db, u)
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json', exclude_unset=True), fn)


# ---------------------------------------------------------------- areas & assignments
def ensure_settings(db, area_id):
    s = db.get(m.NotificationSettings, area_id)
    if s is None:
        s = m.NotificationSettings(area_id=area_id, enabled=True, reminders_enabled=False,
                                   reminder_interval_seconds=300, max_reminders=3, max_initial_age_seconds=300,
                                   evidence_wait_seconds=60)
        db.add(s)
        db.flush()
    return s


@router.post('/areas', status_code=201)
def create_area(body: AreaCreate, request: Request, key: uuid.UUID = Key, ctx: Ctx = Depends(ADMIN),
                db: Session = Depends(get_db)):
    def fn():
        a = m.Area(name=body.name, active=True)
        db.add(a)
        db.flush()
        ensure_settings(db, a.id)
        audit.write(db, ctx.user.id, 'adminCreateArea', 'area', a.id, {'name': a.name})
        return 201, serial.area(a)
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json'), fn)


@router.patch('/areas/{area_id}')
def update_area(area_id: uuid.UUID, body: AreaPatch, request: Request, key: uuid.UUID = Key,
                ctx: Ctx = Depends(ADMIN), db: Session = Depends(get_db)):
    def fn():
        a = db.get(m.Area, area_id, with_for_update=True)
        if a is None:
            raise not_found()
        before = serial.area(a)
        for k, v in body.model_dump(exclude_unset=True).items():
            if v is not None:
                setattr(a, k, v)
        audit.write(db, ctx.user.id, 'adminUpdateArea', 'area', a.id, audit.diff(before, serial.area(a)))
        return 200, serial.area(a)
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json', exclude_unset=True), fn)


@router.get('/assignments')
def list_assignments(cursor: str | None = None, limit: int = Limit, ctx: Ctx = Depends(ADMIN),
                     db: Session = Depends(get_db)):
    return _list(db, ctx, m.AreaAssignment, 'adminAssignments', cursor, limit,
                 lambda a: {'id': str(a.id), 'user_id': str(a.user_id), 'area_id': str(a.area_id)})


@router.post('/assignments', status_code=201)
def assign(body: AssignmentCreate, request: Request, key: uuid.UUID = Key, ctx: Ctx = Depends(ADMIN),
           db: Session = Depends(get_db)):
    def fn():
        u, a = db.get(m.User, body.user_id), db.get(m.Area, body.area_id)
        if u is None or a is None:
            raise not_found()
        if u.role == 'admin' or not a.active:
            raise ApiError(409, 'CONFLICT', 'Penugasan hanya untuk PIC/viewer pada area aktif.')
        if db.scalar(select(m.AreaAssignment.id).where(m.AreaAssignment.user_id == u.id,
                                                       m.AreaAssignment.area_id == a.id)):
            raise ApiError(409, 'CONFLICT', 'Penugasan sudah ada.')
        row = m.AreaAssignment(user_id=u.id, area_id=a.id)
        db.add(row)
        _flush_conflict(db)
        audit.write(db, ctx.user.id, 'adminAssignArea', 'assignment', row.id,
                    {'user_id': str(u.id), 'area_id': str(a.id)})
        return 201, {'id': str(row.id), 'user_id': str(u.id), 'area_id': str(a.id)}
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json'), fn)


@router.delete('/assignments/{assignment_id}', status_code=204)
def unassign(assignment_id: uuid.UUID, request: Request, key: uuid.UUID = Key, ctx: Ctx = Depends(ADMIN),
             db: Session = Depends(get_db)):
    def fn():
        row = db.get(m.AreaAssignment, assignment_id, with_for_update=True)
        if row is None:
            raise not_found()
        audit.write(db, ctx.user.id, 'adminUnassignArea', 'assignment', row.id,
                    {'user_id': str(row.user_id), 'area_id': str(row.area_id)})
        db.delete(row)
        return 204, None
    return idem.run(db, request, ctx.user.id, key, None, fn)


# ---------------------------------------------------------------- gateways
@router.get('/gateways')
def list_gateways(cursor: str | None = None, limit: int = Limit, ctx: Ctx = Depends(ADMIN),
                  db: Session = Depends(get_db)):
    return _list(db, ctx, m.Gateway, 'adminListGateway', cursor, limit, serial.gateway)


@router.post('/gateways', status_code=201)
def create_gateway(body: GatewayCreate, request: Request, key: uuid.UUID = Key, ctx: Ctx = Depends(ADMIN),
                   db: Session = Depends(get_db)):
    def fn():
        token = new_device_token()
        g = m.Gateway(name=body.name, active=True, token_hash=token_hash(token), status_revision=0)
        db.add(g)
        db.flush()
        audit.write(db, ctx.user.id, 'adminCreateGateway', 'gateway', g.id, {'name': g.name, 'token': 'issued'})
        return 201, {'gateway': serial.gateway(g), 'device_token': token, 'description': CRED_TEXT}
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json'), fn, credential=True)


@router.patch('/gateways/{gateway_id}')
def update_gateway(gateway_id: uuid.UUID, body: GatewayPatch, request: Request, key: uuid.UUID = Key,
                   ctx: Ctx = Depends(ADMIN), db: Session = Depends(get_db)):
    def fn():
        g = db.get(m.Gateway, gateway_id, with_for_update=True)
        if g is None:
            raise not_found()
        before = serial.gateway(g)
        for k, v in body.model_dump(exclude_unset=True).items():
            if v is not None:
                setattr(g, k, v)
        audit.write(db, ctx.user.id, 'adminUpdateGateway', 'gateway', g.id, audit.diff(before, serial.gateway(g)))
        return 200, serial.gateway(g)
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json', exclude_unset=True), fn)


@router.post('/gateways/{gateway_id}/rotate-token')
def rotate_token(gateway_id: uuid.UUID, request: Request, key: uuid.UUID = Key, ctx: Ctx = Depends(ADMIN),
                 db: Session = Depends(get_db)):
    def fn():
        g = db.get(m.Gateway, gateway_id, with_for_update=True)
        if g is None:
            raise not_found()
        token = new_device_token()
        g.token_hash = token_hash(token)
        audit.write(db, ctx.user.id, 'rotateGatewayToken', 'gateway', g.id, {'token': 'rotated'})
        return 200, {'gateway': serial.gateway(g), 'device_token': token, 'description': CRED_TEXT}
    return idem.run(db, request, ctx.user.id, key, None, fn, credential=True)


# ---------------------------------------------------------------- cameras
@router.get('/cameras')
def list_cameras(cursor: str | None = None, limit: int = Limit, ctx: Ctx = Depends(ADMIN),
                 db: Session = Depends(get_db)):
    t = now()
    return _list(db, ctx, m.Camera, 'adminListCamera', cursor, limit, lambda c: serial.camera(c, t))


@router.post('/cameras', status_code=201)
def create_camera(body: CameraCreate, request: Request, key: uuid.UUID = Key, ctx: Ctx = Depends(ADMIN),
                  db: Session = Depends(get_db)):
    def fn():
        details = []
        if db.get(m.Gateway, body.gateway_id) is None:
            details.append({'field': 'gateway_id', 'message': 'gateway tidak terdaftar'})
        if db.get(m.Area, body.area_id) is None:
            details.append({'field': 'area_id', 'message': 'area tidak terdaftar'})
        if details:
            raise ApiError(422, 'VALIDATION_ERROR', details=details)
        if db.scalar(select(m.Camera.id).where(m.Camera.gateway_id == body.gateway_id,
                                               m.Camera.source_camera_id == body.source_camera_id)):
            raise ApiError(409, 'CONFLICT', 'Kamera sudah terdaftar untuk gateway ini.')
        c = m.Camera(gateway_id=body.gateway_id, source_camera_id=body.source_camera_id, name=body.name,
                     area_id=body.area_id, enabled=True, connectivity='unknown', monitoring='unknown')
        db.add(c)
        _flush_conflict(db)
        audit.write(db, ctx.user.id, 'adminCreateCamera', 'camera', c.id, body.model_dump(mode='json'))
        return 201, serial.camera(c)
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json'), fn)


@router.patch('/cameras/{camera_id}')
def update_camera(camera_id: uuid.UUID, body: CameraPatch, request: Request, key: uuid.UUID = Key,
                  ctx: Ctx = Depends(ADMIN), db: Session = Depends(get_db)):
    def fn():
        c = db.get(m.Camera, camera_id, with_for_update=True)
        if c is None:
            raise not_found()
        changes = body.model_dump(exclude_unset=True)
        if changes.get('area_id') and db.get(m.Area, changes['area_id']) is None:
            raise validation('area_id', 'area tidak terdaftar')
        before = {'name': c.name, 'area_id': str(c.area_id), 'enabled': c.enabled}
        for k, v in changes.items():
            if v is not None:
                setattr(c, k, v)
        audit.write(db, ctx.user.id, 'adminUpdateCamera', 'camera', c.id,
                    audit.diff(before, {'name': c.name, 'area_id': str(c.area_id), 'enabled': c.enabled}))
        return 200, serial.camera(c)
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json', exclude_unset=True), fn)


# ---------------------------------------------------------------- recipients & settings
def _area(db, area_id, lock=False):
    a = db.get(m.Area, area_id, with_for_update=lock)
    if a is None:
        raise not_found()
    return a


def _active_duplicate(db, area_id, kind, target, exclude=None):
    q = select(m.Recipient.id).where(m.Recipient.area_id == area_id, m.Recipient.kind == kind,
                                     m.Recipient.target == target, m.Recipient.active.is_(True))
    if exclude:
        q = q.where(m.Recipient.id != exclude)
    return db.scalar(q) is not None


@router.get('/areas/{area_id}/recipients')
def list_recipients(area_id: uuid.UUID, cursor: str | None = None, limit: int = Limit, ctx: Ctx = Depends(ADMIN),
                    db: Session = Depends(get_db)):
    _area(db, area_id)
    return _list(db, ctx, m.Recipient, 'listRecipients', cursor, limit, serial.recipient,
                 {'area_id': str(area_id)}, (m.Recipient.area_id == area_id,))


@router.post('/areas/{area_id}/recipients', status_code=201)
def create_recipient(area_id: uuid.UUID, body: RecipientCreate, request: Request, key: uuid.UUID = Key,
                     ctx: Ctx = Depends(ADMIN), db: Session = Depends(get_db)):
    def fn():
        _area(db, area_id, lock=True)
        target = normalize_target(body.kind, body.target)
        if body.active and _active_duplicate(db, area_id, body.kind, target):
            raise ApiError(409, 'CONFLICT', 'Penerima aktif dengan target sama sudah ada.')
        r = m.Recipient(area_id=area_id, kind=body.kind, label=body.label, target=target, active=body.active)
        db.add(r)
        db.flush()
        audit.write(db, ctx.user.id, 'createRecipient', 'recipient', r.id,
                    {'kind': r.kind, 'label': r.label, 'target': mask_target(r.kind, r.target), 'active': r.active})
        return 201, serial.recipient(r)
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json'), fn)


@router.patch('/areas/{area_id}/recipients/{recipient_id}')
def update_recipient(area_id: uuid.UUID, recipient_id: uuid.UUID, body: RecipientPatch, request: Request,
                     key: uuid.UUID = Key, ctx: Ctx = Depends(ADMIN), db: Session = Depends(get_db)):
    def fn():
        _area(db, area_id, lock=True)
        r = db.get(m.Recipient, recipient_id, with_for_update=True)
        if r is None or r.area_id != area_id:
            raise not_found()
        before = {'label': r.label, 'target': r.target, 'active': r.active}
        ch = body.model_dump(exclude_unset=True)
        if ch.get('target') is not None:
            r.target = normalize_target(r.kind, ch['target'])
        if ch.get('label') is not None:
            r.label = ch['label']
        if ch.get('active') is not None:
            r.active = ch['active']
        if r.active and (r.target != before['target'] or not before['active']) and _active_duplicate(
                db, area_id, r.kind, r.target, exclude=r.id):
            raise ApiError(409, 'CONFLICT', 'Penerima aktif dengan target sama sudah ada.')
        code = 'RECIPIENT_INACTIVE' if (before['active'] and not r.active) else (
            'RECIPIENT_CHANGED' if r.target != before['target'] else None)
        if code:
            db.execute(update(m.NotificationJob).where(
                m.NotificationJob.recipient_id == r.id, m.NotificationJob.status.in_(('queued', 'retrying'))).values(
                status='skipped', last_error_code=code, next_attempt_at=None, updated_at=now()))
        after = {'label': r.label, 'target': r.target, 'active': r.active}
        d = audit.diff(before, after)
        if 'target' in d:
            d['target'] = {'before': mask_target(r.kind, before['target']), 'after': mask_target(r.kind, r.target)}
        audit.write(db, ctx.user.id, 'updateRecipient', 'recipient', r.id, d)
        return 200, serial.recipient(r)
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json', exclude_unset=True), fn)


@router.get('/areas/{area_id}/notification-settings')
def get_settings_(area_id: uuid.UUID, ctx: Ctx = Depends(ADMIN), db: Session = Depends(get_db)):
    _area(db, area_id)
    s = ensure_settings(db, area_id)
    db.commit()
    return serial.settings(s)


@router.put('/areas/{area_id}/notification-settings')
def put_settings(area_id: uuid.UUID, body: NotificationSettingsBody, request: Request, key: uuid.UUID = Key,
                 ctx: Ctx = Depends(ADMIN), db: Session = Depends(get_db)):
    def fn():
        _area(db, area_id)
        s = ensure_settings(db, area_id)
        before = serial.settings(s)
        for k, v in body.model_dump().items():
            setattr(s, k, v)
        audit.write(db, ctx.user.id, 'putNotificationSettings', 'notification_settings', area_id,
                    audit.diff(before, serial.settings(s)))
        return 200, serial.settings(s)
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json'), fn)

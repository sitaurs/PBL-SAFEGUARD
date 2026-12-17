"""Android routes (/api/v1) for every role. Area scope is enforced in SQL."""
import uuid
from datetime import date as Date, datetime, time as Time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import RedirectResponse, Response
from pydantic import AwareDatetime
from sqlalchemy import and_, func, or_, select, tuple_
from sqlalchemy.orm import Session

from . import idem
from .config import get_settings
from . import models as m
from . import preview
from . import serial
from .db import get_db
from .deps import ANY, HANDLERS, Ctx, check_area_param, scope_filter, scoped
from .errors import ApiError, not_found, validation
from .schemas import FalsePositiveCreate, HandlingChange, NoteCreate
from .storage import StorageError, storage, unavailable
from .util import decode_cursor, now, page, sha256_hex, ts

router = APIRouter(prefix='/api/v1')
Limit = Query(20, ge=1, le=100)


def zone(name):
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        raise validation('timezone', 'timezone harus nama IANA, contoh Asia/Jakarta') from None


def _filters(**kw):
    return {k: (str(v) if v is not None else None) for k, v in kw.items()}


def camera_conn_filter(conn, t):
    obs = func.least(m.Camera.status_observed_at, func.coalesce(m.Camera.status_received_at,
                                                                  m.Camera.status_observed_at))
    fresh = and_(m.Camera.status_observed_at.is_not(None), obs >= t - timedelta(seconds=serial.STALE_S))
    stale = and_(m.Camera.status_observed_at.is_not(None), obs < t - timedelta(seconds=serial.STALE_S))
    if conn == 'unknown':
        return or_(m.Camera.status_observed_at.is_(None), and_(fresh, m.Camera.connectivity == 'unknown'))
    if conn == 'offline':
        return or_(stale, and_(fresh, m.Camera.connectivity == 'offline'))
    return and_(fresh, m.Camera.connectivity == 'online')


# ---------------------------------------------------------------- dashboard / areas / cameras
@router.get('/dashboard')
def dashboard(date: Date | None = None, timezone_: str = Query('Asia/Jakarta', alias='timezone'),
              area_id: uuid.UUID | None = None, ctx: Ctx = Depends(ANY), db: Session = Depends(get_db)):
    tz = zone(timezone_)
    check_area_param(ctx, db, area_id)
    t = now()
    day = date or t.astimezone(tz).date()
    start = datetime.combine(day, Time(0), tz)
    end = datetime.combine(day + timedelta(days=1), Time(0), tz)
    cq = select(m.Camera).where(m.Camera.enabled.is_(True), scope_filter(ctx, m.Camera.area_id))
    iq = [scope_filter(ctx, m.Incident.area_id)]
    if area_id:
        cq = cq.where(m.Camera.area_id == area_id)
        iq.append(m.Incident.area_id == area_id)
    counts = {'online': 0, 'offline': 0, 'unknown': 0}
    unavailable_n = 0
    for c in db.scalars(cq):
        conn, mon, _ = serial.camera_status(c, t)
        counts[conn] += 1
        unavailable_n += mon == 'unavailable'
    active = db.scalar(select(func.count()).select_from(m.Incident).where(*iq, m.Incident.detection_status == 'active'))
    today = db.scalar(select(func.count()).select_from(m.Incident).where(
        *iq, m.Incident.started_at >= start, m.Incident.started_at < end))
    return {'date': day.isoformat(), 'timezone': timezone_, 'cameras_online': counts['online'],
            'cameras_offline': counts['offline'], 'cameras_unknown': counts['unknown'],
            'monitoring_unavailable': unavailable_n, 'incidents_active': active, 'incidents_today': today}


@router.get('/areas')
def list_areas(cursor: str | None = None, limit: int = Limit, ctx: Ctx = Depends(ANY), db: Session = Depends(get_db)):
    q = select(m.Area).where(scope_filter(ctx, m.Area.id))
    if cursor:
        q = q.where(m.Area.id > uuid.UUID(decode_cursor(cursor, 'listAreas', {}, ctx.user.id)))
    rows = list(db.scalars(q.order_by(m.Area.id).limit(limit + 1)))
    rows, info = page(rows, limit, 'listAreas', {}, ctx.user.id, lambda r: str(r.id))
    return {'data': [serial.area(a) for a in rows], 'page': info}


@router.get('/cameras')
def list_cameras(cursor: str | None = None, limit: int = Limit, area_id: uuid.UUID | None = None,
                 connectivity: Literal['online', 'offline', 'unknown'] | None = None,
                 enabled: bool | None = None,
                 ctx: Ctx = Depends(ANY), db: Session = Depends(get_db)):
    check_area_param(ctx, db, area_id)
    f = _filters(area_id=area_id, connectivity=connectivity)
    if enabled is not None:
        f['enabled'] = enabled
    t = now()
    q = select(m.Camera).where(scope_filter(ctx, m.Camera.area_id))
    if enabled is not None:
        q = q.where(m.Camera.enabled.is_(enabled))
        if enabled:
            q = q.join(m.Gateway).where(m.Gateway.active.is_(True))
    if area_id:
        q = q.where(m.Camera.area_id == area_id)
    if connectivity:
        q = q.where(camera_conn_filter(connectivity, t))
    if cursor:
        q = q.where(m.Camera.id > uuid.UUID(decode_cursor(cursor, 'listCameras', f, ctx.user.id)))
    rows = list(db.scalars(q.order_by(m.Camera.id).limit(limit + 1)))
    rows, info = page(rows, limit, 'listCameras', f, ctx.user.id, lambda r: str(r.id))
    return {'data': [serial.camera(c, t) for c in rows], 'page': info}


def _camera(db, ctx, camera_id):
    c = db.get(m.Camera, camera_id)
    if c is None:
        raise not_found()
    scoped(ctx, c.area_id)
    return c


@router.get('/cameras/{camera_id}')
def get_camera(camera_id: uuid.UUID, ctx: Ctx = Depends(ANY), db: Session = Depends(get_db)):
    return serial.camera(_camera(db, ctx, camera_id))


@router.get('/cameras/{camera_id}/preview')
async def camera_preview(camera_id: uuid.UUID, if_none_match: str | None = Header(None),
                   ctx: Ctx = Depends(ANY), db: Session = Depends(get_db)):
    _camera(db, ctx, camera_id)  # area check BEFORE reading the cache or answering 304
    if get_settings().inference_url:
        from . import inference
        camera = _camera(db, ctx, camera_id)
        if get_settings().inference_gateway_id and str(camera.gateway_id) != get_settings().inference_gateway_id:
            raise ApiError(503, "PREVIEW_UNAVAILABLE")
        if not camera.enabled or db.scalar(select(func.count()).select_from(m.Camera).join(m.Gateway).where(m.Camera.source_camera_id == camera.source_camera_id, m.Camera.enabled.is_(True), m.Gateway.active.is_(True))) != 1:
            raise ApiError(503, 'PREVIEW_UNAVAILABLE')
        f = await inference.latest(camera.source_camera_id)
    else:
        f = preview.get(camera_id)
    if f is None:
        raise ApiError(503, 'PREVIEW_UNAVAILABLE', retry_after=1)
    age = (now() - min(f.captured_at, f.received_at)).total_seconds()
    if age > preview.FRESH_S:
        raise ApiError(503, 'PREVIEW_STALE', retry_after=1)
    headers = {'ETag': f.etag, 'Cache-Control': 'private, no-store', 'X-Captured-At': ts(f.captured_at),
               'X-Frame-Age-Seconds': f'{max(0.0, age):.3f}'}
    if if_none_match and if_none_match == f.etag:
        return Response(status_code=304, headers=headers)
    return Response(f.jpeg, media_type='image/jpeg', headers=headers)


# ---------------------------------------------------------------- incidents
def _incident(db, ctx, incident_id, lock=False) -> m.Incident:
    i = db.get(m.Incident, incident_id, with_for_update=lock)
    if i is None:
        raise not_found()
    scoped(ctx, i.area_id)
    return i


@router.get('/incidents')
def list_incidents(cursor: str | None = None, limit: int = Limit, from_: AwareDatetime | None = Query(None, alias='from'),
                   to: AwareDatetime | None = None, area_id: uuid.UUID | None = None,
                   camera_id: uuid.UUID | None = None,
                   violation_type: Literal['no_helmet', 'no_vest', 'both'] | None = None,
                   detection_status: Literal['active', 'ended'] | None = None,
                   handling_status: Literal['new', 'accepted', 'in_progress', 'done'] | None = None,
                   ctx: Ctx = Depends(ANY), db: Session = Depends(get_db)):
    if from_ and to and (from_ >= to or to - from_ > timedelta(days=366)):
        raise validation('to', 'rentang [from,to) tidak valid atau lebih dari 366 hari')
    check_area_param(ctx, db, area_id)
    f = _filters(**{'from': ts(from_), 'to': ts(to)}, area_id=area_id, camera_id=camera_id,
                 violation_type=violation_type, detection_status=detection_status, handling_status=handling_status)
    q = select(m.Incident).where(scope_filter(ctx, m.Incident.area_id))
    for col, val in ((m.Incident.area_id, area_id), (m.Incident.camera_id, camera_id),
                     (m.Incident.violation_type, violation_type), (m.Incident.detection_status, detection_status),
                     (m.Incident.handling_status, handling_status)):
        if val is not None:
            q = q.where(col == val)
    if from_:
        q = q.where(m.Incident.started_at >= from_)
    if to:
        q = q.where(m.Incident.started_at < to)
    if cursor:
        k = decode_cursor(cursor, 'listIncidents', f, ctx.user.id)
        q = q.where(tuple_(m.Incident.started_at, m.Incident.id) <
                    tuple_(datetime.fromisoformat(k[0]), uuid.UUID(k[1])))
    rows = list(db.scalars(q.order_by(m.Incident.started_at.desc(), m.Incident.id.desc()).limit(limit + 1)))
    rows, info = page(rows, limit, 'listIncidents', f, ctx.user.id,
                      lambda r: [r.started_at.astimezone(timezone.utc).isoformat(), str(r.id)])
    evidence_ids = {i.primary_evidence_id for i in rows if i.primary_evidence_id is not None}
    evidence_by_id = ({e.id: e for e in db.scalars(
        select(m.Evidence).where(m.Evidence.id.in_(evidence_ids)))} if evidence_ids else {})
    return {'data': [serial.incident(db, i, evidence_by_id.get(i.primary_evidence_id)) for i in rows],
            'page': info}


@router.get('/incidents/{incident_id}')
def get_incident(incident_id: uuid.UUID, ctx: Ctx = Depends(ANY), db: Session = Depends(get_db)):
    return serial.incident(db, _incident(db, ctx, incident_id))


def timeline_add(db, incident_id, action, actor_type, actor_id, detail, occurred_at=None, t=None):
    t = t or now()
    db.add(m.TimelineEntry(incident_id=incident_id, occurred_at=occurred_at or t, recorded_at=t,
                           actor_type=actor_type, actor_id=actor_id, action=action, detail=detail))


ALLOWED = {('new', 'accepted'), ('accepted', 'in_progress'), ('in_progress', 'done'), ('done', 'accepted')}


@router.patch('/incidents/{incident_id}/handling')
def change_handling(incident_id: uuid.UUID, body: HandlingChange, request: Request,
                    key: uuid.UUID = Header(alias='Idempotency-Key'), ctx: Ctx = Depends(HANDLERS),
                    db: Session = Depends(get_db)):
    def fn():
        inc = _incident(db, ctx, incident_id, lock=True)
        if body.expected_version != inc.version:
            raise ApiError(409, 'VERSION_CONFLICT')
        old, new = inc.handling_status, body.status
        if (old, new) not in ALLOWED:
            raise ApiError(409, 'INVALID_TRANSITION')
        is_admin = ctx.role == 'admin'
        if not is_admin:
            if old == 'done':
                raise ApiError(403, 'FORBIDDEN', 'Hanya admin yang dapat membuka ulang insiden.')
            if old == 'new' and body.assignee_id not in (None, ctx.user.id):
                raise ApiError(403, 'FORBIDDEN', 'PIC hanya dapat menerima insiden untuk dirinya sendiri.')
            if old in ('accepted', 'in_progress') and inc.assignee_id != ctx.user.id:
                raise ApiError(403, 'FORBIDDEN', 'Hanya PIC penanggung jawab yang dapat melanjutkan.')
        assignee = inc.assignee_id
        if new == 'accepted':
            if body.assignee_id is not None:
                u = db.get(m.User, body.assignee_id)
                ok = (u is not None and u.role == 'pic' and u.active and db.scalar(
                    select(m.AreaAssignment.id).where(m.AreaAssignment.user_id == u.id,
                                                      m.AreaAssignment.area_id == inc.area_id)))
                if not ok:
                    raise validation('assignee_id', 'assignee harus PIC aktif yang ditugaskan di area insiden')
                assignee = body.assignee_id
            elif old == 'new':
                if is_admin:
                    raise validation('assignee_id', 'admin wajib menunjuk PIC')
                assignee = ctx.user.id
            if old == 'done' and (body.note is None or not body.note.strip()):
                raise validation('note', 'catatan wajib saat membuka ulang')
        elif body.assignee_id is not None and body.assignee_id != inc.assignee_id:
            raise validation('assignee_id', 'assignee hanya dapat diganti saat menerima insiden')
        t = now()
        inc.handling_status, inc.assignee_id = new, assignee
        inc.version += 1
        inc.updated_at = t
        detail = {'from': old, 'to': new, 'assignee_id': str(assignee) if assignee else None}
        if body.note:
            detail['note'] = body.note
        timeline_add(db, inc.id, 'handling.changed', 'user', ctx.user.id, detail, t=t)
        db.flush()
        return 200, serial.incident(db, inc)
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json', exclude_unset=True), fn)


@router.post('/incidents/{incident_id}/notes', status_code=201)
def create_note(incident_id: uuid.UUID, body: NoteCreate, request: Request,
                key: uuid.UUID = Header(alias='Idempotency-Key'), ctx: Ctx = Depends(HANDLERS),
                db: Session = Depends(get_db)):
    def fn():
        inc = _incident(db, ctx, incident_id)
        if not body.text.strip():
            raise validation('text', 'catatan tidak boleh kosong')
        t = now()
        n = m.IncidentNote(incident_id=inc.id, author_id=ctx.user.id, text=body.text, created_at=t)
        db.add(n)
        db.flush()
        timeline_add(db, inc.id, 'note.added', 'user', ctx.user.id, {'note_id': str(n.id)}, t=t)
        return 201, serial.note(n)
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json'), fn)


@router.post('/incidents/{incident_id}/false-positive-reports', status_code=201)
def report_false_positive(incident_id: uuid.UUID, body: FalsePositiveCreate, request: Request,
                          key: uuid.UUID = Header(alias='Idempotency-Key'), ctx: Ctx = Depends(HANDLERS),
                          db: Session = Depends(get_db)):
    def fn():
        inc = _incident(db, ctx, incident_id, lock=True)
        t = now()
        r = m.FalsePositiveReport(incident_id=inc.id, reported_by=ctx.user.id, reason=body.reason, created_at=t)
        db.add(r)
        db.flush()
        inc.false_positive_report_count += 1
        inc.version += 1
        inc.updated_at = t
        timeline_add(db, inc.id, 'false_positive.reported', 'user', ctx.user.id, {'report_id': str(r.id)}, t=t)
        return 201, serial.report(r)
    return idem.run(db, request, ctx.user.id, key, body.model_dump(mode='json'), fn)


@router.get('/incidents/{incident_id}/timeline')
def incident_timeline(incident_id: uuid.UUID, cursor: str | None = None, limit: int = Limit,
                      ctx: Ctx = Depends(ANY), db: Session = Depends(get_db)):
    _incident(db, ctx, incident_id)
    f = {'incident_id': str(incident_id)}
    q = select(m.TimelineEntry).where(m.TimelineEntry.incident_id == incident_id)
    if cursor:
        k = decode_cursor(cursor, 'incidentTimeline', f, ctx.user.id)
        q = q.where(tuple_(m.TimelineEntry.recorded_at, m.TimelineEntry.id) >
                    tuple_(datetime.fromisoformat(k[0]), uuid.UUID(k[1])))
    rows = list(db.scalars(q.order_by(m.TimelineEntry.recorded_at, m.TimelineEntry.id).limit(limit + 1)))
    rows, info = page(rows, limit, 'incidentTimeline', f, ctx.user.id,
                      lambda r: [r.recorded_at.astimezone(timezone.utc).isoformat(), str(r.id)])
    return {'data': [serial.timeline(e) for e in rows], 'page': info}


@router.get('/incidents/{incident_id}/notifications')
def incident_notifications(incident_id: uuid.UUID, cursor: str | None = None, limit: int = Limit,
                           ctx: Ctx = Depends(ANY), db: Session = Depends(get_db)):
    _incident(db, ctx, incident_id)
    f = {'incident_id': str(incident_id)}
    q = select(m.NotificationJob).where(m.NotificationJob.incident_id == incident_id)
    if cursor:
        q = q.where(m.NotificationJob.id > uuid.UUID(decode_cursor(cursor, 'incidentNotifications', f, ctx.user.id)))
    rows = list(db.scalars(q.order_by(m.NotificationJob.id).limit(limit + 1)))
    rows, info = page(rows, limit, 'incidentNotifications', f, ctx.user.id, lambda r: str(r.id))
    return {'data': [serial.notification(j) for j in rows], 'page': info}


@router.get('/evidence/{evidence_id}/content')
def evidence_content(evidence_id: uuid.UUID, ctx: Ctx = Depends(ANY), db: Session = Depends(get_db)):
    row = db.execute(select(m.Evidence, m.Incident.area_id).join(
        m.Incident, m.Evidence.incident_id == m.Incident.id).where(m.Evidence.id == evidence_id)).first()
    if row is None:
        raise not_found()
    ev, area_id = row
    scoped(ctx, area_id)  # checked before touching storage
    try:
        signed = storage().signed_get(ev.storage_key,get_settings().storage_url_ttl_s)
        if signed:
            return RedirectResponse(signed,status_code=307,headers={'Cache-Control':'private, no-store'})
        data = storage().get(ev.storage_key)
    except StorageError:
        raise unavailable() from None
    if data is None or len(data) != ev.size_bytes or sha256_hex(data) != ev.sha256:
        raise ApiError(500, 'INTERNAL_ERROR', 'Bukti tersimpan tidak utuh.')
    return Response(data, media_type='image/jpeg', headers={'Cache-Control': 'private, no-store'})


# ---------------------------------------------------------------- report
VT_ORDER = {'no_helmet': 0, 'no_vest': 1, 'both': 2}


@router.get('/reports/incidents')
def incident_report(from_: AwareDatetime = Query(alias='from'), to: AwareDatetime = Query(),
                    timezone_: str = Query('Asia/Jakarta', alias='timezone'), area_id: uuid.UUID | None = None,
                    violation_type: Literal['no_helmet', 'no_vest', 'both'] | None = None,
                    ctx: Ctx = Depends(ANY), db: Session = Depends(get_db)):
    tz = zone(timezone_)
    if from_ >= to or to - from_ > timedelta(days=366):
        raise validation('to', 'rentang [from,to) tidak valid atau lebih dari 366 hari')
    check_area_param(ctx, db, area_id)
    q = (select(m.Incident.started_at, m.Incident.area_id, m.Area.name, m.Incident.violation_type)
         .join(m.Area, m.Area.id == m.Incident.area_id)
         .where(scope_filter(ctx, m.Incident.area_id), m.Incident.started_at >= from_, m.Incident.started_at < to))
    if area_id:
        q = q.where(m.Incident.area_id == area_id)
    if violation_type:
        q = q.where(m.Incident.violation_type == violation_type)
    groups = {}
    for started, aid, aname, vt in db.execute(q):
        k = (started.astimezone(tz).date().isoformat(), str(aid), vt)
        g = groups.setdefault(k, {'date': k[0], 'area_id': k[1], 'area_name': aname, 'violation_type': vt,
                                  'incidents': 0})
        g['incidents'] += 1
    rows = sorted(groups.values(), key=lambda r: (r['date'], r['area_id'], VT_ORDER[r['violation_type']]))
    return {'from': ts(from_), 'to': ts(to), 'timezone': timezone_,
            'total_incidents': sum(r['incidents'] for r in rows), 'rows': rows}

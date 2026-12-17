"""Gateway (STB) routes (/edge/v1). Identity comes from the device token only."""
import io
import logging
import uuid
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import Response
from PIL import Image, UnidentifiedImageError
from pydantic import AwareDatetime
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from . import models as m
from . import preview
from . import serial
from .db import get_db
from .deps import current_gateway
from .errors import ApiError, validation
from .routes_admin import ensure_settings
from .routes_api import timeline_add
from .schemas import Heartbeat, IncidentSnapshot
from .storage import StorageError, storage, unavailable
from .util import body_hash, mask_target, now, sha256_hex, ts

router = APIRouter(prefix='/edge/v1')
FUTURE = timedelta(seconds=300)
MAX_EVIDENCE = 5 * 1024 * 1024
MAX_PREVIEW = 1024 * 1024
MAX_EVIDENCE_PER_INCIDENT = 10
VIOLATION = {('helmet',): 'no_helmet', ('vest',): 'no_vest', ('helmet', 'vest'): 'both'}


def lock(db, *parts):
    db.execute(text('SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))'), {'k': '|'.join(map(str, parts))})


def _inbox(db, gw, kind, key):
    return db.get(m.GatewayInbox, (gw.id, kind, key))


# ---------------------------------------------------------------- heartbeat
@router.post('/heartbeat')
def heartbeat(body: Heartbeat, gw: m.Gateway = Depends(current_gateway), db: Session = Depends(get_db)):
    ids = [c.source_camera_id for c in body.cameras]
    if len(ids) != len(set(ids)):
        raise validation('cameras', 'source_camera_id duplikat')
    t = now()
    h = body_hash(body.model_dump(mode='json'))
    gw = db.scalar(select(m.Gateway).where(m.Gateway.id == gw.id).with_for_update()
                   .execution_options(populate_existing=True))
    old = _inbox(db, gw, 'heartbeat', body.request_id)
    if old is not None:
        if old.body_hash != h:
            raise ApiError(409, 'IDEMPOTENCY_CONFLICT')
        gw.last_seen_at = t
        db.commit()
        return old.response
    cams = {c.source_camera_id: c for c in db.scalars(select(m.Camera).where(
        m.Camera.gateway_id == gw.id, m.Camera.source_camera_id.in_(ids or ['']))) }
    if len(cams) != len(ids):
        raise ApiError(409, 'UNKNOWN_CAMERA')
    applied = body.status_revision > (gw.status_revision or 0)
    if applied:
        gw.status_revision = body.status_revision
        for c in body.cameras:
            cam = cams[c.source_camera_id]
            cam.connectivity, cam.monitoring, cam.fps = c.connectivity, c.monitoring, c.fps
            cam.status_observed_at, cam.status_received_at = c.observed_at, t
            if c.last_frame_at is not None:
                cam.last_seen_at = c.last_frame_at
    gw.last_seen_at = t
    ack = {'accepted': True, 'applied': applied, 'server_time': ts(t), 'next_heartbeat_seconds': 10}
    db.add(m.GatewayInbox(gateway_id=gw.id, kind='heartbeat', key=body.request_id, body_hash=h, response=ack,
                          created_at=t))
    db.execute(m.GatewayInbox.__table__.delete().where(m.GatewayInbox.kind == 'heartbeat',
                                                      m.GatewayInbox.gateway_id == gw.id,
                                                      m.GatewayInbox.created_at < t - timedelta(hours=1)))
    db.commit()
    return ack


# ---------------------------------------------------------------- incidents
def semantic(s: IncidentSnapshot):
    d = s.model_dump(mode='json', exclude={'event_id'})
    for k in ('confirmed_at', 'occurred_at', 'ended_at'):
        d[k] = ts(getattr(s, k))
    d['kinds'] = sorted(set(s.kinds))
    return d


def enqueue_initial(db, inc, t):
    s = ensure_settings(db, inc.area_id)
    if not s.enabled:
        return
    for r in db.scalars(select(m.Recipient).where(m.Recipient.area_id == inc.area_id, m.Recipient.active.is_(True))):
        db.execute(insert(m.NotificationJob).values(
            id=uuid.uuid4(), incident_id=inc.id, recipient_id=r.id, target=r.target,
            target_masked=mask_target(r.kind, r.target), kind='initial', reminder_index=0, status='queued',
            attempts=0, created_at=t, updated_at=t).on_conflict_do_nothing())


def wake_late_evidence_jobs(db, inc, t):
    """Late primary evidence: re-queue ONLY initial jobs that failed with EVIDENCE_UNAVAILABLE (same row = same
    dedup key), while the incident is active and still within max_initial_age_seconds. accepted/unknown/skipped
    and failures for other reasons are never touched."""
    s = ensure_settings(db, inc.area_id)
    if inc.detection_status != 'active' or t > inc.started_at + timedelta(seconds=s.max_initial_age_seconds):
        return 0
    res = db.execute(m.NotificationJob.__table__.update().where(
        m.NotificationJob.incident_id == inc.id, m.NotificationJob.kind == 'initial',
        m.NotificationJob.status == 'failed', m.NotificationJob.last_error_code == 'EVIDENCE_UNAVAILABLE')
        .values(status='queued', last_error_code=None, next_attempt_at=t, updated_at=t))
    return res.rowcount


@router.post('/incidents')
def upsert_incident(body: IncidentSnapshot, gw: m.Gateway = Depends(current_gateway), db: Session = Depends(get_db)):
    t = now()
    for k in ('confirmed_at', 'occurred_at', 'ended_at'):
        v = getattr(body, k)
        if v is not None and v - t > FUTURE:
            raise validation(k, 'timestamp lebih dari 5 menit di depan waktu server')
    raw_hash = body_hash(body.model_dump(mode='json'))
    lock(db, gw.id, body.source_incident_uid)
    lock(db, gw.id, 'event', body.event_id)
    old = _inbox(db, gw, 'incident', body.event_id)
    inc = db.scalar(select(m.Incident).where(m.Incident.gateway_id == gw.id,
                                             m.Incident.source_incident_uid == body.source_incident_uid)
                    .with_for_update())
    if old is not None:
        if old.body_hash != raw_hash:
            raise ApiError(409, 'IDEMPOTENCY_CONFLICT')
        ack = dict(old.response, duplicate=True, applied=False)
        if inc is not None:
            ack['current_source_revision'] = inc.source_revision
        db.commit()
        return ack
    sem = semantic(body)
    vt = VIOLATION[tuple(sorted(set(body.kinds)))]
    applied = False
    if inc is None:
        cam = db.scalar(select(m.Camera).where(m.Camera.gateway_id == gw.id,
                                               m.Camera.source_camera_id == body.source_camera_id))
        if cam is None:  # disabled-but-registered cameras are accepted: STB is the authority, keep history
            raise ApiError(409, 'UNKNOWN_CAMERA')
        area = db.get(m.Area, cam.area_id)
        inc = m.Incident(
            gateway_id=gw.id, source_incident_uid=body.source_incident_uid, source_incident_id=body.source_incident_id,
            camera_id=cam.id, source_camera_id=cam.source_camera_id, camera_name=cam.name, area_id=area.id,
            area_name=area.name, violation_type=vt, kinds=sem['kinds'], detection_status=body.detection_status,
            monitoring_status=body.monitoring_status, end_reason=body.end_reason, started_at=body.confirmed_at,
            detection_updated_at=body.occurred_at, ended_at=body.ended_at, received_at=t, updated_at=t,
            source_revision=body.source_revision, snapshot=sem, version=1, handling_status='new', assignee_id=None,
            evidence_status='awaiting' if body.evidence_expectation == 'pending' else 'unavailable',
            false_positive_report_count=0, max_violators=body.max_violators)
        db.add(inc)
        db.flush()
        timeline_add(db, inc.id, 'incident.confirmed', 'gateway', gw.id,
                     {'source_revision': body.source_revision, 'detection_status': body.detection_status},
                     occurred_at=body.occurred_at, t=t)
        if body.detection_status == 'active' and cam.enabled:  # no new alerts for a disabled camera
            enqueue_initial(db, inc, t)
        applied = True
    else:
        if (inc.source_camera_id != body.source_camera_id or
                inc.snapshot.get('confirmed_at') != sem['confirmed_at']):
            raise ApiError(409, 'REVISION_CONFLICT', 'source_camera_id/confirmed_at tidak boleh berubah.')
        if body.source_revision == inc.source_revision:
            if inc.snapshot != sem:
                raise ApiError(409, 'REVISION_CONFLICT')
        elif body.source_revision > inc.source_revision:
            if inc.detection_status == 'ended' and body.detection_status == 'active':
                raise ApiError(409, 'REVISION_CONFLICT', 'Insiden yang sudah berakhir tidak dapat aktif lagi.')
            inc.detection_status, inc.monitoring_status = body.detection_status, body.monitoring_status
            inc.ended_at, inc.end_reason = body.ended_at, body.end_reason
            inc.kinds, inc.violation_type, inc.max_violators = sem['kinds'], vt, body.max_violators
            inc.source_revision, inc.snapshot = body.source_revision, sem
            inc.detection_updated_at = body.occurred_at
            if inc.evidence_status != 'available':
                inc.evidence_status = 'awaiting' if body.evidence_expectation == 'pending' else 'unavailable'
            inc.version += 1
            inc.updated_at = t
            timeline_add(db, inc.id, 'incident.updated', 'gateway', gw.id,
                         {'source_revision': body.source_revision, 'detection_status': body.detection_status},
                         occurred_at=body.occurred_at, t=t)
            applied = True
    ack = {'event_id': str(body.event_id), 'incident_id': str(inc.id), 'duplicate': False, 'applied': applied,
           'current_source_revision': inc.source_revision, 'received_at': ts(t)}
    db.add(m.GatewayInbox(gateway_id=gw.id, kind='incident', key=body.event_id, body_hash=raw_hash,
                          incident_id=inc.id, response=ack, created_at=t))
    db.commit()
    return ack


# ---------------------------------------------------------------- evidence
def _jpeg_size(data):
    try:
        with Image.open(io.BytesIO(data)) as im:
            fmt, size = im.format, im.size
            im.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError):
        return None
    return size if fmt == 'JPEG' else None


@router.post('/incidents/{source_incident_uid}/evidence')
def upload_evidence(source_incident_uid: uuid.UUID, evidence_id: uuid.UUID = Form(),
                    captured_at: AwareDatetime = Form(), sha256: str = Form(pattern=r'^[a-f0-9]{64}$'),
                    match_quality: Literal['exact_frame', 'nearest_frame'] = Form(),
                    source_frame_seq: int | None = Form(None, ge=0, le=4294967295), file: UploadFile = File(),
                    gw: m.Gateway = Depends(current_gateway), db: Session = Depends(get_db)):
    t = now()
    if (file.content_type or '').split(';')[0].strip().lower() != 'image/jpeg':
        raise ApiError(415, 'UNSUPPORTED_MEDIA_TYPE')
    data = file.file.read(MAX_EVIDENCE + 1)
    if len(data) > MAX_EVIDENCE:
        raise ApiError(413, 'PAYLOAD_TOO_LARGE')
    if captured_at - t > FUTURE:
        raise validation('captured_at', 'timestamp lebih dari 5 menit di depan waktu server')
    size = _jpeg_size(data) if data else None
    if size is None:
        raise validation('file', 'file bukan JPEG yang valid')
    if size[0] * size[1] > 20_000_000:
        raise validation('file', 'resolusi lebih dari 20 megapiksel')
    if sha256_hex(data) != sha256:
        raise validation('sha256', 'sha256 tidak cocok dengan isi file')
    lock(db, gw.id, source_incident_uid)
    lock(db, 'evidence', evidence_id)
    inc = db.scalar(select(m.Incident).where(m.Incident.gateway_id == gw.id,
                                             m.Incident.source_incident_uid == source_incident_uid)
                    .with_for_update())
    existing = db.get(m.Evidence, evidence_id)
    if existing is not None:
        same = (inc is not None and existing.incident_id == inc.id and existing.gateway_id == gw.id
                and existing.sha256 == sha256 and existing.captured_at == captured_at
                and existing.match_quality == match_quality and existing.source_frame_seq == source_frame_seq)
        if not same:
            raise ApiError(409, 'IDEMPOTENCY_CONFLICT')
        db.commit()
        return serial.evidence(existing)
    if inc is None:
        raise ApiError(409, 'INCIDENT_NOT_INGESTED')
    count = db.scalar(select(func.count()).select_from(m.Evidence).where(m.Evidence.incident_id == inc.id))
    if count >= MAX_EVIDENCE_PER_INCIDENT:
        raise ApiError(409, 'CONFLICT', 'Batas 10 bukti per insiden tercapai.')
    key = f'evidence/{inc.id}/{evidence_id}.jpg'
    try:
        storage().put(key, data)
    except StorageError:
        raise unavailable() from None
    ev = m.Evidence(id=evidence_id, incident_id=inc.id, gateway_id=gw.id, captured_at=captured_at, received_at=t,
                    size_bytes=len(data), sha256=sha256, match_quality=match_quality,
                    source_frame_seq=source_frame_seq, storage_key=key)
    db.add(ev)
    if inc.primary_evidence_id is None:
        inc.primary_evidence_id = evidence_id
        inc.evidence_status = 'available'
        wake_late_evidence_jobs(db, inc, t)
        # A first attempt may already be sleeping for evidence. Make that same
        # unsent job due in this transaction; accepted/unknown jobs stay intact.
        db.execute(m.NotificationJob.__table__.update().where(
            m.NotificationJob.incident_id == inc.id, m.NotificationJob.kind == 'initial',
            m.NotificationJob.status == 'queued', m.NotificationJob.attempts == 0)
            .values(next_attempt_at=t, updated_at=t))
    inc.version += 1
    inc.updated_at = t
    db.flush()
    timeline_add(db, inc.id, 'evidence.stored', 'gateway', gw.id, {'evidence_id': str(evidence_id)},
                 occurred_at=captured_at, t=t)
    db.commit()
    logging.getLogger('safeguard.evidence').info(
        'evidence committed incident=%s evidence=%s handler_s=%.3f',
        inc.id, ev.id, (now() - t).total_seconds())
    return serial.evidence(ev)


# ---------------------------------------------------------------- preview
@router.put('/cameras/{source_camera_id}/preview', status_code=204)
def upload_preview(source_camera_id: str, captured_at: AwareDatetime = Form(),
                   source_frame_seq: int | None = Form(None, ge=0, le=4294967295), file: UploadFile = File(),
                   gw: m.Gateway = Depends(current_gateway), db: Session = Depends(get_db)):
    t = now()
    if (file.content_type or '').split(';')[0].strip().lower() != 'image/jpeg':
        raise ApiError(415, 'UNSUPPORTED_MEDIA_TYPE')
    data = file.file.read(MAX_PREVIEW + 1)
    if len(data) > MAX_PREVIEW:
        raise ApiError(413, 'PAYLOAD_TOO_LARGE')
    if captured_at - t > timedelta(seconds=5):
        raise validation('captured_at', 'timestamp di masa depan')
    size = _jpeg_size(data) if data else None
    if size is None or size[0] * size[1] > 2_000_000:
        raise validation('file', 'preview harus JPEG valid maksimal 2 megapiksel')
    cam = db.scalar(select(m.Camera).where(m.Camera.gateway_id == gw.id, m.Camera.source_camera_id == source_camera_id))
    if cam is None:
        raise ApiError(409, 'UNKNOWN_CAMERA')
    result, wait = preview.put(cam.id, data, captured_at, t)
    if result == 'rate':
        raise ApiError(429, 'RATE_LIMITED', retry_after=wait)
    return Response(status_code=204)

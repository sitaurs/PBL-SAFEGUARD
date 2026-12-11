"""Model -> contract JSON."""
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m
from .util import now, ts

STALE_S = 30


def user(db: Session, u: m.User):
    ids = sorted(str(a) for a in db.scalars(select(m.AreaAssignment.area_id).where(m.AreaAssignment.user_id == u.id)))
    return {'id': str(u.id), 'username': u.username, 'display_name': u.display_name, 'role': u.role,
            'active': u.active, 'area_ids': ids}


def area(a: m.Area):
    return {'id': str(a.id), 'name': a.name, 'active': a.active}


def gateway(g: m.Gateway):
    return {'id': str(g.id), 'name': g.name, 'active': g.active, 'last_seen_at': ts(g.last_seen_at)}


def camera_status(c: m.Camera, t=None):
    """Effective connectivity/monitoring: stale (>30 s) -> offline/unavailable; never observed -> unknown."""
    t = t or now()
    if c.status_observed_at is None:
        return 'unknown', 'unknown', False
    obs = min(c.status_observed_at, c.status_received_at or c.status_observed_at)
    if t - obs > timedelta(seconds=STALE_S):
        return 'offline', 'unavailable', True
    return c.connectivity, c.monitoring, False


def camera(c: m.Camera, t=None):
    conn, mon, stale = camera_status(c, t)
    return {'id': str(c.id), 'gateway_id': str(c.gateway_id), 'source_camera_id': c.source_camera_id,
            'name': c.name, 'area_id': str(c.area_id), 'enabled': c.enabled, 'connectivity': conn,
            'monitoring': mon, 'last_seen_at': ts(c.last_seen_at), 'status_observed_at': ts(c.status_observed_at),
            'is_stale': stale, 'fps': c.fps}


def evidence(e: m.Evidence | None):
    if e is None:
        return None
    return {'id': str(e.id), 'captured_at': ts(e.captured_at), 'received_at': ts(e.received_at),
            'content_type': 'image/jpeg', 'size_bytes': e.size_bytes, 'sha256': e.sha256,
            'content_path': f'/api/v1/evidence/{e.id}/content', 'match_quality': e.match_quality,
            'source_frame_seq': e.source_frame_seq}


_EVIDENCE_UNSET = object()


def incident(db: Session, i: m.Incident, evidence_override=_EVIDENCE_UNSET):
    ev = (db.get(m.Evidence, i.primary_evidence_id) if i.primary_evidence_id else None
          ) if evidence_override is _EVIDENCE_UNSET else evidence_override
    return {'id': str(i.id), 'gateway_id': str(i.gateway_id), 'source_incident_uid': str(i.source_incident_uid),
            'source_incident_id': i.source_incident_id, 'camera_id': str(i.camera_id), 'camera_name': i.camera_name,
            'area_id': str(i.area_id), 'area_name': i.area_name, 'violation_type': i.violation_type,
            'detection_status': i.detection_status, 'monitoring_status': i.monitoring_status,
            'end_reason': i.end_reason, 'started_at': ts(i.started_at),
            'detection_updated_at': ts(i.detection_updated_at), 'ended_at': ts(i.ended_at),
            'received_at': ts(i.received_at), 'updated_at': ts(i.updated_at), 'source_revision': i.source_revision,
            'version': i.version, 'handling_status': i.handling_status,
            'assignee_id': str(i.assignee_id) if i.assignee_id else None, 'evidence_status': i.evidence_status,
            'primary_evidence': evidence(ev), 'false_positive_report_count': i.false_positive_report_count,
            'max_violators': i.max_violators}


def note(n: m.IncidentNote):
    return {'id': str(n.id), 'incident_id': str(n.incident_id), 'author_id': str(n.author_id), 'text': n.text,
            'created_at': ts(n.created_at)}


def report(r: m.FalsePositiveReport):
    return {'id': str(r.id), 'incident_id': str(r.incident_id), 'reported_by': str(r.reported_by),
            'reason': r.reason, 'created_at': ts(r.created_at)}


def timeline(e: m.TimelineEntry):
    return {'id': str(e.id), 'incident_id': str(e.incident_id), 'occurred_at': ts(e.occurred_at),
            'recorded_at': ts(e.recorded_at), 'actor_type': e.actor_type,
            'actor_id': str(e.actor_id) if e.actor_id else None, 'action': e.action, 'detail': e.detail}


def recipient(r: m.Recipient):
    return {'id': str(r.id), 'area_id': str(r.area_id), 'kind': r.kind, 'label': r.label, 'target': r.target,
            'active': r.active}


def settings(s: m.NotificationSettings):
    return {'enabled': s.enabled, 'reminders_enabled': s.reminders_enabled,
            'reminder_interval_seconds': s.reminder_interval_seconds, 'max_reminders': s.max_reminders,
            'max_initial_age_seconds': s.max_initial_age_seconds, 'evidence_wait_seconds': s.evidence_wait_seconds}


def notification(j: m.NotificationJob):
    return {'id': str(j.id), 'incident_id': str(j.incident_id), 'recipient_id': str(j.recipient_id),
            'target_masked': j.target_masked, 'kind': j.kind, 'reminder_index': j.reminder_index,
            'status': j.status, 'attempts': j.attempts, 'provider_message_id': j.provider_message_id,
            'last_error_code': j.last_error_code, 'next_attempt_at': ts(j.next_attempt_at),
            'created_at': ts(j.created_at), 'updated_at': ts(j.updated_at)}

"""Central database model. Matches CONTRACT-NOTES section 12.

Merged tables (allowed by the contract): camera_registry + camera_status -> cameras;
auth_sessions holds one row per login family, auth_refresh_tokens one row per rotated token.
"""
import uuid
from datetime import datetime

from sqlalchemy import (BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint,
                        func, Index)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

U = UUID(as_uuid=True)
TS = DateTime(timezone=True)


def uid():
    return uuid.uuid4()


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = 'users'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    display_name: Mapped[str] = mapped_column(String(100))
    role: Mapped[str] = mapped_column(String(16))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    password_hash: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())


class AuthSession(Base):
    """One login = one session family; access JWT carries this id as `sid`."""
    __tablename__ = 'auth_sessions'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    user_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('users.id'), index=True)
    started_at: Mapped[datetime] = mapped_column(TS)
    revoked_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)


class AuthRefreshToken(Base):
    __tablename__ = 'auth_refresh_tokens'
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('auth_sessions.id'), index=True)
    created_at: Mapped[datetime] = mapped_column(TS)
    used_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)


class LoginFailure(Base):
    __tablename__ = 'login_failures'
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(128))
    ip: Mapped[str] = mapped_column(String(64))
    at: Mapped[datetime] = mapped_column(TS)
    __table_args__ = (Index('ix_login_failures_key', 'username', 'ip', 'at'),)


class Area(Base):
    __tablename__ = 'areas'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class AreaAssignment(Base):
    __tablename__ = 'area_assignments'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    user_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('users.id'), index=True)
    area_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('areas.id'), index=True)
    __table_args__ = (UniqueConstraint('user_id', 'area_id', name='uq_assignment_user_area'),)


class Gateway(Base):
    __tablename__ = 'gateways'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    name: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    status_revision: Mapped[int] = mapped_column(BigInteger, default=0)


class Camera(Base):
    __tablename__ = 'cameras'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    gateway_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('gateways.id'), index=True)
    source_camera_id: Mapped[str] = mapped_column(String(24))
    name: Mapped[str] = mapped_column(String(100))
    area_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('areas.id'), index=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    connectivity: Mapped[str] = mapped_column(String(16), default='unknown')
    monitoring: Mapped[str] = mapped_column(String(16), default='unknown')
    last_seen_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    status_observed_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    status_received_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    fps: Mapped[float | None] = mapped_column(Float, nullable=True)
    __table_args__ = (UniqueConstraint('gateway_id', 'source_camera_id', name='uq_camera_gateway_source'),)


class Incident(Base):
    __tablename__ = 'incidents'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    gateway_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('gateways.id'))
    source_incident_uid: Mapped[uuid.UUID] = mapped_column(U)
    source_incident_id: Mapped[str] = mapped_column(String(128))
    camera_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('cameras.id'), index=True)
    source_camera_id: Mapped[str] = mapped_column(String(24))
    camera_name: Mapped[str] = mapped_column(String(100))
    area_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('areas.id'), index=True)
    area_name: Mapped[str] = mapped_column(String(100))
    violation_type: Mapped[str] = mapped_column(String(16))
    kinds: Mapped[list] = mapped_column(JSONB)
    detection_status: Mapped[str] = mapped_column(String(16))
    monitoring_status: Mapped[str] = mapped_column(String(16))
    end_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    started_at: Mapped[datetime] = mapped_column(TS, index=True)
    detection_updated_at: Mapped[datetime] = mapped_column(TS)
    ended_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    received_at: Mapped[datetime] = mapped_column(TS)
    updated_at: Mapped[datetime] = mapped_column(TS)
    source_revision: Mapped[int] = mapped_column(BigInteger)
    snapshot: Mapped[dict] = mapped_column(JSONB)  # semantic body of the applied revision
    version: Mapped[int] = mapped_column(Integer, default=1)
    handling_status: Mapped[str] = mapped_column(String(16), default='new')
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(U, ForeignKey('users.id'), nullable=True)
    evidence_status: Mapped[str] = mapped_column(String(16))
    primary_evidence_id: Mapped[uuid.UUID | None] = mapped_column(U, nullable=True)
    false_positive_report_count: Mapped[int] = mapped_column(Integer, default=0)
    max_violators: Mapped[int] = mapped_column(Integer)
    __table_args__ = (UniqueConstraint('gateway_id', 'source_incident_uid', name='uq_incident_gateway_uid'),
                      Index('ix_incidents_order', 'started_at', 'id'))


class Evidence(Base):
    __tablename__ = 'evidence'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True)  # evidence_id from STB, globally unique
    incident_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('incidents.id'), index=True)
    gateway_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('gateways.id'))
    captured_at: Mapped[datetime] = mapped_column(TS)
    received_at: Mapped[datetime] = mapped_column(TS)
    size_bytes: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    match_quality: Mapped[str] = mapped_column(String(16))
    source_frame_seq: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    storage_key: Mapped[str] = mapped_column(Text)


class IncidentNote(Base):
    __tablename__ = 'incident_notes'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    incident_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('incidents.id'), index=True)
    author_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('users.id'))
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS)


class FalsePositiveReport(Base):
    __tablename__ = 'false_positive_reports'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    incident_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('incidents.id'), index=True)
    reported_by: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('users.id'))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TS)


class TimelineEntry(Base):
    __tablename__ = 'incident_timeline'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    incident_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('incidents.id'), index=True)
    occurred_at: Mapped[datetime] = mapped_column(TS)
    recorded_at: Mapped[datetime] = mapped_column(TS)
    actor_type: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(U, nullable=True)
    action: Mapped[str] = mapped_column(String(64))
    detail: Mapped[dict] = mapped_column(JSONB)


class NotificationSettings(Base):
    __tablename__ = 'area_notification_settings'
    area_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('areas.id'), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    reminders_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    reminder_interval_seconds: Mapped[int] = mapped_column(Integer, default=300)
    max_reminders: Mapped[int] = mapped_column(Integer, default=3)
    max_initial_age_seconds: Mapped[int] = mapped_column(Integer, default=300)
    evidence_wait_seconds: Mapped[int] = mapped_column(Integer, default=60)


class Recipient(Base):
    __tablename__ = 'recipients'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    area_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('areas.id'), index=True)
    kind: Mapped[str] = mapped_column(String(8))
    label: Mapped[str] = mapped_column(String(100))
    target: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class NotificationJob(Base):
    __tablename__ = 'notification_jobs'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    incident_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('incidents.id'), index=True)
    recipient_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('recipients.id'))
    target: Mapped[str] = mapped_column(String(100))
    target_masked: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    reminder_index: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), default='queued')
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    provider_message_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TS)
    updated_at: Mapped[datetime] = mapped_column(TS)
    __table_args__ = (UniqueConstraint('incident_id', 'recipient_id', 'kind', 'reminder_index',
                                       name='uq_notification_dedup'),
                      Index('ix_notification_due', 'status', 'next_attempt_at'))


class NotificationAttempt(Base):
    __tablename__ = 'notification_attempts'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    job_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('notification_jobs.id'), index=True)
    started_at: Mapped[datetime] = mapped_column(TS)
    finished_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(16), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)


class GatewayInbox(Base):
    """Dedup of gateway events (kind=incident: event_id; kind=heartbeat: request_id)."""
    __tablename__ = 'gateway_inbox'
    gateway_id: Mapped[uuid.UUID] = mapped_column(U, ForeignKey('gateways.id'), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    key: Mapped[uuid.UUID] = mapped_column(U, primary_key=True)
    body_hash: Mapped[str] = mapped_column(String(64))
    incident_id: Mapped[uuid.UUID | None] = mapped_column(U, nullable=True)
    response: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(TS)


class MutationIdempotency(Base):
    __tablename__ = 'mutation_idempotency'
    actor_id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True)
    method: Mapped[str] = mapped_column(String(8), primary_key=True)
    path: Mapped[str] = mapped_column(String(300), primary_key=True)
    key: Mapped[uuid.UUID] = mapped_column(U, primary_key=True)
    body_hash: Mapped[str] = mapped_column(String(64))
    status_code: Mapped[int] = mapped_column(Integer, default=0)
    response: Mapped[str | None] = mapped_column(Text, nullable=True)   # JSON or Fernet token (credential)
    encrypted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TS)


class AdminAudit(Base):
    __tablename__ = 'admin_audit'
    id: Mapped[uuid.UUID] = mapped_column(U, primary_key=True, default=uid)
    actor_id: Mapped[uuid.UUID | None] = mapped_column(U, nullable=True)
    actor_label: Mapped[str] = mapped_column(String(32), default='user')
    at: Mapped[datetime] = mapped_column(TS)
    action: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[str] = mapped_column(String(64))
    changes: Mapped[dict] = mapped_column(JSONB)


class WorkerHeartbeat(Base):
    __tablename__ = 'worker_heartbeat'
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    at: Mapped[datetime] = mapped_column(TS)

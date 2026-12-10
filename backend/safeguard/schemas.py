"""Request bodies (extra fields forbidden, like additionalProperties: false in openapi.yaml)."""
import uuid
from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

Role = Literal['admin', 'pic', 'viewer']


class Body(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Login(Body):
    username: str
    password: str


class Refresh(Body):
    refresh_token: str = Field(min_length=1)


class UserCreate(Body):
    username: str = Field(min_length=3, max_length=64)
    display_name: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=12, max_length=128)
    role: Role


class UserPatch(Body):
    display_name: str | None = Field(None, min_length=1, max_length=100)
    role: Role | None = None
    active: bool | None = None


class AreaCreate(Body):
    name: str = Field(min_length=1, max_length=100)


class AreaPatch(Body):
    name: str | None = Field(None, min_length=1, max_length=100)
    active: bool | None = None


class AssignmentCreate(Body):
    user_id: uuid.UUID
    area_id: uuid.UUID


class GatewayCreate(Body):
    name: str = Field(min_length=1, max_length=100)


class GatewayPatch(Body):
    name: str | None = Field(None, min_length=1, max_length=100)
    active: bool | None = None


CamId = Field(pattern=r'^[A-Za-z0-9_-]{1,24}$')


class CameraCreate(Body):
    gateway_id: uuid.UUID
    source_camera_id: str = CamId
    name: str = Field(min_length=1, max_length=100)
    area_id: uuid.UUID


class CameraPatch(Body):
    name: str | None = Field(None, min_length=1, max_length=100)
    area_id: uuid.UUID | None = None
    enabled: bool | None = None


class HandlingChange(Body):
    status: Literal['accepted', 'in_progress', 'done']
    expected_version: int = Field(ge=1)
    assignee_id: uuid.UUID | None = None
    note: str | None = Field(None, min_length=1, max_length=2000)


class NoteCreate(Body):
    text: str = Field(min_length=1, max_length=2000)


class FalsePositiveCreate(Body):
    reason: str = Field(min_length=10, max_length=2000)


class RecipientCreate(Body):
    kind: Literal['phone', 'group']
    label: str = Field(min_length=1, max_length=100)
    target: str = Field(min_length=5, max_length=100)
    active: bool = True


class RecipientPatch(Body):
    label: str | None = Field(None, min_length=1, max_length=100)
    target: str | None = Field(None, min_length=5, max_length=100)
    active: bool | None = None


class NotificationSettingsBody(Body):
    enabled: bool
    reminders_enabled: bool
    reminder_interval_seconds: int = Field(ge=60, le=86400)
    max_reminders: int = Field(ge=0, le=20)
    max_initial_age_seconds: int = Field(ge=60, le=3600)
    evidence_wait_seconds: int = Field(ge=10, le=3600)


class CameraHeartbeat(Body):
    source_camera_id: str = CamId
    connectivity: Literal['online', 'offline', 'unknown']
    monitoring: Literal['running', 'paused', 'unavailable', 'unknown']
    observed_at: AwareDatetime
    last_frame_at: AwareDatetime | None
    fps: float | None = Field(ge=0)


class Heartbeat(Body):
    request_id: uuid.UUID
    status_revision: int = Field(ge=1)
    sent_at: AwareDatetime
    cameras: list[CameraHeartbeat] = Field(max_length=100)


class IncidentSnapshot(Body):
    event_id: uuid.UUID
    source_incident_uid: uuid.UUID
    source_incident_id: str = Field(min_length=1, max_length=128)
    source_revision: int = Field(ge=1)
    source_camera_id: str = CamId
    confirmed_at: AwareDatetime
    occurred_at: AwareDatetime
    detection_status: Literal['active', 'ended']
    monitoring_status: Literal['ok', 'lost']
    ended_at: AwareDatetime | None
    end_reason: Literal['recovered', 'person_left', 'monitoring_lost_timeout', 'unknown'] | None
    kinds: list[Literal['helmet', 'vest']] = Field(min_length=1, max_length=2)
    max_violators: int = Field(ge=1)
    evidence_expectation: Literal['pending', 'unavailable']

    @model_validator(mode='after')
    def _rules(self):
        if len(set(self.kinds)) != len(self.kinds):
            raise ValueError('kinds tidak boleh duplikat')
        if self.detection_status == 'active' and (self.ended_at is not None or self.end_reason is not None):
            raise ValueError('active: ended_at dan end_reason harus null')
        if self.detection_status == 'ended' and (self.ended_at is None or self.end_reason is None):
            raise ValueError('ended: ended_at dan end_reason wajib')
        if self.occurred_at < self.confirmed_at:
            raise ValueError('occurred_at tidak boleh sebelum confirmed_at')
        if self.ended_at is not None and self.ended_at < self.confirmed_at:
            raise ValueError('ended_at tidak boleh sebelum confirmed_at')
        return self

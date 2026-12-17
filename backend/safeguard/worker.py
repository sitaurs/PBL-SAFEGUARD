"""WhatsApp worker over the SQL outbox (notification_jobs).

Run: python -m safeguard.worker
- jobs are claimed with FOR UPDATE SKIP LOCKED and a lease; a crash mid-send leaves an unfinished attempt,
  which the next worker marks `unknown` (never blind-resent).
- conditions are re-evaluated right before every send.
"""
import logging
import random
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from . import gowa
from . import models as m
from .config import get_settings
from .db import session_factory
from .routes_admin import ensure_settings
from .serial import camera_status
from .storage import StorageError, storage
from .util import now, sha256_hex

log = logging.getLogger('safeguard.worker')
DELAYS = (5, 15, 60, 180)
MAX_ATTEMPTS = 5
SEND_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix='wa-recipient')
WIB = ZoneInfo('Asia/Jakarta')
MONTHS = ('Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni', 'Juli', 'Agustus', 'September', 'Oktober',
          'November', 'Desember')
VIOLATION_TEXT = {'no_helmet': 'tanpa helm', 'no_vest': 'tanpa rompi', 'both': 'tanpa helm dan rompi'}


def caption(inc: m.Incident, reminder_index=0):
    t = inc.started_at.astimezone(WIB)
    # Keep user-controlled names on one line and out of WhatsApp markup.
    def plain(value):
        return ' '.join(str(value).translate(str.maketrans('', '', '*_~`')).split())
    head = f'*SafeGuard · Pengingat {reminder_index}*' if reminder_index else '*SafeGuard · Peringatan APD*'
    return '\n'.join([head, '', f'*Pelanggaran:* {VIOLATION_TEXT[inc.violation_type]}',
                      f'*Area:* {plain(inc.area_name)}', f'*Kamera:* {plain(inc.camera_name)}',
                      f'*Waktu:* {t.day} {MONTHS[t.month - 1]} {t.year}, {t:%H:%M:%S} WIB',
                      f'*Terdeteksi:* hingga {inc.max_violators} orang melanggar', '',
                      'Mohon periksa lokasi dan lengkapi APD. Catat penanganan melalui aplikasi SafeGuard.',
                      '', f'Insiden {inc.id}'])


def _finish(job, status, code, t, next_at=None):
    job.status, job.last_error_code, job.next_attempt_at, job.lease_until, job.updated_at = status, code, next_at, None, t


def recover_leases(db, t):
    jobs = db.scalars(select(m.NotificationJob).where(m.NotificationJob.status == 'sending',
                                                      m.NotificationJob.lease_until < t).with_for_update(skip_locked=True))
    for job in jobs:
        open_attempt = db.scalar(select(m.NotificationAttempt).where(m.NotificationAttempt.job_id == job.id,
                                                                     m.NotificationAttempt.finished_at.is_(None)))
        if open_attempt is not None:
            open_attempt.outcome = 'ambiguous'
            _finish(job, 'unknown', 'SEND_OUTCOME_UNKNOWN', t)
        else:
            _finish(job, 'retrying' if job.attempts else 'queued', job.last_error_code, t, t)
    db.commit()


def evaluate(db, job, inc, s, rec, t, cam=None, evidence=None):
    """Returns ('send', jpeg) | ('wait', seconds) | ('skip'|'fail', code)."""
    cam = cam if cam is not None else db.get(m.Camera, inc.camera_id)
    if inc.detection_status != 'ended' and not cam.enabled:
        return 'skip', 'CAMERA_DISABLED'   # camera disabled after enqueue: no new alerts
    if job.kind == 'initial':
        # A confirmed incident still needs its first alert if it ends while
        # evidence is uploading. Freshness below prevents historical sends.
        if t > inc.started_at + timedelta(seconds=s.max_initial_age_seconds):
            return 'skip', 'INITIAL_EXPIRED'
        if not s.enabled:
            return 'skip', 'NOTIFICATIONS_DISABLED'
        if not rec.active or rec.target != job.target:
            return 'skip', 'RECIPIENT_INACTIVE' if not rec.active else 'RECIPIENT_CHANGED'
        if inc.evidence_status != 'available':
            if t > inc.received_at + timedelta(seconds=s.evidence_wait_seconds):
                return 'fail', 'EVIDENCE_UNAVAILABLE'
            return 'wait', 2
    else:
        if inc.detection_status == 'ended':
            return 'skip', 'INCIDENT_ENDED'
        if inc.handling_status == 'done':
            return 'skip', 'HANDLING_DONE'
        if not s.enabled:
            return 'skip', 'NOTIFICATIONS_DISABLED'
        if not s.reminders_enabled:
            return 'skip', 'REMINDERS_DISABLED'
        if job.reminder_index > s.max_reminders:
            return 'skip', 'REMINDER_LIMIT_REACHED'
        if not rec.active or rec.target != job.target:
            return 'skip', 'RECIPIENT_INACTIVE' if not rec.active else 'RECIPIENT_CHANGED'
        _, _, stale = camera_status(cam, t)
        if inc.monitoring_status != 'ok' or cam.status_observed_at is None or stale:
            return 'wait', 5
    ev = evidence if evidence is not None else db.get(m.Evidence, inc.primary_evidence_id)
    if ev is None:
        return 'wait', 1
    try:
        data = storage().get(ev.storage_key)
    except StorageError:
        data = None
    if data is None or sha256_hex(data) != ev.sha256:
        return 'wait', 5
    return 'send', data


def process_one(db, adapter, t=None):
    """Claim and process one due job. Returns True if a job was handled."""
    t = t or now()
    s_ = get_settings()
    claim = db.execute(select(m.NotificationJob, m.Incident, m.NotificationSettings,
                              m.Recipient, m.Camera, m.Evidence)
        .join(m.Incident, m.Incident.id == m.NotificationJob.incident_id)
        .join(m.Recipient, m.Recipient.id == m.NotificationJob.recipient_id)
        .join(m.Camera, m.Camera.id == m.Incident.camera_id)
        .outerjoin(m.NotificationSettings, m.NotificationSettings.area_id == m.Incident.area_id)
        .outerjoin(m.Evidence, m.Evidence.id == m.Incident.primary_evidence_id).where(
        m.NotificationJob.status.in_(('queued', 'retrying')),
        (m.NotificationJob.next_attempt_at.is_(None)) | (m.NotificationJob.next_attempt_at <= t))
        .order_by(m.NotificationJob.created_at, m.NotificationJob.id).limit(1)
        .with_for_update(of=m.NotificationJob, skip_locked=True)).first()
    if claim is None:
        db.rollback()
        return False
    job, inc, s, rec, cam, ev = claim
    s = s if s is not None else ensure_settings(db, inc.area_id)
    verdict, value = evaluate(db, job, inc, s, rec, t, cam, ev)
    if verdict == 'wait':
        job.next_attempt_at, job.updated_at = t + timedelta(seconds=value), t
        db.commit()
        return True
    if verdict in ('skip', 'fail'):
        _finish(job, 'skipped' if verdict == 'skip' else 'failed', value, t)
        db.commit()
        return True
    # send: persist sending + attempt BEFORE the request leaves
    job.status, job.lease_until, job.updated_at = 'sending', t + timedelta(seconds=s_.worker_lease_s), t
    job.attempts += 1
    attempt = m.NotificationAttempt(job_id=job.id, started_at=t)
    db.add(attempt)
    db.commit()
    kind = rec.kind
    send_start = time.monotonic()
    log.info('wa send_begin job=%s incident=%s recipient=%s incident_age_s=%.3f',
             job.id, inc.id, job.target_masked, (now() - inc.started_at).total_seconds())
    res = adapter.send_image(gowa.gowa_target(kind, job.target), caption(inc, job.reminder_index), value)
    log.info('wa send_end job=%s outcome=%s provider_s=%.3f',
             job.id, res.outcome, time.monotonic() - send_start)
    t2 = now() if t is None else max(now(), t)
    job = db.get(m.NotificationJob, job.id, with_for_update=True)
    attempt = db.get(m.NotificationAttempt, attempt.id)
    attempt.finished_at = None if res.outcome == gowa.UNKNOWN else t2
    attempt.outcome = {'accepted': 'accepted', 'retry': 'retryable', 'failed': 'permanent',
                       'unknown': 'ambiguous'}[res.outcome]
    attempt.error_code = res.code
    if res.outcome == gowa.ACCEPTED:
        job.provider_message_id = res.message_id
        _finish(job, 'accepted', None, t2)
        if s.enabled and s.reminders_enabled and job.reminder_index + 1 <= s.max_reminders:
            db.execute(insert(m.NotificationJob).values(
                incident_id=job.incident_id, recipient_id=job.recipient_id, target=job.target,
                target_masked=job.target_masked, kind='reminder', reminder_index=job.reminder_index + 1,
                status='queued', attempts=0, next_attempt_at=t2 + timedelta(seconds=s.reminder_interval_seconds),
                created_at=t2, updated_at=t2).on_conflict_do_nothing())
    elif res.outcome == gowa.RETRY and job.attempts < MAX_ATTEMPTS:
        delay = DELAYS[job.attempts - 1] * (1 + random.uniform(0, 0.2))
        if res.retry_after:
            delay = max(delay, res.retry_after)
        _finish(job, 'retrying', res.code, t2, t2 + timedelta(seconds=delay))
    elif res.outcome == gowa.UNKNOWN:
        _finish(job, 'unknown', res.code or 'SEND_OUTCOME_UNKNOWN', t2)
    else:
        _finish(job, 'failed', res.code, t2)
    db.commit()
    return True


def beat(db, t=None):
    db.execute(insert(m.WorkerHeartbeat).values(name='whatsapp', at=t or now())
               .on_conflict_do_update(index_elements=['name'], set_={'at': t or now()}))
    db.commit()


def _process_isolated(adapter, t):
    with session_factory()() as db:
        return process_one(db, adapter, t)


def run_once(adapter=None, t=None, max_jobs=50, concurrency=1, maintenance=True):
    adapter = adapter or gowa.adapter()
    db = session_factory()()
    try:
        if maintenance:
            recover_leases(db, t or now())
        n = 0
        if concurrency > 1:
            while n < max_jobs:
                futures = [SEND_POOL.submit(_process_isolated, adapter, t)
                           for _ in range(min(concurrency, 4, max_jobs - n))]
                handled = sum(f.result() for f in futures)
                n += handled
                if handled == 0:
                    break
        else:
            while n < max_jobs and process_one(db, adapter, t):
                n += 1
        if maintenance:
            beat(db, t)
        return n
    finally:
        db.close()


def main():
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s %(message)s')
    s = get_settings()
    log.info('worker started, GOWA mode=%s', s.gowa_mode)
    while True:
        try:
            run_once()
        except Exception as e:  # DB down etc.: keep running, retry later
            log.warning('worker cycle failed: %s', type(e).__name__)
        time.sleep(s.worker_poll_s)


if __name__ == '__main__':
    main()

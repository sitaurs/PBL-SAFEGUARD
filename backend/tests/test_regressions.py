"""Regression tests: config loading, GOWA HTTP classification, disabled cameras, late evidence, rate limit."""
import base64
import os
import subprocess
import sys
import uuid
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from conftest import ROOT, URL, idem, jpeg

from safeguard import config, gowa, ratelimit, worker
from safeguard import models as m
from safeguard.config import get_settings
from safeguard.db import session_factory
from safeguard.util import now, ts

SECRET = 'jwt-secret-must-not-be-printed-' + uuid.uuid4().hex


# ---------------------------------------------------------------- 1. configuration
def _write_env(path: Path, **values):
    path.write_text(''.join(f'{k}={v}\n' for k, v in values.items()), encoding='utf-8')
    if os.name == 'posix':
        path.chmod(0o600)


def _clean_env(env_file):
    env = {k: v for k, v in os.environ.items() if not k.startswith('SG_')}
    env['SG_ENV_FILE'] = str(env_file)
    return env


@pytest.fixture
def env_file(tmp_path):
    p = tmp_path / '.env'
    _write_env(p, SG_DATABASE_URL=URL, SG_JWT_SECRET=SECRET,
               SG_CREDENTIAL_KEY=base64.urlsafe_b64encode(os.urandom(32)).decode(),
               SG_STORAGE_DIR=str(tmp_path / 'evidence'), SG_GOWA_MODE='mock')
    return p


def test_env_file_read_and_process_env_wins(env_file, monkeypatch):
    for k in list(os.environ):
        if k.startswith('SG_'):
            monkeypatch.delenv(k)
    monkeypatch.setenv('SG_ENV_FILE', str(env_file))
    s = config.load_settings()
    assert s.jwt_secret == SECRET and s.database_url == URL
    monkeypatch.setenv('SG_JWT_SECRET', 'from-process-env')
    assert config.load_settings().jwt_secret == 'from-process-env'


def test_missing_config_names_variable_without_secret(tmp_path, monkeypatch):
    for k in list(os.environ):
        if k.startswith('SG_'):
            monkeypatch.delenv(k)
    p = tmp_path / '.env'
    _write_env(p, SG_JWT_SECRET=SECRET)
    monkeypatch.setenv('SG_ENV_FILE', str(p))
    with pytest.raises(SystemExit) as e:
        config.load_settings()
    msg = str(e.value)
    assert 'SG_DATABASE_URL' in msg and 'SG_STORAGE_DIR' in msg and SECRET not in msg


@pytest.mark.skipif(os.name != 'posix', reason='file modes only enforced on POSIX')
def test_env_file_must_be_600(env_file, monkeypatch):
    env_file.chmod(0o644)
    monkeypatch.setenv('SG_ENV_FILE', str(env_file))
    with pytest.raises(SystemExit):
        config.load_settings()


def test_alembic_cli_api_worker_read_same_env_file(env_file):
    env = _clean_env(env_file)
    run = lambda *args: subprocess.run([sys.executable, *args], cwd=ROOT, env=env, capture_output=True,  # noqa
                                       text=True, timeout=120)
    alembic = run('-m', 'alembic', 'current')
    assert alembic.returncode == 0, alembic.stderr[-500:]
    assert '0001' in alembic.stdout + alembic.stderr
    check = run('-m', 'safeguard.cli', 'check')
    assert 'PASS database schema' in check.stdout, check.stdout + check.stderr[-300:]
    api = run('-c', 'from safeguard.main import app; from safeguard.config import get_settings; '
                    'print("api", get_settings().database_url == %r)' % URL)
    assert api.returncode == 0 and 'api True' in api.stdout, api.stderr[-300:]
    wk = run('-c', 'from safeguard.worker import run_once; from safeguard import gowa; '
                   'run_once(gowa.MockGowa()); print("worker ok")')
    assert wk.returncode == 0 and 'worker ok' in wk.stdout, wk.stderr[-300:]
    for p in (alembic, check, api, wk):
        assert SECRET not in p.stdout + p.stderr


# ---------------------------------------------------------------- 2. GOWA HTTP adapter
GOWA_CFG = SimpleNamespace(gowa_base_url='http://gowa.test/', gowa_username='u', gowa_password='p',
                           gowa_device_id='dev-1')


def real(handler):
    seen = []

    def wrapped(request):
        seen.append(request)
        return handler(request)
    return gowa.RealGowa(GOWA_CFG, transport=httpx.MockTransport(wrapped)), seen


def send(adapter):
    return adapter.send_image('6281234567890@s.whatsapp.net', 'SafeGuard | Insiden x', b'\xff\xd8jpeg\xff\xd9')


def test_gowa_request_shape():
    a, seen = real(lambda r: httpx.Response(200, json={'code': 'SUCCESS', 'results': {'message_id': 'ABC'}}))
    res = send(a)
    assert (res.outcome, res.message_id) == (gowa.ACCEPTED, 'ABC')
    req = seen[0]
    body = req.content
    assert req.url.path == '/send/image' and req.method == 'POST'
    assert req.headers['content-type'].startswith('multipart/form-data')
    assert req.headers['authorization'].startswith('Basic ') and req.headers['x-device-id'] == 'dev-1'
    assert b'name="phone"' in body and b'6281234567890@s.whatsapp.net' in body
    assert b'name="caption"' in body and b'name="image"' in body and b'\xff\xd8jpeg\xff\xd9' in body


@pytest.mark.parametrize('status,body,expected,code', [
    (200, {'code': 'ERROR'}, gowa.UNKNOWN, 'SEND_OUTCOME_UNKNOWN'),
    (200, None, gowa.UNKNOWN, 'SEND_OUTCOME_UNKNOWN'),          # not JSON
    (408, {'message': 'timeout'}, gowa.UNKNOWN, 'SEND_OUTCOME_UNKNOWN'),
    (503, {'message': 'busy'}, gowa.UNKNOWN, 'SEND_OUTCOME_UNKNOWN'),
    (500, {'message': 'x'}, gowa.UNKNOWN, 'SEND_OUTCOME_UNKNOWN'),
    (502, None, gowa.UNKNOWN, 'SEND_OUTCOME_UNKNOWN'),
    (302, None, gowa.UNKNOWN, 'SEND_OUTCOME_UNKNOWN'),
    (400, {'message': 'bad phone'}, gowa.FAILED, 'PROVIDER_REJECTED'),
    (401, {'message': 'auth'}, gowa.FAILED, 'PROVIDER_REJECTED'),
])
def test_gowa_status_classification(status, body, expected, code):
    def handler(r):
        headers = {'Location': 'http://evil.test/x'} if status == 302 else {}
        if body is None:
            return httpx.Response(status, content=b'<html>gateway</html>', headers=headers)
        return httpx.Response(status, json=body, headers=headers)
    a, seen = real(handler)
    res = send(a)
    assert (res.outcome, res.code) == (expected, code)
    assert len(seen) == 1  # no redirect follow, no internal resend


def test_gowa_429_retry_after():
    a, _ = real(lambda r: httpx.Response(429, headers={'Retry-After': '7'}))
    res = send(a)
    assert (res.outcome, res.code, res.retry_after) == (gowa.RETRY, 'PROVIDER_RATE_LIMITED', 7.0)


@pytest.mark.parametrize('exc,expected', [
    (httpx.ConnectError('refused'), gowa.RETRY),
    (httpx.ConnectTimeout('connect timeout'), gowa.RETRY),
    (httpx.ReadTimeout('read timeout'), gowa.UNKNOWN),
    (httpx.WriteTimeout('write timeout'), gowa.UNKNOWN),
    (httpx.RemoteProtocolError('peer closed'), gowa.UNKNOWN),
    (httpx.ReadError('reset'), gowa.UNKNOWN),
])
def test_gowa_transport_errors(exc, expected):
    def handler(r):
        raise exc
    a, _ = real(handler)
    assert send(a).outcome == expected


def _recipient(w):
    r = w.post(f'/api/v1/admin/areas/{w.area_a}/recipients', {'kind': 'phone', 'label': 'PIC', 'target': '081234567890'})
    assert r.status_code == 201
    return r.json()


def _jobs(w, iid):
    return w.c.get(f'/api/v1/incidents/{iid}/notifications', headers=w.h()).json()['data']


def test_worker_with_http_503_marks_unknown_and_never_resends(w):
    _recipient(w)
    a, seen = real(lambda r: httpx.Response(503, json={'message': 'busy'}))
    uid = str(uuid.uuid4())
    iid = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid)).json()['incident_id']
    w.evidence(uid)
    worker.run_once(a)
    for dt in (10, 60, 400):
        worker.run_once(a, t=now() + timedelta(seconds=dt))
    j = _jobs(w, iid)[0]
    assert j['status'] == 'unknown' and j['attempts'] == 1 and j['last_error_code'] == 'SEND_OUTCOME_UNKNOWN'
    assert len(seen) == 1


def test_worker_with_connect_error_retries_then_accepts(w):
    _recipient(w)
    calls = {'n': 0}

    def handler(r):
        calls['n'] += 1
        if calls['n'] == 1:
            raise httpx.ConnectError('refused')
        return httpx.Response(200, json={'code': 'SUCCESS', 'results': {'message_id': 'M1'}})
    a, _ = real(handler)
    uid = str(uuid.uuid4())
    iid = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid)).json()['incident_id']
    w.evidence(uid)
    worker.run_once(a)
    assert _jobs(w, iid)[0]['status'] == 'retrying'
    worker.run_once(a, t=now() + timedelta(seconds=10))
    j = _jobs(w, iid)[0]
    assert (j['status'], j['attempts'], j['provider_message_id']) == ('accepted', 2, 'M1')


# ---------------------------------------------------------------- 3. disabled camera
def _disable(w, cam):
    r = w.c.patch(f"/api/v1/admin/cameras/{cam['id']}", json={'enabled': False}, headers=w.h(**idem()))
    assert r.status_code == 200 and r.json()['enabled'] is False


def test_disabled_camera_keeps_history_but_no_new_alerts(w):
    _recipient(w)
    _disable(w, w.cam_a)
    old = ts(now() - timedelta(days=1))  # offline backlog
    uid = str(uuid.uuid4())
    s = w.snapshot(uid, confirmed_at=old, occurred_at=old)
    ack = w.edge('POST', '/edge/v1/incidents', json=s)
    assert ack.status_code == 200 and ack.json()['applied'] is True
    iid = ack.json()['incident_id']
    assert w.evidence(uid).status_code == 200
    upd = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid, rev=2, status='ended', confirmed_at=old))
    assert upd.status_code == 200 and upd.json()['applied'] is True
    inc = w.c.get(f'/api/v1/incidents/{iid}', headers=w.h(w.pic_a)).json()
    assert inc['detection_status'] == 'ended' and inc['evidence_status'] == 'available'
    assert _jobs(w, iid) == []
    live = str(uuid.uuid4())
    iid2 = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(live)).json()['incident_id']
    assert _jobs(w, iid2) == []  # active incident from disabled camera: recorded, no WhatsApp


def test_camera_disabled_after_enqueue_skips_send(w):
    _recipient(w)
    mock = gowa.MockGowa()
    uid = str(uuid.uuid4())
    iid = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid)).json()['incident_id']
    w.evidence(uid)
    _disable(w, w.cam_a)
    worker.run_once(mock)
    j = _jobs(w, iid)[0]
    assert (j['status'], j['last_error_code']) == ('skipped', 'CAMERA_DISABLED') and mock.calls == []
    # unknown camera is still rejected
    assert w.edge('POST', '/edge/v1/incidents', json=w.snapshot(cam='cam-zz')).json()['error']['code'] == \
        'UNKNOWN_CAMERA'


# ---------------------------------------------------------------- 4. late evidence
def test_late_evidence_wakes_same_job_once(w):
    _recipient(w)
    mock = gowa.MockGowa()
    uid = str(uuid.uuid4())
    iid = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid)).json()['incident_id']
    with session_factory()() as db:  # evidence window already passed, age window still open
        inc = db.get(m.Incident, uuid.UUID(iid))
        inc.received_at = now() - timedelta(seconds=120)
        db.commit()
    worker.run_once(mock)
    before = _jobs(w, iid)[0]
    assert (before['status'], before['last_error_code']) == ('failed', 'EVIDENCE_UNAVAILABLE')
    w.evidence(uid)
    woke = _jobs(w, iid)
    assert len(woke) == 1 and woke[0]['id'] == before['id'] and woke[0]['status'] == 'queued'
    worker.run_once(mock)
    after = _jobs(w, iid)
    assert len(after) == 1 and after[0]['status'] == 'accepted' and len(mock.calls) == 1
    w.evidence(uid)  # second evidence: nothing re-queued
    worker.run_once(mock)
    assert len(mock.calls) == 1


def test_late_evidence_does_not_wake_other_states(w):
    targets = ['081111111111', '082222222222', '083333333333', '084444444444']
    for i, t in enumerate(targets):
        assert w.post(f'/api/v1/admin/areas/{w.area_a}/recipients',
                      {'kind': 'phone', 'label': f'R{i}', 'target': t}).status_code == 201
    uid = str(uuid.uuid4())
    iid = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid)).json()['incident_id']
    states = [('accepted', None), ('unknown', 'SEND_OUTCOME_UNKNOWN'), ('failed', 'PROVIDER_REJECTED'),
              ('failed', 'EVIDENCE_UNAVAILABLE')]
    with session_factory()() as db:
        jobs = db.query(m.NotificationJob).filter_by(incident_id=uuid.UUID(iid)).order_by(m.NotificationJob.target).all()
        for job, (st, code) in zip(jobs, states):
            job.status, job.last_error_code = st, code
        db.commit()
    w.evidence(uid)
    got = sorted((j['target_masked'], j['status'], j['last_error_code']) for j in _jobs(w, iid))
    assert got == [('phone:...1111', 'accepted', None), ('phone:...2222', 'unknown', 'SEND_OUTCOME_UNKNOWN'),
                   ('phone:...3333', 'failed', 'PROVIDER_REJECTED'), ('phone:...4444', 'queued', None)]


@pytest.mark.parametrize('case', ['ended', 'too_old'])
def test_late_evidence_not_woken_when_ended_or_expired(w, case):
    _recipient(w)
    uid = str(uuid.uuid4())
    s = w.snapshot(uid)
    iid = w.edge('POST', '/edge/v1/incidents', json=s).json()['incident_id']
    with session_factory()() as db:
        job = db.query(m.NotificationJob).filter_by(incident_id=uuid.UUID(iid)).one()
        job.status, job.last_error_code = 'failed', 'EVIDENCE_UNAVAILABLE'
        if case == 'too_old':
            inc = db.get(m.Incident, uuid.UUID(iid))
            inc.started_at = now() - timedelta(seconds=301)
        db.commit()
    if case == 'ended':
        w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid, rev=2, status='ended',
                                                            confirmed_at=s['confirmed_at']))
    assert w.evidence(uid).status_code == 200
    j = _jobs(w, iid)[0]
    assert (j['status'], j['last_error_code']) == ('failed', 'EVIDENCE_UNAVAILABLE')


# ---------------------------------------------------------------- 5. general rate limit
def test_user_rate_limit(w, monkeypatch):
    monkeypatch.setattr(get_settings(), 'rate_user_per_min', 3)
    ratelimit.reset()
    for _ in range(3):
        assert w.c.get('/api/v1/me', headers=w.h(w.pic_a)).status_code == 200
    r = w.c.get('/api/v1/me', headers=w.h(w.pic_a))
    assert r.status_code == 429 and r.json()['error']['code'] == 'RATE_LIMITED' and int(r.headers['Retry-After']) >= 1
    assert w.c.get('/api/v1/me', headers=w.h(w.pic_b)).status_code == 200      # per user
    assert w.c.get('/health/live').status_code == 200                           # health exempt
    with session_factory()() as db:
        before = db.query(m.MutationIdempotency).count()
    r = w.c.post(f'/api/v1/incidents/{uuid.uuid4()}/notes', json={'text': 'x'}, headers=w.h(w.pic_a, **idem()))
    assert r.status_code == 429
    with session_factory()() as db:
        assert db.query(m.MutationIdempotency).count() == before


def test_gateway_rate_limit(w, monkeypatch):
    monkeypatch.setattr(get_settings(), 'rate_gateway_per_min', 2)
    ratelimit.reset()
    assert w.heartbeat(1, ['cam-1']).status_code == 200
    assert w.heartbeat(2, ['cam-1']).status_code == 200
    r = w.heartbeat(3, ['cam-1'])
    assert r.status_code == 429 and 'Retry-After' in r.headers
    with session_factory()() as db:
        assert db.query(m.GatewayInbox).filter_by(kind='heartbeat').count() == 2


def test_rate_limit_window_slides():
    clock = {'t': 1000.0}
    key = ('user', uuid.uuid4())
    for _ in range(2):
        ratelimit.hit(key, 2, clock=lambda: clock['t'])
    with pytest.raises(Exception) as e:
        ratelimit.hit(key, 2, clock=lambda: clock['t'] + 30)
    assert e.value.retry_after == pytest.approx(30)
    ratelimit.hit(key, 2, clock=lambda: clock['t'] + 60)  # window passed: allowed again

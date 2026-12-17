import threading
import uuid
from datetime import timedelta

from conftest import idem, jpeg, schema_check, sha

from safeguard import gowa, worker
from safeguard import models as m
from safeguard.db import session_factory
from safeguard.util import now, ts


# ---------------------------------------------------------------- A: auth, RBAC, registry
def test_health(client):
    r = client.get('/health/live')
    assert r.status_code == 200 and r.json() == {'status': 'ok', 'api_version': 'v1'}
    schema_check('Health', r.json())


def test_login_refresh_logout_and_reuse(w):
    c = w.c
    r = c.post('/api/v1/auth/login', json={'username': 'pic_a', 'password': 'password-pic_a-1'})
    s = r.json()
    schema_check('Session', s)
    assert s['expires_in'] == 900 and s['user']['area_ids'] == [w.area_a]
    r2 = c.post('/api/v1/auth/refresh', json={'refresh_token': s['refresh_token']})
    assert r2.status_code == 200
    # reuse of rotated token revokes the family
    assert c.post('/api/v1/auth/refresh', json={'refresh_token': s['refresh_token']}).status_code == 401
    assert c.get('/api/v1/me', headers=w.h(r2.json()['access_token'])).status_code == 401
    tok = w.login('pic_a', 'password-pic_a-1')
    assert c.post('/api/v1/auth/logout', headers=w.h(tok)).status_code == 204
    assert c.get('/api/v1/me', headers=w.h(tok)).status_code == 401


def test_login_errors_and_rate_limit(w):
    bad = w.c.post('/api/v1/auth/login', json={'username': 'pic_a', 'password': 'wrong'})
    nouser = w.c.post('/api/v1/auth/login', json={'username': 'nobody', 'password': 'wrong'})
    assert bad.status_code == nouser.status_code == 401
    assert bad.json()['error']['message'] == nouser.json()['error']['message']
    schema_check('Error', bad.json())
    for _ in range(9):
        w.c.post('/api/v1/auth/login', json={'username': 'pic_a', 'password': 'wrong'})
    r = w.c.post('/api/v1/auth/login', json={'username': 'pic_a', 'password': 'password-pic_a-1'})
    assert r.status_code == 429 and int(r.headers['Retry-After']) >= 1


def test_error_formats(w):
    r = w.c.post('/api/v1/auth/login', content=b'{bad json', headers={'Content-Type': 'application/json'})
    assert r.status_code == 400 and r.json()['error']['code'] == 'BAD_REQUEST'
    r = w.c.post('/api/v1/admin/areas', json={'name': 'x'}, headers=w.h())  # missing Idempotency-Key
    assert r.status_code == 422 and r.json()['error']['code'] == 'VALIDATION_ERROR'
    schema_check('Error', r.json())
    assert w.c.get('/api/v1/nope', headers=w.h()).json()['error']['code'] == 'NOT_FOUND'


def test_token_separation(w):
    assert w.c.get('/api/v1/me', headers={'Authorization': f'Bearer {w.gw_token}'}).status_code == 401
    r = w.c.post('/edge/v1/incidents', json=w.snapshot(), headers=w.h(w.admin))
    assert r.status_code == 401


def test_rbac_area_scope(w):
    uid = str(uuid.uuid4())
    w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid, cam='cam-2'))  # area B
    inc_b = w.c.get('/api/v1/incidents', headers=w.h()).json()['data'][0]
    # PIC A cannot see area B incident / camera / evidence; 404 not 403
    assert w.c.get(f"/api/v1/incidents/{inc_b['id']}", headers=w.h(w.pic_a)).status_code == 404
    assert w.c.get(f"/api/v1/cameras/{w.cam_b['id']}", headers=w.h(w.pic_a)).status_code == 404
    assert w.c.get('/api/v1/incidents', headers=w.h(w.pic_a)).json()['data'] == []
    assert w.c.get('/api/v1/incidents', headers=w.h(w.pic_b)).json()['data'][0]['id'] == inc_b['id']
    assert w.c.get(f'/api/v1/dashboard?area_id={w.area_b}', headers=w.h(w.pic_a)).status_code == 404
    # viewer cannot mutate, pic cannot admin
    r = w.c.post(f"/api/v1/incidents/{inc_b['id']}/notes", json={'text': 'x'}, headers=w.h(w.viewer_a, **idem()))
    assert r.status_code == 403
    assert w.post('/api/v1/admin/areas', {'name': 'X'}, w.pic_a).status_code == 403
    # revoking assignment applies immediately with the same token
    asg = [a for a in w.c.get('/api/v1/admin/assignments', headers=w.h()).json()['data']
           if a['user_id'] == w.pic_b_id][0]
    assert w.c.delete(f"/api/v1/admin/assignments/{asg['id']}", headers=w.h(**idem())).status_code == 204
    assert w.c.get(f"/api/v1/incidents/{inc_b['id']}", headers=w.h(w.pic_b)).status_code == 404


def test_admin_registry_and_idempotency(w):
    key = idem()
    r1 = w.c.post('/api/v1/admin/areas', json={'name': 'Area Baru'}, headers=w.h(**key))
    r2 = w.c.post('/api/v1/admin/areas', json={'name': 'Area Baru'}, headers=w.h(**key))
    assert r1.status_code == r2.status_code == 201 and r1.json() == r2.json()
    r3 = w.c.post('/api/v1/admin/areas', json={'name': 'Lain'}, headers=w.h(**key))
    assert r3.status_code == 409 and r3.json()['error']['code'] == 'IDEMPOTENCY_CONFLICT'
    schema_check('Area', r1.json())
    # duplicate username / camera
    assert w.post('/api/v1/admin/users', {'username': 'pic_a', 'display_name': 'x', 'role': 'pic',
                                          'password': 'password-12345'}).status_code == 409
    assert w.post('/api/v1/admin/cameras', {'gateway_id': w.gw_id, 'source_camera_id': 'cam-1', 'name': 'x',
                                            'area_id': w.area_a}).status_code == 409
    schema_check('Camera', w.cam_a)
    assert w.cam_a['connectivity'] == 'unknown' and w.cam_a['is_stale'] is False
    # last admin protection
    me = w.c.get('/api/v1/me', headers=w.h()).json()
    r = w.c.patch(f"/api/v1/admin/users/{me['id']}", json={'active': False}, headers=w.h(**idem()))
    assert r.status_code == 409
    users = w.c.get('/api/v1/admin/users?limit=2', headers=w.h()).json()
    schema_check('UserPage', users)
    assert users['page']['has_more'] is True
    nxt = w.c.get(f"/api/v1/admin/users?limit=2&cursor={users['page']['next_cursor']}", headers=w.h()).json()
    assert {u['id'] for u in nxt['data']}.isdisjoint({u['id'] for u in users['data']})
    assert w.c.get(f"/api/v1/admin/gateways?cursor={users['page']['next_cursor']}",
                   headers=w.h()).status_code == 422
    with session_factory()() as db:
        assert db.query(m.AdminAudit).count() >= 8


def test_gateway_credential_replay_and_rotation(w):
    key = idem()
    r1 = w.c.post('/api/v1/admin/gateways', json={'name': 'STB 2'}, headers=w.h(**key))
    r2 = w.c.post('/api/v1/admin/gateways', json={'name': 'STB 2'}, headers=w.h(**key))
    assert r1.json() == r2.json()
    schema_check('GatewayCredential', r1.json())
    gw = r1.json()['gateway']['id']
    with session_factory()() as db:
        row = db.query(m.MutationIdempotency).filter_by(key=uuid.UUID(key['Idempotency-Key'])).one()
        assert r1.json()['device_token'] not in row.response
        row.created_at = now() - timedelta(minutes=11)
        db.commit()
    r3 = w.c.post('/api/v1/admin/gateways', json={'name': 'STB 2'}, headers=w.h(**key))
    assert r3.status_code == 409 and r3.json()['error']['code'] == 'CREDENTIAL_REPLAY_EXPIRED'
    old = w.gw_token
    rot = w.c.post(f'/api/v1/admin/gateways/{w.gw_id}/rotate-token', headers=w.h(**idem())).json()
    assert w.c.post('/edge/v1/heartbeat', json={}, headers={'Authorization': f'Bearer {old}'}).status_code == 401
    w.gw_token = rot['device_token']
    assert w.heartbeat(1, ['cam-1']).status_code == 200
    assert gw


# ---------------------------------------------------------------- B: ingest + evidence
def test_ingest_dedup_revisions(w):
    uid = str(uuid.uuid4())
    s1 = w.snapshot(uid)
    a1 = w.edge('POST', '/edge/v1/incidents', json=s1).json()
    schema_check('IngestAck', a1)
    assert a1['applied'] and not a1['duplicate']
    a2 = w.edge('POST', '/edge/v1/incidents', json=s1).json()
    assert a2['duplicate'] and a2['incident_id'] == a1['incident_id']
    r = w.edge('POST', '/edge/v1/incidents', json={**s1, 'max_violators': 3})
    assert r.status_code == 409 and r.json()['error']['code'] == 'IDEMPOTENCY_CONFLICT'
    same_rev = {**s1, 'event_id': str(uuid.uuid4()), 'max_violators': 2}
    assert w.edge('POST', '/edge/v1/incidents', json=same_rev).json()['error']['code'] == 'REVISION_CONFLICT'
    s3 = w.snapshot(uid, rev=3, status='ended', confirmed_at=s1['confirmed_at'], kinds=['vest', 'helmet'])
    a3 = w.edge('POST', '/edge/v1/incidents', json=s3).json()
    assert a3['applied'] and a3['current_source_revision'] == 3
    old = w.snapshot(uid, rev=2, confirmed_at=s1['confirmed_at'])
    a4 = w.edge('POST', '/edge/v1/incidents', json=old).json()
    assert a4['applied'] is False and a4['current_source_revision'] == 3
    reopen = w.snapshot(uid, rev=4, confirmed_at=s1['confirmed_at'])
    assert w.edge('POST', '/edge/v1/incidents', json=reopen).json()['error']['code'] == 'REVISION_CONFLICT'
    inc = w.c.get(f"/api/v1/incidents/{a1['incident_id']}", headers=w.h()).json()
    schema_check('Incident', inc)
    assert inc['detection_status'] == 'ended' and inc['violation_type'] == 'both' and inc['version'] == 2
    assert inc['area_name'] == 'Laboratorium A' and inc['primary_evidence'] is None
    assert inc['evidence_status'] == 'awaiting'


def test_ingest_validation(w):
    assert w.edge('POST', '/edge/v1/incidents', json=w.snapshot(cam='cam-9')).json()['error']['code'] == \
        'UNKNOWN_CAMERA'
    bad = w.snapshot(status='active', end_reason='unknown')
    assert w.edge('POST', '/edge/v1/incidents', json=bad).status_code == 422
    future = w.snapshot(confirmed_at=ts(now() + timedelta(minutes=10)), occurred_at=ts(now() + timedelta(minutes=10)))
    assert w.edge('POST', '/edge/v1/incidents', json=future).status_code == 422
    extra = {**w.snapshot(), 'handling_status': 'done'}
    assert w.edge('POST', '/edge/v1/incidents', json=extra).status_code == 422
    naive = w.snapshot(confirmed_at='2026-12-10T10:00:00')
    assert w.edge('POST', '/edge/v1/incidents', json=naive).status_code == 422


def test_concurrent_ingest_single_incident(w):
    uid = str(uuid.uuid4())
    base = w.snapshot(uid)
    bodies = [base] * 5 + [{**w.snapshot(uid, rev=r, confirmed_at=base['confirmed_at'])} for r in (2, 3, 4)]
    results = []

    def send(b):
        results.append(w.edge('POST', '/edge/v1/incidents', json=b).status_code)
    ts_ = [threading.Thread(target=send, args=(b,)) for b in bodies]
    [t.start() for t in ts_]
    [t.join() for t in ts_]
    assert all(s == 200 for s in results), results
    with session_factory()() as db:
        assert db.query(m.Incident).count() == 1
        assert db.query(m.Incident).one().source_revision == 4
        assert db.query(m.GatewayInbox).filter_by(kind='incident').count() == 4


def test_evidence_upload_and_access(w):
    uid = str(uuid.uuid4())
    data = jpeg()
    early = w.evidence(uid, data)
    assert early.status_code == 409 and early.json()['error']['code'] == 'INCIDENT_NOT_INGESTED'
    ack = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid)).json()
    eid = str(uuid.uuid4())
    r1 = w.evidence(uid, data, eid)
    assert r1.status_code == 200, r1.text
    schema_check('Evidence', r1.json())
    r2 = w.evidence(uid, data, eid)
    assert r2.status_code == 200 and r2.json()['received_at'] == r1.json()['received_at']
    r3 = w.evidence(uid, jpeg(color=(0, 0, 255)), eid)
    assert r3.status_code == 409 and r3.json()['error']['code'] == 'IDEMPOTENCY_CONFLICT'
    inc = w.c.get(f"/api/v1/incidents/{ack['incident_id']}", headers=w.h(w.pic_a)).json()
    assert inc['evidence_status'] == 'available' and inc['primary_evidence']['id'] == eid
    content = w.c.get(inc['primary_evidence']['content_path'], headers=w.h(w.viewer_a))
    assert content.status_code == 200 and sha(content.content) == sha(data)
    assert content.headers['content-type'] == 'image/jpeg' and 'no-store' in content.headers['cache-control']
    assert w.c.get(inc['primary_evidence']['content_path'], headers=w.h(w.pic_b)).status_code == 404
    assert w.c.get(inc['primary_evidence']['content_path']).status_code == 401
    # bad uploads
    not_jpeg = w.edge('POST', f'/edge/v1/incidents/{uid}/evidence',
                      data={'evidence_id': str(uuid.uuid4()), 'captured_at': ts(now()), 'sha256': sha(b'x' * 10),
                            'match_quality': 'exact_frame'}, files={'file': ('e.jpg', b'x' * 10, 'image/jpeg')})
    assert not_jpeg.status_code == 422
    png = w.edge('POST', f'/edge/v1/incidents/{uid}/evidence',
                 data={'evidence_id': str(uuid.uuid4()), 'captured_at': ts(now()), 'sha256': sha(data),
                       'match_quality': 'exact_frame'}, files={'file': ('e.png', data, 'image/png')})
    assert png.status_code == 415
    wrong_hash = w.edge('POST', f'/edge/v1/incidents/{uid}/evidence',
                        data={'evidence_id': str(uuid.uuid4()), 'captured_at': ts(now()), 'sha256': 'a' * 64,
                              'match_quality': 'exact_frame'}, files={'file': ('e.jpg', data, 'image/jpeg')})
    assert wrong_hash.status_code == 422


def test_concurrent_evidence_same_id(w):
    uid = str(uuid.uuid4())
    w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid))
    data, eid, codes = jpeg(), str(uuid.uuid4()), []
    ts_ = [threading.Thread(target=lambda: codes.append(w.evidence(uid, data, eid).status_code)) for _ in range(5)]
    [t.start() for t in ts_]
    [t.join() for t in ts_]
    assert codes == [200] * 5
    with session_factory()() as db:
        assert db.query(m.Evidence).count() == 1


# ---------------------------------------------------------------- C: handling, notes, timeline
def test_handling_flow_independent_of_detection(w):
    uid = str(uuid.uuid4())
    iid = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid)).json()['incident_id']

    def change(token, status, version, **extra):
        return w.c.patch(f'/api/v1/incidents/{iid}/handling', json={'status': status, 'expected_version': version,
                                                                    **extra}, headers=w.h(token, **idem()))
    assert change(w.pic_a, 'done', 1).json()['error']['code'] == 'INVALID_TRANSITION'
    assert change(w.viewer_a, 'accepted', 1).status_code == 403
    assert change(w.pic_b, 'accepted', 1).status_code == 404
    r = change(w.pic_a, 'accepted', 1)
    assert r.status_code == 200 and r.json()['assignee_id'] == w.pic_a_id and r.json()['version'] == 2
    assert change(w.pic_a, 'in_progress', 1).json()['error']['code'] == 'VERSION_CONFLICT'
    assert change(w.pic_a, 'in_progress', 2).status_code == 200
    done = change(w.pic_a, 'done', 3).json()
    assert done['handling_status'] == 'done' and done['detection_status'] == 'active'
    dash = w.c.get('/api/v1/dashboard', headers=w.h(w.pic_a)).json()
    schema_check('Dashboard', dash)
    assert dash['incidents_active'] == 1 and dash['incidents_today'] == 1
    assert change(w.pic_a, 'accepted', 4, note='buka').status_code == 403
    assert change(w.admin, 'accepted', 4).status_code == 422  # note required
    assert change(w.admin, 'accepted', 4, note='Masih terdeteksi').status_code == 200
    # notes don't bump version, false positive does, evidence untouched
    n = w.c.post(f'/api/v1/incidents/{iid}/notes', json={'text': 'APD dibagikan'}, headers=w.h(w.pic_a, **idem()))
    assert n.status_code == 201
    schema_check('Note', n.json())
    assert w.c.post(f'/api/v1/incidents/{iid}/notes', json={'text': '   '},
                    headers=w.h(w.pic_a, **idem())).status_code == 422
    fp = w.c.post(f'/api/v1/incidents/{iid}/false-positive-reports', json={'reason': 'Bayangan dikira orang'},
                  headers=w.h(w.pic_a, **idem()))
    assert fp.status_code == 201
    schema_check('FalsePositiveReport', fp.json())
    inc = w.c.get(f'/api/v1/incidents/{iid}', headers=w.h()).json()
    assert inc['version'] == 6 and inc['false_positive_report_count'] == 1 and inc['detection_status'] == 'active'
    tl = w.c.get(f'/api/v1/incidents/{iid}/timeline?limit=100', headers=w.h(w.viewer_a)).json()
    schema_check('TimelineEntryPage', tl)
    assert [e['action'] for e in tl['data']] == ['incident.confirmed'] + ['handling.changed'] * 4 + [
        'note.added', 'false_positive.reported']


# ---------------------------------------------------------------- D: WhatsApp worker
def _setup_recipient(w, area=None):
    r = w.post(f'/api/v1/admin/areas/{area or w.area_a}/recipients',
               {'kind': 'phone', 'label': 'PIC Lab', 'target': '0812-3456-7890'})
    assert r.status_code == 201, r.text
    schema_check('Recipient', r.json())
    assert r.json()['target'] == '+6281234567890'
    return r.json()


def test_whatsapp_initial_waits_for_evidence_then_sends_once(w):
    _setup_recipient(w)
    mock = gowa.MockGowa()
    gowa.set_adapter(mock)
    uid = str(uuid.uuid4())
    s = w.snapshot(uid)
    iid = w.edge('POST', '/edge/v1/incidents', json=s).json()['incident_id']
    w.edge('POST', '/edge/v1/incidents', json={**w.snapshot(uid, rev=2, confirmed_at=s['confirmed_at'])})
    worker.run_once(mock)
    assert mock.calls == []  # waiting for evidence
    data = jpeg()
    w.evidence(uid, data)
    worker.run_once(mock, t=now() + timedelta(seconds=3))
    assert len(mock.calls) == 1
    call = mock.calls[0]
    assert call['target'] == '6281234567890@s.whatsapp.net' and call['sha256'] == sha(data)
    assert call['caption'].startswith('*SafeGuard · Peringatan APD*')
    assert '*Pelanggaran:* tanpa helm' in call['caption'] and call['caption'].endswith(f'Insiden {iid}')
    worker.run_once(mock, t=now() + timedelta(seconds=10))
    assert len(mock.calls) == 1
    log = w.c.get(f'/api/v1/incidents/{iid}/notifications', headers=w.h(w.pic_a)).json()
    schema_check('NotificationPage', log)
    j = log['data'][0]
    assert j['status'] == 'accepted' and j['target_masked'] == 'phone:...7890'
    assert j['provider_message_id'].startswith('mock-')


def test_whatsapp_no_evidence_fails_and_fresh_ended_initial_sends(w):
    _setup_recipient(w)
    mock = gowa.MockGowa()
    uid = str(uuid.uuid4())
    iid = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid)).json()['incident_id']
    worker.run_once(mock, t=now() + timedelta(seconds=61))
    st = w.c.get(f'/api/v1/incidents/{iid}/notifications', headers=w.h()).json()['data'][0]
    assert st['status'] == 'failed' and st['last_error_code'] == 'EVIDENCE_UNAVAILABLE'
    uid2 = str(uuid.uuid4())
    s = w.snapshot(uid2)
    iid2 = w.edge('POST', '/edge/v1/incidents', json=s).json()['incident_id']
    w.evidence(uid2)
    w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid2, rev=2, status='ended', confirmed_at=s['confirmed_at']))
    worker.run_once(mock)
    st2 = w.c.get(f'/api/v1/incidents/{iid2}/notifications', headers=w.h()).json()['data'][0]
    assert st2['status'] == 'accepted' and st2['last_error_code'] is None and len(mock.calls) == 1
    # first snapshot already ended: no initial job at all
    iid3 = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(status='ended')).json()['incident_id']
    assert w.c.get(f'/api/v1/incidents/{iid3}/notifications', headers=w.h()).json()['data'] == []


def test_waiting_photo_does_not_block_new_ready_alert(w):
    _setup_recipient(w)
    mock = gowa.MockGowa()
    waiting, ready = str(uuid.uuid4()), str(uuid.uuid4())
    w.edge('POST', '/edge/v1/incidents', json=w.snapshot(waiting))
    iid = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(ready)).json()['incident_id']
    w.evidence(ready)
    worker.run_once(mock, max_jobs=25)
    assert len(mock.calls) == 1
    assert f'Insiden {iid}' in mock.calls[0]['caption']
    job = w.c.get(f'/api/v1/incidents/{iid}/notifications', headers=w.h()).json()['data'][0]
    assert job['status'] == 'accepted'


def test_whatsapp_retry_unknown_and_crash_recovery(w):
    _setup_recipient(w)
    mock = gowa.MockGowa(script=[gowa.Result(gowa.RETRY, 'PROVIDER_UNAVAILABLE'),
                                 gowa.Result(gowa.UNKNOWN, 'SEND_OUTCOME_UNKNOWN')])
    uid = str(uuid.uuid4())
    iid = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid)).json()['incident_id']
    w.evidence(uid)
    worker.run_once(mock)
    j = w.c.get(f'/api/v1/incidents/{iid}/notifications', headers=w.h()).json()['data'][0]
    assert j['status'] == 'retrying' and j['attempts'] == 1 and j['next_attempt_at']
    worker.run_once(mock, t=now() + timedelta(seconds=10))
    j = w.c.get(f'/api/v1/incidents/{iid}/notifications', headers=w.h()).json()['data'][0]
    assert j['status'] == 'unknown' and j['attempts'] == 2
    worker.run_once(mock, t=now() + timedelta(seconds=200))
    assert len(mock.calls) == 2  # never blind-resent
    # crash mid-send: job left in sending with an open attempt -> unknown, no resend
    uid2 = str(uuid.uuid4())
    iid2 = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid2)).json()['incident_id']
    w.evidence(uid2)
    with session_factory()() as db:
        job = db.query(m.NotificationJob).filter_by(incident_id=uuid.UUID(iid2)).one()
        job.status, job.attempts, job.lease_until = 'sending', 1, now() - timedelta(seconds=1)
        db.add(m.NotificationAttempt(job_id=job.id, started_at=now()))
        db.commit()
    worker.run_once(mock)
    j2 = w.c.get(f'/api/v1/incidents/{iid2}/notifications', headers=w.h()).json()['data'][0]
    assert j2['status'] == 'unknown' and len(mock.calls) == 2


def _observe(w, ahead):
    with session_factory()() as db:
        c = db.get(m.Camera, uuid.UUID(w.cam_a['id']))
        c.status_observed_at = c.status_received_at = now() + timedelta(seconds=ahead)
        db.commit()


def test_reminders_controlled(w):
    _setup_recipient(w)
    put = w.c.put(f'/api/v1/admin/areas/{w.area_a}/notification-settings',
                  json={'enabled': True, 'reminders_enabled': True, 'reminder_interval_seconds': 60,
                        'max_reminders': 1, 'max_initial_age_seconds': 300, 'evidence_wait_seconds': 60},
                  headers=w.h(**idem()))
    assert put.status_code == 200
    schema_check('NotificationSettings', put.json())
    mock = gowa.MockGowa()
    uid = str(uuid.uuid4())
    iid = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid)).json()['incident_id']
    w.evidence(uid)
    w.heartbeat(1, ['cam-1'])
    worker.run_once(mock)
    assert len(mock.calls) == 1
    worker.run_once(mock, t=now() + timedelta(seconds=30))
    assert len(mock.calls) == 1  # interval not reached
    _observe(w, 65)
    worker.run_once(mock, t=now() + timedelta(seconds=65))
    assert len(mock.calls) == 2 and 'Pengingat 1' in mock.calls[1]['caption']
    _observe(w, 200)
    worker.run_once(mock, t=now() + timedelta(seconds=200))
    assert len(mock.calls) == 2  # max_reminders = 1
    jobs = w.c.get(f'/api/v1/incidents/{iid}/notifications', headers=w.h()).json()['data']
    assert sorted(j['reminder_index'] for j in jobs) == [0, 1]


# ---------------------------------------------------------------- E: heartbeat, preview, report
def test_heartbeat_and_stale(w):
    ack = w.heartbeat(5, ['cam-1'])
    assert ack.status_code == 200
    schema_check('HeartbeatAck', ack.json())
    cam = w.c.get(f"/api/v1/cameras/{w.cam_a['id']}", headers=w.h(w.pic_a)).json()
    assert cam['connectivity'] == 'online' and cam['monitoring'] == 'running' and not cam['is_stale']
    assert w.heartbeat(4, ['cam-1']).json()['applied'] is False
    assert w.heartbeat(6, ['cam-x']).json()['error']['code'] == 'UNKNOWN_CAMERA'
    with session_factory()() as db:
        c = db.get(m.Camera, uuid.UUID(w.cam_a['id']))
        c.status_observed_at = c.status_received_at = now() - timedelta(seconds=31)
        db.commit()
    cam = w.c.get(f"/api/v1/cameras/{w.cam_a['id']}", headers=w.h()).json()
    assert cam['connectivity'] == 'offline' and cam['is_stale'] is True
    lst = w.c.get('/api/v1/cameras?connectivity=offline', headers=w.h()).json()
    schema_check('CameraPage', lst)
    assert [c['id'] for c in lst['data']] == [w.cam_a['id']]
    dash = w.c.get('/api/v1/dashboard', headers=w.h()).json()
    assert dash['cameras_offline'] == 1 and dash['cameras_unknown'] == 1 and dash['monitoring_unavailable'] == 1


def test_preview_etag_and_scope(w):
    url = f"/api/v1/cameras/{w.cam_a['id']}/preview"
    assert w.c.get(url, headers=w.h(w.pic_a)).json()['error']['code'] == 'PREVIEW_UNAVAILABLE'
    img = jpeg()
    up = w.edge('PUT', '/edge/v1/cameras/cam-1/preview', data={'captured_at': ts(now())},
                files={'file': ('p.jpg', img, 'image/jpeg')})
    assert up.status_code == 204
    r = w.c.get(url, headers=w.h(w.pic_a))
    assert r.status_code == 200 and r.content == img and 'X-Captured-At' in r.headers
    r304 = w.c.get(url, headers=w.h(w.pic_a, **{'If-None-Match': r.headers['ETag']}))
    assert r304.status_code == 304
    assert w.c.get(url, headers=w.h(w.pic_b, **{'If-None-Match': r.headers['ETag']})).status_code == 404
    too_fast = w.edge('PUT', '/edge/v1/cameras/cam-1/preview', data={'captured_at': ts(now())},
                      files={'file': ('p.jpg', img, 'image/jpeg')})
    assert too_fast.status_code == 429
    from safeguard import preview
    f = preview.get(uuid.UUID(w.cam_a['id']))
    f.captured_at = f.received_at = now() - timedelta(seconds=6)
    stale = w.c.get(url, headers=w.h(w.pic_a, **{'If-None-Match': r.headers['ETag']}))
    assert stale.status_code == 503 and stale.json()['error']['code'] == 'PREVIEW_STALE'


def test_report_wib_boundaries(w):
    # 2026-12-08T17:00Z == 9 Dec 00:00 WIB
    for t, cam, kinds in (('2026-12-08T16:59:59Z', 'cam-1', ['helmet']), ('2026-12-08T17:00:00Z', 'cam-1', ['helmet']),
                          ('2026-12-09T05:00:00Z', 'cam-1', ['helmet', 'vest']),
                          ('2026-12-09T06:00:00Z', 'cam-2', ['vest'])):
        assert w.edge('POST', '/edge/v1/incidents', json=w.snapshot(cam=cam, confirmed_at=t, occurred_at=t,
                                                                    kinds=kinds)).status_code == 200
    q = '/api/v1/reports/incidents?from=2026-12-08T17:00:00Z&to=2026-12-09T17:00:00Z'
    rep = w.c.get(q, headers=w.h()).json()
    schema_check('Report', rep)
    assert rep['total_incidents'] == 3
    assert [(r['date'], r['violation_type'], r['incidents']) for r in rep['rows'] if r['area_id'] == w.area_a] == [
        ('2026-12-09', 'no_helmet', 1), ('2026-12-09', 'both', 1)]
    assert w.c.get(q, headers=w.h(w.pic_a)).json()['total_incidents'] == 2
    assert w.c.get(q + '&timezone=WIB', headers=w.h()).status_code == 422
    assert w.c.get('/api/v1/reports/incidents?from=2026-12-10T00:00:00&to=2026-12-11T00:00:00Z',
                   headers=w.h()).status_code == 422
    page1 = w.c.get('/api/v1/incidents?limit=2', headers=w.h()).json()
    page2 = w.c.get(f"/api/v1/incidents?limit=2&cursor={page1['page']['next_cursor']}", headers=w.h()).json()
    ids = [i['id'] for i in page1['data'] + page2['data']]
    assert len(ids) == len(set(ids)) == 4
    assert w.c.get(f"/api/v1/incidents?limit=2&detection_status=active&cursor={page1['page']['next_cursor']}",
                   headers=w.h()).status_code == 422


def test_every_contract_operation_is_routed():
    from conftest import SPEC
    from fastapi.routing import APIRoute
    from safeguard import routes_admin, routes_api, routes_auth, routes_edge
    from safeguard.main import app
    routes = list(app.routes) + [r for mod in (routes_admin, routes_api, routes_auth, routes_edge)
                                 for r in mod.router.routes]
    routed = {(r.path, meth) for r in routes if isinstance(r, APIRoute) for meth in r.methods}
    missing = [(p, meth.upper()) for p, item in SPEC['paths'].items() for meth in item
               if meth in ('get', 'post', 'put', 'patch', 'delete') and (p, meth.upper()) not in routed]
    assert missing == []
    assert sum(1 for item in SPEC['paths'].values() for k in item if k in ('get', 'post', 'put', 'patch', 'delete')) == 43

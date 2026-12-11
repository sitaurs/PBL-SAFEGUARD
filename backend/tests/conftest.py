"""Integration test fixtures: real PostgreSQL (pgserver), fresh database per run, alembic upgrade head."""
import base64
import hashlib
import io
import os
import sys
import tempfile
import uuid
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

import localpg  # noqa: E402

DB_NAME = 'sgtest_' + uuid.uuid4().hex[:8]
URL = localpg.database_url(DB_NAME)
from urllib.parse import urlsplit, parse_qs
u = urlsplit(URL)
local_socket = (u.hostname is None and parse_qs(u.query).get('host') == [str(Path(localpg.DATA).resolve())])
if not URL.startswith('postgresql://postgres:@127.0.0.1:') and not local_socket:
    raise SystemExit('test database must be loopback')
os.environ.update({
    'SG_ENV_FILE': str(ROOT / 'tests' / '.no-such-env'),  # never read a developer's backend/.env in tests
    'SG_DATABASE_URL': URL,
    'SG_JWT_SECRET': 'test-only-' + uuid.uuid4().hex,
    'SG_CREDENTIAL_KEY': base64.urlsafe_b64encode(os.urandom(32)).decode(),
    'SG_STORAGE_DIR': tempfile.mkdtemp(prefix='sg_evidence_'),
    'SG_GOWA_MODE': 'mock',
})

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402

command.upgrade(Config(str(ROOT / 'alembic.ini')), 'head')

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402
from sqlalchemy import text  # noqa: E402

from safeguard import gowa, preview, ratelimit  # noqa: E402
from safeguard import models as m  # noqa: E402
from safeguard.db import engine, session_factory  # noqa: E402
from safeguard.main import app  # noqa: E402
from safeguard.security import hash_password  # noqa: E402

SPEC = yaml.safe_load((ROOT.parent / 'docs/api/openapi.yaml').read_text(encoding='utf-8'))


def schema_check(name, obj):
    import jsonschema
    jsonschema.validate(obj, {'$ref': f'#/components/schemas/{name}', 'components': SPEC['components']},
                        format_checker=jsonschema.FormatChecker())


@pytest.fixture(autouse=True)
def clean_db():
    tables = ', '.join(t.name for t in m.Base.metadata.sorted_tables)
    with engine().begin() as c:
        c.execute(text(f'TRUNCATE {tables} CASCADE'))
    preview.clear()
    ratelimit.reset()
    gowa.set_adapter(gowa.MockGowa())
    yield


@pytest.fixture
def client():
    return TestClient(app)


def jpeg(w=64, h=48, color=(200, 30, 30)):
    b = io.BytesIO()
    Image.new('RGB', (w, h), color).save(b, 'JPEG')
    return b.getvalue()


def sha(b):
    return hashlib.sha256(b).hexdigest()


def idem():
    return {'Idempotency-Key': str(uuid.uuid4())}


class World:
    """Admin + two areas + PIC A + viewer A + PIC B + gateway + camera per area."""

    def __init__(self, c):
        self.c = c
        db = session_factory()()
        db.add(m.User(username='admin', display_name='Admin', role='admin', active=True,
                      password_hash=hash_password('admin-password-123')))
        db.commit()
        db.close()
        self.admin = self.login('admin', 'admin-password-123')
        self.area_a = self.post('/api/v1/admin/areas', {'name': 'Laboratorium A'}).json()['id']
        self.area_b = self.post('/api/v1/admin/areas', {'name': 'Gudang B'}).json()['id']
        self.pic_a_id = self.make_user('pic_a', 'pic', self.area_a)
        self.viewer_a_id = self.make_user('viewer_a', 'viewer', self.area_a)
        self.pic_b_id = self.make_user('pic_b', 'pic', self.area_b)
        self.pic_a = self.login('pic_a', 'password-pic_a-1')
        self.viewer_a = self.login('viewer_a', 'password-viewer_a-1')
        self.pic_b = self.login('pic_b', 'password-pic_b-1')
        r = self.post('/api/v1/admin/gateways', {'name': 'STB Lab'})
        assert r.status_code == 201, r.text
        self.gw_id, self.gw_token = r.json()['gateway']['id'], r.json()['device_token']
        self.cam_a = self.post('/api/v1/admin/cameras', {'gateway_id': self.gw_id, 'source_camera_id': 'cam-1',
                                                         'name': 'Kamera Pintu Lab', 'area_id': self.area_a}).json()
        self.cam_b = self.post('/api/v1/admin/cameras', {'gateway_id': self.gw_id, 'source_camera_id': 'cam-2',
                                                         'name': 'Kamera Gudang', 'area_id': self.area_b}).json()

    def login(self, u, p):
        r = self.c.post('/api/v1/auth/login', json={'username': u, 'password': p})
        assert r.status_code == 200, r.text
        return r.json()['access_token']

    def make_user(self, name, role, area):
        r = self.post('/api/v1/admin/users', {'username': name, 'display_name': name, 'role': role,
                                              'password': f'password-{name}-1'})
        assert r.status_code == 201, r.text
        uid = r.json()['id']
        assert self.post('/api/v1/admin/assignments', {'user_id': uid, 'area_id': area}).status_code == 201
        return uid

    def h(self, token=None, **extra):
        return {'Authorization': f'Bearer {token or self.admin}', **extra}

    def post(self, path, body, token=None):
        return self.c.post(path, json=body, headers=self.h(token, **idem()))

    def edge(self, method, path, **kw):
        return self.c.request(method, path, headers={'Authorization': f'Bearer {self.gw_token}'}, **kw)

    def snapshot(self, uid=None, rev=1, status='active', cam='cam-1', **over):
        from safeguard.util import now, ts
        t = ts(now())
        body = {'event_id': str(uuid.uuid4()), 'source_incident_uid': uid or str(uuid.uuid4()),
                'source_incident_id': 'cam-1-20261210100000-1', 'source_revision': rev, 'source_camera_id': cam,
                'confirmed_at': t, 'occurred_at': t, 'detection_status': status, 'monitoring_status': 'ok',
                'ended_at': t if status == 'ended' else None, 'end_reason': 'unknown' if status == 'ended' else None,
                'kinds': ['helmet'], 'max_violators': 1, 'evidence_expectation': 'pending'}
        body.update(over)
        return body

    def evidence(self, uid, data=None, evidence_id=None):
        from safeguard.util import now, ts
        data = data or jpeg()
        evidence_id = evidence_id or str(uuid.uuid4())
        captured = self.__dict__.setdefault('_captured', {}).setdefault(evidence_id, ts(now()))
        return self.edge('POST', f'/edge/v1/incidents/{uid}/evidence',
                         data={'evidence_id': evidence_id, 'captured_at': captured,
                               'sha256': sha(data), 'match_quality': 'nearest_frame', 'source_frame_seq': '42'},
                         files={'file': ('e.jpg', data, 'image/jpeg')})

    def heartbeat(self, rev, cams):
        from safeguard.util import now, ts
        return self.edge('POST', '/edge/v1/heartbeat', json={
            'request_id': str(uuid.uuid4()), 'status_revision': rev, 'sent_at': ts(now()),
            'cameras': [{'source_camera_id': c, 'connectivity': 'online', 'monitoring': 'running',
                         'observed_at': ts(now()), 'last_frame_at': ts(now()), 'fps': 10.0} for c in cams]})


@pytest.fixture
def w(client):
    return World(client)

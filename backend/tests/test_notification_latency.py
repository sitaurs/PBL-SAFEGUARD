"""Concurrency/latency regressions, exclusively using mocked WhatsApp transport."""
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
from sqlalchemy import select

from conftest import jpeg
from safeguard import gowa, worker, models as m
from safeguard.db import session_factory
from safeguard.storage import HttpsStorage
from safeguard.util import now


def recipients(w, count=2):
    for n in range(count):
        r = w.post(f'/api/v1/admin/areas/{w.area_a}/recipients',
                   {'kind': 'phone', 'label': f'PIC {n}', 'target': f'08123456789{n}'})
        assert r.status_code == 201


def incident(w):
    uid = str(uuid.uuid4())
    iid = w.edge('POST', '/edge/v1/incidents', json=w.snapshot(uid)).json()['incident_id']
    return uid, iid


def test_first_photo_wakes_unsent_job_without_two_second_poll_delay(w):
    recipients(w, 1)
    uid, iid = incident(w)
    mock = gowa.MockGowa()
    worker.run_once(mock)
    with session_factory()() as db:
        job = db.scalar(select(m.NotificationJob))
        assert job.next_attempt_at > now()
    assert w.evidence(uid).status_code == 200
    worker.run_once(mock)  # no artificial future clock
    assert len(mock.calls) == 1
    worker.run_once(mock)
    assert len(mock.calls) == 1


def test_two_recipients_enter_provider_together_and_are_not_resent(w):
    recipients(w)
    uid, iid = incident(w)
    assert w.evidence(uid).status_code == 200

    class Overlap(gowa.MockGowa):
        barrier = threading.Barrier(2)
        def send_image(self, *args):
            # Sequential dispatch fails this barrier instead of silently taking
            # twice as long. Each thread has its own SQLAlchemy session/lease.
            self.barrier.wait(timeout=5)
            return super().send_image(*args)

    mock = Overlap()
    assert worker.run_once(mock, concurrency=2, max_jobs=2) == 2
    assert len(mock.calls) == 2 and len({c['target'] for c in mock.calls}) == 2
    assert len({c['sha256'] for c in mock.calls}) == 1
    worker.run_once(mock, concurrency=4)
    assert len(mock.calls) == 2
    with session_factory()() as db:
        jobs = list(db.scalars(select(m.NotificationJob)))
        assert all(j.status == 'accepted' and j.attempts == 1 for j in jobs)


def test_parallel_unknown_outcome_stays_unknown(w):
    recipients(w)
    uid, iid = incident(w)
    w.evidence(uid)
    mock = gowa.MockGowa(script=[gowa.Result(gowa.UNKNOWN), gowa.Result(gowa.ACCEPTED)])
    worker.run_once(mock, concurrency=2, max_jobs=2)
    worker.run_once(mock, concurrency=2)
    assert len(mock.calls) == 2
    with session_factory()() as db:
        assert sorted(db.scalars(select(m.NotificationJob.status))) == ['accepted', 'unknown']


def test_parallel_photo_reads_download_one_private_object():
    count = 0
    def handle(request):
        nonlocal count
        count += 1
        time.sleep(.05)
        return httpx.Response(200, content=jpeg())
    store = HttpsStorage('https://storage.test', 'test-only')
    store.client.close()
    store.client = httpx.Client(transport=httpx.MockTransport(handle))
    key = f'evidence/{uuid.uuid4()}/{uuid.uuid4()}.jpg'
    with ThreadPoolExecutor(2) as pool:
        result = list(pool.map(store.get, [key, key]))
    assert result[0] == result[1] and count == 1
    store.client.close()

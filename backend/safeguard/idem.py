"""Idempotency-Key handling for user/admin mutations.

The key row is inserted in the same transaction as the mutation. A concurrent request with the same key blocks on
the primary key until the first commits, then replays its stored response. Failed mutations roll back the key row,
so only committed 2xx responses are stored.
"""
import json
from datetime import timedelta

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from . import models as m
from .errors import ApiError
from .security import decrypt, encrypt
from .util import body_hash, now

CREDENTIAL_REPLAY_S = 600


def _reply(status, payload):
    if status == 204 or payload is None:
        return Response(status_code=status)
    return JSONResponse(payload, status_code=status)


def run(db: Session, request: Request, actor_id, key, body, fn, credential=False):
    path = request.url.path.rstrip('/').lower()
    h = body_hash(body if body is not None else {})
    t = now()
    stmt = insert(m.MutationIdempotency).values(actor_id=actor_id, method=request.method, path=path, key=key,
                                                body_hash=h, status_code=0, created_at=t, encrypted=credential)
    inserted = db.execute(stmt.on_conflict_do_nothing().returning(m.MutationIdempotency.key)).first()
    if inserted is None:
        db.rollback()
        row = db.get(m.MutationIdempotency, (actor_id, request.method, path, key))
        if row is None or row.status_code == 0:
            raise ApiError(409, 'IDEMPOTENCY_CONFLICT')
        if row.body_hash != h:
            raise ApiError(409, 'IDEMPOTENCY_CONFLICT')
        if row.encrypted:
            if (t - row.created_at) >= timedelta(seconds=CREDENTIAL_REPLAY_S) or row.response is None:
                raise ApiError(409, 'CREDENTIAL_REPLAY_EXPIRED')
            plain = decrypt(row.response)
            if plain is None:
                raise ApiError(409, 'CREDENTIAL_REPLAY_EXPIRED')
            return _reply(row.status_code, json.loads(plain))
        return _reply(row.status_code, json.loads(row.response) if row.response else None)
    try:
        status, payload = fn()
    except Exception:
        db.rollback()
        raise
    text = json.dumps(payload) if payload is not None else None
    db.query(m.MutationIdempotency).filter_by(actor_id=actor_id, method=request.method, path=path, key=key).update(
        {'status_code': status, 'response': encrypt(text) if (credential and text) else text})
    db.commit()
    return _reply(status, payload)

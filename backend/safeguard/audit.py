from sqlalchemy.orm import Session

from . import models as m
from .util import now

SECRET_FIELDS = {'password', 'password_hash', 'token_hash', 'device_token'}


def clean(d):
    return {k: (str(v) if not isinstance(v, (int, float, bool, type(None), str, list, dict)) else v)
            for k, v in d.items() if k not in SECRET_FIELDS}


def diff(before: dict, after: dict):
    return {k: {'before': before.get(k), 'after': after.get(k)} for k in after if before.get(k) != after.get(k)}


def write(db: Session, actor_id, action, target_type, target_id, changes, label='user'):
    db.add(m.AdminAudit(actor_id=actor_id, actor_label=label, at=now(), action=action, target_type=target_type,
                        target_id=str(target_id), changes=clean(changes)))

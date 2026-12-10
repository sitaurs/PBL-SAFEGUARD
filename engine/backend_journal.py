"""Durable backend journal sharing the engine incident transaction. No network I/O."""
import datetime as dt
import hashlib
import json
import time
import uuid

def utc(t):
    return dt.datetime.fromtimestamp(float(t), dt.timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')

def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)

def setup(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS backend_mapping(
      local_id TEXT, opened REAL, uid TEXT UNIQUE, revision INTEGER, semantic TEXT,
      backend_id TEXT, evidence_state TEXT, PRIMARY KEY(local_id,opened));
    CREATE TABLE IF NOT EXISTS backend_outbox(
      event_id TEXT PRIMARY KEY, uid TEXT, revision INTEGER, body TEXT,
      state TEXT DEFAULT 'queued', attempts INTEGER DEFAULT 0, next_at REAL DEFAULT 0,
      error TEXT, ack_at REAL);
    CREATE TABLE IF NOT EXISTS backend_evidence(
      uid TEXT PRIMARY KEY, evidence_id TEXT UNIQUE, captured_at TEXT, seq INTEGER,
      quality TEXT, sha256 TEXT, jpeg BLOB, state TEXT DEFAULT 'queued',
      attempts INTEGER DEFAULT 0, next_at REAL DEFAULT 0, error TEXT, ack_at REAL);
    CREATE TABLE IF NOT EXISTS backend_meta(key TEXT PRIMARY KEY,value TEXT);
    CREATE TABLE IF NOT EXISTS backend_evidence_audit(
      uid TEXT PRIMARY KEY,original_jpeg BLOB,metadata TEXT);
    """)
    db.commit()

def record(db, inc, now=None):
    """Caller commits together with incidents; UUIDs/revisions survive retries and reboots."""
    row = db.execute('SELECT uid,revision,semantic,evidence_state FROM backend_mapping WHERE local_id=? AND opened=?',
                     (inc['id'], inc['opened'])).fetchone()
    pending = inc.get('source_frame_seq') is not None and inc.get('source_frame_at') is not None
    uid, revision, old, evidence = row if row else (str(uuid.uuid4()), 0, None, 'pending' if pending else 'unavailable')
    ended = inc.get('closed') is not None
    if old and json.loads(old)['detection_status'] == 'ended' and not ended:
        return uid  # an old/restored observation may not reopen an ended source UID
    reason = 'monitoring_lost_timeout' if 'kamera putus' in str(inc.get('reason')) else 'unknown'
    semantic = dict(detection_status='ended' if ended else 'active',
                    monitoring_status='lost' if inc.get('monitoring_lost') else 'ok',
                    ended_at=utc(inc['closed']) if ended else None, end_reason=reason if ended else None,
                    kinds=sorted(set(inc.get('kinds') or [])), max_violators=max(1, inc.get('max_violators') or 1),
                    evidence_expectation=evidence)
    if not semantic['kinds'] or any(k not in ('helmet', 'vest') for k in semantic['kinds']):
        raise ValueError('incident kinds must be helmet/vest')
    encoded = canonical(semantic)
    if encoded == old:
        return uid
    revision += 1
    occurred = max(float(inc['opened']), float(inc.get('closed') or 0), now if now is not None else time.time())
    snapshot = dict(event_id=str(uuid.uuid4()), source_incident_uid=uid,
                    source_incident_id=inc['id'], source_revision=revision, source_camera_id=inc['cam'],
                    confirmed_at=utc(inc['opened']), occurred_at=utc(occurred), **semantic)
    db.execute('INSERT INTO backend_mapping(local_id,opened,uid,revision,semantic,evidence_state) VALUES(?,?,?,?,?,?) '
               'ON CONFLICT(local_id,opened) DO UPDATE SET revision=excluded.revision,semantic=excluded.semantic',
               (inc['id'], inc['opened'], uid, revision, encoded, evidence))
    db.execute('INSERT INTO backend_outbox(event_id,uid,revision,body) VALUES(?,?,?,?)',
               (snapshot['event_id'], uid, revision, canonical(snapshot)))
    return uid

def evidence_pending(db, inc):
    return db.execute("SELECT uid FROM backend_mapping WHERE local_id=? AND opened=? AND evidence_state='pending' "
                      "AND uid NOT IN(SELECT uid FROM backend_evidence)", (inc['id'], inc['opened'])).fetchone()

def capture(db, inc, jpeg=None, captured_at=None, seq=None, quality=None, max_bytes=268435456,
            original_jpeg=None, metadata=None):
    row = evidence_pending(db, inc)
    if row is None:
        return
    uid = row[0]
    # Original frames follow the bridge's seven-day uploaded-image retention.
    db.execute("UPDATE backend_evidence_audit SET original_jpeg=NULL WHERE uid IN "
               "(SELECT uid FROM backend_evidence WHERE state='sent' AND ack_at<?)",
               (time.time() - 7 * 86400,))
    used = db.execute('SELECT coalesce(sum(length(jpeg)),0) FROM backend_evidence').fetchone()[0]
    used += db.execute('SELECT coalesce(sum(length(original_jpeg)),0) FROM backend_evidence_audit').fetchone()[0]
    if not jpeg or len(jpeg) > 5242880 or used + len(jpeg) + len(original_jpeg or b'') > max_bytes:
        db.execute("UPDATE backend_mapping SET evidence_state='unavailable' WHERE uid=?", (uid,))
        record(db, inc)
    else:
        db.execute('INSERT INTO backend_evidence(uid,evidence_id,captured_at,seq,quality,sha256,jpeg) VALUES(?,?,?,?,?,?,?)',
                   (uid, str(uuid.uuid4()), utc(captured_at), seq, quality, hashlib.sha256(jpeg).hexdigest(), jpeg))
        if original_jpeg is not None:
            db.execute('INSERT INTO backend_evidence_audit(uid,original_jpeg,metadata) VALUES(?,?,?)',
                       (uid, original_jpeg, metadata))
    db.commit()

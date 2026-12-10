"""SQLite store for SGSM: users, sessions, audit log, small key/value settings.

Passwords: scrypt (n=2^14, r=8, p=1, 16-byte salt; OWASP password storage
cheat sheet). Session tokens are random; only their SHA-256 is stored, so a
copy of the database does not hand out live sessions.
"""
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time

SCRYPT = dict(n=2 ** 14, r=8, p=1, dklen=32)
SESSION_TTL_S = 12 * 3600
ROLES = ('owner', 'developer', 'operator')  # operator: view + alarm test/stop/mute only

SCHEMA = '''
CREATE TABLE IF NOT EXISTS users (
  name TEXT PRIMARY KEY, role TEXT NOT NULL, salt BLOB NOT NULL, hash BLOB NOT NULL,
  created REAL NOT NULL, changed REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, user TEXT NOT NULL, csrf TEXT NOT NULL, expires REAL NOT NULL, ip TEXT);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, t REAL NOT NULL, user TEXT, ip TEXT,
  action TEXT NOT NULL, target TEXT, detail TEXT, ok INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS metrics (t INTEGER NOT NULL, k TEXT NOT NULL, avg REAL, max REAL);
CREATE INDEX IF NOT EXISTS metrics_kt ON metrics(k, t);
'''


def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, **SCRYPT)


def _token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.executescript(SCHEMA)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass

    # ---------- users ----------
    def set_user(self, name, password, role):
        if role not in ROLES:
            raise ValueError(f'role: {ROLES}')
        if len(password) < 10:
            raise ValueError('password minimal 10 karakter')
        salt, now = secrets.token_bytes(16), time.time()
        self.db.execute('INSERT INTO users(name, role, salt, hash, created, changed) VALUES (?,?,?,?,?,?) '
                        'ON CONFLICT(name) DO UPDATE SET role=excluded.role, salt=excluded.salt, '
                        'hash=excluded.hash, changed=excluded.changed', (name, role, salt, _hash(password, salt), now, now))
        self.db.execute('DELETE FROM sessions WHERE user=?', (name,))  # new password ends old sessions

    def check_password(self, name, password):
        row = self.db.execute('SELECT role, salt, hash FROM users WHERE name=?', (name,)).fetchone()
        if row is None:
            _hash(password, b'0' * 16)  # same cost for unknown users
            return None
        role, salt, stored = row
        return role if hmac.compare_digest(_hash(password, salt), stored) else None

    def users(self):
        return [dict(name=n, role=r, changed=c) for n, r, c in self.db.execute('SELECT name, role, changed FROM users')]

    # ---------- sessions ----------
    def new_session(self, user, ip):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
        self.db.execute('DELETE FROM sessions WHERE expires < ?', (time.time(),))
        self.db.execute('INSERT INTO sessions VALUES (?,?,?,?,?)',
                        (_token_hash(token), user, csrf, time.time() + SESSION_TTL_S, ip))
        return token, csrf

    def session(self, token):
        if not token:
            return None
        row = self.db.execute('SELECT s.user, s.csrf, s.expires, u.role FROM sessions s JOIN users u ON u.name = s.user '
                              'WHERE s.token_hash=?', (_token_hash(token),)).fetchone()
        if row is None or row[2] < time.time():
            return None
        return {'user': row[0], 'csrf': row[1], 'role': row[3]}

    def end_session(self, token):
        self.db.execute('DELETE FROM sessions WHERE token_hash=?', (_token_hash(token or ''),))

    # ---------- audit ----------
    def audit(self, user, ip, action, target=None, detail=None, ok=True):
        if detail is not None and not isinstance(detail, str):
            detail = json.dumps(detail, separators=(',', ':'), ensure_ascii=False)
        self.db.execute('INSERT INTO audit(t, user, ip, action, target, detail, ok) VALUES (?,?,?,?,?,?,?)',
                        (time.time(), user, ip, action, target, (detail or '')[:2000], 1 if ok else 0))

    # ---------- metrics (1 min averages) ----------
    def metrics_add(self, rows):
        if rows:
            self.db.executemany('INSERT INTO metrics(t, k, avg, max) VALUES (?,?,?,?)', rows)

    def metrics_trim(self, before):
        self.db.execute('DELETE FROM metrics WHERE t < ?', (before,))

    def metrics_get(self, keys, since):
        out = {}
        for k in keys:
            out[k] = [(t, v) for t, v in self.db.execute('SELECT t, avg FROM metrics WHERE k=? AND t>=? ORDER BY t',
                                                         (k, since))]
        return out

    # ---------- key/value ----------
    def kv_get(self, key, default=None):
        row = self.db.execute('SELECT v FROM kv WHERE k=?', (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def kv_set(self, key, value):
        self.db.execute('INSERT INTO kv(k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v',
                        (key, json.dumps(value)))

    def audit_list(self, limit=200):
        cols = ('id', 't', 'user', 'ip', 'action', 'target', 'detail', 'ok')
        rows = self.db.execute('SELECT id, t, user, ip, action, target, detail, ok FROM audit ORDER BY id DESC LIMIT ?',
                               (limit,))
        return [dict(zip(cols, r)) for r in rows]

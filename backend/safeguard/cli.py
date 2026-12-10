"""Local CLI.

  python -m safeguard.cli create-admin --username admin [--display-name "Admin"]
      password from SG_ADMIN_PASSWORD or stdin (never a CLI argument)
  python -m safeguard.cli check      readiness: DB, schema head, storage, worker heartbeat
"""
import argparse
import getpass
import os
import sys
from datetime import timedelta

from sqlalchemy import select, text


def create_admin(args):
    from . import audit
    from . import models as m
    from .db import session_factory
    from .security import hash_password
    pw = os.environ.get('SG_ADMIN_PASSWORD')
    if not pw:
        pw = getpass.getpass('Password admin: ') if sys.stdin.isatty() else sys.stdin.readline().rstrip('\n')
    if not 3 <= len(args.username) <= 64:
        sys.exit('username harus 3-64 karakter')
    if not pw or not 12 <= len(pw) <= 128:
        sys.exit('password harus 12-128 karakter')
    display = args.display_name or args.username
    db = session_factory()()
    try:
        if db.scalar(select(m.User.id).where(m.User.username == args.username)):
            sys.exit(f'username {args.username} sudah terdaftar; tidak ada perubahan')
        u = m.User(username=args.username, display_name=display[:100], role='admin', active=True,
                   password_hash=hash_password(pw))
        db.add(u)
        db.flush()
        audit.write(db, None, 'cliCreateAdmin', 'user', u.id, {'username': u.username, 'role': 'admin'}, label='cli')
        db.commit()
        print(f'admin dibuat: id={u.id} username={u.username}')
    except Exception as e:
        db.rollback()
        sys.exit(f'gagal membuat admin (database): {type(e).__name__}')
    finally:
        db.close()


def check(_args):
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from .db import engine
    from .storage import storage
    from .util import now
    ok = True
    try:
        with engine().connect() as c:
            rev = c.execute(text('SELECT version_num FROM alembic_version')).scalar()
            beat = c.execute(text("SELECT at FROM worker_heartbeat WHERE name='whatsapp'")).scalar()
        head = ScriptDirectory.from_config(Config(os.path.join(os.path.dirname(__file__), '..', 'alembic.ini'))
                                           ).get_current_head()
        print(('PASS' if rev == head else 'FAIL') + f' database schema ({rev} vs head {head})')
        ok &= rev == head
        fresh = beat is not None and now() - beat <= timedelta(seconds=90)
        print(('PASS' if fresh else 'FAIL') + ' worker heartbeat')
        ok &= fresh
    except Exception as e:
        print(f'FAIL database: {type(e).__name__}')
        ok = False
    st = storage().check()
    print(('PASS' if st else 'FAIL') + ' evidence storage')
    sys.exit(0 if ok and st else 1)


def main():
    p = argparse.ArgumentParser(prog='safeguard')
    sub = p.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('create-admin')
    a.add_argument('--username', required=True)
    a.add_argument('--display-name')
    sub.add_parser('check')
    args = p.parse_args()
    {'create-admin': create_admin, 'check': check}[args.cmd](args)


if __name__ == '__main__':
    main()

"""Dev/test helper: start a real local PostgreSQL (pgserver wheel) and print/create a database URL.

  python scripts/localpg.py [dbname]   -> prints postgresql://... for that (fresh) database
Not used in production; production reads SG_DATABASE_URL.
"""
import os
import sys
import tempfile

import pgserver
import psycopg

DATA = os.environ.get('SG_LOCALPG_DIR', os.path.join(tempfile.gettempdir(), 'safeguard_pg'))


def server():
    return pgserver.get_server(DATA, cleanup_mode=None)


def database_url(name):
    srv = server()
    base = srv.get_uri()
    with psycopg.connect(base, autocommit=True) as c:
        if not c.execute('SELECT 1 FROM pg_database WHERE datname=%s', (name,)).fetchone():
            c.execute(f'CREATE DATABASE "{name}"')
    from urllib.parse import urlsplit, urlunsplit
    u = urlsplit(base)
    return urlunsplit(u._replace(path='/' + name))


if __name__ == '__main__':
    print(database_url(sys.argv[1] if len(sys.argv) > 1 else 'safeguard_dev'))

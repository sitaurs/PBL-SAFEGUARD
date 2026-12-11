"""Copy legacy evidence into the configured S3 bucket without deleting originals.

Run after SG_STORAGE_BACKEND=s3 is configured and keep SG_STORAGE_URL/TOKEN set
until this command reports copied=0 and errors=0. Default is a read-only dry run.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from safeguard import models as m
from safeguard.config import get_settings
from safeguard.db import session_factory
from safeguard.storage import S3Storage, storage
from safeguard.util import sha256_hex


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='write missing evidence objects into S3')
    parser.add_argument('--limit', type=int, default=0, help='maximum rows to inspect; zero means all')
    args = parser.parse_args()

    if get_settings().storage_backend != 's3':
        parser.error('configure SG_STORAGE_BACKEND=s3 first')
    store = storage()
    if not isinstance(store, S3Storage):
        parser.error('configured storage adapter is not S3')
    db = session_factory()()
    counts = {'seen': 0, 'verified': 0, 'ensured_in_s3': 0, 'errors': 0}
    try:
        rows = db.scalars(select(m.Evidence).order_by(m.Evidence.id).execution_options(yield_per=100))
        for ev in rows:
            if args.limit and counts['seen'] >= args.limit:
                break
            counts['seen'] += 1
            try:
                data = store.get(ev.storage_key)  # S3 first, then legacy HTTPS if absent
                if data is None or len(data) != ev.size_bytes or sha256_hex(data) != ev.sha256:
                    raise ValueError('stored evidence missing or checksum mismatch')
                counts['verified'] += 1
                if args.apply:
                    store.put(ev.storage_key, data)
                    copied = store.client.head_object(Bucket=store.bucket, Key=ev.storage_key)
                    if copied.get('ContentLength') != ev.size_bytes or copied.get('Metadata', {}).get('sha256') != ev.sha256:
                        raise ValueError('S3 object verification failed')
                    counts['ensured_in_s3'] += 1
            except Exception as error:
                counts['errors'] += 1
                print(f'row {counts["seen"]}: {type(error).__name__}')
    finally:
        db.close()
    print('mode=' + ('apply' if args.apply else 'dry-run'))
    print(' '.join(f'{key}={value}' for key, value in counts.items()))
    if counts['errors']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()

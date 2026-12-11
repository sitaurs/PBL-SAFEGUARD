"""Private evidence storage adapter.

LIMITATION: only a filesystem adapter (LocalStorage) exists. Evidence is exactly as durable as the directory
SG_STORAGE_DIR points to. A directory inside the sbx sandbox filesystem is lost when the sandbox is deleted or
recreated; it survives only on a mount whose persistence has been proven for that provider. No object-storage
adapter (S3/GCS/...) is implemented and no provider has been chosen, so "survives sbx recreate" is NOT
established until an external mount/adapter is configured and tested.
A provider adapter must implement put (write-once), get and check with the same semantics.
"""
import os
import tempfile
from functools import lru_cache
from pathlib import Path

from .config import get_settings
from .errors import ApiError


class StorageError(Exception):
    pass


class LocalStorage:
    def __init__(self, root):
        self.root = Path(root)

    def _path(self, key):
        p = (self.root / key).resolve()
        if self.root.resolve() not in p.parents:
            raise StorageError('bad key')
        return p

    def put(self, key: str, data: bytes):
        """Write-once. Existing object is never overwritten."""
        try:
            p = self._path(key)
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.exists():
                return
            fd, tmp = tempfile.mkstemp(dir=p.parent, prefix='.tmp-')
            with os.fdopen(fd, 'wb') as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            if p.exists():
                os.remove(tmp)
            else:
                os.replace(tmp, p)
        except OSError as e:
            raise StorageError(type(e).__name__) from None

    def get(self, key: str) -> bytes | None:
        try:
            p = self._path(key)
            return p.read_bytes() if p.exists() else None
        except OSError as e:
            raise StorageError(type(e).__name__) from None

    def check(self):
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            return os.access(self.root, os.W_OK)
        except OSError:
            return False


class HttpsStorage:
    def __init__(self, url, token):
        from urllib.parse import urlsplit
        u=urlsplit(url)
        if u.scheme!='https' or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise StorageError('invalid storage origin')
        self.url,self.token=url.rstrip('/'),token

    def request(self,method,key,data=None):
        import re,httpx
        if key!='health' and not re.fullmatch(r'evidence/[0-9a-f-]{36}/[0-9a-f-]{36}\.jpg',key):
            raise StorageError('bad key')
        try:
            r=httpx.request(method,self.url+'/'+key,headers={'Authorization':'Bearer '+self.token},
                            content=data,timeout=10,follow_redirects=False)
            if r.status_code==404:return None
            r.raise_for_status()
            if len(r.content)>5*1024*1024:raise StorageError('oversize object')
            return r.content
        except httpx.HTTPError:raise StorageError('storage unavailable') from None

    def put(self,key,data):
        if self.request('PUT',key,data) is None:raise StorageError('storage unavailable')
    def get(self,key):return self.request('GET',key)
    def check(self):
        try:return self.request('GET','health')==b'ok'
        except StorageError:return False


@lru_cache
def storage():
    s=get_settings()
    return HttpsStorage(s.storage_url,s.storage_token) if s.storage_backend=='https' else LocalStorage(s.storage_dir)


def unavailable():
    return ApiError(503, 'DEPENDENCY_UNAVAILABLE', retry_after=5)

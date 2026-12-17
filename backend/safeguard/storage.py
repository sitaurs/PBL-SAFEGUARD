"""Private evidence storage adapters. S3-compatible storage is optional until configured."""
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

    def signed_get(self, key: str, expires: int):
        return None


class HttpsStorage:
    def __init__(self, url, token):
        from urllib.parse import urlsplit
        u=urlsplit(url)
        if u.scheme!='https' or not u.hostname or u.username or u.password or u.query or u.fragment:
            raise StorageError('invalid storage origin')
        self.url,self.token=url.rstrip('/'),token
        import httpx
        self.client = httpx.Client(timeout=10, follow_redirects=False)
        from collections import OrderedDict
        import threading
        self.cache = OrderedDict()
        self.cache_lock = threading.Lock()
        self.fetch_locks = [threading.Lock() for _ in range(16)]

    def request(self,method,key,data=None):
        import re,httpx
        if key!='health' and not re.fullmatch(r'evidence/[0-9a-f-]{36}/[0-9a-f-]{36}\.jpg',key):
            raise StorageError('bad key')
        try:
            r=self.client.request(method,self.url+'/'+key,headers={'Authorization':'Bearer '+self.token},
                                  content=data)
            if r.status_code==404:return None
            r.raise_for_status()
            if len(r.content)>5*1024*1024:raise StorageError('oversize object')
            return r.content
        except httpx.HTTPError:raise StorageError('storage unavailable') from None

    def put(self,key,data):
        if self.request('PUT',key,data) is None:raise StorageError('storage unavailable')
    def get(self,key):
        # Recipients of one incident share one immutable photo. Coalesce cache
        # misses so parallel sends do not download the same JPEG repeatedly.
        with self.fetch_locks[hash(key) % len(self.fetch_locks)]:
            return self._get(key)

    def _get(self,key):
        # Evidence UUID keys are immutable. Routes still check current access
        # and the expected hash/length before returning bytes to any caller.
        import time
        with self.cache_lock:
            hit=self.cache.get(key)
            if hit and time.monotonic()-hit[0]<300:
                self.cache.move_to_end(key)
                return hit[1]
        data=self.request('GET',key)
        if data is not None:
            with self.cache_lock:
                self.cache[key]=(time.monotonic(),data)
                while len(self.cache)>128 or sum(len(v[1]) for v in self.cache.values())>32*1024*1024:
                    self.cache.popitem(last=False)
        return data
    def check(self):
        try:return self.request('GET','health')==b'ok'
        except StorageError:return False

    def signed_get(self, key: str, expires: int):
        return None


class S3Storage:
    """Private S3-compatible object storage with optional legacy HTTPS read fallback."""
    def __init__(self, bucket, region, endpoint, access_key, secret_key, legacy=None):
        from urllib.parse import urlsplit
        from botocore.config import Config
        u=urlsplit(endpoint)
        if u.scheme!='https' or not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ('','/'):
            raise StorageError('invalid S3 endpoint')
        try:
            import boto3
            self.client=boto3.client('s3',endpoint_url=endpoint.rstrip('/'),region_name=region,
                aws_access_key_id=access_key,aws_secret_access_key=secret_key,
                config=Config(signature_version='s3v4',s3={'addressing_style':'virtual'},connect_timeout=3,read_timeout=8,
                              retries={'max_attempts':2,'mode':'standard'}))
        except Exception:
            raise StorageError('S3 client unavailable') from None
        self.bucket=bucket
        self.legacy=legacy

    @staticmethod
    def _validate(key):
        import re
        if not re.fullmatch(r'evidence/[0-9a-f-]{36}/[0-9a-f-]{36}\.jpg',key):
            raise StorageError('bad key')

    @staticmethod
    def _missing(error):
        response=getattr(error,'response',{}) or {}
        code=(response.get('Error') or {}).get('Code','')
        return code in ('404','NoSuchKey','NotFound')

    def put(self,key: str,data: bytes):
        from botocore.exceptions import ClientError
        self._validate(key);digest=__import__('hashlib').sha256(data).hexdigest()
        try:
            try:
                head=self.client.head_object(Bucket=self.bucket,Key=key)
            except ClientError as error:
                if not self._missing(error):raise
                self.client.put_object(Bucket=self.bucket,Key=key,Body=data,ContentType='image/jpeg',
                                       Metadata={'sha256':digest},CacheControl='private, no-store')
                return
            if head.get('Metadata',{}).get('sha256')!=digest or head.get('ContentLength')!=len(data):
                raise StorageError('object key collision')
        except StorageError:raise
        except Exception:raise StorageError('S3 write failed') from None

    def get(self,key: str) -> bytes | None:
        from botocore.exceptions import ClientError
        self._validate(key)
        try:
            response=self.client.get_object(Bucket=self.bucket,Key=key)
            with response['Body'] as body:data=body.read(5*1024*1024+1)
            if len(data)>5*1024*1024:raise StorageError('oversize object')
            return data
        except ClientError as error:
            if self._missing(error):
                return self.legacy.get(key) if self.legacy is not None else None
            raise StorageError('S3 read failed') from None
        except StorageError:raise
        except Exception:raise StorageError('S3 read failed') from None

    def signed_get(self,key: str,expires: int):
        self._validate(key)
        try:
            try:self.client.head_object(Bucket=self.bucket,Key=key)
            except Exception as error:
                if self._missing(error):return None
                raise
            return self.client.generate_presigned_url('get_object',Params={'Bucket':self.bucket,'Key':key},ExpiresIn=expires)
        except Exception:raise StorageError('S3 URL signing failed') from None

    def check(self):
        try:self.client.head_bucket(Bucket=self.bucket);return True
        except Exception:return False


@lru_cache
def storage():
    s=get_settings()
    if s.storage_backend=='https':return HttpsStorage(s.storage_url,s.storage_token)
    if s.storage_backend=='s3':
        legacy=(HttpsStorage(s.storage_url,s.storage_token)
                if s.storage_url.startswith('https://') and s.storage_token else None)
        return S3Storage(s.storage_bucket,s.storage_region,s.storage_endpoint,s.storage_access_key,s.storage_secret_key,legacy)
    return LocalStorage(s.storage_dir)


def unavailable():
    return ApiError(503, 'DEPENDENCY_UNAVAILABLE', retry_after=5)

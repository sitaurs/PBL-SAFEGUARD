"""Configuration (prefix SG_). No secret has a default value.

Sources, highest priority first:
  1. process environment
  2. env file: $SG_ENV_FILE, default backend/.env (next to alembic.ini)
The same loader is used by the API, the worker, the CLI and Alembic.
"""
import os
import stat
from functools import lru_cache
from pathlib import Path

from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]


def env_file() -> Path:
    return Path(os.environ.get('SG_ENV_FILE') or BACKEND_DIR / '.env')


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix='SG_', extra='ignore', env_file_encoding='utf-8')

    # required, no defaults
    database_url: str
    jwt_secret: str
    credential_key: str          # Fernet key for 10-minute gateway credential replay
    storage_dir: str = ''        # private evidence directory for the local adapter

    inference_url: str = ''
    inference_token: str = ''
    inference_gateway_id: str = ''
    media_origin: str = ''  # optional direct SBX HTTPS origin, never an admin credential
    video_fps: int = 15
    video_threads: int = 2
    video_enabled: bool = False
    storage_backend: str = 'local'
    storage_url: str = ''
    storage_token: str = ''
    storage_bucket: str = ''
    storage_region: str = ''
    storage_endpoint: str = ''
    storage_access_key: str = ''
    storage_secret_key: str = ''
    storage_url_ttl_s: int = 120
    jwt_issuer: str = 'safeguard-backend'
    jwt_audience: str = 'safeguard-api'
    access_ttl_s: int = 900
    refresh_max_age_s: int = 30 * 86400
    login_max_failures: int = 10
    login_window_s: int = 600
    dependency_timeout_s: int = 5
    rate_user_per_min: int = 600       # authenticated /api/v1 requests per user per 60 s
    rate_gateway_per_min: int = 1200   # /edge/v1 requests per gateway per 60 s

    gowa_mode: str = 'mock'      # mock | real
    gowa_base_url: str = ''
    gowa_username: str = ''
    gowa_password: str = ''
    gowa_device_id: str = ''

    worker_poll_s: float = 2.0
    worker_lease_s: int = 120

    def problems(self):
        out = []
        for name in ('database_url', 'jwt_secret', 'credential_key'):
            if not getattr(self, name).strip():
                out.append(f'SG_{name.upper()} kosong')
        if self.storage_backend not in ('local', 'https', 's3'):
            out.append('SG_STORAGE_BACKEND harus local, https, atau s3')
        if self.storage_backend == 'local' and not self.storage_dir.strip():
            out.append('SG_STORAGE_DIR wajib untuk storage local')
        if self.storage_backend == 'https' and (not self.storage_url.startswith('https://') or not self.storage_token):
            out.append('SG_STORAGE_URL dan SG_STORAGE_TOKEN wajib untuk storage HTTPS')
        if self.storage_backend == 's3' and not all((self.storage_bucket, self.storage_region,
                                                       self.storage_endpoint, self.storage_access_key,
                                                       self.storage_secret_key)):
            out.append('SG_STORAGE_BUCKET, REGION, ENDPOINT, ACCESS_KEY, dan SECRET_KEY wajib untuk storage S3')
        if not 30 <= self.storage_url_ttl_s <= 3600:
            out.append('SG_STORAGE_URL_TTL_S harus 30..3600')
        if self.gowa_mode not in ('mock', 'real'):
            out.append('SG_GOWA_MODE harus mock atau real')
        if self.gowa_mode == 'real' and not self.gowa_base_url.strip():
            out.append('SG_GOWA_BASE_URL wajib bila SG_GOWA_MODE=real')
        return out


def _check_file_mode(path: Path):
    if os.name != 'posix' or not path.exists():
        return
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise SystemExit(f'{path} harus mode 600 (chmod 600 {path.name})')


def load_settings() -> Settings:
    path = env_file()
    _check_file_mode(path)
    try:
        s = Settings(_env_file=str(path) if path.exists() else None)
    except ValidationError as e:
        names = ', '.join(sorted({'SG_' + str(err['loc'][0]).upper() for err in e.errors()}))
        missing = {f'SG_{err["loc"][0]}'.upper() for err in e.errors()}
        # Keep the useful local-storage hint when another required value is also
        # missing, while allowing S3 deployments to omit SG_STORAGE_DIR.
        def configured(name):
            for key, value in os.environ.items():
                if key.upper() == name:
                    return value.strip()
            try:
                for line in path.read_text(encoding='utf-8').splitlines():
                    key, sep, value = line.partition('=')
                    if sep and key.strip().upper() == name:
                        return value.strip().strip('"\'')
            except OSError:
                pass
            return ''
        if configured('SG_STORAGE_BACKEND') in ('', 'local') and not configured('SG_STORAGE_DIR'):
            missing.add('SG_STORAGE_DIR')
        names = ', '.join(sorted(missing))
        raise SystemExit(f'Konfigurasi wajib tidak ada/tidak valid: {names} (sumber: environment, {path})') from None
    problems = s.problems()
    if problems:
        raise SystemExit('Konfigurasi tidak valid: ' + '; '.join(problems))
    return s


@lru_cache
def get_settings() -> Settings:
    return load_settings()
